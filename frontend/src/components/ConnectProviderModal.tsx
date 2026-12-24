import { useEffect, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  ShieldCheck,
  X,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type {
  Provider,
  ProviderConnectionInfo,
  ProviderConnectResponse,
} from "../types/api";

interface ConnectProviderModalProps {
  provider: Provider;
  onClose: () => void;
  onSuccess: (result: ProviderConnectResponse) => Promise<void> | void;
}

export function ConnectProviderModal({
  provider,
  onClose,
  onSuccess,
}: ConnectProviderModalProps) {
  const [info, setInfo] = useState<ProviderConnectionInfo | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [values, setValues] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [portalConfirmed, setPortalConfirmed] = useState<boolean>(
    provider.settings.portal_spend_limit_confirmed
  );
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{
    probeStatus: string;
    message: string;
    warning: string | null;
  } | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    apiClient
      .getProviderConnection(provider.provider_id)
      .then((data) => {
        if (!active) return;
        setInfo(data);
        setLoading(false);
      })
      .catch((err) => {
        if (!active) return;
        setError(
          err instanceof ApiError
            ? `HTTP ${err.status}: ${err.detail}`
            : "Failed to load connection instructions."
        );
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [provider.provider_id]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    setFeedback(null);
    try {
      const credentials: Record<string, string> = {};
      for (const [k, v] of Object.entries(values)) {
        if (v.trim()) {
          credentials[k] = v.trim();
        }
      }
      const res = await apiClient.connectProvider(provider.provider_id, {
        credentials,
        portal_spend_limit_confirmed:
          provider.bucket === "CARD_VERIFIED" ? portalConfirmed : undefined,
        test_connection: true,
        actor: "founder",
      });
      setFeedback({
        probeStatus: res.probe_status,
        message: res.probe_message,
        warning: res.warning,
      });
      await onSuccess(res);
      if (!res.warning) {
        onClose();
      }
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to save and test connection."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Connect ${provider.display_name}`}
      data-testid="connect-provider-modal"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    >
      <div className="glass-panel w-full max-w-lg rounded-2xl border border-slate-700/80 p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-400">
              <KeyRound className="h-4 w-4" />
              <span>1-Click Account Setup</span>
            </div>
            <h2 className="mt-1 text-base font-bold text-white">
              Connect {provider.display_name}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-lg border border-slate-700 p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading ? (
          <div className="flex items-center justify-center gap-2 py-10 text-xs text-slate-300">
            <div className="h-4 w-4 animate-spin rounded-full border-2 border-emerald-400 border-t-transparent" />
            <span>Loading connection details…</span>
          </div>
        ) : info?.is_locked_paid ? (
          <div className="mt-4 rounded-xl border border-rose-500/45 bg-rose-500/15 p-4 text-xs text-rose-100">
            <div className="flex items-center gap-1.5 font-bold text-rose-300">
              <Lock className="h-4 w-4" />
              <span>Locked (Paid Plan)</span>
            </div>
            <p className="mt-1.5 leading-relaxed">{info.plain_english_guide}</p>
            <div className="mt-4 flex justify-end">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800"
              >
                Close
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            {/* Friendly guide & signup link */}
            {info && (
              <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/10 p-3.5 text-xs text-slate-200">
                <p className="leading-relaxed">{info.plain_english_guide}</p>
                {info.signup_url && (
                  <a
                    href={info.signup_url}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-2 inline-flex items-center gap-1.5 font-semibold text-emerald-300 hover:text-emerald-200 hover:underline"
                  >
                    <span>Get Free Key</span>
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                )}
              </div>
            )}

            {/* Credential inputs */}
            {info && info.required_fields.length === 0 ? (
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs text-slate-300">
                No API key needed for this provider. Click{" "}
                <strong>Save &amp; Test Connection</strong> to turn it on.
              </div>
            ) : (
              <div className="space-y-3">
                {info?.required_fields.map((field) => {
                  const isSecret = field.secret;
                  const showText = !isSecret || Boolean(revealed[field.key]);
                  return (
                    <div key={field.key}>
                      <div className="flex items-center justify-between gap-2">
                        <label
                          htmlFor={`connect-field-${field.key}`}
                          className="text-xs font-semibold text-slate-200"
                        >
                          {field.label}
                          {field.required ? (
                            <span className="ml-1 text-rose-400">*</span>
                          ) : (
                            <span className="ml-1 text-[10px] font-normal text-slate-400">
                              (optional)
                            </span>
                          )}
                        </label>
                        {field.configured && (
                          <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-300">
                            <CheckCircle2 className="h-3 w-3" />
                            <span>Saved securely</span>
                          </span>
                        )}
                      </div>
                      <div className="relative mt-1.5">
                        <input
                          id={`connect-field-${field.key}`}
                          type={showText ? "text" : "password"}
                          autoComplete="off"
                          value={values[field.key] ?? ""}
                          onChange={(e) =>
                            setValues((prev) => ({ ...prev, [field.key]: e.target.value }))
                          }
                          placeholder={
                            field.configured
                              ? "Leave blank to keep saved value"
                              : field.placeholder || `Enter ${field.label}`
                          }
                          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 pr-10 text-xs text-white outline-none focus:border-emerald-400"
                        />
                        {isSecret && (
                          <button
                            type="button"
                            onClick={() =>
                              setRevealed((prev) => ({ ...prev, [field.key]: !prev[field.key] }))
                            }
                            aria-label={showText ? `Hide ${field.label}` : `Show ${field.label}`}
                            className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200"
                          >
                            {showText ? (
                              <EyeOff className="h-4 w-4" />
                            ) : (
                              <Eye className="h-4 w-4" />
                            )}
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Bucket 2 Spend Limit Gate */}
            {provider.bucket === "CARD_VERIFIED" && (
              <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-100">
                <input
                  type="checkbox"
                  checked={portalConfirmed}
                  onChange={(e) => setPortalConfirmed(e.target.checked)}
                  className="mt-0.5 accent-amber-500"
                />
                <span>
                  I confirm I set the{" "}
                  <strong className="text-white">$0 / Free-Tier Spend Limit</strong> inside{" "}
                  {provider.display_name}&apos;s website.
                </span>
              </label>
            )}

            <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-400">
              <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
              <span>
                Stored only in Windows Credential Manager (never in SQLite, logs, or GitHub).
              </span>
            </div>

            {error && (
              <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {error}
              </div>
            )}

            {feedback && (
              <div className="space-y-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-2 text-xs text-emerald-100">
                <div className="font-bold">
                  {feedback.probeStatus}: {feedback.message}
                </div>
                {feedback.warning && (
                  <div className="text-[11px] text-amber-200">{feedback.warning}</div>
                )}
              </div>
            )}

            <div className="flex items-center justify-end gap-2 border-t border-slate-800 pt-3">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
              >
                {feedback?.warning ? "Done" : "Cancel"}
              </button>
              <button
                type="submit"
                data-testid="save-test-provider-btn"
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
              >
                <KeyRound className="h-3.5 w-3.5" />
                <span>{submitting ? "Testing & Saving..." : "Save & Test Connection"}</span>
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
