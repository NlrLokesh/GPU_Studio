"""Projects, website/app CRUD, loopback origin validation, and SHA-256 API key routes."""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request

from app.core.contracts import (
    PrivacyLevel,
    ProjectCreatedResponse,
    ProjectCreateRequest,
    ProjectKeyCreatedResponse,
    ProjectKeyCreateRequest,
    ProjectKeyView,
    ProjectUpdateRequest,
    ProjectView,
)

router = APIRouter(prefix="/v1/projects", tags=["projects"])

_ALLOWED_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def is_allowed_loopback_origin(origin: str) -> bool:
    """Strictly validate that an origin is http(s) on localhost/127.0.0.1/::1 with no path/wildcard."""
    cleaned = origin.strip()
    if not cleaned or "*" in cleaned:
        return False
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.params:
        return False
    host = (parsed.hostname or "").lower()
    return host in _ALLOWED_LOOPBACK_HOSTS


def normalize_loopback_origin(origin: str | None) -> str | None:
    if origin is None:
        return None
    cleaned = origin.strip().rstrip("/")
    if not cleaned:
        return None
    if not is_allowed_loopback_origin(cleaned):
        raise HTTPException(
            status_code=400,
            detail=(
                "INVALID_LOCAL_ORIGIN: Only loopback website origins such as "
                "http://localhost:3000 or http://127.0.0.1:5174 are allowed."
            ),
        )
    return cleaned


@router.get("", response_model=list[ProjectView])
def list_projects(request: Request) -> list[ProjectView]:
    return request.app.state.repo.list_projects()


@router.post("", response_model=ProjectCreatedResponse, status_code=201)
def create_project(body: ProjectCreateRequest, request: Request) -> ProjectCreatedResponse:
    repo = request.app.state.repo
    normalized_origin = normalize_loopback_origin(body.local_origin)
    privacy = PrivacyLevel.PRIVATE_SENSITIVE if body.has_private_data else PrivacyLevel.PUBLIC

    project = repo.create_project(
        name=body.name,
        project_type=body.project_type,
        default_commercial=body.is_commercial,
        default_privacy=privacy,
        local_origin=normalized_origin,
        daily_usd_equiv_cap=body.daily_usd_equiv_cap,
        rpm_limit=body.rpm_limit,
    )
    api_key = repo.create_project_key(
        project.project_id,
        body.key_label,
        ["jobs:submit", "jobs:read"],
    )
    refreshed = repo.get_project(project.project_id)
    assert refreshed is not None
    repo.log_audit(
        actor="founder",
        action="PROJECT_CREATED",
        target_type="project",
        target_id=refreshed.project_id,
        detail={
            "name": refreshed.name,
            "project_type": refreshed.project_type,
            "is_commercial": refreshed.default_commercial,
            "default_privacy": refreshed.default_privacy,
            "local_origin": refreshed.local_origin,
        },
    )
    return ProjectCreatedResponse(project=refreshed, api_key=api_key)


@router.patch("/{project_id}", response_model=ProjectView)
def update_project(
    project_id: str,
    body: ProjectUpdateRequest,
    request: Request,
) -> ProjectView:
    repo = request.app.state.repo

    commercial = body.is_commercial if body.is_commercial is not None else body.default_commercial
    if body.has_private_data is not None:
        privacy: PrivacyLevel | None = (
            PrivacyLevel.PRIVATE_SENSITIVE if body.has_private_data else PrivacyLevel.PUBLIC
        )
    else:
        privacy = body.default_privacy

    update_origin = "local_origin" in body.model_fields_set
    normalized_origin = normalize_loopback_origin(body.local_origin) if update_origin else None

    try:
        updated = repo.update_project(
            project_id,
            name=body.name,
            project_type=body.project_type,
            default_commercial=commercial,
            default_privacy=privacy,
            active=body.active,
            local_origin=normalized_origin,
            update_local_origin=update_origin,
            daily_usd_equiv_cap=body.daily_usd_equiv_cap,
            rpm_limit=body.rpm_limit,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    repo.log_audit(
        actor="founder",
        action="PROJECT_UPDATED",
        target_type="project",
        target_id=project_id,
        detail=body.model_dump(exclude_none=True),
    )
    return updated


@router.delete("/{project_id}")
def delete_project(project_id: str, request: Request) -> dict[str, object]:
    repo = request.app.state.repo
    try:
        repo.delete_project(project_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    repo.log_audit(
        actor="founder",
        action="PROJECT_DELETED",
        target_type="project",
        target_id=project_id,
        detail={"deleted": True},
    )
    return {"project_id": project_id, "deleted": True}


@router.post("/{project_id}/keys", response_model=ProjectKeyCreatedResponse, status_code=201)
def create_project_key(
    project_id: str,
    body: ProjectKeyCreateRequest,
    request: Request,
) -> ProjectKeyCreatedResponse:
    repo = request.app.state.repo
    try:
        created = repo.create_project_key(project_id, body.label, body.scopes)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    repo.log_audit(
        actor="founder",
        action="PROJECT_KEY_CREATED",
        target_type="project_api_key",
        target_id=created.key_id,
        detail={"project_id": project_id, "label": body.label, "key_prefix": created.key_prefix},
    )
    return created


@router.get("/{project_id}/keys", response_model=list[ProjectKeyView])
def list_project_keys(project_id: str, request: Request) -> list[ProjectKeyView]:
    repo = request.app.state.repo
    if repo.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")
    return repo.list_project_keys(project_id)


@router.post("/{project_id}/keys/{key_id}/revoke", response_model=ProjectKeyView)
def revoke_project_key(project_id: str, key_id: str, request: Request) -> ProjectKeyView:
    repo = request.app.state.repo
    try:
        revoked = repo.revoke_project_key(project_id, key_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    repo.log_audit(
        actor="founder",
        action="PROJECT_KEY_REVOKED",
        target_type="project_api_key",
        target_id=key_id,
        detail={"project_id": project_id},
    )
    return revoked
