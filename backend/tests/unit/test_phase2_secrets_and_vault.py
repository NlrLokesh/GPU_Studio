"""Phase 2 unit tests for SecretStore, LocalCasStore, B2PrivateStore, and /v1/vault/prune."""

from __future__ import annotations

import hashlib
import io
import sqlite3
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.contracts import BreakerState
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.main import create_app
from app.storage.b2_private import B2PrivateStore
from app.storage.base import (
    B2_EGRESS_SOFT_CAP_BYTES,
    B2_STORAGE_SOFT_CAP_BYTES,
    BYTES_PER_GIB,
    ArtifactCapExceededError,
    ArtifactIntegrityError,
    ArtifactPolicyError,
    compute_sha256,
)
from app.storage.local_cas import LocalCasStore


class FakeKeyring:
    """In-memory mock of the OS keyring module."""

    def __init__(self, *, fail_on_get: bool = False) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.fail_on_get = fail_on_get

    def get_password(self, service: str, name: str) -> str | None:
        if self.fail_on_get:
            raise RuntimeError("Keyring daemon unavailable")
        return self.store.get((service, name))

    def set_password(self, service: str, name: str, value: str) -> None:
        self.store[(service, name)] = value

    def delete_password(self, service: str, name: str) -> None:
        if (service, name) not in self.store:
            raise RuntimeError("Secret not found")
        del self.store[(service, name)]


class FakeS3Client:
    """Faithful in-memory S3-compatible client simulating Backblaze B2 private bucket semantics."""

    def __init__(
        self,
        *,
        unsigned_presign: bool = False,
        corrupt_on_get: bool = False,
    ) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.put_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []
        self.presign_calls: list[dict[str, Any]] = []
        self.unsigned_presign = unsigned_presign
        self.corrupt_on_get = corrupt_on_get

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ACL: str = "private",
        Metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self.put_calls.append(
            {"Bucket": Bucket, "Key": Key, "Size": len(Body), "ACL": ACL, "Metadata": Metadata}
        )
        self.objects[(Bucket, Key)] = {
            "Body": bytes(Body),
            "ACL": ACL,
            "Metadata": dict(Metadata or {}),
        }
        return {"ETag": hashlib.md5(Body).hexdigest()}  # noqa: S324

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.get_calls.append({"Bucket": Bucket, "Key": Key})
        entry = self.objects.get((Bucket, Key))
        if entry is None:
            raise KeyError(f"NoSuchKey: {Bucket}/{Key}")
        data = entry["Body"]
        if self.corrupt_on_get:
            data = data + b"-CORRUPTED"
        return {"Body": io.BytesIO(data), "Metadata": entry["Metadata"]}

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.delete_calls.append({"Bucket": Bucket, "Key": Key})
        self.objects.pop((Bucket, Key), None)
        return {"DeleteMarker": True}

    def generate_presigned_url(
        self,
        client_method: str,
        *,
        Params: dict[str, Any],
        ExpiresIn: int,
    ) -> str:
        self.presign_calls.append(
            {"method": client_method, "Params": dict(Params), "ExpiresIn": ExpiresIn}
        )
        bucket = Params["Bucket"]
        key = Params["Key"]
        if self.unsigned_presign:
            return f"https://f004.backblazeb2.com/file/{bucket}/{key}"
        return (
            f"https://s3.us-west-004.backblazeb2.com/{bucket}/{key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={ExpiresIn}"
            f"&X-Amz-Signature=deadbeefcafebabe"
        )


def _dump_sqlite_text(db_path: Path) -> str:
    """Read every text cell across all SQLite tables for zero-secret-leak assertions."""
    conn = sqlite3.connect(str(db_path))
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        chunks: list[str] = []
        for tbl in tables:
            for row in conn.execute(f"SELECT * FROM {tbl}").fetchall():
                chunks.append(" | ".join("" if c is None else str(c) for c in row))
        return "\n".join(chunks)
    finally:
        conn.close()


