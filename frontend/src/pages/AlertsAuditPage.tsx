import { useCallback, useEffect, useState } from "react";
import {
  Bell,
  BellRing,
  Check,
  History,
  Save,
  Send,
  Settings2,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { Alert, AlertSeverity, AuditLog, StudioSettings, UiMode } from "../types/api";
import { formatTimestamp, getSeverityBadgeClasses } from "../utils/format";

interface AlertsAuditPageProps {
  studioSettings: StudioSettings | null;
  alerts: Alert[];
  uiMode?: UiMode;
  onRefresh: () => Promise<void>;
}

export function AlertsAuditPage({
  studioSettings,
  alerts,
  uiMode = "engineer",
  onRefresh,
}: AlertsAuditPageProps) {
  const isSimple = uiMode === "simple";
  const [ackFilter, setAckFilter] = useState<"all" | "unacked">("all");
  const [severityFilter, setSeverityFilter] = useState<"ALL" | AlertSeverity>("ALL");
  const [ackingId, setAckingId] = useState<string | null>(null);

  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [loadingAudit, setLoadingAudit] = useState<boolean>(false);

  const [toastEnabled, setToastEnabled] = useState<boolean>(
    studioSettings?.windows_toast_enabled ?? true
  );
  const [webhookRef, setWebhookRef] = useState<string>(
    studioSettings?.webhook_discord_url_ref ?? ""
  );
  const [savingSettings, setSavingSettings] = useState<boolean>(false);
  const [sendingTest, setSendingTest] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    if (studioSettings) {
      setToastEnabled(studioSettings.windows_toast_enabled);
      setWebhookRef(studioSettings.webhook_discord_url_ref ?? "");
    }
  }, [studioSettings]);

  const loadAuditLogs = useCallback(async () => {
    setLoadingAudit(true);
    try {
      const logs = await apiClient.listAuditLogs(80);
      setAuditLogs(logs);
    } catch {
      // Keep previous logs if transient failure
    } finally {
      setLoadingAudit(false);
    }
  }, []);

  useEffect(() => {
    void loadAuditLogs();
  }, [loadAuditLogs, alerts.length]);

  const handleAckAlert = async (alertId: string) => {
    setAckingId(alertId);
    setErrorMessage(null);
    try {
      await apiClient.ackAlert(alertId);
      await onRefresh();
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to acknowledge alert."
      );
    } finally {
      setAckingId(null);
    }
  };

  const handleSaveWatchdogSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingSettings(true);
    setStatusMessage(null);
    setErrorMessage(null);
    try {
      await apiClient.updateStudioSettings({
        windows_toast_enabled: toastEnabled,
        webhook_discord_url_ref: webhookRef.trim() ? webhookRef.trim() : null,
        actor: "founder",
      });
      await Promise.all([onRefresh(), loadAuditLogs()]);
      setStatusMessage("Notification & watchdog settings persisted to SQLite.");
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to save notification settings."
      );
    } finally {
      setSavingSettings(false);
    }
  };

  const handleSendTestNotification = async () => {
    setSendingTest(true);
    setStatusMessage(null);
    setErrorMessage(null);
    try {
      const created = await apiClient.fireTestNotification({
        title: "Virtual GPU Studio — Watchdog Test Alert",
        message: "Verified live telemetry WebSocket, Windows Toast, and Discord webhook pipeline.",
        severity: "INFO",
      });
      await Promise.all([onRefresh(), loadAuditLogs()]);
      setStatusMessage(`Test alert ${created.alert_id} dispatched live.`);
    } catch (err) {
      setErrorMessage(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to fire test alert."
      );
    } finally {
      setSendingTest(false);
    }
  };

  const filteredAlerts = alerts.filter((a) => {
    if (ackFilter === "unacked" && a.acknowledged) return false;
    if (severityFilter !== "ALL" && a.severity !== severityFilter) return false;
    return true;
  });

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white">
          {isSimple ? "Alerts & Safety Log" : "Alerts, Audit Timeline & Watchdog"}
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          {isSimple
            ? "Safety alerts, desktop notification settings, and a full history of every connect/disconnect and protection event."
            : (
              <>
                Real-time alert acknowledgment, tamper-evident SQLite audit log, Windows Toast toggle,
                and optional Discord webhook <code className="tabular-mono">env:VAR_NAME</code> reference.
              </>
            )}
        </p>
      </div>

      {/* Notification & Watchdog Settings */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <div className="flex items-center gap-2">
            <Settings2 className="h-4 w-4 text-emerald-400" />
            <h3 className="text-sm font-bold text-white">Notification &amp; Watchdog Settings</h3>
          </div>
          <button
            type="button"
            data-testid="send-test-notification-btn"
            disabled={sendingTest}
            onClick={handleSendTestNotification}
            className="inline-flex items-center gap-1.5 rounded-xl border border-sky-400/50 bg-sky-500/15 px-3.5 py-1.5 text-xs font-bold text-sky-200 transition hover:bg-sky-500/25 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
            <span>{sendingTest ? "Dispatching..." : "Send Test Notification"}</span>
          </button>
        </div>

        <form onSubmit={handleSaveWatchdogSettings} className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
          <label className="flex items-center justify-between rounded-xl border border-slate-800 bg-slate-950/65 px-4 py-3 text-xs text-slate-200">
            <div>
              <div className="font-bold text-white">Windows Desktop Toast</div>
              <div className="text-[11px] text-slate-400">
                Native OS toast on soft-cap or kill-switch alerts
              </div>
            </div>
            <input
              type="checkbox"
              checked={toastEnabled}
              onChange={(e) => setToastEnabled(e.target.checked)}
              className="h-4 w-4 accent-emerald-500"
            />
          </label>

          <div>
            <label className="block text-[11px] font-semibold text-slate-300">
              Discord Webhook Reference (<code className="tabular-mono">env:VAR_NAME</code>)
            </label>
            <input
              type="text"
              placeholder="env:STUDIO_DISCORD_WEBHOOK_URL"
              value={webhookRef}
              onChange={(e) => setWebhookRef(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-emerald-200 tabular-mono outline-none focus:border-emerald-400"
            />
          </div>

          <div className="flex items-end">
            <button
              type="submit"
              disabled={savingSettings}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              <span>{savingSettings ? "Saving..." : "Save Watchdog Settings"}</span>
            </button>
          </div>
        </form>

        {statusMessage && (
          <div className="mt-3 rounded-lg border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
            {statusMessage}
          </div>
        )}
        {errorMessage && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {errorMessage}
          </div>
        )}
      </section>

      {/* Alerts Feed + Audit Log Timeline */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* Alerts Feed */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <BellRing className="h-4 w-4 text-amber-400" />
              <h3 className="text-sm font-bold text-white">
                Alerts Feed ({filteredAlerts.length})
              </h3>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setAckFilter("all")}
                  className={`rounded-md px-2.5 py-1 font-semibold ${
                    ackFilter === "all"
                      ? "bg-emerald-500/20 text-emerald-200"
                      : "text-slate-400"
                  }`}
                >
                  All
                </button>
                <button
                  type="button"
                  onClick={() => setAckFilter("unacked")}
                  className={`rounded-md px-2.5 py-1 font-semibold ${
                    ackFilter === "unacked"
                      ? "bg-rose-500/20 text-rose-200"
                      : "text-slate-400"
                  }`}
                >
                  Unacknowledged
                </button>
              </div>

              <select
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value as "ALL" | AlertSeverity)}
                className="rounded-lg border border-slate-800 bg-slate-950 px-2 py-1 text-[11px] text-slate-200 outline-none"
              >
                <option value="ALL">All Severities</option>
                <option value="EMERGENCY">EMERGENCY</option>
                <option value="CRITICAL">CRITICAL</option>
                <option value="WARNING">WARNING</option>
                <option value="INFO">INFO</option>
              </select>
            </div>
          </div>

          <div className="mt-3 max-h-[540px] space-y-2.5 overflow-y-auto pr-1">
            {filteredAlerts.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 py-10 text-center text-xs text-slate-400">
                <Bell className="mx-auto mb-2 h-5 w-5 opacity-40" />
                No alerts match the current filter.
              </div>
            ) : (
              filteredAlerts.map((alert) => (
                <div
                  key={alert.alert_id}
                  className={`rounded-xl border p-3.5 text-xs ${
                    alert.acknowledged
                      ? "border-slate-800/80 bg-slate-950/50 opacity-75"
                      : "border-slate-700 bg-slate-900/75"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-mono ${getSeverityBadgeClasses(
                          alert.severity
                        )}`}
                      >
                        {alert.severity}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono">
                        {alert.category}
                      </span>
                      {alert.provider_id && (
                        <span className="rounded bg-slate-950 px-1.5 py-0.5 text-[10px] text-emerald-300 tabular-mono">
                          {alert.provider_id}
                        </span>
                      )}
                    </div>

                    {alert.acknowledged ? (
                      <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400 tabular-mono">
                        <Check className="h-3 w-3" />
                        ACKED
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={ackingId === alert.alert_id}
                        onClick={() => handleAckAlert(alert.alert_id)}
                        className="rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[10px] font-bold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
                      >
                        {ackingId === alert.alert_id ? "Acking..." : "Acknowledge"}
                      </button>
                    )}
                  </div>

                  <div className="mt-2 font-bold text-white">{alert.title}</div>
                  <p className="mt-0.5 text-[11px] text-slate-300">{alert.message}</p>
                  <div className="mt-1.5 text-[10px] text-slate-500 tabular-mono">
                    {formatTimestamp(alert.created_at)} · {alert.alert_id}
                  </div>
                </div>
              ))
            )}
          </div>
        </section>

        {/* Live Audit Log Timeline */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <History className="h-4 w-4 text-sky-400" />
              <h3 className="text-sm font-bold text-white">
                Audit Log Timeline ({auditLogs.length})
              </h3>
            </div>
            <button
              type="button"
              onClick={() => void loadAuditLogs()}
              disabled={loadingAudit}
              className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[10px] font-semibold text-slate-300 hover:border-emerald-500/40"
            >
              {loadingAudit ? "Loading..." : "Refresh Logs"}
            </button>
          </div>

          <div className="mt-3 max-h-[540px] space-y-2.5 overflow-y-auto pr-1">
            {auditLogs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 py-10 text-center text-xs text-slate-400">
                No audit entries recorded yet.
              </div>
            ) : (
              auditLogs.map((log) => (
                <div
                  key={log.audit_id}
                  className="rounded-xl border border-slate-800/80 bg-slate-950/65 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 tabular-mono">
                      <span className="font-bold text-emerald-300">{log.action}</span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                        {log.actor}
                      </span>
                      {log.target_id && (
                        <span className="text-[10px] text-sky-300">
                          {log.target_type}:{log.target_id}
                        </span>
                      )}
                    </div>
                    <span className="text-[10px] text-slate-500 tabular-mono">
                      {formatTimestamp(log.created_at)}
                    </span>
                  </div>

                  {Object.keys(log.detail).length > 0 && (
                    <pre className="mt-2 overflow-x-auto rounded-lg border border-slate-800/80 bg-[#05080d] p-2 text-[10px] text-slate-300 tabular-mono">
                      {JSON.stringify(log.detail)}
                    </pre>
                  )}
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
