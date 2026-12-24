-- Virtual GPU Studio & Compute Gateway — SQLite WAL Schema (13 Tables)
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. providers
CREATE TABLE IF NOT EXISTS providers (
    provider_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    bucket TEXT NOT NULL CHECK (bucket IN ('ZERO_CARD', 'CARD_VERIFIED', 'SUNSET_WATCHLIST')),
    lane TEXT NOT NULL,
    supports_commercial INTEGER NOT NULL DEFAULT 1 CHECK (supports_commercial IN (0, 1)),
    allows_private_data INTEGER NOT NULL DEFAULT 1 CHECK (allows_private_data IN (0, 1)),
    max_vram_gb REAL NOT NULL DEFAULT 0.0,
    max_concurrency INTEGER NOT NULL DEFAULT 1,
    supported_tasks_json TEXT NOT NULL DEFAULT '[]',
    pricing_rates_json TEXT NOT NULL DEFAULT '{}',
    data_source_badge TEXT NOT NULL CHECK (data_source_badge IN ('LOCAL_ESTIMATE', 'OPERATOR_VERIFIED', 'LIVE_PROVIDER_API')),
    portal_url TEXT,
    created_at TEXT NOT NULL
);

-- 2. provider_settings
CREATE TABLE IF NOT EXISTS provider_settings (
    provider_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    portal_spend_limit_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (portal_spend_limit_confirmed IN (0, 1)),
    soft_cap_pct REAL NOT NULL DEFAULT 0.90 CHECK (soft_cap_pct > 0.0 AND soft_cap_pct <= 1.0),
    warning_pct REAL NOT NULL DEFAULT 0.80 CHECK (warning_pct > 0.0 AND warning_pct <= 1.0),
    cost_safety_multiplier REAL NOT NULL DEFAULT 1.15 CHECK (cost_safety_multiplier >= 1.0),
    custom_concurrency_cap INTEGER,
    priority_weight INTEGER NOT NULL DEFAULT 100,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE CASCADE
);

-- 3. studio_settings (singleton id=1)
CREATE TABLE IF NOT EXISTS studio_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    strict_no_card_mode INTEGER NOT NULL DEFAULT 1 CHECK (strict_no_card_mode IN (0, 1)),
    global_kill_switch INTEGER NOT NULL DEFAULT 0 CHECK (global_kill_switch IN (0, 1)),
    active_artifact_backend TEXT NOT NULL DEFAULT 'local_cas' CHECK (active_artifact_backend IN ('local_cas', 'b2_private', 'cloudflare_r2')),
    webhook_discord_url_ref TEXT,
    windows_toast_enabled INTEGER NOT NULL DEFAULT 1 CHECK (windows_toast_enabled IN (0, 1)),
    mcp_bridge_enabled INTEGER NOT NULL DEFAULT 1 CHECK (mcp_bridge_enabled IN (0, 1)),
    last_mcp_activity_at TEXT,
    updated_at TEXT NOT NULL
);

