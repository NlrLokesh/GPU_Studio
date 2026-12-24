import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  AuthenticationError,
  ConfirmationRequiredError,
  GpuStudioClient,
  GpuStudioError,
  KillSwitchActiveError,
  PolicyRejectedError,
  QuotaExhaustedError,
} from "../src/index.ts";
import type { FetchFunction, JobResult } from "../src/index.ts";
import { runExample as runWaveBackExample } from "../../examples/waveback_example.ts";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeJob(overrides: Partial<JobResult> = {}): JobResult {
  return {
    job_id: "job_default",
    parent_batch_id: null,
    project_id: "wave-back",
    lane: "LANE_A",
    execution_mode: "SINGLE_FASTEST",
    task_type: "LLM_FAST",
    vram_min_gb: 0,
    privacy_level: "PUBLIC",
    commercial_flag: false,
    max_budget_usd_equiv: 0,
    fallback_policy: "FAILOVER_TO_LOCAL",
    status: "COMPLETED",
    selected_provider_id: "local_cpu",
    idempotency_key: null,
    payload: {},
    result: { ok: true },
    error_message: null,
    created_at: "2026-12-24T00:00:00Z",
    started_at: "2026-12-24T00:00:00Z",
    completed_at: "2026-12-24T00:00:01Z",
    updated_at: "2026-12-24T00:00:01Z",
    attempts: [],
    failover_chain: ["local_cpu"],
    ...overrides,
  };
}

