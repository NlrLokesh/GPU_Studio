import { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  FolderKey,
  Globe,
  KeyRound,
  Plus,
  ShieldAlert,
  Sparkles,
  Trash2,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import { ConnectAppModal } from "../components/ConnectAppModal";
import type {
  Project,
  ProjectCreatedResponse,
  ProjectKey,
  ProjectKeyCreated,
  UiMode,
} from "../types/api";
import { copyTextToClipboard, formatTimestamp } from "../utils/format";

interface ProjectsKeysPageProps {
  projects: Project[];
  uiMode: UiMode;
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

function recommendTaskType(project: Project): string {
  switch (project.project_type) {
    case "VOICE_APP":
      return "TTS_INFER";
    case "BLENDER_3D":
      return "BLENDER_RENDER";
    default:
      return "LLM_FAST";
  }
}

function buildAntigravityPrompt(project: Project): string {
  const taskType = recommendTaskType(project);
  const privacy = project.default_privacy;
  const commercial = project.default_commercial ? "true" : "false";
  return [
    `Connect this app ("${project.name}") to my local Virtual GPU Studio gateway.`,
    `- Gateway URL: http://127.0.0.1:8787`,
    `- Project ID: ${project.project_id}`,
    `- Task type: ${taskType}`,
    `- Privacy level: ${privacy}`,
    `- Commercial app: ${commercial}`,
    `- Store the API key in .env as GPU_STUDIO_API_KEY (never hardcode keys in source files).`,
    ``,
    `Create a small helper function that sends POST http://127.0.0.1:8787/v1/jobs with header`,
    `"Authorization: Bearer ${"${GPU_STUDIO_API_KEY}"}" and JSON body:`,
    `{ "project_id": "${project.project_id}", "task_type": "${taskType}", "privacy_level": "${privacy}", "commercial_flag": ${commercial}, "payload": { ... } }`,
    `and handle 403 PROJECT_DISCONNECTED gracefully with a friendly message.`,
  ].join("\n");
}

function buildJsSnippet(project: Project): string {
  const taskType = recommendTaskType(project);
  return `# .env (add to .gitignore!)
GPU_STUDIO_URL=http://127.0.0.1:8787
GPU_STUDIO_API_KEY=your_key_here

// JavaScript / React / Next.js / Vite (zero dependencies)
const res = await fetch("http://127.0.0.1:8787/v1/jobs", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": \`Bearer \${process.env.GPU_STUDIO_API_KEY}\`,
  },
  body: JSON.stringify({
    project_id: "${project.project_id}",
    task_type: "${taskType}",
    privacy_level: "${project.default_privacy}",
    commercial_flag: ${project.default_commercial ? "true" : "false"},
    payload: { prompt: "Hello from ${project.name}" },
  }),
});
const job = await res.json();
console.log(job.job_id, job.status, job.selected_provider_id);`;
}

function buildPySnippet(project: Project): string {
  const taskType = recommendTaskType(project);
  return `# .env (add to .gitignore!)
GPU_STUDIO_URL=http://127.0.0.1:8787
GPU_STUDIO_API_KEY=your_key_here

# Python (5 lines)
from gpu_studio_sdk import GpuStudioClient

with GpuStudioClient() as studio:
    job = studio.run_inference(
        project_id="${project.project_id}",
        task_type="${taskType}",
        payload={"prompt": "Hello from ${project.name}"},
        privacy_level="${project.default_privacy}",
    )
    print(job.job_id, job.status, job.selected_provider_id)`;
}

export function ProjectsKeysPage({ projects, uiMode, onRefresh }: ProjectsKeysPageProps) {
  const isSimple = uiMode === "simple";
  const [selectedProjectId, setSelectedProjectId] = useState<string>(
    projects[0]?.project_id ?? ""
  );
  const [showCreateModal, setShowCreateModal] = useState<boolean>(false);
  const [connectTab, setConnectTab] = useState<"prompt" | "js" | "py">("prompt");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [busyProjectId, setBusyProjectId] = useState<string | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState<boolean>(!isSimple);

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
    setAdvancedOpen(!isSimple);
  }, [isSimple]);

  useEffect(() => {
    if (projects.length > 0 && !projects.some((p) => p.project_id === selectedProjectId)) {
      setSelectedProjectId(projects[0].project_id);
    } else if (projects.length === 0) {
      setSelectedProjectId("");
    }
  }, [projects, selectedProjectId]);

  const loadKeys = useCallback(async (projectId: string) => {
    if (!projectId) {
      setKeys([]);
      return;
    }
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
    if (!selectedProjectId) return;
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
    if (!selectedProjectId) return;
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

  const handleToggleProjectActive = async (project: Project) => {
    setBusyProjectId(project.project_id);
    setError(null);
    try {
      await apiClient.updateProject(project.project_id, { active: !project.active });
      await onRefresh();
    } catch (err) {
      setError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to update app."
      );
    } finally {
      setBusyProjectId(null);
    }
  };

  const handleDeleteProject = async (projectId: string) => {
    setBusyProjectId(projectId);
    setError(null);
    try {
      await apiClient.deleteProject(projectId);
      setConfirmDeleteId(null);
      if (selectedProjectId === projectId) {
        setNewlyCreatedKey(null);
      }
      await onRefresh();
    } catch (err) {
      setError(
        err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Failed to delete app."
      );
    } finally {
      setBusyProjectId(null);
    }
  };

  const handleAppCreated = async (created: ProjectCreatedResponse) => {
    await onRefresh();
    setSelectedProjectId(created.project.project_id);
    setNewlyCreatedKey(created.api_key);
    setConnectTab("prompt");
    await loadKeys(created.project.project_id);
  };

  const activeProject = projects.find((p) => p.project_id === selectedProjectId) ?? null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">
            {isSimple ? "My Websites & Apps" : "Projects & SHA-256 API Key Vault"}
          </h2>
          <p className="mt-0.5 text-xs text-slate-400">
            {isSimple
              ? "Add any website (like a Voice Copy Website), turn connections ON or OFF in 1 click, or copy an Antigravity prompt to wire it up automatically."
              : "Every project enforces default commercial and privacy guardrails. Issued API keys are hashed with SHA-256 in SQLite—plaintext is displayed exactly once on creation."}
          </p>
        </div>

        <button
          type="button"
          data-testid="open-connect-app-btn"
          onClick={() => setShowCreateModal(true)}
          className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-400/55 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 shadow-lg shadow-emerald-950/30 transition hover:bg-emerald-500/30"
        >
          <Plus className="h-4 w-4" />
          <span>+ Connect New Website / App</span>
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* One-Time Raw Key Reveal Box (Always visible when newly created) */}
      {newlyCreatedKey && (
        <div
          data-testid="one-time-api-key-box"
          className="rounded-xl border border-amber-400/55 bg-amber-500/15 p-4"
        >
          <div className="flex items-center gap-1.5 text-xs font-bold text-amber-200">
            <ShieldAlert className="h-4 w-4 shrink-0 text-amber-300" />
            <span>Copy Your New API Key Now — Shown Once (SHA-256 Only in DB)</span>
          </div>
          <div className="mt-2 flex items-center justify-between gap-2 rounded-lg border border-amber-400/30 bg-slate-950/90 px-3 py-2">
            <code className="overflow-x-auto text-[11px] font-bold text-emerald-300 tabular-mono">
              {newlyCreatedKey.raw_api_key}
            </code>
            <button
              type="button"
              onClick={() => handleCopy("new-key", newlyCreatedKey.raw_api_key)}
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[10px] font-semibold text-slate-200 hover:border-emerald-400"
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
          <p className="mt-1.5 text-[11px] text-amber-100/85">
            Save this in your website&apos;s <code className="tabular-mono">.env</code> file as{" "}
            <code className="tabular-mono">GPU_STUDIO_API_KEY</code>. The backend keeps only a
            SHA-256 hash and cannot show this token again later.
          </p>
        </div>
      )}

      {/* Project Selector Cards / Empty State */}
      {projects.length === 0 ? (
        <section className="glass-panel rounded-2xl border border-dashed border-slate-700 p-10 text-center">
          <Globe className="mx-auto h-8 w-8 text-slate-500" />
          <h3 className="mt-3 text-sm font-bold text-white">No websites or apps connected yet</h3>
          <p className="mt-1 text-xs text-slate-400">
            Click <strong>+ Connect New Website / App</strong> to connect your own app in seconds.
          </p>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
          {projects.map((project) => {
            const selected = project.project_id === selectedProjectId;
            const busy = busyProjectId === project.project_id;
            const confirmingDelete = confirmDeleteId === project.project_id;

            return (
              <article
                key={project.project_id}
                data-testid={`project-card-${project.project_id}`}
                onClick={() => {
                  if (selectedProjectId !== project.project_id) {
                    setSelectedProjectId(project.project_id);
                    setNewlyCreatedKey(null);
                  }
                }}
                className={`glass-panel flex cursor-pointer flex-col justify-between rounded-2xl p-4 text-left transition ${
                  selected
                    ? "border-emerald-500/60 bg-emerald-500/10 shadow-[0_0_24px_rgba(16,185,129,0.12)]"
                    : "hover:border-slate-700"
                }`}
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <FolderKey className="h-4 w-4 text-emerald-400" />
                        <span className="text-sm font-bold text-white">{project.name}</span>
                        {project.is_sample && (
                          <span className="rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[9px] font-bold uppercase text-sky-200">
                            Sample Template
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-400 tabular-mono">
                        {project.project_id}
                      </div>
                    </div>

                    <button
                      type="button"
                      data-testid={`toggle-project-${project.project_id}`}
                      disabled={busy}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleToggleProjectActive(project);
                      }}
                      className={`shrink-0 rounded-full border px-2.5 py-0.5 text-[10px] font-bold transition disabled:opacity-50 ${
                        project.active
                          ? "border-emerald-500/45 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30"
                          : "border-rose-500/45 bg-rose-500/15 text-rose-200 hover:bg-rose-500/25"
                      }`}
                    >
                      {project.active ? "Connected" : "Disconnected"}
                    </button>
                  </div>

                  <div className="mt-3 flex flex-wrap gap-1.5 text-[10px]">
                    <span
                      className={`rounded border px-1.5 py-0.5 ${
                        project.default_commercial
                          ? "border-sky-500/35 bg-sky-500/10 text-sky-200"
                          : "border-slate-700 bg-slate-900 text-slate-300"
                      }`}
                    >
                      {isSimple
                        ? project.default_commercial
                          ? "Business / Commercial"
                          : "Personal / Non-Commercial"
                        : project.default_commercial
                          ? "COMMERCIAL"
                          : "NON-COMMERCIAL"}
                    </span>
                    <span
                      className={`rounded border px-1.5 py-0.5 ${
                        project.default_privacy === "PRIVATE_SENSITIVE"
                          ? "border-amber-500/40 bg-amber-500/10 text-amber-200"
                          : "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                      }`}
                    >
                      {isSimple
                        ? project.default_privacy === "PRIVATE_SENSITIVE"
                          ? "Private Mode"
                          : "Public Data"
                        : project.default_privacy}
                    </span>
                  </div>

                  {project.local_origin && (
                    <div className="mt-2 text-[10px] text-sky-300 tabular-mono">
                      Local URL: {project.local_origin}
                    </div>
                  )}
                </div>

                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2.5 text-[11px] text-slate-400">
                  <span className="tabular-mono">
                    {project.active_key_count} keys
                    {!isSimple && ` · Cap $${project.daily_usd_equiv_cap.toFixed(2)}`}
                  </span>

                  <div
                    className="flex items-center gap-1.5"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {project.is_sample && (
                      <button
                        type="button"
                        data-testid={`remove-sample-${project.project_id}`}
                        disabled={busy}
                        onClick={() => void handleDeleteProject(project.project_id)}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] font-semibold text-slate-300 hover:border-rose-500/45 hover:text-rose-200 disabled:opacity-50"
                      >
                        <Trash2 className="h-3 w-3" />
                        <span>Remove Sample</span>
                      </button>
                    )}

                    {!project.is_sample && !confirmingDelete && (
                      <button
                        type="button"
                        data-testid={`delete-project-${project.project_id}`}
                        disabled={busy}
                        onClick={() => setConfirmDeleteId(project.project_id)}
                        className="inline-flex items-center gap-1 rounded-md border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[10px] font-semibold text-rose-200 hover:bg-rose-500/20 disabled:opacity-50"
                      >
                        <Trash2 className="h-3 w-3" />
                        <span>Remove</span>
                      </button>
                    )}

                    {!project.is_sample && confirmingDelete && (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleDeleteProject(project.project_id)}
                          className="rounded-md border border-rose-400 bg-rose-600/80 px-2 py-1 text-[10px] font-bold text-white"
                        >
                          Confirm
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(null)}
                          className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] text-slate-300"
                        >
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* How to Connect This Website Drawer (3 Easy Tabs) */}
      {activeProject && (
        <section
          data-testid="connect-website-drawer"
          className="glass-panel rounded-2xl border border-emerald-500/30 p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-emerald-400" />
              <div>
                <h3 className="text-sm font-bold text-white">
                  How to Connect &ldquo;{activeProject.name}&rdquo;
                </h3>
                <p className="text-[11px] text-slate-400">
                  Zero secrets hardcoded — copy the Antigravity prompt or snippet below.
                </p>
              </div>
            </div>

            <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[11px] font-semibold">
              <button
                type="button"
                data-testid="tab-connect-prompt"
                onClick={() => setConnectTab("prompt")}
                className={`rounded-md px-2.5 py-1 transition ${
                  connectTab === "prompt"
                    ? "bg-emerald-500/20 text-emerald-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Easiest: Copy Prompt for Antigravity
              </button>
              <button
                type="button"
                data-testid="tab-connect-js"
                onClick={() => setConnectTab("js")}
                className={`rounded-md px-2.5 py-1 transition ${
                  connectTab === "js"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                JavaScript / Website
              </button>
              <button
                type="button"
                data-testid="tab-connect-py"
                onClick={() => setConnectTab("py")}
                className={`rounded-md px-2.5 py-1 transition ${
                  connectTab === "py"
                    ? "bg-sky-500/20 text-sky-200"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                Python App
              </button>
            </div>
          </div>

          {(() => {
            const snippetText =
              connectTab === "prompt"
                ? buildAntigravityPrompt(activeProject)
                : connectTab === "js"
                  ? buildJsSnippet(activeProject)
                  : buildPySnippet(activeProject);
            const copyKey = `drawer-${connectTab}-${activeProject.project_id}`;
            return (
              <div className="mt-4">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-300">
                    {connectTab === "prompt"
                      ? "Open Antigravity in your website folder, paste this 1 prompt, and let Antigravity wire everything up:"
                      : connectTab === "js"
                        ? "Works in React, Next.js, Vite, or plain HTML/JS:"
                        : "Use with the Python SDK in 5 lines:"}
                  </span>
                  <button
                    type="button"
                    data-testid="copy-connect-snippet-btn"
                    onClick={() => void handleCopy(copyKey, snippetText)}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-bold text-emerald-200 hover:bg-emerald-500/25"
                  >
                    {copiedId === copyKey ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-emerald-300" />
                        <span>Copied!</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                </div>
                <pre
                  data-testid="connect-drawer-code"
                  className="overflow-x-auto rounded-xl border border-slate-800 bg-[#05080d] p-4 text-xs leading-relaxed text-emerald-200/95 tabular-mono"
                >
                  <code>{snippetText}</code>
                </pre>
              </div>
            );
          })()}
        </section>
      )}

      {/* Collapsible Advanced Details: API Keys, Scopes & Sample SDKs */}
      <section className="glass-panel rounded-2xl p-5">
        <button
          type="button"
          onClick={() => setAdvancedOpen((prev) => !prev)}
          className="flex w-full items-center justify-between text-left"
        >
          <div className="flex items-center gap-2">
            {advancedOpen ? (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronRight className="h-4 w-4 text-slate-400" />
            )}
            <KeyRound className="h-4 w-4 text-emerald-400" />
            <span className="text-sm font-bold text-white">
              Advanced Details: API Keys, Scopes &amp; Sample SDKs
            </span>
          </div>
          <span className="text-[11px] text-slate-400">
            {advancedOpen ? "Click to hide" : "Click to expand"}
          </span>
        </button>

        {advancedOpen && (
          <div className="mt-5 space-y-6">
            {/* Create Key + Active Key Table */}
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                <div className="flex items-center gap-2 text-emerald-300">
                  <KeyRound className="h-4 w-4" />
                  <h4 className="text-sm font-bold text-white">
                    Issue Scoped Key —{" "}
                    <span className="text-emerald-300 tabular-mono">
                      {activeProject?.project_id ?? "none"}
                    </span>
                  </h4>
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

                  <button
                    type="submit"
                    disabled={creating || !selectedProjectId}
                    className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2.5 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
                  >
                    <Plus className="h-4 w-4" />
                    <span>{creating ? "Generating SHA-256 Key..." : "Generate Project API Key"}</span>
                  </button>
                </form>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 xl:col-span-2">
                <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
                  <div>
                    <h4 className="text-sm font-bold text-white">
                      Issued Keys for{" "}
                      <span className="text-emerald-300 tabular-mono">
                        {selectedProjectId || "—"}
                      </span>
                    </h4>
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
                      No keys issued for <span className="tabular-mono">{selectedProjectId}</span>{" "}
                      yet.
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
              </div>
            </div>

            {/* 5-Line Copy-Ready SDK Snippets */}
            <div>
              <div className="flex items-center gap-2 border-b border-slate-800/80 pb-3">
                <Code2 className="h-4 w-4 text-emerald-400" />
                <div>
                  <h4 className="text-sm font-bold text-white">5-Line Client SDK Examples</h4>
                  <p className="text-[11px] text-slate-400">
                    Set <code className="text-emerald-300 tabular-mono">GPU_STUDIO_API_KEY</code> in
                    your environment and run any project workflow in 5 lines.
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
            </div>
          </div>
        )}
      </section>

      {showCreateModal && (
        <ConnectAppModal
          onClose={() => setShowCreateModal(false)}
          onCreated={handleAppCreated}
        />
      )}
    </div>
  );
}
