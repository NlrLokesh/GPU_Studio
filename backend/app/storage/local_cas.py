"""Local Content-Addressable Store (CAS) backed by SHA-256 blobs and HMAC-signed loopback URLs."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import secrets
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.storage.base import (
    ArtifactIntegrityError,
    ArtifactStore,
    ArtifactStoreError,
    StoredArtifact,
    assert_private_acl,
    compute_sha256,
    validate_presign_ttl,
)


class LocalCasStore(ArtifactStore):
    """Deduplicating local filesystem CAS with SHA-256 integrity checks and signed loopback URLs."""

    backend_name = "local_cas"

    def __init__(
        self,
        repo: StudioRepository,
        vault_dir: str | Path,
        secret_store: SecretStore | None = None,
        *,
        port: int = 8787,
    ) -> None:
        self.repo = repo
        self.vault_dir = Path(vault_dir)
        self.blobs_dir = self.vault_dir / "blobs"
        self.secret_store = secret_store or SecretStore()
        self.port = port

        configured_secret = self.secret_store.get_secret("STUDIO_LOCAL_URL_SECRET")
        if configured_secret:
            self._hmac_key = configured_secret.encode("utf-8")
        else:
            self._hmac_key = secrets.token_bytes(32)

    def _blob_path(self, sha256_hex: str) -> Path:
        return self.blobs_dir / sha256_hex[:2] / sha256_hex

    def _write_blob_atomic(self, blob_path: Path, data: bytes) -> None:
        blob_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=blob_path.parent, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, blob_path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()

    async def put_bytes(
        self,
        object_key: str,
        data: bytes,
        *,
        object_type: str = "output",
        project_id: str | None = None,
        pinned: bool = False,
        ttl_seconds: int | None = None,
        expected_sha256: str | None = None,
        public: bool = False,
        acl: str | None = None,
    ) -> StoredArtifact:
        assert_private_acl(public=public, acl=acl, backend_label="LOCAL_CAS")

        sha = compute_sha256(data)
        if expected_sha256 is not None and sha.lower() != expected_sha256.lower():
            raise ArtifactIntegrityError(
                f"SHA-256 mismatch on upload for '{object_key}': "
                f"expected={expected_sha256.lower()}, actual={sha}"
            )

        blob_path = self._blob_path(sha)
        deduplicated = blob_path.is_file()
        if not deduplicated:
            self._write_blob_atomic(blob_path, data)

        expires_at: str | None = None
        if ttl_seconds is not None:
            expires_at = (datetime.now(UTC) + timedelta(seconds=ttl_seconds)).isoformat()

        self.repo.insert_vault_object(
            object_key=object_key,
            storage_backend=self.backend_name,
            bucket_name=self.backend_name,
            object_type=object_type,
            size_bytes=len(data),
            sha256=sha,
            project_id=project_id,
            pinned=pinned,
            expires_at=expires_at,
        )
        return StoredArtifact(
            object_key=object_key,
            storage_backend=self.backend_name,
            bucket_name=self.backend_name,
            size_bytes=len(data),
            sha256=sha,
            pinned=pinned,
            expires_at=expires_at,
            private_url=self.generate_private_url(object_key),
            deduplicated=deduplicated,
        )

    async def get_bytes(self, object_key: str, *, verify_sha256: bool = True) -> bytes:
        row = self.repo.get_vault_object(
            object_key,
            storage_backend=self.backend_name,
            include_deleted=False,
        )
        if row is None:
            raise ArtifactStoreError(f"Local CAS artifact not found: {object_key}")

        blob_path = self._blob_path(row.sha256)
        if not blob_path.is_file():
            raise ArtifactIntegrityError(
                f"Local CAS blob missing for '{object_key}' (sha256={row.sha256})"
            )

        data = blob_path.read_bytes()
        if verify_sha256:
            actual_sha = compute_sha256(data)
            if actual_sha.lower() != row.sha256.lower():
                raise ArtifactIntegrityError(
                    f"SHA-256 tamper/corruption detected for '{object_key}': "
                    f"expected={row.sha256.lower()}, actual={actual_sha}"
                )
        return data

    def _compute_signature(self, object_key: str, exp: int) -> str:
        msg = f"{object_key}:{exp}".encode()
        return hmac.new(self._hmac_key, msg, hashlib.sha256).hexdigest()

    def generate_private_url(self, object_key: str, expires_in_seconds: int = 900) -> str:
        validate_presign_ttl(expires_in_seconds)
        exp = int(time.time()) + int(expires_in_seconds)
        sig = self._compute_signature(object_key, exp)
        return f"http://127.0.0.1:{self.port}/v1/vault/local/{object_key}?exp={exp}&sig={sig}"

    def verify_private_url_signature(self, object_key: str, exp: int, sig: str) -> bool:
        if int(time.time()) > int(exp):
            return False
        expected = self._compute_signature(object_key, int(exp))
        return hmac.compare_digest(expected, sig)

    async def prune_expired(
        self,
        *,
        dry_run: bool = False,
        now: str | None = None,
    ) -> tuple[list[str], int]:
        pruned_keys, reclaimed_bytes = self.repo.prune_expired_vault_objects(
            now=now,
            storage_backend=self.backend_name,
            dry_run=dry_run,
        )
        if not dry_run and pruned_keys:
            pruned_rows = self.repo.get_vault_objects_by_keys(pruned_keys)
            unique_hashes = {r.sha256 for r in pruned_rows}
            for sha in unique_hashes:
                remaining_refs = self.repo.count_active_vault_refs_by_sha256(
                    sha,
                    storage_backend=self.backend_name,
                )
                if remaining_refs == 0:
                    with contextlib.suppress(FileNotFoundError):
                        self._blob_path(sha).unlink()
        return pruned_keys, reclaimed_bytes
