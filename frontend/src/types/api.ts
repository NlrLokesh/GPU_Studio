export type UiMode = "simple" | "engineer";

export type ProjectType = "WEBSITE" | "VOICE_APP" | "BLENDER_3D" | "AI_BOT" | "OTHER";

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

export type AlertSeverity = "INFO" | "WARNING" | "CRITICAL" | "EMERGENCY";

export type ArtifactBackend = "local_cas" | "b2_private" | "cloudflare_r2";

export type FallbackPolicy =
  | "FAILOVER_TO_LOCAL"
  | "FAILOVER_CLOUD_ONLY"
  | "STRICT_SINGLE_PROVIDER";

export type JobStatus =
  | "PENDING"
  | "RUNNING"
  | "QUEUED"
  | "COMPLETED"
  | "FAILED"
  | "POLICY_REJECTED"
  | "BLOCKED_KILL_SWITCH"
  | "PREVIEW_REQUIRED";

export type TelemetryEventType =
  | "PROVIDER_STATE_CHANGED"
  | "QUOTA_UPDATED"
  | "JOB_UPDATE"
  | "FAILOVER_TRIGGERED"
  | "ALERT_FIRED"
  | "KILL_SWITCH_CHANGED"
  | "MCP_STATUS_CHANGED";

export type ChaosFaultType =
  | "SIMULATE_MODAL_27_CAP"
  | "SIMULATE_HTTP_402"
  | "SIMULATE_SERVICE_DISCONTINUED"
  | "SIMULATE_TIMEOUT"
  | "SIMULATE_HTTP_500";

export type PageId =
  | "overview"
  | "providers"
  | "projects"
  | "chaos"
  | "batch"
  | "vault"
  | "mcp"
  | "alerts";

export interface HealthResponse {
  status: string;
  version: string;
  db_journal_mode: string;
  blender_53_detected: boolean;
  blender_executable: string | null;
  strict_no_card_mode: boolean;
  global_kill_switch: boolean;
  active_providers_count: number;
}

export interface StudioSettings {
  strict_no_card_mode: boolean;
  global_kill_switch: boolean;
  active_artifact_backend: ArtifactBackend;
  webhook_discord_url_ref: string | null;
  windows_toast_enabled: boolean;
  mcp_bridge_enabled: boolean;
  last_mcp_activity_at: string | null;
  updated_at: string;
}

export interface StudioSettingsUpdateRequest {
  strict_no_card_mode?: boolean;
  active_artifact_backend?: ArtifactBackend;
  webhook_discord_url_ref?: string | null;
  windows_toast_enabled?: boolean;
  mcp_bridge_enabled?: boolean;
  actor?: string;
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
  provenance_badge: ProvenanceBadge;
}

