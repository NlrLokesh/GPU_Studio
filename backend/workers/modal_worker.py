"""Modal Starter portable worker (Functions/Sandboxes ONLY — no region pinning, no Model APIs)."""

from __future__ import annotations

import time
from typing import Any

from workers.common.envelope import (
    WorkerJobEnvelope,
    WorkerResultEnvelope,
    build_blender_cycles_command,
    build_result_envelope,
    compute_canonical_sha256,
    select_blender_cycles_device,
    verify_worker_envelope,
)

SUPPORTED_TASKS: frozenset[str] = frozenset(
    {
        "BLENDER_RENDER",
        "TTS_INFER",
        "AUDIO_EMBED",
        "VISION_CHECK",
        "LLM_FAST",
    }
)


def execute_envelope(envelope: WorkerJobEnvelope) -> WorkerResultEnvelope:
    """Execute a verified WorkerJobEnvelope and return a verified WorkerResultEnvelope."""
    if not verify_worker_envelope(envelope):
        raise ValueError(
            f"ENVELOPE_INTEGRITY_ERROR: payload_sha256 mismatch for job_id='{envelope.job_id}'."
        )

    task_type = envelope.task_type.strip().upper()
    if task_type not in SUPPORTED_TASKS:
        raise ValueError(f"UNSUPPORTED_WORKER_TASK: '{envelope.task_type}' is not supported.")

    t0 = time.perf_counter()
    result_payload: dict[str, Any]

    if task_type == "BLENDER_RENDER":
        blender_exe = str(envelope.payload.get("blender_executable", "blender"))
        scene_path = str(envelope.payload.get("scene_path", "scene.blend"))
        output_pattern = str(envelope.payload.get("output_pattern", "out/frame_####"))
        frame = int(envelope.payload.get("frame", 1))
        render_animation = bool(envelope.payload.get("render_animation", False))
        cycles_device = select_blender_cycles_device(envelope.gpu_tier)
        cmd = build_blender_cycles_command(
            blender_exe,
            scene_path,
            output_pattern,
            frame=frame,
            render_animation=render_animation,
            gpu_tier=envelope.gpu_tier,
        )
        result_payload = {
            "task_type": task_type,
            "execution_surface": "function",
            "cycles_device": cycles_device,
            "command": cmd,
            "frame": None if render_animation else frame,
            "output_pattern": output_pattern,
        }
    elif task_type == "TTS_INFER":
        text = str(envelope.payload.get("text", envelope.payload.get("prompt", "")))
        result_payload = {
            "task_type": task_type,
            "execution_surface": "function",
            "voice": str(envelope.payload.get("voice", "default")),
            "character_count": len(text),
            "synthesis_digest_sha256": compute_canonical_sha256({"text": text}),
        }
    elif task_type == "AUDIO_EMBED":
        result_payload = {
            "task_type": task_type,
            "execution_surface": "function",
            "embedding_dim": int(envelope.payload.get("embedding_dim", 512)),
            "input_artifact_count": len(envelope.input_artifacts),
        }
    elif task_type == "VISION_CHECK":
        result_payload = {
            "task_type": task_type,
            "execution_surface": "function",
            "checks_passed": True,
            "input_artifact_count": len(envelope.input_artifacts),
        }
    else:  # LLM_FAST
        prompt = str(envelope.payload.get("prompt", ""))
        result_payload = {
            "task_type": task_type,
            "execution_surface": "function",
            "prompt_sha256": compute_canonical_sha256(prompt),
            "word_count": len(prompt.split()),
        }

    measured_wall = time.perf_counter() - t0
    wall_seconds = float(envelope.payload.get("simulated_wall_seconds", measured_wall))
    cold_start_seconds = float(envelope.payload.get("simulated_cold_start_seconds", 0.0))
    keep_warm_seconds = float(envelope.payload.get("simulated_keep_warm_seconds", 0.0))

    return build_result_envelope(
        job_id=envelope.job_id,
        attempt_id=envelope.attempt_id,
        provider_id=envelope.provider_id,
        status="COMPLETED",
        gpu_tier=envelope.gpu_tier,
        wall_seconds=wall_seconds,
        cold_start_seconds=cold_start_seconds,
        keep_warm_seconds=keep_warm_seconds,
        cpu_cores=envelope.cpu_cores,
        ram_gib=envelope.ram_gib,
        output_artifacts=[],
        result=result_payload,
    )


# Optional Modal Starter runtime definition (Functions/Sandboxes ONLY — NO region pinning, NO Model APIs).
try:
    import modal  # type: ignore[import-not-found]

    modal_app: Any = modal.App("gpu-studio-worker")

    @modal_app.function(cpu=2.0, memory=4096)
    def run_worker_job(envelope_dict: dict[str, Any]) -> dict[str, Any]:
        """Execute a portable job envelope on a Modal Function (auto-placed, no region pinning)."""
        envelope = WorkerJobEnvelope.model_validate(envelope_dict)
        return execute_envelope(envelope).model_dump(mode="json")

except ImportError:
    modal = None
    modal_app = None
    run_worker_job = None
