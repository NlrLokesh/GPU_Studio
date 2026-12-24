"""Gate 5 MCP handshake, tool safety, redaction, and Streamable HTTP tests."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
MCP_SCRIPT = REPO_ROOT / "mcp_server" / "studio_gpu_mcp.py"

for _path in (str(REPO_ROOT), str(BACKEND_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.config import Settings
from app.core.secrets import SecretStore
from app.db.repositories import StudioRepository
from app.main import create_app

from mcp_server.studio_gpu_mcp import (
    EXPECTED_TOOLS,
    McpProtocolHandler,
    StudioGatewayClient,
    create_http_mcp_app,
    validate_loopback_host,
)


def _find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def _run_ephemeral_studio_server(
    tmp_path: Path,
) -> Iterator[tuple[str, StudioRepository, str, str]]:
    """Launch a real ephemeral loopback uvicorn FastAPI server in a daemon thread."""
    port = _find_free_loopback_port()
    db_path = tmp_path / "mcp_studio.db"
    vault_dir = tmp_path / "vault"
    settings = Settings(
        studio_host="127.0.0.1",
        studio_port=port,
        studio_db_path=str(db_path),
        studio_vault_dir=str(vault_dir),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        _env_file=None,
    )
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=True,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
    )

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/v1/health", timeout=1.0)
            if resp.status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=5.0)
        raise RuntimeError(f"Ephemeral FastAPI server failed to start on {base_url}")

    # Create a real gstudio_... project API key through the live HTTP endpoint.
    key_resp = httpx.post(
        f"{base_url}/v1/projects/telugu-voice-studio/keys",
        json={"label": "mcp-e2e-key", "scopes": ["jobs:write", "cluster:read"]},
        timeout=5.0,
    )
    assert key_resp.status_code == 201, key_resp.text
    key_data = key_resp.json()
    raw_api_key = str(key_data["raw_api_key"])
    key_id = str(key_data["key_id"])
    assert raw_api_key.startswith("gstudio_")

    try:
        yield base_url, app.state.repo, raw_api_key, key_id
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


class _StdioMcpClient:
    """Interactive line-by-line JSON-RPC 2.0 driver over real subprocess stdio pipes."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self.raw_stdout_lines: list[str] = []
        self._next_id = 1

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        frame = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(frame) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        req_id = self._next_id
        self._next_id += 1
        frame = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(frame) + "\n")
        self.proc.stdin.flush()

        line = self.proc.stdout.readline()
        assert line, "MCP server stdout closed unexpectedly before returning response"
        self.raw_stdout_lines.append(line)

        # Strictly verify ZERO stdout pollution: every line must parse as a JSON-RPC 2.0 object.
        parsed = json.loads(line)
        assert isinstance(parsed, dict), f"Non-dict JSON on stdout: {line!r}"
        assert parsed.get("jsonrpc") == "2.0", f"Non-JSON-RPC line on stdout: {line!r}"
        assert parsed.get("id") == req_id, f"Mismatched JSON-RPC id: {parsed!r}"
        return parsed

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[dict[str, Any], bool]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        assert "error" not in resp, f"JSON-RPC protocol error calling {name}: {resp}"
        result = resp["result"]
        structured = result["structuredContent"]
        is_error = bool(result["isError"])
        # Verify text content also encodes valid JSON matching structuredContent.
        text_content = json.loads(result["content"][0]["text"])
        assert text_content == structured
        return structured, is_error

    def close_and_verify_clean_stdout(self) -> None:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.close()
        trailing = self.proc.stdout.read()
        stderr_out = self.proc.stderr.read() if self.proc.stderr is not None else ""
        rc = self.proc.wait(timeout=10.0)
        assert rc == 0, f"MCP subprocess exited with code {rc}; stderr={stderr_out!r}"
        for extra_line in trailing.splitlines():
            if extra_line.strip():
                parsed = json.loads(extra_line)
                assert isinstance(parsed, dict) and parsed.get("jsonrpc") == "2.0", (
                    f"Stdout pollution detected on exit: {extra_line!r}"
                )
        assert len(self.raw_stdout_lines) > 0


