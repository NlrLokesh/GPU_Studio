"""Chaos fault-injection routes (gated off in production)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.core.contracts import ChaosInjectRequest

router = APIRouter(prefix="/v1/chaos", tags=["chaos"])


def _require_non_production(request: Request, action: str, target_id: str | None = None) -> None:
    env = str(request.app.state.settings.studio_env or "").strip().lower()
    if env == "production":
        request.app.state.repo.log_audit(
            actor="security_guard",
            action="CHAOS_BLOCKED_IN_PRODUCTION",
            target_type="chaos",
            target_id=target_id or action,
            detail={"path": request.url.path, "method": request.method, "studio_env": env},
        )
        raise HTTPException(
            status_code=403,
            detail=(
                "CHAOS_DISABLED_IN_PRODUCTION: Chaos fault injection routes are disabled "
                "when STUDIO_ENV=production."
            ),
        )


@router.post("/inject", response_model=ChaosInjectRequest)
def inject_fault(body: ChaosInjectRequest, request: Request) -> ChaosInjectRequest:
    _require_non_production(request, "inject", body.provider_id)
    repo = request.app.state.repo
    if repo.get_provider(body.provider_id) is None:
        raise HTTPException(status_code=404, detail=f"Provider not found: {body.provider_id}")
    return request.app.state.chaos.inject(body)


@router.delete("/inject/{provider_id}")
def clear_fault(provider_id: str, request: Request) -> dict[str, Any]:
    _require_non_production(request, "clear", provider_id)
    removed = request.app.state.chaos.clear(provider_id)
    return {"provider_id": provider_id, "cleared": removed}


@router.get("/faults", response_model=list[ChaosInjectRequest])
def list_faults(request: Request) -> list[ChaosInjectRequest]:
    _require_non_production(request, "list", "faults")
    return request.app.state.chaos.list_faults()
