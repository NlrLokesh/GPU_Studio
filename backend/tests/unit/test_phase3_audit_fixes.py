"""Phase 3 verification tests for all 8 closed Phase 2 audit items."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.base import (
    AdapterExhaustedError,
    AdapterPolicyRejectedError,
    AdapterRateLimitedError,
    classify_http_status_error,
)
from app.adapters.gemini_free import GeminiFreeAdapter
from app.adapters.local_cpu import LocalCpuAdapter
from app.config import STUDIO_VERSION, Settings
from app.core.contracts import (
    BreakerState,
    JobSubmitRequest,
    PrivacyLevel,
    TaskType,
)
from app.core.secrets import SecretStore
from app.db.database import get_connection
from app.main import create_app
from app.storage.b2_private import B2PrivateStore
from app.storage.base import BYTES_PER_GIB, compute_sha256


class _FakeB2S3Client:
    """Minimal faithful in-memory S3 client for B2 pruning verification."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.deleted_keys: list[str] = []

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ACL: str = "private",
        Metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        _ = (ACL, Metadata)
        self.objects[(Bucket, Key)] = bytes(Body)
        return {"ETag": "fake"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.deleted_keys.append(Key)
        self.objects.pop((Bucket, Key), None)
        return {"DeleteMarker": True}


def _make_settings(tmp_path: Path, db_path: Path) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        b2_bucket_name="test-private-b2",
        _env_file=None,
    )


async def test_b2_prune_expired_resyncs_local_estimated_used_and_prevents_false_cap(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    fake_s3 = _FakeB2S3Client()
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=False,
        b2_s3_client=fake_s3,
    )
    repo = app.state.repo
    b2 = B2PrivateStore(
        repo=repo,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        settings=settings,
        breaker=app.state.breaker,
        metering=app.state.metering,
        s3_client=fake_s3,
        bucket_name="test-private-b2",
        storage_cap_bytes=600,
    )

    # Anchor quota soft_stop_limit to match the tight 600-byte cap
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE quota_buckets SET hard_allowance = ?, soft_stop_limit = ? "
            "WHERE quota_id = 'b2_storage_gb'",
            (1000 / BYTES_PER_GIB, 600 / BYTES_PER_GIB),
        )

    expired_payload = b"x" * 400
    pinned_payload = b"p" * 150
    await b2.put_bytes("tmp/expired.bin", expired_payload, ttl_seconds=60, pinned=False)
    await b2.put_bytes("keep/pinned.bin", pinned_payload, ttl_seconds=60, pinned=True)

    quota_before = repo.get_quota("b2_storage_gb")
    assert quota_before is not None
    assert quota_before.local_estimated_used == pytest.approx(550 / BYTES_PER_GIB, rel=1e-6)

    future = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    pruned_keys, reclaimed = await b2.prune_expired(now=future)
    assert pruned_keys == ["tmp/expired.bin"]
    assert reclaimed == 400
    assert fake_s3.deleted_keys == ["tmp/expired.bin"]
    assert ("test-private-b2", "keep/pinned.bin") in fake_s3.objects

    quota_after = repo.get_quota("b2_storage_gb")
    assert quota_after is not None
    assert quota_after.local_estimated_used == pytest.approx(150 / BYTES_PER_GIB, rel=1e-6)

    # Uploading another 400 bytes must succeed (150 + 400 = 550 <= 600) instead of false-positive cap lock!
    fresh = await b2.put_bytes("tmp/fresh.bin", b"f" * 400, ttl_seconds=300)
    assert fresh.size_bytes == 400
    assert repo.get_breaker("b2_private").state == BreakerState.HEALTHY


