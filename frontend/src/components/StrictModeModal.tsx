import { useState } from "react";
import { ShieldAlert, X } from "lucide-react";

interface StrictModeModalProps {
  busy: boolean;
  onCancel: () => void;
  onConfirmDisable: () => void;
}

export function StrictModeModal({
  busy,
  onCancel,
  onConfirmDisable,
}: StrictModeModalProps) {
  const [ackChecked, setAckChecked] = useState(false);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="strict-mode-modal-title"
    >
      <div className="glass-panel w-full max-w-lg rounded-2xl border-amber-500/40 p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2.5 text-amber-300">
            <ShieldAlert className="h-5 w-5 shrink-0" />
            <div>
              <h2 id="strict-mode-modal-title" className="text-base font-bold text-white">
                Disable STRICT_NO_CARD_MODE?
              </h2>
              <p className="text-xs text-amber-200/80">
                Bucket 2 (CARD_VERIFIED) Activation Guardrail
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-800 hover:text-white"
            aria-label="Close strict mode modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs leading-relaxed text-slate-300">
          <p>
            Turning off <span className="font-bold text-emerald-300 tabular-mono">STRICT_NO_CARD_MODE</span>{" "}
            allows enabling Bucket 2 (<span className="font-semibold text-amber-200">CARD_VERIFIED</span>)
            providers such as Modal Starter ($30/mo free credits, $27.00 auto-stop) and Cloudflare R2.
          </p>
          <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-amber-100">
            <strong>Zero-Dollar Safety Guarantee:</strong> Every Bucket 2 provider still remains
            disabled until you explicitly confirm its official portal{" "}
            <span className="font-bold tabular-mono">$0 / Free-Tier Spend Limit</span> in Provider Radar.
            Beam Cloud remains permanently locked (<span className="tabular-mono">PAID_GATED_DISABLED</span>).
          </div>

          <label className="flex items-start gap-2.5 rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-slate-200">
            <input
              type="checkbox"
              checked={ackChecked}
              onChange={(e) => setAckChecked(e.target.checked)}
              className="mt-0.5 rounded border-amber-400 bg-slate-900 accent-amber-500"
            />
            <span>
              I acknowledge that Bucket 2 providers require explicit Portal{" "}
              <strong className="text-amber-300">$0 Spend Limit confirmation</strong> before
              activation and will auto-stop at their configured soft cap.
            </span>
          </label>
        </div>

        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
          >
            Keep Strict No-Card Mode
          </button>
          <button
            type="button"
            disabled={!ackChecked || busy}
            onClick={onConfirmDisable}
            className="rounded-lg border border-amber-400/60 bg-amber-500/25 px-4 py-2 text-xs font-bold text-amber-100 transition hover:bg-amber-500/35 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {busy ? "Updating..." : "Unlock Bucket 2 Guardrail"}
          </button>
        </div>
      </div>
    </div>
  );
}
