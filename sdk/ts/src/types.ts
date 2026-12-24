/** Strict TypeScript domain contracts for the Virtual GPU Studio gateway. */

export type BucketType = "ZERO_CARD" | "CARD_VERIFIED" | "SUNSET_WATCHLIST";

export type ProvenanceBadge =
  | "LOCAL_ESTIMATE"
  | "OPERATOR_VERIFIED"
  | "LIVE_PROVIDER_API";

export type BreakerState =
  | "HEALTHY"
  | "WARMING"
  | "DEGRADED_SLOW"
  | "SOFT_CAP_LOCKED"
  | "EXHAUSTED_STOPPED"
  | "SERVICE_DISCONTINUED_HALTED"
  | "MANUAL_RESET_REQUIRED";

export type ExecutionMode = "SINGLE_FASTEST" | "PARALLEL_FANOUT";

export type PrivacyLevel = "PUBLIC" | "INTERNAL" | "PRIVATE_SENSITIVE";

export type LaneType = "LANE_A" | "LANE_B" | "STORAGE" | "DEMO_ONLY" | "WATCHLIST";

export type TaskType =
  | "TTS_INFER"
  | "BLENDER_RENDER"
  | "AUDIO_EMBED"
  | "LLM_FAST"
  | "VISION_CHECK"
  | "TRAIN_JOB"
  | "STORAGE_OP"
  | "DEMO_VIEW";

export type FallbackPolicy =
  | "FAILOVER_TO_LOCAL"
  | "FAILOVER_CLOUD_ONLY"
  | "STRICT_SINGLE_PROVIDER";

export type JobStatus =
  | "PENDING"
  | "RUNNING"
  | "QUEUED"
  | "COMPLETED"
  | "PARTIAL_COMPLETED"
  | "FAILED"
  | "POLICY_REJECTED"
  | "BLOCKED_KILL_SWITCH"
  | "PREVIEW_REQUIRED";

export type TrainingTarget = "auto" | "kaggle" | "colab";

export type FetchFunction = (
  input: string | URL | Request,
  init?: RequestInit,
) => Promise<Response>;

export interface GpuStudioClientOptions {
  baseUrl?: string;
  apiKey?: string;
  timeoutMs?: number;
  fetchImpl?: FetchFunction;
}

export interface QuotaBucket {
  quota_id: string;
  provider_id: string;
  unit: string;
  reset_cadence: string;
  reset_day_of_month: number | null;
  period_start_at: string;
  period_end_at: string | null;
  hard_allowance: number;
  soft_stop_limit: number;
  local_estimated_used: number;
  operator_verified_used: number | null;
  operator_verified_at: string | null;
  live_api_remaining: number | null;
  live_api_updated_at: string | null;
  effective_used: number;
  utilization_pct: number;
  provenance_badge: ProvenanceBadge | string;
}

export interface CircuitBreakerStatus {
  provider_id: string;
  state: BreakerState | string;
  consecutive_failures: number;
  first_failure_at: string | null;
  last_failure_at: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  tripped_at: string | null;
  cooldown_until: string | null;
  requires_founder_ack: boolean;
}

export interface ProviderSettings {
  provider_id: string;
  enabled: boolean;
  portal_spend_limit_confirmed: boolean;
  soft_cap_pct: number;
  warning_pct: number;
  cost_safety_multiplier: number;
  custom_concurrency_cap: number | null;
  priority_weight: number;
  updated_at: string;
}

export interface ProviderStatus {
  provider_id: string;
  display_name: string;
  bucket: BucketType | string;
  lane: LaneType | string;
  supports_commercial: boolean;
  allows_private_data: boolean;
  max_vram_gb: number;
  max_concurrency: number;
  supported_tasks: string[];
  pricing_rates: Record<string, unknown>;
  data_source_badge: ProvenanceBadge | string;
  portal_url: string | null;
  locked_reason: string | null;
  settings: ProviderSettings;
  breaker: CircuitBreakerStatus;
  quotas: QuotaBucket[];
}

