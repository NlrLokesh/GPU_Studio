"""Chaos & failover tests for breakers, zero-retry 402/soft-cap, kill switch, and security policies."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.breaker import CircuitBreakerService
from app.core.contracts import (
    AlertSeverity,
    BreakerState,
    ChaosFaultType,
    JobStatus,
    TelemetryEventType,
)
from app.core.ws_bus import TelemetryBus
from app.db.repositories import StudioRepository


def _unlock_modal(client: TestClient) -> None:
    r_studio = client.patch("/v1/settings/studio", json={"strict_no_card_mode": False})
    assert r_studio.status_code == 200
    r_modal = client.patch(
        "/v1/providers/modal/settings",
        json={"enabled": True, "portal_spend_limit_confirmed": True},
    )
    assert r_modal.status_code == 200
    assert r_modal.json()["settings"]["enabled"] is True


def test_modal_27_soft_cap_chaos_zero_retry_and_failover(
    client: TestClient,
    repo: StudioRepository,
    breaker: CircuitBreakerService,
    bus: TelemetryBus,
) -> None:
    _unlock_modal(client)

    # Inject Modal $27.00 soft-cap fault (with 3 hits to verify strictly 0 retries on Modal).
    r_inj = client.post(
        "/v1/chaos/inject",
        json={
            "provider_id": "modal",
            "fault_type": ChaosFaultType.SIMULATE_MODAL_27_CAP.value,
            "remaining_hits": 3,
            "error_message": "Simulated $27.00 Modal soft cap hit",
        },
    )
    assert r_inj.status_code == 200

    # Submit a job preferring Modal (priority_weight 80 puts Modal first anyway).
    r_job = client.post(
        "/v1/jobs",
        json={
            "project_id": "telugu-voice-studio",
            "lane": "LANE_A",
            "task_type": "TTS_INFER",
            "preferred_provider_id": "modal",
            "fallback_policy": "FAILOVER_TO_LOCAL",
            "payload": {"text": "Namaskaram"},
        },
    )
    assert r_job.status_code == 200
    job = r_job.json()

    # Job completes on healthy backup (workers_ai or local_cpu).
    assert job["status"] == JobStatus.COMPLETED.value
    assert job["selected_provider_id"] != "modal"

    # Strictly 1 attempt (0 retries) on modal.
    modal_attempts = [a for a in job["attempts"] if a["provider_id"] == "modal"]
    assert len(modal_attempts) == 1
    assert modal_attempts[0]["status"] == JobStatus.FAILED.value

    # Modal breaker immediately SOFT_CAP_LOCKED + requires_founder_ack + cannot auto-reset.
    modal_breaker = repo.get_breaker("modal")
    assert modal_breaker.state == BreakerState.SOFT_CAP_LOCKED.value
    assert modal_breaker.requires_founder_ack is True
    assert breaker.try_auto_reset("modal") is False

    # CRITICAL alert fired.
    crit_alerts = [
        a
        for a in repo.list_alerts()
        if a.provider_id == "modal" and a.severity == AlertSeverity.CRITICAL.value
    ]
    assert len(crit_alerts) >= 1
    assert any(a.category == "SOFT_CAP_LOCKED" for a in crit_alerts)

    # FAILOVER_TRIGGERED telemetry event emitted.
    failover_events = [
        e for e in bus.recent_events if e.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
    ]
    assert len(failover_events) >= 1
    assert failover_events[0].payload["from_provider_id"] == "modal"


def test_http_402_zero_retries_and_immediate_exhausted_failover(
    client: TestClient,
    repo: StudioRepository,
    breaker: CircuitBreakerService,
    bus: TelemetryBus,
) -> None:
    # Inject HTTP 402 with remaining_hits=5 to confirm router performs strictly 0 retries.
    r_inj = client.post(
        "/v1/chaos/inject",
        json={
            "provider_id": "workers_ai",
            "fault_type": ChaosFaultType.SIMULATE_HTTP_402.value,
            "remaining_hits": 5,
            "error_message": "HTTP 402 insufficient_credits",
        },
    )
    assert r_inj.status_code == 200

    r_job = client.post(
        "/v1/jobs",
        json={
            "project_id": "wave-back",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "preferred_provider_id": "workers_ai",
            "fallback_policy": "FAILOVER_TO_LOCAL",
            "payload": {"prompt": "Summarize"},
        },
    )
    assert r_job.status_code == 200
    job = r_job.json()

    assert job["status"] == JobStatus.COMPLETED.value
    assert job["selected_provider_id"] in {"groq_free", "gemini_free", "local_cpu"}

    # Strictly 1 attempt on workers_ai (0 retries).
    w_attempts = [a for a in job["attempts"] if a["provider_id"] == "workers_ai"]
    assert len(w_attempts) == 1
    assert w_attempts[0]["http_status"] == 402

    w_breaker = repo.get_breaker("workers_ai")
    assert w_breaker.state == BreakerState.EXHAUSTED_STOPPED.value
    assert w_breaker.requires_founder_ack is True
    assert breaker.try_auto_reset("workers_ai") is False

    crit_alerts = [
        a
        for a in repo.list_alerts()
        if a.provider_id == "workers_ai"
        and a.severity == AlertSeverity.CRITICAL.value
        and a.category == "EXHAUSTED_402"
    ]
    assert len(crit_alerts) == 1

    failover_events = [
        e for e in bus.recent_events if e.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
    ]
    assert len(failover_events) >= 1
    assert failover_events[0].payload["from_provider_id"] == "workers_ai"


def test_service_discontinued_halted_and_beam_permanent_lock(
    client: TestClient,
    repo: StudioRepository,
    breaker: CircuitBreakerService,
) -> None:
    # Inject SERVICE_DISCONTINUED on groq_free and trigger via job submission.
    r_inj = client.post(
        "/v1/chaos/inject",
        json={
            "provider_id": "groq_free",
            "fault_type": ChaosFaultType.SIMULATE_SERVICE_DISCONTINUED.value,
            "remaining_hits": 1,
            "error_message": "Free tier endpoint sunset",
        },
    )
    assert r_inj.status_code == 200

    r_job = client.post(
        "/v1/jobs",
        json={
            "project_id": "wave-back",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "preferred_provider_id": "groq_free",
            "payload": {"prompt": "hello"},
        },
    )
    assert r_job.status_code == 200
    assert r_job.json()["status"] == JobStatus.COMPLETED.value
    assert r_job.json()["selected_provider_id"] != "groq_free"

    g_breaker = repo.get_breaker("groq_free")
    assert g_breaker.state == BreakerState.SERVICE_DISCONTINUED_HALTED.value
    assert g_breaker.requires_founder_ack is True

    # Auto-reset strictly blocked.
    assert breaker.try_auto_reset("groq_free") is False

    # Reset with founder_confirmed=False -> 403.
    r_deny = client.post(
        "/v1/providers/groq_free/trip",
        json={"action": "reset", "founder_confirmed": False},
    )
    assert r_deny.status_code == 403
    assert repo.get_breaker("groq_free").state == BreakerState.SERVICE_DISCONTINUED_HALTED.value

    # Reset with founder_confirmed=True -> succeeds for non-beam provider.
    r_ok = client.post(
        "/v1/providers/groq_free/trip",
        json={"action": "reset", "founder_confirmed": True},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["state"] == BreakerState.HEALTHY.value

    # Beam remains permanently locked (409) even with founder_confirmed=True.
    assert breaker.try_auto_reset("beam") is False
    r_beam_reset = client.post(
        "/v1/providers/beam/trip",
        json={"action": "reset", "founder_confirmed": True},
    )
    assert r_beam_reset.status_code == 409
    assert "PAID_GATED_DISABLED" in r_beam_reset.json()["detail"]
    assert repo.get_breaker("beam").state == BreakerState.SERVICE_DISCONTINUED_HALTED.value


async def test_transient_failures_progression_and_recovery(
    client: TestClient,
    repo: StudioRepository,
    breaker: CircuitBreakerService,
) -> None:
    pid = "gemini_free"

    # Failure 1 (TIMEOUT) -> WARMING
    client.post(
        "/v1/chaos/inject",
        json={
            "provider_id": pid,
            "fault_type": ChaosFaultType.SIMULATE_TIMEOUT.value,
            "remaining_hits": 1,
        },
    )
    r1 = client.post(
        "/v1/jobs",
        json={
            "project_id": "wave-back",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "required_provider_id": pid,
            "fallback_policy": "STRICT_SINGLE_PROVIDER",
        },
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == JobStatus.FAILED.value
    assert repo.get_breaker(pid).state == BreakerState.WARMING.value

    # Success from WARMING recovers to HEALTHY.
    recovered1 = await breaker.record_success(pid)
    assert recovered1.state == BreakerState.HEALTHY.value
    assert recovered1.consecutive_failures == 0

    # Walk full progression: 1st -> WARMING, 2nd -> DEGRADED_SLOW, then recover from DEGRADED_SLOW.
    await breaker.record_transient_failure(pid, "TIMEOUT", "fail 1")
    assert repo.get_breaker(pid).state == BreakerState.WARMING.value
    await breaker.record_transient_failure(pid, "HTTP_500", "fail 2")
    assert repo.get_breaker(pid).state == BreakerState.DEGRADED_SLOW.value
    recovered2 = await breaker.record_success(pid)
    assert recovered2.state == BreakerState.HEALTHY.value

    # Walk to MANUAL_RESET_REQUIRED via 3 injected HTTP_500 faults.
    for _ in range(3):
        client.post(
            "/v1/chaos/inject",
            json={
                "provider_id": pid,
                "fault_type": ChaosFaultType.SIMULATE_HTTP_500.value,
                "remaining_hits": 1,
            },
        )
        client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "required_provider_id": pid,
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
            },
        )

    b_manual = repo.get_breaker(pid)
    assert b_manual.state == BreakerState.MANUAL_RESET_REQUIRED.value
    assert b_manual.requires_founder_ack is True

    # record_success() must NOT recover from MANUAL_RESET_REQUIRED.
    still_locked = await breaker.record_success(pid)
    assert still_locked.state == BreakerState.MANUAL_RESET_REQUIRED.value
    assert breaker.try_auto_reset(pid) is False


def test_global_kill_switch_blocks_cloud_and_allows_local_fallback(
    client: TestClient,
    bus: TelemetryBus,
) -> None:
    # Engage global kill switch.
    r_on = client.post(
        "/v1/settings/kill-switch",
        json={"engaged": True, "reason": "Emergency containment test"},
    )
    assert r_on.status_code == 200
    assert r_on.json()["global_kill_switch"] is True
    ks_events = [
        e for e in bus.recent_events if e.event_type == TelemetryEventType.KILL_SWITCH_CHANGED.value
    ]
    assert len(ks_events) == 1
    assert ks_events[0].payload["global_kill_switch"] is True

    # Cloud-only job must be BLOCKED_KILL_SWITCH (must NOT leak to local_cpu).
    r_cloud = client.post(
        "/v1/jobs",
        json={
            "project_id": "telugu-voice-studio",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "fallback_policy": "FAILOVER_CLOUD_ONLY",
        },
    )
    assert r_cloud.status_code == 200
    assert r_cloud.json()["status"] == JobStatus.BLOCKED_KILL_SWITCH.value
    assert r_cloud.json()["selected_provider_id"] is None

    # FAILOVER_TO_LOCAL job routes strictly to local_cpu.
    r_local = client.post(
        "/v1/jobs",
        json={
            "project_id": "telugu-voice-studio",
            "lane": "LANE_A",
            "task_type": "TTS_INFER",
            "fallback_policy": "FAILOVER_TO_LOCAL",
        },
    )
    assert r_local.status_code == 200
    assert r_local.json()["status"] == JobStatus.COMPLETED.value
    assert r_local.json()["selected_provider_id"] == "local_cpu"

    # Release kill switch -> cloud routing restored.
    r_off = client.post(
        "/v1/settings/kill-switch",
        json={"engaged": False, "reason": "All clear"},
    )
    assert r_off.status_code == 200
    assert r_off.json()["global_kill_switch"] is False

    r_restored = client.post(
        "/v1/jobs",
        json={
            "project_id": "telugu-voice-studio",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "fallback_policy": "FAILOVER_CLOUD_ONLY",
        },
    )
    assert r_restored.status_code == 200
    assert r_restored.json()["status"] == JobStatus.COMPLETED.value
    assert r_restored.json()["selected_provider_id"] != "local_cpu"


def test_end_to_end_privacy_commercial_and_tunnel_rejections(
    client: TestClient,
    repo: StudioRepository,
) -> None:
    # 1. PRIVATE_SENSITIVE targeting gemini_free -> POLICY_REJECTED with PRIVACY_POLICY_BLOCKED.
    r_priv = client.post(
        "/v1/jobs",
        json={
            "project_id": "telugu-voice-studio",
            "lane": "LANE_A",
            "task_type": "LLM_FAST",
            "privacy_level": "PRIVATE_SENSITIVE",
            "required_provider_id": "gemini_free",
            "fallback_policy": "STRICT_SINGLE_PROVIDER",
        },
    )
    assert r_priv.status_code == 200
    assert r_priv.json()["status"] == JobStatus.POLICY_REJECTED.value
    assert "PRIVACY_POLICY_BLOCKED" in r_priv.json()["error_message"]

    # 2. COMMERCIAL targeting kaggle -> POLICY_REJECTED with COMMERCIAL_POLICY_BLOCKED.
    r_comm = client.post(
        "/v1/jobs",
        json={
            "project_id": "3d-blender-studio",
            "lane": "LANE_B",
            "task_type": "BLENDER_RENDER",
            "commercial_flag": True,
            "required_provider_id": "kaggle",
            "fallback_policy": "STRICT_SINGLE_PROVIDER",
        },
    )
    assert r_comm.status_code == 200
    assert r_comm.json()["status"] == JobStatus.POLICY_REJECTED.value
    assert "COMMERCIAL_POLICY_BLOCKED" in r_comm.json()["error_message"]

    # 3. Banned tunnel (ngrok / cloudflared) on LANE_B -> POLICY_REJECTED + audit_logs + alert.
    for payload in (
        {"cmd": "ngrok http 7860"},
        {"cmd": "cloudflared tunnel --url http://localhost:8000"},
    ):
        r_tun = client.post(
            "/v1/jobs",
            json={
                "project_id": "3d-blender-studio",
                "lane": "LANE_B",
                "task_type": "TRAIN_JOB",
                "payload": payload,
            },
        )
        assert r_tun.status_code == 200
        assert r_tun.json()["status"] == JobStatus.POLICY_REJECTED.value
        assert "TUNNEL_BANNED" in r_tun.json()["error_message"]

    tunnel_audits = [a for a in repo.list_audit_logs() if a["action"] == "TUNNEL_BANNED_REJECTED"]
    assert len(tunnel_audits) == 2

    policy_audits = [a for a in repo.list_audit_logs() if a["action"] == "JOB_POLICY_REJECTED"]
    assert len(policy_audits) == 2

    sec_alerts = [a for a in repo.list_alerts() if a.category == "SECURITY_POLICY"]
    assert len(sec_alerts) == 4
