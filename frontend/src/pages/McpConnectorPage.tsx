import { useCallback, useEffect, useState } from "react";
import {
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  PauseCircle,
  Play,
  PlayCircle,
  Plug,
  RefreshCw,
  Terminal,
  Trash2,
  XCircle,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type {
  McpConfigResponse,
  McpSelfTestResponse,
  McpStatusResponse,
  UiMode,
} from "../types/api";
import { copyTextToClipboard } from "../utils/format";

interface McpConnectorPageProps {
  uiMode: UiMode;
  onRefresh?: () => Promise<void>;
}

export function McpConnectorPage({ uiMode, onRefresh }: McpConnectorPageProps) {
  const isSimple = uiMode === "simple";
  const [config, setConfig] = useState<McpConfigResponse | null>(null);
  const [status, setStatus] = useState<McpStatusResponse | null>(null);
  const [loadingConfig, setLoadingConfig] = useState<boolean>(true);
  const [configError, setConfigError] = useState<string | null>(null);

  const [busyAction, setBusyAction] = useState<"install" | "toggle" | "uninstall" | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [manualOpen, setManualOpen] = useState<boolean>(!isSimple);

  const [testing, setTesting] = useState<boolean>(false);
  const [testResult, setTestResult] = useState<McpSelfTestResponse | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  useEffect(() => {
    setManualOpen(!isSimple);
  }, [isSimple]);

  const loadAll = useCallback(async () => {
    setLoadingConfig(true);
    setConfigError(null);
    try {
      const [cfgData, statusData] = await Promise.all([
        apiClient.getMcpConfig(),
        apiClient.getMcpStatus(),
      ]);
      setConfig(cfgData);
      setStatus(statusData);
    } catch (err) {
      setConfigError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to load MCP config."
      );
    } finally {
      setLoadingConfig(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const jsonSnippet = config ? JSON.stringify(config.mcp_config, null, 2) : "";

  const handleCopyJson = async () => {
    if (!jsonSnippet) return;
    const ok = await copyTextToClipboard(jsonSnippet);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  const handleInstall = async () => {
    setBusyAction("install");
    setConfigError(null);
    setActionMessage(null);
    try {
      const res = await apiClient.installMcp(true);
      setStatus(res);
      if (res.self_test) {
        setTestResult(res.self_test);
      }
      setActionMessage(
        res.backup_path
          ? `Connected! Existing config backed up safely to ${res.backup_path}.`
          : "Connected to Antigravity and verified all 6 GPU tools!"
      );
      await onRefresh?.();
    } catch (err) {
      setConfigError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to connect Antigravity."
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleToggleBridge = async () => {
    if (!status) return;
    setBusyAction("toggle");
    setConfigError(null);
    setActionMessage(null);
    try {
      const updated = await apiClient.toggleMcpBridge(!status.mcp_bridge_enabled);
      setStatus(updated);
      setActionMessage(
        updated.mcp_bridge_enabled
          ? "Antigravity connection resumed immediately."
          : "Antigravity connection paused immediately — no restart needed."
      );
      await onRefresh?.();
    } catch (err) {
      setConfigError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to pause/resume bridge."
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleUninstall = async () => {
    setBusyAction("uninstall");
    setConfigError(null);
    setActionMessage(null);
    try {
      const res = await apiClient.uninstallMcp();
      setStatus(res);
      setActionMessage(
        "Disconnected and removed virtual-gpu-studio from Antigravity (all other MCP servers left untouched)."
      );
      await onRefresh?.();
    } catch (err) {
      setConfigError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to disconnect Antigravity."
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunSelfTest = async () => {
    setTesting(true);
    setTestError(null);
    try {
      const result = await apiClient.runMcpSelfTest({ timeout_seconds: 15.0 });
      setTestResult(result);
    } catch (err) {
      setTestError(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to run MCP self-test."
      );
    } finally {
      setTesting(false);
    }
  };

  const expectedTools = testResult?.expected_tools ?? config?.expected_tools ?? [
    "gpu_get_cluster_status",
    "gpu_run_inference",
    "gpu_fanout_batch",
    "gpu_submit_training",
    "gpu_poll_job",
    "gpu_emergency_stop",
  ];

  const connLabel = !status?.installed_in_antigravity
    ? "Not Connected"
    : status.bridge_paused
      ? "Paused"
      : "Connected";
  const connBadgeClass = !status?.installed_in_antigravity
    ? "border-slate-700 bg-slate-900 text-slate-300"
    : status.bridge_paused
      ? "border-amber-500/45 bg-amber-500/15 text-amber-200"
      : "border-emerald-500/45 bg-emerald-500/20 text-emerald-200";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">
            {isSimple ? "Connect Antigravity" : "Antigravity MCP Connector (Stdio)"}
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            {isSimple
              ? "Connect, pause, or disconnect Antigravity in 1 click. All other MCP servers stay untouched."
              : "1-click safe install/uninstall, instant pause toggle, zero-secret mcp_config.json, and live stdio handshake self-test."}
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadAll()}
          disabled={loadingConfig}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-emerald-500/40"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loadingConfig ? "animate-spin" : ""}`} />
          <span>Refresh Status</span>
        </button>
      </div>

      {/* Big 1-Click Antigravity Connection Card */}
      <section
        data-testid="antigravity-connection-card"
        className="glass-panel rounded-2xl border border-emerald-500/35 p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/80 pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-emerald-500/40 bg-emerald-500/15">
              <Plug className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-base font-bold text-white">Antigravity ↔ GPU Studio</h3>
                <span
                  data-testid="antigravity-status-badge"
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${connBadgeClass}`}
                >
                  {connLabel}
                </span>
              </div>
              {status && (
                <div className="mt-0.5 text-[11px] text-slate-400 tabular-mono">
                  Config: {status.config_path}
                  {status.other_servers_count > 0 &&
                    ` · ${status.other_servers_count} other server(s) preserved`}
                </div>
              )}
            </div>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            data-testid="mcp-install-btn"
            disabled={busyAction !== null}
            onClick={() => void handleInstall()}
            className="inline-flex items-center gap-2 rounded-xl border border-emerald-400/60 bg-gradient-to-r from-emerald-600/85 to-teal-600/85 px-5 py-2.5 text-xs font-bold text-white shadow-lg shadow-emerald-950/50 transition hover:from-emerald-500 hover:to-teal-500 disabled:opacity-50"
          >
            <CheckCircle2 className="h-4 w-4" />
            <span>
              {busyAction === "install"
                ? "Connecting & Testing…"
                : "1-Click Connect to Antigravity"}
            </span>
          </button>

          <button
            type="button"
            data-testid="mcp-toggle-btn"
            disabled={busyAction !== null || !status}
            onClick={() => void handleToggleBridge()}
            className={`inline-flex items-center gap-1.5 rounded-xl border px-4 py-2.5 text-xs font-bold transition disabled:opacity-50 ${
              status?.mcp_bridge_enabled
                ? "border-amber-500/45 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                : "border-emerald-500/45 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
            }`}
          >
            {status?.mcp_bridge_enabled ? (
              <>
                <PauseCircle className="h-4 w-4" />
                <span>
                  {busyAction === "toggle" ? "Pausing…" : "Pause Connection (Instant)"}
                </span>
              </>
            ) : (
              <>
                <PlayCircle className="h-4 w-4" />
                <span>{busyAction === "toggle" ? "Resuming…" : "Resume Connection"}</span>
              </>
            )}
          </button>

          <button
            type="button"
            data-testid="mcp-uninstall-btn"
            disabled={busyAction !== null}
            onClick={() => void handleUninstall()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs font-semibold text-rose-200 transition hover:bg-rose-500/20 disabled:opacity-50"
          >
            <Trash2 className="h-4 w-4" />
            <span>
              {busyAction === "uninstall"
                ? "Removing…"
                : "Disconnect & Remove from Antigravity"}
            </span>
          </button>
        </div>

        <p className="mt-3 text-xs leading-relaxed text-slate-400">
          After clicking Connect, reload Antigravity (or open{" "}
          <strong className="text-slate-200">Plugins → Installed → MCP Servers</strong> in
          Software Engineering layout) and your 6 GPU tools appear automatically.
        </p>

        {actionMessage && (
          <div
            data-testid="mcp-action-message"
            className="mt-3 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-2 text-xs text-emerald-100"
          >
            {actionMessage}
          </div>
        )}

        {configError && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {configError}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* Live MCP Handshake Self-Test Panel */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-sky-400" />
              <div>
                <h3 className="text-sm font-bold text-white">Live Loopback Handshake Self-Test</h3>
                <p className="text-[11px] text-slate-400">
                  Verifies all 6 GPU tools respond cleanly over stdio.
                </p>
              </div>
            </div>

            <button
              type="button"
              data-testid="run-mcp-self-test-btn"
              disabled={testing}
              onClick={handleRunSelfTest}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              <span>{testing ? "Running Handshake..." : "Run MCP Handshake Self-Test"}</span>
            </button>
          </div>

          {testError && (
            <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
              {testError}
            </div>
          )}

          {testResult ? (
            <div data-testid="mcp-self-test-result" className="mt-4 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/75 p-3.5">
                <div className="flex items-center gap-2">
                  {testResult.ok ? (
                    <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                  ) : (
                    <XCircle className="h-5 w-5 text-rose-400" />
                  )}
                  <div>
                    <div className="text-xs font-bold text-white">
                      {testResult.ok
                        ? "MCP HANDSHAKE VERIFIED — PASS"
                        : "MCP HANDSHAKE FAILED"}
                    </div>
                    <div className="text-[11px] text-slate-400 tabular-mono">
                      Server: {testResult.server_info?.name ?? "virtual-gpu-studio"}{" "}
                      {testResult.server_info?.version
                        ? `v${testResult.server_info.version}`
                        : ""}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2 text-[11px] tabular-mono">
                  <span
                    className={`rounded-full border px-2 py-0.5 font-bold ${
                      testResult.stdout_clean
                        ? "border-emerald-500/35 bg-emerald-500/15 text-emerald-300"
                        : "border-rose-500/45 bg-rose-500/15 text-rose-200"
                    }`}
                  >
                    stdout_clean: {String(testResult.stdout_clean)}
                  </span>
                  {testResult.latency_ms !== undefined && (
                    <span className="rounded-full border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 font-bold text-sky-200">
                      {testResult.latency_ms.toFixed(1)} ms
                    </span>
                  )}
                </div>
              </div>

              {testResult.error && (
                <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200 tabular-mono">
                  {testResult.error}
                </div>
              )}

              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Verified 6-Tool Surface ({testResult.tools.length} / {expectedTools.length})
                </div>
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {expectedTools.map((toolName) => {
                    const present = testResult.tools.includes(toolName);
                    return (
                      <div
                        key={toolName}
                        className={`flex items-center justify-between rounded-lg border px-3 py-2 text-xs tabular-mono ${
                          present
                            ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
                            : "border-rose-500/40 bg-rose-500/10 text-rose-200"
                        }`}
                      >
                        <span>{toolName}</span>
                        {present ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                        ) : (
                          <XCircle className="h-3.5 w-3.5 text-rose-400" />
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          ) : (
            <div className="mt-4 space-y-3">
              <div className="rounded-xl border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
                Click <strong>Run MCP Handshake Self-Test</strong> to verify{" "}
                <code className="tabular-mono">initialize</code>,{" "}
                <code className="tabular-mono">tools/list</code>, and clean JSON-RPC stdout over
                real stdio pipes.
              </div>
              <div className="grid grid-cols-2 gap-1.5 text-[11px] tabular-mono text-slate-400">
                {expectedTools.map((toolName) => (
                  <div
                    key={toolName}
                    className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-2.5 py-1.5"
                  >
                    {toolName}
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Collapsible Manual Setup (Copy-Paste) JSON Panel */}
        <section className="glass-panel rounded-2xl p-5">
          <button
            type="button"
            data-testid="toggle-manual-mcp-json-btn"
            onClick={() => setManualOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 text-left"
          >
            <div className="flex items-center gap-2">
              {manualOpen ? (
                <ChevronDown className="h-4 w-4 text-slate-400" />
              ) : (
                <ChevronRight className="h-4 w-4 text-slate-400" />
              )}
              <Plug className="h-4 w-4 text-emerald-400" />
              <div>
                <h3 className="text-sm font-bold text-white">Manual Setup (Copy-Paste)</h3>
                <p className="text-[11px] text-slate-400">
                  Uses resolved <code className="tabular-mono">.venv</code> Python &amp;{" "}
                  <code className="tabular-mono">{"${GPU_STUDIO_API_KEY}"}</code> placeholder.
                </p>
              </div>
            </div>
            <span className="text-[10px] font-semibold text-slate-400">
              {manualOpen ? "Hide" : "Show"}
            </span>
          </button>

          {manualOpen && config && (
            <div className="mt-4 space-y-3 border-t border-slate-800/80 pt-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex gap-2 text-[11px] tabular-mono">
                  <span className="rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1 text-emerald-300">
                    {config.transport}
                  </span>
                  <span
                    className={`rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1 font-bold ${
                      config.script_exists ? "text-emerald-300" : "text-rose-300"
                    }`}
                  >
                    {config.script_exists ? "FOUND ON DISK" : "MISSING"}
                  </span>
                </div>

                <button
                  type="button"
                  disabled={!jsonSnippet}
                  onClick={handleCopyJson}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-bold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-45"
                >
                  {copied ? (
                    <>
                      <Check className="h-3.5 w-3.5 text-emerald-300" />
                      <span>Copied JSON</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5" />
                      <span>Copy JSON</span>
                    </>
                  )}
                </button>
              </div>

              <pre
                data-testid="mcp-config-json"
                className="overflow-x-auto rounded-xl border border-slate-800 bg-[#05080d] p-4 text-xs leading-relaxed text-emerald-200 tabular-mono"
              >
                <code>{jsonSnippet}</code>
              </pre>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
