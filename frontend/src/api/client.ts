import type {
  Alert,
  AlertSeverity,
  AuditLog,
  ChaosInjectRequest,
  CircuitBreaker,
  FanoutRequest,
  FanoutResponse,
  HealthResponse,
  Job,
  JobSubmitRequest,
  LiveSummaryResponse,
  McpConfigResponse,
  McpInstallResponse,
  McpSelfTestRequest,
  McpSelfTestResponse,
  McpStatusResponse,
  McpUninstallResponse,
  Project,
  ProjectCreatedResponse,
  ProjectCreateRequest,
  ProjectKey,
  ProjectKeyCreated,
  ProjectKeyCreateRequest,
  ProjectUpdateRequest,
  Provider,
  ProviderConnectionInfo,
  ProviderConnectRequest,
  ProviderConnectResponse,
  ProviderDisconnectRequest,
  ProviderDisconnectResponse,
  ProviderSettingsUpdateRequest,
  RecalibrateRequest,
  RecalibrateResponse,
  StudioSettings,
  StudioSettingsUpdateRequest,
  TripOrResetBreakerRequest,
  VaultObject,
  VaultPruneRequest,
  VaultPruneResponse,
} from "../types/api";

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (init?.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(path, {
    ...init,
    headers: {
      ...headers,
      ...(init?.headers as Record<string, string> | undefined),
    },
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status} ${response.statusText}`;
    try {
      const parsed = (await response.json()) as { detail?: unknown };
      if (typeof parsed?.detail === "string") {
        detail = parsed.detail;
      } else if (parsed?.detail !== undefined) {
        detail = JSON.stringify(parsed.detail);
      }
    } catch {
      try {
        const text = await response.text();
        if (text.trim()) {
          detail = text.trim();
        }
      } catch {
        // Keep HTTP fallback message
      }
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export const apiClient = {
  // Health & Live Summary
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/v1/health");
  },

  getLiveSummary(): Promise<LiveSummaryResponse> {
    return requestJson<LiveSummaryResponse>("/v1/live-summary");
  },

  // Studio Settings & Kill Switch
  getStudioSettings(): Promise<StudioSettings> {
    return requestJson<StudioSettings>("/v1/settings/studio");
  },

  updateStudioSettings(patch: StudioSettingsUpdateRequest): Promise<StudioSettings> {
    return requestJson<StudioSettings>("/v1/settings/studio", {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  setKillSwitch(engaged: boolean, reason?: string): Promise<StudioSettings> {
    return requestJson<StudioSettings>("/v1/settings/kill-switch", {
      method: "POST",
      body: JSON.stringify({
        engaged,
        reason:
          reason ??
          (engaged
            ? "Founder triggered EMERGENCY FREEZE ALL CLOUD GPUS from header control."
            : "Founder released cloud GPU emergency freeze."),
        actor: "founder",
      }),
    });
  },

  // Providers
  listProviders(): Promise<Provider[]> {
    return requestJson<Provider[]>("/v1/providers");
  },

  getProviderConnection(providerId: string): Promise<ProviderConnectionInfo> {
    return requestJson<ProviderConnectionInfo>(
      `/v1/providers/${encodeURIComponent(providerId)}/connection`
    );
  },

  connectProvider(
    providerId: string,
    body: ProviderConnectRequest
  ): Promise<ProviderConnectResponse> {
    return requestJson<ProviderConnectResponse>(
      `/v1/providers/${encodeURIComponent(providerId)}/connect`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    );
  },

  disconnectProvider(
    providerId: string,
    body?: ProviderDisconnectRequest
  ): Promise<ProviderDisconnectResponse> {
    return requestJson<ProviderDisconnectResponse>(
      `/v1/providers/${encodeURIComponent(providerId)}/disconnect`,
      {
        method: "POST",
        body: JSON.stringify(body ?? {}),
      }
    );
  },

  updateProviderSettings(
    providerId: string,
    patch: ProviderSettingsUpdateRequest
  ): Promise<Provider> {
    return requestJson<Provider>(`/v1/providers/${encodeURIComponent(providerId)}/settings`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
  },

  recalibrateProvider(
    providerId: string,
    body: RecalibrateRequest
  ): Promise<RecalibrateResponse> {
    return requestJson<RecalibrateResponse>(
      `/v1/providers/${encodeURIComponent(providerId)}/recalibrate`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    );
  },

  tripOrResetProvider(
    providerId: string,
    body: TripOrResetBreakerRequest
  ): Promise<CircuitBreaker> {
    return requestJson<CircuitBreaker>(
      `/v1/providers/${encodeURIComponent(providerId)}/trip`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    );
  },

  // Jobs & Fanout
  listJobs(limit = 50, projectId?: string): Promise<Job[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (projectId) {
      params.set("project_id", projectId);
    }
    return requestJson<Job[]>(`/v1/jobs?${params.toString()}`);
  },

  submitJob(body: JobSubmitRequest): Promise<Job> {
    return requestJson<Job>("/v1/jobs", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  getJob(jobId: string): Promise<Job> {
    return requestJson<Job>(`/v1/jobs/${encodeURIComponent(jobId)}`);
  },

  submitFanout(body: FanoutRequest): Promise<FanoutResponse> {
    return requestJson<FanoutResponse>("/v1/fanout", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  // Alerts & Audit Logs
  listAlerts(unackedOnly = false, limit = 100): Promise<Alert[]> {
    const params = new URLSearchParams({
      unacked_only: String(unackedOnly),
      limit: String(limit),
    });
    return requestJson<Alert[]>(`/v1/alerts?${params.toString()}`);
  },

  ackAlert(alertId: string): Promise<Alert> {
    return requestJson<Alert>(`/v1/alerts/${encodeURIComponent(alertId)}/ack`, {
      method: "POST",
    });
  },

  fireTestNotification(body?: {
    title?: string;
    message?: string;
    severity?: AlertSeverity;
  }): Promise<Alert> {
    return requestJson<Alert>("/v1/alerts/test", {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    });
  },

  listAuditLogs(limit = 100): Promise<AuditLog[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    return requestJson<AuditLog[]>(`/v1/audit-logs?${params.toString()}`);
  },

  // Artifact Vault
  listVaultObjects(storageBackend?: string, includeDeleted = false): Promise<VaultObject[]> {
    const params = new URLSearchParams({ include_deleted: String(includeDeleted) });
    if (storageBackend) {
      params.set("storage_backend", storageBackend);
    }
    return requestJson<VaultObject[]>(`/v1/vault/objects?${params.toString()}`);
  },

  pruneVault(body: VaultPruneRequest): Promise<VaultPruneResponse> {
    return requestJson<VaultPruneResponse>("/v1/vault/prune", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  // Projects & Keys
  listProjects(): Promise<Project[]> {
    return requestJson<Project[]>("/v1/projects");
  },

  createProject(body: ProjectCreateRequest): Promise<ProjectCreatedResponse> {
    return requestJson<ProjectCreatedResponse>("/v1/projects", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  updateProject(projectId: string, body: ProjectUpdateRequest): Promise<Project> {
    return requestJson<Project>(`/v1/projects/${encodeURIComponent(projectId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },

  deleteProject(projectId: string): Promise<{ project_id: string; deleted: boolean }> {
    return requestJson<{ project_id: string; deleted: boolean }>(
      `/v1/projects/${encodeURIComponent(projectId)}`,
      { method: "DELETE" }
    );
  },

  listProjectKeys(projectId: string): Promise<ProjectKey[]> {
    return requestJson<ProjectKey[]>(
      `/v1/projects/${encodeURIComponent(projectId)}/keys`
    );
  },

  createProjectKey(
    projectId: string,
    body: ProjectKeyCreateRequest
  ): Promise<ProjectKeyCreated> {
    return requestJson<ProjectKeyCreated>(
      `/v1/projects/${encodeURIComponent(projectId)}/keys`,
      {
        method: "POST",
        body: JSON.stringify(body),
      }
    );
  },

  revokeProjectKey(projectId: string, keyId: string): Promise<ProjectKey> {
    return requestJson<ProjectKey>(
      `/v1/projects/${encodeURIComponent(projectId)}/keys/${encodeURIComponent(keyId)}/revoke`,
      {
        method: "POST",
      }
    );
  },

  // Chaos Fault Injection
  injectChaos(body: ChaosInjectRequest): Promise<ChaosInjectRequest> {
    return requestJson<ChaosInjectRequest>("/v1/chaos/inject", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  clearChaos(providerId: string): Promise<{ provider_id: string; cleared: boolean }> {
    return requestJson<{ provider_id: string; cleared: boolean }>(
      `/v1/chaos/inject/${encodeURIComponent(providerId)}`,
      { method: "DELETE" }
    );
  },

  listChaosFaults(): Promise<ChaosInjectRequest[]> {
    return requestJson<ChaosInjectRequest[]>("/v1/chaos/faults");
  },

  // MCP Connector
  getMcpConfig(): Promise<McpConfigResponse> {
    return requestJson<McpConfigResponse>("/v1/mcp/config");
  },

  getMcpStatus(): Promise<McpStatusResponse> {
    return requestJson<McpStatusResponse>("/v1/mcp/status");
  },

  toggleMcpBridge(enabled: boolean): Promise<McpStatusResponse> {
    return requestJson<McpStatusResponse>("/v1/mcp/toggle", {
      method: "POST",
      body: JSON.stringify({ enabled, actor: "founder" }),
    });
  },

  installMcp(runSelfTest = true): Promise<McpInstallResponse> {
    return requestJson<McpInstallResponse>("/v1/mcp/install", {
      method: "POST",
      body: JSON.stringify({ run_self_test: runSelfTest, actor: "founder" }),
    });
  },

  uninstallMcp(): Promise<McpUninstallResponse> {
    return requestJson<McpUninstallResponse>("/v1/mcp/uninstall", {
      method: "POST",
      body: JSON.stringify({ actor: "founder" }),
    });
  },

  runMcpSelfTest(body?: McpSelfTestRequest): Promise<McpSelfTestResponse> {
    return requestJson<McpSelfTestResponse>("/v1/mcp/self-test", {
      method: "POST",
      body: JSON.stringify(body ?? {}),
    });
  },
};
