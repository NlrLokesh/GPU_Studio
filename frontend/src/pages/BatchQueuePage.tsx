import { useState } from "react";
import {
  AlertTriangle,
  Box,
  CheckCircle2,
  FileCode2,
  Layers,
  Play,
  ShieldAlert,
  Terminal,
  X,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type {
  FanoutRequest,
  FanoutResponse,
  Job,
  PrivacyLevel,
  Project,
  UiMode,
} from "../types/api";

interface BatchQueuePageProps {
  projects: Project[];
  uiMode?: UiMode;
  onRefresh: () => Promise<void>;
}

export function BatchQueuePage({ projects, uiMode = "engineer", onRefresh }: BatchQueuePageProps) {
  const isSimple = uiMode === "simple";
  // Blender 5.3.0 Fanout state
  const [fanoutProject, setFanoutProject] = useState<string>("3d-blender-studio");
  const [frameCount, setFrameCount] = useState<number>(4);
  const [estUsdPerShard, setEstUsdPerShard] = useState<string>("0.00");
  const [fanoutPrivacy, setFanoutPrivacy] = useState<PrivacyLevel>("PUBLIC");
  const [fanoutCommercial, setFanoutCommercial] = useState<boolean>(false);
  const [fanoutLoading, setFanoutLoading] = useState<boolean>(false);
  const [fanoutError, setFanoutError] = useState<string | null>(null);
  const [fanoutResponse, setFanoutResponse] = useState<FanoutResponse | null>(null);
  const [pendingPreview, setPendingPreview] = useState<{
    request: FanoutRequest;
    response: FanoutResponse;
  } | null>(null);

  // Kaggle Lane B state
  const [kaggleProject, setKaggleProject] = useState<string>("3d-blender-studio");
  const [kaggleSessionHours, setKaggleSessionHours] = useState<string>("1.0");
  const [kaggleScriptNote, setKaggleScriptNote] = useState<string>(
    "Non-commercial research render / fine-tune (zero tunnels)"
  );
  const [kaggleLoading, setKaggleLoading] = useState<boolean>(false);
  const [kaggleResult, setKaggleResult] = useState<Job | null>(null);
  const [kaggleError, setKaggleError] = useState<string | null>(null);

  // Colab MCP / .ipynb Exporter state
  const [colabMode, setColabMode] = useState<"ipynb_export" | "colab_mcp">("ipynb_export");
  const [checkpointTarget, setCheckpointTarget] = useState<"drive" | "b2_private" | "cloudflare_r2">("drive");
  const [colabPrompt, setColabPrompt] = useState<string>(
    "Export Telugu TTS / Blender checkpoint-safe notebook"
  );
  const [colabLoading, setColabLoading] = useState<boolean>(false);
  const [colabResult, setColabResult] = useState<Job | null>(null);
  const [colabError, setColabError] = useState<string | null>(null);

  const buildFanoutRequest = (confirmed: boolean): FanoutRequest => {
    const count = Math.max(1, Math.min(60, Math.floor(frameCount) || 1));
    const perShard = Math.max(0, Number(estUsdPerShard) || 0);
    return {
      project_id: fanoutProject,
      task_type: "BLENDER_RENDER",
      lane: "LANE_A",
      privacy_level: fanoutPrivacy,
      commercial_flag: fanoutCommercial,
      estimated_usd_per_shard: perShard,
      max_budget_usd_equiv: Math.max(0.5, Number((perShard * count + 0.25).toFixed(2))),
      fallback_policy: "FAILOVER_TO_LOCAL",
      shards: Array.from({ length: count }, (_, idx) => ({
        frame: idx + 1,
        blender_version: "5.3.0",
        scene: "studio_shot.blend",
      })),
      confirmed,
    };
  };

  const handleLaunchFanout = async (e: React.FormEvent) => {
    e.preventDefault();
    setFanoutError(null);
    setFanoutLoading(true);
    try {
      const req = buildFanoutRequest(false);
      const res = await apiClient.submitFanout(req);
      if (res.requires_confirmation || res.status === "PREVIEW_REQUIRED") {
        setPendingPreview({ request: req, response: res });
      } else {
        setFanoutResponse(res);
        await onRefresh();
      }
    } catch (err) {
      setFanoutError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Fanout failed."
      );
    } finally {
      setFanoutLoading(false);
    }
  };

  const handleConfirmPreview = async () => {
    if (!pendingPreview) return;
    setFanoutLoading(true);
    setFanoutError(null);
    try {
      const confirmedRes = await apiClient.submitFanout({
        ...pendingPreview.request,
        confirmed: true,
      });
      setPendingPreview(null);
      setFanoutResponse(confirmedRes);
      await onRefresh();
    } catch (err) {
      setFanoutError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Confirmed fanout failed."
      );
    } finally {
      setFanoutLoading(false);
    }
  };

  const handleLaunchKaggle = async (e: React.FormEvent) => {
    e.preventDefault();
    setKaggleError(null);
    setKaggleLoading(true);
    try {
      const hours = Math.max(0.25, Number(kaggleSessionHours) || 1.0);
      const job = await apiClient.submitJob({
        project_id: kaggleProject,
        lane: "LANE_B",
        task_type: "TRAIN_JOB",
        privacy_level: "PUBLIC",
        commercial_flag: false,
        fallback_policy: "STRICT_SINGLE_PROVIDER",
        required_provider_id: "kaggle",
        payload: {
          session_hours: hours,
          description: kaggleScriptNote,
          gpu_enabled: true,
        },
      });
      setKaggleResult(job);
      await onRefresh();
    } catch (err) {
      setKaggleError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Kaggle submission failed."
      );
    } finally {
      setKaggleLoading(false);
    }
  };

  const handleLaunchColab = async (e: React.FormEvent) => {
    e.preventDefault();
    setColabError(null);
    setColabLoading(true);
    try {
      const job = await apiClient.submitJob({
        project_id: "3d-blender-studio",
        lane: "LANE_B",
        task_type: "TRAIN_JOB",
        privacy_level: "PUBLIC",
        commercial_flag: false,
        fallback_policy: "STRICT_SINGLE_PROVIDER",
        required_provider_id: "colab",
        payload: {
          colab_mode: colabMode,
          checkpoint_target: checkpointTarget,
          checkpoint_interval_minutes: 15,
          description: colabPrompt,
        },
      });
      setColabResult(job);
      await onRefresh();
    } catch (err) {
      setColabError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Colab action failed."
      );
    } finally {
      setColabLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white">
          {isSimple ? "Batch & Blender Jobs" : "Parallel Batch Fan-Out & Lane B Workers"}
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          {isSimple
            ? "Render multiple Blender 5.3.0 frames at once, send personal Kaggle training jobs, or export Google Colab notebooks."
            : (
              <>
                Dispatch concurrent Blender 5.3.0 frame shards via{" "}
                <code className="text-emerald-300 tabular-mono">POST /v1/fanout</code>, submit
                non-commercial Kaggle batch kernels, or export ToS-compliant Colab notebooks.
              </>
            )}
        </p>
      </div>

      {/* Parallel Blender 5.3.0 Fan-Out Launcher */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <div className="flex items-center gap-2">
            <Box className="h-4 w-4 text-emerald-400" />
            <div>
              <h3 className="text-sm font-bold text-white">
                Blender 5.3.0 Parallel Frame Fan-Out (<span className="tabular-mono">/v1/fanout</span>)
              </h3>
              <p className="text-[11px] text-slate-400">
                Submits with <code className="tabular-mono">confirmed: false</code> first. Batches{" "}
                <strong className="text-amber-300">&gt; 10 shards</strong> or{" "}
                <strong className="text-amber-300">&gt; $1.00 equiv</strong> trigger a safety preview modal.
              </p>
            </div>
          </div>
          <span className="rounded-full border border-sky-500/35 bg-sky-500/15 px-2.5 py-0.5 text-[10px] font-bold text-sky-200 tabular-mono">
            PARALLEL_FANOUT
          </span>
        </div>

        <form onSubmit={handleLaunchFanout} className="mt-4 grid grid-cols-1 gap-3.5 md:grid-cols-5">
          <div>
            <label className="block text-[11px] font-semibold text-slate-300">Project</label>
            <select
              value={fanoutProject}
              onChange={(e) => setFanoutProject(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
            >
              {projects.map((p) => (
                <option key={p.project_id} value={p.project_id}>
                  {p.project_id}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-slate-300">
              Frame Shards (1–60)
            </label>
            <input
              type="number"
              min={1}
              max={60}
              value={frameCount}
              onChange={(e) => setFrameCount(Number(e.target.value))}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white tabular-mono outline-none focus:border-emerald-400"
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-slate-300">
              Est. USD Equiv / Shard
            </label>
            <input
              type="number"
              step="0.01"
              min="0"
              value={estUsdPerShard}
              onChange={(e) => setEstUsdPerShard(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white tabular-mono outline-none focus:border-emerald-400"
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-slate-300">Privacy</label>
            <select
              value={fanoutPrivacy}
              onChange={(e) => setFanoutPrivacy(e.target.value as PrivacyLevel)}
              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
            >
              <option value="PUBLIC">PUBLIC</option>
              <option value="INTERNAL">INTERNAL</option>
              <option value="PRIVATE_SENSITIVE">PRIVATE_SENSITIVE</option>
            </select>
          </div>

          <div className="flex flex-col justify-between gap-2">
            <label className="flex items-center gap-2 pt-1 text-xs text-slate-200">
              <input
                type="checkbox"
                checked={fanoutCommercial}
                onChange={(e) => setFanoutCommercial(e.target.checked)}
                className="accent-emerald-500"
              />
              <span>Commercial</span>
            </label>
            <button
              type="submit"
              disabled={fanoutLoading}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Layers className="h-3.5 w-3.5" />
              <span>{fanoutLoading ? "Dispatching..." : "Launch Fan-Out"}</span>
            </button>
          </div>
        </form>

        {fanoutError && (
          <div className="mt-3 rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
            {fanoutError}
          </div>
        )}

        {/* Fanout Results Grid + Ordered Frame Manifest */}
        {fanoutResponse && (
          <div className="mt-5 space-y-4 border-t border-slate-800/80 pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                <span className="text-xs font-bold text-white tabular-mono">
                  Batch {fanoutResponse.batch_id}
                </span>
                <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
                  {fanoutResponse.status}
                </span>
              </div>
              <div className="text-xs text-slate-300 tabular-mono">
                {fanoutResponse.shard_count} shards · Est. $
                {fanoutResponse.total_usd_equiv.toFixed(4)} equiv ·{" "}
                {fanoutResponse.failed_shard_count} failed
              </div>
            </div>

            {/* Per-Provider Shard Count Grid */}
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              {Object.entries(fanoutResponse.provider_shard_counts).map(([pid, count]) => (
                <div
                  key={pid}
                  className="rounded-xl border border-slate-800 bg-slate-950/70 p-3"
                >
                  <div className="text-[10px] uppercase text-slate-400 tabular-mono">{pid}</div>
                  <div className="mt-0.5 text-lg font-extrabold text-emerald-300 tabular-mono">
                    {count} <span className="text-xs font-normal text-slate-400">shards</span>
                  </div>
                </div>
              ))}
            </div>

            {/* Ordered Frame Manifest Table */}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                    <th className="py-2 pr-3">Shard #</th>
                    <th className="py-2 pr-3">Frame</th>
                    <th className="py-2 pr-3">Provider</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2">SHA-256 Checksum</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 tabular-mono">
                  {fanoutResponse.frame_manifest.map((entry) => (
                    <tr key={`${entry.shard_index}-${String(entry.job_id ?? "")}`}>
                      <td className="py-2 pr-3 text-slate-300">#{entry.shard_index}</td>
                      <td className="py-2 pr-3 font-semibold text-white">
                        {entry.frame !== undefined ? `Frame ${String(entry.frame)}` : "—"}
                      </td>
                      <td className="py-2 pr-3 text-emerald-300">
                        {entry.provider_id ?? "—"}
                      </td>
                      <td className="py-2 pr-3">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${
                            entry.status === "COMPLETED"
                              ? "border-emerald-500/35 bg-emerald-500/15 text-emerald-300"
                              : "border-rose-500/45 bg-rose-500/15 text-rose-200"
                          }`}
                        >
                          {String(entry.status ?? "UNKNOWN")}
                        </span>
                      </td>
                      <td className="py-2 text-[11px] text-sky-300 break-all">
                        {String(entry.sha256 ?? "—")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* Lane B Row: Kaggle + Colab */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {/* Kaggle Non-Commercial Submitter */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-amber-400" />
              <h3 className="text-sm font-bold text-white">
                Kaggle Non-Commercial Submitter (Lane B)
              </h3>
            </div>
            <span className="rounded border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 text-[10px] font-bold text-rose-200 tabular-mono">
              NON-COMMERCIAL ONLY
            </span>
          </div>

          <div className="mt-3 flex items-start gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-[11px] text-amber-100">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <span>
              <strong>Tunnel Ban Enforced:</strong> Reverse tunnels (<code>ngrok</code>,{" "}
              <code>cloudflared</code>, <code>localtunnel</code>) are statically scanned and
              hard-rejected before dispatch. Soft cap auto-stops at 27.0h / 30.0h rolling 7d.
            </span>
          </div>

          <form onSubmit={handleLaunchKaggle} className="mt-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-semibold text-slate-300">Project</label>
                <select
                  value={kaggleProject}
                  onChange={(e) => setKaggleProject(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  {projects.map((p) => (
                    <option key={p.project_id} value={p.project_id}>
                      {p.project_id}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-300">
                  Session Budget (Hours, max 12)
                </label>
                <input
                  type="number"
                  step="0.5"
                  min="0.5"
                  max="12"
                  value={kaggleSessionHours}
                  onChange={(e) => setKaggleSessionHours(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white tabular-mono outline-none focus:border-emerald-400"
                />
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-semibold text-slate-300">
                Kernel Workload Note
              </label>
              <input
                type="text"
                value={kaggleScriptNote}
                onChange={(e) => setKaggleScriptNote(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white outline-none focus:border-emerald-400"
              />
            </div>

            {kaggleError && (
              <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {kaggleError}
              </div>
            )}

            <button
              type="submit"
              disabled={kaggleLoading}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-amber-400/50 bg-amber-500/15 px-4 py-2 text-xs font-bold text-amber-100 transition hover:bg-amber-500/25 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              <span>{kaggleLoading ? "Submitting to Kaggle..." : "Submit Kaggle Batch Job"}</span>
            </button>
          </form>

          {kaggleResult && (
            <pre className="mt-3 max-h-44 overflow-auto rounded-lg border border-slate-800 bg-[#05080d] p-3 text-[11px] text-emerald-200 tabular-mono">
              {JSON.stringify(
                {
                  job_id: kaggleResult.job_id,
                  status: kaggleResult.status,
                  provider: kaggleResult.selected_provider_id,
                  error: kaggleResult.error_message,
                  result: kaggleResult.result,
                },
                null,
                2
              )}
            </pre>
          )}
        </section>

        {/* Colab MCP / .ipynb Exporter */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <FileCode2 className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-bold text-white">
                Colab MCP Bridge &amp; <span className="tabular-mono">.ipynb</span> Exporter
              </h3>
            </div>
            <span className="rounded border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
              nbformat v4.5
            </span>
          </div>

          <form onSubmit={handleLaunchColab} className="mt-4 space-y-3.5">
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setColabMode("ipynb_export")}
                className={`rounded-xl border px-3 py-2 text-xs font-bold transition ${
                  colabMode === "ipynb_export"
                    ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-100"
                    : "border-slate-800 bg-slate-950/70 text-slate-400 hover:text-slate-200"
                }`}
              >
                .ipynb Export (v4.5)
              </button>
              <button
                type="button"
                onClick={() => setColabMode("colab_mcp")}
                className={`rounded-xl border px-3 py-2 text-xs font-bold transition ${
                  colabMode === "colab_mcp"
                    ? "border-emerald-400/60 bg-emerald-500/20 text-emerald-100"
                    : "border-slate-800 bg-slate-950/70 text-slate-400 hover:text-slate-200"
                }`}
              >
                colab-mcp Bridge Check
              </button>
            </div>

            {colabMode === "ipynb_export" && (
              <div>
                <label className="block text-[11px] font-semibold text-slate-300">
                  Checkpoint Storage Target
                </label>
                <select
                  value={checkpointTarget}
                  onChange={(e) =>
                    setCheckpointTarget(
                      e.target.value as "drive" | "b2_private" | "cloudflare_r2"
                    )
                  }
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  <option value="drive">Google Drive (Mount /content/drive)</option>
                  <option value="b2_private">Backblaze B2 Private Vault</option>
                  <option value="cloudflare_r2">Cloudflare R2 Private Vault</option>
                </select>
              </div>
            )}

            <div>
              <label className="block text-[11px] font-semibold text-slate-300">
                Notebook / Bridge Task Description
              </label>
              <input
                type="text"
                value={colabPrompt}
                onChange={(e) => setColabPrompt(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white outline-none focus:border-emerald-400"
              />
            </div>

            {colabError && (
              <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {colabError}
              </div>
            )}

            <button
              type="submit"
              disabled={colabLoading}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              <span>
                {colabLoading
                  ? "Running Colab Adapter..."
                  : colabMode === "ipynb_export"
                    ? "Generate Verified .ipynb Notebook"
                    : "Probe Official colab-mcp Bridge"}
              </span>
            </button>
          </form>

          {colabResult && (
            <pre className="mt-3 max-h-44 overflow-auto rounded-lg border border-slate-800 bg-[#05080d] p-3 text-[11px] text-emerald-200 tabular-mono">
              {JSON.stringify(
                {
                  job_id: colabResult.job_id,
                  status: colabResult.status,
                  error: colabResult.error_message,
                  result: colabResult.result,
                },
                null,
                2
              )}
            </pre>
          )}
        </section>
      </div>

      {/* Confirmation Preview Modal for >10 shards or >$1.00 equiv */}
      {pendingPreview && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          data-testid="fanout-preview-modal"
        >
          <div className="glass-panel w-full max-w-md rounded-2xl border-amber-500/50 p-5 shadow-2xl">
            <div className="flex items-start justify-between gap-2 border-b border-slate-800 pb-3">
              <div className="flex items-center gap-2 text-amber-300">
                <ShieldAlert className="h-5 w-5" />
                <div>
                  <h3 className="text-sm font-bold text-white">Batch Confirmation Preview</h3>
                  <p className="text-[11px] text-amber-200/80">PREVIEW_REQUIRED Safety Gate</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setPendingPreview(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-4 space-y-3 text-xs">
              <p className="text-slate-300">
                {pendingPreview.response.confirmation_reason ??
                  "This parallel fan-out exceeds the auto-dispatch threshold (> 10 shards or > $1.00 equiv)."}
              </p>
              <div className="grid grid-cols-2 gap-3 rounded-xl border border-slate-800 bg-slate-950/70 p-3 tabular-mono">
                <div>
                  <div className="text-[10px] uppercase text-slate-400">Shard Count</div>
                  <div className="mt-0.5 text-base font-bold text-white">
                    {pendingPreview.response.shard_count} shards
                  </div>
                </div>
                <div>
                  <div className="text-[10px] uppercase text-slate-400">Estimated USD Equiv</div>
                  <div className="mt-0.5 text-base font-bold text-amber-300">
                    ${pendingPreview.response.estimated_usd_equiv.toFixed(2)}
                  </div>
                </div>
              </div>
            </div>

            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setPendingPreview(null)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={fanoutLoading}
                onClick={handleConfirmPreview}
                className="rounded-lg border border-emerald-400/60 bg-emerald-500/25 px-4 py-2 text-xs font-bold text-emerald-100 hover:bg-emerald-500/35 disabled:opacity-50"
              >
                {fanoutLoading ? "Dispatching..." : "Confirm & Dispatch"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
