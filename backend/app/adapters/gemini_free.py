"""Google AI Studio (Gemini Free Tier) adapter with strict privacy gate and header-only auth."""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.adapters.base import (
    AdapterCredentialsMissingError,
    AdapterPolicyRejectedError,
    AdapterTransientError,
    ProviderAdapter,
    classify_http_status_error,
)
from app.core.contracts import JobSubmitRequest, PrivacyLevel, ProvenanceBadge, ProviderView
from app.core.metering import MeteringService
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository

DEFAULT_GEMINI_MODEL = "gemini-2.0-flash"
_MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


class GeminiFreeAdapter(ProviderAdapter):
    """Bucket 1 Zero-Card adapter for Gemini Free Tier.

    Hard-blocks PRIVATE_SENSITIVE jobs before reading credentials or making HTTP calls,
    and passes API keys solely in the x-goog-api-key header (never URL query strings).
    """

    provider_id = "gemini_free"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        secret_store: SecretStore | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.secret_store = secret_store or SecretStore()
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        # Hard privacy gate FIRST — before reading SecretStore or opening any HTTP client.
        if PrivacyLevel(req.privacy_level) == PrivacyLevel.PRIVATE_SENSITIVE:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PRIVACY_POLICY_BLOCKED",
                "Gemini Free Tier is hard-blocked for PRIVATE_SENSITIVE jobs "
                "(non-EEA data may be used for training/review).",
            )

        _ = provider
        api_key = self.secret_store.get_secret("GEMINI_API_KEY")
        if not api_key:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "CREDENTIALS_MISSING",
                "GEMINI_API_KEY must be configured in SecretStore.",
            )

        model = str(req.payload.get("model") or DEFAULT_GEMINI_MODEL).strip()
        if ".." in model or not _MODEL_ID_PATTERN.fullmatch(model):
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "INVALID_MODEL_ID",
                f"Rejected unsafe or malformed Gemini model identifier: '{model[:64]}'.",
            )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

        if isinstance(req.payload.get("contents"), list):
            body: dict[str, Any] = {"contents": req.payload["contents"]}
        else:
            prompt = str(req.payload.get("prompt", ""))
            body = {"contents": [{"parts": [{"text": prompt}]}]}

        # Auth header ONLY — never append ?key=... to the URL
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                timeout=self.timeout_seconds,
            ) as client:
                resp = await client.post(url, json=body, headers=headers)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            raise AdapterTransientError(
                self.provider_id,
                "NETWORK_ERROR",
                f"Gemini Free request failed: {exc}",
            ) from exc

        if resp.status_code >= 400:
            raise classify_http_status_error(self.provider_id, resp.status_code, resp.text, resp.headers)

        data: dict[str, Any] = resp.json() if resp.content else {}

        if self.repo.get_quota("gemini_daily_requests") is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="gemini_daily_requests",
                raw_quantity=1.0,
                unit="requests",
                job_id=job_id,
                attempt_id=attempt_id,
                safety_multiplier=1.0,
                notes="Gemini Free public request",
            )

        return {
            "provider_id": self.provider_id,
            "model": model,
            "response": data,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
