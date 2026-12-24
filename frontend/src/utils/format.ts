import type { AlertSeverity, BreakerState, QuotaBucket } from "../types/api";

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value.toFixed(value >= 100 || idx === 0 ? 0 : 2)} ${units[idx]}`;
}

export function formatQuotaValue(value: number, unit: string): string {
  if (unit === "usd") {
    return `$${value.toFixed(2)}`;
  }
  if (unit === "ops") {
    if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
    if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
    return `${Math.round(value)}`;
  }
  if (unit === "neurons" || unit === "requests") {
    return Math.round(value).toLocaleString();
  }
  if (unit === "GB" || unit === "GiB") {
    return `${value.toFixed(2)} GiB`;
  }
  if (unit === "gpu_hours") {
    return `${value.toFixed(2)} h`;
  }
  if (unit === "gpu_minutes") {
    return `${value.toFixed(1)} min`;
  }
  return `${Number.isInteger(value) ? value : value.toFixed(2)} ${unit}`;
}

export function isTrippedBreakerState(state: BreakerState): boolean {
  return (
    state === "SOFT_CAP_LOCKED" ||
    state === "EXHAUSTED_STOPPED" ||
    state === "SERVICE_DISCONTINUED_HALTED" ||
    state === "MANUAL_RESET_REQUIRED"
  );
}

export function getBreakerBadgeClasses(state: BreakerState): string {
  switch (state) {
    case "HEALTHY":
      return "bg-emerald-500/15 text-emerald-300 border-emerald-500/35";
    case "WARMING":
    case "DEGRADED_SLOW":
      return "bg-amber-500/15 text-amber-300 border-amber-500/35";
    case "SOFT_CAP_LOCKED":
      return "bg-amber-500/20 text-amber-200 border-amber-400/50";
    case "EXHAUSTED_STOPPED":
    case "SERVICE_DISCONTINUED_HALTED":
    case "MANUAL_RESET_REQUIRED":
      return "bg-rose-500/20 text-rose-200 border-rose-500/50";
  }
}

export function getSeverityBadgeClasses(severity: AlertSeverity): string {
  switch (severity) {
    case "INFO":
      return "bg-sky-500/15 text-sky-300 border-sky-500/35";
    case "WARNING":
      return "bg-amber-500/15 text-amber-300 border-amber-500/40";
    case "CRITICAL":
      return "bg-rose-500/20 text-rose-200 border-rose-500/50";
    case "EMERGENCY":
      return "bg-red-600/30 text-red-100 border-red-400/70";
  }
}

export function getQuotaBarColor(quota: QuotaBucket): string {
  const ratio =
    quota.soft_stop_limit > 0
      ? quota.effective_used / quota.soft_stop_limit
      : quota.utilization_pct / 100;
  if (ratio >= 1) return "bg-rose-500";
  if (ratio >= 0.75) return "bg-amber-400";
  return "bg-emerald-400";
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}
