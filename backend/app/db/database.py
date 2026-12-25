"""SQLite WAL connection manager and idempotent schema/seed initializer."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings
from app.core.contracts import MODAL_RATES_USD_PER_SEC, BreakerState, BucketType, ProvenanceBadge

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


@contextmanager
def get_connection(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite WAL connection, commit on success, rollback on error, and always close."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(path_str, timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _seed_providers() -> list[dict[str, Any]]:
    return [
        # Bucket 1: ZERO_CARD
        {
            "provider_id": "local_cpu",
            "display_name": "Local CPU Fallback",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 0.0,
            "max_concurrency": 2,
            "tasks": ["TTS_INFER", "BLENDER_RENDER", "AUDIO_EMBED", "LLM_FAST", "VISION_CHECK", "TRAIN_JOB"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": None,
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 500,
            "quotas": [],
        },
        {
            "provider_id": "local_cas",
            "display_name": "Local Content-Addressable Store",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "STORAGE",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 0.0,
            "max_concurrency": 4,
            "tasks": ["STORAGE_OP"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": None,
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 100,
            "quotas": [],
        },
        {
            "provider_id": "b2_private",
            "display_name": "Backblaze B2 (Free Tier Private)",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "STORAGE",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 0.0,
            "max_concurrency": 4,
            "tasks": ["STORAGE_OP"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://www.backblaze.com/cloud-storage",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 110,
            "quotas": [
                {
                    "quota_id": "b2_storage_gb",
                    "unit": "GB",
                    "reset_cadence": "NONE",
                    "reset_day_of_month": None,
                    "hard_allowance": 10.0,
                    "soft_stop_limit": 8.5,
                },
                {
                    "quota_id": "b2_egress_gb",
                    "unit": "GB",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 30.0,
                    "soft_stop_limit": 20.0,
                },
            ],
        },
        {
            "provider_id": "workers_ai",
            "display_name": "Cloudflare Workers AI",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 16.0,
            "max_concurrency": 4,
            "tasks": ["LLM_FAST", "AUDIO_EMBED", "VISION_CHECK", "TTS_INFER"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://dash.cloudflare.com",
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 100,
            "quotas": [
                {
                    "quota_id": "workers_ai_neurons",
                    "unit": "neurons",
                    "reset_cadence": "DAILY_UTC",
                    "reset_day_of_month": None,
                    "hard_allowance": 10000.0,
                    "soft_stop_limit": 9000.0,
                }
            ],
        },
        {
            "provider_id": "groq_free",
            "display_name": "Groq Free Tier",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 0.0,
            "max_concurrency": 2,
            "tasks": ["LLM_FAST", "VISION_CHECK"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LIVE_PROVIDER_API.value,
            "portal_url": "https://console.groq.com",
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 110,
            "quotas": [
                {
                    "quota_id": "groq_daily_requests",
                    "unit": "requests",
                    "reset_cadence": "DAILY_UTC",
                    "reset_day_of_month": None,
                    "hard_allowance": 1000.0,
                    "soft_stop_limit": 900.0,
                }
            ],
        },
        {
            "provider_id": "gemini_free",
            "display_name": "Google AI Studio (Gemini Free)",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 0,
            "max_vram_gb": 0.0,
            "max_concurrency": 2,
            "tasks": ["LLM_FAST", "VISION_CHECK"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://aistudio.google.com",
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 120,
            "quotas": [
                {
                    "quota_id": "gemini_daily_requests",
                    "unit": "requests",
                    "reset_cadence": "DAILY_UTC",
                    "reset_day_of_month": None,
                    "hard_allowance": 1500.0,
                    "soft_stop_limit": 1350.0,
                }
            ],
        },
        {
            "provider_id": "kaggle",
            "display_name": "Kaggle Notebooks (Non-Commercial GPU)",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_B",
            "supports_commercial": 0,
            "allows_private_data": 1,
            "max_vram_gb": 30.0,
            "max_concurrency": 2,
            "tasks": ["TRAIN_JOB", "BLENDER_RENDER", "TTS_INFER"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://www.kaggle.com/settings",
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 200,
            "quotas": [
                {
                    "quota_id": "kaggle_gpu_hours",
                    "unit": "gpu_hours",
                    "reset_cadence": "ROLLING_7D",
                    "reset_day_of_month": None,
                    "hard_allowance": 30.0,
                    "soft_stop_limit": 27.0,
                }
            ],
        },
        {
            "provider_id": "colab",
            "display_name": "Google Colab Free GPU",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "LANE_B",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 15.0,
            "max_concurrency": 1,
            "tasks": ["TRAIN_JOB", "BLENDER_RENDER", "TTS_INFER"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://colab.research.google.com",
            "enabled": 1,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 210,
            "quotas": [
                {
                    "quota_id": "colab_sessions",
                    "unit": "sessions",
                    "reset_cadence": "DAILY_UTC",
                    "reset_day_of_month": None,
                    "hard_allowance": 4.0,
                    "soft_stop_limit": 3.0,
                }
            ],
        },
        {
            "provider_id": "hf_zerogpu",
            "display_name": "Hugging Face ZeroGPU (Demo Only)",
            "bucket": BucketType.ZERO_CARD.value,
            "lane": "DEMO_ONLY",
            "supports_commercial": 0,
            "allows_private_data": 0,
            "max_vram_gb": 48.0,
            "max_concurrency": 1,
            "tasks": ["DEMO_VIEW"],
            "pricing_rates": {
                "gpu_model": "NVIDIA RTX Pro 6000 Blackwell",
                "tiers": {"large": {"vram_gb": 48}, "xlarge": {"vram_gb": 96}},
                "min_pytorch": "2.7.1",
                "cuda_arch": "sm_120",
                "gradio_min": "4.0",
                "max_spaces": 2,
            },
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://huggingface.co/settings",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 900,
            "quotas": [
                {
                    "quota_id": "hf_zerogpu_minutes",
                    "unit": "gpu_minutes",
                    "reset_cadence": "ROLLING_24H",
                    "reset_day_of_month": None,
                    "hard_allowance": 5.0,
                    "soft_stop_limit": 4.5,
                }
            ],
        },
        # Bucket 2: CARD_VERIFIED
        {
            "provider_id": "modal",
            "display_name": "Modal Starter ($30/mo Free Credits)",
            "bucket": BucketType.CARD_VERIFIED.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 80.0,
            "max_concurrency": 10,
            "tasks": ["TTS_INFER", "BLENDER_RENDER", "AUDIO_EMBED", "LLM_FAST", "VISION_CHECK", "TRAIN_JOB"],
            "pricing_rates": MODAL_RATES_USD_PER_SEC,
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://modal.com/settings",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.15,
            "priority_weight": 80,
            "quotas": [
                {
                    "quota_id": "modal_monthly_usd",
                    "unit": "usd",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 30.0,
                    "soft_stop_limit": 27.0,
                }
            ],
        },
        {
            "provider_id": "cloudflare_r2",
            "display_name": "Cloudflare R2 (Free Tier Vault)",
            "bucket": BucketType.CARD_VERIFIED.value,
            "lane": "STORAGE",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 0.0,
            "max_concurrency": 8,
            "tasks": ["STORAGE_OP"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://dash.cloudflare.com",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 90,
            "quotas": [
                {
                    "quota_id": "r2_storage_gb",
                    "unit": "GB",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 10.0,
                    "soft_stop_limit": 8.5,
                },
                {
                    "quota_id": "r2_class_a_ops",
                    "unit": "ops",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 1_000_000.0,
                    "soft_stop_limit": 800_000.0,
                },
                {
                    "quota_id": "r2_class_b_ops",
                    "unit": "ops",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 10_000_000.0,
                    "soft_stop_limit": 8_000_000.0,
                },
            ],
        },
        {
            "provider_id": "beam",
            "display_name": "Beam Cloud (LOCKED)",
            "bucket": BucketType.CARD_VERIFIED.value,
            "lane": "LANE_A",
            "supports_commercial": 1,
            "allows_private_data": 1,
            "max_vram_gb": 24.0,
            "max_concurrency": 1,
            "tasks": ["TTS_INFER", "BLENDER_RENDER", "TRAIN_JOB"],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://app.beam.cloud",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.15,
            "priority_weight": 999,
            "breaker_state": BreakerState.SERVICE_DISCONTINUED_HALTED.value,
            "breaker_error_code": "PAID_GATED_DISABLED",
            "breaker_error_message": (
                "Beam permanently locked as PAID_GATED_DISABLED (unchecked / $20/mo Developer baseline)"
            ),
            "breaker_requires_founder_ack": 1,
            "quotas": [
                {
                    "quota_id": "beam_monthly_usd",
                    "unit": "usd",
                    "reset_cadence": "MONTHLY",
                    "reset_day_of_month": 1,
                    "hard_allowance": 0.0,
                    "soft_stop_limit": 0.0,
                }
            ],
        },
        # SUNSET_WATCHLIST (display only, never route, enabled=0)
        {
            "provider_id": "sagemaker_studio_lab",
            "display_name": "Amazon SageMaker Studio Lab (Closed)",
            "bucket": BucketType.SUNSET_WATCHLIST.value,
            "lane": "WATCHLIST",
            "supports_commercial": 0,
            "allows_private_data": 0,
            "max_vram_gb": 0.0,
            "max_concurrency": 1,
            "tasks": [],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://studiolab.sagemaker.aws",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 1000,
            "breaker_state": BreakerState.SERVICE_DISCONTINUED_HALTED.value,
            "breaker_error_code": "SUNSET_WATCHLIST",
            "breaker_error_message": "Closed to new signups — display only",
            "breaker_requires_founder_ack": 1,
            "quotas": [],
        },
        {
            "provider_id": "lightning_ai_free",
            "display_name": "Lightning AI Free Credits (Phased Out)",
            "bucket": BucketType.SUNSET_WATCHLIST.value,
            "lane": "WATCHLIST",
            "supports_commercial": 0,
            "allows_private_data": 0,
            "max_vram_gb": 0.0,
            "max_concurrency": 1,
            "tasks": [],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://lightning.ai",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 1000,
            "breaker_state": BreakerState.SERVICE_DISCONTINUED_HALTED.value,
            "breaker_error_code": "SUNSET_WATCHLIST",
            "breaker_error_message": "Free GPU credits phased out — display only",
            "breaker_requires_founder_ack": 1,
            "quotas": [],
        },
        {
            "provider_id": "paperspace_gradient_free",
            "display_name": "Paperspace Gradient Free (Watchlist)",
            "bucket": BucketType.SUNSET_WATCHLIST.value,
            "lane": "WATCHLIST",
            "supports_commercial": 0,
            "allows_private_data": 0,
            "max_vram_gb": 0.0,
            "max_concurrency": 1,
            "tasks": [],
            "pricing_rates": {},
            "badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            "portal_url": "https://www.paperspace.com",
            "enabled": 0,
            "portal_spend_limit_confirmed": 0,
            "cost_safety_multiplier": 1.0,
            "priority_weight": 1000,
            "breaker_state": BreakerState.SERVICE_DISCONTINUED_HALTED.value,
            "breaker_error_code": "SUNSET_WATCHLIST",
            "breaker_error_message": "Severe queue starvation / legacy GPUs — display only",
            "breaker_requires_founder_ack": 1,
            "quotas": [],
        },
    ]


def _seed_projects() -> list[dict[str, Any]]:
    return [
        {
            "project_id": "telugu-voice-studio",
            "name": "Telugu Voice Studio",
            "default_commercial": 0,
            "default_privacy": "PRIVATE_SENSITIVE",
            "daily_usd_equiv_cap": 0.0,
            "rpm_limit": 60,
            "project_type": "VOICE_APP",
            "local_origin": "http://127.0.0.1:8000",
            "is_sample": 1,
        },
        {
            "project_id": "3d-blender-studio",
            "name": "3D Blender 5.3.0 Studio",
            "default_commercial": 0,
            "default_privacy": "INTERNAL",
            "daily_usd_equiv_cap": 0.0,
            "rpm_limit": 60,
            "project_type": "BLENDER_3D",
            "is_sample": 1,
        },
        {
            "project_id": "wave-back",
            "name": "Wave Back",
            "default_commercial": 0,
            "default_privacy": "PUBLIC",
            "daily_usd_equiv_cap": 0.0,
            "rpm_limit": 60,
            "project_type": "WEBSITE",
            "is_sample": 1,
        },
    ]


def _ensure_v11_columns(conn: sqlite3.Connection) -> None:
    """Idempotently migrate existing v1.0 SQLite WAL databases to v1.1.0 columns."""
    studio_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(studio_settings)").fetchall()}
    if "mcp_bridge_enabled" not in studio_cols:
        conn.execute(
            "ALTER TABLE studio_settings ADD COLUMN mcp_bridge_enabled INTEGER NOT NULL DEFAULT 1"
        )
    if "last_mcp_activity_at" not in studio_cols:
        conn.execute("ALTER TABLE studio_settings ADD COLUMN last_mcp_activity_at TEXT")

    project_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
    if "project_type" not in project_cols:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN project_type TEXT NOT NULL DEFAULT 'OTHER'"
        )
    if "local_origin" not in project_cols:
        conn.execute("ALTER TABLE projects ADD COLUMN local_origin TEXT")
    if "is_sample" not in project_cols:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0"
        )


def init_db(db_path: str | Path, settings: Settings | None = None) -> None:
    """Apply the 13-table schema and idempotently seed default settings, providers, quotas, and projects."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    now = utc_now_iso()

    strict_no_card = 1 if settings is None else int(settings.strict_no_card_mode)
    global_kill = 0 if settings is None else int(settings.global_kill_switch)
    active_backend = "local_cas" if settings is None else settings.active_artifact_backend
    webhook_ref = None if settings is None else settings.webhook_discord_url_ref
    toast_enabled = 1 if settings is None else int(settings.windows_toast_enabled)

    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)
        _ensure_v11_columns(conn)
        conn.execute("PRAGMA foreign_keys = ON;")

        already_initialized = (
            conn.execute("SELECT 1 FROM studio_settings WHERE id = 1").fetchone() is not None
        )

        conn.execute(
            """
            INSERT OR IGNORE INTO studio_settings (
                id, strict_no_card_mode, global_kill_switch, active_artifact_backend,
                webhook_discord_url_ref, windows_toast_enabled, mcp_bridge_enabled,
                last_mcp_activity_at, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, 1, NULL, ?)
            """,
            (strict_no_card, global_kill, active_backend, webhook_ref, toast_enabled, now),
        )

        for p in _seed_providers():
            conn.execute(
                """
                INSERT OR IGNORE INTO providers (
                    provider_id, display_name, bucket, lane, supports_commercial,
                    allows_private_data, max_vram_gb, max_concurrency, supported_tasks_json,
                    pricing_rates_json, data_source_badge, portal_url, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p["provider_id"],
                    p["display_name"],
                    p["bucket"],
                    p["lane"],
                    p["supports_commercial"],
                    p["allows_private_data"],
                    p["max_vram_gb"],
                    p["max_concurrency"],
                    json.dumps(p["tasks"]),
                    json.dumps(p["pricing_rates"]),
                    p["badge"],
                    p["portal_url"],
                    now,
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO provider_settings (
                    provider_id, enabled, portal_spend_limit_confirmed, soft_cap_pct,
                    warning_pct, cost_safety_multiplier, custom_concurrency_cap,
                    priority_weight, updated_at
                ) VALUES (?, ?, ?, 0.90, 0.80, ?, NULL, ?, ?)
                """,
                (
                    p["provider_id"],
                    p["enabled"],
                    p["portal_spend_limit_confirmed"],
                    p["cost_safety_multiplier"],
                    p["priority_weight"],
                    now,
                ),
            )
            breaker_state = p.get("breaker_state", BreakerState.HEALTHY.value)
            err_code = p.get("breaker_error_code")
            err_msg = p.get("breaker_error_message")
            req_ack = p.get("breaker_requires_founder_ack", 0)
            tripped_at = now if breaker_state != BreakerState.HEALTHY.value else None
            conn.execute(
                """
                INSERT OR IGNORE INTO circuit_breakers (
                    provider_id, state, consecutive_failures, first_failure_at,
                    last_failure_at, last_error_code, last_error_message,
                    tripped_at, cooldown_until, requires_founder_ack
                ) VALUES (?, ?, 0, NULL, NULL, ?, ?, ?, NULL, ?)
                """,
                (p["provider_id"], breaker_state, err_code, err_msg, tripped_at, req_ack),
            )
            for q in p["quotas"]:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO quota_buckets (
                        quota_id, provider_id, unit, reset_cadence, reset_day_of_month,
                        period_start_at, period_end_at, hard_allowance, soft_stop_limit,
                        local_estimated_used, operator_verified_used, operator_verified_at,
                        live_api_remaining, live_api_updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, 0.0, NULL, NULL, NULL, NULL)
                    """,
                    (
                        q["quota_id"],
                        p["provider_id"],
                        q["unit"],
                        q["reset_cadence"],
                        q["reset_day_of_month"],
                        now,
                        q["hard_allowance"],
                        q["soft_stop_limit"],
                    ),
                )

        if not already_initialized:
            for proj in _seed_projects():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO projects (
                        project_id, name, default_commercial, default_privacy,
                        daily_usd_equiv_cap, rpm_limit, active,
                        project_type, local_origin, is_sample, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        proj["project_id"],
                        proj["name"],
                        proj["default_commercial"],
                        proj["default_privacy"],
                        proj["daily_usd_equiv_cap"],
                        proj["rpm_limit"],
                        proj["project_type"],
                        proj.get("local_origin"),
                        proj["is_sample"],
                        now,
                    ),
                )
