"""Provider inventory, guarded settings updates, recalibration, and breaker trip/reset routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    BreakerState,
    BucketType,
    CircuitBreakerView,
    ProviderSettingsUpdateRequest,
    ProviderView,
    RecalibrateRequest,
    TelemetryEventType,
    TripOrResetBreakerRequest,
)

router = APIRouter(prefix="/v1/providers", tags=["providers"])


@router.get("", response_model=list[ProviderView])
def list_providers(request: Request) -> list[ProviderView]:
    return request.app.state.repo.list_providers()


@router.patch("/{provider_id}/settings", response_model=ProviderView)
async def update_provider_settings(
    provider_id: str,
    body: ProviderSettingsUpdateRequest,
    request: Request,
) -> ProviderView:
    repo = request.app.state.repo
    ws_bus = request.app.state.ws_bus
    provider = repo.get_provider(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {provider_id}")

    studio_settings = repo.get_studio_settings()
    if provider_id in PERMANENTLY_LOCKED_PROVIDERS and (
        body.enabled is True or body.portal_spend_limit_confirmed is True
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Provider '{provider_id}' is permanently locked as "
                f"{PERMANENTLY_LOCKED_PROVIDERS[provider_id]}."
            ),
        )
    if body.enabled is True:
        if provider.bucket == BucketType.SUNSET_WATCHLIST:
            raise HTTPException(
                status_code=403,
                detail=f"SUNSET_WATCHLIST provider '{provider_id}' cannot be enabled.",
            )
        if provider.bucket == BucketType.CARD_VERIFIED:
            if studio_settings.strict_no_card_mode:
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"STRICT_NO_CARD_MODE_LOCKED: Cannot enable CARD_VERIFIED provider "
                        f"'{provider_id}' while strict_no_card_mode=True."
                    ),
                )
            effective_confirmed = (
                body.portal_spend_limit_confirmed
                if body.portal_spend_limit_confirmed is not None
                else provider.settings.portal_spend_limit_confirmed
            )
            if not effective_confirmed:
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"PORTAL_SPEND_LIMIT_UNCONFIRMED: Confirm portal spend limit before "
                        f"enabling '{provider_id}'."
                    ),
                )

    repo.update_provider_settings(
        provider_id,
        enabled=body.enabled,
        portal_spend_limit_confirmed=body.portal_spend_limit_confirmed,
        soft_cap_pct=body.soft_cap_pct,
        warning_pct=body.warning_pct,
        cost_safety_multiplier=body.cost_safety_multiplier,
        custom_concurrency_cap=body.custom_concurrency_cap,
        priority_weight=body.priority_weight,
    )
    repo.log_audit(
        actor="founder",
        action="PROVIDER_SETTINGS_UPDATED",
        target_type="provider",
        target_id=provider_id,
        detail=body.model_dump(exclude_none=True),
    )
    updated = repo.get_provider(provider_id)
    assert updated is not None
    await ws_bus.emit(
        TelemetryEventType.PROVIDER_STATE_CHANGED,
        {
            "provider_id": provider_id,
            "enabled": updated.settings.enabled,
            "portal_spend_limit_confirmed": updated.settings.portal_spend_limit_confirmed,
            "state": updated.breaker.state,
        },
        provider_id=provider_id,
    )
    return updated


@router.post("/{provider_id}/recalibrate")
async def recalibrate_provider(
    provider_id: str,
    body: RecalibrateRequest,
    request: Request,
) -> dict[str, Any]:
    metering = request.app.state.metering
    try:
        quota, breaker = await metering.recalibrate(provider_id, body)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "provider_id": provider_id,
        "quota": quota.model_dump(mode="json"),
        "breaker": breaker.model_dump(mode="json"),
    }


@router.post("/{provider_id}/trip", response_model=CircuitBreakerView)
async def trip_or_reset_breaker(
    provider_id: str,
    body: TripOrResetBreakerRequest,
    request: Request,
) -> CircuitBreakerView:
    breaker_svc = request.app.state.breaker
    repo = request.app.state.repo
    if repo.get_provider(provider_id) is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {provider_id}")

    try:
        if body.action == "trip":
            target_state = body.state or BreakerState.MANUAL_RESET_REQUIRED
            return await breaker_svc.manual_trip(
                provider_id,
                state=target_state,
                error_code=body.error_code or "MANUAL_TRIP",
                error_message=body.error_message or "Manually tripped via API",
                actor=body.actor,
            )
        return await breaker_svc.reset_breaker(
            provider_id,
            founder_confirmed=body.founder_confirmed,
            actor=body.actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
