import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import type {
  Alert,
  AuditLog,
  BreakerState,
  ChaosInjectRequest,
  FanoutRequest,
  FanoutResponse,
  HealthResponse,
  Job,
  JobSubmitRequest,
  LiveSummaryResponse,
  McpConfigResponse,
  McpSelfTestResponse,
  McpStatusResponse,
  Project,
  ProjectCreateRequest,
  ProjectKey,
  ProjectUpdateRequest,
  Provider,
  ProviderConnectRequest,
  ProviderDisconnectRequest,
  RecalibrateRequest,
  StudioSettings,
  TripOrResetBreakerRequest,
  VaultObject,
  VaultPruneRequest,
} from "../types/api";
import { MockWebSocket } from "./setup";

interface RecordedCall {
  method: string;
  url: string;
  body: unknown;
}

interface MockBackendState {
  health: HealthResponse;
  studioSettings: StudioSettings;
  providers: Provider[];
  projects: Project[];
  keysByProject: Record<string, ProjectKey[]>;
  jobs: Job[];
  alerts: Alert[];
  auditLogs: AuditLog[];
  vaultObjects: VaultObject[];
  chaosFaults: ChaosInjectRequest[];
  mcpConfig: McpConfigResponse;
  mcpSelfTest: McpSelfTestResponse;
  mcpStatus: McpStatusResponse;
  providerCreds: Record<string, boolean>;
  calls: RecordedCall[];
}

