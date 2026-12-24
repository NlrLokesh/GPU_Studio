"""Native Antigravity MCP server ('GPU as Hands, Never as Brain').

Primary transport: newline-delimited JSON-RPC 2.0 over stdio.
Secondary transport: loopback-only Streamable HTTP with Bearer token auth.

CRITICAL: Zero print() or stdout logging. All logs go strictly to sys.stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import ipaddress
import json
import logging
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

# Ensure repo root and backend package are importable when invoked as a standalone script.
_REPO_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _candidate in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _candidate not in sys.path:
        sys.path.insert(0, _candidate)

try:
    from backend.workers.templates.tunnel_scanner import scan_payload_for_banned_tunnels
except ImportError:
    from workers.templates.tunnel_scanner import scan_payload_for_banned_tunnels

logger = logging.getLogger("studio_gpu_mcp")

SERVER_NAME = "virtual-gpu-studio"
SERVER_VERSION = "1.1.0"
SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-03-26", "2024-11-05")
DEFAULT_GATEWAY_URL = "http://127.0.0.1:8787"

FANOUT_PREVIEW_SHARD_LIMIT = 10
FANOUT_PREVIEW_USD_LIMIT = 1.00

ALLOWED_INFERENCE_TASKS: tuple[str, ...] = (
    "TTS_INFER",
    "BLENDER_RENDER",
    "AUDIO_EMBED",
    "LLM_FAST",
    "VISION_CHECK",
)
ALLOWED_PRIVACY_LEVELS: tuple[str, ...] = ("PUBLIC", "INTERNAL", "PRIVATE_SENSITIVE")
ALLOWED_FALLBACK_POLICIES: tuple[str, ...] = (
    "FAILOVER_TO_LOCAL",
    "FAILOVER_CLOUD_ONLY",
    "STRICT_SINGLE_PROVIDER",
)
ALLOWED_TRAINING_TARGETS: tuple[str, ...] = ("auto", "kaggle", "colab")
ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

EXPECTED_TOOLS: tuple[str, ...] = (
    "gpu_get_cluster_status",
    "gpu_run_inference",
    "gpu_fanout_batch",
    "gpu_submit_training",
    "gpu_poll_job",
    "gpu_emergency_stop",
)

_SENSITIVE_FIELD_TOKENS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "credential",
    "access_key",
    "private_key",
)

_SECRET_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)((?:Bearer|Basic)\s+)([A-Za-z0-9._~+/=-]{6,})"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(api[_-]?key|token|secret|password|passwd|authorization|credential|access[_-]?key|private[_-]?key)"
            r"(\s*[:=]\s*)(['\"]?)([^\s,;'\")}\]]+)\3"
        ),
        r"\1\2\3[REDACTED]\3",
    ),
    (
        re.compile(r"\b(?:gstudio|gstu|gsk|sk|ak)_[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED]",
    ),
)


def configure_stderr_logging(level: int = logging.INFO) -> None:
    """Configure root logging strictly to sys.stderr so stdout remains pure JSON-RPC."""
    logging.basicConfig(
        stream=sys.stderr,
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower().replace("-", "_")
    return any(tok in lowered for tok in _SENSITIVE_FIELD_TOKENS)


def redact_sensitive_text(text: str) -> str:
    """Scrub inline secrets and bearer tokens from free-form text such as error messages."""
    sanitized = text
    for pattern, replacement in _SECRET_TEXT_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def redact_sensitive_value(value: Any) -> Any:
    """Recursively redact sensitive keys and inline credentials from nested structures."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = redact_sensitive_value(v)
        return cleaned
    if isinstance(value, list):
        return [redact_sensitive_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_sensitive_value(item) for item in value]
    if isinstance(value, str):
        return redact_sensitive_text(value)
    return value


def _extract_artifact_urls(result: Any) -> list[str]:
    """Collect private artifact URLs reported in a job result payload."""
    urls: list[str] = []
    if not isinstance(result, Mapping):
        return urls

    for field in ("artifact_url", "download_url", "presigned_url", "signed_url", "output_url"):
        val = result.get(field)
        if isinstance(val, str) and val and val not in urls:
            urls.append(val)

    for list_field in ("artifact_urls", "artifacts", "outputs"):
        items = result.get(list_field)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, str) and item and item not in urls:
                    urls.append(item)
                elif isinstance(item, Mapping):
                    for key in ("url", "artifact_url", "download_url", "presigned_url"):
                        candidate = item.get(key)
                        if isinstance(candidate, str) and candidate and candidate not in urls:
                            urls.append(candidate)
    return urls


