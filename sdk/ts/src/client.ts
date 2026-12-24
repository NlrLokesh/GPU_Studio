/** Zero-runtime-dependency Virtual GPU Studio TypeScript SDK client (native fetch). */

import {
  AuthenticationError,
  ConfirmationRequiredError,
  GpuStudioError,
  KillSwitchActiveError,
  PolicyRejectedError,
  QuotaExhaustedError,
} from "./errors.ts";
import type {
  AlertItem,
  ClusterStatus,
  EmergencyStopOptions,
  FanoutOptions,
  FanoutResult,
  FetchFunction,
  GpuStudioClientOptions,
  JobResult,
  JobSubmitOptions,
  ProviderStatus,
  StudioSettings,
  TrainingOptions,
} from "./types.ts";

const DEFAULT_BASE_URL = "http://127.0.0.1:8787";
const DEFAULT_TIMEOUT_MS = 30_000;
const QUOTA_ERROR_MARKERS = [
  "SOFT_CAP_LOCKED",
  "EXHAUSTED_STOPPED",
  "SOFT_CAP_REACHED",
  "HTTP_402_EXHAUSTED",
  "DAILY_QUOTA_EXHAUSTED",
] as const;

function readEnvApiKey(): string | undefined {
  if (typeof process !== "undefined" && process.env) {
    const val = process.env["GPU_STUDIO_API_KEY"];
    if (typeof val === "string" && val.trim().length > 0) {
      return val.trim();
    }
  }
  return undefined;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function extractErrorCode(detail: string, fallback: string): string {
  const colonIdx = detail.indexOf(":");
  if (colonIdx > 0) {
    const candidate = detail.slice(0, colonIdx).trim();
    if (/^[A-Z0-9_]+$/i.test(candidate)) {
      return candidate;
    }
  }
  return fallback;
}

function containsQuotaMarker(text: string): boolean {
  const upper = text.toUpperCase();
  return QUOTA_ERROR_MARKERS.some((marker) => upper.includes(marker));
}

export class GpuStudioClient {
  readonly baseUrl: string;
  private readonly apiKey: string | undefined;
  private readonly timeoutMs: number;
  private readonly fetchImpl: FetchFunction;

  constructor(options: GpuStudioClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_BASE_URL).replace(/\/+$/, "");
    const rawKey = options.apiKey !== undefined ? options.apiKey : readEnvApiKey();
    this.apiKey = rawKey && rawKey.trim().length > 0 ? rawKey.trim() : undefined;
    this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    const resolvedFetch = options.fetchImpl ?? globalThis.fetch;
    if (typeof resolvedFetch !== "function") {
      throw new GpuStudioError("Native fetch is not available in this runtime.", {
        code: "FETCH_UNAVAILABLE",
      });
    }
    this.fetchImpl = resolvedFetch;
  }

  private buildHeaders(hasBody: boolean): Record<string, string> {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (hasBody) {
      headers["Content-Type"] = "application/json";
    }
    if (this.apiKey) {
      headers["X-API-Key"] = this.apiKey;
    }
    return headers;
  }

  private async requestJson<T>(
    method: string,
    path: string,
    body?: Record<string, unknown>,
  ): Promise<T> {
    const url = `${this.baseUrl}${path}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);

    let response: Response;
    try {
      response = await this.fetchImpl(url, {
        method,
        headers: this.buildHeaders(body !== undefined),
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      throw new GpuStudioError(`Network error calling ${method} ${path}: ${msg}`, {
        code: "NETWORK_ERROR",
        detail: msg,
      });
    } finally {
      clearTimeout(timer);
    }

    const rawText = await response.text();
    let parsed: unknown = null;
    if (rawText.length > 0) {
      try {
        parsed = JSON.parse(rawText);
      } catch {
        parsed = rawText;
      }
    }

    if (!response.ok) {
      const payload = isRecord(parsed) ? parsed : undefined;
      const detail =
        payload && typeof payload["detail"] === "string"
          ? payload["detail"]
          : `HTTP ${response.status} from ${method} ${path}`;

      if (response.status === 401) {
        throw new AuthenticationError(detail, {
          code: extractErrorCode(detail, "AUTHENTICATION_ERROR"),
          statusCode: 401,
          detail,
          payload,
        });
      }

      if (response.status === 402 || response.status === 429 || containsQuotaMarker(detail)) {
        throw new QuotaExhaustedError(detail, {
          code: extractErrorCode(detail, "QUOTA_EXHAUSTED"),
          statusCode: response.status,
          detail,
          payload,
        });
      }

      if (detail.toUpperCase().includes("KILL_SWITCH")) {
        throw new KillSwitchActiveError(detail, {
          code: extractErrorCode(detail, "KILL_SWITCH_ACTIVE"),
          statusCode: response.status,
          detail,
          payload,
        });
      }

      if (response.status === 403) {
        throw new PolicyRejectedError(detail, {
          code: extractErrorCode(detail, "POLICY_REJECTED"),
          statusCode: 403,
          detail,
          payload,
        });
      }

      throw new GpuStudioError(detail, {
        code: extractErrorCode(detail, `HTTP_${response.status}`),
        statusCode: response.status,
        detail,
        payload,
      });
    }

    return parsed as T;
  }

  private assertJobSubmissionOk(job: JobResult): JobResult {
    const errText = job.error_message ?? "";
    const payload = job as unknown as Record<string, unknown>;

    if (job.status === "BLOCKED_KILL_SWITCH") {
      throw new KillSwitchActiveError(errText || "Global kill switch is engaged.", {
        code: extractErrorCode(errText, "KILL_SWITCH_ACTIVE"),
        statusCode: 200,
        detail: errText || "Global kill switch is engaged.",
        payload,
      });
    }

    if (job.status === "POLICY_REJECTED") {
      if (containsQuotaMarker(errText)) {
        throw new QuotaExhaustedError(errText, {
          code: extractErrorCode(errText, "QUOTA_EXHAUSTED"),
          statusCode: 200,
          detail: errText,
          payload,
        });
      }
      throw new PolicyRejectedError(errText || "Job rejected by studio policy engine.", {
        code: extractErrorCode(errText, "POLICY_REJECTED"),
        statusCode: 200,
        detail: errText || "Job rejected by studio policy engine.",
        payload,
      });
    }

    if (job.status === "FAILED" && containsQuotaMarker(errText)) {
      throw new QuotaExhaustedError(errText, {
        code: extractErrorCode(errText, "QUOTA_EXHAUSTED"),
        statusCode: 200,
        detail: errText,
        payload,
      });
    }

    return job;
  }

  async clusterStatus(): Promise<ClusterStatus> {
    const [health, providers, studioSettings, alerts] = await Promise.all([
      this.requestJson<Record<string, unknown>>("GET", "/v1/health"),
      this.requestJson<ProviderStatus[]>("GET", "/v1/providers"),
      this.requestJson<StudioSettings>("GET", "/v1/settings/studio"),
      this.requestJson<AlertItem[]>("GET", "/v1/alerts?unacked_only=true"),
    ]);

    const unackedAlerts = Array.isArray(alerts)
      ? alerts.filter((alert) => !alert.acknowledged)
      : [];

    return {
      status: typeof health["status"] === "string" ? health["status"] : "ok",
      version: typeof health["version"] === "string" ? health["version"] : null,
      strict_no_card_mode:
        studioSettings?.strict_no_card_mode ?? Boolean(health["strict_no_card_mode"] ?? true),
      global_kill_switch:
        studioSettings?.global_kill_switch ?? Boolean(health["global_kill_switch"] ?? false),
      active_artifact_backend: studioSettings?.active_artifact_backend ?? null,
      active_providers_count: Number(health["active_providers_count"] ?? 0),
      blender_53_detected: Boolean(health["blender_53_detected"] ?? false),
      providers: Array.isArray(providers) ? providers : [],
      alerts: unackedAlerts,
      health,
      studio_settings: studioSettings ?? null,
    };
  }

  async runInference(options: JobSubmitOptions): Promise<JobResult> {
    const job = await this.requestJson<JobResult>("POST", "/v1/jobs", {
      project_id: options.projectId ?? "telugu-voice-studio",
      lane: "LANE_A",
      execution_mode: "SINGLE_FASTEST",
      task_type: options.taskType,
      payload: options.payload,
      privacy_level: options.privacyLevel ?? "PUBLIC",
      commercial_flag: options.commercialFlag ?? false,
      vram_min_gb: options.vramMinGb ?? 0.0,
      max_budget_usd_equiv: options.maxBudgetUsdEquiv ?? 0.0,
      fallback_policy: options.fallbackPolicy ?? "FAILOVER_TO_LOCAL",
      preferred_provider_id: options.preferredProviderId ?? null,
      required_provider_id: options.requiredProviderId ?? null,
      idempotency_key: options.idempotencyKey ?? null,
    });
    return this.assertJobSubmissionOk(job);
  }

  async fanoutBatch(options: FanoutOptions): Promise<FanoutResult> {
    if (!Array.isArray(options.shards) || options.shards.length < 1) {
      throw new GpuStudioError("shards must contain at least one shard object.", {
        code: "INVALID_ARGUMENTS",
      });
    }

    const result = await this.requestJson<FanoutResult>("POST", "/v1/fanout", {
      project_id: options.projectId ?? "3d-blender-studio",
      task_type: options.taskType ?? "BLENDER_RENDER",
      lane: options.lane ?? "LANE_A",
      shards: options.shards,
      privacy_level: options.privacyLevel ?? "PUBLIC",
      commercial_flag: options.commercialFlag ?? false,
      vram_min_gb: options.vramMinGb ?? 0.0,
      max_budget_usd_equiv: options.maxBudgetUsdEquiv ?? 0.5,
      estimated_usd_per_shard: options.estimatedUsdPerShard ?? 0.0,
      fallback_policy: options.fallbackPolicy ?? "FAILOVER_TO_LOCAL",
      preferred_provider_id: options.preferredProviderId ?? null,
      confirmed: options.confirmed ?? false,
      idempotency_key: options.idempotencyKey ?? null,
    });

    const payload = result as unknown as Record<string, unknown>;
    if (result.status === "PREVIEW_REQUIRED" || result.requires_confirmation) {
      if (options.raiseOnPreview) {
        const reason =
          result.confirmation_reason ?? "Fan-out batch requires confirmation before execution.";
        throw new ConfirmationRequiredError(reason, {
          code: "PREVIEW_REQUIRED",
          statusCode: 200,
          detail: reason,
          payload,
        });
      }
      return result;
    }

    if (result.status === "BLOCKED_KILL_SWITCH") {
      const reason = result.confirmation_reason ?? "Global kill switch is engaged.";
      throw new KillSwitchActiveError(reason, {
        code: "KILL_SWITCH_ACTIVE",
        statusCode: 200,
        detail: reason,
        payload,
      });
    }

    if (result.status === "POLICY_REJECTED") {
      const reason = result.confirmation_reason ?? "Fan-out batch rejected by policy engine.";
      throw new PolicyRejectedError(reason, {
        code: extractErrorCode(reason, "POLICY_REJECTED"),
        statusCode: 200,
        detail: reason,
        payload,
      });
    }

    return result;
  }

  async submitTraining(options: TrainingOptions): Promise<JobResult> {
    const target = options.target ?? "auto";
    if (target !== "auto" && target !== "kaggle" && target !== "colab") {
      throw new GpuStudioError(
        `Unsupported training target '${String(target)}'. Use 'auto', 'kaggle', or 'colab'.`,
        { code: "INVALID_ARGUMENTS" },
      );
    }

    const pinnedProvider = target === "kaggle" || target === "colab" ? target : null;
    const job = await this.requestJson<JobResult>("POST", "/v1/jobs", {
      project_id: options.projectId ?? "3d-blender-studio",
      lane: "LANE_B",
      execution_mode: "SINGLE_FASTEST",
      task_type: options.taskType ?? "TRAIN_JOB",
      payload: options.payload,
      privacy_level: options.privacyLevel ?? "PUBLIC",
      commercial_flag: options.commercialFlag ?? false,
      vram_min_gb: options.vramMinGb ?? 0.0,
      max_budget_usd_equiv: options.maxBudgetUsdEquiv ?? 0.0,
      fallback_policy: options.fallbackPolicy ?? "FAILOVER_TO_LOCAL",
      preferred_provider_id: pinnedProvider,
      required_provider_id: pinnedProvider,
      idempotency_key: options.idempotencyKey ?? null,
    });
    return this.assertJobSubmissionOk(job);
  }

  async pollJob(jobId: string): Promise<JobResult> {
    return this.requestJson<JobResult>("GET", `/v1/jobs/${encodeURIComponent(jobId)}`);
  }

  async emergencyStop(options: EmergencyStopOptions = {}): Promise<Record<string, unknown>> {
    const scope = options.scope ?? "global";
    const reason = options.reason ?? "TypeScript SDK emergency stop triggered";
    const engaged = options.engaged ?? true;

    if (scope === "global") {
      return this.requestJson<Record<string, unknown>>("POST", "/v1/settings/kill-switch", {
        engaged,
        reason,
        actor: "ts_sdk",
      });
    }

    if (scope === "provider") {
      if (!options.providerId || options.providerId.trim().length === 0) {
        throw new GpuStudioError("providerId is required when scope is 'provider'.", {
          code: "INVALID_ARGUMENTS",
        });
      }
      const pid = encodeURIComponent(options.providerId.trim());
      return this.requestJson<Record<string, unknown>>("POST", `/v1/providers/${pid}/trip`, {
        action: "trip",
        state: "MANUAL_RESET_REQUIRED",
        error_code: "TS_SDK_EMERGENCY_STOP",
        error_message: reason,
        actor: "ts_sdk",
      });
    }

    throw new GpuStudioError(`Unsupported emergencyStop scope '${String(scope)}'.`, {
      code: "INVALID_ARGUMENTS",
    });
  }

  async releaseKillSwitch(reason = "TypeScript SDK kill switch released"): Promise<Record<string, unknown>> {
    return this.emergencyStop({ scope: "global", reason, engaged: false });
  }
}
