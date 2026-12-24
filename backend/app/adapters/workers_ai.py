"""Cloudflare Workers AI adapter using direct REST endpoint ONLY (preserves ZDR, no AI Gateway)."""

from __future__ import annotations

from typing import Any

import httpx

from app.adapters.base import (
    AdapterCredentialsMissingError,
    AdapterPolicyRejectedError,
    AdapterSoftCapError,
    AdapterTransientError,
    ProviderAdapter,
    classify_http_status_error,
)
from app.core.contracts import JobSubmitRequest, ProvenanceBadge, ProviderView
from app.core.metering import MeteringService
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository

DEFAULT_WORKERS_AI_MODEL = "@cf/meta/llama-3.1-8b-instruct"
FORBIDDEN_GATEWAY_HOST = "gateway.ai.cloudflare.com"


def _build_direct_rest_url(account_id: str, model: str, *, override_base_url: str | None = None) -> str:
    if override_base_url is not None and FORBIDDEN_GATEWAY_HOST in override_base_url.lower():
        raise AdapterPolicyRejectedError(
            "workers_ai",
            "ZDR_GATEWAY_FORBIDDEN",
            f"Cloudflare AI Gateway ('{FORBIDDEN_GATEWAY_HOST}') is strictly forbidden to preserve ZDR.",
        )
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    if FORBIDDEN_GATEWAY_HOST in url.lower():
        raise AdapterPolicyRejectedError(
            "workers_ai",
            "ZDR_GATEWAY_FORBIDDEN",
            f"Cloudflare AI Gateway ('{FORBIDDEN_GATEWAY_HOST}') is strictly forbidden to preserve ZDR.",
        )
    return url


class WorkersAiAdapter(ProviderAdapter):
    """Bucket 1 Zero-Card adapter for Cloudflare Workers AI direct REST (ZDR-safe)."""

    provider_id = "workers_ai"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        secret_store: SecretStore | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
        base_url: str | None = None,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.secret_store = secret_store or SecretStore()
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = provider
        # Explicit ZDR check before any credential lookup or network IO
        override_url = req.payload.get("endpoint_url") or req.payload.get("base_url") or self.base_url
        if override_url is not None and FORBIDDEN_GATEWAY_HOST in str(override_url).lower():
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "ZDR_GATEWAY_FORBIDDEN",
                f"Cloudflare AI Gateway ('{FORBIDDEN_GATEWAY_HOST}') is strictly forbidden to preserve ZDR.",
            )

        quota = self.repo.get_quota("workers_ai_neurons")
        if (
            quota is not None
            and quota.soft_stop_limit > 0.0
            and quota.effective_used >= quota.soft_stop_limit
        ):
            raise AdapterSoftCapError(
                self.provider_id,
                "SOFT_CAP_REACHED",
                (
                    f"workers_ai_neurons reached soft cap: "
                    f"{quota.effective_used:.1f} >= {quota.soft_stop_limit:.1f} neurons."
                ),
            )

        account_id = self.secret_store.get_secret("CLOUDFLARE_ACCOUNT_ID")
        api_token = self.secret_store.get_secret("CLOUDFLARE_WORKERS_AI_TOKEN")
        if not account_id or not api_token:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "CREDENTIALS_MISSING",
                "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_WORKERS_AI_TOKEN must be configured in SecretStore.",
            )

        model = str(req.payload.get("model") or DEFAULT_WORKERS_AI_MODEL)
        url = _build_direct_rest_url(account_id, model, override_base_url=override_url)

        prompt = str(req.payload.get("prompt", ""))
        body: dict[str, Any] = (
            dict(req.payload["messages_body"])
            if isinstance(req.payload.get("messages_body"), dict)
            else {"prompt": prompt}
        )
        if "messages" in req.payload and "messages" not in body:
            body = {"messages": req.payload["messages"]}

        headers = {
            "Authorization": f"Bearer {api_token}",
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
                f"Workers AI direct REST request failed: {exc}",
            ) from exc

        if resp.status_code >= 400:
            raise classify_http_status_error(self.provider_id, resp.status_code, resp.text, resp.headers)

        data: dict[str, Any] = resp.json() if resp.content else {}
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        if req.payload.get("estimated_neurons") is not None:
            neurons_used = float(req.payload["estimated_neurons"])
        elif usage.get("neurons") is not None:
            neurons_used = float(usage["neurons"])
        else:
            neurons_used = max(10.0, len(prompt) / 4.0)

        if quota is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="workers_ai_neurons",
                raw_quantity=neurons_used,
                unit="neurons",
                job_id=job_id,
                attempt_id=attempt_id,
                safety_multiplier=1.0,
                notes="Cloudflare Workers AI direct REST (ZDR)",
            )

        return {
            "provider_id": self.provider_id,
            "model": model,
            "endpoint_kind": "direct_rest_no_gateway",
            "zdr_verified": True,
            "neurons_used": neurons_used,
            "response": data,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