export interface AlertItem {
  alert_id: string;
  severity: string;
  category: string;
  provider_id: string | null;
  job_id: string | null;
  title: string;
  message: string;
  acknowledged: boolean;
  webhook_dispatched: boolean;
  created_at: string;
}

export interface StudioSettings {
  strict_no_card_mode: boolean;
  global_kill_switch: boolean;
  active_artifact_backend: string;
  webhook_discord_url_ref: string | null;
  windows_toast_enabled: boolean;
  updated_at: string;
}

export interface ClusterStatus {
  status: string;
  version: string | null;
  strict_no_card_mode: boolean;
  global_kill_switch: boolean;
  active_artifact_backend: string | null;
  active_providers_count: number;
  blender_53_detected: boolean;
  providers: ProviderStatus[];
  alerts: AlertItem[];
  health: Record<string, unknown>;
  studio_settings: StudioSettings | null;
}

export interface JobSubmitOptions {
  projectId?: string;
  taskType: Exclude<TaskType, "TRAIN_JOB" | "STORAGE_OP" | "DEMO_VIEW"> | string;
  payload: Record<string, unknown>;
  privacyLevel?: PrivacyLevel;
  commercialFlag?: boolean;
  vramMinGb?: number;
  maxBudgetUsdEquiv?: number;
  fallbackPolicy?: FallbackPolicy;
  preferredProviderId?: string | null;
  requiredProviderId?: string | null;
  idempotencyKey?: string | null;
}

export interface JobAttempt {
  attempt_id: string;
  job_id: string;
  attempt_number: number;
  provider_id: string;
  status: string;
  http_status: number | null;
  cold_start_ms: number | null;
  wall_duration_ms: number | null;
  estimated_usd_equiv: number;
  remote_job_ref: string | null;
  error_detail: string | null;
  started_at: string;
  completed_at: string | null;
}

export interface JobResult {
  job_id: string;
  parent_batch_id: string | null;
  project_id: string;
  lane: string;
  execution_mode: ExecutionMode | string;
  task_type: string;
  vram_min_gb: number;
  privacy_level: PrivacyLevel | string;
  commercial_flag: boolean;
  max_budget_usd_equiv: number;
  fallback_policy: string;
  status: JobStatus | string;
  selected_provider_id: string | null;
  idempotency_key: string | null;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
  attempts: JobAttempt[];
  failover_chain: string[];
}

export interface FanoutOptions {
  projectId?: string;
  taskType?: TaskType | string;
  shards: Array<Record<string, unknown>>;
  lane?: LaneType | string;
  privacyLevel?: PrivacyLevel;
  commercialFlag?: boolean;
  vramMinGb?: number;
  maxBudgetUsdEquiv?: number;
  estimatedUsdPerShard?: number;
  fallbackPolicy?: FallbackPolicy;
  preferredProviderId?: string | null;
  confirmed?: boolean;
  idempotencyKey?: string | null;
  raiseOnPreview?: boolean;
}

export interface FanoutResult {
  batch_id: string;
  status: JobStatus | string;
  execution_mode: ExecutionMode | string;
  shard_count: number;
  estimated_usd_equiv: number;
  requires_confirmation: boolean;
  confirmation_reason: string | null;
  speed_label: string;
  shards: JobResult[];
  frame_manifest: Array<Record<string, unknown>>;
  provider_shard_counts: Record<string, number>;
  total_usd_equiv: number;
  failed_shard_count: number;
}

export interface TrainingOptions {
  projectId?: string;
  payload: Record<string, unknown>;
  taskType?: TaskType | string;
  target?: TrainingTarget;
  privacyLevel?: PrivacyLevel;
  commercialFlag?: boolean;
  vramMinGb?: number;
  maxBudgetUsdEquiv?: number;
  fallbackPolicy?: FallbackPolicy;
  idempotencyKey?: string | null;
}

export interface EmergencyStopOptions {
  scope?: "global" | "provider";
  providerId?: string;
  reason?: string;
  engaged?: boolean;
}
