"""Live-summary endpoint powering the 'LIVE RIGHT NOW' command strip."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from app.api.routes_mcp import read_antigravity_config_status
from app.core.contracts import BreakerState, BucketType, JobStatus
from app.core.provider_catalog import has_provider_credentials

router = APIRouter(prefix="/v1", tags=["live"])

_HEALTHY_STATES = {
    BreakerState.HEALTHY.value,
    BreakerState.WARMING.value,
    BreakerState.DEGRADED_SLOW.value,
}

_LIVE_INFER_LANES = {"LANE_A", "LIVE_INFER"}


def _compute_elapsed_seconds(started_at: str | None, created_at: str) -> float:
    ref = started_at or created_at
    try:
        dt = datetime.fromisoformat(ref)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, round((datetime.now(UTC) - dt).total_seconds(), 1))
    except Exception:
        return 0.0


@router.get("/live-summary")
def get_live_summary(request: Request) -> dict[str, Any]:
    """Return active jobs, next-ready GPU, connected GPU accounts, Antigravity & apps."""
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    settings = request.app.state.settings

    studio_settings = repo.get_studio_settings()
    providers = repo.list_providers()
    projects = repo.list_projects()
    recent_jobs = repo.list_jobs(limit=30)

    projects_by_id = {p.project_id: p for p in projects}
    providers_by_id = {p.provider_id: p for p in providers}

    # 1. Active running/queued jobs right now
    active_jobs: list[dict[str, Any]] = []
    for j in recent_jobs:
        if j.status in {JobStatus.RUNNING.value, JobStatus.QUEUED.value}:
            pid = j.selected_provider_id or "pending"
            prov = providers_by_id.get(pid)
            proj = projects_by_id.get(j.project_id)
            active_jobs.append(
                {
                    "job_id": j.job_id,
                    "project_id": j.project_id,
                    "project_name": proj.name if proj else j.project_id,
                    "task_type": j.task_type,
                    "status": j.status,
                    "provider_id": pid,
                    "provider_display_name": prov.display_name if prov else pid,
                    "elapsed_seconds": _compute_elapsed_seconds(j.started_at, j.created_at),
                }
            )

    # 2. Connected GPU/AI compute providers (exclude STORAGE & SUNSET_WATCHLIST)
    connected_gpu_providers: list[dict[str, Any]] = []
    ready_candidates = []
    for p in providers:
        if p.bucket == BucketType.SUNSET_WATCHLIST.value or p.lane == "STORAGE":
            continue
        creds_ok = has_provider_credentials(p.provider_id, secrets)
        bucket_allowed = p.bucket != BucketType.CARD_VERIFIED.value or (
            not studio_settings.strict_no_card_mode and p.settings.portal_spend_limit_confirmed
        )
        is_connected = bool(
            creds_ok
            and p.settings.enabled
            and bucket_allowed
            and p.breaker.state in _HEALTHY_STATES
            and p.locked_reason is None
        )
        connected_gpu_providers.append(
            {
                "provider_id": p.provider_id,
                "display_name": p.display_name,
                "bucket": p.bucket,
                "lane": p.lane,
                "credentials_configured": creds_ok,
                "enabled": p.settings.enabled,
                "state": p.breaker.state,
                "locked_reason": p.locked_reason,
                "connected": is_connected,
                "priority_weight": p.settings.priority_weight,
            }
        )
        if is_connected and p.lane in _LIVE_INFER_LANES:
            ready_candidates.append(p)

    ready_candidates.sort(key=lambda item: (item.settings.priority_weight, item.provider_id))

    # 3. Active GPU right now (busy vs frozen vs ready+backup)
    if active_jobs:
        first_active = active_jobs[0]
        active_gpu_right_now = {
            "status": "BUSY",
            "provider_id": first_active["provider_id"],
            "display_name": first_active["provider_display_name"],
            "task_type": first_active["task_type"],
            "job_id": first_active["job_id"],
            "elapsed_seconds": first_active["elapsed_seconds"],
            "backup_chain": [
                {"provider_id": c.provider_id, "display_name": c.display_name}
                for c in ready_candidates
                if c.provider_id != first_active["provider_id"]
            ],
        }
    elif studio_settings.global_kill_switch:
        active_gpu_right_now = {
            "status": "FROZEN",
            "provider_id": "local_cpu",
            "display_name": "Cloud GPUs Frozen (Local CPU Safe Fallback Only)",
            "task_type": None,
            "job_id": None,
            "elapsed_seconds": 0.0,
            "backup_chain": [],
        }
    elif ready_candidates:
        primary = ready_candidates[0]
        backups = ready_candidates[1:]
        active_gpu_right_now = {
            "status": "READY",
            "provider_id": primary.provider_id,
            "display_name": primary.display_name,
            "task_type": None,
            "job_id": None,
            "elapsed_seconds": 0.0,
            "backup_chain": [
                {"provider_id": b.provider_id, "display_name": b.display_name} for b in backups
            ],
        }
    else:
        local = providers_by_id.get("local_cpu")
        active_gpu_right_now = {
            "status": "READY",
            "provider_id": "local_cpu",
            "display_name": local.display_name if local else "Local Windows CPU",
            "task_type": None,
            "job_id": None,
            "elapsed_seconds": 0.0,
            "backup_chain": [],
        }

    # 4. Antigravity MCP bridge status
    override_cfg = getattr(request.app.state, "antigravity_mcp_config_path", None)
    cfg_path: Path | None = Path(override_cfg) if override_cfg else None
    mcp_status = read_antigravity_config_status(settings=settings, config_path=cfg_path)

    # 5. Connected vs paused apps
    apps_list = [
        {
            "project_id": proj.project_id,
            "name": proj.name,
            "project_type": proj.project_type,
            "active": proj.active,
            "is_sample": proj.is_sample,
            "local_origin": proj.local_origin,
            "default_commercial": proj.default_commercial,
            "default_privacy": proj.default_privacy,
            "active_key_count": proj.active_key_count,
        }
        for proj in projects
    ]
    connected_apps_count = sum(1 for a in apps_list if a["active"])
    paused_apps_count = len(apps_list) - connected_apps_count

    return {
        "active_jobs": active_jobs,
        "active_gpu_right_now": active_gpu_right_now,
        "connected_gpu_providers": connected_gpu_providers,
        "connected_gpu_count": sum(1 for p in connected_gpu_providers if p["connected"]),
        "antigravity_bridge": {
            "installed_in_config": mcp_status["installed_in_antigravity"],
            "mcp_paused": not studio_settings.mcp_bridge_enabled,
            "mcp_bridge_enabled": studio_settings.mcp_bridge_enabled,
            "config_path": mcp_status["config_path"],
            "last_seen_at": studio_settings.last_mcp_activity_at,
        },
        "connected_apps": {
            "connected_count": connected_apps_count,
            "paused_count": paused_apps_count,
            "apps": apps_list,
        },
    }
