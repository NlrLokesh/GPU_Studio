"""Health check endpoint."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.config import detect_blender_executable
from app.core.contracts import BucketType

router = APIRouter(prefix="/v1", tags=["health"])


@router.get("/health")
def get_health(request: Request) -> dict[str, Any]:
    repo = request.app.state.repo
    settings = request.app.state.settings
    studio_settings = repo.get_studio_settings()
    providers = repo.list_providers()
    active_count = sum(
        1
        for p in providers
        if p.settings.enabled and p.bucket != BucketType.SUNSET_WATCHLIST
    )
    blender_path = detect_blender_executable(settings.blender_executable)
    return {
        "status": "ok",
        "version": request.app.version,
        "db_journal_mode": repo.get_journal_mode(),
        "blender_53_detected": blender_path is not None,
        "blender_executable": blender_path,
        "strict_no_card_mode": studio_settings.strict_no_card_mode,
        "global_kill_switch": studio_settings.global_kill_switch,
        "active_providers_count": active_count,
    }
