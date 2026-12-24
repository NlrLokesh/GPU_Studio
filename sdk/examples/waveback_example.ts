/** 5-line Wave Back fast inference example using the zero-dependency TS SDK. */

import { pathToFileURL } from "node:url";

import { GpuStudioClient } from "../ts/src/index.ts";
import type { JobResult } from "../ts/src/index.ts";

export async function runExample(client?: GpuStudioClient): Promise<JobResult> {
  const studio = client ?? new GpuStudioClient();
  return studio.runInference({
    projectId: "wave-back",
    taskType: "LLM_FAST",
    payload: { prompt: "Summarize latest Wave Back acoustic signal quality." },
  });
}

const isDirectEntry =
  typeof process !== "undefined" &&
  typeof process.argv[1] === "string" &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (isDirectEntry) {
  void runExample().then((job) => {
    console.log(`job_id=${job.job_id} status=${job.status} provider=${job.selected_provider_id}`);
  });
}
