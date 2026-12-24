"""FastAPI application factory and WebSocket telemetry entrypoint."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.adapters.beam_cloud import BeamCloudAdapter
from app.adapters.colab_runner import ColabRunnerAdapter
from app.adapters.gemini_free import GeminiFreeAdapter
from app.adapters.groq_free import GroqFreeAdapter
from app.adapters.hf_zerogpu import HfZeroGpuAdapter
from app.adapters.kaggle_batch import KaggleBatchAdapter
from app.adapters.local_cpu import LocalCpuAdapter
from app.adapters.modal_starter import ModalStarterAdapter
from app.adapters.workers_ai import WorkersAiAdapter
from app.api import (
    routes_alerts,
    routes_chaos,
    routes_health,
    routes_jobs,
    routes_live,
    routes_mcp,
    routes_projects,
    routes_providers,
    routes_settings,
    routes_vault,
)
from app.api.routes_projects import is_allowed_loopback_origin
from app.config import STUDIO_VERSION, Settings, get_settings
from app.core.alerts import AlertService
from app.core.breaker import CircuitBreakerService
from app.core.chaos import ChaosRegistry
from app.core.metering import MeteringService
from app.core.policy import PolicyEngine
from app.core.router import GatewayRouter
from app.core.secrets import SecretStore
from app.core.ws_bus import TelemetryBus
from app.db.database import init_db
from app.db.repositories import StudioRepository
from app.storage.b2_private import B2PrivateStore
from app.storage.cloudflare_r2 import CloudflareR2Store
from app.storage.local_cas import LocalCasStore


def create_app(
    db_path: str | Path | None = None,
    settings: Settings | None = None,
    *,
    register_adapters: bool = True,
    secret_store: SecretStore | None = None,
    http_transports: dict[str, Any] | None = None,
    b2_s3_client: Any = None,
    r2_s3_client: Any = None,
    vault_dir: str | Path | None = None,
    kaggle_cli_runner: Any = None,
    kaggle_watchdog_seconds: float | None = None,
    kaggle_poll_interval_seconds: float | None = None,
    kaggle_work_dir: str | Path | None = None,
    colab_output_dir: str | Path | None = None,
    uvx_probe: Any = None,
    probe_transports: dict[str, Any] | None = None,
    antigravity_mcp_config_path: str | Path | None = None,
) -> FastAPI:
    """Create a configured, isolated FastAPI control-plane instance."""
    resolved_settings = settings or get_settings()
    resolved_db_path = Path(db_path) if db_path is not None else Path(resolved_settings.studio_db_path)
    resolved_vault_dir = (
        Path(vault_dir) if vault_dir is not None else Path(resolved_settings.studio_vault_dir)
    )

    init_db(resolved_db_path, settings=resolved_settings)

    repo = StudioRepository(resolved_db_path)
    secrets = secret_store or SecretStore()
    ws_bus = TelemetryBus()
    alerts = AlertService(repo=repo, ws_bus=ws_bus, settings=resolved_settings)
    breaker = CircuitBreakerService(repo=repo, alerts=alerts, ws_bus=ws_bus)
    metering = MeteringService(repo=repo, breaker=breaker, alerts=alerts, ws_bus=ws_bus)
    policy = PolicyEngine(repo=repo, breaker=breaker)
    chaos = ChaosRegistry()
    gateway_router = GatewayRouter(
        repo=repo,
        policy=policy,
        breaker=breaker,
        metering=metering,
        alerts=alerts,
        ws_bus=ws_bus,
        chaos=chaos,
    )

    local_cas = LocalCasStore(
        repo=repo,
        vault_dir=resolved_vault_dir,
        secret_store=secrets,
        port=resolved_settings.studio_port,
    )
    b2_private = B2PrivateStore(
        repo=repo,
        secret_store=secrets,
        settings=resolved_settings,
        breaker=breaker,
        metering=metering,
        s3_client=b2_s3_client,
    )
    cloudflare_r2 = CloudflareR2Store(
        repo=repo,
        secret_store=secrets,
        settings=resolved_settings,
        breaker=breaker,
        metering=metering,
        s3_client=r2_s3_client,
    )
    vault_stores = {
        "local_cas": local_cas,
        "b2_private": b2_private,
        "cloudflare_r2": cloudflare_r2,
    }

    adapters: dict[str, Any] = {}
    if register_adapters:
        transports = http_transports or {}
        adapter_instances = [
            LocalCpuAdapter(settings=resolved_settings),
            WorkersAiAdapter(
                repo=repo,
                metering=metering,
                secret_store=secrets,
                transport=transports.get("workers_ai"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
            GroqFreeAdapter(
                repo=repo,
                breaker=breaker,
                ws_bus=ws_bus,
                secret_store=secrets,
                transport=transports.get("groq_free"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
            GeminiFreeAdapter(
                repo=repo,
                metering=metering,
                secret_store=secrets,
                transport=transports.get("gemini_free"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
            ModalStarterAdapter(
                repo=repo,
                metering=metering,
                secret_store=secrets,
                settings=resolved_settings,
                transport=transports.get("modal"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
            BeamCloudAdapter(
                repo=repo,
                metering=metering,
                secret_store=secrets,
                settings=resolved_settings,
                allow_verified_zero_dollar_plan=False,
                transport=transports.get("beam"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
            KaggleBatchAdapter(
                repo=repo,
                breaker=breaker,
                metering=metering,
                alerts=alerts,
                settings=resolved_settings,
                cli_runner=kaggle_cli_runner,
                work_dir=kaggle_work_dir,
                queued_watchdog_seconds=kaggle_watchdog_seconds,
                poll_interval_seconds=kaggle_poll_interval_seconds,
            ),
            ColabRunnerAdapter(
                repo=repo,
                metering=metering,
                settings=resolved_settings,
                output_dir=colab_output_dir,
                uvx_probe=uvx_probe,
            ),
            HfZeroGpuAdapter(
                repo=repo,
                metering=metering,
                transport=transports.get("hf_zerogpu"),
                timeout_seconds=resolved_settings.adapter_http_timeout_seconds,
            ),
        ]
        for adapter in adapter_instances:
            gateway_router.register_runner(adapter.provider_id, adapter.execute)
            adapters[adapter.provider_id] = adapter

    application = FastAPI(
        title="Virtual GPU Studio & Compute Gateway",
        version=STUDIO_VERSION,
        description="Free-Tier-Only Virtual GPU Studio & Compute Gateway Control Plane.",
    )
    @application.middleware("http")
    async def api_key_auth_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if path.startswith("/v1/") and path != "/v1/health" and request.method != "OPTIONS":
            is_mcp_bridge_call = request.headers.get("x-mcp-bridge") == "1"
            is_mcp_control_route = path.startswith("/v1/mcp/")

            if is_mcp_bridge_call and not is_mcp_control_route:
                studio_settings = request.app.state.repo.get_studio_settings()
                if not studio_settings.mcp_bridge_enabled:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "MCP_BRIDGE_PAUSED: Antigravity bridge is paused in GPU Studio."},
                    )

            raw_key = request.headers.get("x-api-key")
            if raw_key is None:
                auth_header = request.headers.get("authorization", "")
                if auth_header.lower().startswith("bearer "):
                    raw_key = auth_header[7:].strip()
            if raw_key is not None:
                key_info = request.app.state.repo.verify_project_api_key(raw_key)
                if key_info is not None:
                    proj = request.app.state.repo.get_project(key_info["project_id"])
                    if proj is None or not proj.active:
                        return JSONResponse(
                            status_code=403,
                            content={
                                "detail": (
                                    f"PROJECT_DISCONNECTED: Website/app '{key_info['project_id']}' "
                                    "is currently disconnected in GPU Studio."
                                )
                            },
                        )
                    request.state.api_key_info = key_info
                else:
                    mcp_hash = request.app.state.secrets.get_secret("ANTIGRAVITY_MCP_API_KEY_HASH")
                    candidate_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
                    if mcp_hash and hmac.compare_digest(candidate_hash, mcp_hash):
                        studio_settings = request.app.state.repo.get_studio_settings()
                        if not studio_settings.mcp_bridge_enabled and not is_mcp_control_route:
                            return JSONResponse(
                                status_code=403,
                                content={
                                    "detail": "MCP_BRIDGE_PAUSED: Antigravity bridge is paused in GPU Studio."
                                },
                            )
                        request.state.api_key_info = {
                            "key_id": "mcp_bridge",
                            "project_id": "__antigravity_mcp__",
                            "scopes": ["mcp:bridge"],
                        }
                    else:
                        return JSONResponse(
                            status_code=401,
                            content={"detail": "Invalid or revoked API key."},
                        )
            elif request.app.state.settings.studio_require_api_key:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Missing X-API-Key header."},
                )

            if is_mcp_bridge_call and not is_mcp_control_route:
                from app.db.database import utc_now_iso

                request.app.state.repo.update_studio_settings(last_mcp_activity_at=utc_now_iso())
        return await call_next(request)

    class DynamicLoopbackCORSMiddleware(BaseHTTPMiddleware):
        _STATIC_UI_ORIGINS = frozenset({"http://127.0.0.1:5173", "http://localhost:5173"})

        @staticmethod
        def _is_origin_allowed(request: Request, origin: str | None) -> bool:
            if not origin or not is_allowed_loopback_origin(origin):
                return False
            normalized = origin.strip().rstrip("/")
            if normalized in DynamicLoopbackCORSMiddleware._STATIC_UI_ORIGINS:
                return True
            active_origins = {
                p.local_origin.rstrip("/")
                for p in request.app.state.repo.list_projects()
                if p.active and p.local_origin
            }
            return normalized in active_origins

        async def dispatch(self, request: Request, call_next: Any) -> Any:
            origin = request.headers.get("origin")
            allowed = self._is_origin_allowed(request, origin)

            if request.method == "OPTIONS" and origin:
                headers = {}
                if allowed:
                    headers = {
                        "Access-Control-Allow-Origin": origin,
                        "Access-Control-Allow-Credentials": "true",
                        "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type, Authorization, X-API-Key",
                        "Vary": "Origin",
                    }
                return JSONResponse(status_code=200 if allowed else 400, content={}, headers=headers)

            response = await call_next(request)
            if allowed and origin:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Credentials"] = "true"
                response.headers["Vary"] = "Origin"
            return response

    application.add_middleware(DynamicLoopbackCORSMiddleware)

    application.state.settings = resolved_settings
    application.state.db_path = resolved_db_path
    application.state.repo = repo
    application.state.secrets = secrets
    application.state.vault_stores = vault_stores
    application.state.adapters = adapters
    application.state.probe_transports = probe_transports or {}
    application.state.antigravity_mcp_config_path = (
        str(antigravity_mcp_config_path) if antigravity_mcp_config_path is not None else None
    )
    application.state.ws_bus = ws_bus
    application.state.alerts = alerts
    application.state.breaker = breaker
    application.state.metering = metering
    application.state.policy = policy
    application.state.chaos = chaos
    application.state.router = gateway_router

    application.include_router(routes_health.router)
    application.include_router(routes_providers.router)
    application.include_router(routes_jobs.router)
    application.include_router(routes_alerts.router)
    application.include_router(routes_alerts.audit_router)
    application.include_router(routes_settings.router)
    application.include_router(routes_vault.router)
    application.include_router(routes_projects.router)
    application.include_router(routes_chaos.router)
    application.include_router(routes_mcp.router)
    application.include_router(routes_live.router)

    @application.websocket("/ws/telemetry")
    async def ws_telemetry(websocket: WebSocket) -> None:
        bus: TelemetryBus = application.state.ws_bus
        await bus.connect(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            bus.disconnect(websocket)
        except Exception:
            bus.disconnect(websocket)

    return application


app = create_app()
