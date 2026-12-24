"""Hugging Face ZeroGPU adapter — strictly restricted to single public non-commercial DEMO_VIEW."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.base import (
    AdapterPolicyRejectedError,
    AdapterSoftCapError,
    AdapterTransientError,
    ProviderAdapter,
    classify_http_status_error,
)
from app.core.contracts import (
    ExecutionMode,
    JobSubmitRequest,
    PrivacyLevel,
    ProvenanceBadge,
    ProviderView,
    TaskType,
)
from app.core.metering import MeteringService
from app.db.repositories import StudioRepository

ZEROGPU_HARDWARE: dict[str, Any] = {
    "gpu_model": "NVIDIA RTX Pro 6000 Blackwell",
    "tiers": {"large": {"vram_gb": 48}, "xlarge": {"vram_gb": 96}},
    "min_pytorch": "2.7.1",
    "cuda_arch": "sm_120",
    "gradio_min": "4.0",
    "max_spaces": 2,
}

_LOCAL_HTTP_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})


def _validate_space_url(space_url: str) -> str:
    parsed = urlparse(space_url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        raise AdapterPolicyRejectedError(
            "hf_zerogpu",
            "INVALID_SPACE_URL",
            f"Invalid Gradio Space URL: '{space_url}'.",
        )
    if scheme == "https" or (scheme == "http" and host in _LOCAL_HTTP_HOSTS):
        return space_url
    raise AdapterPolicyRejectedError(
        "hf_zerogpu",
        "INSECURE_SPACE_URL",
        f"Gradio Space URL must use HTTPS (got scheme='{scheme}', host='{host}').",
    )


class HfZeroGpuAdapter(ProviderAdapter):
    """Demo-only adapter for Hugging Face ZeroGPU (NVIDIA RTX Pro 6000 Blackwell)."""

    provider_id = "hf_zerogpu"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = provider

        # 1. Hard-block fan-out and automated batch workloads
        if (
            ExecutionMode(req.execution_mode) == ExecutionMode.PARALLEL_FANOUT
            or bool(req.payload.get("batch"))
            or bool(req.payload.get("automated_batch"))
        ):
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "HF_ZEROGPU_BATCH_FORBIDDEN",
                "hf_zerogpu is strictly disabled for fan-out and automated batch jobs.",
            )

        # 2. Hard-block non-DEMO_VIEW tasks
        if TaskType(req.task_type) != TaskType.DEMO_VIEW:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "ZEROGPU_DEMO_ONLY",
                f"hf_zerogpu only accepts DEMO_VIEW tasks (got '{req.task_type}').",
            )

        # 3. Hard-block commercial workloads
        if req.commercial_flag:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "COMMERCIAL_POLICY_BLOCKED",
                "hf_zerogpu prohibits commercial workloads.",
            )

        # 4. Hard-block PRIVATE_SENSITIVE workloads
        if PrivacyLevel(req.privacy_level) == PrivacyLevel.PRIVATE_SENSITIVE:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PRIVACY_POLICY_BLOCKED",
                "hf_zerogpu prohibits PRIVATE_SENSITIVE data.",
            )

        # 5. Enforce rolling 24h hf_zerogpu_minutes soft cap (4.5 / 5.0 min)
        est_min = max(0.0, float(req.payload.get("estimated_minutes", req.payload.get("gpu_minutes", 0.5))))
        quota = self.repo.get_quota("hf_zerogpu_minutes")
        if quota is not None and quota.soft_stop_limit > 0.0 and (
            quota.effective_used >= quota.soft_stop_limit
            or quota.effective_used + est_min > quota.soft_stop_limit
        ):
            raise AdapterSoftCapError(
                self.provider_id,
                "HF_ZEROGPU_SOFT_CAP_REACHED",
                f"hf_zerogpu quota hf_zerogpu_minutes would exceed soft cap "
                f"({quota.effective_used:.2f} + {est_min:.2f} > {quota.soft_stop_limit:.2f} min).",
            )

        space_url_raw = req.payload.get("space_url")
        space_response: dict[str, Any] | None = None
        if isinstance(space_url_raw, str) and space_url_raw.strip():
            space_url = _validate_space_url(space_url_raw.strip())
            gradio_payload = req.payload.get("gradio_data")
            body: dict[str, Any] = (
                {"data": gradio_payload} if isinstance(gradio_payload, list) else {"data": []}
            )
            try:
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=self.timeout_seconds,
                ) as client:
                    resp = await client.post(space_url, json=body)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                raise AdapterTransientError(
                    self.provider_id,
                    "NETWORK_ERROR",
                    f"Hugging Face ZeroGPU Space request failed: {exc}",
                ) from exc

            if resp.status_code >= 400:
                raise classify_http_status_error(
                    self.provider_id, resp.status_code, resp.text, resp.headers
                )
            space_response = resp.json() if resp.content else {}

        if quota is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="hf_zerogpu_minutes",
                raw_quantity=est_min,
                unit="gpu_minutes",
                job_id=job_id,
                attempt_id=attempt_id,
                safety_multiplier=1.0,
                notes="HF ZeroGPU interactive demo view",
            )

        cleaned_space_url = (
            space_url_raw.strip() if isinstance(space_url_raw, str) and space_url_raw.strip() else None
        )
        return {
            "provider_id": self.provider_id,
            "mode": "ZEROGPU_SPACE_VIEWER" if space_response is not None else "ZEROGPU_VIEWER_SPEC",
            "hardware": ZEROGPU_HARDWARE,
            "space_url": cleaned_space_url,
            "space_response": space_response,
            "gpu_minutes_used": est_min,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
