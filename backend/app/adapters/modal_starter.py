"""Modal Starter adapter (Bucket 2 Card-Verified, Functions/Sandboxes ONLY, $27 soft cap)."""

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
from app.config import Settings
from app.core.contracts import JobSubmitRequest, ProvenanceBadge, ProviderView
from app.core.metering import MeteringService
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from workers.common.envelope import ArtifactRef, build_worker_envelope

_REGION_PIN_KEYS: tuple[str, ...] = ("region", "modal_region", "pin_region", "cloud_region")
_MODEL_API_PATH_MARKERS: tuple[str, ...] = ("/v1/chat/completions", "/v1/models")


def _find_pinned_modal_region(data: Any) -> str | None:
    """Recursively detect non-empty, non-'auto' region pinning keys in payload dicts/lists."""
    if isinstance(data, dict):
        for k, v in data.items():
            if str(k).lower() in _REGION_PIN_KEYS and v is not None:
                cleaned = str(v).strip()
                if cleaned and cleaned.lower() != "auto":
                    return f"{k}='{cleaned}'"
            nested = _find_pinned_modal_region(v)
            if nested is not None:
                return nested
    elif isinstance(data, (list, tuple)):
        for item in data:
            nested = _find_pinned_modal_region(item)
            if nested is not None:
                return nested
    return None


def _assert_not_model_api_url(provider_id: str, url: str) -> None:
    lowered = url.lower()
    if any(marker in lowered for marker in _MODEL_API_PATH_MARKERS):
        raise AdapterPolicyRejectedError(
            provider_id,
            "MODAL_MODEL_API_FORBIDDEN",
            f"Modal Model API endpoint '{url}' is strictly prohibited; "
            "use Functions/Sandboxes only.",
        )


def _parse_input_artifacts(payload: dict[str, Any]) -> list[ArtifactRef]:
    raw_items = payload.get("input_artifacts")
    if not isinstance(raw_items, list):
        return []
    return [ArtifactRef.model_validate(item) for item in raw_items]