def validate_loopback_host(host: str) -> str:
    """Strictly allow only loopback hosts (127.0.0.1, localhost, ::1) for HTTP MCP transport."""
    normalized = host.strip().lower()
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if normalized not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(
            f"NON_LOOPBACK_FORBIDDEN: Host '{host}' is forbidden. "
            "MCP HTTP transport must bind strictly to 127.0.0.1, localhost, or ::1."
        )
    if normalized != "localhost":
        ip_obj = ipaddress.ip_address(normalized)
        if not ip_obj.is_loopback:
            raise ValueError(f"NON_LOOPBACK_FORBIDDEN: Host '{host}' is not loopback.")
    return normalized


def build_tool_definitions() -> list[dict[str, Any]]:
    """Return the exact 6 execution/status/safety MCP tool definitions."""
    return [
        {
            "name": "gpu_get_cluster_status",
            "description": (
                "Inspect Virtual GPU Studio cluster health, per-provider buckets, lanes, "
                "circuit-breaker states, provenance badges, remaining quota caps, kill-switch, "
                "strict_no_card_mode, and unacknowledged alerts."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "gpu_run_inference",
            "description": (
                "Execute a single Lane A inference or rendering job on the Virtual GPU Studio "
                "gateway (TTS_INFER, BLENDER_RENDER, AUDIO_EMBED, LLM_FAST, VISION_CHECK)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "default": "telugu-voice-studio",
                        "description": "Registered studio project identifier.",
                    },
                    "task_type": {
                        "type": "string",
                        "enum": list(ALLOWED_INFERENCE_TASKS),
                        "description": "Lane A compute task type.",
                    },
                    "payload": {
                        "type": "object",
                        "description": "Task-specific execution payload.",
                    },
                    "privacy_level": {
                        "type": "string",
                        "enum": list(ALLOWED_PRIVACY_LEVELS),
                        "default": "PUBLIC",
                    },
                    "commercial_flag": {
                        "type": "boolean",
                        "default": False,
                    },
                    "vram_min_gb": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 0.0,
                    },
                    "max_budget_usd_equiv": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 0.0,
                    },
                    "fallback_policy": {
                        "type": "string",
                        "enum": list(ALLOWED_FALLBACK_POLICIES),
                        "default": "FAILOVER_TO_LOCAL",
                    },
                    "preferred_provider_id": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                    "required_provider_id": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                    "idempotency_key": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                },
                "required": ["task_type", "payload"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gpu_fanout_batch",
            "description": (
                "Submit a parallel multi-shard fan-out batch (e.g., Blender 5.3.0 frame renders). "
                "Batches with >10 shards or >$1.00 estimated cost require confirmed=true and "
                "otherwise return a PREVIEW_REQUIRED preview."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "default": "3d-blender-studio",
                    },
                    "task_type": {
                        "type": "string",
                        "default": "BLENDER_RENDER",
                    },
                    "shards": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "object"},
                        "description": "List of shard payloads (minimum 1).",
                    },
                    "lane": {
                        "type": "string",
                        "default": "LANE_A",
                    },
                    "privacy_level": {
                        "type": "string",
                        "enum": list(ALLOWED_PRIVACY_LEVELS),
                        "default": "PUBLIC",
                    },
                    "commercial_flag": {
                        "type": "boolean",
                        "default": False,
                    },
                    "max_budget_usd_equiv": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 0.50,
                    },
                    "estimated_usd_per_shard": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 0.0,
                    },
                    "fallback_policy": {
                        "type": "string",
                        "enum": list(ALLOWED_FALLBACK_POLICIES),
                        "default": "FAILOVER_TO_LOCAL",
                    },
                    "preferred_provider_id": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                    "confirmed": {
                        "type": "boolean",
                        "default": False,
                    },
                    "idempotency_key": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                },
                "required": ["shards"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gpu_submit_training",
            "description": (
                "Submit an asynchronous Lane B batch training job (Kaggle / Colab / auto). "
                "Runs static reverse-tunnel ban scanning before dispatching."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "default": "3d-blender-studio",
                    },
                    "payload": {
                        "type": "object",
                        "description": "Training job configuration and script/notebook payload.",
                    },
                    "task_type": {
                        "type": "string",
                        "default": "TRAIN_JOB",
                    },
                    "target": {
                        "type": "string",
                        "enum": list(ALLOWED_TRAINING_TARGETS),
                        "default": "auto",
                    },
                    "privacy_level": {
                        "type": "string",
                        "enum": list(ALLOWED_PRIVACY_LEVELS),
                        "default": "PUBLIC",
                    },
                    "commercial_flag": {
                        "type": "boolean",
                        "default": False,
                    },
                    "vram_min_gb": {
                        "type": "number",
                        "minimum": 0.0,
                        "default": 0.0,
                    },
                    "fallback_policy": {
                        "type": "string",
                        "enum": list(ALLOWED_FALLBACK_POLICIES),
                        "default": "FAILOVER_TO_LOCAL",
                    },
                    "idempotency_key": {
                        "type": ["string", "null"],
                        "default": None,
                    },
                },
                "required": ["payload"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gpu_poll_job",
            "description": (
                "Poll a Virtual GPU Studio job by job_id and return status, failover chain, "
                "and private artifact URLs with recursive secret redaction."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Job identifier to poll.",
                    },
                },
                "required": ["job_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gpu_emergency_stop",
            "description": (
                "Engage/release the global studio kill-switch or trip an individual provider "
                "circuit breaker into MANUAL_RESET_REQUIRED."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "scope": {
                        "type": "string",
                        "enum": ["global", "provider"],
                        "default": "global",
                    },
                    "provider_id": {
                        "type": ["string", "null"],
                        "default": None,
                        "description": "Required when scope is 'provider'.",
                    },
                    "reason": {
                        "type": "string",
                        "default": "MCP emergency stop triggered",
                    },
                    "engaged": {
                        "type": "boolean",
                        "default": True,
                    },
                },
                "additionalProperties": False,
            },
        },
    ]


