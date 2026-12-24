import { useCallback, useEffect, useState } from "react";
import { AlertCircle } from "lucide-react";
import { apiClient, ApiError } from "./api/client";
import { HeaderBar } from "./components/HeaderBar";
import { Sidebar } from "./components/Sidebar";
import { ToastStack } from "./components/ToastStack";
import { TopStatusBanner } from "./components/TopStatusBanner";
import { useTelemetry } from "./hooks/useTelemetry";
import { AlertsAuditPage } from "./pages/AlertsAuditPage";
import { ArtifactVaultPage } from "./pages/ArtifactVaultPage";
import { BatchQueuePage } from "./pages/BatchQueuePage";
import { ChaosPlaygroundPage } from "./pages/ChaosPlaygroundPage";
import { McpConnectorPage } from "./pages/McpConnectorPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ProjectsKeysPage } from "./pages/ProjectsKeysPage";
import { ProviderRadarPage } from "./pages/ProviderRadarPage";
import type {
  Alert,
  HealthResponse,
  Job,
  LiveSummaryResponse,
  PageId,
  Project,
  Provider,
  StudioSettings,
  UiMode,
  VaultObject,
} from "./types/api";

const UI_MODE_STORAGE_KEY = "gpu_studio_ui_mode";

function readInitialUiMode(): UiMode {
  if (typeof window === "undefined") return "simple";
  try {
    return window.localStorage.getItem(UI_MODE_STORAGE_KEY) === "engineer"
      ? "engineer"
      : "simple";
  } catch {
    return "simple";
  }
}

