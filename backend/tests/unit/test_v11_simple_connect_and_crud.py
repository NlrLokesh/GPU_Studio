"""Tests for v1.1.0 Control Center: live-summary, connect/disconnect, MCP install, and project CRUD."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.contracts import BreakerState, JobStatus, TelemetryEventType
from app.core.secrets import SecretStore
from app.db.database import init_db
from app.main import create_app


def _make_v11_app(
    tmp_path: Path,
    *,
    mcp_config_path: Path | None = None,
    probe_transports: dict[str, httpx.AsyncBaseTransport] | None = None,
    env_secrets: dict[str, str] | None = None,
) -> tuple:
    db_path = tmp_path / "v11_studio.db"
    cfg_path = mcp_config_path or (tmp_path / ".gemini" / "config" / "mcp_config.json")
    settings = Settings(
        studio_db_path=str(db_path),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        antigravity_mcp_config_path=str(cfg_path),
        _env_file=None,
    )
    secrets = SecretStore(use_keyring=False, env_overrides=env_secrets or {})
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=True,
        secret_store=secrets,
        probe_transports=probe_transports,
        antigravity_mcp_config_path=cfg_path,
    )
    return app, db_path, cfg_path, secrets


def test_v10_database_migrates_cleanly_to_v11_columns(tmp_path: Path) -> None:
    """An existing v1.0 SQLite DB without v1.1 columns upgrades idempotently via init_db."""
    db_path = tmp_path / "legacy_v10.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE studio_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                strict_no_card_mode INTEGER NOT NULL DEFAULT 1,
                global_kill_switch INTEGER NOT NULL DEFAULT 0,
                active_artifact_backend TEXT NOT NULL DEFAULT 'local_cas',
                webhook_discord_url_ref TEXT,
                windows_toast_enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE projects (
                project_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                default_commercial INTEGER NOT NULL DEFAULT 0,
                default_privacy TEXT NOT NULL DEFAULT 'PUBLIC',
                daily_usd_equiv_cap REAL NOT NULL DEFAULT 0.0,
                rpm_limit INTEGER NOT NULL DEFAULT 60,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            """
        )

    init_db(db_path)
    with sqlite3.connect(db_path) as conn:
        studio_cols = {r[1] for r in conn.execute("PRAGMA table_info(studio_settings)").fetchall()}
        project_cols = {r[1] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        assert {"mcp_bridge_enabled", "last_mcp_activity_at"} <= studio_cols
        assert {"project_type", "local_origin", "is_sample"} <= project_cols


def test_provider_connect_probe_disconnect_and_zero_secrets_in_sqlite(tmp_path: Path) -> None:
    def groq_probe_handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if auth == "Bearer gsk_valid_secret_999":
            return httpx.Response(200, json={"data": [{"id": "llama-3.1-8b-instant"}]})
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})

    app, db_path, _, secrets = _make_v11_app(
        tmp_path,
        probe_transports={"groq_free": httpx.MockTransport(groq_probe_handler)},
    )

    with TestClient(app) as client:
        # 1. Initially groq_free has no credentials
        r_conn0 = client.get("/v1/providers/groq_free/connection")
        assert r_conn0.status_code == 200
        assert r_conn0.json()["credentials_configured"] is False
        assert r_conn0.json()["connection_status"] == "NOT_CONNECTED"

        # 2. Bad key rejected by live probe -> 400 and NOT saved
        r_bad = client.post(
            "/v1/providers/groq_free/connect",
            json={"credentials": {"GROQ_API_KEY": "gsk_wrong_key"}, "test_connection": True},
        )
        assert r_bad.status_code == 400
        assert secrets.has_secret("GROQ_API_KEY") is False

        # 3. Valid key passes live probe -> saved in SecretStore, enabled=True, zero secrets in DB
        secret_val = "gsk_valid_secret_999"
        r_ok = client.post(
            "/v1/providers/groq_free/connect",
            json={"credentials": {"GROQ_API_KEY": secret_val}, "test_connection": True},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["probe_status"] == "VERIFIED_LIVE"
        assert body["provider"]["settings"]["enabled"] is True
        assert body["connection"]["credentials_configured"] is True
        assert body["connection"]["connection_status"] == "CONNECTED"
        assert secrets.get_secret("GROQ_API_KEY") == secret_val

        # Verify raw secret NEVER appears in any SQLite table (including audit_logs!)
        with sqlite3.connect(db_path) as conn:
            for (tbl,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall():
                for row in conn.execute(f"SELECT * FROM {tbl}").fetchall():
                    for col in row:
                        if isinstance(col, str):
                            assert secret_val not in col, f"Raw secret leaked into {tbl}!"

        # 4. Bucket 2 (modal) cannot be enabled while strict_no_card_mode=True, and beam stays 409
        r_beam = client.post(
            "/v1/providers/beam/connect",
            json={"credentials": {}, "test_connection": False},
        )
        assert r_beam.status_code == 409

        r_modal = client.post(
            "/v1/providers/modal/connect",
            json={
                "credentials": {"MODAL_TOKEN_ID": "ak-123", "MODAL_TOKEN_SECRET": "as-456"},
                "test_connection": False,
            },
        )
        assert r_modal.status_code == 200
        assert r_modal.json()["provider"]["settings"]["enabled"] is False
        assert "No-Card Free Mode is ON" in r_modal.json()["warning"]

        # 5. Disconnect with clear_credentials=True disables & wipes SecretStore
        r_disc = client.post(
            "/v1/providers/groq_free/disconnect",
            json={"clear_credentials": True},
        )
        assert r_disc.status_code == 200
        assert r_disc.json()["provider"]["settings"]["enabled"] is False
        assert r_disc.json()["connection"]["credentials_configured"] is False
        assert secrets.has_secret("GROQ_API_KEY") is False


def test_antigravity_mcp_install_preserves_siblings_toggle_pauses_and_uninstall(tmp_path: Path) -> None:
    cfg_path = tmp_path / ".gemini" / "config" / "mcp_config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    initial_cfg = {
        "mcpServers": {
            "existing-sibling-mcp": {
                "command": "node",
                "args": ["sibling.js"],
            }
        }
    }
    cfg_path.write_text(json.dumps(initial_cfg, indent=2), encoding="utf-8")

    app, _, _, secrets = _make_v11_app(tmp_path, mcp_config_path=cfg_path)

    with TestClient(app) as client:
        # 1. Status initially not installed, bridge not paused
        s0 = client.get("/v1/mcp/status").json()
        assert s0["installed_in_antigravity"] is False
        assert s0["bridge_paused"] is False
        assert s0["other_servers_count"] == 1

        # 2. Install writes virtual-gpu-studio, creates .bak, preserves sibling, runs self-test
        r_inst = client.post("/v1/mcp/install", json={"run_self_test": True})
        assert r_inst.status_code == 200
        inst = r_inst.json()
        assert inst["installed_in_antigravity"] is True
        assert inst["bridge_paused"] is False
        assert inst["backup_path"] is not None
        assert Path(inst["backup_path"]).is_file()
        assert inst["self_test"]["ok"] is True
        assert len(inst["self_test"]["tools"]) == 6
        assert secrets.has_secret("ANTIGRAVITY_MCP_API_KEY") is True

        saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert "existing-sibling-mcp" in saved_cfg["mcpServers"]
        assert "virtual-gpu-studio" in saved_cfg["mcpServers"]
        assert saved_cfg["mcpServers"]["virtual-gpu-studio"]["env"]["GPU_STUDIO_API_KEY"] == (
            "${GPU_STUDIO_API_KEY}"
        )

        # 3. Toggle pause -> instantly blocks X-MCP-Bridge calls with 403 MCP_BRIDGE_PAUSED
        r_pause = client.post("/v1/mcp/toggle", json={"enabled": False})
        assert r_pause.status_code == 200
        assert r_pause.json()["bridge_paused"] is True

        r_blocked = client.get("/v1/providers", headers={"X-MCP-Bridge": "1"})
        assert r_blocked.status_code == 403
        assert "MCP_BRIDGE_PAUSED" in r_blocked.json()["detail"]

        # Resume -> succeeds again and updates last_mcp_activity_at
        r_resume = client.post("/v1/mcp/toggle", json={"enabled": True})
        assert r_resume.status_code == 200
        assert r_resume.json()["bridge_paused"] is False

        r_ok = client.get("/v1/providers", headers={"X-MCP-Bridge": "1"})
        assert r_ok.status_code == 200
        assert client.get("/v1/mcp/status").json()["last_mcp_activity_at"] is not None

        # 4. Uninstall removes ONLY virtual-gpu-studio and revokes dedicated key
        r_un = client.post("/v1/mcp/uninstall", json={})
        assert r_un.status_code == 200
        assert r_un.json()["installed_in_antigravity"] is False
        assert r_un.json()["removed"] is True
        assert secrets.has_secret("ANTIGRAVITY_MCP_API_KEY") is False

        after_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert "existing-sibling-mcp" in after_cfg["mcpServers"]
        assert "virtual-gpu-studio" not in after_cfg["mcpServers"]

        events = [e.event_type for e in app.state.ws_bus.recent_events]
        assert TelemetryEventType.MCP_STATUS_CHANGED.value in events


def test_project_crud_disconnect_delete_and_loopback_cors(tmp_path: Path) -> None:
    app, _, _, _ = _make_v11_app(tmp_path)

    with TestClient(app) as client:
        # 1. Non-loopback local_origin rejected with 400
        r_bad_origin = client.post(
            "/v1/projects",
            json={
                "name": "Bad External Site",
                "local_origin": "https://evil.example.com",
            },
        )
        assert r_bad_origin.status_code == 400
        assert "INVALID_LOCAL_ORIGIN" in r_bad_origin.json()["detail"]

        # 2. Create custom Voice Copy Website with localhost:3000 origin -> auto-issues key
        r_create = client.post(
            "/v1/projects",
            json={
                "name": "My Voice Copy Website",
                "project_type": "VOICE_APP",
                "is_commercial": False,
                "has_private_data": True,
                "local_origin": "http://localhost:3000/",
            },
        )
        assert r_create.status_code == 201
        created = r_create.json()
        pid = created["project"]["project_id"]
        raw_key = created["api_key"]["raw_api_key"]
        assert pid == "my-voice-copy-website"
        assert created["project"]["default_privacy"] == "PRIVATE_SENSITIVE"
        assert created["project"]["default_commercial"] is False
        assert created["project"]["local_origin"] == "http://localhost:3000"
        assert created["project"]["is_sample"] is False
        assert raw_key.startswith("gstudio_")

        # Loopback CORS reflects http://localhost:3000 while active, blocks evil origin
        r_cors_ok = client.options(
            "/v1/jobs",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
        )
        assert r_cors_ok.status_code == 200
        assert r_cors_ok.headers.get("access-control-allow-origin") == "http://localhost:3000"

        r_cors_bad = client.options(
            "/v1/jobs",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        assert r_cors_bad.headers.get("access-control-allow-origin") is None

        # Job succeeds while connected
        r_job_ok = client.post(
            "/v1/jobs",
            headers={"X-API-Key": raw_key},
            json={
                "project_id": pid,
                "task_type": "TTS_INFER",
                "privacy_level": "PRIVATE_SENSITIVE",
                "payload": {"text": "Hello"},
            },
        )
        assert r_job_ok.status_code == 200
        assert r_job_ok.json()["status"] == JobStatus.COMPLETED.value

        # 3. Disconnect project -> 403 PROJECT_DISCONNECTED & CORS origin revoked!
        r_disc = client.patch(f"/v1/projects/{pid}", json={"active": False})
        assert r_disc.status_code == 200
        assert r_disc.json()["active"] is False

        r_job_blocked = client.post(
            "/v1/jobs",
            headers={"X-API-Key": raw_key},
            json={"project_id": pid, "task_type": "TTS_INFER", "payload": {"text": "Hello"}},
        )
        assert r_job_blocked.status_code == 403
        assert "PROJECT_DISCONNECTED" in r_job_blocked.json()["detail"]

        r_cors_revoked = client.options(
            "/v1/jobs",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
        )
        assert r_cors_revoked.headers.get("access-control-allow-origin") is None

        # 4. Delete sample project (even after running a job on it!) works cleanly
        r_sample_job = client.post(
            "/v1/jobs",
            json={"project_id": "wave-back", "task_type": "LLM_FAST", "payload": {"prompt": "hi"}},
        )
        assert r_sample_job.status_code == 200
        r_del_sample = client.delete("/v1/projects/wave-back")
        assert r_del_sample.status_code == 200
        assert r_del_sample.json() == {"project_id": "wave-back", "deleted": True}
        assert all(p["project_id"] != "wave-back" for p in client.get("/v1/projects").json())


def test_live_summary_reports_busy_idle_connected_gpus_antigravity_and_apps(tmp_path: Path) -> None:
    app, _, _, _ = _make_v11_app(
        tmp_path,
        env_secrets={"GROQ_API_KEY": "gsk_ready_test"},
    )
    repo = app.state.repo

    with TestClient(app) as client:
        # 1. Idle summary shows next-ready GPU, connected providers, Antigravity & apps
        r_idle = client.get("/v1/live-summary")
        assert r_idle.status_code == 200
        idle = r_idle.json()
        assert idle["active_jobs"] == []
        assert idle["active_gpu_right_now"]["status"] == "READY"
        assert idle["active_gpu_right_now"]["provider_id"] == "groq_free"
        assert any(
            p["provider_id"] == "local_cpu" and p["connected"] is True
            for p in idle["connected_gpu_providers"]
        )
        assert any(
            p["provider_id"] == "groq_free" and p["connected"] is True
            for p in idle["connected_gpu_providers"]
        )
        assert idle["connected_apps"]["connected_count"] == 3
        assert idle["antigravity_bridge"]["installed_in_config"] is False

        # 2. Insert a RUNNING job -> live-summary immediately switches active_gpu_right_now to BUSY
        running_job = repo.create_job(
            project_id="telugu-voice-studio",
            lane="LANE_A",
            execution_mode="SINGLE_FASTEST",
            task_type="TTS_INFER",
            vram_min_gb=0.0,
            privacy_level="PRIVATE_SENSITIVE",
            commercial_flag=False,
            max_budget_usd_equiv=0.0,
            fallback_policy="FAILOVER_TO_LOCAL",
            status=JobStatus.RUNNING.value,
            payload={"text": "test"},
            selected_provider_id="local_cpu",
        )
        r_busy = client.get("/v1/live-summary")
        assert r_busy.status_code == 200
        busy = r_busy.json()
        assert len(busy["active_jobs"]) == 1
        assert busy["active_jobs"][0]["job_id"] == running_job.job_id
        assert busy["active_gpu_right_now"]["status"] == "BUSY"
        assert busy["active_gpu_right_now"]["provider_id"] == "local_cpu"

        # 3. Engage kill switch when no active jobs -> FROZEN
        repo.update_job(running_job.job_id, status=JobStatus.COMPLETED.value)
        client.post("/v1/settings/kill-switch", json={"engaged": True, "reason": "Test freeze"})
        r_frozen = client.get("/v1/live-summary")
        assert r_frozen.json()["active_gpu_right_now"]["status"] == "FROZEN"

    # Confirm no pytest leftover state: check BreakerState enum referenced cleanly
    assert BreakerState.HEALTHY.value == "HEALTHY"


def test_live_summary_never_picks_batch_only_colab_as_next_up(tmp_path: Path) -> None:
    """When only local_cpu and batch-only colab (LANE_B) are connected, Next Up must be local_cpu."""
    app, _, _, _ = _make_v11_app(tmp_path)
    with TestClient(app) as client:
        r = client.get("/v1/live-summary")
        assert r.status_code == 200
        data = r.json()
        assert data["active_gpu_right_now"]["status"] == "READY"
        assert data["active_gpu_right_now"]["provider_id"] == "local_cpu"
        assert data["active_gpu_right_now"]["provider_id"] != "colab"
        assert all(
            b["provider_id"] != "colab"
            for b in data["active_gpu_right_now"]["backup_chain"]
        )
        # telugu-voice-studio seed defaults to PRIVATE_SENSITIVE + http://127.0.0.1:8000
        projs = {p["project_id"]: p for p in client.get("/v1/projects").json()}
        assert projs["telugu-voice-studio"]["default_privacy"] == "PRIVATE_SENSITIVE"
        assert projs["telugu-voice-studio"]["local_origin"] == "http://127.0.0.1:8000"


def test_deleted_sample_project_stays_deleted_after_reinit(tmp_path: Path) -> None:
    """Once studio_settings exists, re-running init_db must NOT resurrect deleted sample projects."""
    app, db_path, _, _ = _make_v11_app(tmp_path)
    with TestClient(app) as client:
        r_del = client.delete("/v1/projects/wave-back")
        assert r_del.status_code == 200
        assert all(p["project_id"] != "wave-back" for p in client.get("/v1/projects").json())

    # Simulate server restart calling init_db on the already-initialized DB
    init_db(db_path)

    app2, _, _, _ = _make_v11_app(tmp_path)
    with TestClient(app2) as client2:
        ids = {p["project_id"] for p in client2.get("/v1/projects").json()}
        assert "wave-back" not in ids
        assert "telugu-voice-studio" in ids
