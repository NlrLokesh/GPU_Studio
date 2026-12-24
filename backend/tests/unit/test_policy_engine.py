"""Unit tests for all 7 stages of PolicyEngine and the static tunnel-ban scanner."""

from __future__ import annotations

import pytest

from app.core.contracts import (
    ExecutionMode,
    FallbackPolicy,
    JobSubmitRequest,
    LaneType,
    PrivacyLevel,
    TaskType,
)
from app.core.policy import PolicyEngine, scan_payload_for_banned_tunnels
from app.db.repositories import StudioRepository


async def test_private_sensitive_blocks_gemini_free(
    repo: StudioRepository, policy: PolicyEngine
) -> None:
    job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
        privacy_level=PrivacyLevel.PRIVATE_SENSITIVE,
    )
    allowed, decisions = await policy.select_candidates(job)
    allowed_ids = {p.provider_id for p in allowed}
    decision_map = {d.provider_id: d for d in decisions}

    assert "gemini_free" not in allowed_ids
    assert decision_map["gemini_free"].allowed is False
    assert decision_map["gemini_free"].stage == "COMMERCIAL_AND_PRIVACY"
    assert decision_map["gemini_free"].reason_code == "PRIVACY_POLICY_BLOCKED"

    # Private-capable providers still pass.
    assert "workers_ai" in allowed_ids
    assert "groq_free" in allowed_ids
    assert "local_cpu" in allowed_ids


async def test_commercial_flag_blocks_kaggle(repo: StudioRepository, policy: PolicyEngine) -> None:
    job = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_B,
        task_type=TaskType.BLENDER_RENDER,
        commercial_flag=True,
    )
    allowed, decisions = await policy.select_candidates(job)
    allowed_ids = {p.provider_id for p in allowed}
    decision_map = {d.provider_id: d for d in decisions}

    assert "kaggle" not in allowed_ids
    assert decision_map["kaggle"].allowed is False
    assert decision_map["kaggle"].stage == "COMMERCIAL_AND_PRIVACY"
    assert decision_map["kaggle"].reason_code == "COMMERCIAL_POLICY_BLOCKED"
    assert "colab" in allowed_ids


@pytest.mark.parametrize(
    ("pattern_name", "payload"),
    [
        ("ngrok_value", {"cmd": "ngrok http 8000"}),
        ("pyngrok_import", {"setup": {"pip": ["pyngrok==7.0"]}}),
        ("cloudflared_nested", {"steps": [{"run": "CLOUDFLARED tunnel --url localhost:7860"}]}),
        ("trycloudflare_url", {"callback": "https://abc-xyz.trycloudflare.com/api"}),
        ("localtunnel_value", {"args": ["npx", "localtunnel"]}),
        ("lt_port_flag", {"script": "lt --port 8080 --subdomain test"}),
        ("banned_key_name", {"ngrok_auth_token": "redacted"}),
    ],
)
async def test_tunnel_ban_scanner_and_lane_b_rejection(
    repo: StudioRepository, policy: PolicyEngine, pattern_name: str, payload: dict
) -> None:
    assert scan_payload_for_banned_tunnels(payload) is not None

    job = JobSubmitRequest(
        project_id="3d-blender-studio",
        lane=LaneType.LANE_B,
        task_type=TaskType.TRAIN_JOB,
        fallback_policy=FallbackPolicy.FAILOVER_CLOUD_ONLY,
        payload=payload,
    )
    allowed, decisions = await policy.select_candidates(job)
    decision_map = {d.provider_id: d for d in decisions}

    for pid in ("kaggle", "colab"):
        assert decision_map[pid].allowed is False, f"{pattern_name} should block {pid}"
        assert decision_map[pid].stage == "SECURITY_RULES"
        assert decision_map[pid].reason_code == "TUNNEL_BANNED"
    assert allowed == []


