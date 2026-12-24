"""Gateway router coordinating policy evaluation, chaos injection, zero-retry failover, and fanout."""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from app.adapters.base import (
    AdapterCredentialsMissingError,
    AdapterExhaustedError,
    AdapterPolicyRejectedError,
    AdapterRateLimitedError,
    AdapterServiceDiscontinuedError,
    AdapterSoftCapError,
    AdapterTransientError,
)
from app.core.alerts import AlertService
from app.core.breaker import CircuitBreakerService
from app.core.chaos import ChaosRegistry
from app.core.contracts import (
    AlertSeverity,
    BucketType,
    ChaosFaultType,
    ExecutionMode,
    FallbackPolicy,
    FanoutRequest,
    FanoutResponse,
    JobStatus,
    JobSubmitRequest,
    JobView,
    LaneType,
    PolicyDecision,
    ProviderView,
    TelemetryEventType,
)
from app.core.metering import MeteringService
from app.core.policy import PolicyEngine, scan_payload_for_banned_tunnels
from app.core.ws_bus import TelemetryBus
from app.db.database import utc_now_iso
from app.db.repositories import StudioRepository
from workers.common.envelope import compute_canonical_sha256

ProviderRunner = Callable[..., Awaitable[dict[str, Any]]]

FANOUT_PREVIEW_SHARD_LIMIT = 10
FANOUT_PREVIEW_USD_LIMIT = 1.00


