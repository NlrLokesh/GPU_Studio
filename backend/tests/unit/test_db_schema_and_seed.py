"""Unit tests verifying SQLite WAL mode, 13-table schema, idempotent seeding, and SHA-256 key storage."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from app.config import Settings
from app.core.contracts import ArtifactBackend, BreakerState, BucketType
from app.db.database import get_connection, init_db
from app.db.repositories import StudioRepository

EXPECTED_TABLES: set[str] = {
    "providers",
    "provider_settings",
    "studio_settings",
    "quota_buckets",
    "cost_ledger",
    "circuit_breakers",
    "alerts",
    "projects",
    "project_api_keys",
    "jobs",
    "job_attempts",
    "r2_objects",
    "audit_logs",
}

EXPECTED_ZERO_CARD: set[str] = {
    "local_cpu",
    "local_cas",
    "b2_private",
    "workers_ai",
    "groq_free",
    "gemini_free",
    "kaggle",
    "colab",
    "hf_zerogpu",
}

EXPECTED_CARD_VERIFIED: set[str] = {
    "modal",
    "cloudflare_r2",
    "beam",
}

EXPECTED_SUNSET_WATCHLIST: set[str] = {
    "sagemaker_studio_lab",
    "lightning_ai_free",
    "paperspace_gradient_free",
}


def test_sqlite_wal_mode_and_foreign_keys(repo: StudioRepository) -> None:
    assert repo.get_journal_mode().lower() == "wal"
    with get_connection(repo.db_path) as conn:
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()
        assert fk is not None and int(fk[0]) == 1


def test_all_13_tables_exist(repo: StudioRepository) -> None:
    tables = set(repo.list_table_names())
    assert tables == EXPECTED_TABLES
    assert len(tables) == 13


def test_default_studio_settings(repo: StudioRepository) -> None:
    settings = repo.get_studio_settings()
    assert settings.strict_no_card_mode is True
    assert settings.global_kill_switch is False
    assert settings.windows_toast_enabled is True
    assert settings.active_artifact_backend == ArtifactBackend.LOCAL_CAS.value


def test_seeded_projects(repo: StudioRepository) -> None:
    projects = {p.project_id: p for p in repo.list_projects()}
    assert set(projects.keys()) == {
        "telugu-voice-studio",
        "3d-blender-studio",
        "wave-back",
    }
    assert all(p.active is True for p in projects.values())


def test_beam_permanently_locked_seed(repo: StudioRepository) -> None:
    beam = repo.get_provider("beam")
    assert beam is not None
    assert beam.bucket == BucketType.CARD_VERIFIED.value
    assert beam.settings.enabled is False
    assert beam.settings.portal_spend_limit_confirmed is False
    assert beam.breaker.state == BreakerState.SERVICE_DISCONTINUED_HALTED.value
    assert beam.breaker.last_error_code == "PAID_GATED_DISABLED"
    assert beam.breaker.requires_founder_ack is True
    assert beam.locked_reason == "PAID_GATED_DISABLED"


def test_provider_buckets_and_quotas_seed(repo: StudioRepository) -> None:
    providers = {p.provider_id: p for p in repo.list_providers()}

    zero_card = {pid for pid, p in providers.items() if p.bucket == BucketType.ZERO_CARD.value}
    card_verified = {pid for pid, p in providers.items() if p.bucket == BucketType.CARD_VERIFIED.value}
    watchlist = {pid for pid, p in providers.items() if p.bucket == BucketType.SUNSET_WATCHLIST.value}

    assert zero_card == EXPECTED_ZERO_CARD
    assert card_verified == EXPECTED_CARD_VERIFIED
    assert watchlist == EXPECTED_SUNSET_WATCHLIST

    # Modal Bucket 2 defaults
    modal = providers["modal"]
    assert modal.settings.enabled is False
    assert modal.settings.portal_spend_limit_confirmed is False
    assert modal.settings.cost_safety_multiplier == 1.15
    modal_quotas = {q.quota_id: q for q in modal.quotas}
    assert modal_quotas["modal_monthly_usd"].soft_stop_limit == 27.0
    assert modal_quotas["modal_monthly_usd"].hard_allowance == 30.0

    # Cloudflare R2 Bucket 2 defaults
    r2 = providers["cloudflare_r2"]
    assert r2.settings.enabled is False
    assert r2.settings.portal_spend_limit_confirmed is False
    r2_quotas = {q.quota_id: q for q in r2.quotas}
    assert r2_quotas["r2_storage_gb"].soft_stop_limit == 8.5
    assert r2_quotas["r2_storage_gb"].hard_allowance == 10.0
    assert r2_quotas["r2_class_a_ops"].soft_stop_limit == 800_000.0
    assert r2_quotas["r2_class_a_ops"].hard_allowance == 1_000_000.0
    assert r2_quotas["r2_class_b_ops"].soft_stop_limit == 8_000_000.0
    assert r2_quotas["r2_class_b_ops"].hard_allowance == 10_000_000.0

    # SUNSET_WATCHLIST providers strictly disabled and halted
    for pid in EXPECTED_SUNSET_WATCHLIST:
        wp = providers[pid]
        assert wp.settings.enabled is False
        assert wp.breaker.state == BreakerState.SERVICE_DISCONTINUED_HALTED.value
        assert wp.breaker.requires_founder_ack is True
        assert wp.locked_reason == "SUNSET_WATCHLIST_BLOCKED"


def test_project_api_keys_store_sha256_only_and_revoke(repo: StudioRepository) -> None:
    created = repo.create_project_key("telugu-voice-studio", "pytest-key", ["jobs:submit", "jobs:read"])
    raw_key = created.raw_api_key
    expected_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    assert raw_key.startswith("gstudio_")
    assert created.key_prefix == raw_key[:14]

    # Verify DB stores strictly the SHA-256 hex digest and never the raw key anywhere.
    with sqlite3.connect(repo.db_path) as conn:
        row = conn.execute(
            "SELECT key_hash, key_prefix, revoked FROM project_api_keys WHERE key_id = ?",
            (created.key_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == expected_hash
        assert row[0] != raw_key
        assert row[1] == raw_key[:14]
        assert int(row[2]) == 0

        # Ensure raw key string does not appear in any row of any table.
        for table in repo.list_table_names():
            all_rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            for db_row in all_rows:
                for col_val in db_row:
                    if isinstance(col_val, str):
                        assert raw_key not in col_val, f"Raw API key leaked into {table}!"

    # Verify list_project_keys never exposes raw_api_key or key_hash.
    listed = repo.list_project_keys("telugu-voice-studio")
    assert len(listed) == 1
    assert listed[0].key_id == created.key_id
    assert listed[0].revoked is False
    assert not hasattr(listed[0], "raw_api_key")
    assert not hasattr(listed[0], "key_hash")

    # Revoke and verify state.
    revoked = repo.revoke_project_key("telugu-voice-studio", created.key_id)
    assert revoked.revoked is True
    proj = repo.get_project("telugu-voice-studio")
    assert proj is not None and proj.active_key_count == 0


def test_init_db_is_idempotent(db_path: Path, test_settings: Settings, repo: StudioRepository) -> None:
    # Mutate settings and create a project key, then re-run init_db twice.
    repo.update_studio_settings(strict_no_card_mode=False)
    provider_count_before = len(repo.list_providers())
    project_count_before = len(repo.list_projects())
    quota_count_before = len(repo.get_quotas())

    init_db(db_path, settings=test_settings)
    init_db(db_path, settings=test_settings)

    assert len(repo.list_providers()) == provider_count_before
    assert len(repo.list_projects()) == project_count_before
    assert len(repo.get_quotas()) == quota_count_before
    # INSERT OR IGNORE preserves existing studio_settings row.
    assert repo.get_studio_settings().strict_no_card_mode is False
    assert repo.get_journal_mode().lower() == "wal"
