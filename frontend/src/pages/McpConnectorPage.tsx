import { useCallback, useEffect, useState } from "react";
import {
  Check,
  CheckCircle2,
  Copy,
  Play,
  Plug,
  RefreshCw,
  Terminal,
  XCircle,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { McpConfigResponse, McpSelfTestResponse } from "../types/api";
import { copyTextToClipboard } from "../utils/format";

export function McpConnectorPage() {
  const [config, setConfig] = useState<McpConfigResponse | null>(null);
  const [loadingConfig, setLoadingConfig] = useState<boolean>(true);
  const [configError, setConfigError] = useState<string | null>(null);

  const [testing, setTesting] = useState<boolean>(false);
  const [testResult, setTestResult] = useState<McpSelfTestResponse | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  const loadConfig = useCallback(async () => {
    setLoadingConfig(true);
    setConfigError(null);
    try {
      const data = await apiClient.getMcpConfig();
      setConfig(data);
    } catch (err) {
      setConfigError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to load MCP config."
      );
    } finally {
      setLoadingConfig(false);
    }
  }, []);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  const jsonSnippet = config ? JSON.stringify(config.mcp_config, null, 2) : "";

  const handleCopyJson = async () => {
    if (!jsonSnippet) return;
    const ok = await copyTextToClipboard(jsonSnippet);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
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

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">Antigravity MCP Connector (Stdio)</h2>
          <p className="mt-0.5 text-xs text-slate-400">
            Zero-secret copy-paste <code className="text-emerald-300 tabular-mono">mcp_config.json</code>{" "}
            and live subprocess JSON-RPC 2.0 handshake verification.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadConfig()}
          disabled={loadingConfig}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-emerald-500/40"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loadingConfig ? "animate-spin" : ""}`} />
          <span>Reload Paths</span>
        </button>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* Live mcp_config.json Panel */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Plug className="h-4 w-4 text-emerald-400" />
              <div>
                <h3 className="text-sm font-bold text-white">Antigravity mcp_config.json</h3>
                <p className="text-[11px] text-slate-400">
                  Uses resolved <code className="tabular-mono">.venv</code> Python executable &amp;{" "}
                  <code className="tabular-mono">{"${GPU_STUDIO_API_KEY}"}</code> placeholder.
                </p>
              </div>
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

          {configError && (
            <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
              {configError}
            </div>
          )}

          {config && (
            <div className="mt-4 space-y-3">
              <div className="grid grid-cols-2 gap-2.5 text-[11px] tabular-mono">
                <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                  <div className="text-[10px] uppercase text-slate-400">Transport</div>
                  <div className="mt-0.5 font-bold text-emerald-300">{config.transport}</div>
                </div>
                <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5">
                  <div className="text-[10px] uppercase text-slate-400">MCP Script Status</div>
                  <div
                    className={`mt-0.5 font-bold ${
                      config.script_exists ? "text-emerald-300" : "text-rose-300"
                    }`}
                  >
                    {config.script_exists ? "FOUND ON DISK" : "MISSING"}
                  </div>
                </div>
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

        {/* Live MCP Handshake Self-Test Panel */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-sky-400" />
              <div>
                <h3 className="text-sm font-bold text-white">Live Loopback Handshake Self-Test</h3>
                <p className="text-[11px] text-slate-400">
                  Spawns <code className="tabular-mono">studio_gpu_mcp.py</code> over real stdio
                  pipes (<code className="tabular-mono">POST /v1/mcp/self-test</code>).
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
      </div>
    </div>
  );
}
