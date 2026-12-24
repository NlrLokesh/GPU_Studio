"""Alert feed, acknowledgment, test notification, and audit log routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.core.contracts import AlertSeverity, AlertView

router = APIRouter(prefix="/v1/alerts", tags=["alerts"])
audit_router = APIRouter(prefix="/v1", tags=["audit"])


class TestNotificationRequest(BaseModel):
    title: str = "Virtual GPU Studio — Watchdog Test Alert"
    message: str = "Verified live telemetry, Windows Desktop Toast, and optional Discord webhook pipeline."
    severity: AlertSeverity = AlertSeverity.INFO


@router.get("", response_model=list[AlertView])
def list_alerts(
    request: Request,
    unacked_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AlertView]:
    return request.app.state.repo.list_alerts(unacked_only=unacked_only, limit=limit)


@router.post("/{alert_id}/ack", response_model=AlertView)
def ack_alert(alert_id: str, request: Request) -> AlertView:
    try:
        return request.app.state.repo.ack_alert(alert_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/test", response_model=AlertView)
async def fire_test_notification(
    request: Request,
    body: TestNotificationRequest | None = None,
) -> AlertView:
    payload = body or TestNotificationRequest()
    return await request.app.state.alerts.fire(
        severity=payload.severity,
        category="WATCHDOG_TEST",
        title=payload.title,
        message=payload.message,
    )


@audit_router.get("/audit-logs")
def list_audit_logs(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return request.app.state.repo.list_audit_logs(limit=limit)
