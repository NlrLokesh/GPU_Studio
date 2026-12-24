"""Gate 5 tests for sync GpuStudioClient, async AsyncGpuStudioClient, and Python SDK examples."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
SDK_PYTHON_DIR = REPO_ROOT / "sdk" / "python"
SDK_EXAMPLES_DIR = REPO_ROOT / "sdk" / "examples"

for _p in (str(REPO_ROOT), str(BACKEND_DIR), str(SDK_PYTHON_DIR), str(SDK_EXAMPLES_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import blender_fanout_example  # noqa: E402
import telugu_voice_example  # noqa: E402
from app.config import Settings  # noqa: E402
from app.core.contracts import ChaosFaultType, ChaosInjectRequest  # noqa: E402
from app.core.secrets import SecretStore  # noqa: E402
from app.db.repositories import StudioRepository  # noqa: E402
from app.main import create_app  # noqa: E402

from gpu_studio_sdk import (  # noqa: E402
    AsyncGpuStudioClient,
    AuthenticationError,
    ConfirmationRequiredError,
    GpuStudioClient,
    KillSwitchActiveError,
    PolicyRejectedError,
    QuotaExhaustedError,
)


class _TestClientBridgeTransport(httpx.BaseTransport):
    """Sync httpx.BaseTransport bridging requests directly into a real FastAPI TestClient."""

    def __init__(self, test_client: TestClient) -> None:
        self._tc = test_client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        headers = {k: v for k, v in request.headers.items() if k.lower() != "host"}
        resp = self._tc.request(
            method=request.method,
            url=path,
            headers=headers,
            content=request.content,
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=resp.headers,
            content=resp.content,
            request=request,
        )


def _build_isolated_app(tmp_path: Path, *, require_api_key: bool = False) -> tuple[FastAPI, str]:
    db_path = tmp_path / "sdk_studio.db"
    settings = Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        studio_require_api_key=require_api_key,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        colab_output_dir=str(tmp_path / "colab_out"),
        _env_file=None,
    )
    app = create_app(
        db_path=db_path,
        settings=settings,
        register_adapters=True,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        colab_output_dir=tmp_path / "colab_out",
    )
    repo: StudioRepository = app.state.repo
    created_key = repo.create_project_key(
        "telugu-voice-studio",
        "sdk-test-key",
        ["jobs:write", "cluster:read"],
    )
    return app, created_key.raw_api_key


def test_sync_client_full_lifecycle_errors_and_examples(tmp_path: Path) -> None:
    app, api_key = _build_isolated_app(tmp_path)
    repo: StudioRepository = app.state.repo

    with TestClient(app) as tc:
        transport = _TestClientBridgeTransport(tc)
        with GpuStudioClient(
            base_url="http://127.0.0.1:8787",
            api_key=api_key,
            transport=transport,
        ) as client:
            # 1. cluster_status
            status = client.cluster_status()
            assert status.status == "ok"
            assert status.strict_no_card_mode is True
            assert status.global_kill_switch is False
            assert len(status.providers) >= 5

            # 2. run_inference (PRIVATE_SENSITIVE TTS_INFER)
            tts_job = client.run_inference(
                project_id="telugu-voice-studio",
                task_type="TTS_INFER",
                payload={"text": "hello telugu studio"},
                privacy_level="PRIVATE_SENSITIVE",
            )
            assert tts_job.status == "COMPLETED"
            assert tts_job.selected_provider_id == "local_cpu"

            # 3. poll_job
            polled = client.poll_job(tts_job.job_id)
            assert polled.job_id == tts_job.job_id
            assert polled.status == "COMPLETED"

            # 4. fanout_batch: preview gate, raise_on_preview=True, and confirmed fan-out
            eleven_shards = [{"frame": i, "blender_version": "5.3.0"} for i in range(1, 12)]
            preview = client.fanout_batch(
                project_id="3d-blender-studio",
                task_type="BLENDER_RENDER",
                shards=eleven_shards,
                confirmed=False,
            )
            assert preview.status == "PREVIEW_REQUIRED"
            assert preview.requires_confirmation is True
            assert preview.shards == []

            with pytest.raises(ConfirmationRequiredError) as conf_exc:
                client.fanout_batch(
                    project_id="3d-blender-studio",
                    task_type="BLENDER_RENDER",
                    shards=eleven_shards,
                    confirmed=False,
                    raise_on_preview=True,
                )
            assert conf_exc.value.code == "PREVIEW_REQUIRED"

            confirmed_batch = client.fanout_batch(
                project_id="3d-blender-studio",
                task_type="BLENDER_RENDER",
                shards=[{"frame": i, "blender_version": "5.3.0"} for i in range(1, 4)],
                confirmed=True,
            )
            assert confirmed_batch.status == "COMPLETED"
            assert confirmed_batch.shard_count == 3
            assert [m["frame"] for m in confirmed_batch.frame_manifest] == [1, 2, 3]

            # 5. submit_training: Colab ipynb_export succeeds; commercial Kaggle & tunnels fail
            train_job = client.submit_training(
                project_id="3d-blender-studio",
                target="colab",
                payload={"colab_mode": "ipynb_export", "epochs": 2},
            )
            assert train_job.status == "COMPLETED"
            assert train_job.selected_provider_id == "colab"

            with pytest.raises(PolicyRejectedError) as comm_exc:
                client.submit_training(
                    project_id="3d-blender-studio",
                    target="kaggle",
                    commercial_flag=True,
                    payload={"script": "print('commercial')"},
                )
            assert "COMMERCIAL_POLICY_BLOCKED" in comm_exc.value.detail

            with pytest.raises(PolicyRejectedError) as tunnel_exc:
                client.submit_training(
                    project_id="3d-blender-studio",
                    target="kaggle",
                    payload={"script": "ngrok http 8000"},
                )
            assert "TUNNEL_BANNED" in tunnel_exc.value.detail

            # 6. PolicyRejectedError on PRIVATE_SENSITIVE pinned to gemini_free
            with pytest.raises(PolicyRejectedError) as priv_exc:
                client.run_inference(
                    project_id="telugu-voice-studio",
                    task_type="LLM_FAST",
                    payload={"prompt": "private text"},
                    privacy_level="PRIVATE_SENSITIVE",
                    required_provider_id="gemini_free",
                    fallback_policy="STRICT_SINGLE_PROVIDER",
                )
            assert "PRIVACY_POLICY_BLOCKED" in priv_exc.value.detail

            # 7. QuotaExhaustedError on HTTP 402 / EXHAUSTED_STOPPED
            app.state.chaos.inject(
                ChaosInjectRequest(
                    provider_id="workers_ai",
                    fault_type=ChaosFaultType.SIMULATE_HTTP_402,
                    error_message="Simulated 402",
                )
            )
            with pytest.raises(QuotaExhaustedError) as quota_exc:
                client.run_inference(
                    project_id="telugu-voice-studio",
                    task_type="LLM_FAST",
                    payload={"prompt": "trigger 402"},
                    required_provider_id="workers_ai",
                    fallback_policy="STRICT_SINGLE_PROVIDER",
                )
            assert "HTTP_402_EXHAUSTED" in quota_exc.value.detail

            # 8. emergency_stop (provider & global) + KillSwitchActiveError + release_kill_switch
            trip_resp = client.emergency_stop(
                scope="provider",
                provider_id="groq_free",
                reason="SDK single-provider halt",
            )
            assert trip_resp["state"] == "MANUAL_RESET_REQUIRED"
            assert repo.get_breaker("groq_free").state == "MANUAL_RESET_REQUIRED"

            ks_resp = client.emergency_stop(scope="global", reason="SDK global halt")
            assert ks_resp["global_kill_switch"] is True

            with pytest.raises(KillSwitchActiveError):
                client.run_inference(
                    project_id="telugu-voice-studio",
                    task_type="LLM_FAST",
                    payload={"prompt": "blocked"},
                    fallback_policy="FAILOVER_CLOUD_ONLY",
                )

            rel_resp = client.release_kill_switch(reason="Resume after test")
            assert rel_resp["global_kill_switch"] is False

            # 9. Run official Python SDK examples directly against this live client
            telugu_job = telugu_voice_example.run_example(client)
            assert telugu_job.status == "COMPLETED"
            assert telugu_job.project_id == "telugu-voice-studio"
            assert telugu_job.selected_provider_id == "local_cpu"

            blender_batch = blender_fanout_example.run_example(client)
            assert blender_batch.status == "COMPLETED"
            assert blender_batch.shard_count == 4
            assert [m["frame"] for m in blender_batch.frame_manifest] == [1, 2, 3, 4]

        # 10. AuthenticationError on invalid API key
        with GpuStudioClient(
            base_url="http://127.0.0.1:8787",
            api_key="gstudio_bad_key_12345",
            transport=transport,
        ) as bad_client:
            with pytest.raises(AuthenticationError) as auth_exc:
                bad_client.cluster_status()
            assert auth_exc.value.status_code == 401


async def test_async_client_full_lifecycle_and_structured_errors(tmp_path: Path) -> None:
    app, api_key = _build_isolated_app(tmp_path)
    repo: StudioRepository = app.state.repo

    transport = httpx.ASGITransport(app=app)
    async with AsyncGpuStudioClient(
        base_url="http://127.0.0.1:8787",
        api_key=api_key,
        transport=transport,
    ) as client:
        # 1. cluster_status
        status = await client.cluster_status()
        assert status.status == "ok"
        assert status.strict_no_card_mode is True
        assert status.global_kill_switch is False

        # 2. run_inference + poll_job
        job = await client.run_inference(
            project_id="telugu-voice-studio",
            task_type="TTS_INFER",
            payload={"text": "async private tts"},
            privacy_level="PRIVATE_SENSITIVE",
        )
        assert job.status == "COMPLETED"
        assert job.selected_provider_id == "local_cpu"

        polled = await client.poll_job(job.job_id)
        assert polled.job_id == job.job_id
        assert polled.status == "COMPLETED"

        # 3. fanout_batch preview gate + raise_on_preview + confirmed execution
        cost_shards: list[dict[str, Any]] = [{"frame": i} for i in range(1, 4)]
        preview = await client.fanout_batch(
            project_id="3d-blender-studio",
            task_type="BLENDER_RENDER",
            shards=cost_shards,
            estimated_usd_per_shard=0.40,
            confirmed=False,
        )
        assert preview.status == "PREVIEW_REQUIRED"
        assert preview.requires_confirmation is True

        with pytest.raises(ConfirmationRequiredError):
            await client.fanout_batch(
                project_id="3d-blender-studio",
                task_type="BLENDER_RENDER",
                shards=cost_shards,
                estimated_usd_per_shard=0.40,
                confirmed=False,
                raise_on_preview=True,
            )

        confirmed = await client.fanout_batch(
            project_id="3d-blender-studio",
            task_type="BLENDER_RENDER",
            shards=[{"frame": i, "blender_version": "5.3.0"} for i in range(1, 4)],
            confirmed=True,
        )
        assert confirmed.status == "COMPLETED"
        assert [m["frame"] for m in confirmed.frame_manifest] == [1, 2, 3]

        # 4. submit_training + PolicyRejectedError
        train_ok = await client.submit_training(
            project_id="3d-blender-studio",
            target="colab",
            payload={"colab_mode": "colab_mcp"},
        )
        assert train_ok.status == "COMPLETED"

        with pytest.raises(PolicyRejectedError):
            await client.submit_training(
                project_id="3d-blender-studio",
                target="kaggle",
                commercial_flag=True,
                payload={"script": "print('blocked')"},
            )

        # 5. QuotaExhaustedError
        app.state.chaos.inject(
            ChaosInjectRequest(
                provider_id="workers_ai",
                fault_type=ChaosFaultType.SIMULATE_HTTP_402,
                error_message="Async 402",
            )
        )
        with pytest.raises(QuotaExhaustedError):
            await client.run_inference(
                project_id="telugu-voice-studio",
                task_type="LLM_FAST",
                payload={"prompt": "trigger 402"},
                required_provider_id="workers_ai",
                fallback_policy="STRICT_SINGLE_PROVIDER",
            )

        # 6. emergency_stop + KillSwitchActiveError + release_kill_switch
        trip = await client.emergency_stop(
            scope="provider",
            provider_id="groq_free",
            reason="Async provider halt",
        )
        assert trip["state"] == "MANUAL_RESET_REQUIRED"
        assert repo.get_breaker("groq_free").state == "MANUAL_RESET_REQUIRED"

        ks = await client.emergency_stop(scope="global", reason="Async global halt")
        assert ks["global_kill_switch"] is True

        with pytest.raises(KillSwitchActiveError):
            await client.run_inference(
                project_id="telugu-voice-studio",
                task_type="LLM_FAST",
                payload={"prompt": "blocked"},
                fallback_policy="FAILOVER_CLOUD_ONLY",
            )

        released = await client.release_kill_switch(reason="Async resume")
        assert released["global_kill_switch"] is False

    # 7. AuthenticationError
    async with AsyncGpuStudioClient(
        base_url="http://127.0.0.1:8787",
        api_key="gstudio_invalid_async_key",
        transport=transport,
    ) as bad_client:
        with pytest.raises(AuthenticationError) as auth_exc:
            await bad_client.cluster_status()
        assert auth_exc.value.status_code == 401
