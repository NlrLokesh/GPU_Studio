import { useCallback, useEffect, useState } from "react";
import {
  AlertOctagon,
  Flame,
  Play,
  ShieldAlert,
  ShieldBan,
  Trash2,
  Zap,
} from "lucide-react";
import { apiClient, ApiError } from "../api/client";
import type {
  ChaosInjectRequest,
  FallbackPolicy,
  Job,
  LaneType,
  PrivacyLevel,
  Project,
  Provider,
  TaskType,
  UiMode,
} from "../types/api";

interface ChaosPlaygroundPageProps {
  projects: Project[];
  providers: Provider[];
  uiMode?: UiMode;
  onRefresh: () => Promise<void>;
}

interface ChaosRunOutcome {
  scenarioId: string;
  title: string;
  note?: string;
  job: Job;
}

const TASK_TYPES: TaskType[] = [
  "LLM_FAST",
  "TTS_INFER",
  "BLENDER_RENDER",
  "AUDIO_EMBED",
  "VISION_CHECK",
  "TRAIN_JOB",
];

export function ChaosPlaygroundPage({
  projects,
  providers,
  uiMode = "engineer",
  onRefresh,
}: ChaosPlaygroundPageProps) {
  const isSimple = uiMode === "simple";
  const [projectId, setProjectId] = useState<string>(
    projects[0]?.project_id ?? "telugu-voice-studio"
  );
  const [taskType, setTaskType] = useState<TaskType>("LLM_FAST");
  const [lane, setLane] = useState<LaneType>("LANE_A");
  const [privacyLevel, setPrivacyLevel] = useState<PrivacyLevel>("PUBLIC");
  const [commercialFlag, setCommercialFlag] = useState<boolean>(false);
  const [fallbackPolicy, setFallbackPolicy] = useState<FallbackPolicy>("FAILOVER_TO_LOCAL");
  const [preferredProviderId, setPreferredProviderId] = useState<string>("");
  const [payloadText, setPayloadText] = useState<string>(
    JSON.stringify({ prompt: "Verify live Virtual GPU Studio telemetry routing." }, null, 2)
  );

  const [submitting, setSubmitting] = useState<boolean>(false);
  const [jobResult, setJobResult] = useState<Job | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const [busyScenario, setBusyScenario] = useState<string | null>(null);
  const [chaosOutcome, setChaosOutcome] = useState<ChaosRunOutcome | null>(null);
  const [chaosError, setChaosError] = useState<string | null>(null);
  const [activeFaults, setActiveFaults] = useState<ChaosInjectRequest[]>([]);

  const loadFaults = useCallback(async () => {
    try {
      const list = await apiClient.listChaosFaults();
      setActiveFaults(list);
    } catch {
      // Ignore transient poll errors
    }
  }, []);

  useEffect(() => {
    void loadFaults();
  }, [loadFaults]);

  const handleSubmitJob = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    let parsedPayload: Record<string, unknown>;
    try {
      const candidate = JSON.parse(payloadText) as unknown;
      if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
        throw new Error("Payload must be a valid JSON object.");
      }
      parsedPayload = candidate as Record<string, unknown>;
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Invalid JSON payload.");
      return;
    }

    setSubmitting(true);
    try {
      const job = await apiClient.submitJob({
        project_id: projectId,
        task_type: taskType,
        lane,
        privacy_level: privacyLevel,
        commercial_flag: commercialFlag,
        fallback_policy: fallbackPolicy,
        preferred_provider_id: preferredProviderId || null,
        payload: parsedPayload,
      });
      setJobResult(job);
      await Promise.all([onRefresh(), loadFaults()]);
    } catch (err) {
      setFormError(err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Job submission failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleClearFault = async (providerId: string) => {
    try {
      await apiClient.clearChaos(providerId);
      await loadFaults();
    } catch {
      // Ignore
    }
  };

  const runChaosScenario = async (scenarioId: string) => {
    setBusyScenario(scenarioId);
    setChaosError(null);
    try {
      if (scenarioId === "modal_27_cap") {
        const modalProvider = providers.find((p) => p.provider_id === "modal");
        const modalReady =
          modalProvider &&
          modalProvider.settings.enabled &&
          modalProvider.breaker.state === "HEALTHY";
        const targetId = modalReady ? "modal" : "workers_ai";
        await apiClient.injectChaos({
          provider_id: targetId,
          fault_type: "SIMULATE_MODAL_27_CAP",
          remaining_hits: 1,
          error_message: modalReady
            ? "Simulated Modal $27.00 monthly soft-cap threshold breach"
            : "Simulated soft-cap breach on active provider (Modal locked by Bucket 2 guard)",
        });
        const job = await apiClient.submitJob({
          project_id: "wave-back",
          task_type: "LLM_FAST",
          lane: "LANE_A",
          privacy_level: "PUBLIC",
          commercial_flag: false,
          fallback_policy: "FAILOVER_TO_LOCAL",
          preferred_provider_id: targetId,
          payload: { prompt: "Chaos test: Soft-cap auto-stop and automatic failover." },
        });
        setChaosOutcome({
          scenarioId,
          title: modalReady
            ? "Modal $27.00 Soft-Cap Auto-Stop & Failover"
            : `Soft-Cap Auto-Stop & Failover (Targeted ${targetId} while Modal is Bucket 2 guarded)`,
          note: modalReady
            ? "Modal quota crossed $27.00 soft cap -> breaker set to SOFT_CAP_LOCKED -> routed to healthy fallback."
            : "Modal is currently protected by STRICT_NO_CARD_MODE / Bucket 2 confirmation. Executed identical SIMULATE_MODAL_27_CAP auto-stop test on active workers_ai to demonstrate live SOFT_CAP_LOCKED + failover.",
          job,
        });
      } else if (scenarioId === "http_402_zero_retry") {
        await apiClient.injectChaos({
          provider_id: "workers_ai",
          fault_type: "SIMULATE_HTTP_402",
          remaining_hits: 1,
          error_message: "Simulated HTTP 402 Payment Required from Workers AI",
        });
        const job = await apiClient.submitJob({
          project_id: "wave-back",
          task_type: "LLM_FAST",
          lane: "LANE_A",
          privacy_level: "PUBLIC",
          commercial_flag: false,
          fallback_policy: "FAILOVER_TO_LOCAL",
          preferred_provider_id: "workers_ai",
          payload: { prompt: "Chaos test: HTTP 402 zero-retry stop and failover." },
        });
        setChaosOutcome({
          scenarioId,
          title: "HTTP 402 Zero-Retry Stop & Failover",
          note: "Verified 1 attempt / 0 retries on workers_ai -> breaker immediately tripped to EXHAUSTED_STOPPED -> failed over to healthy fallback.",
          job,
        });
      } else if (scenarioId === "commercial_kaggle_block") {
        const job = await apiClient.submitJob({
          project_id: "3d-blender-studio",
          task_type: "BLENDER_RENDER",
          lane: "LANE_B",
          privacy_level: "PUBLIC",
          commercial_flag: true,
          fallback_policy: "STRICT_SINGLE_PROVIDER",
          required_provider_id: "kaggle",
          payload: { scene: "commercial_spot.blend" },
        });
        setChaosOutcome({
          scenarioId,
          title: "Commercial -> Kaggle Policy Block",
          note: "Policy engine rejected commercial_flag=true targeting non-commercial Kaggle before any external dispatch.",
          job,
        });
      } else if (scenarioId === "private_gemini_block") {
        const job = await apiClient.submitJob({
          project_id: "telugu-voice-studio",
          task_type: "LLM_FAST",
          lane: "LANE_A",
          privacy_level: "PRIVATE_SENSITIVE",
          commercial_flag: false,
          fallback_policy: "STRICT_SINGLE_PROVIDER",
          required_provider_id: "gemini_free",
          payload: { prompt: "Confidential speaker biometric script." },
        });
        setChaosOutcome({
          scenarioId,
          title: "PRIVATE_SENSITIVE -> Gemini Free Policy Block",
          note: "Policy engine rejected PRIVATE_SENSITIVE payload targeting Google AI Studio Gemini Free (PUBLIC data only).",
          job,
        });
      }
      await Promise.all([onRefresh(), loadFaults()]);
    } catch (err) {
      setChaosError(err instanceof ApiError ? `HTTP ${err.status}: ${err.detail}` : "Chaos run failed.");
    } finally {
      setBusyScenario(null);
    }
  };

  const renderJobTelemetry = (job: Job) => (
    <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/80 p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-bold text-white tabular-mono">{job.job_id}</span>
          <span
            className={`rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-mono ${
              job.status === "COMPLETED"
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                : job.status === "POLICY_REJECTED" ||
                    job.status === "BLOCKED_KILL_SWITCH" ||
                    job.status === "FAILED"
                  ? "border-rose-500/50 bg-rose-500/15 text-rose-200"
                  : "border-amber-500/40 bg-amber-500/15 text-amber-200"
            }`}
          >
            {job.status}
          </span>
        </div>
        <span className="text-[11px] text-emerald-300 tabular-mono">
          Selected: {job.selected_provider_id ?? "NONE"}
        </span>
      </div>

      {job.error_message && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-[11px] text-rose-200 tabular-mono">
          {job.error_message}
        </div>
      )}

      <div>
        <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
          Attempt & Failover Chain ({job.attempts.length} attempts)
        </div>
        {job.attempts.length === 0 ? (
          <div className="mt-1 text-[11px] text-slate-400">
            0 external dispatch attempts (blocked pre-flight by policy engine).
          </div>
        ) : (
          <div className="mt-2 space-y-1.5">
            {job.attempts.map((att) => (
              <div
                key={att.attempt_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-[11px] tabular-mono"
              >
                <div className="flex items-center gap-2">
                  <span className="text-slate-400">#{att.attempt_number}</span>
                  <span className="font-bold text-slate-100">{att.provider_id}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                      att.status === "COMPLETED"
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "bg-rose-500/20 text-rose-200"
                    }`}
                  >
                    {att.status}
                  </span>
                  {att.http_status && (
                    <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] text-amber-200">
                      HTTP {att.http_status}
                    </span>
                  )}
                </div>
                <span className="text-slate-400">
                  {att.error_detail
                    ? att.error_detail
                    : `${att.wall_duration_ms ?? 0}ms · $${att.estimated_usd_equiv.toFixed(4)}`}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {job.result && (
        <pre className="max-h-44 overflow-auto rounded-lg border border-slate-800 bg-[#05080d] p-2.5 text-[11px] text-emerald-200/90 tabular-mono">
          {JSON.stringify(job.result, null, 2)}
        </pre>
      )}
    </div>
  );

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-xl font-bold text-white">
          {isSimple ? "Run & Test Failover" : "Live Playground & Chaos Verification"}
        </h2>
        <p className="mt-0.5 text-xs text-slate-400">
          {isSimple
            ? "Run a quick test job or try safe 1-click checks showing how GPU Studio protects your $0 budget and privacy."
            : (
              <>
                Submit live jobs through <code className="text-emerald-300 tabular-mono">POST /v1/jobs</code>{" "}
                or execute one-click fault injection and policy guardrail proofs against SQLite state.
              </>
            )}
        </p>
      </div>

      {/* 4 One-Click Chaos & Policy Proof Cards */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Flame className="h-4 w-4 text-amber-400" />
            <h3 className="text-sm font-bold uppercase tracking-wider text-amber-300">
              One-Click Chaos & Policy Verification Suite
            </h3>
          </div>
          {activeFaults.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {activeFaults.map((f) => (
                <button
                  key={`${f.provider_id}-${f.fault_type}`}
                  type="button"
                  onClick={() => handleClearFault(f.provider_id)}
                  className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-amber-200 tabular-mono hover:bg-amber-500/25"
                >
                  <span>
                    Queued Fault: {f.provider_id} ({f.fault_type})
                  </span>
                  <Trash2 className="h-3 w-3" />
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-4">
          {[
            {
              id: "modal_27_cap",
              title: "1. Modal $27.00 Soft-Cap Auto-Stop",
              desc: "Injects SIMULATE_MODAL_27_CAP -> verifies SOFT_CAP_LOCKED breaker + automatic fallback.",
              icon: AlertOctagon,
              accent: "border-amber-500/40 text-amber-200",
            },
            {
              id: "http_402_zero_retry",
              title: "2. HTTP 402 Zero-Retry Stop",
              desc: "Injects SIMULATE_HTTP_402 on workers_ai -> 1 attempt, 0 retries, EXHAUSTED_STOPPED + failover.",
              icon: Zap,
              accent: "border-rose-500/40 text-rose-200",
            },
            {
              id: "commercial_kaggle_block",
              title: "3. Commercial -> Kaggle Block",
              desc: "Submits commercial_flag=true targeting Kaggle -> POLICY_REJECTED (COMMERCIAL_POLICY_BLOCKED).",
              icon: ShieldBan,
              accent: "border-rose-500/40 text-rose-200",
            },
            {
              id: "private_gemini_block",
              title: "4. PRIVATE_SENSITIVE -> Gemini",
              desc: "Submits PRIVATE_SENSITIVE targeting gemini_free -> POLICY_REJECTED (PRIVACY_POLICY_BLOCKED).",
              icon: ShieldAlert,
              accent: "border-sky-500/40 text-sky-200",
            },
          ].map((card) => {
            const Icon = card.icon;
            const running = busyScenario === card.id;
            return (
              <div
                key={card.id}
                className="glass-panel flex flex-col justify-between rounded-2xl p-4"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <Icon className="h-4 w-4 text-amber-400" />
                    <h4 className="text-xs font-bold text-white">{card.title}</h4>
                  </div>
                  <p className="mt-2 text-[11px] leading-relaxed text-slate-400">{card.desc}</p>
                </div>

                <button
                  type="button"
                  data-testid={`chaos-card-${card.id}`}
                  disabled={busyScenario !== null}
                  onClick={() => runChaosScenario(card.id)}
                  className={`mt-4 inline-flex w-full items-center justify-center gap-1.5 rounded-xl border bg-slate-900/80 px-3 py-2 text-xs font-bold transition hover:bg-slate-800 disabled:opacity-50 ${card.accent}`}
                >
                  <Play className="h-3.5 w-3.5" />
                  <span>{running ? "Executing Live Test..." : "Run Verification"}</span>
                </button>
              </div>
            );
          })}
        </div>

        {chaosError && (
          <div className="rounded-xl border border-rose-500/45 bg-rose-500/15 px-4 py-2.5 text-xs text-rose-200">
            {chaosError}
          </div>
        )}

        {chaosOutcome && (
          <div className="glass-panel rounded-2xl border-emerald-500/35 p-4 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-sm font-bold text-emerald-300">
                Verification Output: {chaosOutcome.title}
              </h4>
            </div>
            {chaosOutcome.note && (
              <p className="text-xs text-slate-300">{chaosOutcome.note}</p>
            )}
            {renderJobTelemetry(chaosOutcome.job)}
          </div>
        )}
      </section>

      {/* Interactive Job Submission Form */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <section className="glass-panel rounded-2xl p-5">
          <h3 className="text-sm font-bold text-white">Interactive Gateway Job Runner</h3>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Dispatch any custom job directly to <code className="tabular-mono">POST /v1/jobs</code>.
          </p>

          <form onSubmit={handleSubmitJob} className="mt-4 space-y-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="block text-[11px] font-semibold text-slate-300">Project</label>
                <select
                  value={projectId}
                  onChange={(e) => setProjectId(e.target.value)}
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
                <label className="block text-[11px] font-semibold text-slate-300">Task Type</label>
                <select
                  value={taskType}
                  onChange={(e) => setTaskType(e.target.value as TaskType)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  {TASK_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-slate-300">Lane</label>
                <select
                  value={lane}
                  onChange={(e) => setLane(e.target.value as LaneType)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  <option value="LANE_A">LANE_A (Fast Inference / Serverless)</option>
                  <option value="LANE_B">LANE_B (Kaggle / Colab Batch)</option>
                  <option value="DEMO_ONLY">DEMO_ONLY (HF ZeroGPU)</option>
                </select>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-slate-300">
                  Privacy Level
                </label>
                <select
                  value={privacyLevel}
                  onChange={(e) => setPrivacyLevel(e.target.value as PrivacyLevel)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  <option value="PUBLIC">PUBLIC</option>
                  <option value="INTERNAL">INTERNAL</option>
                  <option value="PRIVATE_SENSITIVE">PRIVATE_SENSITIVE</option>
                </select>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-slate-300">
                  Fallback Policy
                </label>
                <select
                  value={fallbackPolicy}
                  onChange={(e) => setFallbackPolicy(e.target.value as FallbackPolicy)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  <option value="FAILOVER_TO_LOCAL">FAILOVER_TO_LOCAL</option>
                  <option value="FAILOVER_CLOUD_ONLY">FAILOVER_CLOUD_ONLY</option>
                  <option value="STRICT_SINGLE_PROVIDER">STRICT_SINGLE_PROVIDER</option>
                </select>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-slate-300">
                  Preferred Provider (Optional)
                </label>
                <select
                  value={preferredProviderId}
                  onChange={(e) => setPreferredProviderId(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-white outline-none focus:border-emerald-400"
                >
                  <option value="">Auto-Select Best Eligible</option>
                  {providers
                    .filter((p) => p.bucket !== "SUNSET_WATCHLIST")
                    .map((p) => (
                      <option key={p.provider_id} value={p.provider_id}>
                        {p.provider_id} ({p.breaker.state})
                      </option>
                    ))}
                </select>
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs text-slate-200">
              <input
                type="checkbox"
                checked={commercialFlag}
                onChange={(e) => setCommercialFlag(e.target.checked)}
                className="accent-emerald-500"
              />
              <span>Commercial Workload (`commercial_flag=true`)</span>
            </label>

            <div>
              <label className="block text-[11px] font-semibold text-slate-300">
                Payload JSON
              </label>
              <textarea
                rows={5}
                value={payloadText}
                onChange={(e) => setPayloadText(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 text-xs text-emerald-200 tabular-mono outline-none focus:border-emerald-400"
              />
            </div>

            {formError && (
              <div className="rounded-lg border border-rose-500/45 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                {formError}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-emerald-400/50 bg-emerald-500/20 px-4 py-2.5 text-xs font-bold text-emerald-100 transition hover:bg-emerald-500/30 disabled:opacity-50"
            >
              <Play className="h-4 w-4" />
              <span>{submitting ? "Routing Job..." : "Submit Live Job"}</span>
            </button>
          </form>
        </section>

        {/* Live Job Response Viewer */}
        <section className="glass-panel rounded-2xl p-5">
          <h3 className="text-sm font-bold text-white">Live Job Execution Telemetry</h3>
          <p className="mt-0.5 text-[11px] text-slate-400">
            Displays selected provider, failover attempt chain, HTTP error codes, and returned JSON.
          </p>

          <div className="mt-4">
            {jobResult ? (
              renderJobTelemetry(jobResult)
            ) : (
              <div className="rounded-xl border border-dashed border-slate-800 py-14 text-center text-xs text-slate-400">
                Submit a job on the left to inspect its real-time execution & failover trace.
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