export function App() {
  const [activePage, setActivePage] = useState<PageId>("overview");
  const [uiMode, setUiMode] = useState<UiMode>(readInitialUiMode);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [studioSettings, setStudioSettings] = useState<StudioSettings | null>(null);
  const [liveSummary, setLiveSummary] = useState<LiveSummaryResponse | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [vaultObjects, setVaultObjects] = useState<VaultObject[]>([]);

  const [initialLoading, setInitialLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyKillSwitch, setBusyKillSwitch] = useState<boolean>(false);

  const handleChangeUiMode = useCallback((mode: UiMode) => {
    setUiMode(mode);
    try {
      window.localStorage.setItem(UI_MODE_STORAGE_KEY, mode);
    } catch {
      // Ignore storage errors in restricted environments
    }
  }, []);

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    try {
      const [
        healthData,
        settingsData,
        liveData,
        providersData,
        alertsData,
        jobsData,
        projectsData,
        vaultData,
      ] = await Promise.all([
        apiClient.getHealth(),
        apiClient.getStudioSettings(),
        apiClient.getLiveSummary(),
        apiClient.listProviders(),
        apiClient.listAlerts(false, 100),
        apiClient.listJobs(50),
        apiClient.listProjects(),
        apiClient.listVaultObjects(),
      ]);

      setHealth(healthData);
      setStudioSettings(settingsData);
      setLiveSummary(liveData);
      setProviders(providersData);
      setAlerts(alertsData);
      setJobs(jobsData);
      setProjects(projectsData);
      setVaultObjects(vaultData);
      setLoadError(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setLoadError(`Control Plane API Error (HTTP ${err.status}): ${err.detail}`);
      } else {
        setLoadError(
          err instanceof Error
            ? `Failed to reach Virtual GPU Studio backend: ${err.message}`
            : "Failed to reach Virtual GPU Studio backend."
        );
      }
    } finally {
      setInitialLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const { wsStatus, toasts, dismissToast } = useTelemetry({
    onRefresh: () => {
      void refreshAll();
    },
  });

  const handleToggleKillSwitch = async () => {
    const nextEngaged = !(studioSettings?.global_kill_switch ?? false);
    setBusyKillSwitch(true);
    setLoadError(null);
    try {
      const updated = await apiClient.setKillSwitch(
        nextEngaged,
        nextEngaged
          ? "Founder clicked EMERGENCY FREEZE ALL CLOUD GPUS in header bar."
          : "Founder released cloud GPU emergency freeze."
      );
      setStudioSettings(updated);
      await refreshAll();
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? `Kill Switch Error (HTTP ${err.status}): ${err.detail}`
          : "Failed to toggle kill switch."
      );
    } finally {
      setBusyKillSwitch(false);
    }
  };

  const handleReleaseKillSwitch = async () => {
    setBusyKillSwitch(true);
    setLoadError(null);
    try {
      const updated = await apiClient.setKillSwitch(
        false,
        "Founder released cloud GPU freeze from persistent top status banner."
      );
      setStudioSettings(updated);
      await refreshAll();
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? `Kill Switch Error (HTTP ${err.status}): ${err.detail}`
          : "Failed to release kill switch."
      );
    } finally {
      setBusyKillSwitch(false);
    }
  };

  const unackedAlertCount = alerts.filter((a) => !a.acknowledged).length;
  const activeProvidersCount = providers.filter(
    (p) => p.settings.enabled && p.bucket !== "SUNSET_WATCHLIST"
  ).length;

  return (
    <div className="flex min-h-screen flex-col text-slate-100">
      {/* Un-dismissable Persistent Top Status Banner */}
      <TopStatusBanner
        studioSettings={studioSettings}
        providers={providers}
        uiMode={uiMode}
        busyKillSwitch={busyKillSwitch}
        onReleaseKillSwitch={() => void handleReleaseKillSwitch()}
        onNavigate={setActivePage}
      />

      {/* Sticky Global Header with Emergency Freeze Button */}
      <HeaderBar
        health={health}
        studioSettings={studioSettings}
        liveSummary={liveSummary}
        wsStatus={wsStatus}
        uiMode={uiMode}
        busyKillSwitch={busyKillSwitch}
        refreshing={refreshing}
        onChangeUiMode={handleChangeUiMode}
        onToggleKillSwitch={() => void handleToggleKillSwitch()}
        onManualRefresh={() => void refreshAll()}
      />

      {/* Main Layout */}
      <div className="mx-auto flex w-full max-w-[1680px] flex-1 flex-col lg:flex-row">
        <Sidebar
          activePage={activePage}
          uiMode={uiMode}
          unackedAlertCount={unackedAlertCount}
          activeProvidersCount={activeProvidersCount}
          onSelectPage={setActivePage}
        />

        <main className="min-w-0 flex-1 p-4 sm:p-6">
          {loadError && (
            <div className="mb-5 flex items-center justify-between gap-3 rounded-xl border border-rose-500/50 bg-rose-500/15 px-4 py-3 text-xs text-rose-100">
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
                <span>{loadError}</span>
              </div>
              <button
                type="button"
                onClick={() => void refreshAll()}
                className="rounded-lg border border-rose-400/50 bg-rose-500/20 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-rose-500/30"
              >
                Retry
              </button>
            </div>
          )}

          {initialLoading ? (
            <div className="glass-panel flex flex-col items-center justify-center rounded-2xl py-24 text-center">
              <div className="h-8 w-8 animate-spin rounded-full border-2 border-emerald-500 border-t-transparent" />
              <div className="mt-3 text-sm font-semibold text-slate-200">
                Connecting to Virtual GPU Studio Control Plane…
              </div>
              <div className="mt-1 text-xs text-slate-400 tabular-mono">
                Loading SQLite telemetry, providers, quotas &amp; alerts
              </div>
            </div>
          ) : (
            <>
              {activePage === "overview" && (
                <OverviewPage
                  studioSettings={studioSettings}
                  providers={providers}
                  jobs={jobs}
                  liveSummary={liveSummary}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                  onNavigate={setActivePage}
                />
              )}
              {activePage === "providers" && (
                <ProviderRadarPage
                  studioSettings={studioSettings}
                  providers={providers}
                  liveSummary={liveSummary}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
              {activePage === "projects" && (
                <ProjectsKeysPage
                  projects={projects}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
              {activePage === "chaos" && (
                <ChaosPlaygroundPage
                  projects={projects}
                  providers={providers}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
              {activePage === "batch" && (
                <BatchQueuePage
                  projects={projects}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
              {activePage === "vault" && (
                <ArtifactVaultPage
                  studioSettings={studioSettings}
                  providers={providers}
                  vaultObjects={vaultObjects}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
              {activePage === "mcp" && (
                <McpConnectorPage uiMode={uiMode} onRefresh={refreshAll} />
              )}
              {activePage === "alerts" && (
                <AlertsAuditPage
                  studioSettings={studioSettings}
                  alerts={alerts}
                  uiMode={uiMode}
                  onRefresh={refreshAll}
                />
              )}
            </>
          )}
        </main>
      </div>

      {/* Real-time WebSocket Toast Stack */}
      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

export default App;
