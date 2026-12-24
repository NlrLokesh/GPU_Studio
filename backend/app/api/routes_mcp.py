"""Antigravity MCP connector configuration, 1-click install/uninstall, pause, and self-test routes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets as py_secrets
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.contracts import (
    McpInstallRequest,
    McpToggleRequest,
    McpUninstallRequest,
    TelemetryEventType,
)

router = APIRouter(prefix="/v1/mcp", tags=["mcp"])

MCP_SERVER_NAME = "virtual-gpu-studio"

EXPECTED_MCP_TOOLS: tuple[str, ...] = (
    "gpu_get_cluster_status",
    "gpu_run_inference",
    "gpu_fanout_batch",
    "gpu_submit_training",
    "gpu_poll_job",
    "gpu_emergency_stop",
)


class McpSelfTestRequest(BaseModel):
    timeout_seconds: float = Field(default=15.0, gt=0.5, le=60.0)
    gateway_url: str | None = None
    check_live_status: bool = False


def _resolve_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _resolve_python_executable(repo_root: Path) -> str:
    venv_py = repo_root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file():
        return str(venv_py)
    venv_posix = repo_root / ".venv" / "bin" / "python"
    if venv_posix.is_file():
        return str(venv_posix)
    return sys.executable


def _resolve_mcp_script(repo_root: Path) -> Path:
    return repo_root / "mcp_server" / "studio_gpu_mcp.py"


def resolve_antigravity_config_path(
    *,
    settings: Any = None,
    config_path: str | Path | None = None,
) -> Path:
    """Resolve Antigravity's global mcp_config.json without hardcoding personal usernames."""
    if config_path is not None and str(config_path).strip():
        return Path(config_path)
    if settings is not None and getattr(settings, "antigravity_mcp_config_path", ""):
        return Path(str(settings.antigravity_mcp_config_path))
    return Path.home() / ".gemini" / "config" / "mcp_config.json"


def _build_mcp_server_entry(settings: Any) -> dict[str, Any]:
    repo_root = _resolve_repo_root()
    python_exe = _resolve_python_executable(repo_root)
    mcp_script = _resolve_mcp_script(repo_root)
    gateway_url = f"http://{settings.studio_host}:{settings.studio_port}"
    return {
        "command": python_exe,
        "args": [str(mcp_script)],
        "env": {
            "GPU_STUDIO_URL": gateway_url,
            "GPU_STUDIO_API_KEY": "${GPU_STUDIO_API_KEY}",
        },
    }


