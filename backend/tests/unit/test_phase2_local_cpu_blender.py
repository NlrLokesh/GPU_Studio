"""Phase 2 unit tests for LocalCpuAdapter and headless Blender 5.3.0 Cycles CLI builder."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.adapters.base import AdapterTransientError
from app.adapters.local_cpu import LocalCpuAdapter, build_blender_command
from app.core.contracts import (
    JobSubmitRequest,
    LaneType,
    ProvenanceBadge,
    TaskType,
)
from app.db.repositories import StudioRepository


def _create_mock_blender_shim(tmp_path: Path, script_body: str, name: str = "mock_blender") -> str:
    """Create a real executable wrapper invoking a Python mock script without shell=True."""
    py_script = tmp_path / f"{name}.py"
    py_script.write_text(script_body, encoding="utf-8")

    if sys.platform == "win32":
        shim = tmp_path / f"{name}.cmd"
        shim.write_text(
            f'@echo off\r\n"{sys.executable}" "{py_script}" %*\r\n',
            encoding="utf-8",
        )
        return str(shim)

    shim = tmp_path / f"{name}.sh"
    shim.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{py_script}" "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    return str(shim)


def test_build_blender_command_exact_cli_order() -> None:
    exe = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
    single_cmd = build_blender_command(exe, "scene.blend", "out/frame_####", frame=1)
    assert single_cmd == [
        exe,
        "-b",
        "scene.blend",
        "-E",
        "CYCLES",
        "-o",
        "out/frame_####",
        "-f",
        "1",
        "--",
        "--cycles-device",
        "CPU",
    ]

    anim_cmd = build_blender_command(
        exe,
        "anim.blend",
        "out/anim_####",
        render_animation=True,
        cycles_device="CPU",
    )
    assert anim_cmd == [
        exe,
        "-b",
        "anim.blend",
        "-E",
        "CYCLES",
        "-o",
        "out/anim_####",
        "-a",
        "--",
        "--cycles-device",
        "CPU",
    ]


async def test_local_cpu_blender_executes_mock_binary_exact_argv(
    tmp_path: Path,
    repo: StudioRepository,
) -> None:
    argv_out = tmp_path / "captured_argv.json"
    shim = _create_mock_blender_shim(
        tmp_path,
        f"""
import json, sys
from pathlib import Path
Path({str(argv_out)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
print("MOCK_BLENDER_RENDER_DONE")
sys.exit(0)
""",
        name="blender_ok",
    )
    scene_file = tmp_path / "demo.blend"
    scene_file.write_bytes(b"BLENDER-MOCK")

    adapter = LocalCpuAdapter(blender_executable=shim, timeout_seconds=10.0)
    provider = repo.get_provider("local_cpu")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        payload={
            "scene_path": str(scene_file),
            "output_pattern": str(tmp_path / "out" / "frame_####"),
            "frame": 1,
            "cycles_device": "CPU",
        },
    )
    result = await adapter.execute(provider, req, "job_1", "att_1")

    assert result["mode"] == "BLENDER_HEADLESS_CPU"
    assert result["returncode"] == 0
    assert result["estimated_usd_equiv"] == 0.0
    assert result["provenance_badge"] == ProvenanceBadge.LOCAL_ESTIMATE.value
    assert "MOCK_BLENDER_RENDER_DONE" in result["stdout_tail"]

    expected_args = [
        "-b",
        str(scene_file),
        "-E",
        "CYCLES",
        "-o",
        str(tmp_path / "out" / "frame_####"),
        "-f",
        "1",
        "--",
        "--cycles-device",
        "CPU",
    ]
    assert result["command"] == [shim, *expected_args]
    captured_args = json.loads(argv_out.read_text(encoding="utf-8"))
    assert captured_args == expected_args


async def test_local_cpu_blender_timeout_kills_process(
    tmp_path: Path,
    repo: StudioRepository,
) -> None:
    shim = _create_mock_blender_shim(
        tmp_path,
        """
import time
time.sleep(10.0)
""",
        name="blender_hang",
    )
    adapter = LocalCpuAdapter(blender_executable=shim, timeout_seconds=0.3)
    provider = repo.get_provider("local_cpu")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        payload={"scene_path": str(tmp_path / "hang.blend"), "output_pattern": "out/f_####"},
    )
    with pytest.raises(AdapterTransientError) as exc_info:
        await adapter.execute(provider, req, "job_timeout", "att_1")

    assert exc_info.value.reason_code == "BLENDER_TIMEOUT"
    assert exc_info.value.provider_id == "local_cpu"


async def test_local_cpu_blender_nonzero_exit_raises_failed(
    tmp_path: Path,
    repo: StudioRepository,
) -> None:
    shim = _create_mock_blender_shim(
        tmp_path,
        """
import sys
sys.stderr.write("Scene corrupted")
sys.exit(7)
""",
        name="blender_fail",
    )
    adapter = LocalCpuAdapter(blender_executable=shim, timeout_seconds=10.0)
    provider = repo.get_provider("local_cpu")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.BLENDER_RENDER,
        payload={"scene_path": str(tmp_path / "bad.blend"), "output_pattern": "out/f_####"},
    )
    with pytest.raises(AdapterTransientError) as exc_info:
        await adapter.execute(provider, req, "job_fail", "att_1")

    assert exc_info.value.reason_code == "BLENDER_FAILED"
    assert "7" in exc_info.value.message
    assert "Scene corrupted" in exc_info.value.message


async def test_local_cpu_lightweight_fallback_deterministic(
    tmp_path: Path,
    repo: StudioRepository,
) -> None:
    fake_exe = tmp_path / "blender_stub.exe"
    fake_exe.write_bytes(b"stub")

    adapter = LocalCpuAdapter(blender_executable=str(fake_exe))
    provider = repo.get_provider("local_cpu")
    assert provider is not None

    for task_type in (TaskType.LLM_FAST, TaskType.TTS_INFER, TaskType.BLENDER_RENDER):
        req = JobSubmitRequest(
            project_id="telugu-voice-studio",
            lane=LaneType.LANE_A,
            task_type=task_type,
            payload={"prompt": "Namaskaram Telugu"},
        )
        res1 = await adapter.execute(provider, req, "job_a", "att_1")
        res2 = await adapter.execute(provider, req, "job_b", "att_1")
        assert res1["mode"] == "LOCAL_CPU_FALLBACK"
        assert res1["estimated_usd_equiv"] == 0.0
        assert res1["blender_53_detected"] is True
        assert res1["work_digest_sha256"] == res2["work_digest_sha256"]
        assert res1["provenance_badge"] == ProvenanceBadge.LOCAL_ESTIMATE.value