class ModalStarterAdapter(ProviderAdapter):
    """Bucket 2 Card-Verified adapter for Modal Starter Functions/Sandboxes.

    Enforces:
    - Bucket 2 governance gate (strict_no_card_mode=false, portal_spend_limit_confirmed, enabled)
    - Functions/Sandboxes ONLY (blocks Modal Model APIs)
    - No region pinning (blocks non-auto region overrides)
    - $27.00/mo pre-flight soft-cap check and post-call full-duration billing (1.15x safety multiplier)
    """

    provider_id = "modal"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        secret_store: SecretStore | None = None,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
        endpoint_url: str | None = None,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.secret_store = secret_store or SecretStore()
        self.settings = settings
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.endpoint_url = endpoint_url

    def _resolve_endpoint_url(self, req: JobSubmitRequest) -> str:
        raw = (
            req.payload.get("endpoint_url")
            or req.payload.get("target_url")
            or self.endpoint_url
            or (self.settings.modal_endpoint_url if self.settings is not None else "")
            or ""
        )
        return str(raw).strip()

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        # 1. Bucket 2 governance gate (before credentials or HTTP)
        studio_settings = self.repo.get_studio_settings()
        if studio_settings.strict_no_card_mode:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "STRICT_NO_CARD_MODE_LOCKED",
                "Modal Starter (Bucket 2 Card-Verified) is locked while strict_no_card_mode is enabled.",
            )
        if not provider.settings.portal_spend_limit_confirmed:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PORTAL_SPEND_LIMIT_UNCONFIRMED",
                "Confirm the Modal Starter portal spend limit ($0 extra beyond credits) before routing.",
            )
        if not provider.settings.enabled:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PROVIDER_DISABLED",
                "Modal Starter provider is disabled.",
            )

        # 2. Functions/Sandboxes ONLY gate (reject Modal Model APIs)
        exec_surface = str(req.payload.get("execution_surface", "function")).strip().lower()
        if exec_surface == "model_api" or req.payload.get("modal_model_api") is True:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "MODAL_MODEL_API_FORBIDDEN",
                "Modal Model APIs are strictly forbidden; use Modal Functions/Sandboxes only.",
            )

        # 3. Region-pinning gate (recursively reject any non-empty, non-"auto" region override)
        pinned = _find_pinned_modal_region(req.payload)
        if pinned is not None:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "MODAL_REGION_PINNING_BLOCKED",
                f"Modal region pinning ({pinned}) is blocked to avoid surcharge multipliers.",
            )

        # 4. Endpoint URL check against Modal Model API URLs
        endpoint_url = self._resolve_endpoint_url(req)
        if endpoint_url:
            _assert_not_model_api_url(self.provider_id, endpoint_url)

        # 5. Pre-flight $27.00 soft-cap check on modal_monthly_usd
        gpu_tier = str(req.payload.get("gpu_tier", "T4")).strip().upper()
        cpu_cores = float(req.payload.get("cpu_cores", 2.0))
        ram_gib = float(req.payload.get("ram_gib", 4.0))
        safety_multiplier = provider.settings.cost_safety_multiplier

        projected_billed_usd = 0.0
        if req.payload.get("estimated_usd_equiv") is not None:
            projected_billed_usd = max(0.0, float(req.payload["estimated_usd_equiv"]))
        elif req.payload.get("estimated_gpu_seconds") is not None:
            est_seconds = max(0.0, float(req.payload["estimated_gpu_seconds"]))
            _, projected_billed_usd = self.metering.calculate_modal_cost(
                gpu_tier,
                est_seconds,
                cpu_cores=cpu_cores,
                cpu_seconds=est_seconds,
                ram_gib=ram_gib,
                ram_seconds=est_seconds,
                safety_multiplier=safety_multiplier,
            )

        quota = self.repo.get_quota("modal_monthly_usd")
        if (
            quota is not None
            and quota.soft_stop_limit > 0.0
            and (
                quota.effective_used >= quota.soft_stop_limit
                or (
                    projected_billed_usd > 0.0
                    and (quota.effective_used + projected_billed_usd) > quota.soft_stop_limit
                )
            )
        ):
            raise AdapterSoftCapError(
                self.provider_id,
                "SOFT_CAP_REACHED",
                (
                    f"modal_monthly_usd pre-flight soft cap reached: "
                    f"used=${quota.effective_used:.4f}, projected=${projected_billed_usd:.4f}, "
                    f"limit=${quota.soft_stop_limit:.2f}."
                ),
            )

        # 6. Build SHA-256 verified portable WorkerJobEnvelope
        try:
            input_artifacts = _parse_input_artifacts(req.payload)
        except ValueError as exc:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "INVALID_ARTIFACT_REF",
                str(exc),
            ) from exc

        envelope = build_worker_envelope(
            job_id=job_id,
            attempt_id=attempt_id,
            project_id=req.project_id,
            provider_id=self.provider_id,
            task_type=str(req.task_type),
            payload=req.payload,
            input_artifacts=input_artifacts,
            gpu_tier=gpu_tier,
            cpu_cores=cpu_cores,
            ram_gib=ram_gib,
        )

        # 7. Read credentials from SecretStore (never put tokens in URL)
        token_id = self.secret_store.get_secret("MODAL_TOKEN_ID")
        token_secret = self.secret_store.get_secret("MODAL_TOKEN_SECRET")
        if not token_id or not token_secret:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "CREDENTIALS_MISSING",
                "MODAL_TOKEN_ID and MODAL_TOKEN_SECRET must be configured in SecretStore.",
            )

        if not endpoint_url:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "ENDPOINT_MISSING",
                "modal_endpoint_url must be configured before invoking ModalStarterAdapter.",
            )

        headers = {
            "Authorization": f"Bearer {token_id}:{token_secret}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                timeout=self.timeout_seconds,
            ) as client:
                resp = await client.post(
                    endpoint_url,
                    json=envelope.model_dump(mode="json"),
                    headers=headers,
                )
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            raise AdapterTransientError(
                self.provider_id,
                "NETWORK_ERROR",
                f"Modal Starter worker request failed: {exc}",
            ) from exc

        if resp.status_code >= 400:
            raise classify_http_status_error(self.provider_id, resp.status_code, resp.text, resp.headers)

        data: dict[str, Any] = resp.json() if resp.content else {}
        wall_seconds = max(0.0, float(data.get("wall_seconds", 0.0) or 0.0))
        cold_start_seconds = max(0.0, float(data.get("cold_start_seconds", 0.0) or 0.0))
        keep_warm_seconds = max(0.0, float(data.get("keep_warm_seconds", 0.0) or 0.0))
        actual_gpu_tier = str(data.get("gpu_tier") or gpu_tier).strip().upper()
        actual_cpu_cores = max(0.0, float(data.get("cpu_cores", cpu_cores) or 0.0))
        actual_ram_gib = max(0.0, float(data.get("ram_gib", ram_gib) or 0.0))

        total_seconds = wall_seconds + cold_start_seconds + keep_warm_seconds
        raw_usd, billed_usd = self.metering.calculate_modal_cost(
            actual_gpu_tier,
            total_seconds,
            cpu_cores=actual_cpu_cores,
            cpu_seconds=total_seconds,
            ram_gib=actual_ram_gib,
            ram_seconds=total_seconds,
            safety_multiplier=safety_multiplier,
        )

        soft_cap_locked_after_call = False
        if quota is not None:
            quota_after = await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="modal_monthly_usd",
                raw_quantity=raw_usd,
                unit="usd",
                job_id=job_id,
                attempt_id=attempt_id,
                usd_equiv=billed_usd,
                safety_multiplier=safety_multiplier,
                notes=(
                    f"Modal Starter function ({actual_gpu_tier}): "
                    f"wall={wall_seconds:.2f}s cold={cold_start_seconds:.2f}s "
                    f"warm={keep_warm_seconds:.2f}s"
                ),
            )
            soft_cap_locked_after_call = bool(
                quota_after.soft_stop_limit > 0.0
                and quota_after.effective_used >= quota_after.soft_stop_limit
            )

        return {
            "provider_id": self.provider_id,
            "execution_surface": "function",
            "gpu_tier": actual_gpu_tier,
            "wall_seconds": wall_seconds,
            "cold_start_seconds": cold_start_seconds,
            "keep_warm_seconds": keep_warm_seconds,
            "total_seconds": total_seconds,
            "cpu_cores": actual_cpu_cores,
            "ram_gib": actual_ram_gib,
            "raw_usd": raw_usd,
            "billed_usd": billed_usd,
            "estimated_usd_equiv": billed_usd,
            "soft_cap_locked_after_call": soft_cap_locked_after_call,
            "envelope_sha256": envelope.payload_sha256,
            "response": data,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