async def test_daily_429_vs_http_402_error_codes_and_alert_categories(tmp_path: Path) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    secrets = SecretStore(
        use_keyring=False,
        env_overrides={
            "CLOUDFLARE_ACCOUNT_ID": "cf-acct-123",
            "CLOUDFLARE_WORKERS_AI_TOKEN": "cf-tok-secret",
            "GEMINI_API_KEY": "gem-secret-key",
        },
    )

    def workers_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            text="Daily free neurons exhausted; try again in 3600s",
        )

    def gemini_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            402,
            text="Payment required: insufficient_credits",
        )

    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=True,
        secret_store=secrets,
        http_transports={
            "workers_ai": httpx.MockTransport(workers_handler),
            "gemini_free": httpx.MockTransport(gemini_handler),
        },
    )
    repo = app.state.repo
    repo.update_provider_settings("workers_ai", enabled=True)
    repo.update_provider_settings("gemini_free", enabled=True)

    # 1. Daily 429 on workers_ai -> DAILY_QUOTA_EXHAUSTED
    with TestClient(app) as client:
        resp1 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "LLM_FAST",
                "privacy_level": "PUBLIC",
                "required_provider_id": "workers_ai",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "hello"},
            },
        )
        assert resp1.status_code == 200
        job1 = resp1.json()
        assert job1["status"] == "FAILED"

        # 2. HTTP 402 on gemini_free -> HTTP_402_EXHAUSTED / EXHAUSTED_402
        resp2 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "LLM_FAST",
                "privacy_level": "PUBLIC",
                "required_provider_id": "gemini_free",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "hello"},
            },
        )
        assert resp2.status_code == 200
        job2 = resp2.json()
        assert job2["status"] == "FAILED"

    w_breaker = repo.get_breaker("workers_ai")
    assert w_breaker.state == BreakerState.EXHAUSTED_STOPPED
    assert w_breaker.last_error_code == "DAILY_QUOTA_EXHAUSTED"

    g_breaker = repo.get_breaker("gemini_free")
    assert g_breaker.state == BreakerState.EXHAUSTED_STOPPED
    assert g_breaker.last_error_code == "HTTP_402_EXHAUSTED"

    alerts = repo.list_alerts()
    w_alerts = [a for a in alerts if a.provider_id == "workers_ai"]
    g_alerts = [a for a in alerts if a.provider_id == "gemini_free"]
    assert any(a.category == "DAILY_QUOTA_EXHAUSTED" for a in w_alerts)
    assert all(a.category != "EXHAUSTED_402" for a in w_alerts)
    assert any(a.category == "EXHAUSTED_402" for a in g_alerts)
    assert all(a.category != "DAILY_QUOTA_EXHAUSTED" for a in g_alerts)


@pytest.mark.parametrize(
    "body",
    [
        "insufficient quota; try again in 60s",
        "Daily limit reached. Please try again in 3600s",
        "You exceeded your current quota; try again in 15 seconds",
        "10,000 neurons daily allocation exhausted; try again in 120s",
    ],
)
def test_classify_http_429_daily_quota_precedence_over_try_again_in(body: str) -> None:
    err = classify_http_status_error("groq_free", 429, body, {"retry-after": "60"})
    assert isinstance(err, AdapterExhaustedError)
    assert err.reason_code == "DAILY_QUOTA_EXHAUSTED"
    assert err.http_status == 429


def test_classify_http_429_short_term_rpm_stays_rate_limited() -> None:
    err = classify_http_status_error(
        "groq_free",
        429,
        "Rate limit reached for model llama-3.1-8b-instant; try again in 5s",
        {"retry-after": "5", "x-ratelimit-remaining-requests": "12"},
    )
    assert isinstance(err, AdapterRateLimitedError)
    assert err.reason_code == "RATE_LIMIT_RPM_429"
    assert err.retry_after_seconds == 5.0


async def test_signed_local_vault_route_valid_tampered_expired_and_missing(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    secrets = SecretStore(
        use_keyring=False,
        env_overrides={"STUDIO_LOCAL_URL_SECRET": "unit-test-hmac-secret"},
    )
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=False,
        secret_store=secrets,
    )
    local_cas = app.state.vault_stores["local_cas"]
    payload = b"hello signed local artifact bytes"
    expected_sha = compute_sha256(payload)
    stored = await local_cas.put_bytes("renders/frame_0001.bin", payload, pinned=True)
    assert stored.private_url is not None

    parsed = urlparse(stored.private_url)
    qs = parse_qs(parsed.query)
    exp = qs["exp"][0]
    sig = qs["sig"][0]

    with TestClient(app) as client:
        # Valid signature -> 200 + exact bytes + X-Artifact-SHA256
        ok = client.get(f"{parsed.path}?exp={exp}&sig={sig}")
        assert ok.status_code == 200
        assert ok.content == payload
        assert ok.headers["X-Artifact-SHA256"] == expected_sha

        # Tampered signature -> 403
        bad_sig = ("0" if sig[0] != "0" else "1") + sig[1:]
        tampered = client.get(f"{parsed.path}?exp={exp}&sig={bad_sig}")
        assert tampered.status_code == 403

        # Expired signature -> 403
        expired_exp = int(datetime.now(UTC).timestamp()) - 10
        expired_sig = local_cas._compute_signature("renders/frame_0001.bin", expired_exp)
        expired_resp = client.get(
            f"/v1/vault/local/renders/frame_0001.bin?exp={expired_exp}&sig={expired_sig}"
        )
        assert expired_resp.status_code == 403

        # Deleted/missing object with valid signature -> 404
        missing_url = local_cas.generate_private_url("renders/does_not_exist.bin", 300)
        mp = urlparse(missing_url)
        mqs = parse_qs(mp.query)
        missing_resp = client.get(f"{mp.path}?exp={mqs['exp'][0]}&sig={mqs['sig'][0]}")
        assert missing_resp.status_code == 404


