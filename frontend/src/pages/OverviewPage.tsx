import { useState } from "react";
import {
  ArrowRight,
  Cpu,
  DollarSign,
  Gauge,
  GitBranch,
  Globe,
  Layers,
  Lock,
  PauseCircle,
  PlayCircle,
  Plug,
  Radio,
  ShieldCheck,
  Unlock,
  Zap,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import { ProvenanceBadge } from "../components/ProvenanceBadge";
import { StrictModeModal } from "../components/StrictModeModal";
import type {
  Job,
  LiveSummaryResponse,
  PageId,
  Provider,
  StudioSettings,
  UiMode,
} from "../types/api";
import {
  formatQuotaValue,
  formatTimestamp,
  getBreakerBadgeClasses,
  getQuotaBarColor,
} from "../utils/format";

interface OverviewPageProps {
  studioSettings: StudioSettings | null;
  providers: Provider[];
  jobs: Job[];
  liveSummary: LiveSummaryResponse | null;
  uiMode: UiMode;
  onRefresh: () => Promise<void>;
  onNavigate: (page: PageId) => void;
}

const SHORT_PROVIDER_NAMES: Record<string, string> = {
  local_cpu: "Local CPU",
  workers_ai: "Workers AI",
  groq_free: "Groq Free",
  gemini_free: "Gemini Free",
  kaggle: "Kaggle",
  colab: "Colab Free",
  hf_zerogpu: "HF ZeroGPU",
  modal: "Modal",
  cloudflare_r2: "Cloudflare R2",
  b2_private: "Backblaze B2",
  local_cas: "Local Disk Vault",
  beam: "Beam (Locked)",
};

const STORAGE_BACKEND_LABELS: Record<string, string> = {
  local_cas: "Local Disk Vault",
  b2_private: "Backblaze B2 Private",
  cloudflare_r2: "Cloudflare R2 Private",
};

function getShortProviderName(providerId: string, displayName: string): string {
  return SHORT_PROVIDER_NAMES[providerId] ?? displayName;
}

function getStorageBackendLabel(backend: string): string {
  return STORAGE_BACKEND_LABELS[backend] ?? backend;
}

export function OverviewPage({
  studioSettings,
  providers,
  jobs,
  liveSummary,
  uiMode,
  onRefresh,
  onNavigate,
}: OverviewPageProps) {
  const isSimple = uiMode === "simple";
  const [showStrictModal, setShowStrictModal] = useState(false);
  const [updatingStrict, setUpdatingStrict] = useState(false);
  const [strictError, setStrictError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [quickError, setQuickError] = useState<string | null>(null);

  const nonWatchlist = providers.filter((p) => p.bucket !== "SUNSET_WATCHLIST");
  const bucket1 = nonWatchlist.filter((p) => p.bucket === "ZERO_CARD");
  const bucket2 = nonWatchlist.filter((p) => p.bucket === "CARD_VERIFIED");

  const healthyEnabled = nonWatchlist.filter(
    (p) => p.settings.enabled && p.breaker.state === "HEALTHY"
  );
  const connectedPoolProviders = liveSummary
    ? liveSummary.connected_gpu_providers.filter((gp) => gp.connected)
    : healthyEnabled
        .filter((p) => p.lane !== "STORAGE")
        .map((p) => ({
          provider_id: p.provider_id,
          display_name: p.display_name,
        }));
  const connectedPoolCount = liveSummary
    ? liveSummary.connected_gpu_count
    : connectedPoolProviders.length;
  const totalComputeCatalogCount = liveSummary
    ? liveSummary.connected_gpu_providers.length
    : nonWatchlist.filter((p) => p.lane !== "STORAGE").length;
  const totalActiveVramGb = healthyEnabled.reduce((sum, p) => sum + p.max_vram_gb, 0);
  const totalHealthyConcurrency = healthyEnabled.reduce(
    (sum, p) => sum + (p.settings.custom_concurrency_cap ?? p.max_concurrency),
    0
  );
  const maxReferenceVram = Math.max(
    1,
    nonWatchlist.reduce((sum, p) => sum + p.max_vram_gb, 0)
  );
  const vramGaugePct = Math.min(100, Math.round((totalActiveVramGb / maxReferenceVram) * 100));

  const strictModeOn = studioSettings?.strict_no_card_mode ?? true;

  const handleToggleStrictMode = async () => {
    setStrictError(null);
    if (strictModeOn) {
      setShowStrictModal(true);
      return;
    }
    setUpdatingStrict(true);
    try {
      await apiClient.updateStudioSettings({
        strict_no_card_mode: true,
        actor: "founder",
      });
      await onRefresh();
    } catch (err) {
      setStrictError(err instanceof ApiError ? err.detail : "Failed to enable strict mode.");
    } finally {
      setUpdatingStrict(false);
    }
  };

  const handleConfirmDisableStrict = async () => {
    setUpdatingStrict(true);
    setStrictError(null);
    try {
      await apiClient.updateStudioSettings({
        strict_no_card_mode: false,
        actor: "founder",
      });
      setShowStrictModal(false);
      await onRefresh();
    } catch (err) {
      setStrictError(err instanceof ApiError ? err.detail : "Failed to update strict mode.");
    } finally {
      setUpdatingStrict(false);
    }
  };

  const handleToggleAntigravity = async () => {
    if (!liveSummary) return;
    setBusyAction("mcp");
    setQuickError(null);
    try {
      await apiClient.toggleMcpBridge(!liveSummary.antigravity_bridge.mcp_bridge_enabled);
      await onRefresh();
    } catch (err) {
      setQuickError(err instanceof ApiError ? err.detail : "Failed to pause/resume Antigravity.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleToggleApp = async (projectId: string, currentlyActive: boolean) => {
    setBusyAction(`app-${projectId}`);
    setQuickError(null);
    try {
      await apiClient.updateProject(projectId, { active: !currentlyActive });
      await onRefresh();
    } catch (err) {
      setQuickError(err instanceof ApiError ? err.detail : "Failed to update website status.");
    } finally {
      setBusyAction(null);
    }
  };

  const activeGpu = liveSummary?.active_gpu_right_now;
  const gpuProviders = liveSummary?.connected_gpu_providers ?? [];
  const liveByProviderId = new Map(gpuProviders.map((gp) => [gp.provider_id, gp]));
  const bridge = liveSummary?.antigravity_bridge;
  const apps = liveSummary?.connected_apps.apps ?? [];

  return (
    <div className="space-y-6">
      {/* v1.1 LIVE RIGHT NOW Command Strip */}
      <section
        data-testid="live-right-now-card"
        className="glass-panel rounded-2xl border border-emerald-500/35 bg-gradient-to-br from-slate-950/90 via-slate-900/75 to-emerald-950/25 p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <div className="flex items-center gap-2">
            <Radio
              className={`h-4 w-4 ${
                activeGpu?.status === "BUSY"
                  ? "animate-pulse text-emerald-400"
                  : activeGpu?.status === "FROZEN"
                    ? "text-rose-400"
                    : "text-sky-400"
              }`}
            />
            <h2 className="text-sm font-extrabold uppercase tracking-wider text-white">
              LIVE RIGHT NOW
            </h2>
          </div>
          <span className="text-[11px] text-slate-400">
            {isSimple
              ? "At-a-glance status of your GPUs, Antigravity, and connected websites."
              : "Live telemetry from GET /v1/live-summary + /ws/telemetry"}
          </span>
        </div>

        {quickError && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {quickError}
          </div>
        )}

        <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Tile 1: Active GPU Service Right Now */}
          <div className="rounded-xl border border-slate-800/90 bg-slate-950/75 p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Active GPU Service Right Now
            </div>

            {activeGpu?.status === "BUSY" ? (
              <div className="mt-2.5">
                <div className="inline-flex items-center gap-2 rounded-full border border-emerald-400/50 bg-emerald-500/20 px-3 py-1 text-xs font-bold text-emerald-100">
                  <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
                  <span>RUNNING ON: {activeGpu.display_name}</span>
                </div>
                <div className="mt-2 text-[11px] text-slate-300 tabular-mono">
                  Task: {activeGpu.task_type ?? "COMPUTE"} · {activeGpu.elapsed_seconds.toFixed(1)}s
                  elapsed
                </div>
              </div>
            ) : activeGpu?.status === "FROZEN" ? (
              <div className="mt-2.5">
                <div className="inline-flex items-center gap-2 rounded-full border border-rose-500/50 bg-rose-500/20 px-3 py-1 text-xs font-bold text-rose-100">
                  <span>ALL CLOUD GPUS STOPPED</span>
                </div>
                <div className="mt-2 text-[11px] text-slate-400">
                  Only your local Windows CPU can run until you resume cloud GPUs.
                </div>
              </div>
            ) : (
              <div className="mt-2.5">
                <div className="inline-flex items-center gap-2 rounded-full border border-sky-500/40 bg-sky-500/15 px-3 py-1 text-xs font-bold text-sky-100">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  <span>
                    READY — Next Up: {activeGpu?.display_name ?? "Local Windows CPU"}
                  </span>
                </div>
                {activeGpu && activeGpu.backup_chain.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1 text-[11px] text-slate-400">
                    <span>Backup:</span>
                    {activeGpu.backup_chain.slice(0, 3).map((b) => (
                      <span
                        key={b.provider_id}
                        className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-200"
                      >
                        {b.display_name}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Tile 2: Connected Free GPU Accounts */}
          <div className="flex flex-col justify-between rounded-xl border border-slate-800/90 bg-slate-950/75 p-4">
            <div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Connected Free GPU Accounts
                </span>
                <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
                  {liveSummary?.connected_gpu_count ?? 0} Connected
                </span>
              </div>

              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {gpuProviders.length === 0 ? (
                  <span className="text-xs text-slate-400">Loading provider accounts…</span>
                ) : (
                  gpuProviders.slice(0, 8).map((gp) => (
                    <span
                      key={gp.provider_id}
                      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                        gp.connected
                          ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200"
                          : "border-slate-700 bg-slate-900 text-slate-400"
                      }`}
                    >
                      <span>{getShortProviderName(gp.provider_id, gp.display_name)}</span>
                      <span>{gp.connected ? "Connected" : "Not Connected"}</span>
                    </span>
                  ))
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={() => onNavigate("providers")}
              className="mt-3 inline-flex w-fit items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-[11px] font-bold text-emerald-200 transition hover:bg-emerald-500/25"
            >
              <span>Connect a Free GPU</span>
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>

          {/* Tile 3: Connected Antigravity & Websites */}
          <div className="flex flex-col justify-between rounded-xl border border-slate-800/90 bg-slate-950/75 p-4">
            <div className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Connected Antigravity &amp; Websites
                </span>
                <span className="rounded-full border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 text-[10px] font-bold text-sky-200 tabular-mono">
                  {liveSummary?.connected_apps.connected_count ?? 0} Active
                </span>
              </div>

              {/* Antigravity quick row */}
              <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-1.5">
                <div className="flex items-center gap-1.5 text-xs">
                  <Plug className="h-3.5 w-3.5 text-emerald-400" />
                  <span className="font-semibold text-white">Antigravity</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                      !bridge?.installed_in_config
                        ? "bg-slate-800 text-slate-400"
                        : bridge.mcp_paused
                          ? "bg-amber-500/20 text-amber-200"
                          : "bg-emerald-500/20 text-emerald-300"
                    }`}
                  >
                    {!bridge?.installed_in_config
                      ? "Not Connected"
                      : bridge.mcp_paused
                        ? "Paused"
                        : "Connected"}
                  </span>
                </div>
                {bridge && !bridge.installed_in_config && (
                  <button
                    type="button"
                    data-testid="live-connect-antigravity-btn"
                    onClick={() => onNavigate("mcp")}
                    className="inline-flex items-center gap-1 rounded-md border border-emerald-500/45 bg-emerald-500/15 px-2 py-1 text-[10px] font-bold text-emerald-200 hover:bg-emerald-500/25"
                  >
                    <span>Connect</span>
                    <ArrowRight className="h-3 w-3" />
                  </button>
                )}
                {bridge && bridge.installed_in_config && (
                  <button
                    type="button"
                    data-testid="live-toggle-antigravity-btn"
                    disabled={busyAction === "mcp"}
                    onClick={() => void handleToggleAntigravity()}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:border-emerald-400 disabled:opacity-50"
                  >
                    {bridge.mcp_bridge_enabled ? (
                      <>
                        <PauseCircle className="h-3 w-3 text-amber-300" />
                        <span>Pause</span>
                      </>
                    ) : (
                      <>
                        <PlayCircle className="h-3 w-3 text-emerald-300" />
                        <span>Resume</span>
                      </>
                    )}
                  </button>
                )}
              </div>

              {/* Website/App chips */}
              <div className="flex flex-wrap gap-1.5">
                {apps.slice(0, 4).map((app) => (
                  <div
                    key={app.project_id}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                      app.active
                        ? "border-emerald-500/35 bg-emerald-500/12 text-emerald-100"
                        : "border-slate-700 bg-slate-900 text-slate-400"
                    }`}
                  >
                    <Globe className="h-2.5 w-2.5" />
                    <span>{app.name}</span>
                    <button
                      type="button"
                      data-testid={`live-toggle-app-${app.project_id}`}
                      disabled={busyAction === `app-${app.project_id}`}
                      onClick={() => void handleToggleApp(app.project_id, app.active)}
                      className="ml-0.5 rounded px-1 text-[9px] font-bold underline decoration-dotted hover:text-white disabled:opacity-50"
                    >
                      {app.active ? "Pause" : "Connect"}
                    </button>
                  </div>
                ))}
              </div>
            </div>

            <button
              type="button"
              onClick={() => onNavigate("projects")}
              className="mt-3 inline-flex w-fit items-center gap-1 text-[11px] font-semibold text-sky-300 hover:text-sky-200"
            >
              <span>Manage My Websites &amp; Apps</span>
              <ArrowRight className="h-3 w-3" />
            </button>
          </div>
        </div>
      </section>

      {/* Top Virtual GPU Pool Hero + Strict Mode Card */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        {/* Virtual GPU Pool Gauge */}
        <section className="glass-panel rounded-2xl p-5 xl:col-span-2">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-400">
                <Gauge className="h-4 w-4" />
                <span>{isSimple ? "Free GPU Capacity" : "Virtual GPU Pool Telemetry"}</span>
              </div>
              <h2 className="mt-1 text-xl font-bold text-white">
                {isSimple ? "Home & Live Status" : "Cluster Command Overview"}
              </h2>
              <p className="mt-0.5 text-xs text-slate-400">
                {isSimple
                  ? "Combined view of your ready free-tier GPU accounts. Each job runs on the fastest available account at $0 cost."
                  : "Aggregated across healthy, enabled free-tier compute providers (isolated execution — no cross-cloud VRAM fusion)."}
              </p>
            </div>
            <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2">
              <DollarSign className="h-4 w-4 text-emerald-300" />
              <div>
                <div className="text-[10px] font-semibold uppercase tracking-wider text-emerald-300/80">
                  Real Cash Spent
                </div>
                <div className="text-base font-extrabold text-emerald-200 tabular-mono">
                  $0.00
                </div>
              </div>
            </div>
          </div>

          <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
              <div className="text-[11px] font-medium text-slate-400">
                {isSimple ? "Ready GPU Memory" : "Healthy Active Pool VRAM"}
              </div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span className="text-2xl font-extrabold text-emerald-300 tabular-mono">
                  {totalActiveVramGb.toFixed(0)}
                </span>
                <span className="text-xs font-semibold text-slate-400 tabular-mono">GB</span>
              </div>
              <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-300 transition-all duration-500"
                  style={{ width: `${vramGaugePct}%` }}
                />
              </div>
              <div className="mt-1.5 text-[10px] text-slate-400 tabular-mono">
                {vramGaugePct}% of {maxReferenceVram.toFixed(0)} GB catalog capacity online
              </div>
            </div>

            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
              <div className="text-[11px] font-medium text-slate-400">
                {isSimple ? "Ready GPU Accounts" : "Healthy Enabled Providers"}
              </div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span
                  data-testid="capacity-connected-count"
                  className="text-2xl font-extrabold text-white tabular-mono"
                >
                  {connectedPoolCount}
                </span>
                <span className="text-xs text-slate-400 tabular-mono">
                  / {totalComputeCatalogCount} {isSimple ? "available" : "catalog"}
                </span>
              </div>
              <div className="mt-2 flex flex-wrap gap-1">
                {connectedPoolProviders.slice(0, 4).map((p) => (
                  <span
                    key={p.provider_id}
                    className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-200"
                  >
                    {isSimple ? getShortProviderName(p.provider_id, p.display_name) : p.provider_id}
                  </span>
                ))}
                {connectedPoolProviders.length > 4 && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono">
                    +{connectedPoolProviders.length - 4}
                  </span>
                )}
                {connectedPoolProviders.length === 0 && (
                  <span className="text-[10px] text-slate-400">
                    {isSimple ? "No accounts connected yet" : "0 ready"}
                  </span>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
              <div className="text-[11px] font-medium text-slate-400">
                {isSimple ? "Parallel Jobs At Once" : "Parallel Shard Concurrency"}
              </div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span className="text-2xl font-extrabold text-sky-300 tabular-mono">
                  {totalHealthyConcurrency}
                </span>
                <span className="text-xs text-slate-400">
                  {isSimple ? "slots" : "concurrent slots"}
                </span>
              </div>
              <div className="mt-2 text-[11px] text-slate-400">
                {isSimple ? "File Storage:" : "Active Vault:"}{" "}
                <span className="font-semibold text-slate-200">
                  {isSimple
                    ? getStorageBackendLabel(studioSettings?.active_artifact_backend ?? "local_cas")
                    : (studioSettings?.active_artifact_backend ?? "local_cas")}
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* STRICT_NO_CARD_MODE Guardrail Control */}
        <section className="glass-panel flex flex-col justify-between rounded-2xl p-5">
          <div>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                {strictModeOn ? (
                  <Lock className="h-4 w-4 text-emerald-400" />
                ) : (
                  <Unlock className="h-4 w-4 text-amber-400" />
                )}
                <span>{isSimple ? "Card-Free Safety Lock" : "Card-Free Safety Guard"}</span>
              </div>
              <span
                className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tabular-mono ${
                  strictModeOn
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/45 bg-amber-500/15 text-amber-200"
                }`}
              >
                {strictModeOn ? "ON" : "UNLOCKED"}
              </span>
            </div>

            <h3 className="mt-2 text-base font-bold text-white tabular-mono">
              {isSimple
                ? strictModeOn
                  ? "No-Card Free Mode (ON — $0 Safe)"
                  : "No-Card Free Mode (OFF)"
                : "STRICT_NO_CARD_MODE"}
            </h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
              {strictModeOn
                ? isSimple
                  ? "Keeps all card-required accounts (Modal & Cloudflare R2) completely locked so you can never accidentally get charged."
                  : "All Bucket 2 (CARD_VERIFIED) providers—Modal Starter and Cloudflare R2—are hard-blocked at the policy engine. Only 100% zero-card providers may route."
                : "Bucket 2 providers may be individually enabled in Provider Radar once you confirm their official Portal $0 Spend Limit."}
            </p>
          </div>

          <div className="mt-4 space-y-2">
            {strictError && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {strictError}
              </div>
            )}
            <button
              type="button"
              data-testid="strict-no-card-toggle"
              disabled={updatingStrict}
              onClick={handleToggleStrictMode}
              className={`flex w-full items-center justify-center gap-2 rounded-xl border px-4 py-2.5 text-xs font-bold transition disabled:opacity-50 ${
                strictModeOn
                  ? "border-amber-500/45 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                  : "border-emerald-500/45 bg-emerald-500/20 text-emerald-100 hover:bg-emerald-500/30"
              }`}
            >
              <ShieldCheck className="h-4 w-4" />
              <span>
                {updatingStrict
                  ? "Saving..."
                  : strictModeOn
                    ? isSimple
                      ? "Unlock Card-Verified Free Tiers…"
                      : "Turn OFF Strict No-Card Mode (Requires Confirm)"
                    : isSimple
                      ? "Turn ON No-Card Free Mode ($0 Safe)"
                      : "Re-Engage STRICT_NO_CARD_MODE"}
              </span>
            </button>
          </div>
        </section>
      </div>

      {/* Honest Speed Architecture Cards */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="glass-panel rounded-2xl p-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Zap className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-bold text-white">
                {isSimple ? "Fastest Single Job" : "Single-Job Latency Routing"}
              </h3>
            </div>
            <span className="rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
              {isSimple ? "1 JOB → 1 GPU" : "SINGLE_FASTEST"}
            </span>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-slate-300">
            Routes one inference or synthesis request to the single lowest-latency eligible worker
            (e.g., Workers AI, Groq Free, Modal T4/L4/A100). A single job executes strictly within{" "}
            <strong className="text-white">that one worker&apos;s VRAM</strong> — we never claim
            impossible cross-cloud VRAM fusion.
          </p>
        </div>

        <div className="glass-panel rounded-2xl p-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Layers className="h-4 w-4 text-sky-400" />
              <h3 className="text-sm font-bold text-white">
                {isSimple ? "Parallel Multi-Frame Batch" : "Multi-Job Parallel Fan-Out"}
              </h3>
            </div>
            <span className="rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 tabular-mono">
              {isSimple ? "MANY JOBS AT ONCE" : "PARALLEL_FANOUT"}
            </span>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-slate-300">
            Splits independent work units (such as Blender 5.3.0 animation frames or batch TTS
            segments) across concurrent healthy workers simultaneously via{" "}
            <span className="font-semibold text-sky-200 tabular-mono">/v1/fanout</span> with
            per-shard SHA-256 verification and automatic confirmation previews above 10 shards.
          </p>
        </div>
      </div>

      {/* Bucket 1 vs Bucket 2 Quota Summary Cards */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {[
          {
            title: isSimple
              ? "Zero-Card Free Accounts (Active)"
              : "Bucket 1 — ZERO_CARD Providers",
            subtitle: "100% no credit card required · active by default",
            items: bucket1,
            accent: "text-emerald-300",
          },
          {
            title: isSimple
              ? "Card-Verified Free Tiers (Locked by Default)"
              : "Bucket 2 — CARD_VERIFIED Providers",
            subtitle: isSimple
              ? "Protected by No-Card Free Mode & your $0 Spend Limit check"
              : "Double-gated by STRICT_NO_CARD_MODE + Portal $0 Limit Confirmation",
            items: bucket2,
            accent: "text-amber-300",
          },
        ].map((group) => (
          <section key={group.title} className="glass-panel rounded-2xl p-5">
            <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
              <div>
                <h3 className={`text-sm font-bold ${group.accent}`}>{group.title}</h3>
                <p className="text-[11px] text-slate-400">{group.subtitle}</p>
              </div>
              <button
                type="button"
                onClick={() => onNavigate("providers")}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900/80 px-2.5 py-1 text-[11px] font-semibold text-slate-200 transition hover:border-emerald-500/40 hover:text-emerald-200"
              >
                <span>Manage</span>
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>

            <div className="mt-3.5 space-y-3">
              {group.items.map((provider) => (
                <div
                  key={provider.provider_id}
                  className="rounded-xl border border-slate-800/80 bg-slate-950/60 p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Cpu className="h-3.5 w-3.5 text-slate-400" />
                      <span className="text-xs font-bold text-slate-100">
                        {provider.display_name}
                      </span>
                      {!isSimple && (
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono">
                          {provider.lane}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {(() => {
                        const liveInfo = liveByProviderId.get(provider.provider_id);
                        const needsKeyInSimple =
                          isSimple &&
                          liveInfo !== undefined &&
                          !liveInfo.credentials_configured &&
                          !provider.locked_reason;
                        if (needsKeyInSimple) {
                          return (
                            <span
                              data-testid={`overview-needs-key-${provider.provider_id}`}
                              className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-semibold text-slate-300"
                            >
                              Needs Key
                            </span>
                          );
                        }
                        return (
                          <>
                            {!isSimple && (
                              <span
                                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold tabular-mono ${getBreakerBadgeClasses(
                                  provider.breaker.state
                                )}`}
                              >
                                {provider.breaker.state}
                              </span>
                            )}
                            {isSimple && (
                              <span
                                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                                  provider.settings.enabled && provider.breaker.state === "HEALTHY"
                                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-200"
                                    : getBreakerBadgeClasses(provider.breaker.state)
                                }`}
                              >
                                {provider.settings.enabled && provider.breaker.state === "HEALTHY"
                                  ? "Ready"
                                  : provider.breaker.state}
                              </span>
                            )}
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold tabular-mono ${
                                provider.settings.enabled
                                  ? "bg-emerald-500/15 text-emerald-300"
                                  : "bg-slate-800 text-slate-400"
                              }`}
                            >
                              {provider.settings.enabled ? "ON" : "OFF"}
                            </span>
                          </>
                        );
                      })()}
                    </div>
                  </div>

                  {provider.quotas.length === 0 ? (
                    <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-400">
                      <span>No metered cloud quota (unlimited local fallback)</span>
                      <ProvenanceBadge
                        badge={provider.data_source_badge}
                        uiMode={uiMode}
                        compact
                      />
                    </div>
                  ) : (
                    <div className="mt-2.5 space-y-2.5">
                      {provider.quotas.map((q) => {
                        const pct = Math.min(100, Math.max(0, q.utilization_pct));
                        return (
                          <div key={q.quota_id} className="space-y-1">
                            <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px]">
                              <span className="font-medium text-slate-300 tabular-mono">
                                {q.quota_id}
                              </span>
                              <ProvenanceBadge
                                badge={q.provenance_badge}
                                verifiedAt={q.operator_verified_at}
                                liveUpdatedAt={q.live_api_updated_at}
                                uiMode={uiMode}
                                compact
                              />
                            </div>
                            <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                              <div
                                className={`h-full rounded-full transition-all duration-500 ${getQuotaBarColor(
                                  q
                                )}`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <div className="flex items-center justify-between text-[10px] text-slate-400 tabular-mono">
                              <span>
                                Used:{" "}
                                <strong className="text-slate-200">
                                  {formatQuotaValue(q.effective_used, q.unit)}
                                </strong>
                              </span>
                              <span>
                                Soft Stop: {formatQuotaValue(q.soft_stop_limit, q.unit)} / Hard:{" "}
                                {formatQuotaValue(q.hard_allowance, q.unit)}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        ))}
      </div>

      {/* Recent Jobs Live Table */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-emerald-400" />
            <h3 className="text-sm font-bold text-white">
              {isSimple ? "Recent Activity" : "Recent Gateway Jobs"}
            </h3>
            <span className="rounded-md bg-slate-900 px-2 py-0.5 text-[10px] text-slate-400 tabular-mono">
              {jobs.length} loaded
            </span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("chaos")}
            className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25"
          >
            <span>{isSimple ? "Run a Test Job" : "Open Live Playground"}</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="mt-3 overflow-x-auto">
          {jobs.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
              {isSimple
                ? "No jobs run yet. Click Run a Test Job to verify everything works."
                : "No jobs recorded yet. Launch a job in Live Playground & Chaos or Batch & Lane B."}
            </div>
          ) : (
            <table className="w-full min-w-[740px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                  <th className="py-2 pr-3">Job ID</th>
                  <th className="py-2 pr-3">Project</th>
                  <th className="py-2 pr-3">Task / Mode</th>
                  <th className="py-2 pr-3">Provider</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Failover Chain</th>
                  <th className="py-2 text-right">Created</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {jobs.slice(0, 12).map((job) => (
                  <tr key={job.job_id} className="hover:bg-slate-900/40">
                    <td className="py-2.5 pr-3 font-medium text-slate-200 tabular-mono">
                      {job.job_id}
                    </td>
                    <td className="py-2.5 pr-3 text-slate-300 tabular-mono">{job.project_id}</td>
                    <td className="py-2.5 pr-3">
                      <span className="font-semibold text-slate-200 tabular-mono">
                        {job.task_type}
                      </span>
                      <span className="ml-1.5 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400 tabular-mono">
                        {job.execution_mode}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 font-semibold text-emerald-300 tabular-mono">
                      {job.selected_provider_id ?? "—"}
                    </td>
                    <td className="py-2.5 pr-3">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-mono ${
                          job.status === "COMPLETED"
                            ? "border-emerald-500/35 bg-emerald-500/15 text-emerald-300"
                            : job.status === "POLICY_REJECTED" ||
                                job.status === "BLOCKED_KILL_SWITCH" ||
                                job.status === "FAILED"
                              ? "border-rose-500/45 bg-rose-500/15 text-rose-300"
                              : "border-amber-500/40 bg-amber-500/15 text-amber-200"
                        }`}
                      >
                        {job.status}
                      </span>
                    </td>
                    <td className="py-2.5 pr-3 text-[11px] text-slate-400 tabular-mono">
                      {job.failover_chain.length > 0 ? job.failover_chain.join(" -> ") : "—"}
                    </td>
                    <td className="py-2.5 text-right text-[11px] text-slate-400 tabular-mono">
                      {formatTimestamp(job.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>

      {showStrictModal && (
        <StrictModeModal
          busy={updatingStrict}
          onCancel={() => setShowStrictModal(false)}
          onConfirmDisable={handleConfirmDisableStrict}
        />
      )}
    </div>
  );
}
