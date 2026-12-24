import { useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  KeyRound,
  Lock,
  Power,
  RotateCcw,
  Scale,
  ShieldBan,
  ShieldCheck,
  Unplug,
  ZapOff,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import { ConnectProviderModal } from "../components/ConnectProviderModal";
import { DisconnectProviderModal } from "../components/DisconnectProviderModal";
import { ProvenanceBadge } from "../components/ProvenanceBadge";
import { RecalibrateModal } from "../components/RecalibrateModal";
import type {
  LiveSummaryResponse,
  Provider,
  QuotaBucket,
  StudioSettings,
  UiMode,
} from "../types/api";
import {
  formatQuotaValue,
  formatTimestamp,
  getBreakerBadgeClasses,
  getQuotaBarColor,
  isTrippedBreakerState,
} from "../utils/format";

interface ProviderRadarPageProps {
  studioSettings: StudioSettings | null;
  providers: Provider[];
  liveSummary: LiveSummaryResponse | null;
  uiMode: UiMode;
  onRefresh: () => Promise<void>;
}

const KEYLESS_PROVIDERS = new Set(["local_cpu", "local_cas", "colab"]);

export function ProviderRadarPage({
  studioSettings,
  providers,
  liveSummary,
  uiMode,
  onRefresh,
}: ProviderRadarPageProps) {
  const isSimple = uiMode === "simple";
  const [recalTarget, setRecalTarget] = useState<{
    provider: Provider;
    quota: QuotaBucket;
  } | null>(null);
  const [connectTarget, setConnectTarget] = useState<Provider | null>(null);
  const [disconnectTarget, setDisconnectTarget] = useState<Provider | null>(null);
  const [credsOverride, setCredsOverride] = useState<Record<string, boolean>>({});
  const [advancedOpenIds, setAdvancedOpenIds] = useState<Record<string, boolean>>({});
  const [busyProviderId, setBusyProviderId] = useState<string | null>(null);
  const [providerErrors, setProviderErrors] = useState<Record<string, string>>({});
  const [watchlistOpen, setWatchlistOpen] = useState<boolean>(false);

  const bucket1 = providers.filter((p) => p.bucket === "ZERO_CARD");
  const bucket2 = providers.filter((p) => p.bucket === "CARD_VERIFIED");
  const watchlist = providers.filter((p) => p.bucket === "SUNSET_WATCHLIST");

  const credsByLive = new Map<string, boolean>();
  for (const item of liveSummary?.connected_gpu_providers ?? []) {
    credsByLive.set(item.provider_id, item.credentials_configured);
  }

  const isCredsConfigured = (providerId: string): boolean => {
    if (providerId in credsOverride) return credsOverride[providerId];
    if (KEYLESS_PROVIDERS.has(providerId)) return true;
    return credsByLive.get(providerId) ?? false;
  };

  const setError = (providerId: string, message: string | null) => {
    setProviderErrors((prev) => {
      const next = { ...prev };
      if (message) {
        next[providerId] = message;
      } else {
        delete next[providerId];
      }
      return next;
    });
  };

  const handleToggleEnabled = async (provider: Provider) => {
    setBusyProviderId(provider.provider_id);
    setError(provider.provider_id, null);
    try {
      await apiClient.updateProviderSettings(provider.provider_id, {
        enabled: !provider.settings.enabled,
      });
      await onRefresh();
    } catch (err) {
      setError(
        provider.provider_id,
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to update provider."
      );
    } finally {
      setBusyProviderId(null);
    }
  };

  const handleTogglePortalConfirmed = async (provider: Provider, checked: boolean) => {
    setBusyProviderId(provider.provider_id);
    setError(provider.provider_id, null);
    try {
      await apiClient.updateProviderSettings(provider.provider_id, {
        portal_spend_limit_confirmed: checked,
      });
      await onRefresh();
    } catch (err) {
      setError(
        provider.provider_id,
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to update portal spend limit confirmation."
      );
    } finally {
      setBusyProviderId(null);
    }
  };

  const handleManualTrip = async (provider: Provider) => {
    setBusyProviderId(provider.provider_id);
    setError(provider.provider_id, null);
    try {
      await apiClient.tripOrResetProvider(provider.provider_id, {
        action: "trip",
        state: "MANUAL_RESET_REQUIRED",
        error_code: "OPERATOR_MANUAL_TRIP",
        error_message: `Founder manually tripped ${provider.display_name} breaker from Provider Radar.`,
        actor: "founder",
      });
      await onRefresh();
    } catch (err) {
      setError(
        provider.provider_id,
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to trip breaker."
      );
    } finally {
      setBusyProviderId(null);
    }
  };

  const handleFounderReset = async (provider: Provider) => {
    setBusyProviderId(provider.provider_id);
    setError(provider.provider_id, null);
    try {
      await apiClient.tripOrResetProvider(provider.provider_id, {
        action: "reset",
        founder_confirmed: true,
        actor: "founder",
      });
      await onRefresh();
    } catch (err) {
      setError(
        provider.provider_id,
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to reset breaker."
      );
    } finally {
      setBusyProviderId(null);
    }
  };

  const renderConnectionPill = (provider: Provider, isBeamLocked: boolean, configured: boolean) => {
    let label = "Connected";
    let cls = "border-emerald-500/40 bg-emerald-500/15 text-emerald-200";
    if (isBeamLocked) {
      label = "Locked (Paid Plan)";
      cls = "border-rose-500/45 bg-rose-500/15 text-rose-200";
    } else if (
      provider.breaker.state === "SOFT_CAP_LOCKED" ||
      provider.breaker.state === "EXHAUSTED_STOPPED"
    ) {
      label = "Stopped at Free Limit";
      cls = "border-amber-500/45 bg-amber-500/15 text-amber-200";
    } else if (!configured) {
      label = "Not Connected";
      cls = "border-slate-700 bg-slate-900 text-slate-400";
    } else if (!provider.settings.enabled) {
      label = "Paused";
      cls = "border-amber-500/35 bg-amber-500/10 text-amber-200";
    }
    return (
      <span
        data-testid={`provider-conn-status-${provider.provider_id}`}
        className={`rounded-full border px-2.5 py-0.5 text-[10px] font-bold ${cls}`}
      >
        {label}
      </span>
    );
  };

  const renderProviderCard = (provider: Provider) => {
    const isBeamLocked =
      provider.provider_id === "beam" ||
      provider.locked_reason === "PAID_GATED_DISABLED" ||
      provider.breaker.last_error_code === "PAID_GATED_DISABLED";
    const isBusy = busyProviderId === provider.provider_id;
    const tripped = isTrippedBreakerState(provider.breaker.state);
    const configured = isCredsConfigured(provider.provider_id);
    const showDisconnect = !isBeamLocked && provider.provider_id !== "local_cpu";
    const errorMsg = providerErrors[provider.provider_id];
    const showAdvanced = !isSimple || Boolean(advancedOpenIds[provider.provider_id]);

    return (
      <article
        key={provider.provider_id}
        data-testid={`provider-card-${provider.provider_id}`}
        className={`glass-panel flex flex-col justify-between rounded-2xl p-4 ${
          isBeamLocked
            ? "border-rose-500/45 bg-rose-950/15"
            : tripped
              ? "border-amber-500/45"
              : ""
        }`}
      >
        <div>
          {/* Header Row */}
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex flex-wrap items-center gap-1.5">
                <h3 className="text-sm font-bold text-white">{provider.display_name}</h3>
                {provider.portal_url && (
                  <a
                    href={provider.portal_url}
                    target="_blank"
                    rel="noreferrer"
                    title={`Open ${provider.portal_url}`}
                    className="text-slate-400 transition hover:text-sky-300"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                )}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] tabular-mono">
                <span
                  className={`rounded border px-1.5 py-0.5 font-semibold ${
                    provider.bucket === "ZERO_CARD"
                      ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                      : "border-amber-500/40 bg-amber-500/10 text-amber-200"
                  }`}
                >
                  {isSimple
                    ? provider.bucket === "ZERO_CARD"
                      ? "Zero Card Needed"
                      : "Card-Verified Tier"
                    : provider.bucket}
                </span>
                {!isSimple && (
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                    {provider.lane}
                  </span>
                )}
                {provider.max_vram_gb > 0 && (
                  <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-sky-200">
                    {provider.max_vram_gb} GB VRAM
                  </span>
                )}
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    provider.supports_commercial
                      ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-200"
                      : "border-rose-500/35 bg-rose-500/10 text-rose-200"
                  }`}
                >
                  {isSimple
                    ? provider.supports_commercial
                      ? "Business OK"
                      : "Personal Only"
                    : provider.supports_commercial
                      ? "COMMERCIAL OK"
                      : "NON-COMMERCIAL ONLY"}
                </span>
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    provider.allows_private_data
                      ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-200"
                      : "border-amber-500/35 bg-amber-500/10 text-amber-200"
                  }`}
                >
                  {isSimple
                    ? provider.allows_private_data
                      ? "Private OK"
                      : "Public Only"
                    : provider.allows_private_data
                      ? "PRIVATE OK"
                      : "PUBLIC DATA ONLY"}
                </span>
              </div>
            </div>

            <div className="flex flex-col items-end gap-1">
              {renderConnectionPill(provider, isBeamLocked, configured)}
              {!isSimple && (
                <span
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-mono ${getBreakerBadgeClasses(
                    provider.breaker.state
                  )}`}
                >
                  {provider.breaker.state}
                </span>
              )}
            </div>
          </div>

          {/* Beam Permanent Lock Banner */}
          {isBeamLocked && (
            <div className="mt-3 rounded-xl border border-rose-500/50 bg-rose-500/15 p-3 text-xs text-rose-100">
              <div className="flex items-center gap-1.5 font-bold uppercase tracking-wider text-rose-300 tabular-mono">
                <Lock className="h-3.5 w-3.5" />
                <span>PAID_GATED_DISABLED — QUARANTINED</span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-rose-200/90">
                Beam Cloud requires a $20/mo Developer baseline unless verified otherwise. Controls
                are permanently locked at both UI and FastAPI policy layers to guarantee $0.00 spend.
              </p>
            </div>
          )}

          {/* Last Breaker Error Detail */}
          {!isBeamLocked && provider.breaker.last_error_message && (
            <div className="mt-3 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
              <span className="font-bold tabular-mono">
                [{provider.breaker.last_error_code ?? "FAULT"}]
              </span>{" "}
              {provider.breaker.last_error_message}
            </div>
          )}

          {/* Quotas & Mandatory Provenance Badges */}
          <div className="mt-3.5 space-y-3">
            {provider.quotas.length === 0 ? (
              <div className="flex items-center justify-between rounded-xl border border-slate-800/80 bg-slate-950/60 px-3 py-2.5 text-[11px] text-slate-400">
                <span>Local / Unmetered Fallback Capacity</span>
                <ProvenanceBadge badge={provider.data_source_badge} uiMode={uiMode} />
              </div>
            ) : (
              provider.quotas.map((quota) => {
                const pct = Math.min(100, Math.max(0, quota.utilization_pct));
                return (
                  <div
                    key={quota.quota_id}
                    className="rounded-xl border border-slate-800/80 bg-slate-950/60 p-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-bold text-slate-100 tabular-mono">
                          {quota.quota_id}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400 tabular-mono">
                          {quota.reset_cadence}
                        </span>
                      </div>
                      <ProvenanceBadge
                        badge={quota.provenance_badge}
                        verifiedAt={quota.operator_verified_at}
                        liveUpdatedAt={quota.live_api_updated_at}
                        uiMode={uiMode}
                      />
                    </div>

                    <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-800">
                      <div
                        className={`h-full rounded-full transition-all duration-500 ${getQuotaBarColor(
                          quota
                        )}`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] tabular-mono">
                      <span className="text-slate-200">
                        {formatQuotaValue(quota.effective_used, quota.unit)}{" "}
                        <span className="text-slate-500">/</span>{" "}
                        <span className="text-amber-300">
                          {formatQuotaValue(quota.soft_stop_limit, quota.unit)} soft
                        </span>{" "}
                        <span className="text-slate-500">/</span>{" "}
                        <span className="text-slate-400">
                          {formatQuotaValue(quota.hard_allowance, quota.unit)} hard
                        </span>
                      </span>

                      <button
                        type="button"
                        disabled={isBeamLocked}
                        onClick={() => setRecalTarget({ provider, quota })}
                        className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/10 px-2 py-1 text-[10px] font-semibold text-emerald-200 transition hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Scale className="h-3 w-3" />
                        <span>Recalibrate</span>
                      </button>
                    </div>

                    {quota.operator_verified_at && (
                      <div className="mt-1 text-[10px] text-emerald-300/80 tabular-mono">
                        Portal verified at {formatTimestamp(quota.operator_verified_at)}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Footer Controls */}
        <div className="mt-4 space-y-2.5 border-t border-slate-800/80 pt-3">
          {/* Primary 1-Click Connect / Disconnect buttons */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-testid={`connect-provider-btn-${provider.provider_id}`}
              disabled={isBeamLocked}
              onClick={() => setConnectTarget(provider)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-400/50 bg-emerald-500/20 px-3 py-1.5 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span>{configured && provider.provider_id !== "local_cpu" ? "Update Key / Test" : "Connect Account"}</span>
            </button>

            {showDisconnect && (
              <button
                type="button"
                data-testid={`disconnect-provider-btn-${provider.provider_id}`}
                onClick={() => setDisconnectTarget(provider)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/20"
              >
                <Unplug className="h-3.5 w-3.5" />
                <span>Disconnect</span>
              </button>
            )}
          </div>

          {provider.bucket === "CARD_VERIFIED" && (
            <label
              className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 text-[11px] ${
                isBeamLocked
                  ? "border-slate-800 bg-slate-900/40 text-slate-500"
                  : "border-amber-500/30 bg-amber-500/5 text-amber-100"
              }`}
            >
              <input
                type="checkbox"
                disabled={isBeamLocked || isBusy}
                checked={provider.settings.portal_spend_limit_confirmed}
                onChange={(e) => handleTogglePortalConfirmed(provider, e.target.checked)}
                className="mt-0.5 rounded border-amber-400 bg-slate-900 accent-amber-500 disabled:opacity-40"
              />
              <span>
                Portal <strong className="tabular-mono">$0 / Free-Tier Spend Limit</strong>{" "}
                confirmed in provider dashboard
              </span>
            </label>
          )}

          {errorMsg && (
            <div
              data-testid={`provider-error-${provider.provider_id}`}
              className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-[11px] text-rose-200"
            >
              {errorMsg}
            </div>
          )}

          {/* Collapsible Advanced Controls in Simple View, always shown in Engineer View */}
          {isSimple && (
            <button
              type="button"
              onClick={() =>
                setAdvancedOpenIds((prev) => ({
                  ...prev,
                  [provider.provider_id]: !prev[provider.provider_id],
                }))
              }
              className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-400 hover:text-slate-200"
            >
              {showAdvanced ? (
                <ChevronDown className="h-3.5 w-3.5" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" />
              )}
              <span>Advanced Controls</span>
            </button>
          )}

          {showAdvanced && (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <button
                type="button"
                disabled={isBeamLocked || isBusy}
                onClick={() => handleToggleEnabled(provider)}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-45 ${
                  provider.settings.enabled
                    ? "border-emerald-500/45 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                    : "border-slate-700 bg-slate-900 text-slate-200 hover:border-emerald-500/40"
                }`}
              >
                <Power className="h-3.5 w-3.5" />
                <span>
                  {provider.settings.enabled ? "Enabled (Click to Disable)" : "Enable Provider"}
                </span>
              </button>

              <div className="flex items-center gap-1.5">
                {!isBeamLocked && !tripped && (
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => handleManualTrip(provider)}
                    className="inline-flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1.5 text-[11px] font-semibold text-rose-200 transition hover:bg-rose-500/20 disabled:opacity-45"
                  >
                    <ZapOff className="h-3.5 w-3.5" />
                    <span>Trip Breaker</span>
                  </button>
                )}

                {!isBeamLocked && tripped && (
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => handleFounderReset(provider)}
                    className="inline-flex items-center gap-1 rounded-lg border border-emerald-400/50 bg-emerald-500/20 px-2.5 py-1.5 text-[11px] font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-45"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>Founder-Confirmed Reset</span>
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </article>
    );
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">
            {isSimple ? "Free GPU Accounts" : "Provider Radar & Hard Limits"}
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            {isSimple
              ? "Connect free accounts in 1 click without editing .env files. Keys are saved securely in Windows Credential Manager."
              : "Every meter carries an anti-hallucination provenance badge. Recalibrate directly from official portals or trip/reset circuit breakers in real time."}
          </p>
        </div>
        {studioSettings?.strict_no_card_mode && (
          <div className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-200">
            <ShieldCheck className="h-4 w-4 text-emerald-400" />
            <span>
              {isSimple
                ? "No-Card Free Mode (ON — $0 Safe)"
                : "STRICT_NO_CARD_MODE is ON — Bucket 2 activations blocked by backend"}
            </span>
          </div>
        )}
      </div>

      {/* Bucket 1 */}
      <section className="space-y-3">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
          <h3 className="text-sm font-bold uppercase tracking-wider text-emerald-300">
            {isSimple
              ? `Zero-Card Free Accounts (${bucket1.length})`
              : `Bucket 1 — ZERO_CARD (${bucket1.length} providers)`}
          </h3>
        </div>
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {bucket1.map(renderProviderCard)}
        </div>
      </section>

      {/* Bucket 2 */}
      <section className="space-y-3">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-amber-400" />
          <h3 className="text-sm font-bold uppercase tracking-wider text-amber-300">
            {isSimple
              ? `Card-Verified Free Tiers (${bucket2.length})`
              : `Bucket 2 — CARD_VERIFIED (${bucket2.length} providers)`}
          </h3>
        </div>
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {bucket2.map(renderProviderCard)}
        </div>
      </section>

      {/* Collapsible Sunset Watchlist */}
      <section className="glass-panel rounded-2xl p-4">
        <button
          type="button"
          onClick={() => setWatchlistOpen((prev) => !prev)}
          className="flex w-full items-center justify-between text-left"
        >
          <div className="flex items-center gap-2">
            {watchlistOpen ? (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronRight className="h-4 w-4 text-slate-400" />
            )}
            <ShieldBan className="h-4 w-4 text-rose-400" />
            <span className="text-sm font-bold text-slate-200">
              Sunset Watchlist ({watchlist.length} — Display Only, Never Routed)
            </span>
          </div>
          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-[10px] font-semibold text-slate-400 tabular-mono">
            SUNSET_WATCHLIST
          </span>
        </button>

        {watchlistOpen && (
          <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
            {watchlist.map((item) => (
              <div
                key={item.provider_id}
                className="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 opacity-80"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-slate-200">{item.display_name}</span>
                  <AlertTriangle className="h-3.5 w-3.5 text-rose-400" />
                </div>
                <p className="mt-1.5 text-[11px] text-slate-400">
                  {item.breaker.last_error_message ?? "Discontinued / closed to free signups."}
                </p>
                <div className="mt-2.5 flex items-center justify-between text-[10px] tabular-mono text-rose-300">
                  <span>ROUTING: HARD-BLOCKED</span>
                  <span>{item.breaker.state}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {recalTarget && (
        <RecalibrateModal
          provider={recalTarget.provider}
          quota={recalTarget.quota}
          onClose={() => setRecalTarget(null)}
          onSuccess={onRefresh}
        />
      )}

      {connectTarget && (
        <ConnectProviderModal
          provider={connectTarget}
          onClose={() => setConnectTarget(null)}
          onSuccess={async (res) => {
            setCredsOverride((prev) => ({
              ...prev,
              [res.provider.provider_id]: res.connection.credentials_configured,
            }));
            await onRefresh();
          }}
        />
      )}

      {disconnectTarget && (
        <DisconnectProviderModal
          provider={disconnectTarget}
          onClose={() => setDisconnectTarget(null)}
          onSuccess={async (res) => {
            setCredsOverride((prev) => ({
              ...prev,
              [res.provider.provider_id]: res.connection.credentials_configured,
            }));
            await onRefresh();
          }}
        />
      )}
    </div>
  );
}
