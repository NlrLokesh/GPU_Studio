"""5-line Telugu Voice Studio TTS inference example (PRIVATE_SENSITIVE routing)."""

from __future__ import annotations

from gpu_studio_sdk import GpuStudioClient, JobResult


def run_example(client: GpuStudioClient | None = None) -> JobResult:
    """Submit a private Telugu TTS synthesis job via Virtual GPU Studio."""
    studio = client or GpuStudioClient()
    return studio.run_inference(
        project_id="telugu-voice-studio",
        task_type="TTS_INFER",
        payload={"text": "నమస్కారం! వర్చువల్ GPU స్టూడియో సిద్ధంగా ఉంది.", "voice": "te-IN-standard"},
        privacy_level="PRIVATE_SENSITIVE",
    )


if __name__ == "__main__":
    with GpuStudioClient() as studio_client:
        job = run_example(studio_client)
        print(f"job_id={job.job_id} status={job.status} provider={job.selected_provider_id}")
