"""Phase 4 integration tests: true concurrent /v1/fanout, mid-batch failover, and Lane B guardrails."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.contracts import BreakerState, TelemetryEventType
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.main import create_app


def _make_settings(
    tmp_path: Path,
    db_path: Path,
    *,
    kaggle_watchdog_seconds: float = 0.05,
    kaggle_poll_interval_seconds: float = 0.01,
) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        modal_endpoint_url="https://acct.modal.run/worker",
        kaggle_work_dir=str(tmp_path / "kaggle_runs"),
        kaggle_queued_watchdog_seconds=kaggle_watchdog_seconds,
        kaggle_poll_interval_seconds=kaggle_poll_interval_seconds,
        colab_output_dir=str(tmp_path / "colab_out"),
        _env_file=None,
    )


def _unlock_modal(repo: StudioRepository, *, concurrency_cap: int = 2) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings(
        "modal",
        enabled=True,
        portal_spend_limit_confirmed=True,
        custom_concurrency_cap=concurrency_cap,
    )


def _modal_secret_store() -> SecretStore:
    return SecretStore(
        use_keyring=False,
        env_overrides={
            "MODAL_TOKEN_ID": "ak-modal-id",
            "MODAL_TOKEN_SECRET": "as-modal-secret",
        },
    )


async def test_true_concurrent_fanout_respects_semaphores_and_ordered_manifest(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "fanout_conc.db"
    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=False,
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)

    # Strict per-provider concurrency caps.
    repo.update_provider_settings("workers_ai", custom_concurrency_cap=2, priority_weight=100)
    repo.update_provider_settings("groq_free", custom_concurrency_cap=1, priority_weight=110)
    repo.update_provider_settings("local_cpu", custom_concurrency_cap=2, priority_weight=500)
    repo.update_provider_settings("gemini_free", enabled=False)

    in_flight_global = 0
    peak_global = 0
    in_flight_per_provider: dict[str, int] = {"workers_ai": 0, "groq_free": 0, "local_cpu": 0}
    peak_per_provider: dict[str, int] = {"workers_ai": 0, "groq_free": 0, "local_cpu": 0}

    def _make_runner(pid: str, usd_per_shard: float):
        async def _runner(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
            nonlocal in_flight_global, peak_global
            _ = (provider, attempt_id)
            in_flight_global += 1
            in_flight_per_provider[pid] += 1
            peak_global = max(peak_global, in_flight_global)
            peak_per_provider[pid] = max(peak_per_provider[pid], in_flight_per_provider[pid])
            try:
                await asyncio.sleep(0.05)
                frame = req.payload.get("frame", 0)
                sha = hashlib.sha256(f"{pid}:{frame}:{job_id}".encode()).hexdigest()
                return {
                    "provider_id": pid,
                    "frame": frame,
                    "sha256": sha,
                    "estimated_usd_equiv": usd_per_shard,
                }
            finally:
                in_flight_global -= 1
                in_flight_per_provider[pid] -= 1

        return _runner

    gateway.register_runner("workers_ai", _make_runner("workers_ai", 0.0))
    gateway.register_runner("groq_free", _make_runner("groq_free", 0.0))
    gateway.register_runner("local_cpu", _make_runner("local_cpu", 0.0))

    with TestClient(app) as client:
        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "3d-blender-studio",
                "task_type": "LLM_FAST",
                "lane": "LANE_A",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "shards": [{"frame": i, "prompt": f"shard-{i}"} for i in range(6)],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "COMPLETED"
    assert body["shard_count"] == 6
    assert body["failed_shard_count"] == 0
    assert body["total_usd_equiv"] == 0.0
    assert peak_global >= 2
    assert peak_per_provider["workers_ai"] <= 2
    assert peak_per_provider["groq_free"] <= 1
    assert peak_per_provider["local_cpu"] <= 2

    manifest = body["frame_manifest"]
    assert [m["shard_index"] for m in manifest] == [0, 1, 2, 3, 4, 5]
    assert [m["frame"] for m in manifest] == [0, 1, 2, 3, 4, 5]
    assert all(m["status"] == "COMPLETED" and m["sha256"] and len(m["sha256"]) == 64 for m in manifest)
    assert sum(body["provider_shard_counts"].values()) == 6
    assert set(body["provider_shard_counts"].keys()) >= {"workers_ai", "groq_free"}


async def test_true_concurrent_blender_fanout_with_modal_and_local_cpu(tmp_path: Path) -> None:
    db_path = tmp_path / "blender_fanout.db"
    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=False,
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)
    _unlock_modal(repo, concurrency_cap=2)

    in_flight = 0
    peak_in_flight = 0

    async def modal_runner(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        nonlocal in_flight, peak_in_flight
        _ = (provider, job_id, attempt_id)
        in_flight += 1
        peak_in_flight = max(peak_in_flight, in_flight)
        try:
            await asyncio.sleep(0.05)
            frame = req.payload["frame"]
            return {
                "provider_id": "modal",
                "frame": frame,
                "sha256": hashlib.sha256(f"modal-frame-{frame}".encode()).hexdigest(),
                "estimated_usd_equiv": 0.05,
            }
        finally:
            in_flight -= 1

    async def local_runner(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, job_id, attempt_id)
        frame = req.payload["frame"]
        return {
            "provider_id": "local_cpu",
            "frame": frame,
            "sha256": hashlib.sha256(f"local-frame-{frame}".encode()).hexdigest(),
            "estimated_usd_equiv": 0.0,
        }

    gateway.register_runner("modal", modal_runner)
    gateway.register_runner("local_cpu", local_runner)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "3d-blender-studio",
                "task_type": "BLENDER_RENDER",
                "lane": "LANE_A",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "estimated_usd_per_shard": 0.05,
                "shards": [{"frame": i, "scene_path": "demo.blend"} for i in range(4)],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "COMPLETED"
    assert peak_in_flight == 2
    assert [m["shard_index"] for m in body["frame_manifest"]] == [0, 1, 2, 3]
    assert body["provider_shard_counts"] == {"modal": 4}
    assert body["total_usd_equiv"] == 0.2


async def test_mid_batch_modal_27_cap_fails_over_with_strictly_one_attempt(tmp_path: Path) -> None:
    db_path = tmp_path / "fanout_cap.db"
    modal_http_calls = 0

    def modal_handler(_: httpx.Request) -> httpx.Response:
        nonlocal modal_http_calls
        modal_http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_modal_secret_store(),
        http_transports={"modal": httpx.MockTransport(modal_handler)},
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)
    _unlock_modal(repo, concurrency_cap=2)

    async def local_ok(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, job_id, attempt_id)
        frame = req.payload["frame"]
        return {
            "provider_id": "local_cpu",
            "frame": frame,
            "sha256": hashlib.sha256(f"local-{frame}".encode()).hexdigest(),
            "estimated_usd_equiv": 0.0,
        }

    gateway.register_runner("local_cpu", local_ok)

    with TestClient(app) as client, client.websocket_connect("/ws/telemetry"):
        inj = client.post(
            "/v1/chaos/inject",
            json={
                "provider_id": "modal",
                "fault_type": "SIMULATE_MODAL_27_CAP",
                "remaining_hits": 1,
                "error_message": "Simulated $27.00 soft cap hit mid-batch",
            },
        )
        assert inj.status_code == 200

        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "3d-blender-studio",
                "task_type": "BLENDER_RENDER",
                "lane": "LANE_A",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "estimated_usd_per_shard": 0.05,
                "shards": [{"frame": i, "scene_path": "demo.blend"} for i in range(4)],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "COMPLETED"
    assert body["failed_shard_count"] == 0
    assert body["provider_shard_counts"] == {"local_cpu": 4}
    assert modal_http_calls == 0

    modal_attempts = sum(
        1
        for shard in body["shards"]
        for att in shard["attempts"]
        if att["provider_id"] == "modal"
    )
    assert modal_attempts == 1

    assert repo.get_breaker("modal").state == BreakerState.SOFT_CAP_LOCKED.value
    assert any(
        ev.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
        for ev in app.state.ws_bus.recent_events
    )


async def test_mid_batch_modal_http_402_fails_over_with_strictly_one_attempt(tmp_path: Path) -> None:
    db_path = tmp_path / "fanout_402.db"
    modal_http_calls = 0

    def modal_402_handler(_: httpx.Request) -> httpx.Response:
        nonlocal modal_http_calls
        modal_http_calls += 1
        return httpx.Response(402, text="Payment Required: credits exhausted")

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_modal_secret_store(),
        http_transports={"modal": httpx.MockTransport(modal_402_handler)},
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)
    _unlock_modal(repo, concurrency_cap=2)

    async def local_ok(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, job_id, attempt_id)
        frame = req.payload["frame"]
        return {
            "provider_id": "local_cpu",
            "frame": frame,
            "sha256": hashlib.sha256(f"local-402-{frame}".encode()).hexdigest(),
            "estimated_usd_equiv": 0.0,
        }

    gateway.register_runner("local_cpu", local_ok)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "3d-blender-studio",
                "task_type": "BLENDER_RENDER",
                "lane": "LANE_A",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "estimated_usd_per_shard": 0.05,
                "shards": [{"frame": i, "scene_path": "demo.blend"} for i in range(4)],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "COMPLETED"
    assert body["failed_shard_count"] == 0
    assert body["provider_shard_counts"] == {"local_cpu": 4}
    assert modal_http_calls == 1

    modal_attempts = sum(
        1
        for shard in body["shards"]
        for att in shard["attempts"]
        if att["provider_id"] == "modal"
    )
    assert modal_attempts == 1
    assert repo.get_breaker("modal").state == BreakerState.EXHAUSTED_STOPPED.value
    assert any(
        ev.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
        for ev in app.state.ws_bus.recent_events
    )


async def test_fanout_enforces_batch_max_budget_usd_equiv_cap(tmp_path: Path) -> None:
    db_path = tmp_path / "fanout_budget.db"
    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=False,
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)
    _unlock_modal(repo, concurrency_cap=2)

    async def modal_paid(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, req, job_id, attempt_id)
        await asyncio.sleep(0.02)
        return {"provider_id": "modal", "estimated_usd_equiv": 0.30, "sha256": "a" * 64}

    async def local_free(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, req, job_id, attempt_id)
        return {"provider_id": "local_cpu", "estimated_usd_equiv": 0.0, "sha256": "b" * 64}

    gateway.register_runner("modal", modal_paid)
    gateway.register_runner("local_cpu", local_free)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "3d-blender-studio",
                "task_type": "BLENDER_RENDER",
                "lane": "LANE_A",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 0.65,
                "estimated_usd_per_shard": 0.30,
                "confirmed": True,
                "shards": [{"frame": i} for i in range(5)],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "COMPLETED"
    assert body["provider_shard_counts"]["modal"] == 2
    assert body["provider_shard_counts"]["local_cpu"] == 3
    assert body["total_usd_equiv"] <= 0.65


def test_hf_zerogpu_fanout_rejected_policy(tmp_path: Path) -> None:
    db_path = tmp_path / "hf_fanout.db"
    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
    )
    with TestClient(app) as client:
        resp = client.post(
            "/v1/fanout",
            json={
                "project_id": "wave-back",
                "task_type": "DEMO_VIEW",
                "lane": "DEMO_ONLY",
                "preferred_provider_id": "hf_zerogpu",
                "shards": [{"prompt": "a"}, {"prompt": "b"}],
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    assert body["status"] == "POLICY_REJECTED"
    assert "HF_ZEROGPU_BATCH_FORBIDDEN" in (body["confirmation_reason"] or "")


def test_end_to_end_kaggle_commercial_and_tunnel_rejections(tmp_path: Path) -> None:
    db_path = tmp_path / "kaggle_e2e_blocks.db"
    cli_calls = 0

    async def fake_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        nonlocal cli_calls
        _ = (cmd, cwd)
        cli_calls += 1
        return 0, "ok", ""

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        kaggle_cli_runner=fake_cli,
    )
    repo: StudioRepository = app.state.repo

    with TestClient(app) as client:
        # Commercial Kaggle rejection
        r_comm = client.post(
            "/v1/jobs",
            json={
                "project_id": "3d-blender-studio",
                "lane": "LANE_B",
                "task_type": "BLENDER_RENDER",
                "commercial_flag": True,
                "required_provider_id": "kaggle",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"scene_path": "s.blend"},
            },
        )
        assert r_comm.status_code == 200
        j_comm = r_comm.json()
        assert j_comm["status"] == "POLICY_REJECTED"
        assert "COMMERCIAL_POLICY_BLOCKED" in (j_comm["error_message"] or "")

        # Tunnel rejection: bore local 8000
        r_bore = client.post(
            "/v1/jobs",
            json={
                "project_id": "3d-blender-studio",
                "lane": "LANE_B",
                "task_type": "BLENDER_RENDER",
                "required_provider_id": "kaggle",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"cmd": "bore local 8000"},
            },
        )
        assert r_bore.status_code == 200
        j_bore = r_bore.json()
        assert j_bore["status"] == "POLICY_REJECTED"
        assert "TUNNEL_BANNED" in (j_bore["error_message"] or "")

        # Tunnel rejection: ssh -R
        r_ssh = client.post(
            "/v1/jobs",
            json={
                "project_id": "3d-blender-studio",
                "lane": "LANE_B",
                "task_type": "TRAIN_JOB",
                "required_provider_id": "colab",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"extra_code": "ssh -R 8080:localhost:8000 user@example.com"},
            },
        )
        assert r_ssh.status_code == 200
        j_ssh = r_ssh.json()
        assert j_ssh["status"] == "POLICY_REJECTED"
        assert "TUNNEL_BANNED" in (j_ssh["error_message"] or "")

    assert cli_calls == 0
    audits = repo.list_audit_logs()
    actions = [a["action"] for a in audits]
    assert "JOB_POLICY_REJECTED" in actions
    assert "TUNNEL_BANNED_REJECTED" in actions


async def test_kaggle_queued_watchdog_fails_over_cleanly_to_local_cpu(tmp_path: Path) -> None:
    db_path = tmp_path / "kaggle_wd_failover.db"

    async def stuck_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        _ = cwd
        if cmd[1:3] == ["kernels", "push"]:
            return 0, "pushed", ""
        if cmd[1:3] == ["kernels", "status"]:
            return 0, "status: QUEUED", ""
        return 1, "", "unexpected"

    app = create_app(
        db_path=db_path,
        settings=_make_settings(
            tmp_path,
            db_path,
            kaggle_watchdog_seconds=0.05,
            kaggle_poll_interval_seconds=0.01,
        ),
        register_adapters=True,
        kaggle_cli_runner=stuck_cli,
    )
    repo: StudioRepository = app.state.repo
    gateway = app.state.router
    repo.update_provider_settings("colab", enabled=False)

    async def local_fallback(provider: Any, req: Any, job_id: str, attempt_id: str) -> dict[str, Any]:
        _ = (provider, req, job_id, attempt_id)
        return {
            "provider_id": "local_cpu",
            "mode": "LOCAL_CPU_FALLBACK",
            "estimated_usd_equiv": 0.0,
        }

    gateway.register_runner("local_cpu", local_fallback)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            json={
                "project_id": "3d-blender-studio",
                "lane": "LANE_B",
                "task_type": "BLENDER_RENDER",
                "preferred_provider_id": "kaggle",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"scene_path": "scene.blend", "session_hours": 1.0},
            },
        )
        assert resp.status_code == 200
        job = resp.json()

    assert job["status"] == "COMPLETED"
    assert job["selected_provider_id"] == "local_cpu"
    assert job["failover_chain"][0] == "kaggle"
    assert job["failover_chain"][-1] == "local_cpu"

    breaker_view = repo.get_breaker("kaggle")
    assert breaker_view.state == BreakerState.DEGRADED_SLOW.value
    assert breaker_view.last_error_code == "KAGGLE_QUEUE_WATCHDOG_TIMEOUT"

    alerts = [a for a in repo.list_alerts() if a.provider_id == "kaggle"]
    assert any(a.severity == "WARNING" and a.category == "QUEUE_WATCHDOG" for a in alerts)
