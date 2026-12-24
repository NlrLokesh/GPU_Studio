"""Antigravity MCP connector configuration and live loopback stdio self-test routes."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/v1/mcp", tags=["mcp"])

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
    # backend/app/api/routes_mcp.py -> repo root is 4 parents up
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
            "virtual-gpu-studio": {
                "command": python_exe,
                "args": [str(mcp_script)],
                "env": {
                    "GPU_STUDIO_URL": gateway_url,
                    "GPU_STUDIO_API_KEY": "${GPU_STUDIO_API_KEY}",
                },
            }
        }
    }
    return {
        "server_name": "virtual-gpu-studio",
        "transport": "stdio",
        "python_executable": python_exe,
        "script_path": str(mcp_script),
        "script_exists": mcp_script.is_file(),
        "gateway_url": gateway_url,
        "expected_tools": list(EXPECTED_MCP_TOOLS),
        "mcp_config": mcp_config,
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