def test_live_stdio_mcp_handshake_and_all_six_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STUDIO_DISABLE_OS_TOAST", "1")

    with _run_ephemeral_studio_server(tmp_path) as (base_url, repo, raw_api_key, key_id):
        env = dict(os.environ)
        env["GPU_STUDIO_URL"] = base_url
        env["GPU_STUDIO_API_KEY"] = raw_api_key
        env["STUDIO_DISABLE_OS_TOAST"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        proc = subprocess.Popen(
            [sys.executable, str(MCP_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            cwd=str(REPO_ROOT),
            env=env,
            shell=False,
        )
        mcp = _StdioMcpClient(proc)

        try:
            # 1 & 2. initialize + notifications/initialized + ping
            init_resp = mcp.request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-mcp-handshake", "version": "1.0.0"},
                },
            )
            assert init_resp["result"]["protocolVersion"] == "2024-11-05"
            assert init_resp["result"]["serverInfo"]["name"] == "virtual-gpu-studio"

            mcp.send_notification("notifications/initialized", {})
            ping_resp = mcp.request("ping", {})
            assert ping_resp["result"] == {}

            # 3. tools/list -> EXACTLY the 6 required tools (zero brain/chat/coding tools)
            list_resp = mcp.request("tools/list", {})
            tools = list_resp["result"]["tools"]
            tool_names = [t["name"] for t in tools]
            assert len(tool_names) == 6
            assert set(tool_names) == set(EXPECTED_TOOLS)
            assert tool_names == list(EXPECTED_TOOLS)

            # 4. gpu_get_cluster_status -> provenance badges, strict_no_card_mode, last_used_at
            keys_before = repo.list_project_keys("telugu-voice-studio")
            key_before = next(k for k in keys_before if k.key_id == key_id)
            assert key_before.last_used_at is None

            status_data, status_err = mcp.call_tool("gpu_get_cluster_status", {})
            assert status_err is False
            assert status_data["status"] == "ok"
            assert status_data["strict_no_card_mode"] is True
            assert status_data["global_kill_switch"] is False
            assert len(status_data["providers"]) >= 5
            badges = {p["data_source_badge"] for p in status_data["providers"]}
            assert badges.issubset({"LOCAL_ESTIMATE", "OPERATOR_VERIFIED", "LIVE_PROVIDER_API"})
            assert "LOCAL_ESTIMATE" in badges or "LIVE_PROVIDER_API" in badges

            keys_after = repo.list_project_keys("telugu-voice-studio")
            key_after = next(k for k in keys_after if k.key_id == key_id)
            assert key_after.last_used_at is not None

            # 5. gpu_run_inference -> PRIVATE_SENSITIVE TTS_INFER completes cleanly on local_cpu ($0)
            tts_data, tts_err = mcp.call_tool(
                "gpu_run_inference",
                {
                    "project_id": "telugu-voice-studio",
                    "task_type": "TTS_INFER",
                    "payload": {"text": "నమస్కారం స్టూడియో", "voice": "te-IN-private"},
                    "privacy_level": "PRIVATE_SENSITIVE",
                },
            )
            assert tts_err is False
            assert tts_data["status"] == "COMPLETED"
            assert tts_data["selected_provider_id"] == "local_cpu"
            assert "gemini_free" not in tts_data["failover_chain"]
            assert float(tts_data["result"]["estimated_usd_equiv"]) == 0.0

            # 6a. gpu_fanout_batch preview gate: 11 shards (confirmed=False) -> PREVIEW_REQUIRED
            preview_shards_data, preview_shards_err = mcp.call_tool(
                "gpu_fanout_batch",
                {
                    "project_id": "3d-blender-studio",
                    "task_type": "BLENDER_RENDER",
                    "shards": [{"frame": i, "blender_version": "5.3.0"} for i in range(1, 12)],
                    "confirmed": False,
                },
            )
            assert preview_shards_err is False
            assert preview_shards_data["status"] == "PREVIEW_REQUIRED"
            assert preview_shards_data["requires_confirmation"] is True
            assert preview_shards_data["shards"] == []

            # 6b. gpu_fanout_batch preview gate: $0.40 x 3 ($1.20 > $1.00, confirmed=False) -> PREVIEW_REQUIRED
            preview_cost_data, preview_cost_err = mcp.call_tool(
                "gpu_fanout_batch",
                {
                    "project_id": "3d-blender-studio",
                    "task_type": "BLENDER_RENDER",
                    "shards": [{"frame": i, "blender_version": "5.3.0"} for i in range(1, 4)],
                    "estimated_usd_per_shard": 0.40,
                    "confirmed": False,
                },
            )
            assert preview_cost_err is False
            assert preview_cost_data["status"] == "PREVIEW_REQUIRED"
            assert preview_cost_data["requires_confirmation"] is True
            assert preview_cost_data["estimated_usd_equiv"] == pytest.approx(1.20)
            assert preview_cost_data["shards"] == []

            # 6c. gpu_fanout_batch confirmed=True with 3 Blender 5.3.0 shards -> ordered frame_manifest
            fanout_data, fanout_err = mcp.call_tool(
                "gpu_fanout_batch",
                {
                    "project_id": "3d-blender-studio",
                    "task_type": "BLENDER_RENDER",
                    "shards": [{"frame": i, "blender_version": "5.3.0"} for i in range(1, 4)],
                    "confirmed": True,
                },
            )
            assert fanout_err is False
            assert fanout_data["status"] == "COMPLETED"
            assert fanout_data["shard_count"] == 3
            assert "PARALLEL_FANOUT" in fanout_data["speed_label"]
            manifest = fanout_data["frame_manifest"]
            assert [entry["frame"] for entry in manifest] == [1, 2, 3]
            assert [entry["shard_index"] for entry in manifest] == [0, 1, 2]
            assert all(entry["status"] == "COMPLETED" for entry in manifest)

            # 7a. gpu_submit_training rejects commercial Kaggle job -> COMMERCIAL_POLICY_BLOCKED
            comm_data, comm_err = mcp.call_tool(
                "gpu_submit_training",
                {
                    "project_id": "3d-blender-studio",
                    "target": "kaggle",
                    "commercial_flag": True,
                    "payload": {"script": "print('train')"},
                },
            )
            assert comm_err is True
            assert comm_data["status"] == "POLICY_REJECTED"
            assert "COMMERCIAL_POLICY_BLOCKED" in (comm_data.get("error_message") or "")

            # 7b. gpu_submit_training rejects tunnel-containing payloads -> TUNNEL_BANNED
            for bad_cmd in (
                "ngrok http 8000",
                "bore local 8000",
                "ssh -R 8080:localhost:8000 host",
            ):
                tunnel_data, tunnel_err = mcp.call_tool(
                    "gpu_submit_training",
                    {
                        "project_id": "3d-blender-studio",
                        "target": "kaggle",
                        "commercial_flag": False,
                        "payload": {"script": bad_cmd},
                    },
                )
                assert tunnel_err is True
                assert tunnel_data["status"] == "POLICY_REJECTED"
                assert tunnel_data.get("error_code") == "TUNNEL_BANNED"
                assert "TUNNEL_BANNED" in (tunnel_data.get("error_message") or "")

            # 8. gpu_poll_job recursively redacts sensitive keys across payload, result, error_message
            secret_job = repo.create_job(
                project_id="telugu-voice-studio",
                lane="LANE_A",
                execution_mode="SINGLE_FASTEST",
                task_type="LLM_FAST",
                vram_min_gb=0.0,
                privacy_level="PRIVATE_SENSITIVE",
                commercial_flag=False,
                max_budget_usd_equiv=0.0,
                fallback_policy="FAILOVER_TO_LOCAL",
                status="FAILED",
                payload={
                    "prompt": "redact me",
                    "api_key": "raw_api_key_val_111",
                    "nested": {
                        "token": "raw_token_val_222",
                        "secret": "raw_secret_val_333",
                        "password": "raw_password_val_444",
                        "authorization": "Bearer raw_auth_val_555",
                        "access_key": "raw_access_val_666",
                        "x-api-key": "raw_hyphen_key_777",
                    },
                },
                error_message=(
                    "Upstream failed: Authorization: Bearer leaked_bearer_888 "
                    "api_key=leaked_inline_999 token=gstudio_leaked_token_abc12345"
                ),
            )
            repo.update_job(
                secret_job.job_id,
                result={
                    "output": "ok",
                    "artifact_url": "https://127.0.0.1:8787/v1/vault/obj/signed",
                    "credentials": {"token": "result_cred_token_999"},
                    "metadata": {
                        "secret": "result_secret_000",
                        "access_key": "result_access_001",
                    },
                },
                update_result=True,
            )

            polled, poll_err = mcp.call_tool("gpu_poll_job", {"job_id": secret_job.job_id})
            assert poll_err is False
            assert polled["job_id"] == secret_job.job_id
            assert polled["payload"]["api_key"] == "[REDACTED]"
            assert polled["payload"]["nested"]["token"] == "[REDACTED]"
            assert polled["payload"]["nested"]["secret"] == "[REDACTED]"
            assert polled["payload"]["nested"]["password"] == "[REDACTED]"
            assert polled["payload"]["nested"]["authorization"] == "[REDACTED]"
            assert polled["payload"]["nested"]["access_key"] == "[REDACTED]"
            assert polled["payload"]["nested"]["x-api-key"] == "[REDACTED]"
            assert polled["result"]["credentials"] == "[REDACTED]"
            assert polled["result"]["metadata"]["secret"] == "[REDACTED]"
            assert polled["result"]["metadata"]["access_key"] == "[REDACTED]"
            assert polled["artifact_urls"] == ["https://127.0.0.1:8787/v1/vault/obj/signed"]

            serialized_polled = json.dumps(polled)
            for forbidden in (
                "raw_api_key_val_111",
                "raw_token_val_222",
                "raw_secret_val_333",
                "raw_password_val_444",
                "raw_auth_val_555",
                "raw_access_val_666",
                "raw_hyphen_key_777",
                "leaked_bearer_888",
                "leaked_inline_999",
                "gstudio_leaked_token_abc12345",
                "result_cred_token_999",
                "result_secret_000",
                "result_access_001",
            ):
                assert forbidden not in serialized_polled, f"Unredacted secret leaked: {forbidden}"

            # 9a. gpu_emergency_stop (scope="provider") -> trips single provider to MANUAL_RESET_REQUIRED
            trip_data, trip_err = mcp.call_tool(
                "gpu_emergency_stop",
                {
                    "scope": "provider",
                    "provider_id": "groq_free",
                    "reason": "Operator emergency halt on Groq",
                },
            )
            assert trip_err is False
            assert trip_data["scope"] == "provider"
            assert trip_data["breaker"]["state"] == "MANUAL_RESET_REQUIRED"
            assert repo.get_breaker("groq_free").state == "MANUAL_RESET_REQUIRED"

            # 9b. gpu_emergency_stop (scope="global") -> engages global kill switch
            ks_data, ks_err = mcp.call_tool(
                "gpu_emergency_stop",
                {
                    "scope": "global",
                    "engaged": True,
                    "reason": "MCP global kill switch test",
                },
            )
            assert ks_err is False
            assert ks_data["scope"] == "global"
            assert ks_data["studio_settings"]["global_kill_switch"] is True

            blocked_data, blocked_err = mcp.call_tool(
                "gpu_run_inference",
                {
                    "project_id": "telugu-voice-studio",
                    "task_type": "LLM_FAST",
                    "payload": {"prompt": "should be blocked"},
                    "fallback_policy": "FAILOVER_CLOUD_ONLY",
                },
            )
            assert blocked_err is True
            assert blocked_data["status"] == "BLOCKED_KILL_SWITCH"

            # Release kill switch cleanly
            release_data, release_err = mcp.call_tool(
                "gpu_emergency_stop",
                {"scope": "global", "engaged": False, "reason": "Test complete"},
            )
            assert release_err is False
            assert release_data["studio_settings"]["global_kill_switch"] is False
        finally:
            mcp.close_and_verify_clean_stdout()


def test_streamable_http_mcp_loopback_and_bearer_auth() -> None:
    # validate_loopback_host rejects non-loopback hosts
    for forbidden_host in ("0.0.0.0", "192.168.1.5", "10.0.0.1", "example.com"):
        with pytest.raises(ValueError, match="NON_LOOPBACK_FORBIDDEN"):
            validate_loopback_host(forbidden_host)

    # validate_loopback_host accepts loopback hosts
    assert validate_loopback_host("127.0.0.1") == "127.0.0.1"
    assert validate_loopback_host("localhost") == "localhost"
    assert validate_loopback_host("::1") == "::1"

    handler = McpProtocolHandler(gateway=StudioGatewayClient(base_url="http://127.0.0.1:8787"))

    # Empty or whitespace token is refused
    with pytest.raises(ValueError, match="MCP_HTTP_TOKEN_REQUIRED"):
        create_http_mcp_app(handler, bearer_token="")
    with pytest.raises(ValueError, match="MCP_HTTP_TOKEN_REQUIRED"):
        create_http_mcp_app(handler, bearer_token="   ")

    http_app = create_http_mcp_app(handler, bearer_token="super_secure_mcp_token_42")
    with TestClient(http_app) as client:
        # Missing Bearer token -> 401
        resp_missing = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert resp_missing.status_code == 401

        # Wrong Bearer token -> 401
        resp_wrong = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wrong_token"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert resp_wrong.status_code == 401

        # Valid Bearer token -> 200 with exact 6 tools
        resp_ok = client.post(
            "/mcp",
            headers={"Authorization": "Bearer super_secure_mcp_token_42"},
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}},
        )
        assert resp_ok.status_code == 200
        body = resp_ok.json()
        assert body["jsonrpc"] == "2.0"
        assert body["id"] == 7
        tool_names = [t["name"] for t in body["result"]["tools"]]
        assert tool_names == list(EXPECTED_TOOLS)
