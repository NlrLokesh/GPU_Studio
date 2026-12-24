import { useState } from "react";
import {
  ArrowRight,
  Cpu,
  DollarSign,
  Gauge,
  GitBranch,
  Layers,
  Lock,
  ShieldCheck,
  Unlock,
  Zap,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import { ProvenanceBadge } from "../components/ProvenanceBadge";
import { StrictModeModal } from "../components/StrictModeModal";
import type { Job, PageId, Provider, StudioSettings } from "../types/api";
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
  onRefresh: () => Promise<void>;
  onNavigate: (page: PageId) => void;
}

export function OverviewPage({
  studioSettings,
  providers,
  jobs,
  onRefresh,
  onNavigate,
}: OverviewPageProps) {
  const [showStrictModal, setShowStrictModal] = useState(false);
  const [updatingStrict, setUpdatingStrict] = useState(false);
  const [strictError, setStrictError] = useState<string | null>(null);

  const nonWatchlist = providers.filter((p) => p.bucket !== "SUNSET_WATCHLIST");
  const bucket1 = nonWatchlist.filter((p) => p.bucket === "ZERO_CARD");
  const bucket2 = nonWatchlist.filter((p) => p.bucket === "CARD_VERIFIED");

  const healthyEnabled = nonWatchlist.filter(
    (p) => p.settings.enabled && p.breaker.state === "HEALTHY"
  );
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

  return (
    <div className="space-y-6">
      {/* Top Virtual GPU Pool Hero + Strict Mode Card */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        {/* Virtual GPU Pool Gauge */}
        <section className="glass-panel rounded-2xl p-5 xl:col-span-2">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-400">
                <Gauge className="h-4 w-4" />
                <span>Virtual GPU Pool Telemetry</span>
              </div>
              <h2 className="mt-1 text-xl font-bold text-white">
                Cluster Command Overview
              </h2>
              <p className="mt-0.5 text-xs text-slate-400">
                Aggregated across healthy, enabled free-tier compute providers (isolated execution —
                no cross-cloud VRAM fusion).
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
              <div className="text-[11px] font-medium text-slate-400">Healthy Active Pool VRAM</div>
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
              <div className="text-[11px] font-medium text-slate-400">Healthy Enabled Providers</div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span className="text-2xl font-extrabold text-white tabular-mono">
                  {healthyEnabled.length}
                </span>
                <span className="text-xs text-slate-400 tabular-mono">
                  / {nonWatchlist.length} catalog
                </span>
              </div>
              <div className="mt-2 flex flex-wrap gap-1">
                {healthyEnabled.slice(0, 4).map((p) => (
                  <span
                    key={p.provider_id}
                    className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-200 tabular-mono"
                  >
                    {p.provider_id}
                  </span>
                ))}
                {healthyEnabled.length > 4 && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono">
                    +{healthyEnabled.length - 4}
                  </span>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-slate-800/90 bg-slate-950/60 p-3.5">
              <div className="text-[11px] font-medium text-slate-400">Parallel Shard Concurrency</div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span className="text-2xl font-extrabold text-sky-300 tabular-mono">
                  {totalHealthyConcurrency}
                </span>
                <span className="text-xs text-slate-400">concurrent slots</span>
              </div>
              <div className="mt-2 text-[11px] text-slate-400">
                Active Vault:{" "}
                <span className="font-semibold text-slate-200 tabular-mono">
                  {studioSettings?.active_artifact_backend ?? "local_cas"}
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
                <span>Card-Free Safety Guard</span>
              </div>
              <span
                className={`rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tabular-mono ${
                  strictModeOn
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-amber-500/45 bg-amber-500/15 text-amber-200"
                }`}
              >
                {strictModeOn ? "ENGAGED" : "UNLOCKED"}
              </span>
            </div>

            <h3 className="mt-2 text-base font-bold text-white tabular-mono">
              STRICT_NO_CARD_MODE
            </h3>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
              {strictModeOn
                ? "All Bucket 2 (CARD_VERIFIED) providers—Modal Starter and Cloudflare R2—are hard-blocked at the policy engine. Only 100% zero-card providers may route."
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
                  ? "Updating SQLite Policy..."
                  : strictModeOn
                    ? "Turn OFF Strict No-Card Mode (Requires Confirm)"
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
              <h3 className="text-sm font-bold text-white">Single-Job Latency Routing</h3>
            </div>
            <span className="rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
              SINGLE_FASTEST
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
              <h3 className="text-sm font-bold text-white">Multi-Job Parallel Fan-Out</h3>
            </div>
            <span className="rounded-md border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[10px] font-bold text-sky-300 tabular-mono">
              PARALLEL_FANOUT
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
            title: "Bucket 1 — ZERO_CARD Providers",
            subtitle: "100% no credit card required · active by default",
            items: bucket1,
            accent: "text-emerald-300",
          },
          {
            title: "Bucket 2 — CARD_VERIFIED Providers",
            subtitle: "Double-gated by STRICT_NO_CARD_MODE + Portal $0 Limit Confirmation",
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
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono">
                        {provider.lane}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold tabular-mono ${getBreakerBadgeClasses(
                          provider.breaker.state
                        )}`}
                      >
                        {provider.breaker.state}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold tabular-mono ${
                          provider.settings.enabled
                            ? "bg-emerald-500/15 text-emerald-300"
                            : "bg-slate-800 text-slate-400"
                        }`}
                      >
                        {provider.settings.enabled ? "ENABLED" : "OFF"}
                      </span>
                    </div>
                  </div>

                  {provider.quotas.length === 0 ? (
                    <div className="mt-2 flex items-center justify-between gap-2 text-[11px] text-slate-400">
                      <span>No metered cloud quota (unlimited local fallback)</span>
                      <ProvenanceBadge badge={provider.data_source_badge} compact />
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
                                Used: <strong className="text-slate-200">{formatQuotaValue(q.effective_used, q.unit)}</strong>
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
            <h3 className="text-sm font-bold text-white">Recent Gateway Jobs</h3>
            <span className="rounded-md bg-slate-900 px-2 py-0.5 text-[10px] text-slate-400 tabular-mono">
              {jobs.length} loaded
            </span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("chaos")}
            className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/35 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25"
          >
            <span>Open Live Playground</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="mt-3 overflow-x-auto">
          {jobs.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
              No jobs recorded yet. Launch a job in Live Playground & Chaos or Batch & Lane B.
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
