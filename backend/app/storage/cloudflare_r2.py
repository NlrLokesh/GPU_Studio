"""Cloudflare R2 Private Artifact Store (Bucket 2 Card-Verified) with strict caps and no *.r2.dev."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from app.config import Settings
from app.core.breaker import CircuitBreakerService
from app.core.metering import MeteringService
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.storage.base import (
    BYTES_PER_GIB,
    R2_CLASS_A_SOFT_CAP,
    R2_CLASS_B_SOFT_CAP,
    R2_STORAGE_SOFT_CAP_BYTES,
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

_LOCKED_BREAKER_STATES: frozenset[str] = frozenset(
    {
        "SOFT_CAP_LOCKED",
        "EXHAUSTED_STOPPED",
        "SERVICE_DISCONTINUED_HALTED",
    }
)


def validate_r2_url(url: str, *, require_r2_s3_host: bool = False) -> str:
    """Validate an R2 endpoint or presigned URL, hard-blocking public *.r2.dev URLs."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if ".r2.dev" in host or ".r2.dev" in url.lower():
        raise ArtifactPolicyError(
            "R2_PUBLIC_DEV_URL_FORBIDDEN: Public *.r2.dev URLs are strictly prohibited; "
            "use private S3 presigned URLs only."
        )
    if require_r2_s3_host and (
        parsed.scheme.lower() != "https" or not host.endswith(".r2.cloudflarestorage.com")
    ):
        raise ArtifactPolicyError(
            f"R2_INVALID_ENDPOINT_HOST: R2 endpoint must use https://<account>.r2.cloudflarestorage.com, "
            f"got '{url}'."
        )
    return url


