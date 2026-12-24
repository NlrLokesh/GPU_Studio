import { useState } from "react";
import { PauseCircle, Trash2, Unplug, X } from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { Provider, ProviderDisconnectResponse } from "../types/api";

interface DisconnectProviderModalProps {
  provider: Provider;
  onClose: () => void;
  onSuccess: (result: ProviderDisconnectResponse) => Promise<void> | void;
}

export function DisconnectProviderModal({
  provider,
  onClose,
  onSuccess,
}: DisconnectProviderModalProps) {
  const [busyAction, setBusyAction] = useState<"pause" | "remove" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleDisconnect = async (clearCredentials: boolean) => {
    setBusyAction(clearCredentials ? "remove" : "pause");
    setError(null);
    try {
      const res = await apiClient.disconnectProvider(provider.provider_id, {
        clear_credentials: clearCredentials,
        actor: "founder",
      });
      await onSuccess(res);
      onClose();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to disconnect provider."
      );
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Disconnect ${provider.display_name}`}
      data-testid="disconnect-provider-modal"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    >
      <div className="glass-panel w-full max-w-md rounded-2xl border border-slate-700/80 p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-amber-300">
              <Unplug className="h-4 w-4" />
              <span>Disconnect Account</span>
            </div>
            <h2 className="mt-1 text-base font-bold text-white">
              {provider.display_name}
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

        <p className="mt-3 text-xs leading-relaxed text-slate-300">
          Choose whether to pause this account temporarily (keeps your saved key for 1-click
          resume) or remove the saved key from Windows Credential Manager.
        </p>

        {error && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        <div className="mt-4 space-y-2.5">
          <button
            type="button"
            data-testid="provider-pause-only-btn"
            disabled={busyAction !== null}
            onClick={() => void handleDisconnect(false)}
            className="flex w-full items-start gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3.5 text-left transition hover:bg-amber-500/20 disabled:opacity-50"
          >
            <PauseCircle className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
            <div>
              <div className="text-xs font-bold text-amber-100">
                {busyAction === "pause" ? "Pausing…" : "Pause Only (Keep Saved Key)"}
              </div>
              <div className="mt-0.5 text-[11px] text-amber-200/80">
                Stops sending jobs here right now, while keeping your key saved securely.
              </div>
            </div>
          </button>

          <button
            type="button"
            data-testid="provider-remove-key-btn"
            disabled={busyAction !== null}
            onClick={() => void handleDisconnect(true)}
            className="flex w-full items-start gap-3 rounded-xl border border-rose-500/45 bg-rose-500/10 p-3.5 text-left transition hover:bg-rose-500/20 disabled:opacity-50"
          >
            <Trash2 className="mt-0.5 h-5 w-5 shrink-0 text-rose-300" />
            <div>
              <div className="text-xs font-bold text-rose-100">
                {busyAction === "remove"
                  ? "Disconnecting & Removing…"
                  : "Disconnect & Remove Saved Key"}
              </div>
              <div className="mt-0.5 text-[11px] text-rose-200/80">
                Turns this account off and deletes its saved key from Windows Credential Manager.
              </div>
            </div>
          </button>
        </div>

        <div className="mt-4 flex justify-end border-t border-slate-800 pt-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-slate-300 hover:bg-slate-800"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