class _FailoverError(Exception):
    """Internal error signaling immediate zero-retry failover to the next candidate."""

    def __init__(self, reason_code: str, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message
        self.http_status = http_status


def _pick_primary_rejection_reason(
    req: JobSubmitRequest, decisions: list[PolicyDecision]
) -> str:
    if req.required_provider_id:
        for d in decisions:
            if d.provider_id == req.required_provider_id and not d.allowed:
                return f"{d.reason_code}: {d.reason}"
    if req.preferred_provider_id:
        for d in decisions:
            if d.provider_id == req.preferred_provider_id and not d.allowed:
                return f"{d.reason_code}: {d.reason}"

    priority_codes = (
        "TUNNEL_BANNED",
        "PRIVACY_POLICY_BLOCKED",
        "COMMERCIAL_POLICY_BLOCKED",
        "PAID_GATED_DISABLED",
        "STRICT_NO_CARD_MODE_LOCKED",
        "PORTAL_SPEND_LIMIT_UNCONFIRMED",
        "MODAL_REGION_PINNING_BLOCKED",
        "ZEROGPU_DEMO_ONLY",
        "JOB_BUDGET_EXCEEDED",
        "SOFT_CAP_REACHED",
        "KILL_SWITCH_ACTIVE",
    )
    for code in priority_codes:
        for d in decisions:
            if d.reason_code == code:
                return f"{d.reason_code}: {d.reason}"

    if decisions:
        d = decisions[0]
        return f"{d.reason_code}: {d.reason}"
    return "NO_ELIGIBLE_PROVIDER: No providers registered."


class GatewayRouter:
    """Routes jobs across eligible providers with strict zero-retry billing/breaker failover."""

    def __init__(
        self,
        repo: StudioRepository,
        policy: PolicyEngine,
        breaker: CircuitBreakerService,
        metering: MeteringService,
        alerts: AlertService,
        ws_bus: TelemetryBus,
        chaos: ChaosRegistry,
    ) -> None:
        self.repo = repo
        self.policy = policy
        self.breaker = breaker
        self.metering = metering
        self.alerts = alerts
        self.ws_bus = ws_bus
        self.chaos = chaos
        self._runners: dict[str, ProviderRunner] = {}

    def register_runner(self, provider_id: str, runner: ProviderRunner) -> None:
        """Register a Phase 2+ external adapter callable for a provider."""
        self._runners[provider_id] = runner

    async def _apply_injected_chaos_fault(
        self,
        provider: ProviderView,
        job_id: str,
        attempt_id: str,
        *,
        prepopped_fault: Any = None,
    ) -> None:
        fault = prepopped_fault if prepopped_fault is not None else self.chaos.pop_fault(provider.provider_id)
        if fault is None:
            return
        ftype = ChaosFaultType(fault.fault_type)
        err_msg = fault.error_message or f"Injected fault {ftype.value} on {provider.provider_id}"

        if ftype == ChaosFaultType.SIMULATE_MODAL_27_CAP:
            if provider.quotas:
                quota = provider.quotas[0]
                if fault.usd_delta > 0.0:
                    delta = fault.usd_delta
                    multiplier: float | None = None
                else:
                    delta = max(0.0, quota.soft_stop_limit - quota.effective_used)
                    multiplier = 1.0
                await self.metering.record_usage(
                    provider_id=provider.provider_id,
                    quota_id=quota.quota_id,
                    raw_quantity=delta,
                    unit=quota.unit,
                    job_id=job_id,
                    attempt_id=attempt_id,
                    safety_multiplier=multiplier,
                    notes=f"Chaos fault: {err_msg}",
                )
            else:
                await self.breaker.trip_soft_cap(provider.provider_id, err_msg)
            raise _FailoverError("SOFT_CAP_LOCKED", err_msg, http_status=429)

        if ftype == ChaosFaultType.SIMULATE_HTTP_402:
            await self.breaker.trip_exhausted_402(provider.provider_id, err_msg)
            raise _FailoverError("HTTP_402_EXHAUSTED", err_msg, http_status=402)

        if ftype == ChaosFaultType.SIMULATE_SERVICE_DISCONTINUED:
            await self.breaker.trip_service_discontinued(
                provider.provider_id, "SERVICE_DISCONTINUED", err_msg
            )
            raise _FailoverError("SERVICE_DISCONTINUED_HALTED", err_msg, http_status=410)

        if ftype == ChaosFaultType.SIMULATE_TIMEOUT:
            await self.breaker.record_transient_failure(provider.provider_id, "TIMEOUT", err_msg)
            raise _FailoverError("TIMEOUT", err_msg, http_status=504)

        if ftype == ChaosFaultType.SIMULATE_HTTP_500:
            await self.breaker.record_transient_failure(provider.provider_id, "HTTP_500", err_msg)
            raise _FailoverError("HTTP_500", err_msg, http_status=500)

    async def _default_simulated_runner(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = (job_id, attempt_id)
        return {
            "simulated": True,
            "provider_id": provider.provider_id,
            "task_type": req.task_type,
            "execution_mode": req.execution_mode,
            "provenance_badge": provider.data_source_badge,
            "message": f"Phase 1 simulated execution completed on {provider.provider_id}.",
            "estimated_usd_equiv": float(req.payload.get("estimated_usd_equiv", 0.0) or 0.0),
        }

    @staticmethod
    async def _invoke_runner(
        runner: ProviderRunner,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        sig = inspect.signature(runner)
        positional = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if has_varargs or len(positional) >= 4:
            return await runner(provider, req, job_id, attempt_id)
        return await runner(provider, req, job_id)

    async def submit_job(
        self, req: JobSubmitRequest, *, parent_batch_id: str | None = None
    ) -> JobView:
        # 1. Idempotency deduplication
        if req.idempotency_key:
            existing = self.repo.get_job_by_idempotency_key(req.idempotency_key)
            if existing is not None:
                return existing

        # 2. Validate project exists and is active (connected)
        project = self.repo.get_project(req.project_id)
        if project is None:
            raise LookupError(f"Project not found: {req.project_id}")
        if not project.active:
            raise PermissionError(
                f"PROJECT_DISCONNECTED: Website/app '{req.project_id}' "
                "is currently disconnected in GPU Studio."
            )

        # 3. Pre-check banned tunnels for LANE_B / kaggle / colab payloads
        targets_tunnel_restricted = (
            LaneType(req.lane) == LaneType.LANE_B
            or req.required_provider_id in {"kaggle", "colab"}
            or req.preferred_provider_id in {"kaggle", "colab"}
        )
        if targets_tunnel_restricted:
            matched_tunnel = scan_payload_for_banned_tunnels(req.payload)
            if matched_tunnel is not None:
                reason = (
                    f"TUNNEL_BANNED: Reverse tunnel pattern '{matched_tunnel}' is strictly prohibited "
                    "on Kaggle/Colab (Lane B)."
                )
                job = self.repo.create_job(
                    project_id=req.project_id,
                    lane=str(req.lane),
                    execution_mode=str(req.execution_mode),
                    task_type=str(req.task_type),
                    vram_min_gb=req.vram_min_gb,
                    privacy_level=str(req.privacy_level),
                    commercial_flag=req.commercial_flag,
                    max_budget_usd_equiv=req.max_budget_usd_equiv,
                    fallback_policy=str(req.fallback_policy),
                    status=JobStatus.POLICY_REJECTED.value,
                    payload=req.payload,
                    parent_batch_id=parent_batch_id,
                    idempotency_key=req.idempotency_key,
                    error_message=reason,
                )
                self.repo.log_audit(
                    actor="policy_engine",
                    action="TUNNEL_BANNED_REJECTED",
                    target_type="job",
                    target_id=job.job_id,
                    detail={"matched_pattern": matched_tunnel, "lane": str(req.lane)},
                )
                await self.alerts.fire(
                    severity=AlertSeverity.WARNING,
                    category="SECURITY_POLICY",
                    title="Banned tunnel payload blocked",
                    message=reason,
                    job_id=job.job_id,
                )
                await self.ws_bus.emit(
                    TelemetryEventType.JOB_UPDATE,
                    job.model_dump(mode="json"),
                    job_id=job.job_id,
                )
                return job

        # 4. Evaluate policy & select ordered candidates
        candidates, decisions = await self.policy.select_candidates(req)
        studio_settings = self.repo.get_studio_settings()

        if not candidates:
            if studio_settings.global_kill_switch:
                terminal_status = JobStatus.BLOCKED_KILL_SWITCH.value
                reason = "KILL_SWITCH_ACTIVE: Global kill switch is engaged and no eligible fallback remains."
            else:
                terminal_status = JobStatus.POLICY_REJECTED.value
                reason = _pick_primary_rejection_reason(req, decisions)

            job = self.repo.create_job(
                project_id=req.project_id,
                lane=str(req.lane),
                execution_mode=str(req.execution_mode),
                task_type=str(req.task_type),
                vram_min_gb=req.vram_min_gb,
                privacy_level=str(req.privacy_level),
                commercial_flag=req.commercial_flag,
                max_budget_usd_equiv=req.max_budget_usd_equiv,
                fallback_policy=str(req.fallback_policy),
                status=terminal_status,
                payload=req.payload,
                parent_batch_id=parent_batch_id,
                idempotency_key=req.idempotency_key,
                error_message=reason,
            )
            if terminal_status == JobStatus.POLICY_REJECTED.value:
                self.repo.log_audit(
                    actor=req.project_id,
                    action="JOB_POLICY_REJECTED",
                    target_type="job",
                    target_id=job.job_id,
                    detail={"reason": reason, "task_type": str(req.task_type)},
                )
                await self.alerts.fire(
                    severity=AlertSeverity.WARNING,
                    category="SECURITY_POLICY",
                    title="Job rejected by policy engine",
                    message=reason,
                    job_id=job.job_id,
                )
            await self.ws_bus.emit(
                TelemetryEventType.JOB_UPDATE,
                job.model_dump(mode="json"),
                job_id=job.job_id,
            )
            return job

        # Strictly honor single-provider mode when requested
        if (
            FallbackPolicy(req.fallback_policy) == FallbackPolicy.STRICT_SINGLE_PROVIDER
            and req.required_provider_id
        ):
            candidates = [c for c in candidates if c.provider_id == req.required_provider_id]

        # 5. Create job record in PENDING -> RUNNING
        started_ts = utc_now_iso()
        job = self.repo.create_job(
            project_id=req.project_id,
            lane=str(req.lane),
            execution_mode=str(req.execution_mode),
            task_type=str(req.task_type),
            vram_min_gb=req.vram_min_gb,
            privacy_level=str(req.privacy_level),
            commercial_flag=req.commercial_flag,
            max_budget_usd_equiv=req.max_budget_usd_equiv,
            fallback_policy=str(req.fallback_policy),
            status=JobStatus.RUNNING.value,
            payload=req.payload,
            parent_batch_id=parent_batch_id,
            selected_provider_id=candidates[0].provider_id,
            idempotency_key=req.idempotency_key,
        )
        job = self.repo.update_job(job.job_id, started_at=started_ts)
        await self.ws_bus.emit(
            TelemetryEventType.JOB_UPDATE,
            job.model_dump(mode="json"),
            provider_id=candidates[0].provider_id,
            job_id=job.job_id,
        )

        # 6. Iterate candidates — STRICTLY 1 attempt per candidate (0 retries on 402/cap/discontinued)
        last_error = "All candidate providers failed."
        terminal_failure_status = JobStatus.FAILED.value
        for idx, candidate in enumerate(candidates, start=1):
            attempt = self.repo.create_job_attempt(
                job_id=job.job_id,
                attempt_number=idx,
                provider_id=candidate.provider_id,
                status=JobStatus.RUNNING.value,
            )
            t0 = time.perf_counter()
            try:
                await self._apply_injected_chaos_fault(candidate, job.job_id, attempt.attempt_id)
                runner = self._runners.get(candidate.provider_id)
                if runner is not None:
                    result = await self._invoke_runner(
                        runner, candidate, req, job.job_id, attempt.attempt_id
                    )
                else:
                    result = await self._default_simulated_runner(
                        candidate, req, job.job_id, attempt.attempt_id
                    )
                wall_ms = int((time.perf_counter() - t0) * 1000)
                est_usd = float(result.get("estimated_usd_equiv", 0.0) or 0.0)
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.COMPLETED.value,
                    http_status=200,
                    cold_start_ms=0,
                    wall_duration_ms=wall_ms,
                    estimated_usd_equiv=est_usd,
                )
                await self.breaker.record_success(candidate.provider_id)
                completed_job = self.repo.update_job(
                    job.job_id,
                    status=JobStatus.COMPLETED.value,
                    selected_provider_id=candidate.provider_id,
                    update_selected_provider=True,
                    result=result,
                    update_result=True,
                    completed_at=utc_now_iso(),
                )
                await self.ws_bus.emit(
                    TelemetryEventType.JOB_UPDATE,
                    completed_job.model_dump(mode="json"),
                    provider_id=candidate.provider_id,
                    job_id=job.job_id,
                )
                return completed_job
            except _FailoverError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterExhaustedError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                exhaust_category = (
                    "DAILY_QUOTA_EXHAUSTED"
                    if exc.reason_code == "DAILY_QUOTA_EXHAUSTED"
                    else "EXHAUSTED_402"
                )
                await self.breaker.trip_exhausted_402(
                    candidate.provider_id,
                    exc.message,
                    error_code=exc.reason_code,
                    category=exhaust_category,
                )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterSoftCapError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                await self.breaker.trip_soft_cap(candidate.provider_id, exc.message)
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterServiceDiscontinuedError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                await self.breaker.trip_service_discontinued(
                    candidate.provider_id, exc.reason_code, exc.message
                )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterRateLimitedError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                await self.breaker.record_transient_failure(
                    candidate.provider_id, exc.reason_code, exc.message
                )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status or 429,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status or 429,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterPolicyRejectedError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.POLICY_REJECTED.value
                self.repo.log_audit(
                    actor=candidate.provider_id,
                    action="JOB_POLICY_REJECTED",
                    target_type="job",
                    target_id=job.job_id,
                    detail={"reason": last_error, "provider_id": candidate.provider_id},
                )
                await self.alerts.fire(
                    severity=AlertSeverity.WARNING,
                    category="SECURITY_POLICY",
                    title=f"Adapter rejected job on {candidate.provider_id}",
                    message=last_error,
                    provider_id=candidate.provider_id,
                    job_id=job.job_id,
                )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.POLICY_REJECTED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterCredentialsMissingError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except AdapterTransientError as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"{exc.reason_code}: {exc.message}"
                terminal_failure_status = JobStatus.FAILED.value
                if exc.reason_code != "KAGGLE_QUEUE_WATCHDOG_TIMEOUT":
                    await self.breaker.record_transient_failure(
                        candidate.provider_id, exc.reason_code, exc.message
                    )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=exc.http_status,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": exc.reason_code,
                            "error_message": exc.message,
                            "http_status": exc.http_status,
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )
            except Exception as exc:
                wall_ms = int((time.perf_counter() - t0) * 1000)
                last_error = f"RUNNER_ERROR: {exc}"
                terminal_failure_status = JobStatus.FAILED.value
                await self.breaker.record_transient_failure(
                    candidate.provider_id, "RUNNER_ERROR", str(exc)
                )
                self.repo.complete_job_attempt(
                    attempt.attempt_id,
                    status=JobStatus.FAILED.value,
                    http_status=500,
                    wall_duration_ms=wall_ms,
                    error_detail=last_error,
                )
                if idx < len(candidates):
                    next_pid = candidates[idx].provider_id
                    await self.ws_bus.emit(
                        TelemetryEventType.FAILOVER_TRIGGERED,
                        {
                            "from_provider_id": candidate.provider_id,
                            "to_provider_id": next_pid,
                            "reason_code": "RUNNER_ERROR",
                            "error_message": str(exc),
                        },
                        provider_id=next_pid,
                        job_id=job.job_id,
                    )

        failed_job = self.repo.update_job(
            job.job_id,
            status=terminal_failure_status,
            error_message=last_error,
            update_error_message=True,
            completed_at=utc_now_iso(),
        )
        await self.ws_bus.emit(
            TelemetryEventType.JOB_UPDATE,
            failed_job.model_dump(mode="json"),
            job_id=job.job_id,
        )
        return failed_job

    async def _run_fanout_shard(
        self,
        *,
        idx: int,
        batch_id: str,
        req: FanoutRequest,
        shard_payload: dict[str, Any],
        eligible: list[ProviderView],
        semaphores: dict[str, asyncio.Semaphore],
        tripped_in_batch: set[str],
        batch_state: dict[str, float],
        batch_lock: asyncio.Lock,
    ) -> tuple[int, JobView, float]:
        merged_payload = dict(shard_payload)
        if req.estimated_usd_per_shard > 0.0 and "estimated_usd_equiv" not in merged_payload:
            merged_payload["estimated_usd_equiv"] = req.estimated_usd_per_shard
        shard_idem = f"{req.idempotency_key}:{idx}" if req.idempotency_key else None
        shard_req = JobSubmitRequest(
            project_id=req.project_id,
            lane=req.lane,
            execution_mode=ExecutionMode.PARALLEL_FANOUT,
            task_type=req.task_type,
            vram_min_gb=req.vram_min_gb,
            privacy_level=req.privacy_level,
            commercial_flag=req.commercial_flag,
            max_budget_usd_equiv=req.max_budget_usd_equiv,
            fallback_policy=req.fallback_policy,
            preferred_provider_id=req.preferred_provider_id,
            idempotency_key=shard_idem,
            payload=merged_payload,
        )

        # Idempotency check
        if shard_idem:
            existing = self.repo.get_job_by_idempotency_key(shard_idem)
            if existing is not None:
                est_existing = float(
                    (existing.result or {}).get("estimated_usd_equiv", 0.0) or 0.0
                )
                return idx, existing, est_existing

        # Tunnel-ban check on Lane B / kaggle / colab shards
        targets_tunnel_restricted = (
            LaneType(req.lane) == LaneType.LANE_B
            or req.preferred_provider_id in {"kaggle", "colab"}
        )
        if targets_tunnel_restricted:
            matched_tunnel = scan_payload_for_banned_tunnels(merged_payload)
            if matched_tunnel is not None:
                rejected = await self.submit_job(shard_req, parent_batch_id=batch_id)
                return idx, rejected, 0.0

        # Build rotated candidate order for this shard (keeping local_cpu last for FAILOVER_TO_LOCAL)
        fallback_policy = FallbackPolicy(req.fallback_policy)
        if fallback_policy == FallbackPolicy.FAILOVER_TO_LOCAL:
            cloud_pool = [p for p in eligible if p.provider_id != "local_cpu"]
            local_tail = [p for p in eligible if p.provider_id == "local_cpu"]
        else:
            cloud_pool = list(eligible)
            local_tail = []

        if cloud_pool:
            if req.preferred_provider_id and any(
                p.provider_id == req.preferred_provider_id for p in cloud_pool
            ):
                preferred = [p for p in cloud_pool if p.provider_id == req.preferred_provider_id]
                others = [p for p in cloud_pool if p.provider_id != req.preferred_provider_id]
                ordered = preferred + others + local_tail
            else:
                rot = idx % len(cloud_pool)
                ordered = cloud_pool[rot:] + cloud_pool[:rot] + local_tail
        else:
            ordered = local_tail

        if fallback_policy == FallbackPolicy.STRICT_SINGLE_PROVIDER and req.preferred_provider_id:
            ordered = [p for p in ordered if p.provider_id == req.preferred_provider_id]

        # If no eligible providers exist, delegate to submit_job for standard rejection/kill-switch audit.
        if not ordered:
            rejected = await self.submit_job(shard_req, parent_batch_id=batch_id)
            return idx, rejected, 0.0

        started_ts = utc_now_iso()
        job = self.repo.create_job(
            project_id=shard_req.project_id,
            lane=str(shard_req.lane),
            execution_mode=str(shard_req.execution_mode),
            task_type=str(shard_req.task_type),
            vram_min_gb=shard_req.vram_min_gb,
            privacy_level=str(shard_req.privacy_level),
            commercial_flag=shard_req.commercial_flag,
            max_budget_usd_equiv=shard_req.max_budget_usd_equiv,
            fallback_policy=str(shard_req.fallback_policy),
            status=JobStatus.RUNNING.value,
            payload=shard_req.payload,
            parent_batch_id=batch_id,
            selected_provider_id=ordered[0].provider_id,
            idempotency_key=shard_req.idempotency_key,
        )
        job = self.repo.update_job(job.job_id, started_at=started_ts)
        await self.ws_bus.emit(
            TelemetryEventType.JOB_UPDATE,
            job.model_dump(mode="json"),
            provider_id=ordered[0].provider_id,
            job_id=job.job_id,
        )

        last_error = "All candidate providers failed or tripped during batch."
        terminal_failure_status = JobStatus.FAILED.value
        attempt_number = 0
        shard_est_usd_hint = float(merged_payload.get("estimated_usd_equiv", 0.0) or 0.0)

        for cand_pos, candidate in enumerate(ordered):
            async with batch_lock:
                if candidate.provider_id in tripped_in_batch:
                    continue
                if (
                    req.max_budget_usd_equiv > 0.0
                    and candidate.bucket == BucketType.CARD_VERIFIED
                    and shard_est_usd_hint > 0.0
                    and (batch_state["spent_usd"] + shard_est_usd_hint) > req.max_budget_usd_equiv
                ):
                    last_error = (
                        f"JOB_BUDGET_EXCEEDED: Batch spent ${batch_state['spent_usd']:.4f} + "
                        f"${shard_est_usd_hint:.4f} exceeds cap ${req.max_budget_usd_equiv:.4f}."
                    )
                    continue

            sem = semaphores[candidate.provider_id]
            async with sem:
                async with batch_lock:
                    if candidate.provider_id in tripped_in_batch:
                        continue
                    budget_would_exceed = (
                        req.max_budget_usd_equiv > 0.0
                        and candidate.bucket == BucketType.CARD_VERIFIED
                        and shard_est_usd_hint > 0.0
                        and (batch_state["spent_usd"] + shard_est_usd_hint) > req.max_budget_usd_equiv
                    )
                    prepopped_fault = (
                        None if budget_would_exceed else self.chaos.pop_fault(candidate.provider_id)
                    )
                    fault_trips_provider = (
                        prepopped_fault is not None
                        and ChaosFaultType(prepopped_fault.fault_type)
                        in {
                            ChaosFaultType.SIMULATE_MODAL_27_CAP,
                            ChaosFaultType.SIMULATE_HTTP_402,
                            ChaosFaultType.SIMULATE_SERVICE_DISCONTINUED,
                        }
                    )
                    reserved_usd = 0.0
                    if fault_trips_provider:
                        # Mark tripped atomically before any await can yield to concurrent shards.
                        tripped_in_batch.add(candidate.provider_id)
                    elif budget_would_exceed:
                        last_error = (
                            f"JOB_BUDGET_EXCEEDED: Batch spent ${batch_state['spent_usd']:.4f} + "
                            f"${shard_est_usd_hint:.4f} exceeds cap ${req.max_budget_usd_equiv:.4f}."
                        )
                        continue
                    elif (
                        req.max_budget_usd_equiv > 0.0
                        and candidate.bucket == BucketType.CARD_VERIFIED
                        and shard_est_usd_hint > 0.0
                    ):
                        batch_state["spent_usd"] += shard_est_usd_hint
                        reserved_usd = shard_est_usd_hint

                attempt_number += 1
                attempt = self.repo.create_job_attempt(
                    job_id=job.job_id,
                    attempt_number=attempt_number,
                    provider_id=candidate.provider_id,
                    status=JobStatus.RUNNING.value,
                )
                t0 = time.perf_counter()
                try:
                    await self._apply_injected_chaos_fault(
                        candidate,
                        job.job_id,
                        attempt.attempt_id,
                        prepopped_fault=prepopped_fault,
                    )
                    runner = self._runners.get(candidate.provider_id)
                    if runner is not None:
                        result = await self._invoke_runner(
                            runner, candidate, shard_req, job.job_id, attempt.attempt_id
                        )
                    else:
                        result = await self._default_simulated_runner(
                            candidate, shard_req, job.job_id, attempt.attempt_id
                        )
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    est_usd = float(result.get("estimated_usd_equiv", 0.0) or 0.0)
                    async with batch_lock:
                        batch_state["spent_usd"] += est_usd - reserved_usd
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.COMPLETED.value,
                        http_status=200,
                        cold_start_ms=0,
                        wall_duration_ms=wall_ms,
                        estimated_usd_equiv=est_usd,
                    )
                    await self.breaker.record_success(candidate.provider_id)
                    completed_job = self.repo.update_job(
                        job.job_id,
                        status=JobStatus.COMPLETED.value,
                        selected_provider_id=candidate.provider_id,
                        update_selected_provider=True,
                        result=result,
                        update_result=True,
                        completed_at=utc_now_iso(),
                    )
                    await self.ws_bus.emit(
                        TelemetryEventType.JOB_UPDATE,
                        completed_job.model_dump(mode="json"),
                        provider_id=candidate.provider_id,
                        job_id=job.job_id,
                    )
                    return idx, completed_job, est_usd
                except _FailoverError as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"{exc.reason_code}: {exc.message}"
                    terminal_failure_status = JobStatus.FAILED.value
                    trip_now = exc.reason_code in {
                        "HTTP_402_EXHAUSTED",
                        "SOFT_CAP_LOCKED",
                        "SERVICE_DISCONTINUED_HALTED",
                    }
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        if trip_now:
                            tripped_in_batch.add(candidate.provider_id)
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.FAILED.value,
                        http_status=exc.http_status,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": exc.reason_code,
                                "error_message": exc.message,
                                "http_status": exc.http_status,
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )
                except (
                    AdapterExhaustedError,
                    AdapterSoftCapError,
                    AdapterServiceDiscontinuedError,
                ) as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"{exc.reason_code}: {exc.message}"
                    terminal_failure_status = JobStatus.FAILED.value
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        tripped_in_batch.add(candidate.provider_id)
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    if isinstance(exc, AdapterExhaustedError):
                        exhaust_category = (
                            "DAILY_QUOTA_EXHAUSTED"
                            if exc.reason_code == "DAILY_QUOTA_EXHAUSTED"
                            else "EXHAUSTED_402"
                        )
                        await self.breaker.trip_exhausted_402(
                            candidate.provider_id,
                            exc.message,
                            error_code=exc.reason_code,
                            category=exhaust_category,
                        )
                    elif isinstance(exc, AdapterSoftCapError):
                        await self.breaker.trip_soft_cap(candidate.provider_id, exc.message)
                    else:
                        await self.breaker.trip_service_discontinued(
                            candidate.provider_id, exc.reason_code, exc.message
                        )
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.FAILED.value,
                        http_status=exc.http_status,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": exc.reason_code,
                                "error_message": exc.message,
                                "http_status": exc.http_status,
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )
                except AdapterPolicyRejectedError as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"{exc.reason_code}: {exc.message}"
                    terminal_failure_status = JobStatus.POLICY_REJECTED.value
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    self.repo.log_audit(
                        actor=candidate.provider_id,
                        action="JOB_POLICY_REJECTED",
                        target_type="job",
                        target_id=job.job_id,
                        detail={"reason": last_error, "provider_id": candidate.provider_id},
                    )
                    await self.alerts.fire(
                        severity=AlertSeverity.WARNING,
                        category="SECURITY_POLICY",
                        title=f"Adapter rejected job on {candidate.provider_id}",
                        message=last_error,
                        provider_id=candidate.provider_id,
                        job_id=job.job_id,
                    )
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.POLICY_REJECTED.value,
                        http_status=exc.http_status,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": exc.reason_code,
                                "error_message": exc.message,
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )
                except AdapterCredentialsMissingError as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"{exc.reason_code}: {exc.message}"
                    terminal_failure_status = JobStatus.FAILED.value
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.FAILED.value,
                        http_status=exc.http_status,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": exc.reason_code,
                                "error_message": exc.message,
                                "http_status": exc.http_status,
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )
                except (AdapterRateLimitedError, AdapterTransientError) as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"{exc.reason_code}: {exc.message}"
                    terminal_failure_status = JobStatus.FAILED.value
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    if not (
                        isinstance(exc, AdapterTransientError)
                        and exc.reason_code == "KAGGLE_QUEUE_WATCHDOG_TIMEOUT"
                    ):
                        await self.breaker.record_transient_failure(
                            candidate.provider_id, exc.reason_code, exc.message
                        )
                    fallback_status = 429 if isinstance(exc, AdapterRateLimitedError) else None
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.FAILED.value,
                        http_status=exc.http_status or fallback_status,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": exc.reason_code,
                                "error_message": exc.message,
                                "http_status": exc.http_status,
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )
                except Exception as exc:
                    wall_ms = int((time.perf_counter() - t0) * 1000)
                    last_error = f"RUNNER_ERROR: {exc}"
                    terminal_failure_status = JobStatus.FAILED.value
                    async with batch_lock:
                        batch_state["spent_usd"] -= reserved_usd
                        next_pid = next(
                            (
                                p.provider_id
                                for p in ordered[cand_pos + 1 :]
                                if p.provider_id not in tripped_in_batch
                            ),
                            None,
                        )
                    await self.breaker.record_transient_failure(
                        candidate.provider_id, "RUNNER_ERROR", str(exc)
                    )
                    self.repo.complete_job_attempt(
                        attempt.attempt_id,
                        status=JobStatus.FAILED.value,
                        http_status=500,
                        wall_duration_ms=wall_ms,
                        error_detail=last_error,
                    )
                    if next_pid is not None:
                        await self.ws_bus.emit(
                            TelemetryEventType.FAILOVER_TRIGGERED,
                            {
                                "from_provider_id": candidate.provider_id,
                                "to_provider_id": next_pid,
                                "reason_code": "RUNNER_ERROR",
                                "error_message": str(exc),
                            },
                            provider_id=next_pid,
                            job_id=job.job_id,
                        )

        failed_job = self.repo.update_job(
            job.job_id,
            status=terminal_failure_status,
            error_message=last_error,
            update_error_message=True,
            completed_at=utc_now_iso(),
        )
        await self.ws_bus.emit(
            TelemetryEventType.JOB_UPDATE,
            failed_job.model_dump(mode="json"),
            job_id=job.job_id,
        )
        return idx, failed_job, 0.0

    async def submit_fanout(self, req: FanoutRequest) -> FanoutResponse:
        project = self.repo.get_project(req.project_id)
        if project is None:
            raise LookupError(f"Project not found: {req.project_id}")
        if not project.active:
            raise PermissionError(
                f"PROJECT_DISCONNECTED: Website/app '{req.project_id}' "
                "is currently disconnected in GPU Studio."
            )

        batch_id = f"bat_{uuid.uuid4().hex[:16]}"
        shard_count = len(req.shards)
        per_shard_sum = sum(float(s.get("estimated_usd_equiv", 0.0) or 0.0) for s in req.shards)
        base_sum = req.estimated_usd_per_shard * shard_count
        total_usd = round(max(base_sum, per_shard_sum), 6)

        if req.preferred_provider_id == "hf_zerogpu":
            return FanoutResponse(
                batch_id=batch_id,
                status=JobStatus.POLICY_REJECTED.value,
                execution_mode=ExecutionMode.PARALLEL_FANOUT,
                shard_count=shard_count,
                estimated_usd_equiv=total_usd,
                requires_confirmation=False,
                confirmation_reason=(
                    "HF_ZEROGPU_BATCH_FORBIDDEN: hf_zerogpu cannot be used for "
                    "PARALLEL_FANOUT or automated batches."
                ),
                shards=[],
            )

        if (shard_count > FANOUT_PREVIEW_SHARD_LIMIT or total_usd > FANOUT_PREVIEW_USD_LIMIT) and not (
            req.confirmed
        ):
            reasons: list[str] = []
            if shard_count > FANOUT_PREVIEW_SHARD_LIMIT:
                reasons.append(f"shard_count {shard_count} > {FANOUT_PREVIEW_SHARD_LIMIT}")
            if total_usd > FANOUT_PREVIEW_USD_LIMIT:
                reasons.append(f"estimated_usd_equiv ${total_usd:.2f} > ${FANOUT_PREVIEW_USD_LIMIT:.2f}")
            return FanoutResponse(
                batch_id=batch_id,
                status=JobStatus.PREVIEW_REQUIRED.value,
                execution_mode=ExecutionMode.PARALLEL_FANOUT,
                shard_count=shard_count,
                estimated_usd_equiv=total_usd,
                requires_confirmation=True,
                confirmation_reason=f"Confirmation required: {'; '.join(reasons)}.",
                shards=[],
            )

        if self.repo.get_project(req.project_id) is None:
            raise LookupError(f"Project not found: {req.project_id}")

        probe_req = JobSubmitRequest(
            project_id=req.project_id,
            lane=req.lane,
            execution_mode=ExecutionMode.PARALLEL_FANOUT,
            task_type=req.task_type,
            vram_min_gb=req.vram_min_gb,
            privacy_level=req.privacy_level,
            commercial_flag=req.commercial_flag,
            max_budget_usd_equiv=req.max_budget_usd_equiv,
            fallback_policy=req.fallback_policy,
            preferred_provider_id=req.preferred_provider_id,
            payload=(
                {"estimated_usd_equiv": req.estimated_usd_per_shard}
                if req.estimated_usd_per_shard > 0.0
                else {}
            ),
        )
        eligible, _ = await self.policy.select_candidates(probe_req)

        semaphores: dict[str, asyncio.Semaphore] = {
            p.provider_id: asyncio.Semaphore(max(1, p.settings.custom_concurrency_cap or p.max_concurrency))
            for p in eligible
        }
        tripped_in_batch: set[str] = set()
        batch_state: dict[str, float] = {"spent_usd": 0.0}
        batch_lock = asyncio.Lock()

        outcomes = list(
            await asyncio.gather(
                *[
                    self._run_fanout_shard(
                        idx=idx,
                        batch_id=batch_id,
                        req=req,
                        shard_payload=shard,
                        eligible=eligible,
                        semaphores=semaphores,
                        tripped_in_batch=tripped_in_batch,
                        batch_state=batch_state,
                        batch_lock=batch_lock,
                    )
                    for idx, shard in enumerate(req.shards)
                ]
            )
        )
        outcomes.sort(key=lambda item: item[0])

        shard_results = [item[1] for item in outcomes]
        frame_manifest: list[dict[str, Any]] = []
        provider_shard_counts: dict[str, int] = {}
        completed_usd_total = 0.0
        failed_shard_count = 0

        for idx, job_view, est_usd in outcomes:
            shard_payload = req.shards[idx]
            result_dict = job_view.result
            if isinstance(result_dict, dict):
                digest: str | None = str(
                    result_dict.get("sha256")
                    or result_dict.get("result_sha256")
                    or result_dict.get("work_digest_sha256")
                    or compute_canonical_sha256(result_dict)
                )
            else:
                digest = None

            if job_view.status == JobStatus.COMPLETED.value:
                pid = job_view.selected_provider_id or "unknown"
                provider_shard_counts[pid] = provider_shard_counts.get(pid, 0) + 1
                completed_usd_total += est_usd
            else:
                failed_shard_count += 1

            frame_manifest.append(
                {
                    "shard_index": idx,
                    "frame": shard_payload.get("frame"),
                    "job_id": job_view.job_id,
                    "provider_id": job_view.selected_provider_id,
                    "status": job_view.status,
                    "sha256": digest,
                    "estimated_usd_equiv": round(est_usd, 6),
                    "failover_chain": job_view.failover_chain,
                }
            )

        if all(j.status == JobStatus.COMPLETED.value for j in shard_results):
            batch_status = JobStatus.COMPLETED.value
        elif any(j.status == JobStatus.COMPLETED.value for j in shard_results):
            batch_status = "PARTIAL_COMPLETED"
        elif any(j.status == JobStatus.BLOCKED_KILL_SWITCH.value for j in shard_results):
            batch_status = JobStatus.BLOCKED_KILL_SWITCH.value
        elif all(j.status == JobStatus.POLICY_REJECTED.value for j in shard_results):
            batch_status = JobStatus.POLICY_REJECTED.value
        else:
            batch_status = JobStatus.FAILED.value

        return FanoutResponse(
            batch_id=batch_id,
            status=batch_status,
            execution_mode=ExecutionMode.PARALLEL_FANOUT,
            shard_count=shard_count,
            estimated_usd_equiv=total_usd,
            requires_confirmation=False,
            shards=shard_results,
            frame_manifest=frame_manifest,
            provider_shard_counts=provider_shard_counts,
            total_usd_equiv=round(completed_usd_total, 6),
            failed_shard_count=failed_shard_count,
        )
