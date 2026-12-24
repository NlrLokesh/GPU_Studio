"""Phase 4 Lane B unit tests: notebook_builder, KaggleBatchAdapter, ColabRunnerAdapter, HfZeroGpuAdapter."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.base import (
    AdapterPolicyRejectedError,
    AdapterSoftCapError,
    AdapterTransientError,
)
from app.adapters.colab_runner import COLAB_MCP_COMMAND, ColabRunnerAdapter
from app.adapters.hf_zerogpu import ZEROGPU_HARDWARE, HfZeroGpuAdapter
from app.adapters.kaggle_batch import KaggleBatchAdapter
from app.config import Settings
from app.core.contracts import (
    BreakerState,
    ExecutionMode,
    FallbackPolicy,
    JobSubmitRequest,
    LaneType,
    PrivacyLevel,
    TaskType,
)
from app.db.repositories import StudioRepository
from app.main import create_app
from workers.templates.notebook_builder import (
    generate_colab_notebook,
    generate_kaggle_kernel_files,
)
from workers.templates.tunnel_scanner import scan_notebook_for_banned_tunnels


def _make_settings(tmp_path: Path, db_path: Path) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        kaggle_cli_executable="kaggle",
        kaggle_work_dir=str(tmp_path / "kaggle_runs"),
        colab_output_dir=str(tmp_path / "colab_out"),
        _env_file=None,
    )


# ---------------------------------------------------------------------------
# notebook_builder.py
# ---------------------------------------------------------------------------


def test_generate_kaggle_kernel_files_blender_t4x2_and_sha256() -> None:
    script_py, meta = generate_kaggle_kernel_files(
        job_id="job_blend_01",
        task_type="BLENDER_RENDER",
        payload={
            "scene_path": "scene.blend",
            "output_pattern": "output/frame_####",
            "frame": 7,
        },
        input_artifacts=[
            {
                "presigned_url": "https://acct.r2.cloudflarestorage.com/b/scene.blend?X-Amz-Signature=sig",
                "sha256": "a" * 64,
            }
        ],
        username="tester",
    )
    assert meta["is_private"] is True
    assert meta["enable_gpu"] is True
    assert meta["machine_shape"] == "NvidiaTeslaT4"
    assert meta["id"].startswith("tester/")
    assert meta["code_file"] == "kernel.py"
    assert "T4 x2" in script_py
    assert "hashlib.sha256" in script_py
    assert "shell=False" in script_py
    assert "'-b'" in script_py
    assert "'-E', 'CYCLES'" in script_py
    assert "'-f', '7'" in script_py
    assert "'--', '--cycles-device', 'CUDA'" in script_py
    assert script_py.index("'-f', '7'") < script_py.index("'--', '--cycles-device', 'CUDA'")


@pytest.mark.parametrize(
    ("bad_payload", "expected_code"),
    [
        ({"api_key": "sk-secret-123"}, "EMBEDDED_SECRET_FORBIDDEN"),
        ({"nested": {"password": "pw"}}, "EMBEDDED_SECRET_FORBIDDEN"),
        (
            {"input_artifacts": [{"presigned_url": "https://pub-123.r2.dev/a.blend"}]},
            "R2_PUBLIC_DEV_URL_FORBIDDEN",
        ),
        ({"kernel_code": "import pyngrok\nprint('hi')"}, "TUNNEL_BANNED"),
        ({"script": "cloudflared tunnel --url http://localhost:8000"}, "TUNNEL_BANNED"),
    ],
)
def test_generate_kaggle_kernel_files_security_rejections(
    bad_payload: dict[str, Any],
    expected_code: str,
) -> None:
    with pytest.raises(ValueError) as exc_info:
        generate_kaggle_kernel_files("job_sec", "BLENDER_RENDER", bad_payload)
    assert expected_code in str(exc_info.value)


@pytest.mark.parametrize("target", ["drive", "b2_private", "cloudflare_r2"])
def test_generate_colab_notebook_valid_nbformat_45_and_checkpoints(target: str) -> None:
    nb = generate_colab_notebook(
        job_id="job_colab_01",
        task_type="BLENDER_RENDER",
        payload={"scene_path": "scene.blend", "frame": 3},
        input_artifacts=[
            {
                "presigned_url": "https://s3.us-west-004.backblazeb2.com/b/scene.blend?X-Amz-Signature=s",
                "sha256": "b" * 64,
            }
        ],
        checkpoint_target=target,
        checkpoint_interval_minutes=10,
    )
    assert nb["nbformat"] == 4
    assert nb["nbformat_minor"] == 5
    assert len(nb["cells"]) == 4
    assert scan_notebook_for_banned_tunnels(nb) is None

    cell4 = "".join(nb["cells"][3]["source"])
    if target == "drive":
        assert "drive.mount('/content/drive')" in cell4
    elif target == "b2_private":
        assert "B2_PRIVATE_CHECKPOINT_PUT_URL" in cell4
    else:
        assert "R2_PRIVATE_CHECKPOINT_PUT_URL" in cell4

    # Zero embedded secret values anywhere in notebook text.
    nb_text = json.dumps(nb)
    assert "sk-" not in nb_text
    assert ".r2.dev" not in nb_text


@pytest.mark.parametrize(
    ("bad_payload", "expected_code"),
    [
        ({"token": "hf_secret_123"}, "EMBEDDED_SECRET_FORBIDDEN"),
        (
            {"input_artifacts": [{"url": "https://pub-abc.r2.dev/file.bin"}]},
            "R2_PUBLIC_DEV_URL_FORBIDDEN",
        ),
        ({"extra_code": "subprocess.run(['ssh', '-R', '8080:localhost:8000', 'host'])"}, "TUNNEL_BANNED"),
    ],
)
def test_generate_colab_notebook_security_rejections(
    bad_payload: dict[str, Any],
    expected_code: str,
) -> None:
    with pytest.raises(ValueError) as exc_info:
        generate_colab_notebook("job_bad_colab", "TRAIN_JOB", bad_payload)
    assert expected_code in str(exc_info.value)


# ---------------------------------------------------------------------------
# KaggleBatchAdapter
# ---------------------------------------------------------------------------


async def test_kaggle_adapter_policy_and_soft_cap_blocks_zero_cli_calls(tmp_path: Path) -> None:
    db_path = tmp_path / "kaggle_blocks.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo

    cli_calls: list[list[str]] = []

    async def fake_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        _ = cwd
        cli_calls.append(cmd)
        return 0, "", ""

    adapter = KaggleBatchAdapter(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        alerts=app.state.alerts,
        settings=settings,
        cli_runner=fake_cli,
        work_dir=tmp_path / "kaggle_runs",
    )
    provider = repo.get_provider("kaggle")
    assert provider is not None

    # 1. commercial_flag=True
    with pytest.raises(AdapterPolicyRejectedError) as exc_comm:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.BLENDER_RENDER,
                commercial_flag=True,
                payload={"scene_path": "s.blend"},
            ),
            "j1",
            "a1",
        )
    assert exc_comm.value.reason_code == "COMMERCIAL_POLICY_BLOCKED"

    # 2. Tunnel payload & tunnel kernel_code
    for bad_payload in (
        {"cmd": "bore local 8000"},
        {"kernel_code": "import subprocess\nsubprocess.run(['ngrok', 'http', '8000'])"},
    ):
        with pytest.raises(AdapterPolicyRejectedError) as exc_tun:
            await adapter.execute(
                provider,
                JobSubmitRequest(
                    project_id="3d-blender-studio",
                    lane=LaneType.LANE_B,
                    task_type=TaskType.BLENDER_RENDER,
                    payload=bad_payload,
                ),
                "j2",
                "a2",
            )
        assert exc_tun.value.reason_code == "TUNNEL_BANNED"

    # 3. session_hours=13.0 > 12.0 max
    with pytest.raises(AdapterPolicyRejectedError) as exc_hrs:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.TRAIN_JOB,
                payload={"session_hours": 13.0},
            ),
            "j3",
            "a3",
        )
    assert exc_hrs.value.reason_code == "KAGGLE_SESSION_CAP_EXCEEDED"

    # 4. Rolling 7-day 27.0 / 30.0 kaggle_gpu_hours soft cap
    repo.set_local_estimated_used("kaggle_gpu_hours", 27.0)
    with pytest.raises(AdapterSoftCapError) as exc_cap:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.TRAIN_JOB,
                payload={"session_hours": 1.0},
            ),
            "j4",
            "a4",
        )
    assert exc_cap.value.reason_code == "KAGGLE_SOFT_CAP_REACHED"
    assert cli_calls == []


async def test_kaggle_adapter_happy_path_push_poll_download_sha256_and_metering(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "kaggle_ok.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo

    recorded_cmds: list[list[str]] = []
    statuses = iter(["Kernel is QUEUED", "Kernel is COMPLETE"])
    rendered_bytes = b"fake-png-frame-0001-content"
    expected_sha = hashlib.sha256(rendered_bytes).hexdigest()

    async def fake_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        _ = cwd
        recorded_cmds.append(list(cmd))
        if cmd[1:3] == ["kernels", "push"]:
            return 0, "Kernel version 1 successfully pushed.", ""
        if cmd[1:3] == ["kernels", "status"]:
            return 0, next(statuses), ""
        if cmd[1:3] == ["kernels", "output"]:
            out_dir = Path(cmd[cmd.index("-p") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "frame_0001.png").write_bytes(rendered_bytes)
            return 0, "Output file downloaded", ""
        return 1, "", f"Unexpected cmd: {cmd}"

    adapter = KaggleBatchAdapter(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        alerts=app.state.alerts,
        settings=settings,
        cli_runner=fake_cli,
        work_dir=tmp_path / "kaggle_runs",
        queued_watchdog_seconds=5.0,
        poll_interval_seconds=0.0,
    )
    provider = repo.get_provider("kaggle")
    assert provider is not None

    req = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_B,
        task_type=TaskType.BLENDER_RENDER,
        payload={"scene_path": "scene.blend", "frame": 1, "session_hours": 1.5},
    )
    res = await adapter.execute(provider, req, "job_k_ok", "att_k_ok")

    assert [c[:3] for c in recorded_cmds] == [
        ["kaggle", "kernels", "push"],
        ["kaggle", "kernels", "status"],
        ["kaggle", "kernels", "status"],
        ["kaggle", "kernels", "output"],
    ]
    assert res["accelerator"] == "T4 x2"
    assert res["sha256"] == expected_sha
    assert res["output_files"][0]["sha256"] == expected_sha
    assert res["gpu_hours_used"] == pytest.approx(1.5)

    quota = repo.get_quota("kaggle_gpu_hours")
    assert quota is not None
    assert quota.effective_used == pytest.approx(1.5)


async def test_kaggle_adapter_queued_watchdog_sets_degraded_slow_and_warning_alert(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "kaggle_watchdog.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo

    status_polls = 0

    async def stuck_queued_cli(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        nonlocal status_polls
        _ = cwd
        if cmd[1:3] == ["kernels", "push"]:
            return 0, "pushed", ""
        if cmd[1:3] == ["kernels", "status"]:
            status_polls += 1
            return 0, "status: QUEUED", ""
        return 1, "", "unexpected"

    adapter = KaggleBatchAdapter(
        repo=repo,
        breaker=app.state.breaker,
        metering=app.state.metering,
        alerts=app.state.alerts,
        settings=settings,
        cli_runner=stuck_queued_cli,
        work_dir=tmp_path / "kaggle_wd",
        queued_watchdog_seconds=0.05,
        poll_interval_seconds=0.01,
    )
    provider = repo.get_provider("kaggle")
    assert provider is not None

    with pytest.raises(AdapterTransientError) as exc_info:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.BLENDER_RENDER,
                payload={"scene_path": "scene.blend", "session_hours": 1.0},
            ),
            "job_wd",
            "att_wd",
        )
    assert exc_info.value.reason_code == "KAGGLE_QUEUE_WATCHDOG_TIMEOUT"
    assert status_polls >= 2

    breaker_view = repo.get_breaker("kaggle")
    assert breaker_view.state == BreakerState.DEGRADED_SLOW.value
    assert breaker_view.last_error_code == "KAGGLE_QUEUE_WATCHDOG_TIMEOUT"

    alerts = [a for a in repo.list_alerts() if a.provider_id == "kaggle"]
    assert any(a.severity == "WARNING" and a.category == "QUEUE_WATCHDOG" for a in alerts)


# ---------------------------------------------------------------------------
# ColabRunnerAdapter
# ---------------------------------------------------------------------------


async def test_colab_adapter_mcp_bridge_mode_and_ipynb_export_mode(tmp_path: Path) -> None:
    db_path = tmp_path / "colab.db"
    settings = _make_settings(tmp_path, db_path)
    app = create_app(db_path=db_path, settings=settings, register_adapters=False)
    repo: StudioRepository = app.state.repo

    out_dir = tmp_path / "colab_notebooks"
    adapter = ColabRunnerAdapter(
        repo=repo,
        metering=app.state.metering,
        settings=settings,
        output_dir=out_dir,
        uvx_probe=lambda: "C:/tools/uvx.exe",
    )
    provider = repo.get_provider("colab")
    assert provider is not None

    # Mode A: colab_mcp
    mcp_res = await adapter.execute(
        provider,
        JobSubmitRequest(
            project_id="3d-blender-studio",
            lane=LaneType.LANE_B,
            task_type=TaskType.TRAIN_JOB,
            payload={"colab_mode": "colab_mcp"},
        ),
        "job_mcp",
        "att_mcp",
    )
    assert mcp_res["mode"] == "COLAB_MCP_BRIDGE"
    assert mcp_res["command"] == COLAB_MCP_COMMAND
    assert "git+https://github.com/googlecolab/colab-mcp" in mcp_res["command"]
    assert mcp_res["tos_compliant"] is True
    assert mcp_res["uvx_available"] is True

    # Mode B: ipynb_export across Drive / B2 / R2
    for idx, target in enumerate(("drive", "b2_private", "cloudflare_r2"), start=1):
        exp_res = await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.BLENDER_RENDER,
                payload={"colab_mode": "ipynb_export", "checkpoint_target": target, "frame": idx},
            ),
            f"job_nb_{idx}",
            f"att_nb_{idx}",
        )
        nb_path = Path(exp_res["notebook_path"])
        assert nb_path.is_file()
        assert nb_path.parent == out_dir
        raw_bytes = nb_path.read_bytes()
        assert exp_res["notebook_sha256"] == hashlib.sha256(raw_bytes).hexdigest()
        nb_doc = json.loads(raw_bytes.decode("utf-8"))
        assert nb_doc["nbformat"] == 4
        assert nb_doc["nbformat_minor"] == 5
        assert len(nb_doc["cells"]) == 4
        assert scan_notebook_for_banned_tunnels(nb_doc) is None
        assert "api_key" not in raw_bytes.decode("utf-8").lower()

    quota = repo.get_quota("colab_sessions")
    assert quota is not None
    assert quota.effective_used == pytest.approx(3.0)

    # Reject tunnel payload
    with pytest.raises(AdapterPolicyRejectedError) as exc_tun:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="3d-blender-studio",
                lane=LaneType.LANE_B,
                task_type=TaskType.TRAIN_JOB,
                payload={"colab_mode": "ipynb_export", "extra_code": "connect to serveo.net"},
            ),
            "job_nb_tun",
            "att_nb_tun",
        )
    assert exc_tun.value.reason_code == "TUNNEL_BANNED"


# ---------------------------------------------------------------------------
# HfZeroGpuAdapter
# ---------------------------------------------------------------------------


def test_hf_zerogpu_hardware_specs() -> None:
    assert ZEROGPU_HARDWARE["gpu_model"] == "NVIDIA RTX Pro 6000 Blackwell"
    assert ZEROGPU_HARDWARE["tiers"]["large"]["vram_gb"] == 48
    assert ZEROGPU_HARDWARE["tiers"]["xlarge"]["vram_gb"] == 96
    assert ZEROGPU_HARDWARE["min_pytorch"] == "2.7.1"
    assert ZEROGPU_HARDWARE["cuda_arch"] == "sm_120"
    assert ZEROGPU_HARDWARE["gradio_min"] == "4.0"
    assert ZEROGPU_HARDWARE["max_spaces"] == 2


async def test_hf_zerogpu_strict_blocks_and_single_demo_success(tmp_path: Path) -> None:
    db_path = tmp_path / "hf.db"
    settings = _make_settings(tmp_path, db_path)

    http_calls = 0

    def gradio_handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        assert str(request.url) == "https://org-demo.hf.space/gradio_api/call/predict"
        body = json.loads(request.content.decode("utf-8"))
        assert body == {"data": ["hello"]}
        return httpx.Response(200, json={"event_id": "evt_123"})

    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=False,
    )
    repo: StudioRepository = app.state.repo
    adapter = HfZeroGpuAdapter(
        repo=repo,
        metering=app.state.metering,
        transport=httpx.MockTransport(gradio_handler),
    )
    provider = repo.get_provider("hf_zerogpu")
    assert provider is not None

    # 1. PARALLEL_FANOUT -> HF_ZEROGPU_BATCH_FORBIDDEN
    with pytest.raises(AdapterPolicyRejectedError) as e_fanout:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                execution_mode=ExecutionMode.PARALLEL_FANOUT,
                task_type=TaskType.DEMO_VIEW,
                fallback_policy=FallbackPolicy.STRICT_SINGLE_PROVIDER,
            ),
            "h1",
            "ha1",
        )
    assert e_fanout.value.reason_code == "HF_ZEROGPU_BATCH_FORBIDDEN"

    # 2. payload={"batch": True} -> HF_ZEROGPU_BATCH_FORBIDDEN
    with pytest.raises(AdapterPolicyRejectedError) as e_batch:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                task_type=TaskType.DEMO_VIEW,
                payload={"batch": True},
            ),
            "h2",
            "ha2",
        )
    assert e_batch.value.reason_code == "HF_ZEROGPU_BATCH_FORBIDDEN"

    # 3. Non-DEMO_VIEW -> ZEROGPU_DEMO_ONLY
    with pytest.raises(AdapterPolicyRejectedError) as e_task:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                task_type=TaskType.TRAIN_JOB,
            ),
            "h3",
            "ha3",
        )
    assert e_task.value.reason_code == "ZEROGPU_DEMO_ONLY"

    # 4. commercial_flag=True -> COMMERCIAL_POLICY_BLOCKED
    with pytest.raises(AdapterPolicyRejectedError) as e_comm:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                task_type=TaskType.DEMO_VIEW,
                commercial_flag=True,
            ),
            "h4",
            "ha4",
        )
    assert e_comm.value.reason_code == "COMMERCIAL_POLICY_BLOCKED"

    # 5. PRIVATE_SENSITIVE -> PRIVACY_POLICY_BLOCKED
    with pytest.raises(AdapterPolicyRejectedError) as e_priv:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                task_type=TaskType.DEMO_VIEW,
                privacy_level=PrivacyLevel.PRIVATE_SENSITIVE,
            ),
            "h5",
            "ha5",
        )
    assert e_priv.value.reason_code == "PRIVACY_POLICY_BLOCKED"
    assert http_calls == 0

    # 6. Single public non-commercial DEMO_VIEW (metadata mode)
    meta_res = await adapter.execute(
        provider,
        JobSubmitRequest(
            project_id="wave-back",
            lane=LaneType.DEMO_ONLY,
            task_type=TaskType.DEMO_VIEW,
            privacy_level=PrivacyLevel.PUBLIC,
            commercial_flag=False,
            payload={"estimated_minutes": 1.0},
        ),
        "h6",
        "ha6",
    )
    assert meta_res["mode"] == "ZEROGPU_VIEWER_SPEC"
    assert meta_res["hardware"]["gpu_model"] == "NVIDIA RTX Pro 6000 Blackwell"

    # 7. Single public non-commercial DEMO_VIEW (Gradio 4+ mock HTTP mode)
    gradio_res = await adapter.execute(
        provider,
        JobSubmitRequest(
            project_id="wave-back",
            lane=LaneType.DEMO_ONLY,
            task_type=TaskType.DEMO_VIEW,
            privacy_level=PrivacyLevel.PUBLIC,
            commercial_flag=False,
            payload={
                "space_url": "https://org-demo.hf.space/gradio_api/call/predict",
                "gradio_data": ["hello"],
                "estimated_minutes": 1.5,
            },
        ),
        "h7",
        "ha7",
    )
    assert gradio_res["mode"] == "ZEROGPU_SPACE_VIEWER"
    assert gradio_res["space_response"] == {"event_id": "evt_123"}
    assert http_calls == 1

    quota = repo.get_quota("hf_zerogpu_minutes")
    assert quota is not None
    assert quota.effective_used == pytest.approx(2.5)

    # 8. Rolling 24h 4.5 / 5.0 soft cap -> AdapterSoftCapError
    repo.set_local_estimated_used("hf_zerogpu_minutes", 4.5)
    with pytest.raises(AdapterSoftCapError) as e_cap:
        await adapter.execute(
            provider,
            JobSubmitRequest(
                project_id="wave-back",
                lane=LaneType.DEMO_ONLY,
                task_type=TaskType.DEMO_VIEW,
                payload={"estimated_minutes": 0.5},
            ),
            "h8",
            "ha8",
        )
    assert e_cap.value.reason_code == "HF_ZEROGPU_SOFT_CAP_REACHED"
