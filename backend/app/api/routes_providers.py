"""Provider inventory, guarded settings updates, recalibration, and breaker trip/reset routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    BreakerState,
    BucketType,
    CircuitBreakerView,
    ProviderConnectionInfo,
    ProviderConnectRequest,
    ProviderDisconnectRequest,
    ProviderSettingsUpdateRequest,
    ProviderView,
    RecalibrateRequest,
    TelemetryEventType,
    TripOrResetBreakerRequest,
)
from app.core.provider_catalog import (
    PROVIDER_CATALOG,
    build_connection_info,
    probe_provider_connection,
)

router = APIRouter(prefix="/v1/providers", tags=["providers"])


@router.get("", response_model=list[ProviderView])
def list_providers(request: Request) -> list[ProviderView]:
    return request.app.state.repo.list_providers()


@router.get("/{provider_id}/connection", response_model=ProviderConnectionInfo)
def get_provider_connection(provider_id: str, request: Request) -> ProviderConnectionInfo:
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    provider = repo.get_provider(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {provider_id}")
    return build_connection_info(provider, secrets)


@router.post("/{provider_id}/connect")
async def connect_provider(
    provider_id: str,
    body: ProviderConnectRequest,
    request: Request,
) -> dict[str, Any]:
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    ws_bus = request.app.state.ws_bus
    provider = repo.get_provider(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {provider_id}")

    if provider_id in PERMANENTLY_LOCKED_PROVIDERS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Provider '{provider_id}' is permanently locked as "
                f"{PERMANENTLY_LOCKED_PROVIDERS[provider_id]}."
            ),
        )
    if provider.bucket == BucketType.SUNSET_WATCHLIST:
        raise HTTPException(
            status_code=403,
            detail=f"SUNSET_WATCHLIST provider '{provider_id}' cannot be connected.",
        )

    meta = PROVIDER_CATALOG.get(provider_id)
    cleaned_creds: dict[str, str] = {}
    for k, v in body.credentials.items():
        val = str(v).strip()
        if val:
            cleaned_creds[k] = val

    # Validate required fields (allowing already-saved credentials in SecretStore if not re-entered)
    effective_creds: dict[str, str] = {}
    if meta is not None:
        missing: list[str] = []
        for field in meta.fields:
            entered = cleaned_creds.get(field.key)
            existing = secrets.get_secret(field.key)
            final_val = entered or existing
            if field.required and not final_val:
                missing.append(field.label)
            elif final_val:
                effective_creds[field.key] = final_val
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Missing required field(s): {', '.join(missing)}.",
            )
    else:
        effective_creds = dict(cleaned_creds)

    probe_status = "SKIPPED"
    probe_message = "Credentials saved without live test."
    if body.test_connection:
        probe_transport = getattr(request.app.state, "probe_transports", {}).get(provider_id)
        try:
            probe_status, probe_message = await probe_provider_connection(
                provider_id,
                effective_creds,
                transport=probe_transport,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Persist entered credentials strictly in SecretStore (OS Credential Manager), NEVER SQLite
    stored_fields: list[str] = []
    for k, v in cleaned_creds.items():
        secrets.set_secret(k, v)
        stored_fields.append(k)

    studio_settings = repo.get_studio_settings()
    if body.portal_spend_limit_confirmed is not None:
        repo.update_provider_settings(
            provider_id,
            portal_spend_limit_confirmed=body.portal_spend_limit_confirmed,
        )
        provider = repo.get_provider(provider_id)
        assert provider is not None

    can_enable = True
    warning: str | None = None
    if provider.bucket == BucketType.CARD_VERIFIED:
        if studio_settings.strict_no_card_mode:
            can_enable = False
            warning = (
                "Credentials saved securely, but No-Card Free Mode is ON so this Bucket 2 "
                "provider remains paused until you turn off No-Card Mode."
            )
        elif not provider.settings.portal_spend_limit_confirmed:
            can_enable = False
            warning = (
                "Credentials saved securely. Confirm your Portal $0 Spend Limit first before enabling."
            )

    if can_enable:
        repo.update_provider_settings(provider_id, enabled=True)

    repo.log_audit(
        actor=body.actor,
        action="PROVIDER_CONNECTED",
        target_type="provider",
        target_id=provider_id,
        detail={
            "fields_updated": stored_fields,
            "probe_status": probe_status,
            "enabled": can_enable,
        },
    )
    updated = repo.get_provider(provider_id)
    assert updated is not None
    await ws_bus.emit(
        TelemetryEventType.PROVIDER_STATE_CHANGED,
        {
            "provider_id": provider_id,
            "enabled": updated.settings.enabled,
            "credentials_configured": True,
            "state": updated.breaker.state,
        },
        provider_id=provider_id,
    )
    return {
        "provider": updated.model_dump(mode="json"),
        "connection": build_connection_info(updated, secrets).model_dump(mode="json"),
        "probe_status": probe_status,
        "probe_message": probe_message,
        "warning": warning,
    }


@router.post("/{provider_id}/disconnect")
async def disconnect_provider(
    provider_id: str,
    request: Request,
    body: ProviderDisconnectRequest | None = None,
) -> dict[str, Any]:
    req_body = body or ProviderDisconnectRequest()
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    ws_bus = request.app.state.ws_bus
    provider = repo.get_provider(provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {provider_id}")

    repo.update_provider_settings(provider_id, enabled=False)

    cleared_fields: list[str] = []
    if req_body.clear_credentials:
        meta = PROVIDER_CATALOG.get(provider_id)
        if meta is not None:
            for field in meta.fields:
                secrets.delete_secret(field.key)
                cleared_fields.append(field.key)

    repo.log_audit(
        actor=req_body.actor,
        action="PROVIDER_DISCONNECTED",
        target_type="provider",
        target_id=provider_id,
        detail={
            "clear_credentials": req_body.clear_credentials,
            "cleared_fields": cleared_fields,
        },
    )
    updated = repo.get_provider(provider_id)
    assert updated is not None
    await ws_bus.emit(
        TelemetryEventType.PROVIDER_STATE_CHANGED,
        {
            "provider_id": provider_id,
            "enabled": updated.settings.enabled,
            "credentials_configured": build_connection_info(updated, secrets).credentials_configured,
            "state": updated.breaker.state,
        },
        provider_id=provider_id,
    )
    return {
        "provider": updated.model_dump(mode="json"),
        "connection": build_connection_info(updated, secrets).model_dump(mode="json"),
    }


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