-- 4. quota_buckets
CREATE TABLE IF NOT EXISTS quota_buckets (
    quota_id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    unit TEXT NOT NULL,
    reset_cadence TEXT NOT NULL,
    reset_day_of_month INTEGER,
    period_start_at TEXT NOT NULL,
    period_end_at TEXT,
    hard_allowance REAL NOT NULL CHECK (hard_allowance >= 0.0),
    soft_stop_limit REAL NOT NULL CHECK (soft_stop_limit >= 0.0),
    local_estimated_used REAL NOT NULL DEFAULT 0.0,
    operator_verified_used REAL,
    operator_verified_at TEXT,
    live_api_remaining REAL,
    live_api_updated_at TEXT,
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_quota_buckets_provider ON quota_buckets(provider_id);

-- 5. cost_ledger (append-only precision metering)
CREATE TABLE IF NOT EXISTS cost_ledger (
    ledger_id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    job_id TEXT,
    attempt_id TEXT,
    unit TEXT NOT NULL,
    raw_quantity REAL NOT NULL,
    safety_multiplier REAL NOT NULL DEFAULT 1.15,
    billed_quantity REAL NOT NULL,
    usd_equiv REAL NOT NULL DEFAULT 0.0,
    source TEXT NOT NULL CHECK (source IN ('LOCAL_ESTIMATE', 'OPERATOR_VERIFIED', 'LIVE_PROVIDER_API')),
    notes TEXT,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_cost_ledger_provider ON cost_ledger(provider_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_cost_ledger_job ON cost_ledger(job_id);

-- 6. circuit_breakers
CREATE TABLE IF NOT EXISTS circuit_breakers (
    provider_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN (
        'HEALTHY',
        'WARMING',
        'DEGRADED_SLOW',
        'SOFT_CAP_LOCKED',
        'EXHAUSTED_STOPPED',
        'SERVICE_DISCONTINUED_HALTED',
        'MANUAL_RESET_REQUIRED'
    )),
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    first_failure_at TEXT,
    last_failure_at TEXT,
    last_error_code TEXT,
    last_error_message TEXT,
    tripped_at TEXT,
    cooldown_until TEXT,
    requires_founder_ack INTEGER NOT NULL DEFAULT 0 CHECK (requires_founder_ack IN (0, 1)),
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE CASCADE
);

-- 7. alerts
CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL', 'EMERGENCY')),
    category TEXT NOT NULL,
    provider_id TEXT,
    job_id TEXT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
    webhook_dispatched INTEGER NOT NULL DEFAULT 0 CHECK (webhook_dispatched IN (0, 1)),
    created_at TEXT NOT NULL,
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_created ON alerts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_ack ON alerts(acknowledged);

-- 8. projects
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    default_commercial INTEGER NOT NULL DEFAULT 0 CHECK (default_commercial IN (0, 1)),
    default_privacy TEXT NOT NULL DEFAULT 'PUBLIC' CHECK (default_privacy IN ('PUBLIC', 'INTERNAL', 'PRIVATE_SENSITIVE')),
    daily_usd_equiv_cap REAL NOT NULL DEFAULT 0.0,
    rpm_limit INTEGER NOT NULL DEFAULT 60,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    project_type TEXT NOT NULL DEFAULT 'OTHER',
    local_origin TEXT,
    is_sample INTEGER NOT NULL DEFAULT 0 CHECK (is_sample IN (0, 1)),
    created_at TEXT NOT NULL
);

-- 9. project_api_keys (SHA-256 hashes only — NEVER raw secrets)
CREATE TABLE IF NOT EXISTS project_api_keys (
    key_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    label TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    scopes_json TEXT NOT NULL DEFAULT '[]',
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1)),
    last_used_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_project_api_keys_project ON project_api_keys(project_id);

-- 10. jobs
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    parent_batch_id TEXT,
    project_id TEXT NOT NULL,
    lane TEXT NOT NULL,
    execution_mode TEXT NOT NULL CHECK (execution_mode IN ('SINGLE_FASTEST', 'PARALLEL_FANOUT')),
    task_type TEXT NOT NULL,
    vram_min_gb REAL NOT NULL DEFAULT 0.0,
    privacy_level TEXT NOT NULL CHECK (privacy_level IN ('PUBLIC', 'INTERNAL', 'PRIVATE_SENSITIVE')),
    commercial_flag INTEGER NOT NULL DEFAULT 0 CHECK (commercial_flag IN (0, 1)),
    max_budget_usd_equiv REAL NOT NULL DEFAULT 0.0,
    fallback_policy TEXT NOT NULL DEFAULT 'FAILOVER_TO_LOCAL',
    status TEXT NOT NULL,
    selected_provider_id TEXT,
    idempotency_key TEXT UNIQUE,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE RESTRICT,
    FOREIGN KEY (selected_provider_id) REFERENCES providers(provider_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_parent_batch ON jobs(parent_batch_id);

-- 11. job_attempts
CREATE TABLE IF NOT EXISTS job_attempts (
    attempt_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    attempt_number INTEGER NOT NULL,
    provider_id TEXT NOT NULL,
    status TEXT NOT NULL,
    http_status INTEGER,
    cold_start_ms INTEGER,
    wall_duration_ms INTEGER,
    estimated_usd_equiv REAL NOT NULL DEFAULT 0.0,
    remote_job_ref TEXT,
    error_detail TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE,
    FOREIGN KEY (provider_id) REFERENCES providers(provider_id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_job_attempts_job ON job_attempts(job_id, attempt_number);

-- 12. r2_objects (ArtifactStore metadata for local_cas, b2_private, cloudflare_r2)
CREATE TABLE IF NOT EXISTS r2_objects (
    object_key TEXT PRIMARY KEY,
    storage_backend TEXT NOT NULL CHECK (storage_backend IN ('local_cas', 'b2_private', 'cloudflare_r2')),
    bucket_name TEXT NOT NULL,
    project_id TEXT,
    object_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
    sha256 TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    expires_at TEXT,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_r2_objects_backend ON r2_objects(storage_backend, deleted_at);
CREATE INDEX IF NOT EXISTS idx_r2_objects_expires ON r2_objects(expires_at);

-- 13. audit_logs
CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