class GatewayHttpError(Exception):
    """Raised when the Virtual GPU Studio gateway returns an HTTP error status."""

    def __init__(self, status_code: int, detail: str, payload: Any = None) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.payload = payload


class StudioGatewayClient:
    """Async HTTP client talking to the local Virtual GPU Studio FastAPI control plane."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        resolved_url = (base_url or os.environ.get("GPU_STUDIO_URL") or DEFAULT_GATEWAY_URL).rstrip("/")
        resolved_key = api_key if api_key is not None else os.environ.get("GPU_STUDIO_API_KEY")
        if resolved_key == "${GPU_STUDIO_API_KEY}":
            resolved_key = None
        if not resolved_key:
            try:
                from app.core.secrets import SecretStore

                resolved_key = SecretStore().get_secret("ANTIGRAVITY_MCP_API_KEY")
            except (ImportError, OSError, RuntimeError):
                resolved_key = None
        self.base_url = resolved_url
        self.api_key = (
            resolved_key.strip() if isinstance(resolved_key, str) and resolved_key.strip() else None
        )
        self.timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "X-MCP-Bridge": "1"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        return headers

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._headers(),
            timeout=self.timeout,
            transport=self._transport,
        ) as client:
            response = await client.request(method, path, json=json_body, params=params)

        parsed: Any = None
        if response.content:
            try:
                parsed = response.json()
            except ValueError:
                parsed = response.text

        if response.status_code >= 400:
            detail = (
                str(parsed.get("detail"))
                if isinstance(parsed, Mapping) and "detail" in parsed
                else f"HTTP {response.status_code} from {method} {path}"
            )
            raise GatewayHttpError(
                status_code=response.status_code,
                detail=redact_sensitive_text(detail),
                payload=redact_sensitive_value(parsed) if isinstance(parsed, Mapping) else None,
            )
        return parsed


class McpProtocolHandler:
    """Stateless JSON-RPC 2.0 MCP protocol dispatcher exposing exactly 6 studio tools."""

    def __init__(self, gateway: StudioGatewayClient | None = None) -> None:
        self.gateway = gateway or StudioGatewayClient()
        self._tools = build_tool_definitions()
        self._tool_names = {tool["name"] for tool in self._tools}

    async def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request/notification dict and return a response dict or None."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._jsonrpc_error(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object.")

        req_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}

        if not isinstance(method, str) or not method:
            return self._jsonrpc_error(req_id, -32600, "Invalid Request: missing method.")

        if method == "notifications/initialized" or (
            method.startswith("notifications/") and "id" not in message
        ):
            return None

        if method == "initialize":
            return self._handle_initialize(req_id, params)

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self._tools}}

        if method == "tools/call":
            return await self._handle_tools_call(req_id, params)

        if "id" not in message:
            return None
        return self._jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def _handle_initialize(self, req_id: Any, params: Any) -> dict[str, Any]:
        requested = params.get("protocolVersion") if isinstance(params, Mapping) else None
        protocol_version = (
            requested
            if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else "2024-11-05"
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
            },
        }

    async def _handle_tools_call(self, req_id: Any, params: Any) -> dict[str, Any]:
        if not isinstance(params, Mapping):
            return self._jsonrpc_error(req_id, -32602, "Invalid params: expected object.")

        tool_name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(tool_name, str) or tool_name not in self._tool_names:
            return self._jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")

        if arguments is None:
            arguments = {}
        if not isinstance(arguments, Mapping):
            return self._jsonrpc_error(req_id, -32602, "Invalid params: arguments must be an object.")

        try:
            result, is_error = await self._dispatch_tool(tool_name, dict(arguments))
        except GatewayHttpError as exc:
            result = {
                "error": exc.detail,
                "status_code": exc.status_code,
                "gateway_url": self.gateway.base_url,
            }
            if exc.payload is not None:
                result["gateway_payload"] = exc.payload
            is_error = True
        except (TypeError, ValueError) as exc:
            result = {
                "error": redact_sensitive_text(str(exc)),
                "error_code": "INVALID_ARGUMENTS",
            }
            is_error = True
        except httpx.HTTPError as exc:
            result = {
                "error": f"Gateway connection error: {redact_sensitive_text(str(exc))}",
                "error_code": "GATEWAY_UNREACHABLE",
                "gateway_url": self.gateway.base_url,
            }
            is_error = True
        except Exception as exc:
            logger.exception("Unhandled error in MCP tool %s", tool_name)
            result = {
                "error": f"Internal MCP tool error: {redact_sensitive_text(str(exc))}",
                "error_code": "INTERNAL_ERROR",
            }
            is_error = True

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(result, ensure_ascii=False),
                    }
                ],
                "structuredContent": result,
                "isError": is_error,
            },
        }

    async def _dispatch_tool(self, tool_name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        if tool_name == "gpu_get_cluster_status":
            return await self._tool_get_cluster_status(), False
        if tool_name == "gpu_run_inference":
            return await self._tool_run_inference(args)
        if tool_name == "gpu_fanout_batch":
            return await self._tool_fanout_batch(args)
        if tool_name == "gpu_submit_training":
            return await self._tool_submit_training(args)
        if tool_name == "gpu_poll_job":
            return await self._tool_poll_job(args), False
        if tool_name == "gpu_emergency_stop":
            return await self._tool_emergency_stop(args), False
        raise ValueError(f"Unsupported tool: {tool_name}")

    async def _tool_get_cluster_status(self) -> dict[str, Any]:
        health, providers, studio_settings, raw_alerts = await asyncio.gather(
            self.gateway.request_json("GET", "/v1/health"),
            self.gateway.request_json("GET", "/v1/providers"),
            self.gateway.request_json("GET", "/v1/settings/studio"),
            self.gateway.request_json("GET", "/v1/alerts", params={"unacked_only": "true"}),
        )

        provider_summaries: list[dict[str, Any]] = []
        for provider in providers if isinstance(providers, list) else []:
            if not isinstance(provider, Mapping):
                continue
            settings_obj = provider.get("settings") or {}
            breaker_obj = provider.get("breaker") or {}
            quotas_out: list[dict[str, Any]] = []
            for q in provider.get("quotas") or []:
                if not isinstance(q, Mapping):
                    continue
                hard_allowance = float(q.get("hard_allowance", 0.0) or 0.0)
                soft_stop = float(q.get("soft_stop_limit", 0.0) or 0.0)
                effective_used = float(q.get("effective_used", 0.0) or 0.0)
                quotas_out.append(
                    {
                        "quota_id": q.get("quota_id"),
                        "unit": q.get("unit"),
                        "hard_allowance": hard_allowance,
                        "soft_stop_limit": soft_stop,
                        "effective_used": effective_used,
                        "remaining_to_soft_cap": round(max(0.0, soft_stop - effective_used), 6),
                        "remaining_to_hard_allowance": round(max(0.0, hard_allowance - effective_used), 6),
                        "utilization_pct": float(q.get("utilization_pct", 0.0) or 0.0),
                        "provenance_badge": q.get("provenance_badge"),
                    }
                )
            provider_summaries.append(
                {
                    "provider_id": provider.get("provider_id"),
                    "display_name": provider.get("display_name"),
                    "bucket": provider.get("bucket"),
                    "lane": provider.get("lane"),
                    "enabled": bool(settings_obj.get("enabled", False)),
                    "breaker_state": breaker_obj.get("state"),
                    "requires_founder_ack": bool(breaker_obj.get("requires_founder_ack", False)),
                    "data_source_badge": provider.get("data_source_badge"),
                    "supports_commercial": bool(provider.get("supports_commercial", False)),
                    "allows_private_data": bool(provider.get("allows_private_data", False)),
                    "max_vram_gb": float(provider.get("max_vram_gb", 0.0) or 0.0),
                    "max_concurrency": int(provider.get("max_concurrency", 1) or 1),
                    "locked_reason": provider.get("locked_reason"),
                    "quotas": quotas_out,
                }
            )

        unacked_alerts = [
            redact_sensitive_value(alert)
            for alert in (raw_alerts if isinstance(raw_alerts, list) else [])
            if isinstance(alert, Mapping) and not bool(alert.get("acknowledged", False))
        ]

        health_map = health if isinstance(health, Mapping) else {}
        studio_map = studio_settings if isinstance(studio_settings, Mapping) else {}

        return {
            "status": health_map.get("status", "unknown"),
            "version": health_map.get("version"),
            "gateway_url": self.gateway.base_url,
            "global_kill_switch": bool(
                studio_map.get("global_kill_switch", health_map.get("global_kill_switch", False))
            ),
            "strict_no_card_mode": bool(
                studio_map.get("strict_no_card_mode", health_map.get("strict_no_card_mode", True))
            ),
            "active_artifact_backend": studio_map.get("active_artifact_backend"),
            "active_providers_count": int(health_map.get("active_providers_count", 0) or 0),
            "blender_53_detected": bool(health_map.get("blender_53_detected", False)),
            "providers": provider_summaries,
            "unacknowledged_alerts_count": len(unacked_alerts),
            "unacknowledged_alerts": unacked_alerts,
        }

    async def _tool_run_inference(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        task_type = args.get("task_type")
        if task_type not in ALLOWED_INFERENCE_TASKS:
            raise ValueError(
                f"Invalid task_type '{task_type}'. Must be one of: {', '.join(ALLOWED_INFERENCE_TASKS)}."
            )
        payload = args.get("payload")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a JSON object.")

        privacy_level = str(args.get("privacy_level", "PUBLIC"))
        if privacy_level not in ALLOWED_PRIVACY_LEVELS:
            allowed = ", ".join(ALLOWED_PRIVACY_LEVELS)
            raise ValueError(f"Invalid privacy_level '{privacy_level}'. Must be one of: {allowed}.")

        body: dict[str, Any] = {
            "project_id": str(args.get("project_id", "telugu-voice-studio")),
            "lane": "LANE_A",
            "execution_mode": "SINGLE_FASTEST",
            "task_type": task_type,
            "payload": payload,
            "privacy_level": privacy_level,
            "commercial_flag": bool(args.get("commercial_flag", False)),
            "vram_min_gb": float(args.get("vram_min_gb", 0.0)),
            "max_budget_usd_equiv": float(args.get("max_budget_usd_equiv", 0.0)),
            "fallback_policy": str(args.get("fallback_policy", "FAILOVER_TO_LOCAL")),
            "preferred_provider_id": args.get("preferred_provider_id"),
            "required_provider_id": args.get("required_provider_id"),
            "idempotency_key": args.get("idempotency_key"),
        }
        job = await self.gateway.request_json("POST", "/v1/jobs", json_body=body)
        redacted = redact_sensitive_value(job)
        status = str(redacted.get("status", "")) if isinstance(redacted, Mapping) else ""
        is_error = status in {"POLICY_REJECTED", "BLOCKED_KILL_SWITCH", "FAILED"}
        return redacted, is_error

    async def _tool_fanout_batch(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        shards = args.get("shards")
        if not isinstance(shards, list) or len(shards) < 1 or not all(isinstance(s, dict) for s in shards):
            raise ValueError("shards must be a non-empty list of JSON objects.")

        confirmed = bool(args.get("confirmed", False))
        estimated_usd_per_shard = float(args.get("estimated_usd_per_shard", 0.0))
        shard_count = len(shards)
        per_shard_sum = sum(float(s.get("estimated_usd_equiv", 0.0) or 0.0) for s in shards)
        estimated_total_usd = round(max(estimated_usd_per_shard * shard_count, per_shard_sum), 6)

        preview_required = (
            shard_count > FANOUT_PREVIEW_SHARD_LIMIT or estimated_total_usd > FANOUT_PREVIEW_USD_LIMIT
        ) and not confirmed

        body: dict[str, Any] = {
            "project_id": str(args.get("project_id", "3d-blender-studio")),
            "task_type": str(args.get("task_type", "BLENDER_RENDER")),
            "shards": shards,
            "lane": str(args.get("lane", "LANE_A")),
            "privacy_level": str(args.get("privacy_level", "PUBLIC")),
            "commercial_flag": bool(args.get("commercial_flag", False)),
            "max_budget_usd_equiv": float(args.get("max_budget_usd_equiv", 0.50)),
            "estimated_usd_per_shard": estimated_usd_per_shard,
            "fallback_policy": str(args.get("fallback_policy", "FAILOVER_TO_LOCAL")),
            "preferred_provider_id": args.get("preferred_provider_id"),
            "confirmed": False if preview_required else confirmed,
            "idempotency_key": args.get("idempotency_key"),
        }

        response = await self.gateway.request_json("POST", "/v1/fanout", json_body=body)
        redacted = redact_sensitive_value(response)

        if preview_required and isinstance(redacted, dict):
            reasons: list[str] = []
            if shard_count > FANOUT_PREVIEW_SHARD_LIMIT:
                reasons.append(f"shard_count {shard_count} > {FANOUT_PREVIEW_SHARD_LIMIT}")
            if estimated_total_usd > FANOUT_PREVIEW_USD_LIMIT:
                reasons.append(
                    f"estimated_usd_equiv ${estimated_total_usd:.2f} > ${FANOUT_PREVIEW_USD_LIMIT:.2f}"
                )
            redacted.setdefault("status", "PREVIEW_REQUIRED")
            if redacted.get("status") != "PREVIEW_REQUIRED":
                redacted["status"] = "PREVIEW_REQUIRED"
            redacted["requires_confirmation"] = True
            redacted["shard_count"] = shard_count
            redacted["estimated_usd_equiv"] = estimated_total_usd
            redacted.setdefault(
                "confirmation_reason",
                f"Confirmation required: {'; '.join(reasons)}. Re-submit with confirmed=true.",
            )
            return redacted, False

        status = str(redacted.get("status", "")) if isinstance(redacted, Mapping) else ""
        is_error = status in {"POLICY_REJECTED", "BLOCKED_KILL_SWITCH", "FAILED"}
        return redacted, is_error

    async def _tool_submit_training(self, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        payload = args.get("payload")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a JSON object.")

        target = str(args.get("target", "auto")).lower()
        if target not in ALLOWED_TRAINING_TARGETS:
            raise ValueError(
                f"Invalid target '{target}'. Must be one of: {', '.join(ALLOWED_TRAINING_TARGETS)}."
            )

        # Local static reverse-tunnel ban pre-check before touching the gateway.
        matched_tunnel = scan_payload_for_banned_tunnels(payload)
        if matched_tunnel is not None:
            return (
                {
                    "status": "POLICY_REJECTED",
                    "error_code": "TUNNEL_BANNED",
                    "matched_pattern": matched_tunnel,
                    "error_message": (
                        f"TUNNEL_BANNED: Reverse tunnel pattern '{matched_tunnel}' is strictly "
                        "prohibited on Kaggle/Colab (Lane B)."
                    ),
                },
                True,
            )

        preferred_provider_id: str | None = None
        required_provider_id: str | None = None
        if target in {"kaggle", "colab"}:
            preferred_provider_id = target
            required_provider_id = target

        body: dict[str, Any] = {
            "project_id": str(args.get("project_id", "3d-blender-studio")),
            "lane": "LANE_B",
            "execution_mode": "SINGLE_FASTEST",
            "task_type": str(args.get("task_type", "TRAIN_JOB")),
            "payload": payload,
            "privacy_level": str(args.get("privacy_level", "PUBLIC")),
            "commercial_flag": bool(args.get("commercial_flag", False)),
            "vram_min_gb": float(args.get("vram_min_gb", 0.0)),
            "fallback_policy": str(args.get("fallback_policy", "FAILOVER_TO_LOCAL")),
            "preferred_provider_id": preferred_provider_id,
            "required_provider_id": required_provider_id,
            "idempotency_key": args.get("idempotency_key"),
        }
        job = await self.gateway.request_json("POST", "/v1/jobs", json_body=body)
        redacted = redact_sensitive_value(job)
        status = str(redacted.get("status", "")) if isinstance(redacted, Mapping) else ""
        is_error = status in {"POLICY_REJECTED", "BLOCKED_KILL_SWITCH", "FAILED"}
        return redacted, is_error

    async def _tool_poll_job(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = args.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id must be a non-empty string.")

        raw_job = await self.gateway.request_json("GET", f"/v1/jobs/{quote(job_id.strip(), safe='')}")
        if not isinstance(raw_job, Mapping):
            return {"job_id": job_id.strip(), "raw": redact_sensitive_value(raw_job)}

        redacted_payload = redact_sensitive_value(raw_job.get("payload", {}))
        redacted_result = (
            redact_sensitive_value(raw_job.get("result"))
            if raw_job.get("result") is not None
            else None
        )
        redacted_attempts = redact_sensitive_value(raw_job.get("attempts", []))
        raw_error = raw_job.get("error_message")
        redacted_error = redact_sensitive_text(str(raw_error)) if raw_error is not None else None
        artifact_urls = _extract_artifact_urls(redacted_result)

        return {
            "job_id": raw_job.get("job_id", job_id.strip()),
            "parent_batch_id": raw_job.get("parent_batch_id"),
            "project_id": raw_job.get("project_id"),
            "lane": raw_job.get("lane"),
            "execution_mode": raw_job.get("execution_mode"),
            "task_type": raw_job.get("task_type"),
            "status": raw_job.get("status"),
            "selected_provider_id": raw_job.get("selected_provider_id"),
            "failover_chain": list(raw_job.get("failover_chain") or []),
            "artifact_urls": artifact_urls,
            "payload": redacted_payload,
            "result": redacted_result,
            "attempts": redacted_attempts,
            "error_message": redacted_error,
            "created_at": raw_job.get("created_at"),
            "started_at": raw_job.get("started_at"),
            "completed_at": raw_job.get("completed_at"),
            "updated_at": raw_job.get("updated_at"),
        }

    async def _tool_emergency_stop(self, args: dict[str, Any]) -> dict[str, Any]:
        scope = str(args.get("scope", "global")).lower()
        reason = str(args.get("reason", "MCP emergency stop triggered"))
        engaged = bool(args.get("engaged", True))

        if scope == "global":
            resp = await self.gateway.request_json(
                "POST",
                "/v1/settings/kill-switch",
                json_body={
                    "engaged": engaged,
                    "reason": reason,
                    "actor": "mcp_server",
                },
            )
            return {
                "scope": "global",
                "engaged": engaged,
                "reason": reason,
                "studio_settings": redact_sensitive_value(resp),
            }

        if scope == "provider":
            provider_id = args.get("provider_id")
            if not isinstance(provider_id, str) or not provider_id.strip():
                raise ValueError("provider_id is required when scope is 'provider'.")
            pid = provider_id.strip()
            resp = await self.gateway.request_json(
                "POST",
                f"/v1/providers/{quote(pid, safe='')}/trip",
                json_body={
                    "action": "trip",
                    "state": "MANUAL_RESET_REQUIRED",
                    "error_code": "MCP_EMERGENCY_STOP",
                    "error_message": reason,
                    "actor": "mcp_server",
                },
            )
            return {
                "scope": "provider",
                "provider_id": pid,
                "reason": reason,
                "breaker": redact_sensitive_value(resp),
            }

        raise ValueError(f"Invalid scope '{scope}'. Must be 'global' or 'provider'.")

    @staticmethod
    def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }


def create_http_mcp_app(handler: McpProtocolHandler, bearer_token: str) -> Any:
    """Create a loopback-only FastAPI Streamable HTTP MCP app guarded by Bearer token auth."""
    if not isinstance(bearer_token, str) or not bearer_token.strip():
        raise ValueError(
            "MCP_HTTP_TOKEN_REQUIRED: GPU_STUDIO_MCP_TOKEN must be set and non-empty "
            "for HTTP MCP transport."
        )
    expected_token_bytes = bearer_token.strip().encode("utf-8")

    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    http_app = FastAPI(
        title="Virtual GPU Studio MCP HTTP Transport",
        version=SERVER_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    async def handle_mcp_http(request: Any) -> Any:
        auth_header = request.headers.get("authorization", "")
        scheme, _, provided_token = auth_header.partition(" ")
        if (
            scheme.lower() != "bearer"
            or not provided_token
            or not hmac.compare_digest(provided_token.encode("utf-8"), expected_token_bytes)
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Unauthorized: invalid or missing Bearer token."},
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error: invalid JSON body."},
                },
            )

        response = await handler.handle_message(body)
        if response is None:
            return JSONResponse(status_code=202, content={"status": "accepted"})
        return JSONResponse(status_code=200, content=response)

    handle_mcp_http.__annotations__ = {"request": Request, "return": JSONResponse}
    http_app.add_api_route("/mcp", handle_mcp_http, methods=["POST"])

    return http_app


async def run_stdio_loop(handler: McpProtocolHandler) -> int:
    """Read newline-delimited JSON-RPC 2.0 requests from stdin and emit responses to stdout."""
    loop = asyncio.get_running_loop()

    while True:
        raw_line = await loop.run_in_executor(None, sys.stdin.readline)
        if not raw_line:
            return 0

        line = raw_line.strip()
        if not line:
            continue

        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err_frame = handler._jsonrpc_error(None, -32700, f"Parse error: {exc}")
            sys.stdout.write(json.dumps(err_frame, separators=(",", ":"), ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        response = await handler.handle_message(payload)
        if response is not None:
            sys.stdout.write(json.dumps(response, separators=(",", ":"), ensure_ascii=False) + "\n")
            sys.stdout.flush()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio_gpu_mcp",
        description="Native Antigravity MCP server for Virtual GPU Studio.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="MCP transport mode (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind host for HTTP transport (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8788,
        help="Port for HTTP transport (default: 8788).",
    )
    parser.add_argument(
        "--gateway-url",
        default=None,
        help="Virtual GPU Studio gateway URL (default: GPU_STUDIO_URL or http://127.0.0.1:8787).",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Optional X-API-Key header for gateway auth (default: GPU_STUDIO_API_KEY).",
    )
    parser.add_argument(
        "--mcp-token",
        default=None,
        help="Bearer token for HTTP MCP transport (default: GPU_STUDIO_MCP_TOKEN).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_stderr_logging()
    args = build_arg_parser().parse_args(argv)

    gateway = StudioGatewayClient(base_url=args.gateway_url, api_key=args.api_key)
    handler = McpProtocolHandler(gateway=gateway)

    if args.transport == "stdio":
        logger.info("Starting Virtual GPU Studio MCP server (stdio) -> %s", gateway.base_url)
        return asyncio.run(run_stdio_loop(handler))

    host = validate_loopback_host(args.host)
    token = args.mcp_token if args.mcp_token is not None else os.environ.get("GPU_STUDIO_MCP_TOKEN", "")
    http_app = create_http_mcp_app(handler, token)

    import uvicorn

    logger.info("Starting Virtual GPU Studio MCP server (http://%s:%d/mcp)", host, args.port)
    uvicorn.run(http_app, host=host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
