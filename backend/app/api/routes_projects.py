"""Projects and SHA-256 hashed API key management routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.core.contracts import (
    ProjectKeyCreatedResponse,
    ProjectKeyCreateRequest,
    ProjectKeyView,
    ProjectView,
)

router = APIRouter(prefix="/v1/projects", tags=["projects"])


@router.get("", response_model=list[ProjectView])
def list_projects(request: Request) -> list[ProjectView]:
    return request.app.state.repo.list_projects()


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
