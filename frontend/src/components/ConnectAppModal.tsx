import { useState } from "react";
import { Globe, Plus, ShieldCheck, X } from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type { ProjectCreatedResponse, ProjectType } from "../types/api";

interface ConnectAppModalProps {
  onClose: () => void;
  onCreated: (created: ProjectCreatedResponse) => Promise<void> | void;
}

const APP_TYPES: Array<{ value: ProjectType; label: string }> = [
  { value: "WEBSITE", label: "Website / Web App" },
  { value: "VOICE_APP", label: "Voice / Audio App" },
  { value: "BLENDER_3D", label: "3D / Blender Project" },
  { value: "AI_BOT", label: "AI Bot / Automation" },
  { value: "OTHER", label: "Other App" },
];

export function ConnectAppModal({ onClose, onCreated }: ConnectAppModalProps) {
  const [name, setName] = useState<string>("");
  const [projectType, setProjectType] = useState<ProjectType>("WEBSITE");
  const [hasPrivateData, setHasPrivateData] = useState<boolean>(true);
  const [isCommercial, setIsCommercial] = useState<boolean>(false);
  const [localOrigin, setLocalOrigin] = useState<string>("");
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setError("Enter a name for your website or app.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const created = await apiClient.createProject({
        name: name.trim(),
        project_type: projectType,
        has_private_data: hasPrivateData,
        is_commercial: isCommercial,
        local_origin: localOrigin.trim() ? localOrigin.trim() : null,
      });
      await onCreated(created);
      onClose();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `HTTP ${err.status}: ${err.detail}`
          : "Failed to create website/app connection."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Connect New Website or App"
      data-testid="connect-app-modal"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    >
      <div className="glass-panel w-full max-w-lg rounded-2xl border border-slate-700/80 p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-emerald-400">
              <Globe className="h-4 w-4" />
              <span>Easy 3-Step Setup</span>
            </div>
            <h2 className="mt-1 text-base font-bold text-white">
              Connect New Website / App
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

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          {/* Step 1: Name & Type */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label
                htmlFor="new-app-name"
                className="block text-xs font-semibold text-slate-200"
              >
                1. Website / App Name
              </label>
              <input
                id="new-app-name"
                data-testid="new-app-name-input"
                type="text"
                required
                placeholder="e.g., My Voice Copy Website"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white outline-none focus:border-emerald-400"
              />
            </div>

            <div>
              <label
                htmlFor="new-app-type"
                className="block text-xs font-semibold text-slate-200"
              >
                Type
              </label>
              <select
                id="new-app-type"
                value={projectType}
                onChange={(e) => setProjectType(e.target.value as ProjectType)}
                className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
              >
                {APP_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>
                    {t.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Step 2: Two Simple Yes/No Switches */}
          <div className="space-y-2.5">
            <div className="text-xs font-semibold text-slate-200">
              2. Safety Rules (Automatic Protection)
            </div>

            <label className="flex cursor-pointer items-start justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
              <div>
                <div className="text-xs font-bold text-white">
                  Does it handle private voices, photos, or personal data?
                </div>
                <div className="mt-0.5 text-[11px] text-emerald-200/85">
                  When ON, private jobs are automatically kept off Gemini Free training APIs.
                </div>
              </div>
              <input
                type="checkbox"
                data-testid="new-app-private-toggle"
                checked={hasPrivateData}
                onChange={(e) => setHasPrivateData(e.target.checked)}
                className="mt-1 h-4 w-4 shrink-0 accent-emerald-500"
              />
            </label>

            <label className="flex cursor-pointer items-start justify-between gap-3 rounded-xl border border-slate-700/80 bg-slate-950/60 p-3">
              <div>
                <div className="text-xs font-bold text-white">
                  Is this a business / commercial app?
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">
                  When ON, jobs are automatically kept off non-commercial Kaggle free GPUs.
                </div>
              </div>
              <input
                type="checkbox"
                data-testid="new-app-commercial-toggle"
                checked={isCommercial}
                onChange={(e) => setIsCommercial(e.target.checked)}
                className="mt-1 h-4 w-4 shrink-0 accent-sky-500"
              />
            </label>
          </div>

          {/* Step 3: Optional Local URL */}
          <div>
            <label
              htmlFor="new-app-origin"
              className="block text-xs font-semibold text-slate-200"
            >
              3. Optional Local Website URL
            </label>
            <input
              id="new-app-origin"
              data-testid="new-app-origin-input"
              type="text"
              placeholder="http://localhost:3000"
              value={localOrigin}
              onChange={(e) => setLocalOrigin(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white tabular-mono outline-none focus:border-emerald-400"
            />
            <p className="mt-1 text-[11px] text-slate-400">
              Lets your local website talk to GPU Studio without CORS errors. Only{" "}
              <code className="text-slate-300">localhost</code> and{" "}
              <code className="text-slate-300">127.0.0.1</code> URLs are allowed.
            </p>
          </div>

          <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-400">
            <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>
              Automatically creates an API key and opens the copy-paste Antigravity prompt right
              after saving.
            </span>
          </div>

          {error && (
            <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              data-testid="create-app-submit-btn"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>{submitting ? "Creating…" : "Create & Get Connect Prompt"}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