@pytest.mark.parametrize("bad_model", ["../secrets", "foo?bar", "foo#frag", "foo/bar"])
async def test_gemini_free_model_id_sanitization_blocks_before_http(
    tmp_path: Path,
    bad_model: str,
) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"candidates": []})

    adapter = GeminiFreeAdapter(
        repo=app.state.repo,
        metering=app.state.metering,
        secret_store=SecretStore(use_keyring=False, env_overrides={"GEMINI_API_KEY": "k-123"}),
        transport=httpx.MockTransport(handler),
    )
    provider = app.state.repo.get_provider("gemini_free")
    assert provider is not None
    req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        task_type=TaskType.LLM_FAST,
        privacy_level=PrivacyLevel.PUBLIC,
        payload={"model": bad_model, "prompt": "hi"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await adapter.execute(provider, req, "job_1", "att_1")
    assert exc_info.value.reason_code == "INVALID_MODEL_ID"
    assert http_calls == 0


@pytest.mark.parametrize("bad_frame", [True, -1, "abc"])
async def test_local_cpu_invalid_frame_rejected_without_tripping_breaker(
    tmp_path: Path,
    bad_frame: Any,
) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    fake_blender = tmp_path / "blender.exe"
    fake_blender.write_bytes(b"stub")

    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    adapter = LocalCpuAdapter(settings=settings, blender_executable=str(fake_blender))
    app.state.router.register_runner("local_cpu", adapter.execute)
    repo = app.state.repo
    provider = repo.get_provider("local_cpu")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        task_type=TaskType.BLENDER_RENDER,
        required_provider_id="local_cpu",
        fallback_policy="STRICT_SINGLE_PROVIDER",
        payload={"scene_path": str(tmp_path / "scene.blend"), "frame": bad_frame},
    )

    # Direct adapter check
    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await adapter.execute(provider, req, "job_direct", "att_direct")
    assert exc_info.value.reason_code == "INVALID_FRAME_NUMBER"

    # Routed check: breaker failure count MUST stay 0 and state HEALTHY
    job = await app.state.router.submit_job(req)
    assert job.status == "POLICY_REJECTED"
    assert "INVALID_FRAME_NUMBER" in (job.error_message or "")
    breaker = repo.get_breaker("local_cpu")
    assert breaker.consecutive_failures == 0
    assert breaker.state == BreakerState.HEALTHY


def test_secret_store_redact_sensitive_handles_dicts_inside_tuples_and_lists() -> None:
    raw = {
        "headers": [
            {"Authorization": "Bearer secret-1", "Content-Type": "application/json"},
            "plain-item",
        ],
        "nested_tuple": (
            {"api_key": "raw-api-key", "model": "gemini-2.0-flash"},
            {"nested": ({"access_token": "tok-xyz", "ok": True},)},
            "literal",
        ),
        "safe": "value",
    }
    redacted = SecretStore.redact_sensitive(raw)
    assert redacted["headers"][0]["Authorization"] == "[REDACTED]"
    assert redacted["headers"][0]["Content-Type"] == "application/json"
    assert redacted["headers"][1] == "plain-item"
    assert isinstance(redacted["nested_tuple"], tuple)
    assert redacted["nested_tuple"][0]["api_key"] == "[REDACTED]"
    assert redacted["nested_tuple"][0]["model"] == "gemini-2.0-flash"
    assert isinstance(redacted["nested_tuple"][1]["nested"], tuple)
    assert redacted["nested_tuple"][1]["nested"][0]["access_token"] == "[REDACTED]"
    assert redacted["nested_tuple"][1]["nested"][0]["ok"] is True
    assert redacted["nested_tuple"][2] == "literal"
    assert redacted["safe"] == "value"


def test_health_endpoint_version_matches_app_version(tmp_path: Path) -> None:
    db_path = tmp_path / "studio.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    assert app.version == STUDIO_VERSION
    with TestClient(app) as client:
        resp = client.get("/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["version"] == app.version
        assert body["version"] == STUDIO_VERSION
