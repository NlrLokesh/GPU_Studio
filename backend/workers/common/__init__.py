"""Shared contracts and helpers for containerized GPU workers."""

from workers.common.envelope import (
    ArtifactRef,
    WorkerJobEnvelope,
    WorkerResultEnvelope,
    build_blender_cycles_command,
    build_worker_envelope,
    compute_canonical_sha256,
    select_blender_cycles_device,
    verify_result_envelope,
    verify_worker_envelope,
)

__all__ = [
    "ArtifactRef",
    "WorkerJobEnvelope",
    "WorkerResultEnvelope",
    "build_blender_cycles_command",
    "build_worker_envelope",
    "compute_canonical_sha256",
    "select_blender_cycles_device",
    "verify_result_envelope",
    "verify_worker_envelope",
]