export interface CircuitBreaker {
  provider_id: string;
  state: BreakerState;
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

export interface Provider {
  provider_id: string;
  display_name: string;
  bucket: BucketType;
  lane: string;
  supports_commercial: boolean;
  allows_private_data: boolean;
  max_vram_gb: number;
  max_concurrency: number;
  supported_tasks: string[];
  pricing_rates: Record<string, unknown>;
  data_source_badge: ProvenanceBadge;
  portal_url: string | null;
  locked_reason: string | null;
  settings: ProviderSettings;
  breaker: CircuitBreaker;
  quotas: QuotaBucket[];
}

export interface ProviderSettingsUpdateRequest {
  enabled?: boolean;
  portal_spend_limit_confirmed?: boolean;
  soft_cap_pct?: number;
  warning_pct?: number;
  cost_safety_multiplier?: number;
  custom_concurrency_cap?: number;
  priority_weight?: number;
}

export interface RecalibrateRequest {
  quota_id?: string | null;
  observed_used: number;
  notes?: string;
  actor?: string;
  reset_soft_cap_if_below?: boolean;
  founder_confirmed?: boolean;
}

export interface RecalibrateResponse {
  provider_id: string;
  quota: QuotaBucket;
  breaker: CircuitBreaker;
}

export interface TripOrResetBreakerRequest {
  action: "trip" | "reset";
  state?: BreakerState | null;
  error_code?: string | null;
  error_message?: string | null;
  founder_confirmed?: boolean;
  actor?: string;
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

export interface Job {
  job_id: string;
  parent_batch_id: string | null;
  project_id: string;
  lane: string;
  execution_mode: ExecutionMode;
  task_type: string;
  vram_min_gb: number;
  privacy_level: PrivacyLevel;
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

export interface JobSubmitRequest {
  project_id?: string;
  lane?: LaneType;
  execution_mode?: ExecutionMode;
  task_type?: TaskType;
  vram_min_gb?: number;
  privacy_level?: PrivacyLevel;
  commercial_flag?: boolean;
  max_budget_usd_equiv?: number;
  fallback_policy?: FallbackPolicy;
  preferred_provider_id?: string | null;
  required_provider_id?: string | null;
  idempotency_key?: string | null;
  payload?: Record<string, unknown>;
}

export interface FanoutRequest {
  project_id?: string;
  task_type?: TaskType;
  lane?: LaneType;
  vram_min_gb?: number;
  privacy_level?: PrivacyLevel;
  commercial_flag?: boolean;
  max_budget_usd_equiv?: number;
  estimated_usd_per_shard?: number;
  fallback_policy?: FallbackPolicy;
  shards: Array<Record<string, unknown>>;
  confirmed?: boolean;
  idempotency_key?: string | null;
  preferred_provider_id?: string | null;
}

export interface FrameManifestEntry {
  shard_index: number;
  frame?: number | string;
  job_id?: string;
  provider_id?: string | null;
  status?: string;
  sha256?: string;
  [key: string]: unknown;
}

export interface FanoutResponse {
  batch_id: string;
  status: string;
  execution_mode: ExecutionMode;
  shard_count: number;
  estimated_usd_equiv: number;
  requires_confirmation: boolean;
  confirmation_reason: string | null;
  speed_label: string;
  shards: Job[];
  frame_manifest: FrameManifestEntry[];
  provider_shard_counts: Record<string, number>;
  total_usd_equiv: number;
  failed_shard_count: number;
}

export interface Alert {
  alert_id: string;
  severity: AlertSeverity;
  category: string;
  provider_id: string | null;
  job_id: string | null;
  title: string;
  message: string;
  acknowledged: boolean;
  webhook_dispatched: boolean;
  created_at: string;
}

export interface AuditLog {
  audit_id: string;
  actor: string;
  action: string;
  target_type: string;
  target_id: string | null;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface Project {
  project_id: string;
  name: string;
  default_commercial: boolean;
  default_privacy: PrivacyLevel;
  daily_usd_equiv_cap: number;
  rpm_limit: number;
  active: boolean;
  project_type: ProjectType;
  local_origin: string | null;
  is_sample: boolean;
  created_at: string;
  active_key_count: number;
}

export interface ProjectCreateRequest {
  name: string;
  project_type?: ProjectType;
  is_commercial?: boolean;
  has_private_data?: boolean;
  local_origin?: string | null;
  daily_usd_equiv_cap?: number;
  rpm_limit?: number;
  key_label?: string;
}

export interface ProjectUpdateRequest {
  name?: string;
  project_type?: ProjectType;
  is_commercial?: boolean;
  has_private_data?: boolean;
  default_commercial?: boolean;
  default_privacy?: PrivacyLevel;
  active?: boolean;
  local_origin?: string | null;
  daily_usd_equiv_cap?: number;
  rpm_limit?: number;
}

export interface ProjectCreatedResponse {
  project: Project;
  api_key: ProjectKeyCreated;
}

export interface ProviderConnectionField {
  key: string;
  label: string;
  secret: boolean;
  required: boolean;
  configured: boolean;
  placeholder: string;
}

export interface ProviderConnectionInfo {
  provider_id: string;
  credentials_configured: boolean;
  required_fields: ProviderConnectionField[];
  signup_url: string | null;
  plain_english_guide: string;
  is_locked_paid: boolean;
  connection_status: string;
}

export interface ProviderConnectRequest {
  credentials: Record<string, string>;
  portal_spend_limit_confirmed?: boolean | null;
  test_connection?: boolean;
  actor?: string;
}

export interface ProviderConnectResponse {
  provider: Provider;
  connection: ProviderConnectionInfo;
  probe_status: string;
  probe_message: string;
  warning: string | null;
}

export interface ProviderDisconnectRequest {
  clear_credentials?: boolean;
  actor?: string;
}

export interface ProviderDisconnectResponse {
  provider: Provider;
  connection: ProviderConnectionInfo;
}

export interface McpStatusResponse {
  installed_in_antigravity: boolean;
  bridge_paused: boolean;
  mcp_bridge_enabled: boolean;
  config_path: string;
  other_servers_count: number;
  server_name: string;
  last_mcp_activity_at: string | null;
}

export interface McpInstallResponse extends McpStatusResponse {
  backup_path: string | null;
  self_test: McpSelfTestResponse | null;
}

export interface McpUninstallResponse extends McpStatusResponse {
  backup_path: string | null;
  removed: boolean;
}

export interface LiveActiveJob {
  job_id: string;
  project_id: string;
  project_name: string;
  task_type: string;
  status: string;
  provider_id: string;
  provider_display_name: string;
  elapsed_seconds: number;
}

export interface LiveActiveGpu {
  status: "BUSY" | "READY" | "FROZEN";
  provider_id: string;
  display_name: string;
  task_type: string | null;
  job_id: string | null;
  elapsed_seconds: number;
  backup_chain: Array<{ provider_id: string; display_name: string }>;
}

export interface LiveConnectedProvider {
  provider_id: string;
  display_name: string;
  bucket: BucketType;
  lane: string;
  credentials_configured: boolean;
  enabled: boolean;
  state: BreakerState;
  locked_reason: string | null;
  connected: boolean;
  priority_weight: number;
}

export interface LiveAntigravityBridge {
  installed_in_config: boolean;
  mcp_paused: boolean;
  mcp_bridge_enabled: boolean;
  config_path: string;
  last_seen_at: string | null;
}

export interface LiveConnectedApp {
  project_id: string;
  name: string;
  project_type: ProjectType;
  active: boolean;
  is_sample: boolean;
  local_origin: string | null;
  default_commercial: boolean;
  default_privacy: PrivacyLevel;
  active_key_count: number;
}

export interface LiveSummaryResponse {
  active_jobs: LiveActiveJob[];
  active_gpu_right_now: LiveActiveGpu;
  connected_gpu_providers: LiveConnectedProvider[];
  connected_gpu_count: number;
  antigravity_bridge: LiveAntigravityBridge;
  connected_apps: {
    connected_count: number;
    paused_count: number;
    apps: LiveConnectedApp[];
  };
}

export interface ProjectKey {
  key_id: string;
  project_id: string;
  label: string;
  key_prefix: string;
  scopes: string[];
  revoked: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface ProjectKeyCreated {
  key_id: string;
  project_id: string;
  label: string;
  key_prefix: string;
  raw_api_key: string;
  scopes: string[];
  created_at: string;
}

export interface ProjectKeyCreateRequest {
  label: string;
  scopes?: string[];
}

export interface VaultObject {
  object_key: string;
  storage_backend: string;
  bucket_name: string;
  project_id: string | null;
  object_type: string;
  size_bytes: number;
  sha256: string;
  pinned: boolean;
  expires_at: string | null;
  deleted_at: string | null;
  created_at: string;
}

export interface VaultPruneRequest {
  dry_run?: boolean;
  storage_backend?: ArtifactBackend | null;
  actor?: string;
}

export interface VaultPruneResponse {
  dry_run: boolean;
  pruned_count: number;
  reclaimed_bytes: number;
  pruned_keys: string[];
}

export interface ChaosInjectRequest {
  provider_id: string;
  fault_type: ChaosFaultType;
  remaining_hits?: number;
  error_message?: string | null;
  usd_delta?: number;
}

export interface McpConfigResponse {
  server_name: string;
  transport: string;
  python_executable: string;
  script_path: string;
  script_exists: boolean;
  gateway_url: string;
  expected_tools: string[];
  mcp_config: Record<string, unknown>;
}

export interface McpSelfTestRequest {
  timeout_seconds?: number;
  gateway_url?: string | null;
  check_live_status?: boolean;
}

export interface McpSelfTestResponse {
  ok: boolean;
  error?: string;
  latency_ms?: number;
  returncode?: number;
  stdout_clean: boolean;
  initialize_ok?: boolean;
  exact_tool_match?: boolean;
  live_status_checked?: boolean;
  live_status_ok?: boolean;
  server_info?: { name?: string; version?: string } | null;
  tools: string[];
  expected_tools?: string[];
  parse_errors?: string[];
  stderr_preview?: string;
}

export interface TelemetryEvent {
  event_type: TelemetryEventType;
  timestamp: string;
  provider_id: string | null;
  job_id: string | null;
  payload: Record<string, unknown>;
}