describe("GpuStudioClient (zero-dependency native fetch)", () => {
  it("sends X-API-Key and returns clusterStatus with unacked alerts", async () => {
    const seenHeaders: Array<Record<string, string>> = [];
    const seenUrls: string[] = [];

    const mockFetch: FetchFunction = async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      seenUrls.push(url);
      seenHeaders.push((init?.headers ?? {}) as Record<string, string>);

      if (url.endsWith("/v1/health")) {
        return jsonResponse({
          status: "ok",
          version: "1.1.0",
          strict_no_card_mode: true,
          global_kill_switch: false,
          active_providers_count: 3,
          blender_53_detected: true,
        });
      }
      if (url.endsWith("/v1/providers")) {
        return jsonResponse([]);
      }
      if (url.endsWith("/v1/settings/studio")) {
        return jsonResponse({
          strict_no_card_mode: true,
          global_kill_switch: false,
          active_artifact_backend: "local_cas",
          webhook_discord_url_ref: null,
          windows_toast_enabled: true,
          updated_at: "2026-12-24T00:00:00Z",
        });
      }
      if (url.includes("/v1/alerts")) {
        assert.ok(url.includes("unacked_only=true"));
        return jsonResponse([
          {
            alert_id: "al_1",
            severity: "WARNING",
            category: "QUOTA",
            provider_id: "modal",
            job_id: null,
            title: "Soft cap warning",
            message: "Approaching cap",
            acknowledged: false,
            webhook_dispatched: false,
            created_at: "2026-12-24T00:00:00Z",
          },
          {
            alert_id: "al_2",
            severity: "INFO",
            category: "AUDIT",
            provider_id: null,
            job_id: null,
            title: "Already acked",
            message: "Should be filtered",
            acknowledged: true,
            webhook_dispatched: false,
            created_at: "2026-12-24T00:00:00Z",
          },
        ]);
      }
      return jsonResponse({ detail: "Not found" }, 404);
    };

    const client = new GpuStudioClient({
      baseUrl: "http://127.0.0.1:8787",
      apiKey: "gstudio_test_key_123",
      fetchImpl: mockFetch,
    });
    const status = await client.clusterStatus();
    assert.equal(status.status, "ok");
    assert.equal(status.strict_no_card_mode, true);
    assert.equal(status.global_kill_switch, false);
    assert.equal(status.alerts.length, 1);
    assert.equal(status.alerts[0]?.alert_id, "al_1");
    assert.equal(seenUrls.length, 4);
    for (const headers of seenHeaders) {
      assert.equal(headers["X-API-Key"], "gstudio_test_key_123");
    }
  });

  it("covers runInference, fanoutBatch (confirmed), submitTraining, pollJob, emergencyStop, and releaseKillSwitch", async () => {
    const calls: Array<{ method: string; url: string; body: Record<string, unknown> | null }> = [];

    const mockFetch: FetchFunction = async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      calls.push({ method, url, body });

      if (method === "POST" && url.endsWith("/v1/jobs")) {
        return jsonResponse(
          makeJob({
            job_id: body?.["lane"] === "LANE_B" ? "job_train_1" : "job_infer_1",
            project_id: String(body?.["project_id"] ?? "telugu-voice-studio"),
            lane: String(body?.["lane"] ?? "LANE_A"),
            task_type: String(body?.["task_type"] ?? "TTS_INFER"),
            selected_provider_id: body?.["required_provider_id"]
              ? String(body["required_provider_id"])
              : "local_cpu",
          }),
        );
      }

      if (method === "POST" && url.endsWith("/v1/fanout")) {
        return jsonResponse({
          batch_id: "bat_ok",
          status: "COMPLETED",
          execution_mode: "PARALLEL_FANOUT",
          shard_count: 3,
          estimated_usd_equiv: 0.0,
          requires_confirmation: false,
          confirmation_reason: null,
          speed_label: "PARALLEL_FANOUT (Multi-Job Concurrent Shards)",
          shards: [makeJob({ job_id: "s1" }), makeJob({ job_id: "s2" }), makeJob({ job_id: "s3" })],
          frame_manifest: [
            { shard_index: 0, frame: 1, status: "COMPLETED" },
            { shard_index: 1, frame: 2, status: "COMPLETED" },
            { shard_index: 2, frame: 3, status: "COMPLETED" },
          ],
          provider_shard_counts: { local_cpu: 3 },
          total_usd_equiv: 0.0,
          failed_shard_count: 0,
        });
      }

      if (method === "GET" && url.includes("/v1/jobs/")) {
        return jsonResponse(makeJob({ job_id: "job_infer_1", status: "COMPLETED" }));
      }

      if (method === "POST" && url.endsWith("/v1/settings/kill-switch")) {
        return jsonResponse({
          strict_no_card_mode: true,
          global_kill_switch: Boolean(body?.["engaged"]),
          active_artifact_backend: "local_cas",
          webhook_discord_url_ref: null,
          windows_toast_enabled: true,
          updated_at: "2026-12-24T00:00:00Z",
        });
      }

      if (method === "POST" && url.endsWith("/v1/providers/groq_free/trip")) {
        return jsonResponse({
          provider_id: "groq_free",
          state: "MANUAL_RESET_REQUIRED",
          requires_founder_ack: true,
        });
      }

      return jsonResponse({ detail: "Not found" }, 404);
    };

    const client = new GpuStudioClient({
      baseUrl: "http://127.0.0.1:8787",
      apiKey: "gstudio_live_key",
      fetchImpl: mockFetch,
    });

    // 1. runInference
    const infer = await client.runInference({
      projectId: "telugu-voice-studio",
      taskType: "TTS_INFER",
      payload: { text: "hello" },
      privacyLevel: "PRIVATE_SENSITIVE",
    });
    assert.equal(infer.job_id, "job_infer_1");
    assert.equal(infer.status, "COMPLETED");

    // 2. fanoutBatch (confirmed)
    const batch = await client.fanoutBatch({
      projectId: "3d-blender-studio",
      taskType: "BLENDER_RENDER",
      shards: [{ frame: 1 }, { frame: 2 }, { frame: 3 }],
      confirmed: true,
    });
    assert.equal(batch.status, "COMPLETED");
    assert.equal(batch.shard_count, 3);
    assert.equal(batch.frame_manifest.length, 3);

    // 3. submitTraining (target="colab")
    const train = await client.submitTraining({
      projectId: "3d-blender-studio",
      target: "colab",
      payload: { colab_mode: "ipynb_export" },
    });
    assert.equal(train.job_id, "job_train_1");
    assert.equal(train.lane, "LANE_B");
    assert.equal(train.selected_provider_id, "colab");

    // 4. pollJob
    const polled = await client.pollJob("job_infer_1");
    assert.equal(polled.job_id, "job_infer_1");

    // 5. emergencyStop (provider)
    const tripResp = await client.emergencyStop({
      scope: "provider",
      providerId: "groq_free",
      reason: "Manual emergency stop",
    });
    assert.equal(tripResp["state"], "MANUAL_RESET_REQUIRED");

    // Missing providerId for scope="provider" raises GpuStudioError
    await assert.rejects(() => client.emergencyStop({ scope: "provider" }), GpuStudioError);

    // 6. emergencyStop (global) + releaseKillSwitch
    const ksOn = await client.emergencyStop({ scope: "global", reason: "Halt all" });
    assert.equal(ksOn["global_kill_switch"], true);

    const ksOff = await client.releaseKillSwitch("Resume all");
    assert.equal(ksOff["global_kill_switch"], false);

    assert.equal(calls.length, 7);
  });

  it("translates 401, 402/429, POLICY_REJECTED, BLOCKED_KILL_SWITCH, and PREVIEW_REQUIRED errors", async () => {
    const authClient = new GpuStudioClient({
      fetchImpl: async () => jsonResponse({ detail: "Invalid API key" }, 401),
    });
    await assert.rejects(() => authClient.pollJob("job_1"), AuthenticationError);

    const quotaHttpClient = new GpuStudioClient({
      fetchImpl: async () => jsonResponse({ detail: "SOFT_CAP_LOCKED: Modal cap hit" }, 429),
    });
    await assert.rejects(
      () => quotaHttpClient.runInference({ taskType: "LLM_FAST", payload: { prompt: "hi" } }),
      QuotaExhaustedError,
    );

    const quotaJobClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse(
          makeJob({
            status: "FAILED",
            error_message: "HTTP_402_EXHAUSTED: Billing balance exhausted",
          }),
        ),
    });
    await assert.rejects(
      () => quotaJobClient.runInference({ taskType: "LLM_FAST", payload: { prompt: "hi" } }),
      QuotaExhaustedError,
    );

    const policyClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse(
          makeJob({
            job_id: "job_pol",
            privacy_level: "PRIVATE_SENSITIVE",
            fallback_policy: "STRICT_SINGLE_PROVIDER",
            status: "POLICY_REJECTED",
            selected_provider_id: null,
            result: null,
            error_message: "PRIVACY_POLICY_BLOCKED: Private data forbidden on public provider.",
            failover_chain: [],
          }),
        ),
    });
    await assert.rejects(
      () => policyClient.runInference({ taskType: "LLM_FAST", payload: { prompt: "secret" } }),
      PolicyRejectedError,
    );

    const ksClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse(
          makeJob({
            job_id: "job_ks",
            status: "BLOCKED_KILL_SWITCH",
            selected_provider_id: null,
            result: null,
            error_message: "KILL_SWITCH_ACTIVE: Engaged",
            failover_chain: [],
          }),
        ),
    });
    await assert.rejects(
      () => ksClient.runInference({ taskType: "LLM_FAST", payload: { prompt: "hi" } }),
      KillSwitchActiveError,
    );

    const previewClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse({
          batch_id: "bat_preview",
          status: "PREVIEW_REQUIRED",
          execution_mode: "PARALLEL_FANOUT",
          shard_count: 12,
          estimated_usd_equiv: 0.24,
          requires_confirmation: true,
          confirmation_reason: "Confirmation required: shard_count 12 > 10.",
          speed_label: "PARALLEL_FANOUT",
          shards: [],
          frame_manifest: [],
          provider_shard_counts: {},
          total_usd_equiv: 0,
          failed_shard_count: 0,
        }),
    });
    const preview = await previewClient.fanoutBatch({
      shards: Array.from({ length: 12 }, (_, idx) => ({ frame: idx + 1 })),
    });
    assert.equal(preview.requires_confirmation, true);
    assert.equal(preview.status, "PREVIEW_REQUIRED");

    await assert.rejects(
      () =>
        previewClient.fanoutBatch({
          shards: Array.from({ length: 12 }, (_, idx) => ({ frame: idx + 1 })),
          raiseOnPreview: true,
        }),
      ConfirmationRequiredError,
    );

    const fanoutPolicyClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse({
          batch_id: "bat_rej",
          status: "POLICY_REJECTED",
          execution_mode: "PARALLEL_FANOUT",
          shard_count: 2,
          estimated_usd_equiv: 0,
          requires_confirmation: false,
          confirmation_reason: "HF_ZEROGPU_BATCH_FORBIDDEN: demo only",
          speed_label: "PARALLEL_FANOUT",
          shards: [],
          frame_manifest: [],
          provider_shard_counts: {},
          total_usd_equiv: 0,
          failed_shard_count: 0,
        }),
    });
    await assert.rejects(
      () => fanoutPolicyClient.fanoutBatch({ shards: [{ frame: 1 }, { frame: 2 }] }),
      PolicyRejectedError,
    );

    const fanoutKsClient = new GpuStudioClient({
      fetchImpl: async () =>
        jsonResponse({
          batch_id: "bat_ks",
          status: "BLOCKED_KILL_SWITCH",
          execution_mode: "PARALLEL_FANOUT",
          shard_count: 1,
          estimated_usd_equiv: 0,
          requires_confirmation: false,
          confirmation_reason: "KILL_SWITCH_ACTIVE",
          speed_label: "PARALLEL_FANOUT",
          shards: [],
          frame_manifest: [],
          provider_shard_counts: {},
          total_usd_equiv: 0,
          failed_shard_count: 1,
        }),
    });
    await assert.rejects(
      () => fanoutKsClient.fanoutBatch({ shards: [{ frame: 1 }] }),
      KillSwitchActiveError,
    );
  });

  it("runs Wave Back example cleanly via injected client", async () => {
    const client = new GpuStudioClient({
      fetchImpl: async (_url, init) => {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        assert.equal(parsed["project_id"], "wave-back");
        assert.equal(parsed["task_type"], "LLM_FAST");
        return jsonResponse(
          makeJob({
            job_id: "job_wave_1",
            project_id: "wave-back",
            task_type: "LLM_FAST",
            payload: (parsed["payload"] as Record<string, unknown>) ?? {},
            result: { summary: "ok" },
          }),
        );
      },
    });
    const job = await runWaveBackExample(client);
    assert.equal(job.job_id, "job_wave_1");
    assert.equal(job.status, "COMPLETED");
  });
});
