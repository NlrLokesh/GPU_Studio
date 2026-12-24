"""Precision cost metering, Modal 1.15x safety multiplier, soft-cap enforcement, and recalibration."""

from __future__ import annotations

from app.core.alerts import AlertService
from app.core.breaker import CircuitBreakerService
from app.core.contracts import (
    MODAL_RATES_USD_PER_SEC,
    AlertSeverity,
    BreakerState,
    CircuitBreakerView,
    ProvenanceBadge,
    QuotaBucketView,
    RecalibrateRequest,
    TelemetryEventType,
)
from app.core.ws_bus import TelemetryBus
from app.db.database import utc_now_iso
from app.db.repositories import StudioRepository


class MeteringService:
    """Appends immutable ledger entries, updates quota meters, and enforces soft-cap cutoffs."""

    def __init__(
        self,
        repo: StudioRepository,
        breaker: CircuitBreakerService,
        alerts: AlertService,
        ws_bus: TelemetryBus,
    ) -> None:
        self.repo = repo
        self.breaker = breaker
        self.alerts = alerts
        self.ws_bus = ws_bus

    @staticmethod
    def calculate_modal_cost(
        gpu_tier: str,
        gpu_seconds: float,
        cpu_cores: float = 0.0,
        cpu_seconds: float = 0.0,
        ram_gib: float = 0.0,
        ram_seconds: float = 0.0,
        safety_multiplier: float = 1.15,
    ) -> tuple[float, float]:
        """Return (raw_usd, billed_usd) using exact Modal Starter per-second rates."""
        gpu_rate = MODAL_RATES_USD_PER_SEC.get(gpu_tier)
        if gpu_rate is None:
            raise ValueError(f"Unknown Modal GPU tier: {gpu_tier}")
        cpu_rate = MODAL_RATES_USD_PER_SEC["CPU"]
        ram_rate = MODAL_RATES_USD_PER_SEC["RAM_GIB"]

        raw_usd = (
            gpu_rate * max(0.0, gpu_seconds)
            + cpu_rate * max(0.0, cpu_cores) * max(0.0, cpu_seconds)
            + ram_rate * max(0.0, ram_gib) * max(0.0, ram_seconds)
        )
        billed_usd = raw_usd * max(1.0, safety_multiplier)
        return (round(raw_usd, 6), round(billed_usd, 6))

    async def record_usage(
        self,
        *,
        provider_id: str,
        quota_id: str,
        raw_quantity: float,
        unit: str,
        job_id: str | None = None,
        attempt_id: str | None = None,
        usd_equiv: float | None = None,
        safety_multiplier: float | None = None,
        source: ProvenanceBadge = ProvenanceBadge.LOCAL_ESTIMATE,
        notes: str = "",
    ) -> QuotaBucketView:
        provider = self.repo.get_provider(provider_id)
        if provider is None:
            raise LookupError(f"Provider not found: {provider_id}")
        quota_before = self.repo.get_quota(quota_id)
        if quota_before is None:
            raise LookupError(f"Quota bucket not found: {quota_id}")

        multiplier = (
            safety_multiplier
            if safety_multiplier is not None
            else provider.settings.cost_safety_multiplier
        )
        billed_quantity = raw_quantity * multiplier
        computed_usd = (
            usd_equiv
            if usd_equiv is not None
            else (billed_quantity if unit.lower() == "usd" else 0.0)
        )

        self.repo.record_cost_ledger(
            provider_id=provider_id,
            unit=unit,
            raw_quantity=raw_quantity,
            safety_multiplier=multiplier,
            billed_quantity=billed_quantity,
            usd_equiv=computed_usd,
            source=source,
            job_id=job_id,
            attempt_id=attempt_id,
            notes=notes or None,
        )
        quota_after = self.repo.increment_local_usage(quota_id, billed_quantity)

        await self.ws_bus.emit(
            TelemetryEventType.QUOTA_UPDATED,
            quota_after.model_dump(mode="json"),
            provider_id=provider_id,
            job_id=job_id,
        )

        # Check warning threshold (cross-over only)
        if quota_after.hard_allowance > 0.0:
            warn_threshold = quota_after.hard_allowance * provider.settings.warning_pct
            below_soft_stop = (
                quota_after.soft_stop_limit <= 0.0
                or quota_after.effective_used < quota_after.soft_stop_limit
            )
            if (
                quota_before.effective_used < warn_threshold <= quota_after.effective_used
                and below_soft_stop
            ):
                await self.alerts.fire(
                    severity=AlertSeverity.WARNING,
                    category="QUOTA_WARNING",
                    title=f"{provider_id} reached {int(provider.settings.warning_pct * 100)}% quota warning",
                    message=(
                        f"Quota {quota_id}: {quota_after.effective_used:.4f} / "
                        f"{quota_after.hard_allowance:.4f} {quota_after.unit} "
                        f"(soft stop at {quota_after.soft_stop_limit:.4f})"
                    ),
                    provider_id=provider_id,
                    job_id=job_id,
                )

        # Check soft-stop cutoff
        if (
            quota_after.soft_stop_limit > 0.0
            and quota_after.effective_used >= quota_after.soft_stop_limit
        ):
            msg = (
                f"Quota {quota_id} reached soft stop limit: "
                f"{quota_after.effective_used:.4f} >= {quota_after.soft_stop_limit:.4f} {quota_after.unit}"
            )
            await self.breaker.trip_soft_cap(provider_id, msg)

        return quota_after

    async def recalibrate(
        self, provider_id: str, req: RecalibrateRequest
    ) -> tuple[QuotaBucketView, CircuitBreakerView]:
        provider = self.repo.get_provider(provider_id)
        if provider is None:
            raise LookupError(f"Provider not found: {provider_id}")
        if not provider.quotas:
            raise ValueError(f"Provider '{provider_id}' has no quota buckets to recalibrate.")

        target_quota_id = req.quota_id or provider.quotas[0].quota_id
        quota_before = self.repo.get_quota(target_quota_id)
        if quota_before is None or quota_before.provider_id != provider_id:
            raise LookupError(f"Quota bucket '{target_quota_id}' not found for provider '{provider_id}'.")

        now = utc_now_iso()
        quota_after = self.repo.set_operator_recalibration(target_quota_id, req.observed_used, now)
        self.repo.update_provider_badge(provider_id, ProvenanceBadge.OPERATOR_VERIFIED)
        self.repo.log_audit(
            actor=req.actor,
            action="QUOTA_RECALIBRATED",
            target_type="quota_bucket",
            target_id=target_quota_id,
            detail={
                "provider_id": provider_id,
                "previous_effective_used": quota_before.effective_used,
                "observed_used": req.observed_used,
                "unit": quota_after.unit,
                "notes": req.notes,
            },
        )
        await self.ws_bus.emit(
            TelemetryEventType.QUOTA_UPDATED,
            quota_after.model_dump(mode="json"),
            provider_id=provider_id,
        )

        current_breaker = self.repo.get_breaker(provider_id)
        if quota_after.soft_stop_limit > 0.0 and req.observed_used >= quota_after.soft_stop_limit:
            current_breaker = await self.breaker.trip_soft_cap(
                provider_id,
                (
                    f"Operator recalibrated {target_quota_id} to "
                    f"{req.observed_used:.4f} >= soft stop {quota_after.soft_stop_limit:.4f} "
                    f"{quota_after.unit}"
                ),
            )
        elif (
            req.reset_soft_cap_if_below
            and req.founder_confirmed
            and BreakerState(current_breaker.state) == BreakerState.SOFT_CAP_LOCKED
        ):
            current_breaker = await self.breaker.reset_breaker(
                provider_id, founder_confirmed=True, actor=req.actor
            )

        return quota_after, current_breaker
