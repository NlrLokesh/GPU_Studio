import { useState } from "react";
import {
  Database,
  HardDrive,
  Pin,
  Search,
  Trash2,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import { ProvenanceBadge } from "../components/ProvenanceBadge";
import type {
  ArtifactBackend,
  Provider,
  QuotaBucket,
  StudioSettings,
  UiMode,
  VaultObject,
  VaultPruneResponse,
} from "../types/api";
import {
  formatBytes,
  formatQuotaValue,
  formatTimestamp,
  getQuotaBarColor,
} from "../utils/format";

interface ArtifactVaultPageProps {
  studioSettings: StudioSettings | null;
  providers: Provider[];
  vaultObjects: VaultObject[];
  uiMode?: UiMode;
  onRefresh: () => Promise<void>;
}

const BACKEND_OPTIONS: Array<{
  id: ArtifactBackend;
  label: string;
  bucketLabel: string;
  desc: string;
}> = [
  {
    id: "local_cas",
    label: "Local Content-Addressable Store",
    bucketLabel: "Bucket 1 · ZERO_CARD",
    desc: "SHA-256 verified local disk vault with HMAC signed URLs. Active default.",
  },
  {
    id: "b2_private",
    label: "Backblaze B2 Free Tier (Private)",
    bucketLabel: "Bucket 1 · ZERO_CARD",
    desc: "Zero-card 10 GiB storage (8.5 GiB soft cap) & 30 GiB/mo egress (20 GiB soft cap).",
  },
  {
    id: "cloudflare_r2",
    label: "Cloudflare R2 Free Tier Vault",
    bucketLabel: "Bucket 2 · CARD_VERIFIED",
    desc: "10 GiB storage (8.5 GiB cap), 800k/1M Class A, 8M/10M Class B ops. Private signed URLs only.",
  },
];

export function ArtifactVaultPage({
  studioSettings,
  providers,
  vaultObjects,
  uiMode = "engineer",
  onRefresh,
}: ArtifactVaultPageProps) {
  const isSimple = uiMode === "simple";
  const [savingBackend, setSavingBackend] = useState<boolean>(false);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [filterMode, setFilterMode] = useState<"all" | "pinned" | "ttl">("all");
  const [pruning, setPruning] = useState<boolean>(false);
  const [pruneResult, setPruneResult] = useState<VaultPruneResponse | null>(null);
  const [pruneError, setPruneError] = useState<string | null>(null);

  const activeBackend: ArtifactBackend =
    studioSettings?.active_artifact_backend ?? "local_cas";

  const b2Provider = providers.find((p) => p.provider_id === "b2_private");
  const r2Provider = providers.find((p) => p.provider_id === "cloudflare_r2");

  const b2StorageQuota = b2Provider?.quotas.find((q) => q.quota_id === "b2_storage_gb");
  const b2EgressQuota = b2Provider?.quotas.find((q) => q.quota_id === "b2_egress_gb");
  const r2StorageQuota = r2Provider?.quotas.find((q) => q.quota_id === "r2_storage_gb");
  const r2ClassAQuota = r2Provider?.quotas.find((q) => q.quota_id === "r2_class_a_ops");
  const r2ClassBQuota = r2Provider?.quotas.find((q) => q.quota_id === "r2_class_b_ops");

  const handleSelectBackend = async (backend: ArtifactBackend) => {
    setSavingBackend(true);
    setBackendError(null);
    try {
      await apiClient.updateStudioSettings({
        active_artifact_backend: backend,
        actor: "founder",
      });
      await onRefresh();
    } catch (err) {
      setBackendError(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to switch active artifact backend."
      );
    } finally {
      setSavingBackend(false);
    }
  };

  const handlePrune = async (dryRun: boolean) => {
    setPruning(true);
    setPruneError(null);
    try {
      const res = await apiClient.pruneVault({
        dry_run: dryRun,
        actor: "founder",
      });
      setPruneResult(res);
      if (!dryRun) {
        await onRefresh();
      }
    } catch (err) {
      setPruneError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Vault prune failed."
      );
    } finally {
      setPruning(false);
    }
  };

  const renderQuotaMeter = (title: string, quota: QuotaBucket | undefined, fallbackCap: string) => {
    const pct = quota ? Math.min(100, Math.max(0, quota.utilization_pct)) : 0;
    return (
      <div className="rounded-xl border border-slate-800/80 bg-slate-950/65 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-bold text-slate-100">{title}</span>
          <ProvenanceBadge
            badge={quota?.provenance_badge ?? "LOCAL_ESTIMATE"}
            verifiedAt={quota?.operator_verified_at}
            liveUpdatedAt={quota?.live_api_updated_at}
            uiMode={uiMode}
            compact
          />
        </div>
        <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`h-full rounded-full transition-all duration-500 ${
              quota ? getQuotaBarColor(quota) : "bg-emerald-400"
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
        <div className="mt-2 flex items-center justify-between text-[11px] tabular-mono">
          <span className="text-slate-200">
            Used:{" "}
            <strong>{quota ? formatQuotaValue(quota.effective_used, quota.unit) : "0"}</strong>
          </span>
          <span className="text-slate-400">
            {quota
              ? `Soft ${formatQuotaValue(quota.soft_stop_limit, quota.unit)} / Hard ${formatQuotaValue(
                  quota.hard_allowance,
                  quota.unit
                )}`
              : fallbackCap}
          </span>
        </div>
      </div>
    );
  };

  const filteredObjects = vaultObjects.filter((obj) => {
    if (filterMode === "pinned") return obj.pinned;
    if (filterMode === "ttl") return !obj.pinned;
    return true;
  });

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white">
          {isSimple ? "File Storage" : "Shared Artifact Vault & Free-Tier Caps"}
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          {isSimple
            ? "Where your saved models and rendered outputs live, with automatic free-tier safety caps and 1-click cleanup."
            : (
              <>
                SHA-256 content-addressable storage with zero public <code className="tabular-mono">*.r2.dev</code>{" "}
                exposure and hard free-tier soft-stop caps.
              </>
            )}
        </p>
      </div>

      {/* Active ArtifactStore Backend Selector */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex items-center gap-2 border-b border-slate-800/80 pb-3">
          <Database className="h-4 w-4 text-emerald-400" />
          <h3 className="text-sm font-bold text-white">Active ArtifactStore Backend</h3>
        </div>

        {backendError && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {backendError}
          </div>
        )}

        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
          {BACKEND_OPTIONS.map((option) => {
            const active = activeBackend === option.id;
            return (
              <button
                key={option.id}
                type="button"
                disabled={savingBackend}
                onClick={() => handleSelectBackend(option.id)}
                className={`rounded-xl border p-4 text-left transition disabled:opacity-50 ${
                  active
                    ? "border-emerald-500/60 bg-emerald-500/12 shadow-[0_0_24px_rgba(16,185,129,0.14)]"
                    : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-white">{option.label}</span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold tabular-mono ${
                      active
                        ? "bg-emerald-500/25 text-emerald-200"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {active ? "ACTIVE" : "SELECT"}
                  </span>
                </div>
                <div className="mt-1 text-[10px] font-semibold text-amber-300 tabular-mono">
                  {option.bucketLabel} · {option.id}
                </div>
                <p className="mt-2 text-[11px] leading-relaxed text-slate-400">{option.desc}</p>
              </button>
            );
          })}
        </div>
      </section>

      {/* B2 Private & Cloudflare R2 Hard Cap Gauges */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="glass-panel space-y-3 rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-emerald-300">
              Backblaze B2 Private Caps (Zero-Card)
            </h3>
            <span className="text-[10px] text-slate-400 tabular-mono">b2_private</span>
          </div>
          {renderQuotaMeter("B2 Storage Cap (8.5 GiB / 10 GiB)", b2StorageQuota, "8.5 / 10 GiB")}
          {renderQuotaMeter("B2 Monthly Egress (20 GiB / 30 GiB)", b2EgressQuota, "20 / 30 GiB")}
        </section>

        <section className="glass-panel space-y-3 rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-amber-300">
              Cloudflare R2 Free-Tier Caps (Bucket 2)
            </h3>
            <span className="text-[10px] text-slate-400 tabular-mono">cloudflare_r2</span>
          </div>
          {renderQuotaMeter("R2 Storage Cap (8.5 GiB / 10 GiB)", r2StorageQuota, "8.5 / 10 GiB")}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {renderQuotaMeter("R2 Class A Ops (800k / 1M)", r2ClassAQuota, "800k / 1M ops")}
            {renderQuotaMeter("R2 Class B Ops (8M / 10M)", r2ClassBQuota, "8M / 10M ops")}
          </div>
        </section>
      </div>

      {/* Vault Objects Table + Prune Actions */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
          <div className="flex items-center gap-2">
            <HardDrive className="h-4 w-4 text-emerald-400" />
            <div>
              <h3 className="text-sm font-bold text-white">
                Tracked Vault Objects ({filteredObjects.length})
              </h3>
              <p className="text-[11px] text-slate-400">
                Pinned models are protected from TTL eviction; expired outputs can be safely pruned.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
              {(
                [
                  { id: "all", label: "All" },
                  { id: "pinned", label: "Pinned Models" },
                  { id: "ttl", label: "TTL Outputs" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFilterMode(tab.id)}
                  className={`rounded-md px-2.5 py-1 font-semibold transition ${
                    filterMode === tab.id
                      ? "bg-emerald-500/20 text-emerald-200"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              disabled={pruning}
              onClick={() => handlePrune(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/25 disabled:opacity-50"
            >
              <Search className="h-3.5 w-3.5" />
              <span>Dry-Run Prune</span>
            </button>

            <button
              type="button"
              disabled={pruning}
              onClick={() => handlePrune(false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-1.5 text-xs font-bold text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Prune Expired Outputs</span>
            </button>
          </div>
        </div>

        {pruneError && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {pruneError}
          </div>
        )}

        {pruneResult && (
          <div
            data-testid="vault-prune-result"
            className="mt-3 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200 tabular-mono"
          >
            <strong>{pruneResult.dry_run ? "DRY-RUN PREVIEW" : "PRUNE COMPLETED"}:</strong>{" "}
            {pruneResult.pruned_count} expired object(s) · Reclaimed{" "}
            {formatBytes(pruneResult.reclaimed_bytes)}
            {pruneResult.pruned_keys.length > 0 && (
              <span className="ml-2 text-emerald-300/80">
                ({pruneResult.pruned_keys.slice(0, 3).join(", ")}
                {pruneResult.pruned_keys.length > 3 ? "…" : ""})
              </span>
            )}
          </div>
        )}

        <div className="mt-3 overflow-x-auto">
          {filteredObjects.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
              No vault objects match the current filter.
            </div>
          ) : (
            <table className="w-full min-w-[720px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                  <th className="py-2 pr-3">Object Key</th>
                  <th className="py-2 pr-3">Backend</th>
                  <th className="py-2 pr-3">Size</th>
                  <th className="py-2 pr-3">SHA-256</th>
                  <th className="py-2 pr-3">Retention</th>
                  <th className="py-2 text-right">Expires At</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 tabular-mono">
                {filteredObjects.map((obj) => (
                  <tr key={`${obj.storage_backend}-${obj.object_key}`} className="hover:bg-slate-900/40">
                    <td className="py-2.5 pr-3 font-medium text-slate-100">{obj.object_key}</td>
                    <td className="py-2.5 pr-3 text-emerald-300">{obj.storage_backend}</td>
                    <td className="py-2.5 pr-3 text-slate-300">{formatBytes(obj.size_bytes)}</td>
                    <td className="py-2.5 pr-3 text-sky-300">{obj.sha256.slice(0, 16)}…</td>
                    <td className="py-2.5 pr-3">
                      {obj.pinned ? (
                        <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300">
                          <Pin className="h-2.5 w-2.5" />
                          PINNED
                        </span>
                      ) : (
                        <span className="rounded-full border border-amber-500/35 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-200">
                          TTL OUTPUT
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 text-right text-[11px] text-slate-400">
                      {obj.expires_at ? formatTimestamp(obj.expires_at) : "Never"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </div>
  );
}
