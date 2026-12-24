import {
  Activity,
  Box,
  Cpu,
  Flame,
  RefreshCw,
  ShieldCheck,
  Snowflake,
  Unlock,
} from "lucide-react";
import type { HealthResponse, StudioSettings } from "../types/api";
import type { WsStatus } from "../hooks/useTelemetry";

interface HeaderBarProps {
  health: HealthResponse | null;
  studioSettings: StudioSettings | null;
  wsStatus: WsStatus;
  busyKillSwitch: boolean;
  refreshing: boolean;
  onToggleKillSwitch: () => void;
  onManualRefresh: () => void;
}

export function HeaderBar({
  health,
  studioSettings,
  wsStatus,
  busyKillSwitch,
  refreshing,
  onToggleKillSwitch,
  onManualRefresh,
}: HeaderBarProps) {
  const killSwitchEngaged = Boolean(studioSettings?.global_kill_switch);

  const wsPillClass =
    wsStatus === "CONNECTED"
      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
      : wsStatus === "RECONNECTING"
        ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
        : "border-rose-500/40 bg-rose-500/15 text-rose-300";

  const wsDotClass =
    wsStatus === "CONNECTED"
      ? "bg-emerald-400 animate-pulse"
      : wsStatus === "RECONNECTING"
        ? "bg-amber-400 animate-ping"
        : "bg-rose-500";

  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#070b10]/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-[1680px] flex-wrap items-center justify-between gap-3 px-4 py-3">
        {/* Left: Brand & telemetry pills */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-emerald-500/35 bg-emerald-500/15 shadow-[0_0_24px_rgba(16,185,129,0.2)]">
              <Cpu className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-bold tracking-tight text-slate-100 sm:text-base">
                  Virtual GPU Studio
                </h1>
                <span className="rounded-md border border-slate-700/80 bg-slate-900/90 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 tabular-mono">
                  v{health?.version ?? "1.0.0"}
                </span>
              </div>
              <p className="text-[11px] text-slate-400">
                Free-Tier-Only Compute Gateway · $0.00 Guaranteed Control Plane
              </p>
            </div>
          </div>

          <div className="hidden h-6 w-px bg-slate-800 md:block" />

          {/* Live WebSocket Status Pill */}
          <div
            data-testid="ws-status-pill"
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold tabular-mono ${wsPillClass}`}
          >
            <span className={`h-2 w-2 rounded-full ${wsDotClass}`} />
            <Activity className="h-3 w-3" />
            <span>WS: {wsStatus}</span>
          </div>

          {/* Blender 5.3.0 Detection Pill */}
          <div
            data-testid="blender-status-pill"
            title={
              health?.blender_executable
                ? `Detected: ${health.blender_executable}`
                : "Blender 5.3.0 executable not detected on PATH"
            }
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium tabular-mono ${
              health?.blender_53_detected
                ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
                : "border-slate-700 bg-slate-900/70 text-slate-400"
            }`}
          >
            <Box className="h-3.5 w-3.5 text-emerald-400" />
            <span>
              Blender 5.3.0: {health?.blender_53_detected ? "DETECTED" : "NOT FOUND"}
            </span>
          </div>

          {/* Strict Mode Indicator */}
          {studioSettings && (
            <div
              className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold tabular-mono xl:inline-flex ${
                studioSettings.strict_no_card_mode
                  ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                  : "border-amber-500/40 bg-amber-500/15 text-amber-200"
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>
                {studioSettings.strict_no_card_mode ? "STRICT NO-CARD" : "BUCKET 2 UNLOCKED"}
              </span>
            </div>
          )}
        </div>

        {/* Right: Refresh + Emergency Freeze Kill Switch */}
        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={onManualRefresh}
            disabled={refreshing}
            title="Sync all studio telemetry from SQLite control plane"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900/80 px-3 py-2 text-xs font-medium text-slate-200 transition hover:border-emerald-500/40 hover:text-emerald-200 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin text-emerald-400" : ""}`} />
            <span className="hidden sm:inline">Sync</span>
          </button>

          <button
            type="button"
            data-testid="kill-switch-button"
            disabled={busyKillSwitch}
            onClick={onToggleKillSwitch}
            className={`inline-flex items-center gap-2 rounded-lg border px-3.5 py-2 text-xs font-bold uppercase tracking-wider shadow-lg transition disabled:opacity-60 ${
              killSwitchEngaged
                ? "border-amber-400/70 bg-amber-500/25 text-amber-100 shadow-amber-950/50 hover:bg-amber-500/35"
                : "border-rose-500/70 bg-gradient-to-r from-rose-600 to-red-600 text-white shadow-rose-950/60 hover:from-rose-500 hover:to-red-500"
            }`}
          >
            {killSwitchEngaged ? (
              <>
                <Unlock className="h-4 w-4 text-amber-300" />
                <span>{busyKillSwitch ? "RELEASING..." : "RELEASE CLOUD FREEZE"}</span>
              </>
            ) : (
              <>
                {busyKillSwitch ? (
                  <Flame className="h-4 w-4 animate-pulse" />
                ) : (
                  <Snowflake className="h-4 w-4" />
                )}
                <span>
                  {busyKillSwitch ? "FREEZING..." : "EMERGENCY FREEZE ALL CLOUD GPUS"}
                </span>
              </>
            )}
          </button>
        </div>
      </div>
    </header>
  );
}
