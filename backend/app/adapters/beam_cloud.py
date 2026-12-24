"""Beam Cloud parity adapter (permanently quarantined PAID_GATED_DISABLED by default)."""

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

_PARITY_DEFAULT_SOFT_CAP_USD = 27.0


class BeamCloudAdapter(ProviderAdapter):
    """Beam Cloud adapter permanently quarantined as PAID_GATED_DISABLED.

    Includes a full container-envelope parity execution path gated behind
    `allow_verified_zero_dollar_plan=True` exclusively for isolated parity tests.
    """

    provider_id = "beam"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        secret_store: SecretStore | None = None,
        settings: Settings | None = None,
        *,
        allow_verified_zero_dollar_plan: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 30.0,
        endpoint_url: str | None = None,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.secret_store = secret_store or SecretStore()
        self.settings = settings
        self.allow_verified_zero_dollar_plan = allow_verified_zero_dollar_plan
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.endpoint_url = endpoint_url

    def _resolve_endpoint_url(self, req: JobSubmitRequest) -> str:
        raw = (
            req.payload.get("endpoint_url")
            or req.payload.get("target_url")
            or self.endpoint_url
            or (self.settings.beam_endpoint_url if self.settings is not None else "")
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
        # FIRST check — hard quarantine BEFORE reading credentials or opening HTTP.
        if not self.allow_verified_zero_dollar_plan:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PAID_GATED_DISABLED",
                "Beam Cloud is permanently quarantined as PAID_GATED_DISABLED "
                "(unchecked / $20/mo Developer baseline).",
            )

        # Parity path (isolated tests only): enforce Bucket 2 gate.
        studio_settings = self.repo.get_studio_settings()
        if studio_settings.strict_no_card_mode:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "STRICT_NO_CARD_MODE_LOCKED",
                "Beam Cloud parity path is locked while strict_no_card_mode is enabled.",
            )
        if not provider.settings.portal_spend_limit_confirmed:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PORTAL_SPEND_LIMIT_UNCONFIRMED",
                "Confirm the Beam Cloud portal spend limit before routing.",
            )
        if not provider.settings.enabled:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "PROVIDER_DISABLED",
                "Beam Cloud provider is disabled.",
            )

        gpu_tier = str(req.payload.get("gpu_tier", "T4")).strip().upper()
        cpu_cores = float(req.payload.get("cpu_cores", 2.0))
        ram_gib = float(req.payload.get("ram_gib", 4.0))
        safety_multiplier = provider.settings.cost_safety_multiplier

        projected_billed_usd = max(0.0, float(req.payload.get("estimated_usd_equiv", 0.0) or 0.0))
        quota = self.repo.get_quota("beam_monthly_usd")
        if quota is not None:
            effective_cap = (
                quota.soft_stop_limit if quota.soft_stop_limit > 0.0 else _PARITY_DEFAULT_SOFT_CAP_USD
            )
            if quota.effective_used >= effective_cap or (
                projected_billed_usd > 0.0 and (quota.effective_used + projected_billed_usd) > effective_cap
            ):
                raise AdapterSoftCapError(
                    self.provider_id,
                    "SOFT_CAP_REACHED",
                    (
                        f"beam_monthly_usd pre-flight soft cap reached: "
                        f"used=${quota.effective_used:.4f}, projected=${projected_billed_usd:.4f}, "
                        f"limit=${effective_cap:.2f}."
                    ),
                )

        raw_artifacts = req.payload.get("input_artifacts")
        try:
            input_artifacts = (
                [ArtifactRef.model_validate(item) for item in raw_artifacts]
                if isinstance(raw_artifacts, list)
                else []
            )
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

        api_key = self.secret_store.get_secret("BEAM_API_KEY")
        if not api_key:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "CREDENTIALS_MISSING",
                "BEAM_API_KEY must be configured in SecretStore.",
            )

        endpoint_url = self._resolve_endpoint_url(req)
        if not endpoint_url:
            raise AdapterCredentialsMissingError(
                self.provider_id,
                "ENDPOINT_MISSING",
                "beam_endpoint_url must be configured before invoking BeamCloudAdapter parity path.",
            )

        headers = {
            "Authorization": f"Bearer {api_key}",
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
                f"Beam Cloud request failed: {exc}",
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

        if quota is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="beam_monthly_usd",
                raw_quantity=raw_usd,
                unit="usd",
                job_id=job_id,
                attempt_id=attempt_id,
                usd_equiv=billed_usd,
                safety_multiplier=safety_multiplier,
                notes=(
                    f"Beam parity worker ({actual_gpu_tier}): "
                    f"wall={wall_seconds:.2f}s cold={cold_start_seconds:.2f}s "
                    f"warm={keep_warm_seconds:.2f}s"
                ),
            )

        return {
            "provider_id": self.provider_id,
            "execution_surface": "container_parity",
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
            "envelope_sha256": envelope.payload_sha256,
            "response": data,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