def test_tunnel_ban_scanner_clean_payload() -> None:
    clean = {
        "script": "python train.py --epochs 3",
        "artifacts": ["output/model.safetensors"],
        "nested": {"mode": "offline", "retry": 0},
    }
    assert scan_payload_for_banned_tunnels(clean) is None


async def test_sunset_watchlist_never_routed(repo: StudioRepository, policy: PolicyEngine) -> None:
    watchlist_ids = ("sagemaker_studio_lab", "lightning_ai_free", "paperspace_gradient_free")
    # Even if someone forced enabled=1 directly in DB, SUNSET_WATCHLIST remains blocked.
    for pid in watchlist_ids:
        repo.update_provider_settings(pid, enabled=True)

    job = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
    )
    allowed, decisions = await policy.select_candidates(job)
    allowed_ids = {p.provider_id for p in allowed}
    decision_map = {d.provider_id: d for d in decisions}

    for pid in watchlist_ids:
        assert pid not in allowed_ids
        assert decision_map[pid].allowed is False
        assert decision_map[pid].reason_code == "SUNSET_WATCHLIST_BLOCKED"


async def test_hf_zerogpu_blocked_from_fanout_and_non_demo(
    repo: StudioRepository, policy: PolicyEngine
) -> None:
    repo.update_provider_settings("hf_zerogpu", enabled=True)
    studio_settings = repo.get_studio_settings()
    hf = repo.get_provider("hf_zerogpu")
    assert hf is not None

    # Blocked from PARALLEL_FANOUT even on DEMO_VIEW
    fanout_job = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.DEMO_ONLY,
        execution_mode=ExecutionMode.PARALLEL_FANOUT,
        task_type=TaskType.DEMO_VIEW,
    )
    dec_fanout = await policy.evaluate_provider(hf, fanout_job, studio_settings)
    assert dec_fanout.allowed is False
    assert dec_fanout.stage == "SECURITY_RULES"
    assert dec_fanout.reason_code == "ZEROGPU_DEMO_ONLY"

    # Blocked from non-DEMO_VIEW tasks even in SINGLE_FASTEST
    non_demo_job = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.DEMO_ONLY,
        execution_mode=ExecutionMode.SINGLE_FASTEST,
        task_type=TaskType.LLM_FAST,
    )
    dec_non_demo = await policy.evaluate_provider(hf, non_demo_job, studio_settings)
    assert dec_non_demo.allowed is False
    assert dec_non_demo.stage == "SECURITY_RULES"
    assert dec_non_demo.reason_code == "ZEROGPU_DEMO_ONLY"

    # Allowed for single DEMO_VIEW
    demo_job = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.DEMO_ONLY,
        execution_mode=ExecutionMode.SINGLE_FASTEST,
        task_type=TaskType.DEMO_VIEW,
    )
    dec_demo = await policy.evaluate_provider(hf, demo_job, studio_settings)
    assert dec_demo.allowed is True


@pytest.mark.parametrize(
    "payload",
    [
        {"region": "us-east-1"},
        {"modal_region": "eu-west-1"},
        {"pin_region": "ap-south-1"},
        {"config": {"Modal_Region": "us-west-2"}},
    ],
)
async def test_modal_region_pinning_rejected(
    repo: StudioRepository, policy: PolicyEngine, payload: dict
) -> None:
    # Unlock Bucket 2 cleanly so evaluation reaches SECURITY_RULES.
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings("modal", enabled=True, portal_spend_limit_confirmed=True)
    studio_settings = repo.get_studio_settings()
    modal = repo.get_provider("modal")
    assert modal is not None

    job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.TTS_INFER,
        payload=payload,
    )
    decision = await policy.evaluate_provider(modal, job, studio_settings)
    assert decision.allowed is False
    assert decision.stage == "SECURITY_RULES"
    assert decision.reason_code == "MODAL_REGION_PINNING_BLOCKED"