# ── SecretStore ──────────────────────────────────────────────────────────────


def test_secret_store_keyring_priority_and_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_kr = FakeKeyring()
    fake_kr.set_password("test-svc", "GROQ_API_KEY", "kr-groq-secret")
    monkeypatch.setitem(sys.modules, "keyring", fake_kr)
    monkeypatch.setenv("GROQ_API_KEY", "env-groq-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-secret")

    store = SecretStore(service_name="test-svc", use_keyring=True)
    # Keyring takes strict priority over env.
    assert store.get_secret("GROQ_API_KEY") == "kr-groq-secret"
    assert store.has_secret("GROQ_API_KEY") is True
    # Returns None in keyring -> falls back to env.
    assert store.get_secret("GEMINI_API_KEY") == "env-gemini-secret"
    # Absent in both.
    assert store.get_secret("MISSING_KEY") is None
    assert store.has_secret("MISSING_KEY") is False

    # set_secret and delete_secret round-trip via keyring.
    assert store.set_secret("CLOUDFLARE_WORKERS_AI_TOKEN", "kr-cf-token") is True
    assert store.get_secret("CLOUDFLARE_WORKERS_AI_TOKEN") == "kr-cf-token"
    assert store.delete_secret("CLOUDFLARE_WORKERS_AI_TOKEN") is True
    assert store.get_secret("CLOUDFLARE_WORKERS_AI_TOKEN") is None
    # Deleting non-existent secret returns False safely.
    assert store.delete_secret("CLOUDFLARE_WORKERS_AI_TOKEN") is False

    # Graceful fallback when keyring raises.
    failing_kr = FakeKeyring(fail_on_get=True)
    monkeypatch.setitem(sys.modules, "keyring", failing_kr)
    assert store.get_secret("GROQ_API_KEY") == "env-groq-secret"


def test_secret_store_redact_sensitive_recursive() -> None:
    payload = {
        "provider": "groq_free",
        "api_key": "gsk_super_secret",
        "headers": {
            "Authorization": "Bearer top-secret-jwt",
            "Content-Type": "application/json",
            "X-Custom-Token": "tok_12345",
        },
        "nested_list": [
            {"password": "pw!", "client_secret": "cs_xyz", "credential": "cred_abc", "ok": "visible"},
            "plain-item",
        ],
        "prompt": "hello world",
    }
    redacted = SecretStore.redact_sensitive(payload)

    assert redacted["provider"] == "groq_free"
    assert redacted["prompt"] == "hello world"
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["headers"]["Authorization"] == "[REDACTED]"
    assert redacted["headers"]["X-Custom-Token"] == "[REDACTED]"
    assert redacted["headers"]["Content-Type"] == "application/json"
    assert redacted["nested_list"][0]["password"] == "[REDACTED]"
    assert redacted["nested_list"][0]["client_secret"] == "[REDACTED]"
    assert redacted["nested_list"][0]["credential"] == "[REDACTED]"
    assert redacted["nested_list"][0]["ok"] == "visible"
    assert redacted["nested_list"][1] == "plain-item"
    # Original dict is not mutated.
    assert payload["api_key"] == "gsk_super_secret"