def read_antigravity_config_status(
    *,
    settings: Any = None,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    cfg_path = resolve_antigravity_config_path(settings=settings, config_path=config_path)
    installed = False
    other_servers: list[str] = []
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                servers = raw.get("mcpServers")
                if isinstance(servers, dict):
                    installed = MCP_SERVER_NAME in servers
                    other_servers = [str(k) for k in servers if k != MCP_SERVER_NAME]
        except (OSError, json.JSONDecodeError):
            installed = False
    return {
        "installed_in_antigravity": installed,
        "config_path": str(cfg_path),
        "other_servers_count": len(other_servers),
    }


@router.get("/config")
def get_mcp_config(request: Request) -> dict[str, Any]:
    """Return copy-paste Antigravity mcp_config.json with zero real secrets."""
    settings = request.app.state.settings
    repo_root = _resolve_repo_root()
    python_exe = _resolve_python_executable(repo_root)
    mcp_script = _resolve_mcp_script(repo_root)
    gateway_url = f"http://{settings.studio_host}:{settings.studio_port}"

    mcp_config = {
        "mcpServers": {
            MCP_SERVER_NAME: _build_mcp_server_entry(settings),
        }
    }
    return {
        "server_name": MCP_SERVER_NAME,
        "transport": "stdio",
        "python_executable": python_exe,
        "script_path": str(mcp_script),
        "script_exists": mcp_script.is_file(),
        "gateway_url": gateway_url,
        "expected_tools": list(EXPECTED_MCP_TOOLS),
        "mcp_config": mcp_config,
    }


@router.get("/status")
def get_mcp_status(request: Request) -> dict[str, Any]:
    """Report Antigravity mcp_config.json installation status and instant pause flag."""
    repo = request.app.state.repo
    settings = request.app.state.settings
    studio_settings = repo.get_studio_settings()
    override_path = getattr(request.app.state, "antigravity_mcp_config_path", None)
    cfg_status = read_antigravity_config_status(settings=settings, config_path=override_path)

    return {
        "installed_in_antigravity": cfg_status["installed_in_antigravity"],
        "bridge_paused": not studio_settings.mcp_bridge_enabled,
        "mcp_bridge_enabled": studio_settings.mcp_bridge_enabled,
        "config_path": cfg_status["config_path"],
        "other_servers_count": cfg_status["other_servers_count"],
        "server_name": MCP_SERVER_NAME,
        "last_mcp_activity_at": studio_settings.last_mcp_activity_at,
    }


@router.post("/toggle")
async def toggle_mcp_bridge(body: McpToggleRequest, request: Request) -> dict[str, Any]:
    """Instantly pause or resume the Antigravity MCP bridge without restarting Antigravity."""
    repo = request.app.state.repo
    ws_bus = request.app.state.ws_bus
    updated = repo.update_studio_settings(mcp_bridge_enabled=body.enabled)
    repo.log_audit(
        actor=body.actor,
        action="MCP_BRIDGE_RESUMED" if body.enabled else "MCP_BRIDGE_PAUSED",
        target_type="mcp_bridge",
        target_id=MCP_SERVER_NAME,
        detail={"mcp_bridge_enabled": body.enabled},
    )
    await ws_bus.emit(
        TelemetryEventType.MCP_STATUS_CHANGED,
        {
            "mcp_bridge_enabled": updated.mcp_bridge_enabled,
            "bridge_paused": not updated.mcp_bridge_enabled,
        },
    )
    return get_mcp_status(request)


@router.post("/install")
async def install_mcp_into_antigravity(
    request: Request,
    body: McpInstallRequest | None = None,
) -> dict[str, Any]:
    """Safely back up mcp_config.json, add virtual-gpu-studio preserving other servers, and self-test."""
    req_body = body or McpInstallRequest()
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    settings = request.app.state.settings
    ws_bus = request.app.state.ws_bus
    override_path = getattr(request.app.state, "antigravity_mcp_config_path", None)
    cfg_path = resolve_antigravity_config_path(settings=settings, config_path=override_path)

    existing_data: dict[str, Any] = {}
    backup_path: str | None = None
    if cfg_path.is_file():
        bak = cfg_path.with_name(f"{cfg_path.name}.bak")
        shutil.copy2(cfg_path, bak)
        backup_path = str(bak)
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                existing_data = parsed
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"Existing MCP config at '{cfg_path}' is not a JSON object.",
                )
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Existing MCP config at '{cfg_path}' contains invalid JSON: {exc}",
            ) from exc

    servers = existing_data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}

    raw_mcp_key = f"gmcp_{py_secrets.token_urlsafe(32)}"
    key_hash = hashlib.sha256(raw_mcp_key.encode("utf-8")).hexdigest()
    secrets.set_secret("ANTIGRAVITY_MCP_API_KEY", raw_mcp_key)
    secrets.set_secret("ANTIGRAVITY_MCP_API_KEY_HASH", key_hash)

    servers[MCP_SERVER_NAME] = _build_mcp_server_entry(settings)
    existing_data["mcpServers"] = servers

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(existing_data, indent=2) + "\n", encoding="utf-8")

    repo.update_studio_settings(mcp_bridge_enabled=True)
    repo.log_audit(
        actor=req_body.actor,
        action="ANTIGRAVITY_MCP_INSTALLED",
        target_type="mcp_bridge",
        target_id=MCP_SERVER_NAME,
        detail={
            "config_path": str(cfg_path),
            "backup_path": backup_path,
            "preserved_servers": [k for k in servers if k != MCP_SERVER_NAME],
        },
    )

    self_test_result: dict[str, Any] | None = None
    if req_body.run_self_test:
        self_test_result = await run_mcp_self_test(request, McpSelfTestRequest())

    await ws_bus.emit(
        TelemetryEventType.MCP_STATUS_CHANGED,
        {
            "installed_in_antigravity": True,
            "mcp_bridge_enabled": True,
            "bridge_paused": False,
        },
    )
    status = get_mcp_status(request)
    return {
        **status,
        "backup_path": backup_path,
        "self_test": self_test_result,
    }


@router.post("/uninstall")
async def uninstall_mcp_from_antigravity(
    request: Request,
    body: McpUninstallRequest | None = None,
) -> dict[str, Any]:
    """Back up mcp_config.json, remove ONLY virtual-gpu-studio, and revoke its dedicated key."""
    req_body = body or McpUninstallRequest()
    repo = request.app.state.repo
    secrets = request.app.state.secrets
    settings = request.app.state.settings
    ws_bus = request.app.state.ws_bus
    override_path = getattr(request.app.state, "antigravity_mcp_config_path", None)
    cfg_path = resolve_antigravity_config_path(settings=settings, config_path=override_path)

    backup_path: str | None = None
    removed = False
    if cfg_path.is_file():
        bak = cfg_path.with_name(f"{cfg_path.name}.bak")
        shutil.copy2(cfg_path, bak)
        backup_path = str(bak)
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            parsed = {}
        if (
            isinstance(parsed, dict)
            and isinstance(parsed.get("mcpServers"), dict)
            and MCP_SERVER_NAME in parsed["mcpServers"]
        ):
            del parsed["mcpServers"][MCP_SERVER_NAME]
            removed = True
            cfg_path.write_text(json.dumps(parsed, indent=2) + "\n", encoding="utf-8")

    secrets.delete_secret("ANTIGRAVITY_MCP_API_KEY")
    secrets.delete_secret("ANTIGRAVITY_MCP_API_KEY_HASH")

    repo.log_audit(
        actor=req_body.actor,
        action="ANTIGRAVITY_MCP_UNINSTALLED",
        target_type="mcp_bridge",
        target_id=MCP_SERVER_NAME,
        detail={"config_path": str(cfg_path), "backup_path": backup_path, "removed": removed},
    )
    await ws_bus.emit(
        TelemetryEventType.MCP_STATUS_CHANGED,
        {
            "installed_in_antigravity": False,
        },
    )
    status = get_mcp_status(request)
    return {
        **status,
        "backup_path": backup_path,
        "removed": removed,
    }


