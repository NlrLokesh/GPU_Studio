"""Gate 5 unit tests: Phase 4 polish fixes, SHA-256 X-API-Key auth middleware, and MCP routes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import AdapterPolicyRejectedError
from app.adapters.kaggle_batch import KaggleBatchAdapter
from app.config import Settings
from app.core.contracts import FallbackPolicy, JobSubmitRequest, LaneType, TaskType
from app.core.policy import PolicyEngine, _find_pinned_modal_region
from app.db.repositories import StudioRepository
from app.main import create_app
from workers.templates.notebook_builder import (
    generate_colab_notebook,
    generate_kaggle_kernel_files,
)

EXPECTED_MCP_TOOLS = [
    "gpu_get_cluster_status",
    "gpu_run_inference",
    "gpu_fanout_batch",
    "gpu_submit_training",
    "gpu_poll_job",
    "gpu_emergency_stop",
]


def _make_settings(tmp_path: Path, db_path: Path, *, require_api_key: bool = False) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        studio_require_api_key=require_api_key,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        _env_file=None,
    )


# ── Phase 4 Polish Item 1: policy._find_pinned_modal_region non-string values ──


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"modal_region": 123}, "123"),
        ({"config": {"region": 42}}, "42"),
        ({"nested": [{"pin_region": 99.5}]}, "99.5"),
        ({"deep": {"cloud_region": 7}}, "7"),
    ],
)
def test_find_pinned_modal_region_catches_non_string_values(
    payload: dict[str, Any],
    expected: str,
) -> None:
    assert _find_pinned_modal_region(payload) == expected


@pytest.mark.parametrize(
    "payload",
    [
        {"modal_region": "auto"},
        {"config": {"region": "AUTO"}},
        {"config": {"region": "none"}},
        {"modal_region": ""},
        {"modal_region": None},
        {"scene_path": "scene.blend"},
    ],
)
def test_find_pinned_modal_region_allows_non_pinned_values(payload: dict[str, Any]) -> None:
    assert _find_pinned_modal_region(payload) is None


async def test_policy_engine_blocks_non_string_modal_region_pinning(
    repo: StudioRepository,
    policy: PolicyEngine,
) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings("modal", enabled=True, portal_spend_limit_confirmed=True)
    modal = repo.get_provider("modal")
    assert modal is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        required_provider_id="modal",
        fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
        max_budget_usd_equiv=1.0,
        payload={"config": {"region": 42}},
    )
    decision = await policy.evaluate_provider(modal, req, repo.get_studio_settings())
    assert decision.allowed is False
    assert decision.stage == "SECURITY_RULES"
    assert decision.reason_code == "MODAL_REGION_PINNING_BLOCKED"


# ── Phase 4 Polish Item 2: kaggle_batch non-finite / non-positive session_hours ──


@pytest.mark.parametrize("bad_hours", [float("nan"), float("inf"), float("-inf"), 0.0, -1.0])
async def test_kaggle_batch_rejects_invalid_session_hours_with_zero_cli_calls(
    tmp_path: Path,
    bad_hours: float,
) -> None:
    db_path = tmp_path / "kaggle_hours.db"
    settings = _make_settings(tmp_path, db_path)
    cli_calls = 0

    async def spy_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        nonlocal cli_calls
        _ = (cmd, cwd)
        cli_calls += 1
        return 0, "ok", ""

    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=True,
        kaggle_cli_runner=spy_cli,
        kaggle_work_dir=tmp_path / "kaggle_work",
    )
    repo: StudioRepository = app.state.repo
    adapter: KaggleBatchAdapter = app.state.adapters["kaggle"]
    provider = repo.get_provider("kaggle")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_B,
        task_type=TaskType.TRAIN_JOB,
        commercial_flag=False,
        payload={"session_hours": bad_hours},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await adapter.execute(provider, req, "job_bad_hours", "att_1")
    assert exc_info.value.reason_code == "KAGGLE_SESSION_CAP_EXCEEDED"
    assert cli_calls == 0


# ── Phase 4 Polish Item 3: notebook_builder embedded secrets in standalone input_artifacts ──


@pytest.mark.parametrize(
    "bad_artifact",
    [
        {
            "presigned_url": "https://acct.r2.cloudflarestorage.com/b/scene.blend?X-Amz-Signature=ok",
            "api_key": "raw_secret_key",
        },
        {
            "presigned_url": "https://acct.r2.cloudflarestorage.com/b/scene.blend?X-Amz-Signature=ok",
            "nested": {"access_key": "AKIA_TEST_SECRET"},
        },
        {
            "presigned_url": "https://acct.r2.cloudflarestorage.com/b/scene.blend?X-Amz-Signature=ok",
            "token": "ghp_super_secret_token",
        },
    ],
)
def test_notebook_builder_rejects_embedded_secrets_in_standalone_input_artifacts(
    bad_artifact: dict[str, Any],
) -> None:
    with pytest.raises(ValueError, match="EMBEDDED_SECRET_FORBIDDEN"):
        generate_kaggle_kernel_files(
            job_id="job_sec_kaggle",
            task_type="TRAIN_JOB",
            payload={"epochs": 1},
            input_artifacts=[bad_artifact],
        )

    with pytest.raises(ValueError, match="EMBEDDED_SECRET_FORBIDDEN"):
        generate_colab_notebook(
            job_id="job_sec_colab",
            task_type="TRAIN_JOB",
            payload={"epochs": 1},
            input_artifacts=[bad_artifact],
            checkpoint_target="drive",
        )


def test_notebook_builder_accepts_clean_standalone_input_artifacts() -> None:
    safe_artifacts = [
        {
            "presigned_url": "https://acct.r2.cloudflarestorage.com/b/scene.blend?X-Amz-Signature=sig",
            "sha256": "b" * 64,
        }
    ]
    script_py, meta = generate_kaggle_kernel_files(
        job_id="job_clean_kaggle",
        task_type="TRAIN_JOB",
        payload={"epochs": 2},
        input_artifacts=safe_artifacts,
    )
    assert "JOB_ID = 'job_clean_kaggle'" in script_py
    assert meta["is_private"] is True

    nb = generate_colab_notebook(
        job_id="job_clean_colab",
        task_type="TRAIN_JOB",
        payload={"epochs": 2},
        input_artifacts=safe_artifacts,
        checkpoint_target="b2_private",
    )
    assert nb["nbformat"] == 4
    assert nb["nbformat_minor"] == 5
    assert len(nb["cells"]) == 4


# ── SHA-256 X-API-Key & Bearer Auth Middleware ────────────────────────────────


def test_api_key_auth_middleware_sha256_last_used_and_revocation(tmp_path: Path) -> None:
    db_path = tmp_path / "auth.db"
    settings = _make_settings(tmp_path, db_path, require_api_key=False)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo

    with TestClient(app) as client:
        # Create key
        created_resp = client.post(
            "/v1/projects/telugu-voice-studio/keys",
            json={"label": "auth-test-key", "scopes": ["jobs:write"]},
        )
        assert created_resp.status_code == 201
        created = created_resp.json()
        raw_key = created["raw_api_key"]
        key_id = created["key_id"]
        assert raw_key.startswith("gstudio_")

        # Confirm SHA-256-only persistence in SQLite (raw key is NEVER stored)
        expected_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        with sqlite3.connect(db_path) as conn:
            row = conn.execute(
                "SELECT key_hash, last_used_at FROM project_api_keys WHERE key_id = ?",
                (key_id,),
            ).fetchone()
            assert row is not None
            assert row[0] == expected_hash
            assert raw_key not in row[0]
            assert row[1] is None

        # Valid X-API-Key succeeds (200) and updates last_used_at
        ok_resp = client.get("/v1/providers", headers={"X-API-Key": raw_key})
        assert ok_resp.status_code == 200
        key_after_x = next(
            k for k in repo.list_project_keys("telugu-voice-studio") if k.key_id == key_id
        )
        assert key_after_x.last_used_at is not None

        # Valid Authorization: Bearer gstudio_... succeeds (200)
        bearer_resp = client.get("/v1/providers", headers={"Authorization": f"Bearer {raw_key}"})
        assert bearer_resp.status_code == 200

        # Invalid X-API-Key and invalid Bearer return 401
        assert client.get("/v1/providers", headers={"X-API-Key": "gstudio_invalid_key"}).status_code == 401
        assert (
            client.get("/v1/providers", headers={"Authorization": "Bearer gstudio_invalid_key"}).status_code
            == 401
        )
        assert (
            client.get("/v1/providers", headers={"Authorization": "Bearer totally_bogus"}).status_code == 401
        )

        # Revoke key -> subsequent requests return 401
        revoke_resp = client.post(f"/v1/projects/telugu-voice-studio/keys/{key_id}/revoke")
        assert revoke_resp.status_code == 200
        assert revoke_resp.json()["revoked"] is True

        assert client.get("/v1/providers", headers={"X-API-Key": raw_key}).status_code == 401
        assert (
            client.get("/v1/providers", headers={"Authorization": f"Bearer {raw_key}"}).status_code == 401
        )


def test_api_key_auth_middleware_enforces_require_api_key_except_health(tmp_path: Path) -> None:
    db_path = tmp_path / "auth_strict.db"
    settings = _make_settings(tmp_path, db_path, require_api_key=True)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo
    created = repo.create_project_key("telugu-voice-studio", "strict-key", ["cluster:read"])

    with TestClient(app) as client:
        # /v1/health remains accessible without header
        health_resp = client.get("/v1/health")
        assert health_resp.status_code == 200

        # Missing header on /v1/providers returns 401
        missing_resp = client.get("/v1/providers")
        assert missing_resp.status_code == 401
        assert "Missing X-API-Key" in missing_resp.json()["detail"]

        # Valid X-API-Key succeeds (200)
        ok_resp = client.get("/v1/providers", headers={"X-API-Key": created.raw_api_key})
        assert ok_resp.status_code == 200


# ── GET /v1/mcp/config & POST /v1/mcp/self-test ───────────────────────────────


def test_mcp_config_route_returns_resolved_paths_six_tools_and_zero_secrets(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_cfg.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)

    with TestClient(app) as client:
        resp = client.get("/v1/mcp/config")
        assert resp.status_code == 200
        data = resp.json()

        assert data["server_name"] == "virtual-gpu-studio"
        assert data["transport"] == "stdio"
        assert data["script_exists"] is True
        assert Path(data["script_path"]).is_file()
        assert Path(data["python_executable"]).is_file()
        assert ".venv" in data["python_executable"].lower() or Path(data["python_executable"]).exists()
        assert data["expected_tools"] == EXPECTED_MCP_TOOLS

        server_entry = data["mcp_config"]["mcpServers"]["virtual-gpu-studio"]
        assert server_entry["command"] == data["python_executable"]
        assert server_entry["args"] == [data["script_path"]]
        assert server_entry["env"]["GPU_STUDIO_API_KEY"] == "${GPU_STUDIO_API_KEY}"

        # Ensure zero raw gstudio_ secrets appear in the serialized config payload
        serialized = json.dumps(data)
        assert "gstudio_" not in serialized


def test_mcp_self_test_route_passes_real_stdio_handshake(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_selftest.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/mcp/self-test",
            json={"timeout_seconds": 15.0, "check_live_status": False},
        )
        assert resp.status_code == 200
        data = resp.json()

        assert data["ok"] is True, data
        assert data["returncode"] == 0
        assert data["stdout_clean"] is True
        assert data["initialize_ok"] is True
        assert data["exact_tool_match"] is True
        assert data["tools"] == EXPECTED_MCP_TOOLS
        assert data["parse_errors"] == []
