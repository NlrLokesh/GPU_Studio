"""Artifact vault listing and expired-object pruning routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.core.contracts import VaultObjectView, VaultPruneRequest, VaultPruneResponse
from app.storage.base import (
    ArtifactCapExceededError,
    ArtifactIntegrityError,
    ArtifactPolicyError,
    ArtifactStoreError,
)

router = APIRouter(prefix="/v1/vault", tags=["vault"])


@router.get("/local/{object_key:path}")
async def get_local_signed_artifact(
    object_key: str,
    request: Request,
    exp: int = Query(...),
    sig: str = Query(...),
) -> Response:
    vault_stores = getattr(request.app.state, "vault_stores", {})
    local_cas = vault_stores.get("local_cas")
    if local_cas is None:
        raise HTTPException(status_code=503, detail="local_cas vault store is not mounted.")
    if not local_cas.verify_private_url_signature(object_key, exp, sig):
        raise HTTPException(status_code=403, detail="Invalid or expired local artifact signature.")
    row = request.app.state.repo.get_vault_object(
        object_key, storage_backend="local_cas", include_deleted=False
    )
    if row is None:
        raise HTTPException(status_code=404, detail=f"Local artifact not found: {object_key}")
    try:
        data = await local_cas.get_bytes(object_key, verify_sha256=True)
    except ArtifactIntegrityError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except ArtifactStoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"X-Artifact-SHA256": row.sha256},
    )


@router.get("/objects", response_model=list[VaultObjectView])
def list_vault_objects(
    request: Request,
    storage_backend: str | None = Query(default=None),
    include_deleted: bool = Query(default=False),
) -> list[VaultObjectView]:
    return request.app.state.repo.list_vault_objects(
        storage_backend=storage_backend,
        include_deleted=include_deleted,
    )


@router.post("/prune", response_model=VaultPruneResponse)
async def prune_vault_objects(body: VaultPruneRequest, request: Request) -> VaultPruneResponse:
    repo = request.app.state.repo
    vault_stores = getattr(request.app.state, "vault_stores", {})
    backend_val = str(body.storage_backend) if body.storage_backend is not None else None

    pruned_keys: list[str] = []
    reclaimed_bytes = 0

    if backend_val is not None:
        store = vault_stores.get(backend_val)
        if store is not None:
            try:
                pruned_keys, reclaimed_bytes = await store.prune_expired(dry_run=body.dry_run)
            except ArtifactPolicyError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except ArtifactCapExceededError as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
        else:
            pruned_keys, reclaimed_bytes = repo.prune_expired_vault_objects(
                storage_backend=backend_val,
                dry_run=body.dry_run,
            )
    else:
        for store in vault_stores.values():
            try:
                keys, reclaimed = await store.prune_expired(dry_run=body.dry_run)
            except (ArtifactPolicyError, ArtifactCapExceededError):
                # Skip locked Bucket 2 stores (e.g., cloudflare_r2 under STRICT_NO_CARD_MODE).
                continue
            pruned_keys.extend(keys)
            reclaimed_bytes += reclaimed

    if not body.dry_run and pruned_keys:
        repo.log_audit(
            actor=body.actor,
            action="VAULT_PRUNED",
            target_type="r2_objects",
            target_id=backend_val or "all",
            detail={"pruned_count": len(pruned_keys), "reclaimed_bytes": reclaimed_bytes},
        )
    return VaultPruneResponse(
        dry_run=body.dry_run,
        pruned_count=len(pruned_keys),
        reclaimed_bytes=reclaimed_bytes,
        pruned_keys=pruned_keys,
    )
