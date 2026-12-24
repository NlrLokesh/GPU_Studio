"""Phase 3 integration tests: Modal Starter ($27 soft cap), Beam quarantine/parity, and failover."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.base import AdapterExhaustedError, AdapterPolicyRejectedError
from app.adapters.beam_cloud import BeamCloudAdapter
from app.adapters.modal_starter import ModalStarterAdapter
from app.config import Settings
from app.core.contracts import (
    MODAL_RATES_USD_PER_SEC,
    BreakerState,
    JobSubmitRequest,
    TaskType,
)
from app.core.secrets import SecretStore
from app.main import create_app


def _make_settings(
    tmp_path: Path,
    db_path: Path,
    *,
    modal_url: str = "https://acct.modal.run/worker",
) -> Settings:
    return Settings(
        studio_db_path=str(db_path),
        studio_vault_dir=str(tmp_path / "vault"),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        modal_endpoint_url=modal_url,
        beam_endpoint_url="https://api.beam.cloud/v1/worker",
        _env_file=None,
    )


def _unlock_modal(repo: Any) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings(
        "modal",
        enabled=True,
        portal_spend_limit_confirmed=True,
    )


def _secret_store() -> SecretStore:
    return SecretStore(
        use_keyring=False,
        env_overrides={
            "MODAL_TOKEN_ID": "ak-modal-test-id",
            "MODAL_TOKEN_SECRET": "as-modal-test-secret",
            "BEAM_API_KEY": "beam-test-key",
        },
    )


async def test_modal_bucket2_lock_gates_direct_and_via_api(tmp_path: Path) -> None:
    # Case 1: strict_no_card_mode=True
    db1 = tmp_path / "s1.db"
    calls1 = 0

    def h1(_: httpx.Request) -> httpx.Response:
        nonlocal calls1
        calls1 += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app1 = create_app(
        db_path=db1,
        settings=_make_settings(tmp_path, db1),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(h1)},
    )
    repo1 = app1.state.repo
    # Even if modal row is enabled directly in DB, strict_no_card_mode=True must lock it.
    repo1.update_provider_settings("modal", enabled=True, portal_spend_limit_confirmed=True)
    adapter1: ModalStarterAdapter = app1.state.adapters["modal"]
    provider1 = repo1.get_provider("modal")
    assert provider1 is not None
    req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        task_type=TaskType.TTS_INFER,
        required_provider_id="modal",
        fallback_policy="STRICT_SINGLE_PROVIDER",
        max_budget_usd_equiv=1.0,
        payload={"text": "hello"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc1:
        await adapter1.execute(provider1, req, "job_1", "att_1")
    assert exc1.value.reason_code == "STRICT_NO_CARD_MODE_LOCKED"
    with TestClient(app1) as client:
        r1 = client.post("/v1/jobs", json=req.model_dump(mode="json"))
        assert r1.status_code == 200
        assert r1.json()["status"] == "POLICY_REJECTED"
        assert "STRICT_NO_CARD_MODE_LOCKED" in r1.json()["error_message"]
    assert calls1 == 0

    # Case 2: strict_no_card_mode=False, portal_spend_limit_confirmed=False
    db2 = tmp_path / "s2.db"
    calls2 = 0

    def h2(_: httpx.Request) -> httpx.Response:
        nonlocal calls2
        calls2 += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app2 = create_app(
        db_path=db2,
        settings=_make_settings(tmp_path, db2),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(h2)},
    )
    repo2 = app2.state.repo
    repo2.update_studio_settings(strict_no_card_mode=False)
    repo2.update_provider_settings("modal", enabled=True, portal_spend_limit_confirmed=False)
    adapter2: ModalStarterAdapter = app2.state.adapters["modal"]
    provider2 = repo2.get_provider("modal")
    assert provider2 is not None
    with pytest.raises(AdapterPolicyRejectedError) as exc2:
        await adapter2.execute(provider2, req, "job_2", "att_2")
    assert exc2.value.reason_code == "PORTAL_SPEND_LIMIT_UNCONFIRMED"
    with TestClient(app2) as client:
        r2 = client.post("/v1/jobs", json=req.model_dump(mode="json"))
        assert r2.status_code == 200
        assert r2.json()["status"] == "POLICY_REJECTED"
        assert "PORTAL_SPEND_LIMIT_UNCONFIRMED" in r2.json()["error_message"]
    assert calls2 == 0


@pytest.mark.parametrize(
    ("extra_payload", "override_url"),
    [
        ({"execution_surface": "model_api"}, None),
        ({"modal_model_api": True}, None),
        ({}, "https://acct.modal.run/v1/chat/completions"),
        ({}, "https://acct.modal.run/v1/models"),
    ],
)
async def test_modal_model_api_forbidden(
    tmp_path: Path,
    extra_payload: dict[str, Any],
    override_url: str | None,
) -> None:
    db_path = tmp_path / "modal.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(
            tmp_path, db_path, modal_url=override_url or "https://acct.modal.run/worker"
        ),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    _unlock_modal(app.state.repo)
    adapter: ModalStarterAdapter = app.state.adapters["modal"]
    provider = app.state.repo.get_provider("modal")
    assert provider is not None
    req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        task_type=TaskType.LLM_FAST,
        required_provider_id="modal",
        fallback_policy="STRICT_SINGLE_PROVIDER",
        max_budget_usd_equiv=1.0,
        payload={"prompt": "hi", **extra_payload},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc:
        await adapter.execute(provider, req, "job_m", "att_m")
    assert exc.value.reason_code == "MODAL_MODEL_API_FORBIDDEN"
    assert http_calls == 0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("region", "us-east"),
        ("modal_region", "eu-west"),
        ("pin_region", "us-west"),
        ("cloud_region", "ap-south"),
    ],
)
async def test_modal_region_pinning_blocked_direct_and_via_policy_api(
    tmp_path: Path,
    key: str,
    value: str,
) -> None:
    db_path = tmp_path / "region.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    _unlock_modal(app.state.repo)
    adapter: ModalStarterAdapter = app.state.adapters["modal"]
    provider = app.state.repo.get_provider("modal")
    assert provider is not None
    req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        task_type=TaskType.TTS_INFER,
        required_provider_id="modal",
        fallback_policy="STRICT_SINGLE_PROVIDER",
        max_budget_usd_equiv=1.0,
        payload={"text": "hello", key: value},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc:
        await adapter.execute(provider, req, "job_r", "att_r")
    assert exc.value.reason_code == "MODAL_REGION_PINNING_BLOCKED"

    with TestClient(app) as client:
        resp = client.post("/v1/jobs", json=req.model_dump(mode="json"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "POLICY_REJECTED"
        assert "MODAL_REGION_PINNING_BLOCKED" in body["error_message"]
    assert http_calls == 0


async def test_modal_precision_1_15x_full_duration_metering_and_header_auth(tmp_path: Path) -> None:
    db_path = tmp_path / "meter.db"
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            json={
                "wall_seconds": 100.0,
                "cold_start_seconds": 12.0,
                "keep_warm_seconds": 8.0,
                "gpu_tier": "L4",
                "cpu_cores": 2.0,
                "ram_gib": 4.0,
            },
        )

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    repo = app.state.repo
    _unlock_modal(repo)

    total_seconds = 100.0 + 12.0 + 8.0
    raw_unrounded = (
        MODAL_RATES_USD_PER_SEC["L4"]
        + MODAL_RATES_USD_PER_SEC["CPU"] * 2.0
        + MODAL_RATES_USD_PER_SEC["RAM_GIB"] * 4.0
    ) * total_seconds
    expected_raw = round(raw_unrounded, 6)
    expected_billed = round(raw_unrounded * 1.15, 6)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "TTS_INFER",
                "preferred_provider_id": "modal",
                "max_budget_usd_equiv": 1.0,
                "payload": {"text": "synthesize me", "gpu_tier": "L4", "cpu_cores": 2.0, "ram_gib": 4.0},
            },
        )
        assert resp.status_code == 200
        job = resp.json()
        assert job["status"] == "COMPLETED"
        assert job["selected_provider_id"] == "modal"
        res = job["result"]
        assert res["total_seconds"] == pytest.approx(total_seconds)
        assert res["raw_usd"] == pytest.approx(expected_raw, abs=1e-6)
        assert res["billed_usd"] == pytest.approx(expected_billed, abs=1e-6)

    assert len(seen_requests) == 1
    req_sent = seen_requests[0]
    assert req_sent.headers["Authorization"] == "Bearer ak-modal-test-id:as-modal-test-secret"
    assert "ak-modal-test-id" not in str(req_sent.url)
    assert "as-modal-test-secret" not in str(req_sent.url)
    sent_json = json.loads(req_sent.content)
    assert "payload_sha256" in sent_json

    ledger = repo.list_cost_ledger(provider_id="modal")
    assert len(ledger) == 1
    assert ledger[0]["raw_quantity"] == pytest.approx(expected_raw, abs=1e-6)
    assert ledger[0]["safety_multiplier"] == pytest.approx(1.15)
    assert ledger[0]["usd_equiv"] == pytest.approx(expected_billed, abs=1e-6)

    quota = repo.get_quota("modal_monthly_usd")
    assert quota is not None
    assert quota.local_estimated_used == pytest.approx(expected_billed, abs=1e-5)


async def test_modal_27_cap_preflight_blocks_http_and_fails_over(tmp_path: Path) -> None:
    db_path = tmp_path / "preflight.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 10.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    repo = app.state.repo
    _unlock_modal(repo)
    repo.set_local_estimated_used("modal_monthly_usd", 26.95)

    with TestClient(app) as client:
        resp = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "TTS_INFER",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "payload": {"text": "over cap", "estimated_usd_equiv": 0.10},
            },
        )
        assert resp.status_code == 200
        job = resp.json()
        assert job["status"] == "COMPLETED"
        assert job["selected_provider_id"] == "local_cpu"

        attempts = repo.list_job_attempts(job["job_id"])
        modal_attempts = [a for a in attempts if a.provider_id == "modal"]
        assert len(modal_attempts) == 1
        assert http_calls == 0

    assert repo.get_breaker("modal").state == BreakerState.SOFT_CAP_LOCKED
    alerts = repo.list_alerts()
    assert any(a.provider_id == "modal" and a.severity == "CRITICAL" for a in alerts)


async def test_modal_27_cap_chaos_fault_with_real_adapter_fails_over(tmp_path: Path) -> None:
    db_path = tmp_path / "chaos27.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"wall_seconds": 1.0})

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    repo = app.state.repo
    _unlock_modal(repo)

    with TestClient(app) as client:
        chaos_resp = client.post(
            "/v1/chaos/inject",
            json={"provider_id": "modal", "fault_type": "SIMULATE_MODAL_27_CAP"},
        )
        assert chaos_resp.status_code == 200

        with client.websocket_connect("/ws/telemetry") as ws:
            resp = client.post(
                "/v1/jobs",
                json={
                    "project_id": "telugu-voice-studio",
                    "task_type": "TTS_INFER",
                    "preferred_provider_id": "modal",
                    "fallback_policy": "FAILOVER_TO_LOCAL",
                    "max_budget_usd_equiv": 1.0,
                    "payload": {"text": "chaos cap"},
                },
            )
            assert resp.status_code == 200
            job = resp.json()
            assert job["status"] == "COMPLETED"
            assert job["selected_provider_id"] == "local_cpu"

            events = []
            for _ in range(10):
                try:
                    ev = ws.receive_json()
                    events.append(ev)
                    if ev.get("event_type") == "JOB_UPDATE" and ev["payload"].get("status") == "COMPLETED":
                        break
                except Exception:
                    break
            assert any(e.get("event_type") == "FAILOVER_TRIGGERED" for e in events)

        attempts = repo.list_job_attempts(job["job_id"])
        assert len([a for a in attempts if a.provider_id == "modal"]) == 1
        assert http_calls == 0

    assert repo.get_breaker("modal").state == BreakerState.SOFT_CAP_LOCKED
    assert any(
        a.provider_id == "modal" and a.severity == "CRITICAL" and a.category == "SOFT_CAP_LOCKED"
        for a in repo.list_alerts()
    )


async def test_modal_crossing_27_on_real_http_200_locks_subsequent_jobs(tmp_path: Path) -> None:
    db_path = tmp_path / "cross27.db"
    http_calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(
            200,
            json={
                "wall_seconds": 1000.0,
                "cold_start_seconds": 0.0,
                "keep_warm_seconds": 0.0,
                "gpu_tier": "L4",
                "cpu_cores": 2.0,
                "ram_gib": 4.0,
            },
        )

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=_secret_store(),
        http_transports={"modal": httpx.MockTransport(handler)},
    )
    repo = app.state.repo
    _unlock_modal(repo)
    repo.set_local_estimated_used("modal_monthly_usd", 26.85)

    with TestClient(app) as client:
        j1 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "TTS_INFER",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "payload": {"text": "cross 27", "gpu_tier": "L4"},
            },
        ).json()
        assert j1["status"] == "COMPLETED"
        assert j1["selected_provider_id"] == "modal"
        assert j1["result"]["soft_cap_locked_after_call"] is True
        assert http_calls == 1
        assert repo.get_breaker("modal").state == BreakerState.SOFT_CAP_LOCKED
        assert any(
            a.provider_id == "modal" and a.severity == "CRITICAL" and a.category == "SOFT_CAP_LOCKED"
            for a in repo.list_alerts()
        )

        # Next job skips Modal automatically -> 0 additional HTTP calls
        j2 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "task_type": "TTS_INFER",
                "preferred_provider_id": "modal",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "max_budget_usd_equiv": 1.0,
                "payload": {"text": "after lock"},
            },
        ).json()
        assert j2["status"] == "COMPLETED"
        assert j2["selected_provider_id"] == "local_cpu"
        assert http_calls == 1


async def test_beam_quarantine_and_parity_http_402_zero_retry_failover(tmp_path: Path) -> None:
    db_path = tmp_path / "beam.db"
    http_calls = 0

    def beam_402(_: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(402, text="insufficient_credits")

    app = create_app(
        db_path=db_path,
        settings=_make_settings(tmp_path, db_path),
        register_adapters=True,
        secret_store=SecretStore(use_keyring=False, env_overrides={}),
        http_transports={"beam": httpx.MockTransport(beam_402)},
    )
    repo = app.state.repo
    default_beam: BeamCloudAdapter = app.state.adapters["beam"]
    provider = repo.get_provider("beam")
    assert provider is not None
    req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        task_type=TaskType.TTS_INFER,
        required_provider_id="beam",
        fallback_policy="STRICT_SINGLE_PROVIDER",
        payload={"text": "nope"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc:
        await default_beam.execute(provider, req, "job_b", "att_b")
    assert exc.value.reason_code == "PAID_GATED_DISABLED"
    assert http_calls == 0

    with TestClient(app) as client:
        assert client.post("/v1/jobs", json=req.model_dump(mode="json")).json()["status"] == "POLICY_REJECTED"
        assert (
            client.patch(
                "/v1/providers/beam/settings",
                json={"enabled": True, "portal_spend_limit_confirmed": True},
            ).status_code
            == 409
        )
        assert (
            client.post(
                "/v1/providers/beam/trip",
                json={"action": "reset", "founder_confirmed": True},
            ).status_code
            == 409
        )
    assert http_calls == 0

    # Isolated parity path HTTP 402 -> EXHAUSTED_STOPPED, strictly 1 attempt (0 retries), clean failover
    db2 = tmp_path / "beam_parity.db"
    parity_calls = 0

    def parity_402(_: httpx.Request) -> httpx.Response:
        nonlocal parity_calls
        parity_calls += 1
        return httpx.Response(402, text="insufficient_credits")

    app2 = create_app(
        db_path=db2,
        settings=_make_settings(tmp_path, db2),
        register_adapters=False,
        secret_store=_secret_store(),
    )
    repo2 = app2.state.repo
    repo2.update_studio_settings(strict_no_card_mode=False)
    repo2.update_provider_settings("beam", enabled=True, portal_spend_limit_confirmed=True)
    # Use direct adapter assertion for exact HTTP_402_EXHAUSTED subtype
    parity_adapter = BeamCloudAdapter(
        repo=repo2,
        metering=app2.state.metering,
        secret_store=_secret_store(),
        settings=_make_settings(tmp_path, db2),
        allow_verified_zero_dollar_plan=True,
        transport=httpx.MockTransport(parity_402),
    )
    provider2 = repo2.get_provider("beam")
    assert provider2 is not None
    with pytest.raises(AdapterExhaustedError) as exc402:
        await parity_adapter.execute(provider2, req, "job_p", "att_p")
    assert exc402.value.reason_code == "HTTP_402_EXHAUSTED"
    assert parity_calls == 1

    # Also verify router-level zero-retry EXHAUSTED_STOPPED + failover via a non-locked provider slot
    # using the real Beam parity adapter registered under workers_ai to exercise full GatewayRouter path
    parity_calls_router = 0

    def parity_402_router(_: httpx.Request) -> httpx.Response:
        nonlocal parity_calls_router
        parity_calls_router += 1
        return httpx.Response(402, text="insufficient_credits")

    router_parity_adapter = BeamCloudAdapter(
        repo=repo2,
        metering=app2.state.metering,
        secret_store=_secret_store(),
        settings=_make_settings(tmp_path, db2),
        allow_verified_zero_dollar_plan=True,
        transport=httpx.MockTransport(parity_402_router),
    )
    repo2.update_provider_settings("workers_ai", enabled=True, portal_spend_limit_confirmed=True)
    app2.state.router.register_runner("workers_ai", router_parity_adapter.execute)
    failover_job = await app2.state.router.submit_job(
        JobSubmitRequest(
            project_id="telugu-voice-studio",
            task_type=TaskType.LLM_FAST,
            preferred_provider_id="workers_ai",
            fallback_policy="FAILOVER_TO_LOCAL",
            payload={"prompt": "parity 402"},
        )
    )
    assert failover_job.status == "COMPLETED"
    assert failover_job.selected_provider_id in {"groq_free", "local_cpu"}
    assert parity_calls_router == 1
    assert repo2.get_breaker("workers_ai").state == BreakerState.EXHAUSTED_STOPPED
    assert repo2.get_breaker("workers_ai").last_error_code == "HTTP_402_EXHAUSTED"
    attempts = repo2.list_job_attempts(failover_job.job_id)
    assert len([a for a in attempts if a.provider_id == "workers_ai"]) == 1
