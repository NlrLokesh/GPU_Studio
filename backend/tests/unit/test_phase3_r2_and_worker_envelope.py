"""Phase 3 unit tests for CloudflareR2Store, /v1/vault/prune locking, and shared worker envelopes."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.core.contracts import BreakerState
from app.core.secrets import SecretStore
from app.main import create_app
from app.storage.base import (
    BYTES_PER_GIB,
    R2_CLASS_A_SOFT_CAP,
    R2_CLASS_B_SOFT_CAP,
    R2_STORAGE_SOFT_CAP_BYTES,
    ArtifactCapExceededError,
    ArtifactIntegrityError,
    ArtifactPolicyError,
    compute_sha256,
)
from app.storage.cloudflare_r2 import CloudflareR2Store, validate_r2_url
from workers import beam_worker, modal_worker
from workers.common.envelope import (
    ArtifactRef,
    build_blender_cycles_command,
    build_worker_envelope,
    select_blender_cycles_device,
    verify_result_envelope,
    verify_worker_envelope,
)


class FakeR2S3Client:
    """Faithful in-memory S3-compatible client simulating Cloudflare R2 private bucket semantics."""

    def __init__(
        self,
        *,
        account_id: str = "acct123",
        return_r2_dev_url: bool = False,
        return_unsigned_url: bool = False,
        corrupt_on_get: bool = False,
    ) -> None:
        self.account_id = account_id
        self.return_r2_dev_url = return_r2_dev_url
        self.return_unsigned_url = return_unsigned_url
        self.corrupt_on_get = corrupt_on_get
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.put_calls: list[dict[str, Any]] = []
        self.get_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []
        self.presign_calls: list[dict[str, Any]] = []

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
        self.objects[(Bucket, Key)] = {"Body": bytes(Body), "ACL": ACL, "Metadata": dict(Metadata or {})}
        return {"ETag": "r2-etag"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.get_calls.append({"Bucket": Bucket, "Key": Key})
        entry = self.objects[(Bucket, Key)]
        data = entry["Body"]
        if self.corrupt_on_get:
            data = data + b"-TAMPERED"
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
        if self.return_r2_dev_url:
            return f"https://pub-123456.r2.dev/{key}?X-Amz-Signature=deadbeef&X-Amz-Expires={ExpiresIn}"
        if self.return_unsigned_url:
            return f"https://{self.account_id}.r2.cloudflarestorage.com/{bucket}/{key}"
        return (
            f"https://{self.account_id}.r2.cloudflarestorage.com/{bucket}/{key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={ExpiresIn}&X-Amz-Signature=abc123def456"
        )


def _setup_r2_env(
    tmp_path: Path,
    *,
    strict_no_card: bool = False,
    portal_confirmed: bool = True,
    enabled: bool = True,
    s3_client: FakeR2S3Client | None = None,
    endpoint_url: str | None = None,
    storage_cap_bytes: int = R2_STORAGE_SOFT_CAP_BYTES,
) -> tuple[Any, CloudflareR2Store, FakeR2S3Client]:
    db_path = tmp_path / "studio.db"
    settings = Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        r2_account_id="acct123",
        r2_bucket_name="gpu-studio-r2-private",
        r2_endpoint_url=endpoint_url or "",
        _env_file=None,
    )
    fake_s3 = s3_client or FakeR2S3Client()
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=False,
        r2_s3_client=fake_s3,
    )
    repo = app.state.repo
    repo.update_studio_settings(strict_no_card_mode=strict_no_card)
    repo.update_provider_settings(
        "cloudflare_r2",
        enabled=enabled,
        portal_spend_limit_confirmed=portal_confirmed,
    )
    store = CloudflareR2Store(
        repo=repo,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        settings=settings,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="gpu-studio-r2-private",
        endpoint_url=endpoint_url,
        storage_cap_bytes=storage_cap_bytes,
    )
    return app, store, fake_s3


async def test_r2_bucket2_lock_gate_blocks_all_operations(tmp_path: Path) -> None:
    cases = [
        (True, True, True, "STRICT_NO_CARD_MODE_LOCKED"),
        (False, False, True, "PORTAL_SPEND_LIMIT_UNCONFIRMED"),
        (False, True, False, "PROVIDER_DISABLED"),
    ]
    for idx, (strict, confirmed, enabled, expected_code) in enumerate(cases):
        sub = tmp_path / f"case_{idx}"
        sub.mkdir()
        _, store, fake_s3 = _setup_r2_env(
            sub,
            strict_no_card=strict,
            portal_confirmed=confirmed,
            enabled=enabled,
        )
        with pytest.raises(ArtifactPolicyError, match=expected_code):
            await store.put_bytes("a.bin", b"data")
        with pytest.raises(ArtifactPolicyError, match=expected_code):
            await store.get_bytes("a.bin")
        with pytest.raises(ArtifactPolicyError, match=expected_code):
            store.generate_private_url("a.bin", 300)
        with pytest.raises(ArtifactPolicyError, match=expected_code):
            await store.prune_expired()
        assert fake_s3.put_calls == []
        assert fake_s3.get_calls == []
        assert fake_s3.delete_calls == []
        assert fake_s3.presign_calls == []


async def test_r2_public_dev_url_and_public_acl_hard_ban(tmp_path: Path) -> None:
    # validate_r2_url rejects *.r2.dev
    with pytest.raises(ArtifactPolicyError, match="R2_PUBLIC_DEV_URL_FORBIDDEN"):
        validate_r2_url("https://pub-123.r2.dev/a.png")
    with pytest.raises(ArtifactPolicyError, match="R2_INVALID_ENDPOINT_HOST"):
        validate_r2_url("http://acct123.r2.cloudflarestorage.com", require_r2_s3_host=True)
    assert (
        validate_r2_url("https://acct123.r2.cloudflarestorage.com", require_r2_s3_host=True)
        == "https://acct123.r2.cloudflarestorage.com"
    )

    # Endpoint config containing .r2.dev is rejected on put_bytes
    sub1 = tmp_path / "bad_endpoint"
    sub1.mkdir()
    _, store_bad_ep, fake_s3_ep = _setup_r2_env(
        sub1, endpoint_url="https://pub-999.r2.dev"
    )
    with pytest.raises(ArtifactPolicyError, match="R2_PUBLIC_DEV_URL_FORBIDDEN"):
        await store_bad_ep.put_bytes("a.bin", b"hello")
    assert fake_s3_ep.put_calls == []

    # Fake S3 returning *.r2.dev presigned URL is rejected
    sub2 = tmp_path / "bad_presign"
    sub2.mkdir()
    _, store_bad_url, _ = _setup_r2_env(
        sub2, s3_client=FakeR2S3Client(return_r2_dev_url=True)
    )
    with pytest.raises(ArtifactPolicyError, match="R2_PUBLIC_DEV_URL_FORBIDDEN"):
        store_bad_url.generate_private_url("a.bin", 300)

    # Unsigned URL rejected
    sub3 = tmp_path / "unsigned"
    sub3.mkdir()
    _, store_unsigned, _ = _setup_r2_env(
        sub3, s3_client=FakeR2S3Client(return_unsigned_url=True)
    )
    with pytest.raises(ArtifactPolicyError, match="R2_UNSIGNED_URL_FORBIDDEN"):
        store_unsigned.generate_private_url("a.bin", 300)

    # public=True and acl="public-read" rejected
    sub4 = tmp_path / "acl"
    sub4.mkdir()
    _, store_acl, fake_s3_acl = _setup_r2_env(sub4)
    with pytest.raises(ArtifactPolicyError, match="R2_PUBLIC_BUCKET_FORBIDDEN"):
        await store_acl.put_bytes("a.bin", b"hello", public=True)
    with pytest.raises(ArtifactPolicyError, match="R2_PUBLIC_BUCKET_FORBIDDEN"):
        await store_acl.put_bytes("a.bin", b"hello", acl="public-read")
    assert fake_s3_acl.put_calls == []


async def test_r2_private_presigned_url_and_ttl_bounds(tmp_path: Path) -> None:
    _, store, fake_s3 = _setup_r2_env(tmp_path)
    url = store.generate_private_url("renders/shot.png", 900)
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.hostname == "acct123.r2.cloudflarestorage.com"
    assert "X-Amz-Signature" in parse_qs(parsed.query)
    assert fake_s3.presign_calls[-1]["ExpiresIn"] == 900

    for bad_ttl in (0, -5, 3601):
        with pytest.raises(ArtifactPolicyError, match="INVALID_PRESIGN_TTL"):
            store.generate_private_url("renders/shot.png", bad_ttl)


async def test_r2_storage_cap_8_5_gib_trips_soft_cap_locked(tmp_path: Path) -> None:
    app, store, fake_s3 = _setup_r2_env(tmp_path)
    repo = app.state.repo
    # Anchor storage usage just below 8.5 GiB
    repo.set_local_estimated_used("r2_storage_gb", 8.5 - (100 / BYTES_PER_GIB))
    with pytest.raises(ArtifactCapExceededError, match="R2_STORAGE_CAP_EXCEEDED"):
        await store.put_bytes("big.bin", b"x" * 200)
    assert fake_s3.put_calls == []
    assert repo.get_breaker("cloudflare_r2").state == BreakerState.SOFT_CAP_LOCKED


async def test_r2_class_a_and_class_b_soft_caps_trip_breaker(tmp_path: Path) -> None:
    # Class A cap: 800,000
    sub_a = tmp_path / "class_a"
    sub_a.mkdir()
    app_a, store_a, fake_s3_a = _setup_r2_env(sub_a)
    app_a.state.repo.set_local_estimated_used("r2_class_a_ops", float(R2_CLASS_A_SOFT_CAP))
    with pytest.raises(ArtifactCapExceededError, match="R2_CLASS_A_CAP_EXCEEDED"):
        await store_a.put_bytes("a.bin", b"data")
    assert fake_s3_a.put_calls == []
    assert app_a.state.repo.get_breaker("cloudflare_r2").state == BreakerState.SOFT_CAP_LOCKED

    # Class B cap: 8,000,000
    sub_b = tmp_path / "class_b"
    sub_b.mkdir()
    app_b, store_b, fake_s3_b = _setup_r2_env(sub_b)
    await store_b.put_bytes("b.bin", b"data")
    app_b.state.repo.set_local_estimated_used("r2_class_b_ops", float(R2_CLASS_B_SOFT_CAP))
    with pytest.raises(ArtifactCapExceededError, match="R2_CLASS_B_CAP_EXCEEDED"):
        await store_b.get_bytes("b.bin")
    assert fake_s3_b.get_calls == []
    assert app_b.state.repo.get_breaker("cloudflare_r2").state == BreakerState.SOFT_CAP_LOCKED


async def test_r2_sha256_integrity_upload_and_download(tmp_path: Path) -> None:
    sub1 = tmp_path / "ok"
    sub1.mkdir()
    _, store, fake_s3 = _setup_r2_env(sub1)
    payload = b"verified private artifact"
    good_sha = compute_sha256(payload)
    stored = await store.put_bytes("ok.bin", payload, expected_sha256=good_sha)
    assert stored.sha256 == good_sha
    assert fake_s3.put_calls[-1]["ACL"] == "private"
    assert await store.get_bytes("ok.bin") == payload

    with pytest.raises(ArtifactIntegrityError):
        await store.put_bytes("bad.bin", payload, expected_sha256="0" * 64)

    sub2 = tmp_path / "corrupt"
    sub2.mkdir()
    _, store_corrupt, _ = _setup_r2_env(
        sub2, s3_client=FakeR2S3Client(corrupt_on_get=True)
    )
    await store_corrupt.put_bytes("obj.bin", payload)
    with pytest.raises(ArtifactIntegrityError):
        await store_corrupt.get_bytes("obj.bin")


async def test_r2_prune_expired_works_when_soft_cap_locked_and_resyncs_quota(tmp_path: Path) -> None:
    app, store, fake_s3 = _setup_r2_env(tmp_path)
    repo = app.state.repo

    await store.put_bytes("exp.bin", b"e" * 300, ttl_seconds=60, pinned=False)
    await store.put_bytes("pin.bin", b"p" * 120, ttl_seconds=60, pinned=True)
    await app.state.breaker.trip_soft_cap("cloudflare_r2", "Simulated cap lock")
    assert repo.get_breaker("cloudflare_r2").state == BreakerState.SOFT_CAP_LOCKED

    # Prune MUST succeed even while breaker is SOFT_CAP_LOCKED
    future = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    pruned, reclaimed = await store.prune_expired(now=future)
    assert pruned == ["exp.bin"]
    assert reclaimed == 300
    assert [c["Key"] for c in fake_s3.delete_calls] == ["exp.bin"]
    assert ("gpu-studio-r2-private", "pin.bin") in fake_s3.objects

    quota = repo.get_quota("r2_storage_gb")
    assert quota is not None
    assert quota.local_estimated_used == pytest.approx(120 / BYTES_PER_GIB, rel=1e-6)


async def test_vault_prune_endpoint_403_explicit_r2_locked_and_skips_when_omitted(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "studio.db"
    settings = Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        r2_account_id="acct123",
        r2_bucket_name="gpu-studio-r2-private",
        _env_file=None,
    )
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=False,
        r2_s3_client=FakeR2S3Client(),
    )
    local_cas = app.state.vault_stores["local_cas"]
    await local_cas.put_bytes("stale.bin", b"old-data", ttl_seconds=-10, pinned=False)

    with TestClient(app) as client:
        explicit = client.post(
            "/v1/vault/prune",
            json={"storage_backend": "cloudflare_r2", "dry_run": False},
        )
        assert explicit.status_code == 403
        assert "STRICT_NO_CARD_MODE_LOCKED" in explicit.json()["detail"]

        # Omitting storage_backend skips locked R2 and still prunes local_cas
        auto_prune = client.post("/v1/vault/prune", json={"dry_run": False})
        assert auto_prune.status_code == 200
        body = auto_prune.json()
        assert body["pruned_count"] == 1
        assert body["pruned_keys"] == ["stale.bin"]


def test_artifact_ref_rejects_r2_dev_and_insecure_http_allows_loopback() -> None:
    with pytest.raises(ValidationError, match="R2_PUBLIC_DEV_URL_FORBIDDEN"):
        ArtifactRef(
            object_key="a.png",
            storage_backend="cloudflare_r2",
            sha256="a" * 64,
            presigned_url="https://pub-123.r2.dev/a.png?X-Amz-Signature=x",
        )
    with pytest.raises(ValidationError, match="INSECURE_PRESIGNED_URL"):
        ArtifactRef(
            object_key="a.png",
            storage_backend="b2_private",
            sha256="a" * 64,
            presigned_url="http://example.com/a.png?X-Amz-Signature=x",
        )

    loopback = ArtifactRef(
        object_key="local.bin",
        storage_backend="local_cas",
        sha256="b" * 64,
        presigned_url="http://127.0.0.1:8787/v1/vault/local/local.bin?exp=9999999999&sig=abc",
    )
    assert loopback.presigned_url is not None
    assert loopback.presigned_url.startswith("http://127.0.0.1:")


def test_worker_envelope_build_verify_and_tamper_detection() -> None:
    env = build_worker_envelope(
        job_id="job_1",
        attempt_id="att_1",
        project_id="tts_studio",
        provider_id="modal",
        task_type="TTS_INFER",
        payload={"text": "hello world", "voice": "narrator"},
        gpu_tier="L4",
    )
    assert verify_worker_envelope(env) is True
    tampered = env.model_copy(update={"payload": {"text": "TAMPERED", "voice": "narrator"}})
    assert verify_worker_envelope(tampered) is False


@pytest.mark.parametrize(
    ("gpu_tier", "expected_device"),
    [
        ("L4", "OPTIX"),
        ("A10", "OPTIX"),
        ("A100_40G", "OPTIX"),
        ("A100_80G", "OPTIX"),
        ("H100", "OPTIX"),
        ("T4", "CUDA"),
        ("CPU", "CPU"),
        ("UNKNOWN_GPU", "CPU"),
    ],
)
def test_select_blender_cycles_device_mapping(gpu_tier: str, expected_device: str) -> None:
    assert select_blender_cycles_device(gpu_tier) == expected_device


def test_build_blender_cycles_command_strict_ordering() -> None:
    cmd_frame = build_blender_cycles_command(
        "blender",
        "scene.blend",
        "out/frame_####",
        frame=7,
        render_animation=False,
        gpu_tier="L4",
    )
    assert cmd_frame == [
        "blender",
        "-b",
        "scene.blend",
        "-E",
        "CYCLES",
        "-o",
        "out/frame_####",
        "-f",
        "7",
        "--",
        "--cycles-device",
        "OPTIX",
    ]
    cmd_anim = build_blender_cycles_command(
        "blender",
        "scene.blend",
        "out/anim_####",
        render_animation=True,
        gpu_tier="T4",
    )
    assert cmd_anim == [
        "blender",
        "-b",
        "scene.blend",
        "-E",
        "CYCLES",
        "-o",
        "out/anim_####",
        "-a",
        "--",
        "--cycles-device",
        "CUDA",
    ]


@pytest.mark.parametrize(
    "task_type",
    ["BLENDER_RENDER", "TTS_INFER", "AUDIO_EMBED", "VISION_CHECK", "LLM_FAST"],
)
def test_modal_and_beam_workers_execute_all_supported_tasks_with_parity(task_type: str) -> None:
    assert beam_worker.QUARANTINED_PAID_GATED_DISABLED is True

    env = build_worker_envelope(
        job_id=f"job_{task_type}",
        attempt_id="att_1",
        project_id="blender_studio",
        provider_id="modal",
        task_type=task_type,
        payload={"prompt": "test prompt", "text": "hello", "frame": 3},
        gpu_tier="L4",
    )
    modal_res = modal_worker.execute_envelope(env)
    beam_res = beam_worker.execute_envelope(env)

    assert verify_result_envelope(modal_res) is True
    assert verify_result_envelope(beam_res) is True
    assert modal_res.status == "COMPLETED"
    assert modal_res.result == beam_res.result
    assert modal_res.result_sha256 == beam_res.result_sha256


def test_modal_worker_source_has_no_region_pinning() -> None:
    source = Path(modal_worker.__file__).read_text(encoding="utf-8")
    assert "region=" not in source