@router.post("/self-test")
async def run_mcp_self_test(
    request: Request,
    body: McpSelfTestRequest | None = None,
) -> dict[str, Any]:
    """Spawn studio_gpu_mcp.py over real stdio pipes and verify MCP protocol handshake."""
    req_body = body or McpSelfTestRequest()
    settings = request.app.state.settings
    repo_root = _resolve_repo_root()
    python_exe = _resolve_python_executable(repo_root)
    mcp_script = _resolve_mcp_script(repo_root)

    if not mcp_script.is_file():
        return {
            "ok": False,
            "error": f"MCP server script not found at {mcp_script}",
            "tools": [],
            "stdout_clean": False,
        }

    env = dict(os.environ)
    env["GPU_STUDIO_URL"] = req_body.gateway_url or f"http://{settings.studio_host}:{settings.studio_port}"
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("STUDIO_DISABLE_OS_TOAST", "1")

    t0 = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        python_exe,
        str(mcp_script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(repo_root),
        env=env,
    )

    messages: list[dict[str, Any]] = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "gpu-studio-self-test", "version": request.app.version},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    if req_body.check_live_status:
        messages.append(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "gpu_get_cluster_status", "arguments": {}},
            }
        )

    stdin_payload = ("\n".join(json.dumps(m) for m in messages) + "\n").encode("utf-8")

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(stdin_payload),
            timeout=req_body.timeout_seconds,
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return {
            "ok": False,
            "error": f"MCP stdio self-test timed out after {req_body.timeout_seconds}s.",
            "tools": [],
            "stdout_clean": False,
        }

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    lines = [line for line in stdout_text.splitlines() if line.strip()]

    parsed_by_id: dict[Any, dict[str, Any]] = {}
    stdout_clean = True
    parse_errors: list[str] = []
    for line in lines:
        try:
            frame = json.loads(line)
            if not isinstance(frame, dict) or frame.get("jsonrpc") != "2.0":
                stdout_clean = False
                parse_errors.append(f"Non-JSON-RPC frame: {line[:120]}")
                continue
            if "id" in frame:
                parsed_by_id[frame["id"]] = frame
        except json.JSONDecodeError as exc:
            stdout_clean = False
            parse_errors.append(f"Invalid JSON on stdout: {exc}")

    init_resp = parsed_by_id.get(1)
    tools_resp = parsed_by_id.get(2)
    status_resp = parsed_by_id.get(3)

    discovered_tools: list[str] = []
    if tools_resp and isinstance(tools_resp.get("result"), dict):
        raw_tools = tools_resp["result"].get("tools", [])
        if isinstance(raw_tools, list):
            discovered_tools = [str(t.get("name", "")) for t in raw_tools if isinstance(t, dict)]

    exact_tool_match = set(discovered_tools) == set(EXPECTED_MCP_TOOLS) and len(discovered_tools) == len(
        EXPECTED_MCP_TOOLS
    )
    init_ok = bool(init_resp and "result" in init_resp and "error" not in init_resp)
    live_status_ok = True
    if req_body.check_live_status:
        live_status_ok = bool(
            status_resp
            and "result" in status_resp
            and not status_resp["result"].get("isError", False)
        )

    ok = bool(
        proc.returncode == 0
        and stdout_clean
        and init_ok
        and exact_tool_match
        and live_status_ok
    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": ok,
        "latency_ms": latency_ms,
        "returncode": proc.returncode,
        "stdout_clean": stdout_clean,
        "initialize_ok": init_ok,
        "exact_tool_match": exact_tool_match,
        "live_status_checked": req_body.check_live_status,
        "live_status_ok": live_status_ok,
        "server_info": (init_resp or {}).get("result", {}).get("serverInfo"),
        "tools": discovered_tools,
        "expected_tools": list(EXPECTED_MCP_TOOLS),
        "parse_errors": parse_errors,
        "stderr_preview": stderr_text[:400],
    }
