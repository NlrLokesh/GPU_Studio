import { AlertTriangle, BellRing, Flame, Info, X } from "lucide-react";
import type { ToastItem } from "../hooks/useTelemetry";
import { formatTimestamp } from "../utils/format";

interface ToastStackProps {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}

export function ToastStack({ toasts, onDismiss }: ToastStackProps) {
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      data-testid="live-toast-stack"
      className="fixed right-4 bottom-4 z-50 flex w-full max-w-sm flex-col gap-2.5 pointer-events-none"
    >
      {toasts.map((toast) => {
        const isEmergency = toast.severity === "EMERGENCY" || toast.severity === "CRITICAL";
        const isWarning = toast.severity === "WARNING";

        const containerClass = isEmergency
          ? "border-rose-500/60 bg-rose-950/95 text-rose-100"
          : isWarning
            ? "border-amber-500/50 bg-amber-950/95 text-amber-100"
            : "border-emerald-500/45 bg-slate-950/95 text-slate-100";

        return (
          <div
            key={toast.id}
            className={`pointer-events-auto rounded-xl border p-3.5 shadow-2xl backdrop-blur-md ${containerClass}`}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2.5">
                {isEmergency ? (
                  <Flame className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                ) : isWarning ? (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                ) : toast.eventType === "ALERT_FIRED" ? (
                  <BellRing className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                ) : (
                  <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                )}
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] font-bold uppercase tracking-wider opacity-80 tabular-mono">
                      {toast.eventType}
                    </span>
                    {toast.providerId && (
                      <span className="rounded bg-black/30 px-1.5 py-0.5 text-[10px] tabular-mono">
                        {toast.providerId}
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-xs font-bold">{toast.title}</div>
                  <p className="mt-0.5 text-[11px] opacity-90 break-words">{toast.message}</p>
                  <div className="mt-1 text-[10px] opacity-65 tabular-mono">
                    {formatTimestamp(toast.timestamp)}
                  </div>
                </div>
              </div>

              <button
                type="button"
                onClick={() => onDismiss(toast.id)}
                className="rounded p-1 opacity-70 transition hover:bg-white/10 hover:opacity-100"
                aria-label="Dismiss notification"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
