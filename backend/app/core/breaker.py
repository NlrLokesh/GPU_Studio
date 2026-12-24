"""7-state Circuit Breaker FSM with strict founder acknowledgment and permanent lock enforcement."""

from __future__ import annotations

from app.core.alerts import AlertService
from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    AlertSeverity,
    BreakerState,
    CircuitBreakerView,
    TelemetryEventType,
)
from app.core.ws_bus import TelemetryBus
from app.db.database import utc_now_iso
from app.db.repositories import StudioRepository

ROUTABLE_BREAKER_STATES: frozenset[BreakerState] = frozenset(
    {BreakerState.HEALTHY, BreakerState.WARMING, BreakerState.DEGRADED_SLOW}
)

FOUNDER_LOCKED_STATES: frozenset[BreakerState] = frozenset(
    {
        BreakerState.SOFT_CAP_LOCKED,
        BreakerState.EXHAUSTED_STOPPED,
        BreakerState.SERVICE_DISCONTINUED_HALTED,
        BreakerState.MANUAL_RESET_REQUIRED,
    }
)


class CircuitBreakerService:
    """Manages provider breaker state transitions, alerts, audit logs, and telemetry events."""

    def __init__(self, repo: StudioRepository, alerts: AlertService, ws_bus: TelemetryBus) -> None:
        self.repo = repo
        self.alerts = alerts
        self.ws_bus = ws_bus

    async def _emit_state(self, breaker: CircuitBreakerView, reason: str) -> None:
        await self.ws_bus.emit(
            TelemetryEventType.PROVIDER_STATE_CHANGED,
            {
                "provider_id": breaker.provider_id,
                "state": breaker.state,
                "consecutive_failures": breaker.consecutive_failures,
                "requires_founder_ack": breaker.requires_founder_ack,
                "last_error_code": breaker.last_error_code,
                "last_error_message": breaker.last_error_message,
                "reason": reason,
            },
            provider_id=breaker.provider_id,
        )

    async def trip_soft_cap(self, provider_id: str, message: str) -> CircuitBreakerView:
        now = utc_now_iso()
        breaker = self.repo.update_breaker(
            provider_id,
            state=BreakerState.SOFT_CAP_LOCKED,
            last_error_code="SOFT_CAP_REACHED",
            update_last_error_code=True,
            last_error_message=message,
            update_last_error_message=True,
            tripped_at=now,
            update_tripped_at=True,
            requires_founder_ack=True,
        )
        await self.alerts.fire(
            severity=AlertSeverity.CRITICAL,
            category="SOFT_CAP_LOCKED",
            title=f"{provider_id} locked at soft cap",
            message=message,
            provider_id=provider_id,
        )
        await self._emit_state(breaker, "SOFT_CAP_LOCKED")
        return breaker

    async def trip_exhausted_402(
        self,
        provider_id: str,
        error_message: str,
        *,
        error_code: str = "HTTP_402_EXHAUSTED",
        category: str = "EXHAUSTED_402",
    ) -> CircuitBreakerView:
        now = utc_now_iso()
        breaker = self.repo.update_breaker(
            provider_id,
            state=BreakerState.EXHAUSTED_STOPPED,
            last_failure_at=now,
            update_last_failure_at=True,
            last_error_code=error_code,
            update_last_error_code=True,
            last_error_message=error_message,
            update_last_error_message=True,
            tripped_at=now,
            update_tripped_at=True,
            requires_founder_ack=True,
        )
        title = (
            f"{provider_id} exhausted (Daily Quota)"
            if category == "DAILY_QUOTA_EXHAUSTED"
            else f"{provider_id} exhausted (HTTP 402)"
        )
        await self.alerts.fire(
            severity=AlertSeverity.CRITICAL,
            category=category,
            title=title,
            message=error_message,
            provider_id=provider_id,
        )
        await self._emit_state(breaker, error_code)
        return breaker

    async def trip_service_discontinued(
        self, provider_id: str, error_code: str, error_message: str
    ) -> CircuitBreakerView:
        now = utc_now_iso()
        breaker = self.repo.update_breaker(
            provider_id,
            state=BreakerState.SERVICE_DISCONTINUED_HALTED,
            last_failure_at=now,
            update_last_failure_at=True,
            last_error_code=error_code,
            update_last_error_code=True,
            last_error_message=error_message,
            update_last_error_message=True,
            tripped_at=now,
            update_tripped_at=True,
            requires_founder_ack=True,
        )
        await self.alerts.fire(
            severity=AlertSeverity.EMERGENCY,
            category="SERVICE_DISCONTINUED",
            title=f"{provider_id} HALTED (Service Discontinued)",
            message=f"{error_code}: {error_message}",
            provider_id=provider_id,
        )
        await self._emit_state(breaker, "SERVICE_DISCONTINUED_HALTED")
        return breaker

    async def record_transient_failure(
        self, provider_id: str, error_code: str, error_message: str
    ) -> CircuitBreakerView:
        current = self.repo.get_breaker(provider_id)
        if BreakerState(current.state) in FOUNDER_LOCKED_STATES:
            return current

        now = utc_now_iso()
        failures = current.consecutive_failures + 1
        first_fail = current.first_failure_at or now
        if failures == 1:
            next_state = BreakerState.WARMING
            req_ack = False
            tripped_at = None
            alert_sev: AlertSeverity | None = None
        elif failures == 2:
            next_state = BreakerState.DEGRADED_SLOW
            req_ack = False
            tripped_at = None
            alert_sev = AlertSeverity.WARNING
        else:
            next_state = BreakerState.MANUAL_RESET_REQUIRED
            req_ack = True
            tripped_at = now
            alert_sev = AlertSeverity.CRITICAL

        breaker = self.repo.update_breaker(
            provider_id,
            state=next_state,
            consecutive_failures=failures,
            first_failure_at=first_fail,
            update_first_failure_at=True,
            last_failure_at=now,
            update_last_failure_at=True,
            last_error_code=error_code,
            update_last_error_code=True,
            last_error_message=error_message,
            update_last_error_message=True,
            tripped_at=tripped_at,
            update_tripped_at=(tripped_at is not None),
            requires_founder_ack=req_ack,
        )
        if alert_sev is not None:
            await self.alerts.fire(
                severity=alert_sev,
                category="TRANSIENT_FAILURE",
                title=f"{provider_id} moved to {next_state.value}",
                message=f"Consecutive failures={failures} ({error_code}): {error_message}",
                provider_id=provider_id,
            )
        await self._emit_state(breaker, error_code)
        return breaker

    async def record_success(self, provider_id: str) -> CircuitBreakerView:
        current = self.repo.get_breaker(provider_id)
        current_state = BreakerState(current.state)
        if current_state not in ROUTABLE_BREAKER_STATES:
            return current
        if current_state == BreakerState.HEALTHY and current.consecutive_failures == 0:
            return current

        breaker = self.repo.update_breaker(
            provider_id,
            state=BreakerState.HEALTHY,
            consecutive_failures=0,
            first_failure_at=None,
            update_first_failure_at=True,
            last_error_code=None,
            update_last_error_code=True,
            last_error_message=None,
            update_last_error_message=True,
            tripped_at=None,
            update_tripped_at=True,
            cooldown_until=None,
            update_cooldown_until=True,
            requires_founder_ack=False,
        )
        await self._emit_state(breaker, "RECOVERED_ON_SUCCESS")
        return breaker

    def try_auto_reset(self, provider_id: str) -> bool:
        """Strictly refuse auto-reset for locked/discontinued/permanently locked providers."""
        if provider_id in PERMANENTLY_LOCKED_PROVIDERS:
            return False
        current = self.repo.get_breaker(provider_id)
        current_state = BreakerState(current.state)
        if current_state in FOUNDER_LOCKED_STATES or current.requires_founder_ack:
            return False
        return current_state == BreakerState.HEALTHY

    async def manual_trip(
        self,
        provider_id: str,
        *,
        state: BreakerState = BreakerState.MANUAL_RESET_REQUIRED,
        error_code: str = "MANUAL_TRIP",
        error_message: str = "Manually tripped by operator",
        actor: str = "founder",
    ) -> CircuitBreakerView:
        if state == BreakerState.SERVICE_DISCONTINUED_HALTED:
            breaker = await self.trip_service_discontinued(provider_id, error_code, error_message)
        elif state == BreakerState.SOFT_CAP_LOCKED:
            breaker = await self.trip_soft_cap(provider_id, error_message)
        elif state == BreakerState.EXHAUSTED_STOPPED:
            category = "DAILY_QUOTA_EXHAUSTED" if error_code == "DAILY_QUOTA_EXHAUSTED" else "EXHAUSTED_402"
            breaker = await self.trip_exhausted_402(
                provider_id,
                error_message,
                error_code=error_code,
                category=category,
            )
        else:
            now = utc_now_iso()
            breaker = self.repo.update_breaker(
                provider_id,
                state=state,
                last_error_code=error_code,
                update_last_error_code=True,
                last_error_message=error_message,
                update_last_error_message=True,
                tripped_at=now,
                update_tripped_at=True,
                requires_founder_ack=(state in FOUNDER_LOCKED_STATES),
            )
            await self._emit_state(breaker, error_code)

        self.repo.log_audit(
            actor=actor,
            action="BREAKER_MANUAL_TRIP",
            target_type="provider",
            target_id=provider_id,
            detail={"state": breaker.state, "error_code": error_code, "error_message": error_message},
        )
        return breaker

    async def reset_breaker(
        self,
        provider_id: str,
        *,
        founder_confirmed: bool = False,
        actor: str = "founder",
    ) -> CircuitBreakerView:
        if provider_id in PERMANENTLY_LOCKED_PROVIDERS:
            reason = PERMANENTLY_LOCKED_PROVIDERS[provider_id]
            raise ValueError(
                f"Provider '{provider_id}' is permanently locked ({reason}) and cannot be reset."
            )

        current = self.repo.get_breaker(provider_id)
        if current.requires_founder_ack and not founder_confirmed:
            raise PermissionError(
                f"Provider '{provider_id}' is in {current.state} and requires "
                "founder_confirmed=True to reset."
            )

        breaker = self.repo.update_breaker(
            provider_id,
            state=BreakerState.HEALTHY,
            consecutive_failures=0,
            first_failure_at=None,
            update_first_failure_at=True,
            last_error_code=None,
            update_last_error_code=True,
            last_error_message=None,
            update_last_error_message=True,
            tripped_at=None,
            update_tripped_at=True,
            cooldown_until=None,
            update_cooldown_until=True,
            requires_founder_ack=False,
        )
        self.repo.log_audit(
            actor=actor,
            action="BREAKER_RESET",
            target_type="provider",
            target_id=provider_id,
            detail={
                "previous_state": current.state,
                "new_state": breaker.state,
                "founder_confirmed": founder_confirmed,
            },
        )
        await self._emit_state(breaker, "FOUNDER_RESET")
        return breaker