function makeDefaultBackendState(): MockBackendState {
  const nowIso = "2026-12-24T12:00:00Z";
  return {
    health: {
      status: "ok",
      version: "1.1.1",
      db_journal_mode: "wal",
      blender_53_detected: true,
      blender_executable: "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe",
      strict_no_card_mode: true,
      global_kill_switch: false,
      active_providers_count: 7,
    },
    studioSettings: {
      strict_no_card_mode: true,
      global_kill_switch: false,
      active_artifact_backend: "local_cas",
      webhook_discord_url_ref: null,
      windows_toast_enabled: true,
      mcp_bridge_enabled: true,
      last_mcp_activity_at: null,
      updated_at: nowIso,
    },
    providers: [
      {
        provider_id: "local_cpu",
        display_name: "Local Workstation CPU/GPU Fallback",
        bucket: "ZERO_CARD",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 8,
        max_concurrency: 2,
        supported_tasks: ["TTS_INFER", "BLENDER_RENDER", "LLM_FAST", "AUDIO_EMBED", "VISION_CHECK"],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: null,
        locked_reason: null,
        settings: {
          provider_id: "local_cpu",
          enabled: true,
          portal_spend_limit_confirmed: true,
          soft_cap_pct: 100,
          warning_pct: 90,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 2,
          priority_weight: 10,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "local_cpu",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [],
      },
      {
        provider_id: "workers_ai",
        display_name: "Cloudflare Workers AI Free",
        bucket: "ZERO_CARD",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 16,
        max_concurrency: 4,
        supported_tasks: ["LLM_FAST", "TTS_INFER", "AUDIO_EMBED", "VISION_CHECK", "BLENDER_RENDER"],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: "https://dash.cloudflare.com",
        locked_reason: null,
        settings: {
          provider_id: "workers_ai",
          enabled: true,
          portal_spend_limit_confirmed: true,
          soft_cap_pct: 80,
          warning_pct: 60,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 4,
          priority_weight: 85,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "workers_ai",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "workers_ai_neurons",
            provider_id: "workers_ai",
            unit: "neurons",
            reset_cadence: "DAILY_UTC",
            reset_day_of_month: null,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 10000,
            soft_stop_limit: 8000,
            local_estimated_used: 1200,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 1200,
            utilization_pct: 12,
            provenance_badge: "LOCAL_ESTIMATE",
          },
        ],
      },
      {
        provider_id: "groq_free",
        display_name: "Groq Free API",
        bucket: "ZERO_CARD",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 24,
        max_concurrency: 2,
        supported_tasks: ["LLM_FAST", "VISION_CHECK"],
        pricing_rates: {},
        data_source_badge: "LIVE_PROVIDER_API",
        portal_url: "https://console.groq.com",
        locked_reason: null,
        settings: {
          provider_id: "groq_free",
          enabled: true,
          portal_spend_limit_confirmed: true,
          soft_cap_pct: 85,
          warning_pct: 70,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 2,
          priority_weight: 90,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "groq_free",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "groq_daily_requests",
            provider_id: "groq_free",
            unit: "requests",
            reset_cadence: "DAILY_UTC",
            reset_day_of_month: null,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 14400,
            soft_stop_limit: 12000,
            local_estimated_used: 400,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: 14000,
            live_api_updated_at: nowIso,
            effective_used: 400,
            utilization_pct: 2.78,
            provenance_badge: "LIVE_PROVIDER_API",
          },
        ],
      },
      {
        provider_id: "gemini_free",
        display_name: "Google AI Studio Gemini Free",
        bucket: "ZERO_CARD",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: false,
        max_vram_gb: 16,
        max_concurrency: 2,
        supported_tasks: ["LLM_FAST", "VISION_CHECK"],
        pricing_rates: {},
        data_source_badge: "OPERATOR_VERIFIED",
        portal_url: "https://aistudio.google.com",
        locked_reason: null,
        settings: {
          provider_id: "gemini_free",
          enabled: true,
          portal_spend_limit_confirmed: true,
          soft_cap_pct: 85,
          warning_pct: 70,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 2,
          priority_weight: 70,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "gemini_free",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "gemini_daily_requests",
            provider_id: "gemini_free",
            unit: "requests",
            reset_cadence: "DAILY_UTC",
            reset_day_of_month: null,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 1500,
            soft_stop_limit: 1200,
            local_estimated_used: 250,
            operator_verified_used: 250,
            operator_verified_at: nowIso,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 250,
            utilization_pct: 16.7,
            provenance_badge: "OPERATOR_VERIFIED",
          },
        ],
      },
      {
        provider_id: "b2_private",
        display_name: "Backblaze B2 Private Vault",
        bucket: "ZERO_CARD",
        lane: "STORAGE",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 0,
        max_concurrency: 4,
        supported_tasks: ["STORAGE_OP"],
        pricing_rates: {},
        data_source_badge: "OPERATOR_VERIFIED",
        portal_url: "https://secure.backblaze.com",
        locked_reason: null,
        settings: {
          provider_id: "b2_private",
          enabled: true,
          portal_spend_limit_confirmed: true,
          soft_cap_pct: 85,
          warning_pct: 70,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 4,
          priority_weight: 60,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "b2_private",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "b2_storage_gb",
            provider_id: "b2_private",
            unit: "GiB",
            reset_cadence: "MONTHLY_ROLLING",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 10,
            soft_stop_limit: 8.5,
            local_estimated_used: 1.25,
            operator_verified_used: 1.25,
            operator_verified_at: nowIso,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 1.25,
            utilization_pct: 12.5,
            provenance_badge: "OPERATOR_VERIFIED",
          },
          {
            quota_id: "b2_egress_gb",
            provider_id: "b2_private",
            unit: "GiB",
            reset_cadence: "MONTHLY_ROLLING",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 30,
            soft_stop_limit: 20,
            local_estimated_used: 2.0,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 2.0,
            utilization_pct: 6.7,
            provenance_badge: "LOCAL_ESTIMATE",
          },
        ],
      },
      {
        provider_id: "modal",
        display_name: "Modal Starter ($30/mo Free Credits)",
        bucket: "CARD_VERIFIED",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 80,
        max_concurrency: 6,
        supported_tasks: ["BLENDER_RENDER", "TTS_INFER", "LLM_FAST", "AUDIO_EMBED"],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: "https://modal.com/settings",
        locked_reason: null,
        settings: {
          provider_id: "modal",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 90,
          warning_pct: 75,
          cost_safety_multiplier: 1.25,
          custom_concurrency_cap: 6,
          priority_weight: 95,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "modal",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "modal_monthly_usd",
            provider_id: "modal",
            unit: "usd",
            reset_cadence: "MONTHLY_ANCHOR",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 30,
            soft_stop_limit: 27,
            local_estimated_used: 0,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 0,
            utilization_pct: 0,
            provenance_badge: "LOCAL_ESTIMATE",
          },
        ],
      },
      {
        provider_id: "cloudflare_r2",
        display_name: "Cloudflare R2 Free Tier Vault",
        bucket: "CARD_VERIFIED",
        lane: "STORAGE",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 0,
        max_concurrency: 4,
        supported_tasks: ["STORAGE_OP"],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: "https://dash.cloudflare.com",
        locked_reason: null,
        settings: {
          provider_id: "cloudflare_r2",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 85,
          warning_pct: 70,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 4,
          priority_weight: 50,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "cloudflare_r2",
          state: "HEALTHY",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: null,
          last_error_message: null,
          tripped_at: null,
          cooldown_until: null,
          requires_founder_ack: false,
        },
        quotas: [
          {
            quota_id: "r2_storage_gb",
            provider_id: "cloudflare_r2",
            unit: "GiB",
            reset_cadence: "MONTHLY_ANCHOR",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 10,
            soft_stop_limit: 8.5,
            local_estimated_used: 0.4,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: 9.6,
            live_api_updated_at: nowIso,
            effective_used: 0.4,
            utilization_pct: 4.0,
            provenance_badge: "LIVE_PROVIDER_API",
          },
          {
            quota_id: "r2_class_a_ops",
            provider_id: "cloudflare_r2",
            unit: "ops",
            reset_cadence: "MONTHLY_ANCHOR",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 1000000,
            soft_stop_limit: 800000,
            local_estimated_used: 15000,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 15000,
            utilization_pct: 1.5,
            provenance_badge: "LOCAL_ESTIMATE",
          },
          {
            quota_id: "r2_class_b_ops",
            provider_id: "cloudflare_r2",
            unit: "ops",
            reset_cadence: "MONTHLY_ANCHOR",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 10000000,
            soft_stop_limit: 8000000,
            local_estimated_used: 90000,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 90000,
            utilization_pct: 0.9,
            provenance_badge: "LOCAL_ESTIMATE",
          },
        ],
      },
      {
        provider_id: "beam",
        display_name: "Beam Cloud (Quarantined)",
        bucket: "CARD_VERIFIED",
        lane: "LANE_A",
        supports_commercial: true,
        allows_private_data: true,
        max_vram_gb: 24,
        max_concurrency: 1,
        supported_tasks: ["LLM_FAST"],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: "https://beam.cloud",
        locked_reason: "PAID_GATED_DISABLED",
        settings: {
          provider_id: "beam",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 90,
          warning_pct: 75,
          cost_safety_multiplier: 1.25,
          custom_concurrency_cap: 1,
          priority_weight: 0,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "beam",
          state: "MANUAL_RESET_REQUIRED",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: "PAID_GATED_DISABLED",
          last_error_message: "Paid baseline required — quarantined.",
          tripped_at: nowIso,
          cooldown_until: null,
          requires_founder_ack: true,
        },
        quotas: [
          {
            quota_id: "beam_monthly_usd",
            provider_id: "beam",
            unit: "usd",
            reset_cadence: "MONTHLY_ANCHOR",
            reset_day_of_month: 1,
            period_start_at: nowIso,
            period_end_at: null,
            hard_allowance: 0,
            soft_stop_limit: 0,
            local_estimated_used: 0,
            operator_verified_used: null,
            operator_verified_at: null,
            live_api_remaining: null,
            live_api_updated_at: null,
            effective_used: 0,
            utilization_pct: 0,
            provenance_badge: "LOCAL_ESTIMATE",
          },
        ],
      },
      {
        provider_id: "sagemaker_studio_lab",
        display_name: "Amazon SageMaker Studio Lab",
        bucket: "SUNSET_WATCHLIST",
        lane: "WATCHLIST",
        supports_commercial: false,
        allows_private_data: false,
        max_vram_gb: 16,
        max_concurrency: 0,
        supported_tasks: [],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: null,
        locked_reason: "SUNSET_WATCHLIST",
        settings: {
          provider_id: "sagemaker_studio_lab",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 80,
          warning_pct: 60,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 0,
          priority_weight: 0,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "sagemaker_studio_lab",
          state: "SERVICE_DISCONTINUED_HALTED",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: "SUNSET_WATCHLIST",
          last_error_message: "Closed to new free accounts — display only.",
          tripped_at: nowIso,
          cooldown_until: null,
          requires_founder_ack: true,
        },
        quotas: [],
      },
      {
        provider_id: "lightning_ai",
        display_name: "Lightning AI Free Studio",
        bucket: "SUNSET_WATCHLIST",
        lane: "WATCHLIST",
        supports_commercial: false,
        allows_private_data: false,
        max_vram_gb: 16,
        max_concurrency: 0,
        supported_tasks: [],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: null,
        locked_reason: "SUNSET_WATCHLIST",
        settings: {
          provider_id: "lightning_ai",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 80,
          warning_pct: 60,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 0,
          priority_weight: 0,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "lightning_ai",
          state: "SERVICE_DISCONTINUED_HALTED",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: "SUNSET_WATCHLIST",
          last_error_message: "Unstable free credits — never routed.",
          tripped_at: nowIso,
          cooldown_until: null,
          requires_founder_ack: true,
        },
        quotas: [],
      },
      {
        provider_id: "paperspace_gradient",
        display_name: "Paperspace Gradient Free",
        bucket: "SUNSET_WATCHLIST",
        lane: "WATCHLIST",
        supports_commercial: false,
        allows_private_data: false,
        max_vram_gb: 8,
        max_concurrency: 0,
        supported_tasks: [],
        pricing_rates: {},
        data_source_badge: "LOCAL_ESTIMATE",
        portal_url: null,
        locked_reason: "SUNSET_WATCHLIST",
        settings: {
          provider_id: "paperspace_gradient",
          enabled: false,
          portal_spend_limit_confirmed: false,
          soft_cap_pct: 80,
          warning_pct: 60,
          cost_safety_multiplier: 1.0,
          custom_concurrency_cap: 0,
          priority_weight: 0,
          updated_at: nowIso,
        },
        breaker: {
          provider_id: "paperspace_gradient",
          state: "SERVICE_DISCONTINUED_HALTED",
          consecutive_failures: 0,
          first_failure_at: null,
          last_failure_at: null,
          last_error_code: "SUNSET_WATCHLIST",
          last_error_message: "Legacy free tier sunset — never routed.",
          tripped_at: nowIso,
          cooldown_until: null,
          requires_founder_ack: true,
        },
        quotas: [],
      },
    ],
    projects: [
      {
        project_id: "telugu-voice-studio",
        name: "Telugu Voice Studio",
        default_commercial: true,
        default_privacy: "PRIVATE_SENSITIVE",
        daily_usd_equiv_cap: 2.0,
        rpm_limit: 60,
        active: true,
        project_type: "VOICE_APP",
        local_origin: null,
        is_sample: true,
        created_at: nowIso,
        active_key_count: 1,
      },
      {
        project_id: "3d-blender-studio",
        name: "3D Blender Studio",
        default_commercial: true,
        default_privacy: "INTERNAL",
        daily_usd_equiv_cap: 5.0,
        rpm_limit: 60,
        active: true,
        project_type: "BLENDER_3D",
        local_origin: null,
        is_sample: true,
        created_at: nowIso,
        active_key_count: 0,
      },
      {
        project_id: "wave-back",
        name: "Wave Back",
        default_commercial: false,
        default_privacy: "PUBLIC",
        daily_usd_equiv_cap: 1.5,
        rpm_limit: 120,
        active: true,
        project_type: "OTHER",
        local_origin: null,
        is_sample: true,
        created_at: nowIso,
        active_key_count: 0,
      },
    ],
    keysByProject: {
      "telugu-voice-studio": [
        {
          key_id: "key_existing_01",
          project_id: "telugu-voice-studio",
          label: "initial-voice-worker",
          key_prefix: "gstudio_abc123",
          scopes: ["jobs:submit", "jobs:read"],
          revoked: false,
          last_used_at: null,
          created_at: nowIso,
        },
      ],
      "3d-blender-studio": [],
      "wave-back": [],
    },
    jobs: [],
    alerts: [
      {
        alert_id: "alert_seed_01",
        severity: "WARNING",
        category: "QUOTA_WARNING",
        provider_id: "workers_ai",
        job_id: null,
        title: "Workers AI approaching daily soft limit",
        message: "Estimated usage crossed warning threshold.",
        acknowledged: false,
        webhook_dispatched: false,
        created_at: nowIso,
      },
    ],
    auditLogs: [
      {
        audit_id: "aud_seed_01",
        actor: "system",
        action: "STUDIO_INITIALIZED",
        target_type: "studio_settings",
        target_id: "1",
        detail: { strict_no_card_mode: true },
        created_at: nowIso,
      },
    ],
    vaultObjects: [
      {
        object_key: "models/telugu-tts-v2.onnx",
        storage_backend: "local_cas",
        bucket_name: "local-cas",
        project_id: "telugu-voice-studio",
        object_type: "MODEL",
        size_bytes: 52_428_800,
        sha256: "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90",
        pinned: true,
        expires_at: null,
        deleted_at: null,
        created_at: nowIso,
      },
      {
        object_key: "renders/frame_0001.png",
        storage_backend: "local_cas",
        bucket_name: "local-cas",
        project_id: "3d-blender-studio",
        object_type: "OUTPUT",
        size_bytes: 2_097_152,
        sha256: "f0e1d2c3b4a5968778695a4b3c2d1e0ff0e1d2c3b4a5968778695a4b3c2d1e0f",
        pinned: false,
        expires_at: "2026-12-25T12:00:00Z",
        deleted_at: null,
        created_at: nowIso,
      },
    ],
    chaosFaults: [],
    mcpConfig: {
      server_name: "virtual-gpu-studio",
      transport: "stdio",
      python_executable: "<REPO_ROOT>\\.venv\\Scripts\\python.exe",
      script_path: "<REPO_ROOT>\\mcp_server\\studio_gpu_mcp.py",
      script_exists: true,
      gateway_url: "http://127.0.0.1:8787",
      expected_tools: [
        "gpu_get_cluster_status",
        "gpu_run_inference",
        "gpu_fanout_batch",
        "gpu_submit_training",
        "gpu_poll_job",
        "gpu_emergency_stop",
      ],
      mcp_config: {
        mcpServers: {
          "virtual-gpu-studio": {
            command: "<REPO_ROOT>\\.venv\\Scripts\\python.exe",
            args: ["<REPO_ROOT>\\mcp_server\\studio_gpu_mcp.py"],
            env: {
              GPU_STUDIO_URL: "http://127.0.0.1:8787",
              GPU_STUDIO_API_KEY: "${GPU_STUDIO_API_KEY}",
            },
          },
        },
      },
    },
    mcpSelfTest: {
      ok: true,
      latency_ms: 42.7,
      returncode: 0,
      stdout_clean: true,
      initialize_ok: true,
      exact_tool_match: true,
      live_status_checked: false,
      live_status_ok: true,
      server_info: { name: "virtual-gpu-studio", version: "1.1.1" },
      tools: [
        "gpu_get_cluster_status",
        "gpu_run_inference",
        "gpu_fanout_batch",
        "gpu_submit_training",
        "gpu_poll_job",
        "gpu_emergency_stop",
      ],
      expected_tools: [
        "gpu_get_cluster_status",
        "gpu_run_inference",
        "gpu_fanout_batch",
        "gpu_submit_training",
        "gpu_poll_job",
        "gpu_emergency_stop",
      ],
      parse_errors: [],
      stderr_preview: "",
    },
    mcpStatus: {
      installed_in_antigravity: true,
      bridge_paused: false,
      mcp_bridge_enabled: true,
      config_path: "~/.gemini/config/mcp_config.json",
      other_servers_count: 1,
      server_name: "virtual-gpu-studio",
      last_mcp_activity_at: null,
    },
    providerCreds: {
      local_cpu: true,
      workers_ai: true,
      groq_free: false,
      gemini_free: false,
    },
    calls: [],
  };
}

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function installStatefulMockFetch(state: MockBackendState) {
  let jobCounter = 0;
  let keyCounter = 0;
  let alertCounter = 0;

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const method = (init?.method ?? "GET").toUpperCase();
    const parsedBody =
      typeof init?.body === "string" && init.body.length > 0 ? JSON.parse(init.body) : undefined;

    state.calls.push({ method, url: rawUrl, body: parsedBody });

    const [pathname] = rawUrl.split("?");

    if (method === "GET" && pathname === "/v1/health") {
      return jsonResponse({
        ...state.health,
        strict_no_card_mode: state.studioSettings.strict_no_card_mode,
        global_kill_switch: state.studioSettings.global_kill_switch,
      });
    }

    if (method === "GET" && pathname === "/v1/live-summary") {
      const computeProviders = state.providers.filter(
        (p) => p.bucket !== "SUNSET_WATCHLIST" && p.lane !== "STORAGE"
      );
      const connectedGpuProviders = computeProviders.map((p) => {
        const creds = state.providerCreds[p.provider_id] ?? false;
        const connected =
          creds &&
          p.settings.enabled &&
          p.breaker.state === "HEALTHY" &&
          p.locked_reason === null;
        return {
          provider_id: p.provider_id,
          display_name: p.display_name,
          bucket: p.bucket,
          lane: p.lane,
          credentials_configured: creds,
          enabled: p.settings.enabled,
          state: p.breaker.state,
          locked_reason: p.locked_reason,
          connected,
          priority_weight: p.settings.priority_weight,
        };
      });
      const ready = connectedGpuProviders
        .filter((p) => p.connected && (p.lane === "LANE_A" || p.lane === "LIVE_INFER"))
        .sort((a, b) => a.priority_weight - b.priority_weight);
      const primary = ready[0];
      const summary: LiveSummaryResponse = {
        active_jobs: [],
        active_gpu_right_now: state.studioSettings.global_kill_switch
          ? {
              status: "FROZEN",
              provider_id: "local_cpu",
              display_name: "Cloud GPUs Frozen (Local CPU Safe Fallback Only)",
              task_type: null,
              job_id: null,
              elapsed_seconds: 0,
              backup_chain: [],
            }
          : {
              status: "READY",
              provider_id: primary?.provider_id ?? "local_cpu",
              display_name: primary?.display_name ?? "Local Windows CPU",
              task_type: null,
              job_id: null,
              elapsed_seconds: 0,
              backup_chain: ready.slice(1).map((b) => ({
                provider_id: b.provider_id,
                display_name: b.display_name,
              })),
            },
        connected_gpu_providers: connectedGpuProviders,
        connected_gpu_count: connectedGpuProviders.filter((p) => p.connected).length,
        antigravity_bridge: {
          installed_in_config: state.mcpStatus.installed_in_antigravity,
          mcp_paused: !state.studioSettings.mcp_bridge_enabled,
          mcp_bridge_enabled: state.studioSettings.mcp_bridge_enabled,
          config_path: state.mcpStatus.config_path,
          last_seen_at: state.studioSettings.last_mcp_activity_at,
        },
        connected_apps: {
          connected_count: state.projects.filter((p) => p.active).length,
          paused_count: state.projects.filter((p) => !p.active).length,
          apps: state.projects.map((p) => ({
            project_id: p.project_id,
            name: p.name,
            project_type: p.project_type,
            active: p.active,
            is_sample: p.is_sample,
            local_origin: p.local_origin,
            default_commercial: p.default_commercial,
            default_privacy: p.default_privacy,
            active_key_count: p.active_key_count,
          })),
        },
      };
      return jsonResponse(summary);
    }

    if (method === "GET" && pathname === "/v1/settings/studio") {
      return jsonResponse({ ...state.studioSettings });
    }

    if (method === "PATCH" && pathname === "/v1/settings/studio") {
      const patch = (parsedBody ?? {}) as Partial<StudioSettings>;
      state.studioSettings = {
        ...state.studioSettings,
        ...patch,
        updated_at: "2026-12-24T12:05:00Z",
      };
      state.auditLogs.unshift({
        audit_id: `aud_${state.auditLogs.length + 1}`,
        actor: "founder",
        action: "STUDIO_SETTINGS_UPDATED",
        target_type: "studio_settings",
        target_id: "1",
        detail: patch as Record<string, unknown>,
        created_at: "2026-12-24T12:05:00Z",
      });
      return jsonResponse({ ...state.studioSettings });
    }

    if (method === "POST" && pathname === "/v1/settings/kill-switch") {
      const body = parsedBody as { engaged: boolean; reason?: string };
      state.studioSettings = {
        ...state.studioSettings,
        global_kill_switch: body.engaged,
        updated_at: "2026-12-24T12:06:00Z",
      };
      return jsonResponse({ ...state.studioSettings });
    }

    if (method === "GET" && pathname === "/v1/providers") {
      return jsonResponse(structuredClone(state.providers));
    }

    const connInfoMatch = pathname.match(/^\/v1\/providers\/([^/]+)\/connection$/);
    if (method === "GET" && connInfoMatch) {
      const pid = decodeURIComponent(connInfoMatch[1]);
      const provider = state.providers.find((p) => p.provider_id === pid);
      if (!provider) return jsonResponse({ detail: "Not found" }, 404);
      const configured = state.providerCreds[pid] ?? false;
      const isLockedPaid = pid === "beam" || provider.bucket === "SUNSET_WATCHLIST";
      return jsonResponse({
        provider_id: pid,
        credentials_configured: configured,
        required_fields:
          pid === "groq_free"
            ? [
                {
                  key: "GROQ_API_KEY",
                  label: "Groq API Key",
                  secret: true,
                  required: true,
                  configured,
                  placeholder: "gsk_...",
                },
              ]
            : pid === "gemini_free"
              ? [
                  {
                    key: "GEMINI_API_KEY",
                    label: "Google AI Studio API Key",
                    secret: true,
                    required: true,
                    configured,
                    placeholder: "AIza...",
                  },
                ]
              : [],
        signup_url: provider.portal_url,
        plain_english_guide:
          pid === "groq_free"
            ? "100% Free Developer Tier, No Card Needed."
            : "Managed by Virtual GPU Studio.",
        is_locked_paid: isLockedPaid,
        connection_status: isLockedPaid
          ? "LOCKED_PAID"
          : configured
            ? provider.settings.enabled
              ? "CONNECTED"
              : "PAUSED"
            : "NOT_CONNECTED",
      });
    }

    const connectMatch = pathname.match(/^\/v1\/providers\/([^/]+)\/connect$/);
    if (method === "POST" && connectMatch) {
      const pid = decodeURIComponent(connectMatch[1]);
      const provider = state.providers.find((p) => p.provider_id === pid);
      if (!provider) return jsonResponse({ detail: "Not found" }, 404);
      if (pid === "beam") return jsonResponse({ detail: "PAID_GATED_DISABLED" }, 409);
      const body = (parsedBody ?? {}) as ProviderConnectRequest;
      void body;
      state.providerCreds[pid] = true;
      provider.settings.enabled = true;
      return jsonResponse({
        provider: structuredClone(provider),
        connection: {
          provider_id: pid,
          credentials_configured: true,
          required_fields: [],
          signup_url: provider.portal_url,
          plain_english_guide: "Connected.",
          is_locked_paid: false,
          connection_status: "CONNECTED",
        },
        probe_status: "VERIFIED_LIVE",
        probe_message: "Live connection probe succeeded (HTTP 200).",
        warning: null,
      });
    }

    const disconnectMatch = pathname.match(/^\/v1\/providers\/([^/]+)\/disconnect$/);
    if (method === "POST" && disconnectMatch) {
      const pid = decodeURIComponent(disconnectMatch[1]);
      const provider = state.providers.find((p) => p.provider_id === pid);
      if (!provider) return jsonResponse({ detail: "Not found" }, 404);
      const body = (parsedBody ?? {}) as ProviderDisconnectRequest;
      provider.settings.enabled = false;
      if (body.clear_credentials) {
        state.providerCreds[pid] = false;
      }
      const stillCreds = state.providerCreds[pid] ?? false;
      return jsonResponse({
        provider: structuredClone(provider),
        connection: {
          provider_id: pid,
          credentials_configured: stillCreds,
          required_fields: [],
          signup_url: provider.portal_url,
          plain_english_guide: "Disconnected.",
          is_locked_paid: false,
          connection_status: stillCreds ? "PAUSED" : "NOT_CONNECTED",
        },
      });
    }

    const recalMatch = pathname.match(/^\/v1\/providers\/([^/]+)\/recalibrate$/);
    if (method === "POST" && recalMatch) {
      const pid = decodeURIComponent(recalMatch[1]);
      const body = parsedBody as RecalibrateRequest;
      const provider = state.providers.find((p) => p.provider_id === pid);
      if (!provider) return jsonResponse({ detail: "Not found" }, 404);
      const quota = provider.quotas.find((q) => !body.quota_id || q.quota_id === body.quota_id);
      if (!quota) return jsonResponse({ detail: "Quota not found" }, 404);
      const ts = "2026-12-24T14:22:10Z";
      quota.operator_verified_used = body.observed_used;
      quota.operator_verified_at = ts;
      quota.effective_used = body.observed_used;
      quota.utilization_pct =
        quota.hard_allowance > 0 ? (body.observed_used / quota.hard_allowance) * 100 : 0;
      quota.provenance_badge = "OPERATOR_VERIFIED";
      provider.data_source_badge = "OPERATOR_VERIFIED";
      if (body.reset_soft_cap_if_below && provider.breaker.state === "SOFT_CAP_LOCKED") {
        provider.breaker.state = "HEALTHY";
      }
      return jsonResponse({
        provider_id: pid,
        quota: structuredClone(quota),
        breaker: structuredClone(provider.breaker),
      });
    }

    const tripMatch = pathname.match(/^\/v1\/providers\/([^/]+)\/trip$/);
    if (method === "POST" && tripMatch) {
      const pid = decodeURIComponent(tripMatch[1]);
      const body = parsedBody as TripOrResetBreakerRequest;
      const provider = state.providers.find((p) => p.provider_id === pid);
      if (!provider) return jsonResponse({ detail: "Not found" }, 404);
      if (body.action === "trip") {
        provider.breaker.state = body.state ?? "MANUAL_RESET_REQUIRED";
        provider.breaker.last_error_code = body.error_code ?? "MANUAL_TRIP";
        provider.breaker.last_error_message = body.error_message ?? "Manually tripped";
      } else {
        provider.breaker.state = "HEALTHY";
        provider.breaker.last_error_code = null;
        provider.breaker.last_error_message = null;
      }
      return jsonResponse(structuredClone(provider.breaker));
    }

    if (method === "GET" && pathname === "/v1/projects") {
      return jsonResponse(structuredClone(state.projects));
    }

    if (method === "POST" && pathname === "/v1/projects") {
      const body = (parsedBody ?? {}) as ProjectCreateRequest;
      const slug = body.name
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "");
      const newProj: Project = {
        project_id: slug || "custom-app",
        name: body.name,
        default_commercial: Boolean(body.is_commercial),
        default_privacy: body.has_private_data === false ? "PUBLIC" : "PRIVATE_SENSITIVE",
        daily_usd_equiv_cap: body.daily_usd_equiv_cap ?? 0,
        rpm_limit: body.rpm_limit ?? 60,
        active: true,
        project_type: body.project_type ?? "WEBSITE",
        local_origin: body.local_origin ?? null,
        is_sample: false,
        created_at: "2026-12-24T12:20:00Z",
        active_key_count: 1,
      };
      state.projects.push(newProj);
      keyCounter += 1;
      const rawKey = `gstudio_app_key_${keyCounter}`;
      const keyObj: ProjectKey = {
        key_id: `key_app_${keyCounter}`,
        project_id: newProj.project_id,
        label: body.key_label ?? "Default Website Key",
        key_prefix: rawKey.slice(0, 14),
        scopes: ["jobs:submit", "jobs:read"],
        revoked: false,
        last_used_at: null,
        created_at: "2026-12-24T12:20:00Z",
      };
      state.keysByProject[newProj.project_id] = [keyObj];
      return jsonResponse({ project: structuredClone(newProj), api_key: { ...keyObj, raw_api_key: rawKey } }, 201);
    }

    const projectPatchDelMatch = pathname.match(/^\/v1\/projects\/([^/]+)$/);
    if (method === "PATCH" && projectPatchDelMatch) {
      const projId = decodeURIComponent(projectPatchDelMatch[1]);
      const proj = state.projects.find((p) => p.project_id === projId);
      if (!proj) return jsonResponse({ detail: "Project not found" }, 404);
      const body = (parsedBody ?? {}) as ProjectUpdateRequest;
      if (body.active !== undefined) proj.active = body.active;
      if (body.name !== undefined) proj.name = body.name;
      if (body.local_origin !== undefined) proj.local_origin = body.local_origin;
      return jsonResponse(structuredClone(proj));
    }

    if (method === "DELETE" && projectPatchDelMatch) {
      const projId = decodeURIComponent(projectPatchDelMatch[1]);
      state.projects = state.projects.filter((p) => p.project_id !== projId);
      delete state.keysByProject[projId];
      return jsonResponse({ project_id: projId, deleted: true });
    }

    const keysListMatch = pathname.match(/^\/v1\/projects\/([^/]+)\/keys$/);
    if (method === "GET" && keysListMatch) {
      const projId = decodeURIComponent(keysListMatch[1]);
      return jsonResponse(structuredClone(state.keysByProject[projId] ?? []));
    }

    if (method === "POST" && keysListMatch) {
      const projId = decodeURIComponent(keysListMatch[1]);
      const body = parsedBody as { label: string; scopes?: string[] };
      keyCounter += 1;
      const keyId = `key_created_${keyCounter}`;
      const rawKey = `gstudio_live_onetime_secret_${keyCounter}`;
      const newKey: ProjectKey = {
        key_id: keyId,
        project_id: projId,
        label: body.label,
        key_prefix: rawKey.slice(0, 14),
        scopes: body.scopes ?? ["jobs:submit", "jobs:read"],
        revoked: false,
        last_used_at: null,
        created_at: "2026-12-24T12:10:00Z",
      };
      state.keysByProject[projId] = [newKey, ...(state.keysByProject[projId] ?? [])];
      const proj = state.projects.find((p) => p.project_id === projId);
      if (proj) proj.active_key_count += 1;
      return jsonResponse({
        ...newKey,
        raw_api_key: rawKey,
      });
    }

    const keyRevokeMatch = pathname.match(/^\/v1\/projects\/([^/]+)\/keys\/([^/]+)\/revoke$/);
    if (method === "POST" && keyRevokeMatch) {
      const projId = decodeURIComponent(keyRevokeMatch[1]);
      const keyId = decodeURIComponent(keyRevokeMatch[2]);
      const keys = state.keysByProject[projId] ?? [];
      const target = keys.find((k) => k.key_id === keyId);
      if (!target) return jsonResponse({ detail: "Key not found" }, 404);
      target.revoked = true;
      const proj = state.projects.find((p) => p.project_id === projId);
      if (proj && proj.active_key_count > 0) proj.active_key_count -= 1;
      return jsonResponse(structuredClone(target));
    }

    if (method === "GET" && pathname === "/v1/jobs") {
      return jsonResponse(structuredClone(state.jobs));
    }

    if (method === "POST" && pathname === "/v1/jobs") {
      const req = (parsedBody ?? {}) as JobSubmitRequest;
      jobCounter += 1;
      const jobId = `job_mock_${jobCounter}`;
      const ts = "2026-12-24T12:15:00Z";

      if (req.commercial_flag && req.required_provider_id === "kaggle") {
        const rejected: Job = {
          job_id: jobId,
          parent_batch_id: null,
          project_id: req.project_id ?? "3d-blender-studio",
          lane: req.lane ?? "LANE_B",
          execution_mode: "SINGLE_FASTEST",
          task_type: req.task_type ?? "BLENDER_RENDER",
          vram_min_gb: 0,
          privacy_level: req.privacy_level ?? "PUBLIC",
          commercial_flag: true,
          max_budget_usd_equiv: 0.5,
          fallback_policy: req.fallback_policy ?? "STRICT_SINGLE_PROVIDER",
          status: "POLICY_REJECTED",
          selected_provider_id: null,
          idempotency_key: null,
          payload: req.payload ?? {},
          result: null,
          error_message: "COMMERCIAL_POLICY_BLOCKED: Kaggle is strictly non-commercial.",
          created_at: ts,
          started_at: ts,
          completed_at: ts,
          updated_at: ts,
          attempts: [],
          failover_chain: [],
        };
        state.jobs.unshift(rejected);
        return jsonResponse(rejected);
      }

      if (req.privacy_level === "PRIVATE_SENSITIVE" && req.required_provider_id === "gemini_free") {
        const rejected: Job = {
          job_id: jobId,
          parent_batch_id: null,
          project_id: req.project_id ?? "telugu-voice-studio",
          lane: req.lane ?? "LANE_A",
          execution_mode: "SINGLE_FASTEST",
          task_type: req.task_type ?? "LLM_FAST",
          vram_min_gb: 0,
          privacy_level: "PRIVATE_SENSITIVE",
          commercial_flag: false,
          max_budget_usd_equiv: 0.5,
          fallback_policy: req.fallback_policy ?? "STRICT_SINGLE_PROVIDER",
          status: "POLICY_REJECTED",
          selected_provider_id: null,
          idempotency_key: null,
          payload: req.payload ?? {},
          result: null,
          error_message: "PRIVACY_POLICY_BLOCKED: gemini_free forbids PRIVATE_SENSITIVE payloads.",
          created_at: ts,
          started_at: ts,
          completed_at: ts,
          updated_at: ts,
          attempts: [],
          failover_chain: [],
        };
        state.jobs.unshift(rejected);
        return jsonResponse(rejected);
      }

      const activeFault = state.chaosFaults.find(
        (f) => f.provider_id === (req.preferred_provider_id ?? "workers_ai")
      );
      if (activeFault) {
        state.chaosFaults = state.chaosFaults.filter((f) => f !== activeFault);
        const failedProvider = state.providers.find((p) => p.provider_id === activeFault.provider_id);
        const httpStatus = activeFault.fault_type === "SIMULATE_HTTP_402" ? 402 : null;
        if (failedProvider) {
          failedProvider.breaker.state =
            activeFault.fault_type === "SIMULATE_HTTP_402"
              ? "EXHAUSTED_STOPPED"
              : "SOFT_CAP_LOCKED";
        }
        const job: Job = {
          job_id: jobId,
          parent_batch_id: null,
          project_id: req.project_id ?? "wave-back",
          lane: req.lane ?? "LANE_A",
          execution_mode: "SINGLE_FASTEST",
          task_type: req.task_type ?? "LLM_FAST",
          vram_min_gb: 0,
          privacy_level: req.privacy_level ?? "PUBLIC",
          commercial_flag: Boolean(req.commercial_flag),
          max_budget_usd_equiv: 0.5,
          fallback_policy: req.fallback_policy ?? "FAILOVER_TO_LOCAL",
          status: "COMPLETED",
          selected_provider_id: "local_cpu",
          idempotency_key: null,
          payload: req.payload ?? {},
          result: { ok: true, failover_recovered: true, fault: activeFault.fault_type },
          error_message: null,
          created_at: ts,
          started_at: ts,
          completed_at: ts,
          updated_at: ts,
          attempts: [
            {
              attempt_id: `att_${jobCounter}_1`,
              job_id: jobId,
              attempt_number: 1,
              provider_id: activeFault.provider_id,
              status: "FAILED",
              http_status: httpStatus,
              cold_start_ms: 10,
              wall_duration_ms: 25,
              estimated_usd_equiv: 0,
              remote_job_ref: null,
              error_detail: activeFault.error_message ?? activeFault.fault_type,
              started_at: ts,
              completed_at: ts,
            },
            {
              attempt_id: `att_${jobCounter}_2`,
              job_id: jobId,
              attempt_number: 2,
              provider_id: "local_cpu",
              status: "COMPLETED",
              http_status: 200,
              cold_start_ms: 0,
              wall_duration_ms: 18,
              estimated_usd_equiv: 0,
              remote_job_ref: null,
              error_detail: null,
              started_at: ts,
              completed_at: ts,
            },
          ],
          failover_chain: [activeFault.provider_id, "local_cpu"],
        };
        state.jobs.unshift(job);
        return jsonResponse(job);
      }

      const chosen = req.required_provider_id ?? req.preferred_provider_id ?? "workers_ai";
      const completed: Job = {
        job_id: jobId,
        parent_batch_id: null,
        project_id: req.project_id ?? "telugu-voice-studio",
        lane: req.lane ?? "LANE_A",
        execution_mode: "SINGLE_FASTEST",
        task_type: req.task_type ?? "LLM_FAST",
        vram_min_gb: 0,
        privacy_level: req.privacy_level ?? "PUBLIC",
        commercial_flag: Boolean(req.commercial_flag),
        max_budget_usd_equiv: 0.5,
        fallback_policy: req.fallback_policy ?? "FAILOVER_TO_LOCAL",
        status: "COMPLETED",
        selected_provider_id: chosen,
        idempotency_key: null,
        payload: req.payload ?? {},
        result: {
          ok: true,
          provider: chosen,
          notebook_path:
            chosen === "colab" ? "artifacts/colab/studio_job_nbformat45.ipynb" : undefined,
          kernel_slug: chosen === "kaggle" ? "founder/studio-kaggle-batch" : undefined,
        },
        error_message: null,
        created_at: ts,
        started_at: ts,
        completed_at: ts,
        updated_at: ts,
        attempts: [
          {
            attempt_id: `att_${jobCounter}_1`,
            job_id: jobId,
            attempt_number: 1,
            provider_id: chosen,
            status: "COMPLETED",
            http_status: 200,
            cold_start_ms: 12,
            wall_duration_ms: 48,
            estimated_usd_equiv: 0,
            remote_job_ref: null,
            error_detail: null,
            started_at: ts,
            completed_at: ts,
          },
        ],
        failover_chain: [chosen],
      };
      state.jobs.unshift(completed);
      return jsonResponse(completed);
    }

    if (method === "POST" && pathname === "/v1/fanout") {
      const req = (parsedBody ?? {}) as FanoutRequest;
      const count = req.shards.length;
      const estUsd = Number((count * (req.estimated_usd_per_shard ?? 0)).toFixed(4));
      if (!req.confirmed && (count > 10 || estUsd > 1.0)) {
        const preview: FanoutResponse = {
          batch_id: "batch_preview_01",
          status: "PREVIEW_REQUIRED",
          execution_mode: "PARALLEL_FANOUT",
          shard_count: count,
          estimated_usd_equiv: estUsd,
          requires_confirmation: true,
          confirmation_reason: `Batch has ${count} shards (> 10). Confirm to dispatch.`,
          speed_label: "PARALLEL_FANOUT",
          shards: [],
          frame_manifest: [],
          provider_shard_counts: {},
          total_usd_equiv: estUsd,
          failed_shard_count: 0,
        };
        return jsonResponse(preview);
      }

      const manifest = req.shards.map((shard, idx) => ({
        shard_index: idx,
        frame: typeof shard.frame === "number" ? shard.frame : idx + 1,
        job_id: `shard_job_${idx + 1}`,
        provider_id: idx % 2 === 0 ? "workers_ai" : "local_cpu",
        status: "COMPLETED",
        sha256: `${String(idx + 1).padStart(4, "0")}abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234`,
      }));
      const completed: FanoutResponse = {
        batch_id: "batch_confirmed_01",
        status: "COMPLETED",
        execution_mode: "PARALLEL_FANOUT",
        shard_count: count,
        estimated_usd_equiv: estUsd,
        requires_confirmation: false,
        confirmation_reason: null,
        speed_label: "PARALLEL_FANOUT",
        shards: [],
        frame_manifest: manifest,
        provider_shard_counts: {
          workers_ai: Math.ceil(count / 2),
          local_cpu: Math.floor(count / 2),
        },
        total_usd_equiv: estUsd,
        failed_shard_count: 0,
      };
      return jsonResponse(completed);
    }

    if (method === "GET" && pathname === "/v1/chaos/faults") {
      return jsonResponse(structuredClone(state.chaosFaults));
    }

    if (method === "POST" && pathname === "/v1/chaos/inject") {
      const fault = parsedBody as ChaosInjectRequest;
      state.chaosFaults.push(fault);
      return jsonResponse(fault);
    }

    if (method === "GET" && pathname === "/v1/vault/objects") {
      return jsonResponse(structuredClone(state.vaultObjects));
    }

    if (method === "POST" && pathname === "/v1/vault/prune") {
      const body = (parsedBody ?? {}) as VaultPruneRequest;
      const expired = state.vaultObjects.filter((o) => !o.pinned);
      const reclaimed = expired.reduce((acc, o) => acc + o.size_bytes, 0);
      const prunedKeys = expired.map((o) => o.object_key);
      if (!body.dry_run) {
        state.vaultObjects = state.vaultObjects.filter((o) => o.pinned);
      }
      return jsonResponse({
        dry_run: Boolean(body.dry_run),
        pruned_count: prunedKeys.length,
        reclaimed_bytes: reclaimed,
        pruned_keys: prunedKeys,
      });
    }

    if (method === "GET" && pathname === "/v1/mcp/config") {
      return jsonResponse(structuredClone(state.mcpConfig));
    }

    if (method === "GET" && pathname === "/v1/mcp/status") {
      return jsonResponse(structuredClone(state.mcpStatus));
    }

    if (method === "POST" && pathname === "/v1/mcp/toggle") {
      const body = (parsedBody ?? {}) as { enabled: boolean };
      state.studioSettings.mcp_bridge_enabled = body.enabled;
      state.mcpStatus.mcp_bridge_enabled = body.enabled;
      state.mcpStatus.bridge_paused = !body.enabled;
      return jsonResponse(structuredClone(state.mcpStatus));
    }

    if (method === "POST" && pathname === "/v1/mcp/install") {
      state.mcpStatus.installed_in_antigravity = true;
      state.mcpStatus.mcp_bridge_enabled = true;
      state.mcpStatus.bridge_paused = false;
      state.studioSettings.mcp_bridge_enabled = true;
      return jsonResponse({
        ...structuredClone(state.mcpStatus),
        backup_path: "~/.gemini/config/mcp_config.json.bak",
        self_test: structuredClone(state.mcpSelfTest),
      });
    }

    if (method === "POST" && pathname === "/v1/mcp/uninstall") {
      state.mcpStatus.installed_in_antigravity = false;
      return jsonResponse({
        ...structuredClone(state.mcpStatus),
        backup_path: "~/.gemini/config/mcp_config.json.bak",
        removed: true,
      });
    }

    if (method === "POST" && pathname === "/v1/mcp/self-test") {
      return jsonResponse(structuredClone(state.mcpSelfTest));
    }

    if (method === "GET" && pathname === "/v1/alerts") {
      return jsonResponse(structuredClone(state.alerts));
    }

    const ackMatch = pathname.match(/^\/v1\/alerts\/([^/]+)\/ack$/);
    if (method === "POST" && ackMatch) {
      const alertId = decodeURIComponent(ackMatch[1]);
      const alert = state.alerts.find((a) => a.alert_id === alertId);
      if (!alert) return jsonResponse({ detail: "Not found" }, 404);
      alert.acknowledged = true;
      return jsonResponse(structuredClone(alert));
    }

    if (method === "POST" && pathname === "/v1/alerts/test") {
      alertCounter += 1;
      const body = (parsedBody ?? {}) as { title?: string; message?: string; severity?: Alert["severity"] };
      const created: Alert = {
        alert_id: `alert_test_${alertCounter}`,
        severity: body.severity ?? "INFO",
        category: "WATCHDOG_TEST",
        provider_id: null,
        job_id: null,
        title: body.title ?? "Virtual GPU Studio — Watchdog Test Alert",
        message: body.message ?? "Verified live telemetry pipeline.",
        acknowledged: false,
        webhook_dispatched: false,
        created_at: "2026-12-24T12:25:00Z",
      };
      state.alerts.unshift(created);
      return jsonResponse(created);
    }

    if (method === "GET" && pathname === "/v1/audit-logs") {
      return jsonResponse(structuredClone(state.auditLogs));
    }

    return jsonResponse({ detail: `Unhandled mock route: ${method} ${rawUrl}` }, 404);
  });

  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Virtual GPU Studio Phase 6 Control Plane UI", () => {
  let consoleErrorSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    window.localStorage.clear();
    consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    expect(consoleErrorSpy).not.toHaveBeenCalled();
    consoleErrorSpy.mockRestore();
    vi.unstubAllGlobals();
    // Restore MockWebSocket on globalThis after unstubAllGlobals
    Object.defineProperty(globalThis, "WebSocket", {
      writable: true,
      configurable: true,
      value: MockWebSocket,
    });
  });

  it("renders anti-hallucination provenance badges across Overview, Provider Radar, and Artifact Vault", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");

    // Overview has LOCAL_ESTIMATE, OPERATOR_VERIFIED (with timestamp), and LIVE_PROVIDER_API
    const overviewBadges = screen.getAllByTestId("provenance-badge");
    expect(overviewBadges.length).toBeGreaterThanOrEqual(8);
    expect(overviewBadges.some((b) => b.textContent?.includes("[LOCAL ESTIMATE]"))).toBe(true);
    expect(
      overviewBadges.some(
        (b) => b.textContent?.includes("[OPERATOR VERIFIED]") && b.textContent?.includes("·")
      )
    ).toBe(true);
    expect(overviewBadges.some((b) => b.textContent?.includes("[LIVE PROVIDER API]"))).toBe(true);

    // Navigate to Provider Radar
    await user.click(screen.getByTestId("nav-providers"));
    await screen.findByText("Provider Radar & Hard Limits");
    const radarBadges = screen.getAllByTestId("provenance-badge");
    expect(radarBadges.length).toBeGreaterThanOrEqual(8);
    expect(radarBadges.some((b) => b.textContent?.includes("[LOCAL ESTIMATE]"))).toBe(true);
    expect(
      radarBadges.some(
        (b) => b.textContent?.includes("[OPERATOR VERIFIED]") && b.textContent?.includes("·")
      )
    ).toBe(true);
    expect(radarBadges.some((b) => b.textContent?.includes("[LIVE PROVIDER API]"))).toBe(true);

    // Navigate to Artifact Vault (5 storage/egress/ops quota meters -> 5 provenance badges)
    await user.click(screen.getByTestId("nav-vault"));
    await screen.findByText("Shared Artifact Vault & Free-Tier Caps");
    const vaultBadges = screen.getAllByTestId("provenance-badge");
    expect(vaultBadges.length).toBe(5);
    expect(vaultBadges.some((b) => b.textContent?.includes("[LOCAL ESTIMATE]"))).toBe(true);
    expect(
      vaultBadges.some(
        (b) => b.textContent?.includes("[OPERATOR VERIFIED]") && b.textContent?.includes("·")
      )
    ).toBe(true);
    expect(vaultBadges.some((b) => b.textContent?.includes("[LIVE PROVIDER API]"))).toBe(true);
  });

  it("hides TopStatusBanner when healthy and shows un-dismissable banner on kill switch or tripped enabled providers", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    const { unmount } = render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");

    // Healthy cluster -> banner hidden
    expect(screen.queryByTestId("persistent-top-status-banner")).not.toBeInTheDocument();

    // Click EMERGENCY FREEZE ALL CLOUD GPUS
    const killBtn = screen.getByTestId("kill-switch-button");
    expect(killBtn).toHaveTextContent("EMERGENCY FREEZE ALL CLOUD GPUS");
    await user.click(killBtn);

    const banner = await screen.findByTestId("persistent-top-status-banner");
    expect(banner).toHaveTextContent("GLOBAL KILL SWITCH ACTIVE — ALL CLOUD GPUS FROZEN");

    // Verify NO close or dismiss button exists inside TopStatusBanner
    expect(within(banner).queryByRole("button", { name: /close|dismiss/i })).not.toBeInTheDocument();
    expect(screen.getByTestId("kill-switch-button")).toHaveTextContent("RELEASE CLOUD FREEZE");

    // Verify POST /v1/settings/kill-switch was called with engaged: true
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/settings/kill-switch" &&
          (c.body as { engaged: boolean }).engaged === true
      )
    ).toBe(true);

    // Release cloud freeze via header button
    await user.click(screen.getByTestId("kill-switch-button"));
    await waitFor(() => {
      expect(screen.queryByTestId("persistent-top-status-banner")).not.toBeInTheDocument();
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/settings/kill-switch" &&
          (c.body as { engaged: boolean }).engaged === false
      )
    ).toBe(true);

    unmount();

    // Test every tripped breaker state on an enabled provider
    const trippedStates: BreakerState[] = [
      "SOFT_CAP_LOCKED",
      "EXHAUSTED_STOPPED",
      "SERVICE_DISCONTINUED_HALTED",
      "MANUAL_RESET_REQUIRED",
    ];
    for (const breakerState of trippedStates) {
      const trippedState = makeDefaultBackendState();
      const workers = trippedState.providers.find((p) => p.provider_id === "workers_ai");
      expect(workers).toBeDefined();
      workers!.breaker.state = breakerState;
      installStatefulMockFetch(trippedState);

      const view = render(<App />);
      const trippedBanner = await screen.findByTestId("persistent-top-status-banner");
      expect(trippedBanner).toHaveTextContent(breakerState);
      expect(
        within(trippedBanner).queryByRole("button", { name: /close|dismiss/i })
      ).not.toBeInTheDocument();
      view.unmount();
    }
  });

  it("shows WS: CONNECTED and renders live toasts + refreshes state on ALERT_FIRED and FAILOVER_TRIGGERED", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);

    render(<App />);
    await screen.findByText("Home & Live Status");

    await waitFor(() => {
      expect(screen.getByTestId("ws-status-pill")).toHaveTextContent("WS: CONNECTED");
    });

    const callsBeforeWs = state.calls.length;
    const ws = MockWebSocket.latest();
    expect(ws).toBeDefined();

    await act(async () => {
      ws!.receiveJson({
        event_type: "ALERT_FIRED",
        timestamp: "2026-12-24T13:00:00Z",
        provider_id: "workers_ai",
        job_id: null,
        payload: {
          severity: "CRITICAL",
          title: "HTTP 402 Quota Exhausted",
          message: "Workers AI tripped EXHAUSTED_STOPPED with zero retries.",
        },
      });
      ws!.receiveJson({
        event_type: "FAILOVER_TRIGGERED",
        timestamp: "2026-12-24T13:00:01Z",
        provider_id: "workers_ai",
        job_id: "job_ws_1",
        payload: {
          from_provider: "workers_ai",
          to_provider: "local_cpu",
          reason_code: "HTTP_402",
        },
      });
    });

    const toastStack = await screen.findByTestId("live-toast-stack");
    expect(toastStack).toHaveTextContent("HTTP 402 Quota Exhausted");
    expect(toastStack).toHaveTextContent("Failover: workers_ai -> local_cpu");

    // Debounced refreshAll() (150ms) fires fresh GET calls
    await waitFor(
      () => {
        expect(state.calls.length).toBeGreaterThan(callsBeforeWs);
      },
      { timeout: 1500 }
    );
  });

  it("Page 1 (Overview): enforces StrictModeModal acknowledgement and shows honest speed labels", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");

    // Honest single vs parallel labels
    expect(screen.getByText("SINGLE_FASTEST")).toBeInTheDocument();
    expect(screen.getByText("PARALLEL_FANOUT")).toBeInTheDocument();

    // Open StrictModeModal
    await user.click(screen.getByTestId("strict-no-card-toggle"));
    const dialog = await screen.findByRole("dialog");
    const confirmBtn = within(dialog).getByRole("button", { name: /Unlock Bucket 2 Guardrail/i });
    expect(confirmBtn).toBeDisabled();

    // Must check acknowledgement box before calling PATCH /v1/settings/studio
    const checkbox = within(dialog).getByRole("checkbox");
    await user.click(checkbox);
    expect(confirmBtn).toBeEnabled();
    await user.click(confirmBtn);

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "PATCH" &&
          c.url === "/v1/settings/studio" &&
          (c.body as { strict_no_card_mode?: boolean }).strict_no_card_mode === false
      )
    ).toBe(true);
  });

  it("Page 2 (Provider Radar): recalibrates quota live, enforces Beam quarantine, reveals Sunset Watchlist, and trips/resets breaker", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-providers"));
    await screen.findByText("Provider Radar & Hard Limits");

    // Beam Cloud quarantine lock
    const beamCard = screen.getByTestId("provider-card-beam");
    expect(beamCard).toHaveTextContent("PAID_GATED_DISABLED — QUARANTINED");
    expect(within(beamCard).getByRole("button", { name: /Enable Provider/i })).toBeDisabled();

    // Collapsible Sunset Watchlist reveals SageMaker, Lightning AI, Paperspace
    expect(screen.queryByText("Amazon SageMaker Studio Lab")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Sunset Watchlist/i }));
    expect(screen.getByText("Amazon SageMaker Studio Lab")).toBeInTheDocument();
    expect(screen.getByText("Lightning AI Free Studio")).toBeInTheDocument();
    expect(screen.getByText("Paperspace Gradient Free")).toBeInTheDocument();

    // Recalibrate Workers AI -> updates provenance badge to [OPERATOR VERIFIED]
    const workersCard = screen.getByTestId("provider-card-workers_ai");
    expect(workersCard).toHaveTextContent("[LOCAL ESTIMATE]");
    await user.click(within(workersCard).getByRole("button", { name: /Recalibrate/i }));

    const modal = await screen.findByRole("dialog");
    const usageInput = within(modal).getByRole("spinbutton");
    await user.clear(usageInput);
    await user.type(usageInput, "2450");
    await user.click(within(modal).getByRole("button", { name: /Verify & Save Quota/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/providers/workers_ai/recalibrate" &&
          (c.body as RecalibrateRequest).observed_used === 2450
      )
    ).toBe(true);
    await waitFor(() => {
      expect(screen.getByTestId("provider-card-workers_ai")).toHaveTextContent(
        "[OPERATOR VERIFIED]"
      );
    });

    // Trip Breaker -> POST /v1/providers/workers_ai/trip (action: "trip")
    await user.click(
      within(screen.getByTestId("provider-card-workers_ai")).getByRole("button", {
        name: /Trip Breaker/i,
      })
    );
    await waitFor(() => {
      expect(screen.getByTestId("provider-card-workers_ai")).toHaveTextContent(
        "MANUAL_RESET_REQUIRED"
      );
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/providers/workers_ai/trip" &&
          (c.body as TripOrResetBreakerRequest).action === "trip"
      )
    ).toBe(true);

    // Founder-Confirmed Reset -> POST /v1/providers/workers_ai/trip (action: "reset", founder_confirmed: true)
    await user.click(
      within(screen.getByTestId("provider-card-workers_ai")).getByRole("button", {
        name: /Founder-Confirmed Reset/i,
      })
    );
    await waitFor(() => {
      expect(screen.getByTestId("provider-card-workers_ai")).toHaveTextContent("HEALTHY");
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/providers/workers_ai/trip" &&
          (c.body as TripOrResetBreakerRequest).action === "reset" &&
          (c.body as TripOrResetBreakerRequest).founder_confirmed === true
      )
    ).toBe(true);
  });

  it("Page 3 (Projects & Keys): lists seeded projects, creates one-time key, revokes key, and renders copy-ready SDK snippets", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-projects"));
    await screen.findByText("Projects & SHA-256 API Key Vault");

    // 3 seeded projects visible
    expect(screen.getByText("Telugu Voice Studio")).toBeInTheDocument();
    expect(screen.getByText("3D Blender Studio")).toBeInTheDocument();
    expect(screen.getByText("Wave Back")).toBeInTheDocument();

    // Create a scoped key
    const labelInput = screen.getByPlaceholderText(/antigravity-local-agent/i);
    await user.type(labelInput, "ci-smoke-worker");
    await user.click(screen.getByRole("button", { name: /Generate Project API Key/i }));

    const oneTimeBox = await screen.findByTestId("one-time-api-key-box");
    expect(oneTimeBox).toHaveTextContent("gstudio_live_onetime_secret_1");
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/projects/telugu-voice-studio/keys" &&
          (c.body as { label: string }).label === "ci-smoke-worker"
      )
    ).toBe(true);

    // Revoke the newly created key
    const revokeButtons = screen.getAllByRole("button", { name: /^Revoke$/i });
    await user.click(revokeButtons[0]);
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/projects/telugu-voice-studio/keys/key_created_1/revoke"
        )
      ).toBe(true);
    });
    expect(await screen.findByText("REVOKED")).toBeInTheDocument();

    // Copy-ready Python & TypeScript snippets render
    expect(screen.getByText("sdk/examples/telugu_voice_example.py")).toBeInTheDocument();
    expect(screen.getByText("sdk/examples/blender_fanout_example.py")).toBeInTheDocument();
    expect(screen.getByText("sdk/examples/waveback_example.ts")).toBeInTheDocument();
  });

  it("Page 4 (Playground & Chaos): runs interactive job and all 4 one-click Chaos & Policy proof cards", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-chaos"));
    await screen.findByText("Live Playground & Chaos Verification");

    // Interactive job submit
    await user.click(screen.getByRole("button", { name: /Submit Live Job/i }));
    await screen.findByText("job_mock_1");

    // Chaos Card 2: HTTP 402 Zero-Retry
    await user.click(screen.getByTestId("chaos-card-http_402_zero_retry"));
    await screen.findByText(/Verification Output: HTTP 402 Zero-Retry Stop & Failover/i);
    expect(screen.getByText("HTTP 402")).toBeInTheDocument();
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/chaos/inject" &&
          (c.body as ChaosInjectRequest).fault_type === "SIMULATE_HTTP_402"
      )
    ).toBe(true);

    // Chaos Card 3: Commercial -> Kaggle block
    await user.click(screen.getByTestId("chaos-card-commercial_kaggle_block"));
    await screen.findByText(/COMMERCIAL_POLICY_BLOCKED: Kaggle is strictly non-commercial\./i);

    // Chaos Card 4: PRIVATE_SENSITIVE -> Gemini block
    await user.click(screen.getByTestId("chaos-card-private_gemini_block"));
    await screen.findByText(
      /PRIVACY_POLICY_BLOCKED: gemini_free forbids PRIVATE_SENSITIVE payloads\./i
    );

    // Chaos Card 1: Modal $27 cap
    await user.click(screen.getByTestId("chaos-card-modal_27_cap"));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/chaos/inject" &&
            (c.body as ChaosInjectRequest).fault_type === "SIMULATE_MODAL_27_CAP"
        )
      ).toBe(true);
    });
  });

  it("Page 5 (Batch & Lane B): triggers >10 shard Confirmation Preview modal, dispatches confirmed fanout, and submits Kaggle & Colab jobs", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-batch"));
    await screen.findByText("Parallel Batch Fan-Out & Lane B Workers");

    // Set Frame Shards to 12 (> 10 -> PREVIEW_REQUIRED)
    const shardInputs = screen.getAllByRole("spinbutton");
    const frameShardInput = shardInputs[0];
    await user.clear(frameShardInput);
    await user.type(frameShardInput, "12");
    await user.click(screen.getByRole("button", { name: /Launch Fan-Out/i }));

    // Confirmation Preview Modal appears
    const previewModal = await screen.findByTestId("fanout-preview-modal");
    expect(previewModal).toHaveTextContent("12 shards");
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/fanout" &&
          (c.body as FanoutRequest).confirmed === false
      )
    ).toBe(true);

    // Click Confirm & Dispatch -> calls POST /v1/fanout with confirmed: true
    await user.click(within(previewModal).getByRole("button", { name: /Confirm & Dispatch/i }));
    await waitFor(() => {
      expect(screen.queryByTestId("fanout-preview-modal")).not.toBeInTheDocument();
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/fanout" &&
          (c.body as FanoutRequest).confirmed === true
      )
    ).toBe(true);

    // Renders per-provider shard counts and ordered frame_manifest SHA-256 table
    expect(await screen.findByText("Batch batch_confirmed_01")).toBeInTheDocument();
    expect(screen.getByText("Frame 1")).toBeInTheDocument();
    expect(screen.getByText("Frame 12")).toBeInTheDocument();
    expect(
      screen.getByText("0001abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234")
    ).toBeInTheDocument();

    // Kaggle Submitter calls POST /v1/jobs with required_provider_id: "kaggle"
    await user.click(screen.getByRole("button", { name: /Submit Kaggle Batch Job/i }));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/jobs" &&
            (c.body as JobSubmitRequest).required_provider_id === "kaggle"
        )
      ).toBe(true);
    });

    // Colab Exporter calls POST /v1/jobs with required_provider_id: "colab"
    await user.click(screen.getByRole("button", { name: /Generate Verified \.ipynb Notebook/i }));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/jobs" &&
            (c.body as JobSubmitRequest).required_provider_id === "colab"
        )
      ).toBe(true);
    });
  });

  it("Page 6 (Artifact Vault): switches backend, displays 8.5 GiB / Class A / Class B cap meters with ProvenanceBadges, and runs Dry-Run & Prune", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-vault"));
    await screen.findByText("Shared Artifact Vault & Free-Tier Caps");

    // 8.5 GiB / Class A / Class B cap meters render
    expect(screen.getByText(/B2 Storage Cap \(8\.5 GiB \/ 10 GiB\)/i)).toBeInTheDocument();
    expect(screen.getByText(/R2 Storage Cap \(8\.5 GiB \/ 10 GiB\)/i)).toBeInTheDocument();
    expect(screen.getByText(/R2 Class A Ops \(800k \/ 1M\)/i)).toBeInTheDocument();
    expect(screen.getByText(/R2 Class B Ops \(8M \/ 10M\)/i)).toBeInTheDocument();
    expect(screen.getAllByTestId("provenance-badge")).toHaveLength(5);

    // Switch backend to b2_private -> PATCH /v1/settings/studio
    await user.click(screen.getByRole("button", { name: /Backblaze B2 Free Tier/i }));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/v1/settings/studio" &&
            (c.body as { active_artifact_backend?: string }).active_artifact_backend ===
              "b2_private"
        )
      ).toBe(true);
    });

    // Dry-Run Prune
    await user.click(screen.getByRole("button", { name: /Dry-Run Prune/i }));
    const dryRunBanner = await screen.findByTestId("vault-prune-result");
    expect(dryRunBanner).toHaveTextContent("DRY-RUN PREVIEW");
    expect(dryRunBanner).toHaveTextContent("1 expired object(s)");
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/vault/prune" &&
          (c.body as VaultPruneRequest).dry_run === true
      )
    ).toBe(true);

    // Live Prune Expired Outputs
    await user.click(screen.getByRole("button", { name: /Prune Expired Outputs/i }));
    await waitFor(() => {
      expect(screen.getByTestId("vault-prune-result")).toHaveTextContent("PRUNE COMPLETED");
    });
    expect(
      state.calls.some(
        (c) =>
          c.method === "POST" &&
          c.url === "/v1/vault/prune" &&
          (c.body as VaultPruneRequest).dry_run === false
      )
    ).toBe(true);
  });

  it("Page 7 (Antigravity MCP): displays zero-secret mcp_config.json and runs live Self-Test verifying all 6 tools + latency_ms", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-mcp"));
    await screen.findByText("Antigravity MCP Connector (Stdio)");

    const configPre = await screen.findByTestId("mcp-config-json");
    expect(configPre).toHaveTextContent("${GPU_STUDIO_API_KEY}");
    expect(configPre.textContent).not.toMatch(/gstudio_[A-Za-z0-9]+/);

    // Click Self-Test -> POST /v1/mcp/self-test
    await user.click(screen.getByTestId("run-mcp-self-test-btn"));
    const resultBox = await screen.findByTestId("mcp-self-test-result");
    expect(resultBox).toHaveTextContent("MCP HANDSHAKE VERIFIED — PASS");
    expect(resultBox).toHaveTextContent("42.7 ms");
    expect(resultBox).toHaveTextContent("stdout_clean: true");

    for (const toolName of [
      "gpu_get_cluster_status",
      "gpu_run_inference",
      "gpu_fanout_batch",
      "gpu_submit_training",
      "gpu_poll_job",
      "gpu_emergency_stop",
    ]) {
      expect(resultBox).toHaveTextContent(toolName);
    }

    expect(state.calls.some((c) => c.method === "POST" && c.url === "/v1/mcp/self-test")).toBe(
      true
    );
  });

  it("Page 8 (Alerts & Audit): acknowledges alert, renders audit logs, toggles Windows Toast, and fires test notification", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("ui-mode-engineer"));
    await screen.findByText("Cluster Command Overview");
    await user.click(screen.getByTestId("nav-alerts"));
    await screen.findByText("Alerts, Audit Timeline & Watchdog");

    // Audit Log timeline renders from GET /v1/audit-logs
    expect(await screen.findByText("STUDIO_INITIALIZED")).toBeInTheDocument();

    // Acknowledge alert -> POST /v1/alerts/alert_seed_01/ack
    await user.click(screen.getByRole("button", { name: /^Acknowledge$/i }));
    await waitFor(() => {
      expect(
        state.calls.some((c) => c.method === "POST" && c.url === "/v1/alerts/alert_seed_01/ack")
      ).toBe(true);
    });
    expect(await screen.findByText("ACKED")).toBeInTheDocument();

    // Toggle Windows Toast and save -> PATCH /v1/settings/studio
    const toastCheckbox = screen.getByRole("checkbox");
    expect(toastCheckbox).toBeChecked();
    await user.click(toastCheckbox);
    expect(toastCheckbox).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: /Save Watchdog Settings/i }));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/v1/settings/studio" &&
            (c.body as { windows_toast_enabled?: boolean }).windows_toast_enabled === false
        )
      ).toBe(true);
    });

    // Send Test Notification -> POST /v1/alerts/test
    await user.click(screen.getByTestId("send-test-notification-btn"));
    await waitFor(() => {
      expect(state.calls.some((c) => c.method === "POST" && c.url === "/v1/alerts/test")).toBe(
        true
      );
    });
    expect(await screen.findByText(/Test alert alert_test_1 dispatched live/i)).toBeInTheDocument();
  });

  it("v1.1 Simple View default: plain-English labels, Provenance Badges, STOP ALL CLOUD GPUS, and localStorage mode persistence", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");

    expect(screen.getByTestId("nav-providers")).toHaveTextContent("Free GPU Accounts");
    expect(screen.getByTestId("nav-projects")).toHaveTextContent("My Websites & Apps");
    expect(screen.getByTestId("nav-mcp")).toHaveTextContent("Connect Antigravity");
    expect(screen.getByTestId("kill-switch-button")).toHaveTextContent("STOP ALL CLOUD GPUS");
    expect(screen.getAllByText(/No-Card Free Mode \(ON — \$0 Safe\)/i).length).toBeGreaterThan(0);

    const badges = screen.getAllByTestId("provenance-badge");
    expect(badges.some((b) => b.textContent?.includes("Local Estimate"))).toBe(true);
    expect(badges.some((b) => b.textContent?.includes("Verified by You"))).toBe(true);
    expect(badges.some((b) => b.textContent?.includes("Live From Provider"))).toBe(true);

    await user.click(screen.getByTestId("ui-mode-engineer"));
    expect(window.localStorage.getItem("gpu_studio_ui_mode")).toBe("engineer");
    expect(screen.getByTestId("nav-providers")).toHaveTextContent("Provider Radar");

    await user.click(screen.getByTestId("ui-mode-simple"));
    expect(window.localStorage.getItem("gpu_studio_ui_mode")).toBe("simple");
    expect(screen.getByTestId("nav-providers")).toHaveTextContent("Free GPU Accounts");
  });

  it("v1.1 LIVE RIGHT NOW card & header pill: inline Antigravity pause and Website disconnect", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    const liveCard = await screen.findByTestId("live-right-now-card");
    expect(liveCard).toHaveTextContent("LIVE RIGHT NOW");
    expect(liveCard).toHaveTextContent("READY — Next Up:");
    expect(screen.getByTestId("header-live-pill")).toHaveTextContent("READY:");

    // Inline Pause Antigravity
    await user.click(screen.getByTestId("live-toggle-antigravity-btn"));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/mcp/toggle" &&
            (c.body as { enabled: boolean }).enabled === false
        )
      ).toBe(true);
    });
    expect(liveCard).toHaveTextContent("Paused");

    // Inline Pause Wave Back
    await user.click(screen.getByTestId("live-toggle-app-wave-back"));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/v1/projects/wave-back" &&
            (c.body as { active?: boolean }).active === false
        )
      ).toBe(true);
    });
  });

  it("v1.1.1 Overview clarity: distinct short names, Antigravity Connect CTA when uninstalled, and matching capacity count", async () => {
    const state = makeDefaultBackendState();
    state.mcpStatus.installed_in_antigravity = false;
    state.providers.push({
      provider_id: "colab",
      display_name: "Google Colab Free GPU",
      bucket: "ZERO_CARD",
      lane: "LANE_B",
      supports_commercial: true,
      allows_private_data: true,
      max_vram_gb: 15,
      max_concurrency: 1,
      supported_tasks: ["TRAIN_JOB"],
      pricing_rates: {},
      data_source_badge: "LOCAL_ESTIMATE",
      portal_url: "https://colab.research.google.com",
      locked_reason: null,
      settings: {
        provider_id: "colab",
        enabled: true,
        portal_spend_limit_confirmed: false,
        soft_cap_pct: 0.9,
        warning_pct: 0.8,
        cost_safety_multiplier: 1.0,
        custom_concurrency_cap: 1,
        priority_weight: 210,
        updated_at: "2026-12-24T12:00:00Z",
      },
      breaker: {
        provider_id: "colab",
        state: "HEALTHY",
        consecutive_failures: 0,
        first_failure_at: null,
        last_failure_at: null,
        last_error_code: null,
        last_error_message: null,
        tripped_at: null,
        cooldown_until: null,
        requires_founder_ack: false,
      },
      quotas: [],
    });
    state.providerCreds.colab = true;
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    const liveCard = await screen.findByTestId("live-right-now-card");
    // Distinct short names (never two "Google" chips)
    expect(liveCard).toHaveTextContent("Gemini Free");
    expect(liveCard).toHaveTextContent("Colab Free");
    expect(liveCard).toHaveTextContent("Workers AI");
    expect(liveCard).toHaveTextContent("Groq Free");
    expect(liveCard).toHaveTextContent("Local CPU");

    // Batch-only Colab is NOT picked as Next Up
    expect(liveCard).toHaveTextContent("READY — Next Up: Local Workstation CPU/GPU Fallback");

    // Matching connected count on Free GPU Capacity card + human-readable storage label
    expect(screen.getByTestId("capacity-connected-count")).toHaveTextContent("3");
    expect(screen.getByText("Local Disk Vault")).toBeInTheDocument();

    // Unconfigured cloud accounts show "Needs Key" instead of ON in Simple View
    expect(screen.getByTestId("overview-needs-key-groq_free")).toHaveTextContent("Needs Key");
    expect(screen.getByTestId("overview-needs-key-gemini_free")).toHaveTextContent("Needs Key");

    // Antigravity shows Connect CTA instead of Pause when not installed
    expect(screen.queryByTestId("live-toggle-antigravity-btn")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("live-connect-antigravity-btn"));
    expect(await screen.findByTestId("antigravity-connection-card")).toBeInTheDocument();
  });

  it("v1.1 Free GPU Accounts: 1-Click Connect & Disconnect modals + Beam Locked (Paid Plan)", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("nav-providers"));
    await screen.findByRole("heading", { name: "Free GPU Accounts" });

    // Beam is permanently locked
    expect(screen.getByTestId("provider-conn-status-beam")).toHaveTextContent("Locked (Paid Plan)");
    expect(screen.getByTestId("connect-provider-btn-beam")).toBeDisabled();

    // Groq starts Not Connected -> connect via modal
    expect(screen.getByTestId("provider-conn-status-groq_free")).toHaveTextContent("Not Connected");
    await user.click(screen.getByTestId("connect-provider-btn-groq_free"));
    const connectModal = await screen.findByTestId("connect-provider-modal");
    const keyInput = within(connectModal).getByLabelText(/^Groq API Key/i);
    await user.type(keyInput, "gsk_test_key_value");
    await user.click(within(connectModal).getByTestId("save-test-provider-btn"));

    await waitFor(() => {
      expect(screen.queryByTestId("connect-provider-modal")).not.toBeInTheDocument();
    });
    expect(
      state.calls.some((c) => c.method === "POST" && c.url === "/v1/providers/groq_free/connect")
    ).toBe(true);

    // Pause Only -> clear_credentials: false
    await user.click(screen.getByTestId("disconnect-provider-btn-groq_free"));
    const discModal = await screen.findByTestId("disconnect-provider-modal");
    await user.click(within(discModal).getByTestId("provider-pause-only-btn"));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/providers/groq_free/disconnect" &&
            (c.body as { clear_credentials: boolean }).clear_credentials === false
        )
      ).toBe(true);
    });

    // Disconnect & Remove Saved Key -> clear_credentials: true
    await user.click(screen.getByTestId("disconnect-provider-btn-groq_free"));
    const discModal2 = await screen.findByTestId("disconnect-provider-modal");
    await user.click(within(discModal2).getByTestId("provider-remove-key-btn"));
    await waitFor(() => {
      expect(
        state.calls.some(
          (c) =>
            c.method === "POST" &&
            c.url === "/v1/providers/groq_free/disconnect" &&
            (c.body as { clear_credentials: boolean }).clear_credentials === true
        )
      ).toBe(true);
    });
  });

  it("v1.1 Connect Antigravity: 1-Click Connect, Instant Pause, Uninstall, and collapsible Manual JSON", async () => {
    const state = makeDefaultBackendState();
    state.mcpStatus.installed_in_antigravity = false;
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("nav-mcp"));
    await screen.findByTestId("antigravity-connection-card");

    expect(screen.getByTestId("antigravity-status-badge")).toHaveTextContent("Not Connected");
    // Manual JSON collapsed by default in Simple View
    expect(screen.queryByTestId("mcp-config-json")).not.toBeInTheDocument();

    // 1-Click Connect
    await user.click(screen.getByTestId("mcp-install-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("antigravity-status-badge")).toHaveTextContent("Connected");
    });
    expect(screen.getByTestId("mcp-self-test-result")).toHaveTextContent("MCP HANDSHAKE VERIFIED — PASS");

    // Instant Pause
    await user.click(screen.getByTestId("mcp-toggle-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("antigravity-status-badge")).toHaveTextContent("Paused");
    });

    // Disconnect & Remove
    await user.click(screen.getByTestId("mcp-uninstall-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("antigravity-status-badge")).toHaveTextContent("Not Connected");
    });

    // Expand Manual Setup JSON
    await user.click(screen.getByTestId("toggle-manual-mcp-json-btn"));
    expect(await screen.findByTestId("mcp-config-json")).toHaveTextContent("${GPU_STUDIO_API_KEY}");
  });

  it("v1.1 My Websites & Apps: removes sample, creates new Voice Copy Website, toggles ON/OFF, and renders 3-tab connect drawer", async () => {
    const state = makeDefaultBackendState();
    installStatefulMockFetch(state);
    const user = userEvent.setup();

    render(<App />);
    await screen.findByText("Home & Live Status");
    await user.click(screen.getByTestId("nav-projects"));
    await screen.findByRole("heading", { name: "My Websites & Apps" });

    // Remove sample template Wave Back
    await user.click(screen.getByTestId("remove-sample-wave-back"));
    await waitFor(() => {
      expect(screen.queryByTestId("project-card-wave-back")).not.toBeInTheDocument();
    });

    // Create new website via 3-field wizard
    await user.click(screen.getByTestId("open-connect-app-btn"));
    const modal = await screen.findByTestId("connect-app-modal");
    await user.type(within(modal).getByTestId("new-app-name-input"), "My Voice Copy Website");
    await user.type(within(modal).getByTestId("new-app-origin-input"), "http://localhost:3000");
    await user.click(within(modal).getByTestId("create-app-submit-btn"));

    await waitFor(() => {
      expect(screen.queryByTestId("connect-app-modal")).not.toBeInTheDocument();
    });
    expect(await screen.findByTestId("project-card-my-voice-copy-website")).toBeInTheDocument();
    expect(screen.getByTestId("one-time-api-key-box")).toHaveTextContent("gstudio_app_key_1");

    // Drawer defaults to Antigravity prompt with zero hardcoded secrets
    const drawerCode = screen.getByTestId("connect-drawer-code");
    expect(drawerCode).toHaveTextContent("my-voice-copy-website");
    expect(drawerCode).toHaveTextContent("${GPU_STUDIO_API_KEY}");
    expect(drawerCode.textContent).not.toContain("gstudio_app_key_1");

    // Switch to JavaScript & Python tabs
    await user.click(screen.getByTestId("tab-connect-js"));
    expect(screen.getByTestId("connect-drawer-code")).toHaveTextContent("fetch(\"http://127.0.0.1:8787/v1/jobs\"");
    await user.click(screen.getByTestId("tab-connect-py"));
    expect(screen.getByTestId("connect-drawer-code")).toHaveTextContent("from gpu_studio_sdk import GpuStudioClient");

    // Instant ON/OFF disconnect toggle
    await user.click(screen.getByTestId("toggle-project-my-voice-copy-website"));
    await waitFor(() => {
      expect(screen.getByTestId("toggle-project-my-voice-copy-website")).toHaveTextContent(
        "Disconnected"
      );
    });
  });
});
