"""Gate 6 Live Loopback E2E tests: uvicorn HTTP, strict CORS, WebSockets, Chaos, MCP & dist."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
import websockets

from app.config import Settings
from app.main import create_app

EXPECTED_MCP_TOOLS = {
    "gpu_get_cluster_status",
    "gpu_run_inference",
    "gpu_fanout_batch",
    "gpu_submit_training",
    "gpu_poll_job",
    "gpu_emergency_stop",
}


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _LiveUvicornServer:
    """Runs a real isolated FastAPI control-plane instance over TCP loopback."""

    def __init__(self, tmp_path: Path) -> None:
        self.port = _find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.ws_url = f"ws://127.0.0.1:{self.port}/ws/telemetry"
        self.db_path = tmp_path / "e2e.db"
        self.vault_dir = tmp_path / "vault"

        settings = Settings(
            studio_host="127.0.0.1",
            studio_port=self.port,
            studio_db_path=str(self.db_path),
            studio_vault_dir=str(self.vault_dir),
            studio_disable_os_toast=True,
            studio_require_api_key=False,
            strict_no_card_mode=True,
            global_kill_switch=False,
            windows_toast_enabled=True,
            active_artifact_backend="local_cas",
            _env_file=None,
        )
        self.app = create_app(
            db_path=self.db_path,
            settings=settings,
            register_adapters=True,
            vault_dir=self.vault_dir,
        )
        config = uvicorn.Config(
            app=self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.run(self._server.serve())

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(f"{self.base_url}/v1/health", timeout=0.5)
                if resp.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.05)
        raise RuntimeError(f"Live uvicorn server failed to start on {self.base_url}")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)


@pytest.fixture()
def live_server(tmp_path: Path) -> Iterator[_LiveUvicornServer]:
    srv = _LiveUvicornServer(tmp_path)
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


async def _wait_for_ws_events(
    events: list[dict[str, Any]],
    required_types: set[str],
    *,
    timeout: float = 5.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        seen = {str(e.get("event_type")) for e in events}
        if required_types.issubset(seen):
            return
        await asyncio.sleep(0.05)
    seen = {str(e.get("event_type")) for e in events}
    missing = required_types - seen
    raise AssertionError(f"Timed out waiting for WS events {missing}. Received: {seen}")


def test_strict_cors_headers_on_live_loopback(live_server: _LiveUvicornServer) -> None:
    """Allowed localhost/127.0.0.1 Vite origins reflect exact ACAO; evil origins get none."""
    with httpx.Client(base_url=live_server.base_url, timeout=5.0) as client:
        for allowed_origin in ("http://127.0.0.1:5173", "http://localhost:5173"):
            get_resp = client.get("/v1/health", headers={"Origin": allowed_origin})
            assert get_resp.status_code == 200
            assert get_resp.headers.get("access-control-allow-origin") == allowed_origin
            assert get_resp.headers.get("access-control-allow-origin") != "*"

            preflight = client.options(
                "/v1/jobs",
                headers={
                    "Origin": allowed_origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type, X-API-Key",
                },
            )
            assert preflight.status_code == 200
            assert preflight.headers.get("access-control-allow-origin") == allowed_origin

        evil_get = client.get("/v1/health", headers={"Origin": "https://evil.example"})
        assert evil_get.status_code == 200
        assert "access-control-allow-origin" not in evil_get.headers

        evil_preflight = client.options(
            "/v1/jobs",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in evil_preflight.headers


async def test_live_e2e_ws_telemetry_recalibrate_chaos_alerts_and_kill_switch(
    live_server: _LiveUvicornServer,
) -> None:
    """Live loopback E2E: WS events, recalibrate, HTTP 402 failover, alerts & kill switch."""
    received_events: list[dict[str, Any]] = []

    async with (
        websockets.connect(live_server.ws_url) as ws,
        httpx.AsyncClient(base_url=live_server.base_url, timeout=15.0) as client,
    ):
        async def _reader() -> None:
            try:
                async for raw in ws:
                    received_events.append(json.loads(raw))
            except websockets.ConnectionClosed:
                return

        reader_task = asyncio.create_task(_reader())
        try:
            # 1) Live Recalibrate -> OPERATOR_VERIFIED + operator_verified_at + audit log + WS QUOTA_UPDATED
            recal_resp = await client.post(
                "/v1/providers/workers_ai/recalibrate",
                json={
                    "quota_id": "workers_ai_neurons",
                    "observed_used": 1850.0,
                    "notes": "Live E2E portal verification",
                    "actor": "founder",
                },
            )
            assert recal_resp.status_code == 200
            recal_data = recal_resp.json()
            assert recal_data["quota"]["provenance_badge"] == "OPERATOR_VERIFIED"
            assert recal_data["quota"]["operator_verified_at"] is not None
            assert recal_data["quota"]["effective_used"] == pytest.approx(1850.0)

            await _wait_for_ws_events(received_events, {"QUOTA_UPDATED"})

            audit_resp = await client.get("/v1/audit-logs?limit=50")
            assert audit_resp.status_code == 200
            audit_actions = [row["action"] for row in audit_resp.json()]
            assert "QUOTA_RECALIBRATED" in audit_actions

            # 2) Live Chaos HTTP 402 on workers_ai -> EXHAUSTED_STOPPED + 0 retries + local_cpu failover
            inject_resp = await client.post(
                "/v1/chaos/inject",
                json={
                    "provider_id": "workers_ai",
                    "fault_type": "SIMULATE_HTTP_402",
                    "remaining_hits": 1,
                    "error_message": "Live E2E HTTP 402 Payment Required",
                },
            )
            assert inject_resp.status_code == 200

            job_resp = await client.post(
                "/v1/jobs",
                json={
                    "project_id": "telugu-voice-studio",
                    "lane": "LANE_A",
                    "task_type": "TTS_INFER",
                    "privacy_level": "PUBLIC",
                    "commercial_flag": False,
                    "fallback_policy": "FAILOVER_TO_LOCAL",
                    "preferred_provider_id": "workers_ai",
                    "payload": {"text": "Live E2E HTTP 402 zero-retry failover test"},
                },
            )
            assert job_resp.status_code == 200
            job_data = job_resp.json()
            assert job_data["status"] == "COMPLETED"
            assert job_data["selected_provider_id"] == "local_cpu"
            assert job_data["failover_chain"] == ["workers_ai", "local_cpu"]

            workers_attempts = [
                a for a in job_data["attempts"] if a["provider_id"] == "workers_ai"
            ]
            assert len(workers_attempts) == 1
            assert workers_attempts[0]["http_status"] == 402

            # Verify workers_ai breaker state is EXHAUSTED_STOPPED
            providers_resp = await client.get("/v1/providers")
            assert providers_resp.status_code == 200
            workers_view = next(
                p for p in providers_resp.json() if p["provider_id"] == "workers_ai"
            )
            assert workers_view["breaker"]["state"] == "EXHAUSTED_STOPPED"

            # Verify job appears in GET /v1/jobs
            jobs_list_resp = await client.get("/v1/jobs?limit=20")
            assert jobs_list_resp.status_code == 200
            assert any(j["job_id"] == job_data["job_id"] for j in jobs_list_resp.json())

            await _wait_for_ws_events(
                received_events,
                {"PROVIDER_STATE_CHANGED", "ALERT_FIRED", "FAILOVER_TRIGGERED"},
            )

            # 3) Live Test Notification + WS ALERT_FIRED + Ack
            before_alert_count = sum(
                1 for e in received_events if e.get("event_type") == "ALERT_FIRED"
            )
            test_alert_resp = await client.post(
                "/v1/alerts/test",
                json={
                    "title": "Live E2E Test Alert",
                    "message": "Testing live alert persistence and WebSocket fanout.",
                    "severity": "INFO",
                },
            )
            assert test_alert_resp.status_code == 200
            created_alert = test_alert_resp.json()
            assert created_alert["acknowledged"] is False
            alert_id = created_alert["alert_id"]

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                now_count = sum(
                    1 for e in received_events if e.get("event_type") == "ALERT_FIRED"
                )
                if now_count > before_alert_count:
                    break
                await asyncio.sleep(0.05)
            assert (
                sum(1 for e in received_events if e.get("event_type") == "ALERT_FIRED")
                > before_alert_count
            )

            ack_resp = await client.post(f"/v1/alerts/{alert_id}/ack")
            assert ack_resp.status_code == 200
            assert ack_resp.json()["acknowledged"] is True

            # 4) Live Kill Switch engage & release -> WS KILL_SWITCH_CHANGED
            ks_engage = await client.post(
                "/v1/settings/kill-switch",
                json={"engaged": True, "reason": "Live E2E freeze test", "actor": "founder"},
            )
            assert ks_engage.status_code == 200
            assert ks_engage.json()["global_kill_switch"] is True

            await _wait_for_ws_events(received_events, {"KILL_SWITCH_CHANGED"})

            ks_release = await client.post(
                "/v1/settings/kill-switch",
                json={"engaged": False, "reason": "Live E2E release test", "actor": "founder"},
            )
            assert ks_release.status_code == 200
            assert ks_release.json()["global_kill_switch"] is False

            # Final verification that all 5 core telemetry event types arrived live over WS
            all_seen = {str(e.get("event_type")) for e in received_events}
            assert {
                "QUOTA_UPDATED",
                "PROVIDER_STATE_CHANGED",
                "FAILOVER_TRIGGERED",
                "ALERT_FIRED",
                "KILL_SWITCH_CHANGED",
            }.issubset(all_seen)
        finally:
            await ws.close()
            reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader_task


def test_live_mcp_self_test_over_loopback(live_server: _LiveUvicornServer) -> None:
    """POST /v1/mcp/self-test spawns real studio_gpu_mcp.py stdio process and calls live gateway."""
    with httpx.Client(base_url=live_server.base_url, timeout=30.0) as client:
        cfg_resp = client.get("/v1/mcp/config")
        assert cfg_resp.status_code == 200
        cfg_data = cfg_resp.json()
        assert cfg_data["script_exists"] is True
        env_block = cfg_data["mcp_config"]["mcpServers"]["virtual-gpu-studio"]["env"]
        assert env_block["GPU_STUDIO_API_KEY"] == "${GPU_STUDIO_API_KEY}"

        self_test_resp = client.post(
            "/v1/mcp/self-test",
            json={
                "timeout_seconds": 20.0,
                "gateway_url": live_server.base_url,
                "check_live_status": True,
            },
        )
        assert self_test_resp.status_code == 200
        data = self_test_resp.json()
        assert data["ok"] is True, f"MCP self-test failed: {data}"
        assert data["stdout_clean"] is True
        assert data["exact_tool_match"] is True
        assert data["live_status_ok"] is True
        assert set(data["tools"]) == EXPECTED_MCP_TOOLS
        assert data["latency_ms"] > 0


def test_built_frontend_dist_index_html_exists() -> None:
    """Verifies Vite production bundle exists cleanly in frontend/dist/index.html."""
    repo_root = Path(__file__).resolve().parents[3]
    dist_index = repo_root / "frontend" / "dist" / "index.html"
    assert dist_index.is_file(), f"Missing built frontend bundle: {dist_index}"
    html = dist_index.read_text(encoding="utf-8")
    assert '<div id="root"></div>' in html
    assert "assets/" in html
