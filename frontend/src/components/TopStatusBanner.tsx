import { AlertOctagon, ShieldAlert, Unlock, ArrowRight } from "lucide-react";
import type { PageId, Provider, StudioSettings, UiMode } from "../types/api";
import { isTrippedBreakerState } from "../utils/format";

interface TopStatusBannerProps {
  studioSettings: StudioSettings | null;
  providers: Provider[];
  uiMode?: UiMode;
  busyKillSwitch: boolean;
  onReleaseKillSwitch: () => void;
  onNavigate: (page: PageId) => void;
}

export function TopStatusBanner({
  studioSettings,
  providers,
  uiMode = "engineer",
  busyKillSwitch,
  onReleaseKillSwitch,
  onNavigate,
}: TopStatusBannerProps) {
  const isSimple = uiMode === "simple";
  const killSwitchActive = Boolean(studioSettings?.global_kill_switch);
  const trippedEnabledProviders = providers.filter(
    (p) =>
      p.settings.enabled &&
      p.bucket !== "SUNSET_WATCHLIST" &&
      isTrippedBreakerState(p.breaker.state)
  );

  if (!killSwitchActive && trippedEnabledProviders.length === 0) {
    return null;
  }

  const isEmergency =
    killSwitchActive ||
    trippedEnabledProviders.some(
      (p) =>
        p.breaker.state === "EXHAUSTED_STOPPED" ||
        p.breaker.state === "SERVICE_DISCONTINUED_HALTED" ||
        p.breaker.state === "MANUAL_RESET_REQUIRED"
    );

  return (
    <div
      role="alert"
      data-testid="persistent-top-status-banner"
      className={`w-full border-b px-4 py-2.5 text-sm shadow-lg ${
        isEmergency
          ? "border-rose-500/60 bg-gradient-to-r from-red-950/95 via-rose-950/95 to-red-950/95 text-rose-100"
          : "border-amber-500/50 bg-gradient-to-r from-amber-950/95 via-amber-900/80 to-amber-950/95 text-amber-100"
      }`}
    >
      <div className="mx-auto flex max-w-[1680px] flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          {isEmergency ? (
            <AlertOctagon className="h-5 w-5 shrink-0 text-rose-400 animate-pulse" />
          ) : (
            <ShieldAlert className="h-5 w-5 shrink-0 text-amber-400" />
          )}

          {killSwitchActive && (
            <span className="rounded border border-rose-400/60 bg-rose-600/40 px-2 py-0.5 text-xs font-bold uppercase tracking-wider text-white tabular-mono">
              {isSimple
                ? "ALL CLOUD GPUS STOPPED — LOCAL CPU ONLY"
                : "GLOBAL KILL SWITCH ACTIVE — ALL CLOUD GPUS FROZEN"}
            </span>
          )}

          {trippedEnabledProviders.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="font-semibold uppercase tracking-wide opacity-90">
                {isSimple ? "Paused / Stopped Accounts:" : "Active Halted / Locked Providers:"}
              </span>
              {trippedEnabledProviders.map((provider) => (
                <span
                  key={provider.provider_id}
                  className="inline-flex items-center gap-1 rounded border border-white/20 bg-black/35 px-2 py-0.5 font-medium tabular-mono"
                >
                  <span>{provider.display_name}</span>
                  <span className="text-[10px] font-bold text-amber-300">
                    [{provider.breaker.state}]
                  </span>
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          {trippedEnabledProviders.length > 0 && (
            <button
              type="button"
              onClick={() => onNavigate("providers")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-3 py-1 text-xs font-semibold text-white transition hover:bg-white/20"
            >
              <span>{isSimple ? "Open Free GPU Accounts" : "Inspect Provider Radar"}</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
          {killSwitchActive && (
            <button
              type="button"
              disabled={busyKillSwitch}
              onClick={onReleaseKillSwitch}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300/60 bg-amber-500/25 px-3 py-1 text-xs font-bold text-amber-100 transition hover:bg-amber-500/40 disabled:opacity-50"
            >
              <Unlock className="h-3.5 w-3.5" />
              <span>
                {busyKillSwitch
                  ? isSimple
                    ? "Resuming..."
                    : "Releasing..."
                  : isSimple
                    ? "Resume Cloud GPUs"
                    : "Release Kill Switch"}
              </span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
