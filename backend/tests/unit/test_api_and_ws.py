"""Unit/integration tests for REST endpoints and live WebSocket telemetry."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.contracts import JobStatus, ProvenanceBadge, TelemetryEventType
from app.db.repositories import StudioRepository


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["db_journal_mode"].lower() == "wal"
    assert isinstance(data["blender_53_detected"], bool)
    assert data["strict_no_card_mode"] is True
    assert data["global_kill_switch"] is False
    assert data["active_providers_count"] > 0


def test_list_providers_endpoint(client: TestClient) -> None:
    resp = client.get("/v1/providers")
    assert resp.status_code == 200
    providers = resp.json()
    assert len(providers) == 15
    ids = {p["provider_id"] for p in providers}
    assert {"modal", "cloudflare_r2", "beam", "workers_ai", "groq_free", "gemini_free", "local_cpu"} <= ids
    for p in providers:
        assert p["data_source_badge"] in {b.value for b in ProvenanceBadge}
        assert "settings" in p
        assert "breaker" in p
        assert "quotas" in p


def test_patch_provider_settings_guardrails(client: TestClient) -> None:
    # Beam permanently locked -> 409
    r_beam = client.patch("/v1/providers/beam/settings", json={"enabled": True})
    assert r_beam.status_code == 409
    assert "PAID_GATED_DISABLED" in r_beam.json()["detail"]

    # SUNSET_WATCHLIST -> 403
    for pid in ("sagemaker_studio_lab", "lightning_ai_free", "paperspace_gradient_free"):
        r_watch = client.patch(f"/v1/providers/{pid}/settings", json={"enabled": True})
        assert r_watch.status_code == 403

    # Bucket 2 blocked while strict_no_card_mode=True -> 403
    for pid in ("modal", "cloudflare_r2"):
        r_strict = client.patch(
            f"/v1/providers/{pid}/settings",
            json={"enabled": True, "portal_spend_limit_confirmed": True},
        )
        assert r_strict.status_code == 403
        assert "STRICT_NO_CARD_MODE_LOCKED" in r_strict.json()["detail"]

    # Disable strict_no_card_mode -> still blocked until portal_spend_limit_confirmed=True
    r_studio = client.patch("/v1/settings/studio", json={"strict_no_card_mode": False})
    assert r_studio.status_code == 200
    assert r_studio.json()["strict_no_card_mode"] is False

    for pid in ("modal", "cloudflare_r2"):
        r_unconf = client.patch(f"/v1/providers/{pid}/settings", json={"enabled": True})
        assert r_unconf.status_code == 403
        assert "PORTAL_SPEND_LIMIT_UNCONFIRMED" in r_unconf.json()["detail"]

    # Confirmed + strict_no_card_mode=False -> succeeds!
    r_modal_ok = client.patch(
        "/v1/providers/modal/settings",
        json={"enabled": True, "portal_spend_limit_confirmed": True},
    )
    assert r_modal_ok.status_code == 200
    assert r_modal_ok.json()["settings"]["enabled"] is True

    # Beam STILL 409 even with strict_no_card_mode=False + confirmed=True
    r_beam_still = client.patch(
        "/v1/providers/beam/settings",
        json={"enabled": True, "portal_spend_limit_confirmed": True},
    )
    assert r_beam_still.status_code == 409


def test_jobs_submit_get_and_idempotency(client: TestClient) -> None:
    payload = {
        "project_id": "telugu-voice-studio",
        "lane": "LANE_A",
        "task_type": "LLM_FAST",
        "privacy_level": "PUBLIC",
        "idempotency_key": "idem-pytest-001",
        "payload": {"prompt": "Hello world"},
    }
    r1 = client.post("/v1/jobs", json=payload)
    assert r1.status_code == 200
    job1 = r1.json()
    assert job1["status"] == JobStatus.COMPLETED.value
    assert job1["selected_provider_id"] is not None
    assert len(job1["attempts"]) == 1

    # Duplicate idempotency key returns identical job without extra attempts.
    r2 = client.post("/v1/jobs", json=payload)
    assert r2.status_code == 200
    job2 = r2.json()
    assert job2["job_id"] == job1["job_id"]
    assert len(job2["attempts"]) == 1

    # Fetch by ID
    r_get = client.get(f"/v1/jobs/{job1['job_id']}")
    assert r_get.status_code == 200
    assert r_get.json()["job_id"] == job1["job_id"]

    assert client.get("/v1/jobs/job_nonexistent").status_code == 404


def test_fanout_confirmation_preview_gate(client: TestClient) -> None:
    # > 10 shards with confirmed=False -> PREVIEW_REQUIRED
    eleven_shards = [{"frame": i} for i in range(11)]
    r_shards = client.post(
        "/v1/fanout",
        json={
            "project_id": "3d-blender-studio",
            "task_type": "BLENDER_RENDER",
            "lane": "LANE_A",
            "shards": eleven_shards,
            "confirmed": False,
        },
    )
    assert r_shards.status_code == 200
    b_shards = r_shards.json()
    assert b_shards["status"] == JobStatus.PREVIEW_REQUIRED.value
    assert b_shards["requires_confirmation"] is True
    assert b_shards["shard_count"] == 11
    assert b_shards["shards"] == []

    # estimated_usd_equiv > 1.00 with confirmed=False -> PREVIEW_REQUIRED
    r_usd = client.post(
        "/v1/fanout",
        json={
            "project_id": "3d-blender-studio",
            "task_type": "BLENDER_RENDER",
            "lane": "LANE_A",
            "estimated_usd_per_shard": 0.40,
            "shards": [{"frame": 1}, {"frame": 2}, {"frame": 3}],
            "confirmed": False,
        },
    )
    assert r_usd.status_code == 200
    b_usd = r_usd.json()
    assert b_usd["status"] == JobStatus.PREVIEW_REQUIRED.value
    assert b_usd["requires_confirmation"] is True
    assert b_usd["estimated_usd_equiv"] == 1.2

    # confirmed=True executes concurrently with PARALLEL_FANOUT speed label.
    r_exec = client.post(
        "/v1/fanout",
        json={
            "project_id": "3d-blender-studio",
            "task_type": "BLENDER_RENDER",
            "lane": "LANE_A",
            "shards": eleven_shards,
            "confirmed": True,
        },
    )
    assert r_exec.status_code == 200
    b_exec = r_exec.json()
    assert b_exec["status"] == JobStatus.COMPLETED.value
    assert b_exec["requires_confirmation"] is False
    assert b_exec["execution_mode"] == "PARALLEL_FANOUT"
    assert "PARALLEL_FANOUT" in b_exec["speed_label"]
    assert len(b_exec["shards"]) == 11
    assert all(s["status"] == JobStatus.COMPLETED.value for s in b_exec["shards"])

    # hf_zerogpu explicitly blocked from fanout
    r_hf = client.post(
        "/v1/fanout",
        json={
            "project_id": "wave-back",
            "task_type": "DEMO_VIEW",
            "lane": "DEMO_ONLY",
            "preferred_provider_id": "hf_zerogpu",
            "shards": [{"idx": 1}],
            "confirmed": True,
        },
    )
    assert r_hf.status_code == 200
    assert r_hf.json()["status"] == JobStatus.POLICY_REJECTED.value


def test_alerts_and_ack(client: TestClient) -> None:
    # Engage kill switch to generate a durable alert.
    r_ks = client.post("/v1/settings/kill-switch", json={"engaged": True, "reason": "Test alert"})
    assert r_ks.status_code == 200

    alerts = client.get("/v1/alerts?unacked_only=true").json()
    assert len(alerts) == 1
    alert_id = alerts[0]["alert_id"]
    assert alerts[0]["acknowledged"] is False

    r_ack = client.post(f"/v1/alerts/{alert_id}/ack")
    assert r_ack.status_code == 200
    assert r_ack.json()["acknowledged"] is True

    assert client.get("/v1/alerts?unacked_only=true").json() == []
    assert len(client.get("/v1/alerts").json()) == 1
    assert client.post("/v1/alerts/alt_missing/ack").status_code == 404


def test_vault_list_and_prune_preserves_pinned(client: TestClient, repo: StudioRepository) -> None:
    past = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    future = (datetime.now(UTC) + timedelta(days=7)).isoformat()

    repo.insert_vault_object(
        object_key="tmp/expired-render.exr",
        storage_backend="local_cas",
        bucket_name="studio-local",
        project_id="3d-blender-studio",
        object_type="render_temp",
        size_bytes=2048,
        sha256="a" * 64,
        pinned=False,
        expires_at=past,
    )
    repo.insert_vault_object(
        object_key="models/pinned-expired.bin",
        storage_backend="local_cas",
        bucket_name="studio-local",
        project_id="telugu-voice-studio",
        object_type="checkpoint",
        size_bytes=4096,
        sha256="b" * 64,
        pinned=True,
        expires_at=past,
    )
    repo.insert_vault_object(
        object_key="renders/active.png",
        storage_backend="local_cas",
        bucket_name="studio-local",
        project_id="3d-blender-studio",
        object_type="render_final",
        size_bytes=1024,
        sha256="c" * 64,
        pinned=False,
        expires_at=future,
    )

    objs = client.get("/v1/vault/objects").json()
    assert len(objs) == 3

    # Dry run reports expired unpinned only without deleting.
    r_dry = client.post("/v1/vault/prune", json={"dry_run": True})
    assert r_dry.status_code == 200
    assert r_dry.json()["pruned_keys"] == ["tmp/expired-render.exr"]
    assert r_dry.json()["reclaimed_bytes"] == 2048
    assert len(client.get("/v1/vault/objects").json()) == 3

    # Real prune removes only expired unpinned; pinned object is preserved!
    r_real = client.post("/v1/vault/prune", json={"dry_run": False})
    assert r_real.status_code == 200
    assert r_real.json()["pruned_count"] == 1
    assert r_real.json()["pruned_keys"] == ["tmp/expired-render.exr"]

    remaining_keys = {o["object_key"] for o in client.get("/v1/vault/objects").json()}
    assert remaining_keys == {"models/pinned-expired.bin", "renders/active.png"}


def test_projects_and_api_keys_endpoints(client: TestClient, repo: StudioRepository) -> None:
    r_proj = client.get("/v1/projects")
    assert r_proj.status_code == 200
    assert {p["project_id"] for p in r_proj.json()} == {
        "telugu-voice-studio",
        "3d-blender-studio",
        "wave-back",
    }

    r_create = client.post(
        "/v1/projects/wave-back/keys",
        json={"label": "ci-runner", "scopes": ["jobs:submit"]},
    )
    assert r_create.status_code == 201
    created = r_create.json()
    raw_key = created["raw_api_key"]
    key_id = created["key_id"]
    assert hashlib.sha256(raw_key.encode("utf-8")).hexdigest() != raw_key

    r_list = client.get("/v1/projects/wave-back/keys")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1
    assert "raw_api_key" not in r_list.json()[0]
    assert "key_hash" not in r_list.json()[0]

    r_revoke = client.post(f"/v1/projects/wave-back/keys/{key_id}/revoke")
    assert r_revoke.status_code == 200
    assert r_revoke.json()["revoked"] is True

    # Ensure audit log recorded create + revoke without raw key.
    audits = repo.list_audit_logs()
    actions = {a["action"] for a in audits}
    assert {"PROJECT_KEY_CREATED", "PROJECT_KEY_REVOKED"} <= actions
    assert all(raw_key not in str(a["detail"]) for a in audits)


def test_websocket_receives_live_telemetry_events(client: TestClient) -> None:
    with client.websocket_connect("/ws/telemetry") as ws:
        # 1. Kill switch emits ALERT_FIRED + KILL_SWITCH_CHANGED
        r_ks = client.post("/v1/settings/kill-switch", json={"engaged": True, "reason": "WS test"})
        assert r_ks.status_code == 200
        ev_alert = ws.receive_json()
        ev_ks = ws.receive_json()
        assert {ev_alert["event_type"], ev_ks["event_type"]} == {
            TelemetryEventType.ALERT_FIRED.value,
            TelemetryEventType.KILL_SWITCH_CHANGED.value,
        }

        # Release kill switch so subsequent job runs on cloud.
        client.post("/v1/settings/kill-switch", json={"engaged": False, "reason": "WS release"})
        ws.receive_json()
        ws.receive_json()

        # 2. Provider settings update emits PROVIDER_STATE_CHANGED
        r_patch = client.patch("/v1/providers/groq_free/settings", json={"priority_weight": 95})
        assert r_patch.status_code == 200
        ev_prov = ws.receive_json()
        assert ev_prov["event_type"] == TelemetryEventType.PROVIDER_STATE_CHANGED.value
        assert ev_prov["provider_id"] == "groq_free"

        # 3. Job submission emits JOB_UPDATE events
        r_job = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "payload": {"prompt": "hi"},
            },
        )
        assert r_job.status_code == 200
        ev_job_1 = ws.receive_json()
        ev_job_2 = ws.receive_json()
        assert ev_job_1["event_type"] == TelemetryEventType.JOB_UPDATE.value
        assert ev_job_2["event_type"] == TelemetryEventType.JOB_UPDATE.value
        assert ev_job_2["payload"]["status"] == JobStatus.COMPLETED.value
