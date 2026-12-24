"""Phase 4 Gate tests: all 5 Phase 3 polish fixes and unified tunnel-ban scanner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.base import AdapterPolicyRejectedError
from app.adapters.local_cpu import LocalCpuAdapter
from app.adapters.modal_starter import ModalStarterAdapter
from app.config import Settings
from app.core.breaker import CircuitBreakerService
from app.core.contracts import (
    BreakerState,
    FallbackPolicy,
    JobSubmitRequest,
    LaneType,
    TaskType,
)
from app.core.policy import PolicyEngine
from app.core.router import GatewayRouter
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.main import create_app
from app.storage.base import ArtifactPolicyError
from app.storage.cloudflare_r2 import CloudflareR2Store
from workers.templates.tunnel_scanner import (
    scan_notebook_for_banned_tunnels,
    scan_payload_for_banned_tunnels,
    scan_text_for_banned_tunnels,
)


class _FakePresignS3Client:
    def __init__(self, url_to_return: str) -> None:
        self._url = url_to_return

    def generate_presigned_url(
        self,
        operation_name: str,
        *,
        Params: dict[str, Any],
        ExpiresIn: int,
    ) -> str:
        _ = (operation_name, Params, ExpiresIn)
        return self._url


def _make_settings(tmp_path: Path, db_path: Path) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        modal_endpoint_url="https://acct.modal.run/worker",
        r2_bucket_name="private-test-bucket",
        r2_account_id="acct123",
        _env_file=None,
    )


def _unlock_r2(repo: StudioRepository) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings(
        "cloudflare_r2",
        enabled=True,
        portal_spend_limit_confirmed=True,
    )


def _unlock_modal(repo: StudioRepository) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings(
        "modal",
        enabled=True,
        portal_spend_limit_confirmed=True,
    )


@pytest.mark.parametrize(
    ("bad_url", "expected_code"),
    [
        ("http://evil.example.com/obj?X-Amz-Signature=abc", "R2_INVALID_ENDPOINT_HOST"),
        ("https://evil.example.com/obj?X-Amz-Signature=abc", "R2_INVALID_ENDPOINT_HOST"),
        ("https://pub-deadbeef.r2.dev/obj?X-Amz-Signature=abc", "R2_PUBLIC_DEV_URL_FORBIDDEN"),
        ("http://acct123.r2.cloudflarestorage.com/obj?X-Amz-Signature=abc", "R2_INVALID_ENDPOINT_HOST"),
    ],
)
def test_cloudflare_r2_generate_private_url_validates_r2_s3_host(
    tmp_path: Path,
    bad_url: str,
    expected_code: str,
) -> None:
    db_path = tmp_path / "r2.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo
    _unlock_r2(repo)

    store = CloudflareR2Store(
        repo=repo,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        settings=settings,
        s3_client=_FakePresignS3Client(bad_url),
        bucket_name="private-test-bucket",
        account_id="acct123",
    )
    with pytest.raises(ArtifactPolicyError) as exc_info:
        store.generate_private_url("renders/frame_0001.png", expires_in_seconds=300)
    assert expected_code in str(exc_info.value)


def test_cloudflare_r2_generate_private_url_accepts_valid_s3_host(tmp_path: Path) -> None:
    db_path = tmp_path / "r2_ok.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo
    _unlock_r2(repo)

    valid_url = (
        "https://acct123.r2.cloudflarestorage.com/private-test-bucket/frame_0001.png"
        "?X-Amz-Signature=deadbeef"
    )
    store = CloudflareR2Store(
        repo=repo,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        settings=settings,
        s3_client=_FakePresignS3Client(valid_url),
        bucket_name="private-test-bucket",
        account_id="acct123",
    )
    assert store.generate_private_url("frame_0001.png", expires_in_seconds=300) == valid_url


async def test_policy_stage2_checks_bucket2_gates_before_enabled(
    repo: StudioRepository,
    policy: PolicyEngine,
) -> None:
    modal = repo.get_provider("modal")
    assert modal is not None
    assert modal.settings.enabled is False
    assert modal.settings.portal_spend_limit_confirmed is False

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        required_provider_id="modal",
        fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
        max_budget_usd_equiv=1.0,
    )

    # 1. strict_no_card_mode=True + disabled -> STRICT_NO_CARD_MODE_LOCKED (NOT PROVIDER_DISABLED)
    d1 = await policy.evaluate_provider(modal, req, repo.get_studio_settings())
    assert d1.allowed is False
    assert d1.stage == "BUCKET_AND_PORTAL_GATE"
    assert d1.reason_code == "STRICT_NO_CARD_MODE_LOCKED"

    # 2. strict_no_card_mode=False + unconfirmed + disabled -> PORTAL_SPEND_LIMIT_UNCONFIRMED
    repo.update_studio_settings(strict_no_card_mode=False)
    modal_after_unlock = repo.get_provider("modal")
    assert modal_after_unlock is not None
    d2 = await policy.evaluate_provider(modal_after_unlock, req, repo.get_studio_settings())
    assert d2.allowed is False
    assert d2.stage == "BUCKET_AND_PORTAL_GATE"
    assert d2.reason_code == "PORTAL_SPEND_LIMIT_UNCONFIRMED"

    # 3. strict_no_card_mode=False + confirmed + disabled -> PROVIDER_DISABLED
    repo.update_provider_settings("modal", portal_spend_limit_confirmed=True, enabled=False)
    modal_confirmed_disabled = repo.get_provider("modal")
    assert modal_confirmed_disabled is not None
    d3 = await policy.evaluate_provider(modal_confirmed_disabled, req, repo.get_studio_settings())
    assert d3.allowed is False
    assert d3.stage == "BUCKET_AND_PORTAL_GATE"
    assert d3.reason_code == "PROVIDER_DISABLED"

    # Also verify Bucket 2 storage provider (cloudflare_r2) follows exact same precedence.
    r2 = repo.get_provider("cloudflare_r2")
    assert r2 is not None
    r2_req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.STORAGE,
        task_type=TaskType.STORAGE_OP,
        required_provider_id="cloudflare_r2",
        fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
    )
    repo.update_studio_settings(strict_no_card_mode=True)
    r2_d1 = await policy.evaluate_provider(r2, r2_req, repo.get_studio_settings())
    assert r2_d1.reason_code == "STRICT_NO_CARD_MODE_LOCKED"

    repo.update_studio_settings(strict_no_card_mode=False)
    r2_d2 = await policy.evaluate_provider(r2, r2_req, repo.get_studio_settings())
    assert r2_d2.reason_code == "PORTAL_SPEND_LIMIT_UNCONFIRMED"


@pytest.mark.parametrize(
    "payload",
    [
        {"config": {"nested": {"modal_region": "eu-west-1"}}},
        {"options": [{"pin_region": "us-east"}]},
        {"outer": {"list": [{"cloud_region": "ap-south-1"}]}},
        {"deep": {"region": "us-west-2"}},
    ],
)
async def test_modal_recursive_region_pinning_rejected_with_zero_http_calls(
    tmp_path: Path,
    payload: dict[str, Any],
) -> None:
    db_path = tmp_path / "modal_region.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=SecretStore(
            use_keyring=False,
            env_overrides={"MODAL_TOKEN_ID": "id-x", "MODAL_TOKEN_SECRET": "sec-y"},
        ),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    repo: StudioRepository = app.state.repo
    _unlock_modal(repo)
    modal_provider = repo.get_provider("modal")
    assert modal_provider is not None
    adapter: ModalStarterAdapter = app.state.adapters["modal"]

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        required_provider_id="modal",
        fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
        max_budget_usd_equiv=1.0,
        payload=payload,
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await adapter.execute(modal_provider, req, "job_pin", "att_pin")
    assert exc_info.value.reason_code == "MODAL_REGION_PINNING_BLOCKED"
    assert http_calls == 0


@pytest.mark.parametrize("bad_frame", [1.5, 0.5, True, -1])
async def test_local_cpu_rejects_invalid_frame_numbers_without_tripping_breaker(
    tmp_path: Path,
    bad_frame: Any,
) -> None:
    db_path = tmp_path / "local_frame.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo
    gateway: GatewayRouter = app.state.router

    fake_blender = tmp_path / "blender_fake.exe"
    fake_blender.write_bytes(b"")
    adapter = LocalCpuAdapter(settings=settings, blender_executable=str(fake_blender))
    gateway.register_runner("local_cpu", adapter.execute)

    local_provider = repo.get_provider("local_cpu")
    assert local_provider is not None
    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        required_provider_id="local_cpu",
        fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
        payload={"scene_path": "scene.blend", "frame": bad_frame},
    )

    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await adapter.execute(local_provider, req, "job_bad_frame", "att_1")
    assert exc_info.value.reason_code == "INVALID_FRAME_NUMBER"

    # Also verify router path does not trip breaker.
    job = await gateway.submit_job(req)
    assert job.status == "POLICY_REJECTED"
    assert "INVALID_FRAME_NUMBER" in (job.error_message or "")
    breaker_view = repo.get_breaker("local_cpu")
    assert breaker_view.state == BreakerState.HEALTHY.value
    assert breaker_view.consecutive_failures == 0


async def test_manual_trip_daily_quota_exhausted_preserves_error_code_and_alert_category(
    repo: StudioRepository,
    breaker: CircuitBreakerService,
) -> None:
    tripped = await breaker.manual_trip(
        "groq_free",
        state=BreakerState.EXHAUSTED_STOPPED,
        error_code="DAILY_QUOTA_EXHAUSTED",
        error_message="Groq daily request quota exhausted",
        actor="operator",
    )
    assert tripped.state == BreakerState.EXHAUSTED_STOPPED.value
    assert tripped.last_error_code == "DAILY_QUOTA_EXHAUSTED"
    assert tripped.requires_founder_ack is True

    alerts = [a for a in repo.list_alerts() if a.provider_id == "groq_free"]
    assert len(alerts) >= 1
    assert alerts[0].category == "DAILY_QUOTA_EXHAUSTED"
    assert alerts[0].severity == "CRITICAL"


@pytest.mark.parametrize(
    "sample",
    [
        "ngrok http 8000",
        "os.environ['ngrok_auth_token'] = 'secret'",
        "from pyngrok import ngrok",
        "cloudflared tunnel --url http://localhost:8000",
        "https://abc-xyz.trycloudflare.com",
        "npm install -g localtunnel",
        "lt --port 8000",
        "bore local 8000 --to bore.pub",
        "connect via bore.pub:12345",
        "ssh -R 8080:localhost:8000 host",
        "autossh -M 0 -N -R 8080:localhost:8000 user@host",
        "ssh -R 80:localhost:8000 serveo.net",
        "ssh -R 80:localhost:8000 nokey@localhost.run",
    ],
)
def test_tunnel_scanner_blocks_all_banned_patterns(sample: str) -> None:
    assert scan_text_for_banned_tunnels(sample) is not None
    assert scan_payload_for_banned_tunnels({"nested": [{"cmd": sample}]}) is not None


@pytest.mark.parametrize(
    "benign",
    [
        "before rendering",
        "boring cube",
        "keyboard shortcut",
        "format frames",
        "ssh user@host ls",
    ],
)
def test_tunnel_scanner_zero_false_positives_on_normal_strings(benign: str) -> None:
    assert scan_text_for_banned_tunnels(benign) is None
    assert scan_payload_for_banned_tunnels({"prompt": benign, "notes": [benign]}) is None


def test_scan_notebook_for_banned_tunnels_catches_cells_and_metadata() -> None:
    clean_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"notes": "before rendering boring cube"},
        "cells": [
            {"cell_type": "code", "metadata": {}, "source": ["print('format frames')\n"]},
        ],
    }
    assert scan_notebook_for_banned_tunnels(clean_nb) is None

    cell_hit_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "metadata": {},
                "source": ["import subprocess\n", "subprocess.run(['bore', 'local', '8000'])\n"],
            },
        ],
    }
    assert scan_notebook_for_banned_tunnels(cell_hit_nb) == "bore"

    meta_hit_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"tunnel_url": "https://demo.trycloudflare.com"},
        "cells": [{"cell_type": "code", "metadata": {}, "source": "print('ok')"}],
    }
    assert scan_notebook_for_banned_tunnels(meta_hit_nb) == "trycloudflare.com"

    cell_meta_hit_nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {
                "cell_type": "code",
                "metadata": {"helper": "ssh -R 8080:localhost:8000 host"},
                "source": "print('ok')",
            }
        ],
    }
    assert scan_notebook_for_banned_tunnels(cell_meta_hit_nb) == "reverse_ssh"