def test_zero_raw_credentials_in_sqlite_and_audit_logs(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    db_file = tmp_path / "no_secrets.db"
    secret_values = {
        "CLOUDFLARE_WORKERS_AI_TOKEN": "cf-raw-secret-token-999",
        "GROQ_API_KEY": "gsk-raw-secret-key-888",
        "GEMINI_API_KEY": "AIza-raw-secret-key-777",
        "B2_KEY_ID": "b2-raw-key-id-666",
        "B2_APPLICATION_KEY": "b2-raw-app-key-555",
        "STUDIO_LOCAL_URL_SECRET": "hmac-raw-secret-444",
    }
    secrets = SecretStore(use_keyring=False, env_overrides=secret_values)
    app = create_app(
        db_path=db_file,
        settings=test_settings,
        register_adapters=False,
        secret_store=secrets,
        vault_dir=tmp_path / "vault",
    )
    with TestClient(app) as client:
        r_key = client.post("/v1/projects/telugu-voice-studio/keys", json={"label": "audit-check"})
        assert r_key.status_code == 201
        raw_api_key = r_key.json()["raw_api_key"]

        # Store a Discord webhook URL and confirm it is redacted in audit_logs.
        raw_webhook = "https://discord.com/api/webhooks/123456/super-secret-webhook-token"
        r_patch = client.patch(
            "/v1/settings/studio",
            json={"webhook_discord_url_ref": raw_webhook},
        )
        assert r_patch.status_code == 200

        audit_logs = app.state.repo.list_audit_logs(limit=50)
        audit_text = str(audit_logs)
        assert raw_api_key not in audit_text
        assert raw_webhook not in audit_text
        assert "[REDACTED_URL]" in audit_text

        dump = _dump_sqlite_text(db_file)
        assert raw_api_key not in dump
        assert hashlib.sha256(raw_api_key.encode("utf-8")).hexdigest() in dump
        for raw_val in secret_values.values():
            assert raw_val not in dump


# ── LocalCasStore ────────────────────────────────────────────────────────────


async def test_local_cas_dedup_integrity_and_privacy(tmp_path: Path, repo: StudioRepository) -> None:
    store = LocalCasStore(
        repo=repo,
        vault_dir=tmp_path / "cas",
        secret_store=SecretStore(use_keyring=False, env_overrides={"STUDIO_LOCAL_URL_SECRET": "test-hmac"}),
        port=8787,
    )
    payload = b"hello local cas artifact bytes"
    sha = compute_sha256(payload)

    # First upload writes blob atomically.
    art1 = await store.put_bytes("obj/a.bin", payload, object_type="output", project_id="wave-back")
    assert art1.deduplicated is False
    assert art1.sha256 == sha
    assert art1.private_url is not None
    blob_path = store.vault_dir / "blobs" / sha[:2] / sha
    assert blob_path.is_file()
    assert blob_path.read_bytes() == payload
    assert await store.get_bytes("obj/a.bin") == payload

    # Duplicate content deduplicates onto the same blob on disk.
    art2 = await store.put_bytes("obj/b.bin", payload, object_type="output", project_id="wave-back")
    assert art2.deduplicated is True
    assert art2.sha256 == sha

    # Public flag and public ACL are rejected.
    with pytest.raises(ArtifactPolicyError, match="LOCAL_CAS_PUBLIC_BUCKET_FORBIDDEN"):
        await store.put_bytes("obj/pub1.bin", payload, public=True)
    with pytest.raises(ArtifactPolicyError, match="LOCAL_CAS_PUBLIC_BUCKET_FORBIDDEN"):
        await store.put_bytes("obj/pub2.bin", payload, acl="public-read")

    # expected_sha256 mismatch rejected before storing.
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        await store.put_bytes("obj/badsha.bin", payload, expected_sha256="0" * 64)
    assert repo.get_vault_object("obj/badsha.bin") is None

    # Tampering the disk blob triggers ArtifactIntegrityError on get_bytes.
    blob_path.write_bytes(b"TAMPERED BYTES")
    with pytest.raises(ArtifactIntegrityError, match="tamper"):
        await store.get_bytes("obj/a.bin", verify_sha256=True)


async def test_local_cas_hmac_signed_urls_and_ttl(tmp_path: Path, repo: StudioRepository) -> None:
    store = LocalCasStore(
        repo=repo,
        vault_dir=tmp_path / "cas",
        secret_store=SecretStore(use_keyring=False, env_overrides={"STUDIO_LOCAL_URL_SECRET": "hmac-k"}),
        port=8787,
    )
    url = store.generate_private_url("renders/frame_0001.png", expires_in_seconds=600)
    parsed = urlparse(url)
    assert parsed.scheme == "http"
    assert parsed.hostname == "127.0.0.1"
    assert parsed.port == 8787
    assert parsed.path == "/v1/vault/local/renders/frame_0001.png"

    qs = parse_qs(parsed.query)
    exp = int(qs["exp"][0])
    sig = qs["sig"][0]
    assert store.verify_private_url_signature("renders/frame_0001.png", exp, sig) is True
    # Tampered signature or object key fails verification.
    assert store.verify_private_url_signature("renders/frame_0001.png", exp, "0" * len(sig)) is False
    assert store.verify_private_url_signature("renders/other.png", exp, sig) is False
    # Expired timestamp fails verification.
    past_exp = int(time.time()) - 10
    past_sig = store._compute_signature("renders/frame_0001.png", past_exp)
    assert store.verify_private_url_signature("renders/frame_0001.png", past_exp, past_sig) is False

    # Invalid TTLs rejected.
    for bad_ttl in (0, -60, 3601):
        with pytest.raises(ArtifactPolicyError, match="INVALID_PRESIGN_TTL"):
            store.generate_private_url("renders/frame_0001.png", expires_in_seconds=bad_ttl)


async def test_local_cas_prune_preserves_pinned_and_shared_blobs(
    tmp_path: Path,
    repo: StudioRepository,
) -> None:
    store = LocalCasStore(repo=repo, vault_dir=tmp_path / "cas")

    shared_data = b"shared-content-across-two-keys"
    unique_data = b"unique-expired-content"
    pinned_data = b"pinned-expired-content"

    await store.put_bytes("exp/shared.bin", shared_data, ttl_seconds=-10, pinned=False)
    await store.put_bytes("live/shared.bin", shared_data, ttl_seconds=3600, pinned=False)
    await store.put_bytes("exp/unique.bin", unique_data, ttl_seconds=-10, pinned=False)
    await store.put_bytes("exp/pinned.bin", pinned_data, ttl_seconds=-10, pinned=True)

    shared_blob = store._blob_path(compute_sha256(shared_data))
    unique_blob = store._blob_path(compute_sha256(unique_data))
    pinned_blob = store._blob_path(compute_sha256(pinned_data))

    # Dry run leaves DB and disk untouched.
    dry_keys, dry_bytes = await store.prune_expired(dry_run=True)
    assert set(dry_keys) == {"exp/shared.bin", "exp/unique.bin"}
    assert dry_bytes == len(shared_data) + len(unique_data)
    assert shared_blob.is_file()
    assert unique_blob.is_file()
    assert pinned_blob.is_file()

    # Real prune deletes only the unreferenced expired blob, keeps shared + pinned blobs.
    pruned_keys, reclaimed = await store.prune_expired(dry_run=False)
    assert set(pruned_keys) == {"exp/shared.bin", "exp/unique.bin"}
    assert reclaimed == len(shared_data) + len(unique_data)
    assert not unique_blob.is_file()
    assert shared_blob.is_file()
    assert pinned_blob.is_file()
    assert await store.get_bytes("live/shared.bin") == shared_data
    assert await store.get_bytes("exp/pinned.bin") == pinned_data


# ── B2PrivateStore ───────────────────────────────────────────────────────────


async def test_b2_public_acl_and_unsigned_url_rejected(app: Any, repo: StudioRepository) -> None:
    fake_s3 = FakeS3Client()
    store = B2PrivateStore(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="private-studio-vault",
    )

    with pytest.raises(ArtifactPolicyError, match="B2_PUBLIC_BUCKET_FORBIDDEN"):
        await store.put_bytes("a.bin", b"secret", public=True)
    with pytest.raises(ArtifactPolicyError, match="B2_PUBLIC_BUCKET_FORBIDDEN"):
        await store.put_bytes("b.bin", b"secret", acl="public-read")
    assert fake_s3.put_calls == []

    # Valid presigned URL works and enforces TTL bounds.
    signed_url = store.generate_private_url("a.bin", expires_in_seconds=900)
    assert "X-Amz-Signature=" in signed_url
    for bad_ttl in (0, -1, 3601):
        with pytest.raises(ArtifactPolicyError, match="INVALID_PRESIGN_TTL"):
            store.generate_private_url("a.bin", expires_in_seconds=bad_ttl)

    # Unsigned/public URL returned by S3 client is strictly rejected.
    unsigned_store = B2PrivateStore(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=FakeS3Client(unsigned_presign=True),
        bucket_name="private-studio-vault",
    )
    with pytest.raises(ArtifactPolicyError, match="B2_UNSIGNED_URL_FORBIDDEN"):
        unsigned_store.generate_private_url("a.bin", expires_in_seconds=300)


async def test_b2_storage_8_5_gb_cap_locks_breaker(app: Any, repo: StudioRepository) -> None:
    fake_s3 = FakeS3Client()
    store = B2PrivateStore(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="private-studio-vault",
        storage_cap_bytes=B2_STORAGE_SOFT_CAP_BYTES,
    )
    # Seed 8.49 GiB already active in r2_objects and b2_storage_gb quota.
    used_gb = 8.49
    repo.insert_vault_object(
        object_key="seed/large.tar",
        storage_backend="b2_private",
        bucket_name="private-studio-vault",
        object_type="archive",
        size_bytes=int(used_gb * BYTES_PER_GIB),
        sha256="a" * 64,
        pinned=True,
    )
    repo.increment_local_usage("b2_storage_gb", used_gb)

    # Attempting to upload 20 MiB pushes over 8.5 GiB soft cap -> cap error + SOFT_CAP_LOCKED.
    incoming = b"x" * (20 * 1024 * 1024)
    with pytest.raises(ArtifactCapExceededError, match="B2_STORAGE_CAP_EXCEEDED"):
        await store.put_bytes("overflow/item.bin", incoming)

    assert fake_s3.put_calls == []
    breaker_view = repo.get_breaker("b2_private")
    assert breaker_view.state == BreakerState.SOFT_CAP_LOCKED.value
    assert breaker_view.requires_founder_ack is True


async def test_b2_egress_20_gb_cap_locks_breaker(app: Any, repo: StudioRepository) -> None:
    fake_s3 = FakeS3Client()
    store = B2PrivateStore(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="private-studio-vault",
        egress_cap_bytes=B2_EGRESS_SOFT_CAP_BYTES,
    )
    data = b"y" * (20 * 1024 * 1024)  # 20 MiB object
    await store.put_bytes("dl/asset.bin", data)

    # Simulate 19.99 GiB of monthly egress already consumed.
    repo.increment_local_usage("b2_egress_gb", 19.99)

    with pytest.raises(ArtifactCapExceededError, match="B2_EGRESS_CAP_EXCEEDED"):
        await store.get_bytes("dl/asset.bin")

    assert fake_s3.get_calls == []
    breaker_view = repo.get_breaker("b2_private")
    assert breaker_view.state == BreakerState.SOFT_CAP_LOCKED.value
    assert breaker_view.requires_founder_ack is True


async def test_b2_sha256_integrity_and_prune(app: Any, repo: StudioRepository) -> None:
    fake_s3 = FakeS3Client()
    store = B2PrivateStore(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="private-studio-vault",
    )
    data = b"b2-integrity-payload"

    # Upload mismatch rejected.
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        await store.put_bytes("bad/up.bin", data, expected_sha256="f" * 64)
    assert fake_s3.put_calls == []

    # Good upload stores private ACL + sha256 metadata.
    art = await store.put_bytes("good/file.bin", data, ttl_seconds=-5, pinned=False)
    await store.put_bytes("good/pinned.bin", b"keep-me", ttl_seconds=-5, pinned=True)
    assert art.sha256 == compute_sha256(data)
    assert fake_s3.put_calls[0]["ACL"] == "private"
    assert await store.get_bytes("good/file.bin") == data

    # Tampered download rejected.
    fake_s3.corrupt_on_get = True
    with pytest.raises(ArtifactIntegrityError, match="SHA-256 mismatch"):
        await store.get_bytes("good/file.bin")
    fake_s3.corrupt_on_get = False

    # Prune deletes expired unpinned from S3 and preserves pinned object.
    future_now = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    pruned_keys, reclaimed = await store.prune_expired(dry_run=False, now=future_now)
    assert pruned_keys == ["good/file.bin"]
    assert reclaimed == len(data)
    assert len(fake_s3.delete_calls) == 1
    assert fake_s3.delete_calls[0]["Key"] == "good/file.bin"
    assert ("private-studio-vault", "good/file.bin") not in fake_s3.objects
    assert ("private-studio-vault", "good/pinned.bin") in fake_s3.objects
    deleted_row = repo.get_vault_object("good/file.bin", include_deleted=True)
    assert deleted_row is not None and deleted_row.deleted_at is not None


async def test_vault_prune_api_delegates_to_local_cas_and_b2_stores(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    fake_s3 = FakeS3Client()
    app = create_app(
        db_path=tmp_path / "vault_api.db",
        settings=test_settings.model_copy(update={"b2_bucket_name": "api-private-bucket"}),
        register_adapters=False,
        b2_s3_client=fake_s3,
        vault_dir=tmp_path / "cas_api",
    )
    local_cas: LocalCasStore = app.state.vault_stores["local_cas"]
    b2_store: B2PrivateStore = app.state.vault_stores["b2_private"]

    local_exp_data = b"expired-local-api-blob"
    b2_exp_data = b"expired-b2-api-blob"
    await local_cas.put_bytes("cas/exp.bin", local_exp_data, ttl_seconds=-10, pinned=False)
    await local_cas.put_bytes("cas/pin.bin", b"pinned-local-api-blob", ttl_seconds=-10, pinned=True)
    await b2_store.put_bytes("b2/exp.bin", b2_exp_data, ttl_seconds=-10, pinned=False)
    await b2_store.put_bytes("b2/pin.bin", b"pinned-b2-api-blob", ttl_seconds=-10, pinned=True)

    local_exp_blob = local_cas._blob_path(compute_sha256(local_exp_data))
    assert local_exp_blob.is_file()
    assert ("api-private-bucket", "b2/exp.bin") in fake_s3.objects

    with TestClient(app) as client:
        # Dry run via API leaves physical blobs intact.
        r_dry = client.post("/v1/vault/prune", json={"dry_run": True})
        assert r_dry.status_code == 200
        assert set(r_dry.json()["pruned_keys"]) == {"cas/exp.bin", "b2/exp.bin"}
        assert local_exp_blob.is_file()
        assert ("api-private-bucket", "b2/exp.bin") in fake_s3.objects

        # Real prune removes both local CAS disk blob and fake S3 object.
        r_real = client.post("/v1/vault/prune", json={"dry_run": False})
        assert r_real.status_code == 200
        body = r_real.json()
        assert body["pruned_count"] == 2
        assert set(body["pruned_keys"]) == {"cas/exp.bin", "b2/exp.bin"}
        assert body["reclaimed_bytes"] == len(local_exp_data) + len(b2_exp_data)
        assert not local_exp_blob.is_file()
        assert ("api-private-bucket", "b2/exp.bin") not in fake_s3.objects
        assert ("api-private-bucket", "b2/pin.bin") in fake_s3.objects
        assert await local_cas.get_bytes("cas/pin.bin") == b"pinned-local-api-blob"
