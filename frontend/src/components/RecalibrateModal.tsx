import { useState } from "react";
import { CheckCircle2, ExternalLink, Scale, X } from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { Provider, QuotaBucket } from "../types/api";
import { formatQuotaValue, isTrippedBreakerState } from "../utils/format";

interface RecalibrateModalProps {
  provider: Provider;
  quota: QuotaBucket;
  onClose: () => void;
  onSuccess: () => Promise<void> | void;
}

export function RecalibrateModal({
  provider,
  quota,
  onClose,
  onSuccess,
}: RecalibrateModalProps) {
  const [observedUsed, setObservedUsed] = useState<string>(
    String(Number(quota.effective_used.toFixed(4)))
  );
  const [notes, setNotes] = useState<string>(
    `Verified in official ${provider.display_name} billing portal`
  );
  const [resetSoftCap, setResetSoftCap] = useState<boolean>(
    provider.breaker.state === "SOFT_CAP_LOCKED"
  );
  const [founderConfirmed, setFounderConfirmed] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const isLocked = isTrippedBreakerState(provider.breaker.state);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const parsed = Number(observedUsed);
    if (!Number.isFinite(parsed) || parsed < 0) {
      setError("Observed usage must be a valid non-negative number.");
      return;
    }

    setSubmitting(true);
    try {
      await apiClient.recalibrateProvider(provider.provider_id, {
        quota_id: quota.quota_id,
        observed_used: parsed,
        notes: notes.trim() || "Operator portal recalibration",
        actor: "founder",
        reset_soft_cap_if_below: resetSoftCap,
        founder_confirmed: founderConfirmed,
      });
      await onSuccess();
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(`HTTP ${err.status}: ${err.detail}`);
      } else {
        setError(err instanceof Error ? err.message : "Failed to recalibrate quota.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="recalibrate-modal-title"
    >
      <div className="glass-panel w-full max-w-lg rounded-2xl p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2 text-emerald-300">
              <Scale className="h-4 w-4" />
              <span className="text-xs font-semibold uppercase tracking-wider">
                Portal Quota Recalibration
              </span>
            </div>
            <h2 id="recalibrate-modal-title" className="mt-1 text-base font-bold text-white">
              {provider.display_name} — <span className="tabular-mono text-emerald-300">{quota.quota_id}</span>
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-white"
            aria-label="Close recalibration modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          <div className="grid grid-cols-3 gap-2 rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs">
            <div>
              <div className="text-[10px] uppercase text-slate-400">Current Effective</div>
              <div className="mt-0.5 font-bold text-slate-100 tabular-mono">
                {formatQuotaValue(quota.effective_used, quota.unit)}
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-slate-400">Soft Stop Cap</div>
              <div className="mt-0.5 font-bold text-amber-300 tabular-mono">
                {formatQuotaValue(quota.soft_stop_limit, quota.unit)}
              </div>
            </div>
            <div>
              <div className="text-[10px] uppercase text-slate-400">Hard Allowance</div>
              <div className="mt-0.5 font-bold text-slate-200 tabular-mono">
                {formatQuotaValue(quota.hard_allowance, quota.unit)}
              </div>
            </div>
          </div>

          {provider.portal_url && (
            <a
              href={provider.portal_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 text-xs font-medium text-sky-300 hover:text-sky-200 hover:underline"
            >
              <span>Open Official Provider Portal ({provider.portal_url})</span>
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}

          <div>
            <label className="block text-xs font-semibold text-slate-200">
              Observed Portal Usage ({quota.unit})
            </label>
            <input
              type="number"
              step="any"
              min="0"
              required
              value={observedUsed}
              onChange={(e) => setObservedUsed(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white tabular-mono outline-none focus:border-emerald-400"
            />
            <p className="mt-1 text-[11px] text-slate-400">
              Submitting updates this quota&apos;s provenance badge to{" "}
              <span className="font-semibold text-emerald-300">[OPERATOR VERIFIED]</span> with
              a UTC timestamp.
            </p>
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-200">
              Verification Notes
            </label>
            <input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 outline-none focus:border-emerald-400"
            />
          </div>

          <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
            <label className="flex items-start gap-2.5 text-xs text-slate-200">
              <input
                type="checkbox"
                checked={resetSoftCap}
                onChange={(e) => setResetSoftCap(e.target.checked)}
                className="mt-0.5 rounded border-slate-600 bg-slate-900 accent-emerald-500"
              />
              <span>
                Reset <span className="font-semibold text-amber-300">SOFT_CAP_LOCKED</span>{" "}
                breaker back to HEALTHY if observed usage is below soft-stop limit
              </span>
            </label>

            {(isLocked || resetSoftCap) && (
              <label className="flex items-start gap-2.5 text-xs text-amber-200">
                <input
                  type="checkbox"
                  checked={founderConfirmed}
                  onChange={(e) => setFounderConfirmed(e.target.checked)}
                  className="mt-0.5 rounded border-amber-500 bg-slate-900 accent-amber-500"
                />
                <span>
                  Founder confirmation: I personally verified the official portal balance and
                  authorize breaker unlock if eligible.
                </span>
              </label>
            )}
          </div>

          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-300" />
              <span>{submitting ? "Saving..." : "Verify & Save Quota"}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
