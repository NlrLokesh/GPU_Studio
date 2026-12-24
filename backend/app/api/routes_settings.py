"""Studio settings and emergency kill-switch endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.contracts import (
    AlertSeverity,
    KillSwitchRequest,
    StudioSettingsUpdateRequest,
    StudioSettingsView,
    TelemetryEventType,
)

router = APIRouter(prefix="/v1/settings", tags=["settings"])


@router.get("/studio", response_model=StudioSettingsView)
def get_studio_settings(request: Request) -> StudioSettingsView:
    return request.app.state.repo.get_studio_settings()


@router.patch("/studio", response_model=StudioSettingsView)
def update_studio_settings(
    body: StudioSettingsUpdateRequest,
    request: Request,
) -> StudioSettingsView:
    repo = request.app.state.repo
    update_webhook_ref = "webhook_discord_url_ref" in body.model_fields_set
    updated = repo.update_studio_settings(
        strict_no_card_mode=body.strict_no_card_mode,
        active_artifact_backend=body.active_artifact_backend,
        webhook_discord_url_ref=body.webhook_discord_url_ref,
        update_webhook_ref=update_webhook_ref,
        windows_toast_enabled=body.windows_toast_enabled,
        mcp_bridge_enabled=body.mcp_bridge_enabled,
    )
    audit_detail = body.model_dump(exclude_none=True)
    if "webhook_discord_url_ref" in audit_detail:
        raw_ref = str(audit_detail["webhook_discord_url_ref"])
        audit_detail["webhook_discord_url_ref"] = (
            raw_ref if raw_ref.startswith("env:") else "[REDACTED_URL]"
        )
    repo.log_audit(
        actor=body.actor,
        action="STUDIO_SETTINGS_UPDATED",
        target_type="studio_settings",
        target_id="1",
        detail=audit_detail,
    )
    return updated


@router.post("/kill-switch", response_model=StudioSettingsView)
async def set_kill_switch(body: KillSwitchRequest, request: Request) -> StudioSettingsView:
    repo = request.app.state.repo
    alerts = request.app.state.alerts
    ws_bus = request.app.state.ws_bus

    updated = repo.update_studio_settings(global_kill_switch=body.engaged)
    repo.log_audit(
        actor=body.actor,
        action="KILL_SWITCH_ENGAGED" if body.engaged else "KILL_SWITCH_RELEASED",
        target_type="studio_settings",
        target_id="1",
        detail={"engaged": body.engaged, "reason": body.reason},
    )
    await alerts.fire(
        severity=AlertSeverity.EMERGENCY if body.engaged else AlertSeverity.INFO,
        category="KILL_SWITCH",
        title="Global kill switch ENGAGED" if body.engaged else "Global kill switch RELEASED",
        message=body.reason,
    )
    await ws_bus.emit(
        TelemetryEventType.KILL_SWITCH_CHANGED,
        {
            "global_kill_switch": updated.global_kill_switch,
            "reason": body.reason,
            "actor": body.actor,
        },
    )
    return updated
