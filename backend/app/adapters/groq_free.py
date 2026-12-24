"""Groq Free Tier adapter parsing live x-ratelimit-* headers on EVERY HTTP response."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from app.adapters.base import (
    AdapterCredentialsMissingError,
    AdapterTransientError,
    ProviderAdapter,
    classify_http_status_error,
)
from app.core.breaker import CircuitBreakerService
from app.core.contracts import (
    JobSubmitRequest,
    ProvenanceBadge,
    ProviderView,
    TelemetryEventType,
)
from app.core.secrets import SecretStore
from app.core.ws_bus import TelemetryBus
from app.db.repositories import StudioRepository

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "llama-3.1-8b-instant"


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for k, v in headers.items():
        if k.lower() == target:
            return str(v).strip()
    return None


def _to_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_groq_ratelimit_headers(headers: Mapping[str, str]) -> dict[str, Any]:
    """Extract live Groq x-ratelimit-* headers into a typed dictionary."""
    return {
        "remaining_requests": _to_float(_get_header_ci(headers, "x-ratelimit-remaining-requests")),
        "limit_requests": _to_float(_get_header_ci(headers, "x-ratelimit-limit-requests")),
        "remaining_tokens": _to_float(_get_header_ci(headers, "x-ratelimit-remaining-tokens")),
        "limit_tokens": _to_float(_get_header_ci(headers, "x-ratelimit-limit-tokens")),
        "reset_requests": _get_header_ci(headers, "x-ratelimit-reset-requests"),
        "reset_tokens": _get_header_ci(headers, "x-ratelimit-reset-tokens"),
    }


class GroqFreeAdapter(ProviderAdapter):
    """Bucket 1 Zero-Card adapter for Groq Free Tier with live rate-limit header syncing."""

    provider_id = "groq_free"

    def __init__(
        self,
        repo: StudioRepository,
        breaker: CircuitBreakerService,
        ws_bus: TelemetryBus,
        secret_store: SecretStore | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.repo = repo
        self.breaker = breaker
        self.ws_bus = ws_bus
        self.secret_store = secret_store or SecretStore()
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def _sync_live_headers(
        self,
        parsed: dict[str, Any],
        *,
        job_id: str,
        http_status: int,
    ) -> None:
        remaining_requests = parsed.get("remaining_requests")
        if remaining_requests is None:
            return
        if self.repo.get_quota("groq_daily_requests") is None:
            return

        quota = self.repo.set_live_api_remaining("groq_daily_requests", float(remaining_requests))
        self.repo.update_provider_badge(self.provider_id, ProvenanceBadge.LIVE_PROVIDER_API)
        payload = {
            **quota.model_dump(mode="json"),
            "provenance_badge": ProvenanceBadge.LIVE_PROVIDER_API.value,
            "http_status": http_status,
            "ratelimit_headers": parsed,
        }
        await self.ws_bus.emit(
            TelemetryEventType.QUOTA_UPDATED,
            payload,
            provider_id=self.provider_id,
            job_id=job_id,
        )

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = attempt_id
        api_key = self.secret_store.get_secret("GROQ_API_KEY")
        if not api_key:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "CREDENTIALS_MISSING",
                "GROQ_API_KEY must be configured in SecretStore.",
            )

        model = str(req.payload.get("model") or DEFAULT_GROQ_MODEL)
        messages = (
            req.payload["messages"]
            if isinstance(req.payload.get("messages"), list)
            else [{"role": "user", "content": str(req.payload.get("prompt", ""))}]
        )
        body: dict[str, Any] = {"model": model, "messages": messages}
        if "temperature" in req.payload:
            body["temperature"] = req.payload["temperature"]
        if "max_tokens" in req.payload:
            body["max_tokens"] = req.payload["max_tokens"]

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                timeout=self.timeout_seconds,
            ) as client:
                resp = await client.post(GROQ_CHAT_COMPLETIONS_URL, json=body, headers=headers)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            raise AdapterTransientError(
                self.provider_id,
                "NETWORK_ERROR",
                f"Groq Free request failed: {exc}",
            ) from exc

        # ALWAYS parse and persist live x-ratelimit-* headers on BOTH 200 and error responses (e.g., 429)
        parsed_headers = parse_groq_ratelimit_headers(resp.headers)
        await self._sync_live_headers(parsed_headers, job_id=job_id, http_status=resp.status_code)

        if resp.status_code >= 400:
            raise classify_http_status_error(self.provider_id, resp.status_code, resp.text, resp.headers)

        data: dict[str, Any] = resp.json() if resp.content else {}

        limit_requests = parsed_headers.get("limit_requests")
        remaining_requests = parsed_headers.get("remaining_requests")
        if (
            limit_requests is not None
            and limit_requests > 0
            and remaining_requests is not None
        ):
            used_ratio = (limit_requests - remaining_requests) / limit_requests
            if used_ratio >= provider.settings.soft_cap_pct:
                await self.breaker.trip_soft_cap(
                    self.provider_id,
                    (
                        f"Groq live remaining requests {remaining_requests:.0f}/{limit_requests:.0f} "
                        f"crossed soft cap ({provider.settings.soft_cap_pct * 100:.0f}% used)."
                    ),
                )

        return {
            "provider_id": self.provider_id,
            "model": model,
            "response": data,
            "ratelimit_headers": parsed_headers,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LIVE_PROVIDER_API.value,
        }
