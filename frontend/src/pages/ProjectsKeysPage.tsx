import { useCallback, useEffect, useState } from "react";
import {
  Check,
  Code2,
  Copy,
  FolderKey,
  KeyRound,
  Plus,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { Project, ProjectKey, ProjectKeyCreated } from "../types/api";
import { copyTextToClipboard, formatTimestamp } from "../utils/format";

interface ProjectsKeysPageProps {
  projects: Project[];
  onRefresh: () => Promise<void>;
}

const AVAILABLE_SCOPES = ["jobs:submit", "jobs:read", "fanout:submit", "vault:read"];

const SDK_SNIPPETS = [
  {
    id: "telugu_voice",
    filename: "sdk/examples/telugu_voice_example.py",
    lang: "Python · Telugu Voice Studio (PRIVATE_SENSITIVE)",
    code: `from gpu_studio_sdk import GpuStudioClient

with GpuStudioClient() as studio:
    job = studio.run_inference(
        project_id="telugu-voice-studio",
        task_type="TTS_INFER",
        payload={"text": "నమస్కారం! వర్చువల్ GPU స్టూడియో సిద్ధంగా ఉంది.", "voice": "te-IN-standard"},
        privacy_level="PRIVATE_SENSITIVE",
    )
    print(job.job_id, job.status, job.selected_provider_id)`,
  },
  {
    id: "blender_fanout",
    filename: "sdk/examples/blender_fanout_example.py",
    lang: "Python · 3D Blender 5.3.0 Parallel Fan-Out",
    code: `from gpu_studio_sdk import GpuStudioClient

with GpuStudioClient() as studio:
    batch = studio.fanout_batch(
        project_id="3d-blender-studio",
        task_type="BLENDER_RENDER",
        shards=[{"frame": i, "blender_version": "5.3.0"} for i in range(1, 5)],
        confirmed=True,
    )
    print(batch.batch_id, batch.status, batch.shard_count)`,
  },
  {
    id: "waveback",
    filename: "sdk/examples/waveback_example.ts",
    lang: "TypeScript · Wave Back Fast Inference",
    code: `import { GpuStudioClient } from "../ts/src/index.ts";

const studio = new GpuStudioClient();
const job = await studio.runInference({
  projectId: "wave-back",
  taskType: "LLM_FAST",
  payload: { prompt: "Summarize latest Wave Back acoustic signal quality." },
});
console.log(job.job_id, job.status, job.selected_provider_id);`,
  },
];

export function ProjectsKeysPage({ projects, onRefresh }: ProjectsKeysPageProps) {
  const [selectedProjectId, setSelectedProjectId] = useState<string>(
    projects[0]?.project_id ?? "telugu-voice-studio"
  );
  const [keys, setKeys] = useState<ProjectKey[]>([]);
  const [loadingKeys, setLoadingKeys] = useState<boolean>(false);
  const [label, setLabel] = useState<string>("");
  const [selectedScopes, setSelectedScopes] = useState<string[]>(["jobs:submit", "jobs:read"]);
  const [creating, setCreating] = useState<boolean>(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [newlyCreatedKey, setNewlyCreatedKey] = useState<ProjectKeyCreated | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  useEffect(() => {
    if (projects.length > 0 && !projects.some((p) => p.project_id === selectedProjectId)) {
      setSelectedProjectId(projects[0].project_id);
    }
  }, [projects, selectedProjectId]);

  const loadKeys = useCallback(async (projectId: string) => {
    if (!projectId) return;
    setLoadingKeys(true);
    setError(null);
    try {
      const list = await apiClient.listProjectKeys(projectId);
      setKeys(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load project API keys.");
    } finally {
      setLoadingKeys(false);
    }
  }, []);

  useEffect(() => {
    void loadKeys(selectedProjectId);
  }, [selectedProjectId, loadKeys]);

  const handleCopy = async (id: string, text: string) => {
    const ok = await copyTextToClipboard(text);
    if (ok) {
      setCopiedId(id);
      window.setTimeout(() => setCopiedId((curr) => (curr === id ? null : curr)), 2000);
    }
  };

  const toggleScope = (scope: string) => {
    setSelectedScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope]
    );
  };

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!label.trim()) {
      setError("Enter a key label (e.g., local-dev-worker).");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      const created = await apiClient.createProjectKey(selectedProjectId, {
        label: label.trim(),
        scopes: selectedScopes.length > 0 ? selectedScopes : ["jobs:submit", "jobs:read"],
      });
      setNewlyCreatedKey(created);
      setLabel("");
      await Promise.all([loadKeys(selectedProjectId), onRefresh()]);
    } catch (err) {
      setError(err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to create key.");
    } finally {
      setCreating(false);
    }
  };

  const handleRevokeKey = async (keyId: string) => {
    setRevokingId(keyId);
    setError(null);
    try {
      await apiClient.revokeProjectKey(selectedProjectId, keyId);
      await Promise.all([loadKeys(selectedProjectId), onRefresh()]);
    } catch (err) {
      setError(err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to revoke key.");
    } finally {
      setRevokingId(null);
    }
  };

  const activeProject = projects.find((p) => p.project_id === selectedProjectId) ?? null;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white">Projects & SHA-256 API Key Vault</h2>
        <p className="mt-0.5 text-xs text-slate-400">
          Every project enforces default commercial and privacy guardrails. Issued API keys are
          hashed with SHA-256 in SQLite—plaintext is displayed exactly once on creation.
        </p>
      </div>

      {/* Project Selector Cards */}
      <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
        {projects.map((project) => {
          const selected = project.project_id === selectedProjectId;
          return (
            <button
              key={project.project_id}
              type="button"
              onClick={() => {
                setSelectedProjectId(project.project_id);
                setNewlyCreatedKey(null);
              }}
              className={`glass-panel rounded-2xl p-4 text-left transition ${
                selected
                  ? "border-emerald-500/60 bg-emerald-500/10 shadow-[0_0_24px_rgba(16,185,129,0.12)]"
                  : "hover:border-slate-700"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <FolderKey className="h-4 w-4 text-emerald-400" />
                    <span className="text-sm font-bold text-white">{project.name}</span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-400 tabular-mono">
                    {project.project_id}
                  </div>
                </div>
                <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300 tabular-mono">
                  {project.active_key_count} keys
                </span>
              </div>

              <div className="mt-3 flex flex-wrap gap-1.5 text-[10px] tabular-mono">
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    project.default_commercial
                      ? "border-sky-500/35 bg-sky-500/10 text-sky-200"
                      : "border-slate-700 bg-slate-900 text-slate-300"
                  }`}
                >
                  {project.default_commercial ? "COMMERCIAL" : "NON-COMMERCIAL"}
                </span>
                <span
                  className={`rounded border px-1.5 py-0.5 ${
                    project.default_privacy === "PRIVATE_SENSITIVE"
                      ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                      : "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                  }`}
                >
                  {project.default_privacy}
                </span>
              </div>

              <div className="mt-3 flex items-center justify-between border-t border-slate-800/80 pt-2 text-[11px] text-slate-400 tabular-mono">
                <span>Daily Cap: ${project.daily_usd_equiv_cap.toFixed(2)}</span>
                <span>RPM: {project.rpm_limit}/min</span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Create Key + Active Key Table */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        {/* Create Key Form */}
        <section className="glass-panel rounded-2xl p-5">
          <div className="flex items-center gap-2 text-emerald-300">
            <KeyRound className="h-4 w-4" />
            <h3 className="text-sm font-bold text-white">
              Issue Scoped Key —{" "}
              <span className="text-emerald-300 tabular-mono">
                {activeProject?.project_id ?? selectedProjectId}
              </span>
            </h3>
          </div>

          <form onSubmit={handleCreateKey} className="mt-4 space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-300">Key Label</label>
              <input
                type="text"
                required
                placeholder="e.g., antigravity-local-agent"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white outline-none focus:border-emerald-400"
              />
            </div>

            <div>
              <div className="text-xs font-semibold text-slate-300">Allowed Scopes</div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {AVAILABLE_SCOPES.map((scope) => {
                  const checked = selectedScopes.includes(scope);
                  return (
                    <label
                      key={scope}
                      className={`flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-2 text-[11px] tabular-mono ${
                        checked
                          ? "border-emerald-500/45 bg-emerald-500/10 text-emerald-200"
                          : "border-slate-800 bg-slate-950/70 text-slate-400"
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleScope(scope)}
                        className="accent-emerald-500"
                      />
                      <span>{scope}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            {error && (
              <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={creating}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2.5 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Plus className="h-4 w-4" />
              <span>{creating ? "Generating SHA-256 Key..." : "Generate Project API Key"}</span>
            </button>
          </form>

          {/* One-Time Raw Key Reveal Box */}
          {newlyCreatedKey && (
            <div
              data-testid="one-time-api-key-box"
              className="mt-4 rounded-xl border border-amber-400/55 bg-amber-500/15 p-3.5"
            >
              <div className="flex items-center gap-1.5 text-xs font-bold text-amber-200">
                <ShieldAlert className="h-4 w-4 shrink-0 text-amber-300" />
                <span>Copy Now — Shown Once (SHA-256 Only in DB)</span>
              </div>
              <div className="mt-2 flex items-center justify-between gap-2 rounded-lg border border-amber-400/30 bg-slate-950/90 px-2.5 py-2">
                <code className="overflow-x-auto text-[11px] font-bold text-emerald-300 tabular-mono">
                  {newlyCreatedKey.raw_api_key}
                </code>
                <button
                  type="button"
                  onClick={() => handleCopy("new-key", newlyCreatedKey.raw_api_key)}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:border-emerald-400"
                >
                  {copiedId === "new-key" ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      <span>Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      <span>Copy</span>
                    </>
                  )}
                </button>
              </div>
              <p className="mt-1.5 text-[10px] text-amber-100/80">
                The backend stores only the SHA-256 digest of this token. You will never be able
                to retrieve the raw key again after leaving this panel.
              </p>
            </div>
          )}
        </section>

        {/* Issued Keys Table */}
        <section className="glass-panel rounded-2xl p-5 xl:col-span-2">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div>
              <h3 className="text-sm font-bold text-white">
                Issued Keys for{" "}
                <span className="text-emerald-300 tabular-mono">{selectedProjectId}</span>
              </h3>
              <p className="text-[11px] text-slate-400">
                Revoking a key immediately invalidates it in the FastAPI auth middleware.
              </p>
            </div>
            <span className="rounded-md bg-slate-900 px-2 py-0.5 text-[10px] text-slate-400 tabular-mono">
              {loadingKeys ? "Loading..." : `${keys.length} total`}
            </span>
          </div>

          <div className="mt-3 overflow-x-auto">
            {keys.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-800 py-8 text-center text-xs text-slate-400">
                No keys issued for <span className="tabular-mono">{selectedProjectId}</span> yet.
                Generate one using the form on the left.
              </div>
            ) : (
              <table className="w-full min-w-[580px] border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase tracking-wider text-slate-400">
                    <th className="py-2 pr-3">Label</th>
                    <th className="py-2 pr-3">Key Prefix</th>
                    <th className="py-2 pr-3">Scopes</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 pr-3">Created</th>
                    <th className="py-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {keys.map((key) => (
                    <tr key={key.key_id} className="hover:bg-slate-900/40">
                      <td className="py-2.5 pr-3 font-semibold text-slate-100">{key.label}</td>
                      <td className="py-2.5 pr-3 text-emerald-300 tabular-mono">
                        {key.key_prefix}•••
                      </td>
                      <td className="py-2.5 pr-3">
                        <div className="flex flex-wrap gap-1">
                          {key.scopes.map((s) => (
                            <span
                              key={s}
                              className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300 tabular-mono"
                            >
                              {s}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="py-2.5 pr-3">
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-mono ${
                            key.revoked
                              ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                              : "border-emerald-500/35 bg-emerald-500/15 text-emerald-300"
                          }`}
                        >
                          {key.revoked ? "REVOKED" : "ACTIVE"}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 text-[11px] text-slate-400 tabular-mono">
                        {formatTimestamp(key.created_at)}
                      </td>
                      <td className="py-2.5 text-right">
                        <button
                          type="button"
                          disabled={key.revoked || revokingId === key.key_id}
                          onClick={() => handleRevokeKey(key.key_id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1 text-[11px] font-semibold text-rose-200 transition hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-35"
                        >
                          <Trash2 className="h-3 w-3" />
                          <span>{revokingId === key.key_id ? "Revoking..." : "Revoke"}</span>
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </div>

      {/* 5-Line Copy-Ready SDK Snippets */}
      <section className="glass-panel rounded-2xl p-5">
        <div className="flex items-center gap-2 border-b border-slate-800/80 pb-3">
          <Code2 className="h-4 w-4 text-emerald-400" />
          <div>
            <h3 className="text-sm font-bold text-white">5-Line Client SDK Examples</h3>
            <p className="text-[11px] text-slate-400">
              Set <code className="text-emerald-300 tabular-mono">GPU_STUDIO_API_KEY</code> in your
              environment and run any project workflow in 5 lines.
            </p>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-3">
          {SDK_SNIPPETS.map((snippet) => (
            <div
              key={snippet.id}
              className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-950/80 p-3.5"
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-bold text-slate-100">{snippet.lang}</div>
                    <div className="text-[10px] text-slate-400 tabular-mono">
                      {snippet.filename}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleCopy(snippet.id, snippet.code)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[10px] font-semibold text-slate-200 transition hover:border-emerald-400"
                  >
                    {copiedId === snippet.id ? (
                      <>
                        <Check className="h-3 w-3 text-emerald-400" />
                        <span>Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                </div>
                <pre className="mt-3 overflow-x-auto rounded-lg border border-slate-800/80 bg-[#05080d] p-3 text-[11px] leading-relaxed text-emerald-200/95 tabular-mono">
                  <code>{snippet.code}</code>
                </pre>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
