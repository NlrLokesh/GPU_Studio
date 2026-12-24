"""Unit tests for Modal 2026 cost metering, soft-cap lock, provenance badges, and recalibration."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.contracts import (
    MODAL_RATES_USD_PER_SEC,
    AlertSeverity,
    BreakerState,
    ProvenanceBadge,
    TelemetryEventType,
)
from app.core.metering import MeteringService
from app.core.ws_bus import TelemetryBus
from app.db.repositories import StudioRepository


def test_modal_2026_exact_rates_and_safety_cushion() -> None:
    expected_rates = {
        "T4": 0.000164,
        "L4": 0.000206,
        "A10": 0.000275,
        "A100_40G": 0.000608,
        "A100_80G": 0.000747,
        "H100": 0.001192,
        "CPU": 0.0000131,
        "RAM_GIB": 0.00000222,
    }
    assert expected_rates == MODAL_RATES_USD_PER_SEC

    # 100s A10 + 100s of 2 CPU + 100s of 4 GiB RAM with 1.15x cushion
    raw_expected = 0.000275 * 100 + 0.0000131 * 2 * 100 + 0.00000222 * 4 * 100
    billed_expected = raw_expected * 1.15
    raw_usd, billed_usd = MeteringService.calculate_modal_cost(
        "A10",
        gpu_seconds=100.0,
        cpu_cores=2.0,
        cpu_seconds=100.0,
        ram_gib=4.0,
        ram_seconds=100.0,
        safety_multiplier=1.15,
    )
    assert raw_usd == pytest.approx(round(raw_expected, 6), rel=1e-6)
    assert billed_usd == pytest.approx(round(billed_expected, 6), rel=1e-6)

    with pytest.raises(ValueError, match="Unknown Modal GPU tier"):
        MeteringService.calculate_modal_cost("RTX_9090", gpu_seconds=10.0)


async def test_cost_ledger_warning_once_and_soft_cap_lock(
    repo: StudioRepository, metering: MeteringService, bus: TelemetryBus
) -> None:
    # 1. Record $15.00 raw -> $17.25 billed (below 80% = $24.00)
    q1 = await metering.record_usage(
        provider_id="modal",
        quota_id="modal_monthly_usd",
        raw_quantity=15.0,
        unit="usd",
        notes="Batch 1",
    )
    assert q1.effective_used == pytest.approx(17.25, rel=1e-4)
    assert len(repo.list_cost_ledger(provider_id="modal")) == 1
    assert len(repo.list_alerts()) == 0

    # 2. Cross 80% warning ($24.00) but stay below soft stop ($27.00): raw $6.50 * 1.15 = $7.475 -> $24.725
    q2 = await metering.record_usage(
        provider_id="modal",
        quota_id="modal_monthly_usd",
        raw_quantity=6.5,
        unit="usd",
        notes="Batch 2 warning crossing",
    )
    assert q2.effective_used == pytest.approx(24.725, rel=1e-4)
    warnings = [a for a in repo.list_alerts() if a.category == "QUOTA_WARNING"]
    assert len(warnings) == 1
    assert warnings[0].severity == AlertSeverity.WARNING.value

    # 3. Additional usage still between 80% and $27.00 must NOT duplicate warning alert.
    q3 = await metering.record_usage(
        provider_id="modal",
        quota_id="modal_monthly_usd",
        raw_quantity=1.0,
        unit="usd",
        notes="Batch 3 still below soft cap",
    )
    assert q3.effective_used == pytest.approx(25.875, rel=1e-4)
    warnings_after = [a for a in repo.list_alerts() if a.category == "QUOTA_WARNING"]
    assert len(warnings_after) == 1

    # 4. Cross soft_stop_limit ($27.00): raw $1.50 * 1.15 = $1.725 -> $27.60
    q4 = await metering.record_usage(
        provider_id="modal",
        quota_id="modal_monthly_usd",
        raw_quantity=1.5,
        unit="usd",
        notes="Batch 4 hits soft cap",
    )
    assert q4.effective_used == pytest.approx(27.60, rel=1e-4)
    assert len(repo.list_cost_ledger(provider_id="modal")) == 4

    modal_breaker = repo.get_breaker("modal")
    assert modal_breaker.state == BreakerState.SOFT_CAP_LOCKED.value
    assert modal_breaker.requires_founder_ack is True

    crit_alerts = [a for a in repo.list_alerts() if a.category == "SOFT_CAP_LOCKED"]
    assert len(crit_alerts) == 1
    assert crit_alerts[0].severity == AlertSeverity.CRITICAL.value

    event_types = [e.event_type for e in bus.recent_events if e.provider_id == "modal"]
    assert TelemetryEventType.PROVIDER_STATE_CHANGED.value in event_types
    assert TelemetryEventType.QUOTA_UPDATED.value in event_types


def test_honest_provenance_badges(repo: StudioRepository) -> None:
    modal = repo.get_provider("modal")
    assert modal is not None
    assert modal.data_source_badge == ProvenanceBadge.LOCAL_ESTIMATE.value
    assert modal.quotas[0].provenance_badge == ProvenanceBadge.LOCAL_ESTIMATE.value

    groq = repo.get_provider("groq_free")
    assert groq is not None
    assert groq.data_source_badge == ProvenanceBadge.LIVE_PROVIDER_API.value
    # Before any live API response is stored, quota bucket honestly shows LOCAL_ESTIMATE.
    assert groq.quotas[0].provenance_badge == ProvenanceBadge.LOCAL_ESTIMATE.value

    updated_q = repo.set_live_api_remaining("groq_daily_requests", 842.0)
    assert updated_q.provenance_badge == ProvenanceBadge.LIVE_PROVIDER_API.value
    assert updated_q.live_api_remaining == 842.0


def test_recalibrate_endpoint_and_soft_cap_founder_ack(
    client: TestClient, repo: StudioRepository
) -> None:
    # First push modal to soft-cap lock via recalibration at $28.50.
    resp_high = client.post(
        "/v1/providers/modal/recalibrate",
        json={
            "quota_id": "modal_monthly_usd",
            "observed_used": 28.50,
            "notes": "Portal shows $28.50 spent",
            "actor": "founder",
        },
    )
    assert resp_high.status_code == 200
    body_high = resp_high.json()
    assert body_high["quota"]["provenance_badge"] == ProvenanceBadge.OPERATOR_VERIFIED.value
    assert body_high["quota"]["effective_used"] == 28.50
    assert body_high["breaker"]["state"] == BreakerState.SOFT_CAP_LOCKED.value

    modal = repo.get_provider("modal")
    assert modal is not None
    assert modal.data_source_badge == ProvenanceBadge.OPERATOR_VERIFIED.value

    audits = [a for a in repo.list_audit_logs() if a["action"] == "QUOTA_RECALIBRATED"]
    assert len(audits) == 1
    assert audits[0]["target_id"] == "modal_monthly_usd"
    assert audits[0]["detail"]["observed_used"] == 28.50

    # Recalibrate below soft cap with reset_soft_cap_if_below=True & founder_confirmed=False -> stays locked.
    resp_unconfirmed = client.post(
        "/v1/providers/modal/recalibrate",
        json={
            "quota_id": "modal_monthly_usd",
            "observed_used": 12.00,
            "notes": "Portal shows $12.00 after credit adjustment",
            "reset_soft_cap_if_below": True,
            "founder_confirmed": False,
        },
    )
    assert resp_unconfirmed.status_code == 200
    assert resp_unconfirmed.json()["breaker"]["state"] == BreakerState.SOFT_CAP_LOCKED.value

    # Now with founder_confirmed=True -> unlocks back to HEALTHY.
    resp_confirmed = client.post(
        "/v1/providers/modal/recalibrate",
        json={
            "quota_id": "modal_monthly_usd",
            "observed_used": 12.00,
            "notes": "Founder verified $12.00 in Modal portal",
            "reset_soft_cap_if_below": True,
            "founder_confirmed": True,
        },
    )
    assert resp_confirmed.status_code == 200
    assert resp_confirmed.json()["breaker"]["state"] == BreakerState.HEALTHY.value
    assert resp_confirmed.json()["quota"]["provenance_badge"] == ProvenanceBadge.OPERATOR_VERIFIED.value
