"""Backblaze B2 Private Artifact Store (Zero-Card Bucket 1) with strict caps and presigned URLs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import Settings
from app.core.breaker import CircuitBreakerService
from app.core.metering import MeteringService
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.storage.base import (
    B2_EGRESS_SOFT_CAP_BYTES,
    B2_STORAGE_SOFT_CAP_BYTES,
    BYTES_PER_GIB,
    ArtifactCapExceededError,
    ArtifactIntegrityError,
    ArtifactPolicyError,
    ArtifactStore,
    ArtifactStoreError,
    StoredArtifact,
    assert_private_acl,
    compute_sha256,
    validate_presign_ttl,
)

_SIGNED_URL_MARKERS: tuple[str, ...] = (
    "X-Amz-Signature=",
    "Signature=",
    "AWSAccessKeyId=",
)


class B2PrivateStore(ArtifactStore):
    """Private-only Backblaze B2 S3-compatible store enforcing 8.5 GiB storage & 20 GiB/mo egress caps."""

    backend_name = "b2_private"

    def __init__(
        self,
        repo: StudioRepository,
        secret_store: SecretStore | None = None,
        settings: Settings | None = None,
        breaker: CircuitBreakerService | None = None,
        metering: MeteringService | None = None,
        *,
        s3_client: Any = None,
        key_id: str | None = None,
        application_key: str | None = None,
        bucket_name: str | None = None,
        endpoint_url: str | None = None,
        region: str | None = None,
        storage_cap_bytes: int = B2_STORAGE_SOFT_CAP_BYTES,
        egress_cap_bytes: int = B2_EGRESS_SOFT_CAP_BYTES,
    ) -> None:
        self.repo = repo
        self.secret_store = secret_store or SecretStore()
        self.settings = settings
        self.breaker = breaker
        self.metering = metering
        self._s3_client = s3_client
        self._key_id = key_id
        self._application_key = application_key
        self._bucket_name = bucket_name
        self._endpoint_url = endpoint_url
        self._region = region
        self.storage_cap_bytes = storage_cap_bytes
        self.egress_cap_bytes = egress_cap_bytes

    def _get_bucket_name(self) -> str:
        bucket = (
            self._bucket_name
            or self.secret_store.get_secret("B2_BUCKET_NAME")
            or (self.settings.b2_bucket_name if self.settings is not None else "")
        )
        if not bucket:
            raise ArtifactStoreError(
                "B2_CREDENTIALS_MISSING: B2_BUCKET_NAME is not configured."
            )
        return bucket

    def _get_client(self) -> Any:
        if self._s3_client is not None:
            return self._s3_client

        key_id = self._key_id or self.secret_store.get_secret("B2_KEY_ID")
        app_key = self._application_key or self.secret_store.get_secret("B2_APPLICATION_KEY")
        if not key_id or not app_key:
            raise ArtifactStoreError(
                "B2_CREDENTIALS_MISSING: B2_KEY_ID and B2_APPLICATION_KEY must be configured in SecretStore."
            )

        region = (
            self._region
            or (self.settings.b2_region if self.settings is not None else "")
            or "us-west-004"
        )
        endpoint = (
            self._endpoint_url
            or (self.settings.b2_endpoint_url if self.settings is not None else "")
            or f"https://s3.{region}.backblazeb2.com"
        )

        import boto3

        self._s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=key_id,
            aws_secret_access_key=app_key,
            region_name=region,
        )
        return self._s3_client

    async def _check_storage_cap(self, incoming_bytes: int) -> None:
        active_bytes = self.repo.get_active_vault_bytes(self.backend_name)
        delta_gb = incoming_bytes / BYTES_PER_GIB
        storage_quota = self.repo.get_quota("b2_storage_gb")
        quota_limit_gb = (
            storage_quota.soft_stop_limit
            if (storage_quota is not None and storage_quota.soft_stop_limit > 0.0)
            else (self.storage_cap_bytes / BYTES_PER_GIB)
        )

        bytes_breached = active_bytes + incoming_bytes > self.storage_cap_bytes
        quota_breached = (
            storage_quota is not None
            and (storage_quota.effective_used + delta_gb) > quota_limit_gb
        )
        if bytes_breached or quota_breached:
            msg = (
                f"B2_STORAGE_CAP_EXCEEDED: Upload of {incoming_bytes} bytes would exceed "
                f"storage safety cap ({self.storage_cap_bytes} bytes / {quota_limit_gb:.2f} GiB)."
            )
            if self.breaker is not None:
                await self.breaker.trip_soft_cap(self.backend_name, msg)
            raise ArtifactCapExceededError(msg)

    async def _check_egress_cap(self, egress_bytes: int) -> None:
        egress_gb = egress_bytes / BYTES_PER_GIB
        egress_quota = self.repo.get_quota("b2_egress_gb")
        quota_limit_gb = (
            egress_quota.soft_stop_limit
            if (egress_quota is not None and egress_quota.soft_stop_limit > 0.0)
            else (self.egress_cap_bytes / BYTES_PER_GIB)
        )

        bytes_breached = egress_bytes > self.egress_cap_bytes
        quota_breached = (
            egress_quota is not None
            and (egress_quota.effective_used + egress_gb) > quota_limit_gb
        )
        if bytes_breached or quota_breached:
            msg = (
                f"B2_EGRESS_CAP_EXCEEDED: Download of {egress_bytes} bytes would exceed "
                f"monthly egress safety cap ({self.egress_cap_bytes} bytes / {quota_limit_gb:.2f} GiB)."
            )
            if self.breaker is not None:
                await self.breaker.trip_soft_cap(self.backend_name, msg)
            raise ArtifactCapExceededError(msg)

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
        if public or (acl is not None and "public" in acl.lower()):
            raise ArtifactPolicyError(
                "B2_PUBLIC_BUCKET_FORBIDDEN: Backblaze B2 public buckets require a card "
                "and are strictly prohibited."
            )
        assert_private_acl(public=public, acl=acl, backend_label="B2")

        sha = compute_sha256(data)
        if expected_sha256 is not None and sha.lower() != expected_sha256.lower():
            raise ArtifactIntegrityError(
                f"SHA-256 mismatch on B2 upload for '{object_key}': "
                f"expected={expected_sha256.lower()}, actual={sha}"
            )

        await self._check_storage_cap(len(data))

        client = self._get_client()
        bucket = self._get_bucket_name()
        await asyncio.to_thread(
            client.put_object,
            Bucket=bucket,
            Key=object_key,
            Body=data,
            ACL="private",
            Metadata={"sha256": sha},
        )

        expires_at: str | None = None
        if ttl_seconds is not None:
            expires_at = (datetime.now(UTC) + timedelta(seconds=ttl_seconds)).isoformat()

        self.repo.insert_vault_object(
            object_key=object_key,
            storage_backend=self.backend_name,
            bucket_name=bucket,
            object_type=object_type,
            size_bytes=len(data),
            sha256=sha,
            project_id=project_id,
            pinned=pinned,
            expires_at=expires_at,
        )

        if self.metering is not None and self.repo.get_quota("b2_storage_gb") is not None:
            await self.metering.record_usage(
                provider_id=self.backend_name,
                quota_id="b2_storage_gb",
                raw_quantity=len(data) / BYTES_PER_GIB,
                unit="GB",
                safety_multiplier=1.0,
                notes=f"B2 private upload: {object_key}",
            )

        return StoredArtifact(
            object_key=object_key,
            storage_backend=self.backend_name,
            bucket_name=bucket,
            size_bytes=len(data),
            sha256=sha,
            pinned=pinned,
            expires_at=expires_at,
            private_url=None,
            deduplicated=False,
        )

    async def get_bytes(self, object_key: str, *, verify_sha256: bool = True) -> bytes:
        row = self.repo.get_vault_object(
            object_key,
            storage_backend=self.backend_name,
            include_deleted=False,
        )
        if row is None:
            raise ArtifactStoreError(f"B2 artifact not found: {object_key}")

        await self._check_egress_cap(row.size_bytes)

        client = self._get_client()
        bucket = self._get_bucket_name()
        response = await asyncio.to_thread(client.get_object, Bucket=bucket, Key=object_key)
        body_stream = response["Body"]
        data = (
            await asyncio.to_thread(body_stream.read)
            if hasattr(body_stream, "read")
            else bytes(body_stream)
        )

        if len(data) > row.size_bytes:
            await self._check_egress_cap(len(data))

        if verify_sha256:
            actual_sha = compute_sha256(data)
            if actual_sha.lower() != row.sha256.lower():
                raise ArtifactIntegrityError(
                    f"SHA-256 mismatch on B2 download for '{object_key}': "
                    f"expected={row.sha256.lower()}, actual={actual_sha}"
                )

        if self.metering is not None and self.repo.get_quota("b2_egress_gb") is not None:
            await self.metering.record_usage(
                provider_id=self.backend_name,
                quota_id="b2_egress_gb",
                raw_quantity=len(data) / BYTES_PER_GIB,
                unit="GB",
                safety_multiplier=1.0,
                notes=f"B2 private download: {object_key}",
            )

        return data

    def generate_private_url(self, object_key: str, expires_in_seconds: int = 900) -> str:
        validate_presign_ttl(expires_in_seconds)
        client = self._get_client()
        bucket = self._get_bucket_name()
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": object_key},
            ExpiresIn=expires_in_seconds,
        )
        if not isinstance(url, str) or not any(marker in url for marker in _SIGNED_URL_MARKERS):
            raise ArtifactPolicyError(
                "B2_UNSIGNED_URL_FORBIDDEN: Presigned URL is missing required signature query parameter."
            )
        return url

    async def prune_expired(
        self,
        *,
        dry_run: bool = False,
        now: str | None = None,
    ) -> tuple[list[str], int]:
        expired_keys, reclaimed_bytes = self.repo.prune_expired_vault_objects(
            now=now,
            storage_backend=self.backend_name,
            dry_run=True,
        )
        if dry_run or not expired_keys:
            return expired_keys, reclaimed_bytes

        client = self._get_client()
        bucket = self._get_bucket_name()
        rows_by_key = {r.object_key: r for r in self.repo.get_vault_objects_by_keys(expired_keys)}

        deleted_keys: list[str] = []
        actual_reclaimed = 0
        for key in expired_keys:
            await asyncio.to_thread(client.delete_object, Bucket=bucket, Key=key)
            deleted_keys.append(key)
            row = rows_by_key.get(key)
            if row is not None:
                actual_reclaimed += row.size_bytes

        self.repo.mark_vault_objects_deleted(deleted_keys, now=now)
        if self.repo.get_quota("b2_storage_gb") is not None:
            active_bytes = self.repo.get_active_vault_bytes(self.backend_name)
            self.repo.set_local_estimated_used("b2_storage_gb", active_bytes / BYTES_PER_GIB)
        return deleted_keys, actual_reclaimed
