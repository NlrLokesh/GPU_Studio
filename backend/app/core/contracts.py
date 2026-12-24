"""Shared Pydantic v2 contracts and domain enums for Virtual GPU Studio."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BucketType(StrEnum):
    ZERO_CARD = "ZERO_CARD"
    CARD_VERIFIED = "CARD_VERIFIED"
    SUNSET_WATCHLIST = "SUNSET_WATCHLIST"


class ProvenanceBadge(StrEnum):
    LOCAL_ESTIMATE = "LOCAL_ESTIMATE"
    OPERATOR_VERIFIED = "OPERATOR_VERIFIED"
    LIVE_PROVIDER_API = "LIVE_PROVIDER_API"


class BreakerState(StrEnum):
    HEALTHY = "HEALTHY"
    WARMING = "WARMING"
    DEGRADED_SLOW = "DEGRADED_SLOW"
    SOFT_CAP_LOCKED = "SOFT_CAP_LOCKED"
    EXHAUSTED_STOPPED = "EXHAUSTED_STOPPED"
    SERVICE_DISCONTINUED_HALTED = "SERVICE_DISCONTINUED_HALTED"
    MANUAL_RESET_REQUIRED = "MANUAL_RESET_REQUIRED"


class ExecutionMode(StrEnum):
    SINGLE_FASTEST = "SINGLE_FASTEST"
    PARALLEL_FANOUT = "PARALLEL_FANOUT"


class PrivacyLevel(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    PRIVATE_SENSITIVE = "PRIVATE_SENSITIVE"


class LaneType(StrEnum):
    LANE_A = "LANE_A"
    LANE_B = "LANE_B"
    STORAGE = "STORAGE"
    DEMO_ONLY = "DEMO_ONLY"
    WATCHLIST = "WATCHLIST"


class TaskType(StrEnum):
    TTS_INFER = "TTS_INFER"
    BLENDER_RENDER = "BLENDER_RENDER"
    AUDIO_EMBED = "AUDIO_EMBED"
    LLM_FAST = "LLM_FAST"
    VISION_CHECK = "VISION_CHECK"
    TRAIN_JOB = "TRAIN_JOB"
    STORAGE_OP = "STORAGE_OP"
    DEMO_VIEW = "DEMO_VIEW"


class AlertSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    EMERGENCY = "EMERGENCY"


class ArtifactBackend(StrEnum):
    LOCAL_CAS = "local_cas"
    B2_PRIVATE = "b2_private"
    CLOUDFLARE_R2 = "cloudflare_r2"


class FallbackPolicy(StrEnum):
    FAILOVER_TO_LOCAL = "FAILOVER_TO_LOCAL"
    FAILOVER_CLOUD_ONLY = "FAILOVER_CLOUD_ONLY"
    STRICT_SINGLE_PROVIDER = "STRICT_SINGLE_PROVIDER"


class JobStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    QUEUED = "QUEUED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    POLICY_REJECTED = "POLICY_REJECTED"
    BLOCKED_KILL_SWITCH = "BLOCKED_KILL_SWITCH"
    PREVIEW_REQUIRED = "PREVIEW_REQUIRED"


class TelemetryEventType(StrEnum):
    PROVIDER_STATE_CHANGED = "PROVIDER_STATE_CHANGED"
    QUOTA_UPDATED = "QUOTA_UPDATED"
    JOB_UPDATE = "JOB_UPDATE"
    FAILOVER_TRIGGERED = "FAILOVER_TRIGGERED"
    ALERT_FIRED = "ALERT_FIRED"
    KILL_SWITCH_CHANGED = "KILL_SWITCH_CHANGED"
    MCP_STATUS_CHANGED = "MCP_STATUS_CHANGED"


class ProjectType(StrEnum):
    WEBSITE = "WEBSITE"
    VOICE_APP = "VOICE_APP"
    BLENDER_3D = "BLENDER_3D"
    AI_BOT = "AI_BOT"
    OTHER = "OTHER"


class ChaosFaultType(StrEnum):
    SIMULATE_MODAL_27_CAP = "SIMULATE_MODAL_27_CAP"
    SIMULATE_HTTP_402 = "SIMULATE_HTTP_402"
    SIMULATE_SERVICE_DISCONTINUED = "SIMULATE_SERVICE_DISCONTINUED"
    SIMULATE_TIMEOUT = "SIMULATE_TIMEOUT"
    SIMULATE_HTTP_500 = "SIMULATE_HTTP_500"


# Modal Starter 2026 verified per-second rates (USD/s)
MODAL_RATES_USD_PER_SEC: dict[str, float] = {
    "T4": 0.000164,
    "L4": 0.000206,
    "A10": 0.000275,
    "A100_40G": 0.000608,
    "A100_80G": 0.000747,
    "H100": 0.001192,
    "CPU": 0.0000131,
    "RAM_GIB": 0.00000222,
}

BANNED_TUNNEL_PATTERNS: tuple[str, ...] = (
    "ngrok",
    "pyngrok",
    "cloudflared",
    "trycloudflare.com",
    "localtunnel",
    "lt --port",
)

PERMANENTLY_LOCKED_PROVIDERS: dict[str, str] = {
    "beam": "PAID_GATED_DISABLED",
}


class TelemetryEvent(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    event_type: TelemetryEventType
    timestamp: str
    provider_id: str | None = None
    job_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class QuotaBucketView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    quota_id: str
    provider_id: str
    unit: str
    reset_cadence: str
    reset_day_of_month: int | None = None
    period_start_at: str
    period_end_at: str | None = None
    hard_allowance: float
    soft_stop_limit: float
    local_estimated_used: float
    operator_verified_used: float | None = None
    operator_verified_at: str | None = None
    live_api_remaining: float | None = None
    live_api_updated_at: str | None = None
    effective_used: float
    utilization_pct: float
    provenance_badge: ProvenanceBadge


class CircuitBreakerView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    provider_id: str
    state: BreakerState
    consecutive_failures: int
    first_failure_at: str | None = None
    last_failure_at: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    tripped_at: str | None = None
    cooldown_until: str | None = None
    requires_founder_ack: bool


class ProviderSettingsView(BaseModel):
    provider_id: str
    enabled: bool
    portal_spend_limit_confirmed: bool
    soft_cap_pct: float
    warning_pct: float
    cost_safety_multiplier: float
    custom_concurrency_cap: int | None = None
    priority_weight: int
    updated_at: str


class ProviderView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    provider_id: str
    display_name: str
    bucket: BucketType
    lane: str
    supports_commercial: bool
    allows_private_data: bool
    max_vram_gb: float
    max_concurrency: int
    supported_tasks: list[str]
    pricing_rates: dict[str, Any]
    data_source_badge: ProvenanceBadge
    portal_url: str | None = None
    locked_reason: str | None = None
    settings: ProviderSettingsView
    breaker: CircuitBreakerView
    quotas: list[QuotaBucketView] = Field(default_factory=list)


class ProviderSettingsUpdateRequest(BaseModel):
    enabled: bool | None = None
    portal_spend_limit_confirmed: bool | None = None
    soft_cap_pct: float | None = Field(default=None, gt=0.0, le=1.0)
    warning_pct: float | None = Field(default=None, gt=0.0, le=1.0)
    cost_safety_multiplier: float | None = Field(default=None, ge=1.0, le=3.0)
    custom_concurrency_cap: int | None = Field(default=None, ge=1)
    priority_weight: int | None = Field(default=None, ge=1, le=1000)


class RecalibrateRequest(BaseModel):
    quota_id: str | None = None
    observed_used: float = Field(ge=0.0)
    notes: str = "Operator portal recalibration"
    actor: str = "founder"
    reset_soft_cap_if_below: bool = False
    founder_confirmed: bool = False


class TripOrResetBreakerRequest(BaseModel):
    action: str = Field(pattern="^(trip|reset)$")
    state: BreakerState | None = None
    error_code: str | None = None
    error_message: str | None = None
    founder_confirmed: bool = False
    actor: str = "founder"


class StudioSettingsView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    strict_no_card_mode: bool
    global_kill_switch: bool
    active_artifact_backend: ArtifactBackend
    webhook_discord_url_ref: str | None = None
    windows_toast_enabled: bool
    mcp_bridge_enabled: bool = True
    last_mcp_activity_at: str | None = None
    updated_at: str


class StudioSettingsUpdateRequest(BaseModel):
    strict_no_card_mode: bool | None = None
    active_artifact_backend: ArtifactBackend | None = None
    webhook_discord_url_ref: str | None = None
    windows_toast_enabled: bool | None = None
    mcp_bridge_enabled: bool | None = None
    actor: str = "founder"


class KillSwitchRequest(BaseModel):
    engaged: bool
    reason: str = "Founder triggered emergency kill switch"
    actor: str = "founder"


class JobSubmitRequest(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    project_id: str = "telugu-voice-studio"
    lane: LaneType = LaneType.LANE_A
    execution_mode: ExecutionMode = ExecutionMode.SINGLE_FASTEST
    task_type: TaskType = TaskType.LLM_FAST
    vram_min_gb: float = Field(default=0.0, ge=0.0)
    privacy_level: PrivacyLevel = PrivacyLevel.PUBLIC
    commercial_flag: bool = False
    max_budget_usd_equiv: float = Field(default=0.0, ge=0.0)
    fallback_policy: FallbackPolicy = FallbackPolicy.FAILOVER_TO_LOCAL
    preferred_provider_id: str | None = None
    required_provider_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class FanoutRequest(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    project_id: str = "3d-blender-studio"
    task_type: TaskType = TaskType.BLENDER_RENDER
    lane: LaneType = LaneType.LANE_A
    vram_min_gb: float = Field(default=0.0, ge=0.0)
    privacy_level: PrivacyLevel = PrivacyLevel.PUBLIC
    commercial_flag: bool = False
    max_budget_usd_equiv: float = Field(default=0.50, ge=0.0)
    estimated_usd_per_shard: float = Field(default=0.0, ge=0.0)
    fallback_policy: FallbackPolicy = FallbackPolicy.FAILOVER_TO_LOCAL
    shards: list[dict[str, Any]] = Field(min_length=1)
    confirmed: bool = False
    idempotency_key: str | None = None
    preferred_provider_id: str | None = None


class JobAttemptView(BaseModel):
    attempt_id: str
    job_id: str
    attempt_number: int
    provider_id: str
    status: str
    http_status: int | None = None
    cold_start_ms: int | None = None
    wall_duration_ms: int | None = None
    estimated_usd_equiv: float
    remote_job_ref: str | None = None
    error_detail: str | None = None
    started_at: str
    completed_at: str | None = None


class JobView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    job_id: str
    parent_batch_id: str | None = None
    project_id: str
    lane: str
    execution_mode: ExecutionMode
    task_type: str
    vram_min_gb: float
    privacy_level: PrivacyLevel
    commercial_flag: bool
    max_budget_usd_equiv: float
    fallback_policy: str
    status: str
    selected_provider_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any]
    result: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str
    attempts: list[JobAttemptView] = Field(default_factory=list)
    failover_chain: list[str] = Field(default_factory=list)


class FanoutResponse(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    batch_id: str
    status: str
    execution_mode: ExecutionMode = ExecutionMode.PARALLEL_FANOUT
    shard_count: int
    estimated_usd_equiv: float
    requires_confirmation: bool
    confirmation_reason: str | None = None
    speed_label: str = "PARALLEL_FANOUT (Multi-Job Concurrent Shards)"
    shards: list[JobView] = Field(default_factory=list)
    frame_manifest: list[dict[str, Any]] = Field(default_factory=list)
    provider_shard_counts: dict[str, int] = Field(default_factory=dict)
    total_usd_equiv: float = 0.0
    failed_shard_count: int = 0


class AlertView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    alert_id: str
    severity: AlertSeverity
    category: str
    provider_id: str | None = None
    job_id: str | None = None
    title: str
    message: str
    acknowledged: bool
    webhook_dispatched: bool
    created_at: str


class ProjectView(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    project_id: str
    name: str
    default_commercial: bool
    default_privacy: PrivacyLevel
    daily_usd_equiv_cap: float
    rpm_limit: int
    active: bool
    project_type: ProjectType = ProjectType.OTHER
    local_origin: str | None = None
    is_sample: bool = False
    created_at: str
    active_key_count: int = 0


class ProjectCreateRequest(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    name: str = Field(min_length=1, max_length=80)
    project_type: ProjectType = ProjectType.WEBSITE
    is_commercial: bool = False
    has_private_data: bool = True
    local_origin: str | None = None
    daily_usd_equiv_cap: float = Field(default=0.0, ge=0.0)
    rpm_limit: int = Field(default=60, ge=1, le=10000)
    key_label: str = "Default Website Key"


class ProjectUpdateRequest(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    name: str | None = Field(default=None, min_length=1, max_length=80)
    project_type: ProjectType | None = None
    is_commercial: bool | None = None
    has_private_data: bool | None = None
    default_commercial: bool | None = None
    default_privacy: PrivacyLevel | None = None
    active: bool | None = None
    local_origin: str | None = None
    daily_usd_equiv_cap: float | None = Field(default=None, ge=0.0)
    rpm_limit: int | None = Field(default=None, ge=1, le=10000)


class ProjectKeyCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["jobs:submit", "jobs:read"])


class ProjectKeyCreatedResponse(BaseModel):
    key_id: str
    project_id: str
    label: str
    key_prefix: str
    raw_api_key: str
    scopes: list[str]
    created_at: str


class ProjectCreatedResponse(BaseModel):
    project: ProjectView
    api_key: ProjectKeyCreatedResponse


class ProviderConnectionField(BaseModel):
    key: str
    label: str
    secret: bool = True
    required: bool = True
    configured: bool = False
    placeholder: str = ""


class ProviderConnectionInfo(BaseModel):
    provider_id: str
    credentials_configured: bool
    required_fields: list[ProviderConnectionField] = Field(default_factory=list)
    signup_url: str | None = None
    plain_english_guide: str
    is_locked_paid: bool = False
    connection_status: str


class ProviderConnectRequest(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict)
    portal_spend_limit_confirmed: bool | None = None
    test_connection: bool = True
    actor: str = "founder"


class ProviderDisconnectRequest(BaseModel):
    clear_credentials: bool = True
    actor: str = "founder"


class McpToggleRequest(BaseModel):
    enabled: bool
    actor: str = "founder"


class McpInstallRequest(BaseModel):
    run_self_test: bool = True
    actor: str = "founder"


class McpUninstallRequest(BaseModel):
    actor: str = "founder"


class ProjectKeyView(BaseModel):
    key_id: str
    project_id: str
    label: str
    key_prefix: str
    scopes: list[str]
    revoked: bool
    last_used_at: str | None = None
    created_at: str


class VaultObjectView(BaseModel):
    object_key: str
    storage_backend: str
    bucket_name: str
    project_id: str | None = None
    object_type: str
    size_bytes: int
    sha256: str
    pinned: bool
    expires_at: str | None = None
    deleted_at: str | None = None
    created_at: str


class VaultPruneRequest(BaseModel):
    dry_run: bool = False
    storage_backend: ArtifactBackend | None = None
    actor: str = "founder"


class VaultPruneResponse(BaseModel):
    dry_run: bool
    pruned_count: int
    reclaimed_bytes: int
    pruned_keys: list[str]


class ChaosInjectRequest(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    provider_id: str
    fault_type: ChaosFaultType
    remaining_hits: int = Field(default=1, ge=1, le=20)
    error_message: str | None = None
    usd_delta: float = Field(default=0.0, ge=0.0)


class PolicyDecision(BaseModel):
    provider_id: str
    allowed: bool
    stage: str
    reason_code: str
    reason: str
