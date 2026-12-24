"""Typed Pydantic v2 response models for the Virtual GPU Studio Python SDK."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class QuotaBucket(BaseModel):
    model_config = ConfigDict(extra="allow")

    quota_id: str
    provider_id: str
    unit: str
    reset_cadence: str
    reset_day_of_month: int | None = None
    period_start_at: str
    period_end_at: str | None = None
    hard_allowance: float
    soft_stop_limit: float
    local_estimated_used: float = 0.0
    operator_verified_used: float | None = None
    operator_verified_at: str | None = None
    live_api_remaining: float | None = None
    live_api_updated_at: str | None = None
    effective_used: float = 0.0
    utilization_pct: float = 0.0
    provenance_badge: str = "LOCAL_ESTIMATE"


class CircuitBreakerStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider_id: str
    state: str
    consecutive_failures: int = 0
    first_failure_at: str | None = None
    last_failure_at: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    tripped_at: str | None = None
    cooldown_until: str | None = None
    requires_founder_ack: bool = False


class ProviderSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider_id: str
    enabled: bool
    portal_spend_limit_confirmed: bool = False
    soft_cap_pct: float = 0.90
    warning_pct: float = 0.80
    cost_safety_multiplier: float = 1.0
    custom_concurrency_cap: int | None = None
    priority_weight: int = 100
    updated_at: str = ""


class ProviderStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider_id: str
    display_name: str
    bucket: str
    lane: str
    supports_commercial: bool = False
    allows_private_data: bool = False
    max_vram_gb: float = 0.0
    max_concurrency: int = 1
    supported_tasks: list[str] = Field(default_factory=list)
    pricing_rates: dict[str, Any] = Field(default_factory=dict)
    data_source_badge: str = "LOCAL_ESTIMATE"
    portal_url: str | None = None
    locked_reason: str | None = None
    settings: ProviderSettings
    breaker: CircuitBreakerStatus
    quotas: list[QuotaBucket] = Field(default_factory=list)


class AlertItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    alert_id: str
    severity: str
    category: str
    provider_id: str | None = None
    job_id: str | None = None
    title: str
    message: str
    acknowledged: bool = False
    webhook_dispatched: bool = False
    created_at: str = ""


class StudioSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    strict_no_card_mode: bool = True
    global_kill_switch: bool = False
    active_artifact_backend: str = "local_cas"
    webhook_discord_url_ref: str | None = None
    windows_toast_enabled: bool = True
    updated_at: str = ""


class ClusterStatus(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str
    version: str | None = None
    strict_no_card_mode: bool = True
    global_kill_switch: bool = False
    active_artifact_backend: str | None = None
    active_providers_count: int = 0
    blender_53_detected: bool = False
    providers: list[ProviderStatus] = Field(default_factory=list)
    alerts: list[AlertItem] = Field(default_factory=list)
    health: dict[str, Any] = Field(default_factory=dict)
    studio_settings: StudioSettings | None = None


class JobAttempt(BaseModel):
    model_config = ConfigDict(extra="allow")

    attempt_id: str
    job_id: str
    attempt_number: int
    provider_id: str
    status: str
    http_status: int | None = None
    cold_start_ms: int | None = None
    wall_duration_ms: int | None = None
    estimated_usd_equiv: float = 0.0
    remote_job_ref: str | None = None
    error_detail: str | None = None
    started_at: str = ""
    completed_at: str | None = None


class JobResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    job_id: str
    parent_batch_id: str | None = None
    project_id: str
    lane: str
    execution_mode: str = "SINGLE_FASTEST"
    task_type: str
    vram_min_gb: float = 0.0
    privacy_level: str = "PUBLIC"
    commercial_flag: bool = False
    max_budget_usd_equiv: float = 0.0
    fallback_policy: str = "FAILOVER_TO_LOCAL"
    status: str
    selected_provider_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str = ""
    attempts: list[JobAttempt] = Field(default_factory=list)
    failover_chain: list[str] = Field(default_factory=list)


class FanoutResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    batch_id: str
    status: str
    execution_mode: str = "PARALLEL_FANOUT"
    shard_count: int
    estimated_usd_equiv: float = 0.0
    requires_confirmation: bool = False
    confirmation_reason: str | None = None
    speed_label: str = "PARALLEL_FANOUT (Multi-Job Concurrent Shards)"
    shards: list[JobResult] = Field(default_factory=list)
    frame_manifest: list[dict[str, Any]] = Field(default_factory=list)
    provider_shard_counts: dict[str, int] = Field(default_factory=dict)
    total_usd_equiv: float = 0.0
    failed_shard_count: int = 0
