"""7-stage policy engine and banned tunnel payload scanner."""

from __future__ import annotations

from typing import Any

from app.core.breaker import ROUTABLE_BREAKER_STATES, CircuitBreakerService
from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    BreakerState,
    BucketType,
    ExecutionMode,
    FallbackPolicy,
    JobSubmitRequest,
    LaneType,
    PolicyDecision,
    PrivacyLevel,
    ProviderView,
    StudioSettingsView,
    TaskType,
)
from app.db.repositories import StudioRepository
from workers.templates.tunnel_scanner import (
    scan_payload_for_banned_tunnels as _unified_scan_payload,
)

_REGION_PIN_KEYS: frozenset[str] = frozenset({"region", "modal_region", "pin_region", "cloud_region"})
_LANE_B_TUNNEL_PROVIDERS: frozenset[str] = frozenset({"kaggle", "colab"})


def scan_payload_for_banned_tunnels(payload: dict[str, Any]) -> str | None:
    """Recursively scan payload keys/values via the unified Lane B tunnel scanner."""
    return _unified_scan_payload(payload)


def _find_pinned_modal_region(payload: dict[str, Any]) -> str | None:
    """Return a pinned region value if payload attempts to pin Modal execution region."""

    def _scan(node: Any) -> str | None:
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).lower() in _REGION_PIN_KEYS and v is not None:
                    cleaned = str(v).strip()
                    if cleaned and cleaned.lower() not in {"auto", "none"}:
                        return cleaned
                nested = _scan(v)
                if nested is not None:
                    return nested
        elif isinstance(node, (list, tuple)):
            for item in node:
                nested = _scan(item)
                if nested is not None:
                    return nested
        return None

    return _scan(payload)


