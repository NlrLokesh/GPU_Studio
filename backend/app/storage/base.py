"""Abstract artifact store contract, constants, SHA-256 helpers, and typed exceptions."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod

from pydantic import BaseModel

B2_STORAGE_SOFT_CAP_BYTES = int(8.5 * (1024**3))  # 8.5 GiB
B2_EGRESS_SOFT_CAP_BYTES = int(20.0 * (1024**3))  # 20.0 GiB
R2_STORAGE_SOFT_CAP_BYTES = int(8.5 * (1024**3))  # 8.5 GiB
R2_CLASS_A_SOFT_CAP = 800_000
R2_CLASS_B_SOFT_CAP = 8_000_000
BYTES_PER_GIB = float(1024**3)


class ArtifactStoreError(Exception):
    """Base error raised by ArtifactStore backends."""


class ArtifactCapExceededError(ArtifactStoreError):
    """Raised when an operation would exceed storage or egress safety caps."""


class ArtifactIntegrityError(ArtifactStoreError):
    """Raised when SHA-256 verification fails or a blob is missing/corrupt."""


class ArtifactPolicyError(ArtifactStoreError):
    """Raised when a forbidden policy operation is attempted (e.g., public bucket/ACL)."""


class StoredArtifact(BaseModel):
    """Metadata returned when an artifact is persisted in a vault backend."""

    object_key: str
    storage_backend: str
    bucket_name: str
    size_bytes: int
    sha256: str
    pinned: bool
    expires_at: str | None = None
    private_url: str | None = None
    deduplicated: bool = False


def compute_sha256(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def validate_presign_ttl(expires_in_seconds: int) -> None:
    """Enforce short-lived private presigned URL expiry window (1..3600 seconds)."""
    if not (1 <= expires_in_seconds <= 3600):
        raise ArtifactPolicyError(
            f"INVALID_PRESIGN_TTL: expires_in_seconds must be between 1 and 3600, got {expires_in_seconds}."
        )


def assert_private_acl(*, public: bool = False, acl: str | None = None, backend_label: str) -> None:
    """Hard-block public buckets and public ACLs across all vault backends."""
    if public or (acl is not None and "public" in acl.lower()):
        raise ArtifactPolicyError(
            f"{backend_label}_PUBLIC_BUCKET_FORBIDDEN: "
            "Public buckets and public ACLs are strictly prohibited."
        )


class ArtifactStore(ABC):
    """Abstract async interface implemented by all Artifact Vault storage backends."""

    backend_name: str

    @abstractmethod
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
        """Persist bytes with SHA-256 verification and privacy enforcement."""

    @abstractmethod
    async def get_bytes(self, object_key: str, *, verify_sha256: bool = True) -> bytes:
        """Retrieve artifact bytes and verify SHA-256 integrity."""

    @abstractmethod
    def generate_private_url(self, object_key: str, expires_in_seconds: int = 900) -> str:
        """Generate a short-lived signed private URL (1..3600 seconds)."""

    @abstractmethod
    async def prune_expired(
        self,
        *,
        dry_run: bool = False,
        now: str | None = None,
    ) -> tuple[list[str], int]:
        """Prune expired unpinned artifacts and return (pruned_keys, reclaimed_bytes)."""