class CloudflareR2Store(ArtifactStore):
    """Private-only Cloudflare R2 S3-compatible store (Bucket 2 Card-Verified).

    Enforces:
    - Bucket 2 governance gates (STRICT_NO_CARD_MODE=false, portal spend limit confirmed, enabled)
    - Strict ban on public buckets, public ACLs, and *.r2.dev public URLs
    - 8.5 GiB storage, 800,000 Class A/mo, and 8,000,000 Class B/mo soft caps
    - SHA-256 verification and short-lived private S3 presigned URLs
    """

    backend_name = "cloudflare_r2"

    def __init__(
        self,
        repo: StudioRepository,
        secret_store: SecretStore | None = None,
        settings: Settings | None = None,
        breaker: CircuitBreakerService | None = None,
        metering: MeteringService | None = None,
        *,
        s3_client: Any = None,
        account_id: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        bucket_name: str | None = None,
        endpoint_url: str | None = None,
        storage_cap_bytes: int = R2_STORAGE_SOFT_CAP_BYTES,
        class_a_soft_cap: int = R2_CLASS_A_SOFT_CAP,
        class_b_soft_cap: int = R2_CLASS_B_SOFT_CAP,
    ) -> None:
        self.repo = repo
        self.secret_store = secret_store or SecretStore()
        self.settings = settings
        self.breaker = breaker
        self.metering = metering
        self._s3_client = s3_client
        self._account_id = account_id
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._bucket_name = bucket_name
        self._endpoint_url = endpoint_url
        self.storage_cap_bytes = storage_cap_bytes
        self.class_a_soft_cap = class_a_soft_cap
        self.class_b_soft_cap = class_b_soft_cap

    def _enforce_bucket2_gate(self, *, check_breaker: bool = True) -> None:
        studio_settings = self.repo.get_studio_settings()
        if studio_settings.strict_no_card_mode:
            raise ArtifactPolicyError(
                "STRICT_NO_CARD_MODE_LOCKED: Cloudflare R2 (Bucket 2 Card-Verified) is locked "
                "while strict_no_card_mode is enabled."
            )

        provider = self.repo.get_provider(self.backend_name)
        if provider is None:
            raise ArtifactPolicyError(
                f"PROVIDER_NOT_FOUND: Provider '{self.backend_name}' is not registered."
            )

        if not provider.settings.portal_spend_limit_confirmed:
            raise ArtifactPolicyError(
                "PORTAL_SPEND_LIMIT_UNCONFIRMED: Confirm the Cloudflare R2 portal spend limit "
                "before enabling vault operations."
            )

        if not provider.settings.enabled:
            raise ArtifactPolicyError(
                "PROVIDER_DISABLED: Cloudflare R2 provider is disabled."
            )

        if check_breaker and str(provider.breaker.state) in _LOCKED_BREAKER_STATES:
            raise ArtifactCapExceededError(
                f"R2_BREAKER_LOCKED: Cloudflare R2 circuit breaker is {provider.breaker.state}."
            )

    def _resolve_endpoint_url(self, account_id: str | None = None) -> str:
        explicit = self._endpoint_url or (
            self.settings.r2_endpoint_url if self.settings is not None else ""
        )
        if explicit:
            return validate_r2_url(explicit, require_r2_s3_host=True)

        resolved_account = (
            account_id
            or self._account_id
            or self.secret_store.get_secret("R2_ACCOUNT_ID")
            or (self.settings.r2_account_id if self.settings is not None else "")
        )
        if not resolved_account:
            raise ArtifactStoreError(
                "R2_CREDENTIALS_MISSING: R2_ACCOUNT_ID or r2_endpoint_url must be configured."
            )
        endpoint = f"https://{resolved_account}.r2.cloudflarestorage.com"
        return validate_r2_url(endpoint, require_r2_s3_host=True)

    def _get_bucket_name(self) -> str:
        bucket = (
            self._bucket_name
            or self.secret_store.get_secret("R2_BUCKET_NAME")
            or (self.settings.r2_bucket_name if self.settings is not None else "")
        )
        if not bucket:
            raise ArtifactStoreError(
                "R2_CREDENTIALS_MISSING: R2_BUCKET_NAME is not configured."
            )
        return bucket

    def _get_client(self) -> Any:
        explicit_endpoint = self._endpoint_url or (
            self.settings.r2_endpoint_url if self.settings is not None else ""
        )
        if explicit_endpoint:
            validate_r2_url(explicit_endpoint, require_r2_s3_host=True)

        if self._s3_client is not None:
            return self._s3_client

        account_id = (
            self._account_id
            or self.secret_store.get_secret("R2_ACCOUNT_ID")
            or (self.settings.r2_account_id if self.settings is not None else "")
        )
        access_key = self._access_key_id or self.secret_store.get_secret("R2_ACCESS_KEY_ID")
        secret_key = self._secret_access_key or self.secret_store.get_secret("R2_SECRET_ACCESS_KEY")
        if not access_key or not secret_key:
            raise ArtifactStoreError(
                "R2_CREDENTIALS_MISSING: R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY must be "
                "configured in SecretStore."
            )

        endpoint = self._resolve_endpoint_url(account_id=account_id)

        import boto3

        self._s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="auto",
        )
        return self._s3_client

    async def _check_storage_cap(self, incoming_bytes: int) -> None:
        active_bytes = self.repo.get_active_vault_bytes(self.backend_name)
        delta_gb = incoming_bytes / BYTES_PER_GIB
        storage_quota = self.repo.get_quota("r2_storage_gb")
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
                f"R2_STORAGE_CAP_EXCEEDED: Upload of {incoming_bytes} bytes would exceed "
                f"storage safety cap ({self.storage_cap_bytes} bytes / {quota_limit_gb:.2f} GiB)."
            )
            if self.breaker is not None:
                await self.breaker.trip_soft_cap(self.backend_name, msg)
            raise ArtifactCapExceededError(msg)

    async def _check_class_a_cap(self, delta_ops: float = 1.0) -> None:
        quota = self.repo.get_quota("r2_class_a_ops")
        limit = (
            quota.soft_stop_limit
            if (quota is not None and quota.soft_stop_limit > 0.0)
            else float(self.class_a_soft_cap)
        )
        if quota is not None and (quota.effective_used + delta_ops) > limit:
            msg = (
                f"R2_CLASS_A_CAP_EXCEEDED: Class A write would exceed monthly soft cap "
                f"({quota.effective_used:.0f} + {delta_ops:.0f} > {limit:.0f} ops)."
            )
            if self.breaker is not None:
                await self.breaker.trip_soft_cap(self.backend_name, msg)
            raise ArtifactCapExceededError(msg)

    async def _check_class_b_cap(self, delta_ops: float = 1.0) -> None:
        quota = self.repo.get_quota("r2_class_b_ops")
        limit = (
            quota.soft_stop_limit
            if (quota is not None and quota.soft_stop_limit > 0.0)
            else float(self.class_b_soft_cap)
        )
        if quota is not None and (quota.effective_used + delta_ops) > limit:
            msg = (
                f"R2_CLASS_B_CAP_EXCEEDED: Class B read would exceed monthly soft cap "
                f"({quota.effective_used:.0f} + {delta_ops:.0f} > {limit:.0f} ops)."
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
        self._enforce_bucket2_gate(check_breaker=True)
        assert_private_acl(public=public, acl=acl, backend_label="R2")

        sha = compute_sha256(data)
        if expected_sha256 is not None and sha.lower() != expected_sha256.lower():
            raise ArtifactIntegrityError(
                f"SHA-256 mismatch on R2 upload for '{object_key}': "
                f"expected={expected_sha256.lower()}, actual={sha}"
            )

        await self._check_storage_cap(len(data))
        await self._check_class_a_cap(1.0)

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

        if self.metering is not None:
            if self.repo.get_quota("r2_storage_gb") is not None:
                await self.metering.record_usage(
                    provider_id=self.backend_name,
                    quota_id="r2_storage_gb",
                    raw_quantity=len(data) / BYTES_PER_GIB,
                    unit="GB",
                    safety_multiplier=1.0,
                    notes=f"R2 private upload: {object_key}",
                )
            if self.repo.get_quota("r2_class_a_ops") is not None:
                await self.metering.record_usage(
                    provider_id=self.backend_name,
                    quota_id="r2_class_a_ops",
                    raw_quantity=1.0,
                    unit="ops",
                    safety_multiplier=1.0,
                    notes=f"R2 Class A put_object: {object_key}",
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
        self._enforce_bucket2_gate(check_breaker=True)

        row = self.repo.get_vault_object(
            object_key,
            storage_backend=self.backend_name,
            include_deleted=False,
        )
        if row is None:
            raise ArtifactStoreError(f"R2 artifact not found: {object_key}")

        await self._check_class_b_cap(1.0)

        client = self._get_client()
        bucket = self._get_bucket_name()
        response = await asyncio.to_thread(client.get_object, Bucket=bucket, Key=object_key)
        body_stream = response["Body"]
        data = (
            await asyncio.to_thread(body_stream.read)
            if hasattr(body_stream, "read")
            else bytes(body_stream)
        )

        if verify_sha256:
            actual_sha = compute_sha256(data)
            if actual_sha.lower() != row.sha256.lower():
                raise ArtifactIntegrityError(
                    f"SHA-256 mismatch on R2 download for '{object_key}': "
                    f"expected={row.sha256.lower()}, actual={actual_sha}"
                )

        if self.metering is not None and self.repo.get_quota("r2_class_b_ops") is not None:
            await self.metering.record_usage(
                provider_id=self.backend_name,
                quota_id="r2_class_b_ops",
                raw_quantity=1.0,
                unit="ops",
                safety_multiplier=1.0,
                notes=f"R2 Class B get_object: {object_key}",
            )

        return data

    def generate_private_url(self, object_key: str, expires_in_seconds: int = 900) -> str:
        self._enforce_bucket2_gate(check_breaker=True)
        validate_presign_ttl(expires_in_seconds)
        client = self._get_client()
        bucket = self._get_bucket_name()
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": object_key},
            ExpiresIn=expires_in_seconds,
        )
        if not isinstance(url, str):
            raise ArtifactPolicyError("R2_UNSIGNED_URL_FORBIDDEN: Presigned URL must be a string.")
        validate_r2_url(url, require_r2_s3_host=True)
        if not any(marker in url for marker in _SIGNED_URL_MARKERS):
            raise ArtifactPolicyError(
                "R2_UNSIGNED_URL_FORBIDDEN: Presigned URL is missing required signature query parameter."
            )
        return url

    async def prune_expired(
        self,
        *,
        dry_run: bool = False,
        now: str | None = None,
    ) -> tuple[list[str], int]:
        # Skip breaker lock check so operators can always reclaim storage when over cap.
        self._enforce_bucket2_gate(check_breaker=False)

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
        if self.repo.get_quota("r2_storage_gb") is not None:
            active_bytes = self.repo.get_active_vault_bytes(self.backend_name)
            self.repo.set_local_estimated_used("r2_storage_gb", active_bytes / BYTES_PER_GIB)
        return deleted_keys, actual_reclaimed