async def test_bucket2_blocked_until_no_card_off_and_portal_confirmed(
    repo: StudioRepository, policy: PolicyEngine
) -> None:
    # Force enabled=True directly in DB to verify policy stage still blocks both gates.
    repo.update_provider_settings("modal", enabled=True, portal_spend_limit_confirmed=False)
    repo.update_provider_settings("cloudflare_r2", enabled=True, portal_spend_limit_confirmed=False)

    lane_a_job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.TTS_INFER,
    )
    storage_job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.STORAGE,
        task_type=TaskType.STORAGE_OP,
    )

    # Gate 1: strict_no_card_mode=True blocks both Bucket 2 providers.
    studio_locked = repo.get_studio_settings()
    assert studio_locked.strict_no_card_mode is True
    modal = repo.get_provider("modal")
    r2 = repo.get_provider("cloudflare_r2")
    assert modal is not None and r2 is not None

    dec_m1 = await policy.evaluate_provider(modal, lane_a_job, studio_locked)
    dec_r1 = await policy.evaluate_provider(r2, storage_job, studio_locked)
    assert dec_m1.allowed is False and dec_m1.reason_code == "STRICT_NO_CARD_MODE_LOCKED"
    assert dec_r1.allowed is False and dec_r1.reason_code == "STRICT_NO_CARD_MODE_LOCKED"

    # Gate 2: strict_no_card_mode=False, portal_spend_limit_confirmed=False still blocks.
    repo.update_studio_settings(strict_no_card_mode=False)
    studio_open = repo.get_studio_settings()
    dec_m2 = await policy.evaluate_provider(modal, lane_a_job, studio_open)
    dec_r2 = await policy.evaluate_provider(r2, storage_job, studio_open)
    assert dec_m2.allowed is False and dec_m2.reason_code == "PORTAL_SPEND_LIMIT_UNCONFIRMED"
    assert dec_r2.allowed is False and dec_r2.reason_code == "PORTAL_SPEND_LIMIT_UNCONFIRMED"

    # Both unlocked -> ALLOWED!
    repo.update_provider_settings("modal", portal_spend_limit_confirmed=True)
    repo.update_provider_settings("cloudflare_r2", portal_spend_limit_confirmed=True)
    modal_ok = repo.get_provider("modal")
    r2_ok = repo.get_provider("cloudflare_r2")
    assert modal_ok is not None and r2_ok is not None

    assert (await policy.evaluate_provider(modal_ok, lane_a_job, studio_open)).allowed is True
    assert (await policy.evaluate_provider(r2_ok, storage_job, studio_open)).allowed is True


async def test_beam_permanently_blocked_even_when_unlocked(
    repo: StudioRepository, policy: PolicyEngine
) -> None:
    repo.update_studio_settings(strict_no_card_mode=False)
    repo.update_provider_settings("beam", enabled=True, portal_spend_limit_confirmed=True)
    studio_open = repo.get_studio_settings()
    beam = repo.get_provider("beam")
    assert beam is not None

    job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.TTS_INFER,
    )
    decision = await policy.evaluate_provider(beam, job, studio_open)
    assert decision.allowed is False
    assert decision.stage == "BUCKET_AND_PORTAL_GATE"
    assert decision.reason_code == "PAID_GATED_DISABLED"


async def test_failover_cloud_only_excludes_local_cpu(
    repo: StudioRepository, policy: PolicyEngine
) -> None:
    job = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
        fallback_policy=FallbackPolicy.FAILOVER_CLOUD_ONLY,
    )
    allowed, decisions = await policy.select_candidates(job)
    allowed_ids = {p.provider_id for p in allowed}
    decision_map = {d.provider_id: d for d in decisions}

    assert "local_cpu" not in allowed_ids
    assert decision_map["local_cpu"].allowed is False
    assert decision_map["local_cpu"].stage == "CAPABILITY_MATCH"
    assert decision_map["local_cpu"].reason_code == "LOCAL_FALLBACK_DISABLED"
    assert "workers_ai" in allowed_ids