class PolicyEngine:
    """Evaluates every provider through 7 strict policy stages before routing."""

    def __init__(self, repo: StudioRepository, breaker: CircuitBreakerService | None = None) -> None:
        self.repo = repo
        self.breaker = breaker

    async def evaluate_provider(
        self,
        provider: ProviderView,
        job: JobSubmitRequest,
        studio_settings: StudioSettingsView,
    ) -> PolicyDecision:
        pid = provider.provider_id
        fallback_policy = FallbackPolicy(job.fallback_policy)

        # If caller requires a specific provider, reject non-matching providers early.
        if job.required_provider_id and job.required_provider_id != pid:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="REQUIRED_PROVIDER_MISMATCH",
                reason=f"Job requires provider '{job.required_provider_id}'.",
            )

        # Stage 1: KILL_SWITCH
        if studio_settings.global_kill_switch and (
            pid != "local_cpu"
            or (
                fallback_policy
                in {FallbackPolicy.STRICT_SINGLE_PROVIDER, FallbackPolicy.FAILOVER_CLOUD_ONLY}
                and job.required_provider_id != "local_cpu"
            )
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="KILL_SWITCH",
                reason_code="KILL_SWITCH_ACTIVE",
                reason="Global kill switch is engaged; cloud dispatch is halted.",
            )

        # Stage 2: BUCKET_AND_PORTAL_GATE
        if provider.bucket == BucketType.SUNSET_WATCHLIST:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="BUCKET_AND_PORTAL_GATE",
                reason_code="SUNSET_WATCHLIST_BLOCKED",
                reason=f"Provider '{pid}' is on SUNSET_WATCHLIST (display only).",
            )
        if pid in PERMANENTLY_LOCKED_PROVIDERS:
            lock_code = PERMANENTLY_LOCKED_PROVIDERS[pid]
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="BUCKET_AND_PORTAL_GATE",
                reason_code=lock_code,
                reason=f"Provider '{pid}' is permanently locked ({lock_code}).",
            )
        if provider.bucket == BucketType.CARD_VERIFIED:
            if studio_settings.strict_no_card_mode:
                return PolicyDecision(
                    provider_id=pid,
                    allowed=False,
                    stage="BUCKET_AND_PORTAL_GATE",
                    reason_code="STRICT_NO_CARD_MODE_LOCKED",
                    reason=f"CARD_VERIFIED provider '{pid}' blocked while strict_no_card_mode=True.",
                )
            if not provider.settings.portal_spend_limit_confirmed:
                return PolicyDecision(
                    provider_id=pid,
                    allowed=False,
                    stage="BUCKET_AND_PORTAL_GATE",
                    reason_code="PORTAL_SPEND_LIMIT_UNCONFIRMED",
                    reason=f"Provider '{pid}' requires portal_spend_limit_confirmed=True before routing.",
                )
        if not provider.settings.enabled:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="BUCKET_AND_PORTAL_GATE",
                reason_code="PROVIDER_DISABLED",
                reason=f"Provider '{pid}' is disabled in provider_settings.",
            )

        # Stage 3: CIRCUIT_BREAKER
        breaker_state = BreakerState(provider.breaker.state)
        if breaker_state not in ROUTABLE_BREAKER_STATES:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CIRCUIT_BREAKER",
                reason_code=f"BREAKER_{breaker_state.value}",
                reason=f"Circuit breaker for '{pid}' is {breaker_state.value}.",
            )

        # Stage 4: COMMERCIAL_AND_PRIVACY
        if job.commercial_flag and not provider.supports_commercial:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="COMMERCIAL_AND_PRIVACY",
                reason_code="COMMERCIAL_POLICY_BLOCKED",
                reason=f"Provider '{pid}' prohibits commercial workloads.",
            )
        if (
            PrivacyLevel(job.privacy_level) == PrivacyLevel.PRIVATE_SENSITIVE
            and not provider.allows_private_data
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="COMMERCIAL_AND_PRIVACY",
                reason_code="PRIVACY_POLICY_BLOCKED",
                reason=f"Provider '{pid}' prohibits PRIVATE_SENSITIVE data.",
            )

        # Stage 5: SECURITY_RULES
        if pid in _LANE_B_TUNNEL_PROVIDERS or provider.lane == LaneType.LANE_B.value:
            matched_tunnel = scan_payload_for_banned_tunnels(job.payload)
            if matched_tunnel is not None:
                return PolicyDecision(
                    provider_id=pid,
                    allowed=False,
                    stage="SECURITY_RULES",
                    reason_code="TUNNEL_BANNED",
                    reason=f"Banned tunnel pattern '{matched_tunnel}' detected for {pid}.",
                )
        if pid == "hf_zerogpu" and (
            ExecutionMode(job.execution_mode) == ExecutionMode.PARALLEL_FANOUT
            or TaskType(job.task_type) != TaskType.DEMO_VIEW
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="SECURITY_RULES",
                reason_code="ZEROGPU_DEMO_ONLY",
                reason=(
                    "HF_ZEROGPU_BATCH_FORBIDDEN: hf_zerogpu is restricted strictly to single DEMO_VIEW tasks."
                ),
            )
        if pid == "modal":
            pinned = _find_pinned_modal_region(job.payload)
            if pinned is not None:
                return PolicyDecision(
                    provider_id=pid,
                    allowed=False,
                    stage="SECURITY_RULES",
                    reason_code="MODAL_REGION_PINNING_BLOCKED",
                    reason=f"Modal region pinning ('{pinned}') is blocked to prevent 1.1x–2.5x multipliers.",
                )

        # Stage 6: QUOTA_AND_BUDGET
        for quota in provider.quotas:
            if quota.soft_stop_limit > 0.0 and quota.effective_used >= quota.soft_stop_limit:
                if self.breaker is not None and breaker_state != BreakerState.SOFT_CAP_LOCKED:
                    await self.breaker.trip_soft_cap(
                        pid,
                        (
                            f"Quota {quota.quota_id} at {quota.effective_used:.4f} >= "
                            f"soft stop {quota.soft_stop_limit:.4f} {quota.unit}"
                        ),
                    )
                return PolicyDecision(
                    provider_id=pid,
                    allowed=False,
                    stage="QUOTA_AND_BUDGET",
                    reason_code="SOFT_CAP_REACHED",
                    reason=(
                        f"Quota '{quota.quota_id}' reached soft stop "
                        f"({quota.effective_used:.4f}/{quota.soft_stop_limit:.4f} {quota.unit})."
                    ),
                )

        estimated_usd = float(job.payload.get("estimated_usd_equiv", 0.0) or 0.0)
        if (
            job.max_budget_usd_equiv == 0.0
            and provider.bucket == BucketType.CARD_VERIFIED
            and estimated_usd > 0.0
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="QUOTA_AND_BUDGET",
                reason_code="JOB_BUDGET_EXCEEDED",
                reason=(
                    f"Job max_budget_usd_equiv=0 blocks CARD_VERIFIED provider '{pid}' "
                    f"for estimated cost ${estimated_usd:.4f}."
                ),
            )
        if job.max_budget_usd_equiv > 0.0 and estimated_usd > job.max_budget_usd_equiv:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="QUOTA_AND_BUDGET",
                reason_code="JOB_BUDGET_EXCEEDED",
                reason=(
                    f"Estimated cost ${estimated_usd:.4f} exceeds "
                    f"job max_budget_usd_equiv ${job.max_budget_usd_equiv:.4f}."
                ),
            )

        # Stage 7: CAPABILITY_MATCH
        if (
            pid == "local_cpu"
            and fallback_policy == FallbackPolicy.FAILOVER_CLOUD_ONLY
            and job.required_provider_id != "local_cpu"
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="LOCAL_FALLBACK_DISABLED",
                reason="Job requested FAILOVER_CLOUD_ONLY; local_cpu is excluded.",
            )

        task_val = TaskType(job.task_type).value
        if task_val not in provider.supported_tasks:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="TASK_UNSUPPORTED",
                reason=f"Provider '{pid}' does not support task '{task_val}'.",
            )

        job_lane = LaneType(job.lane).value
        is_local_fallback = pid == "local_cpu" and fallback_policy == FallbackPolicy.FAILOVER_TO_LOCAL
        if job_lane == LaneType.LANE_A.value and provider.lane != LaneType.LANE_A.value:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="LANE_MISMATCH",
                reason=f"Provider '{pid}' is in {provider.lane}, job requires {job_lane}.",
            )
        if (
            job_lane == LaneType.LANE_B.value
            and provider.lane != LaneType.LANE_B.value
            and not is_local_fallback
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="LANE_MISMATCH",
                reason=f"Provider '{pid}' is in {provider.lane}, job requires {job_lane}.",
            )
        if job_lane in {LaneType.STORAGE.value, LaneType.DEMO_ONLY.value} and provider.lane != job_lane:
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="LANE_MISMATCH",
                reason=f"Provider '{pid}' is in {provider.lane}, job requires {job_lane}.",
            )

        if provider.max_vram_gb < job.vram_min_gb and not (
            is_local_fallback and job.required_provider_id != "local_cpu"
        ):
            return PolicyDecision(
                provider_id=pid,
                allowed=False,
                stage="CAPABILITY_MATCH",
                reason_code="VRAM_INSUFFICIENT",
                reason=(
                    f"Provider '{pid}' max VRAM ({provider.max_vram_gb} GB) < "
                    f"required ({job.vram_min_gb} GB)."
                ),
            )

        return PolicyDecision(
            provider_id=pid,
            allowed=True,
            stage="CAPABILITY_MATCH",
            reason_code="ALLOWED",
            reason=f"Provider '{pid}' passed all 7 policy stages.",
        )

    async def select_candidates(
        self, job: JobSubmitRequest
    ) -> tuple[list[ProviderView], list[PolicyDecision]]:
        """Evaluate every provider and return (ordered_allowed_providers, all_decisions)."""
        studio_settings = self.repo.get_studio_settings()
        providers = self.repo.list_providers()
        decisions: list[PolicyDecision] = []
        allowed: list[ProviderView] = []

        for provider in providers:
            decision = await self.evaluate_provider(provider, job, studio_settings)
            decisions.append(decision)
            if decision.allowed:
                allowed.append(provider)

        fallback_policy = FallbackPolicy(job.fallback_policy)

        def _sort_key(p: ProviderView) -> tuple[int, int, int, str]:
            is_preferred = (
                0 if job.preferred_provider_id and p.provider_id == job.preferred_provider_id else 1
            )
            is_local_last = (
                1
                if p.provider_id == "local_cpu" and fallback_policy == FallbackPolicy.FAILOVER_TO_LOCAL
                else 0
            )
            return (is_preferred, is_local_last, p.settings.priority_weight, p.provider_id)

        allowed.sort(key=_sort_key)
        return allowed, decisions
