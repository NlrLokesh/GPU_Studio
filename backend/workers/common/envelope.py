"""Shared portable job/result envelopes, SHA-256 verification, and Blender Cycles command builder."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

_OPTIX_GPU_TIERS: frozenset[str] = frozenset({"L4", "A10", "A100_40G", "A100_80G", "H100"})
_LOCAL_HTTP_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})


def compute_canonical_sha256(data: Any) -> str:
    """Return lowercase hex SHA-256 digest of canonical JSON representation of data."""
    encoded = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ArtifactRef(BaseModel):
    """Reference to a private artifact stored in Local CAS, Backblaze B2, or Cloudflare R2."""

    object_key: str
    storage_backend: str
    sha256: str
    presigned_url: str | None = None
    size_bytes: int = 0

    @field_validator("presigned_url")
    @classmethod
    def _validate_presigned_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        scheme = parsed.scheme.lower()
        if ".r2.dev" in host or ".r2.dev" in value.lower():
            raise ValueError(
                "R2_PUBLIC_DEV_URL_FORBIDDEN: Public *.r2.dev URLs are strictly prohibited; "
                "use private S3 presigned URLs only."
            )
        if not scheme or not host:
            raise ValueError(f"INVALID_PRESIGNED_URL: URL must include scheme and host, got '{value}'.")
        if scheme == "https":
            return value
        if scheme == "http" and host in _LOCAL_HTTP_HOSTS:
            return value
        raise ValueError(
            f"INSECURE_PRESIGNED_URL: Remote artifact URLs must use HTTPS (got scheme='{scheme}', "
            f"host='{host}')."
        )


class WorkerJobEnvelope(BaseModel):
    """Immutable, SHA-256-verified job envelope shared across Modal and Beam workers."""

    envelope_version: str = "1.0"
    job_id: str
    attempt_id: str
    project_id: str
    provider_id: str
    task_type: str
    gpu_tier: str = "T4"
    cpu_cores: float = 2.0
    ram_gib: float = 4.0
    payload: dict[str, Any] = Field(default_factory=dict)
    input_artifacts: list[ArtifactRef] = Field(default_factory=list)
    payload_sha256: str
    created_at: str


class WorkerResultEnvelope(BaseModel):
    """Immutable, SHA-256-verified result envelope returned by GPU workers."""

    envelope_version: str = "1.0"
    job_id: str
    attempt_id: str
    provider_id: str
    status: str
    gpu_tier: str
    wall_seconds: float = 0.0
    cold_start_seconds: float = 0.0
    keep_warm_seconds: float = 0.0
    cpu_cores: float = 0.0
    ram_gib: float = 0.0
    output_artifacts: list[ArtifactRef] = Field(default_factory=list)
    result: dict[str, Any] = Field(default_factory=dict)
    result_sha256: str
    completed_at: str


def _compute_job_payload_sha256(payload: dict[str, Any], input_artifacts: list[ArtifactRef]) -> str:
    return compute_canonical_sha256(
        {
            "payload": payload,
            "input_artifacts": [artifact.model_dump(mode="json") for artifact in input_artifacts],
        }
    )


def _compute_result_payload_sha256(result: dict[str, Any], output_artifacts: list[ArtifactRef]) -> str:
    return compute_canonical_sha256(
        {
            "result": result,
            "output_artifacts": [artifact.model_dump(mode="json") for artifact in output_artifacts],
        }
    )


def build_worker_envelope(
    *,
    job_id: str,
    attempt_id: str,
    project_id: str,
    provider_id: str,
    task_type: str,
    payload: dict[str, Any] | None = None,
    input_artifacts: list[ArtifactRef] | None = None,
    gpu_tier: str = "T4",
    cpu_cores: float = 2.0,
    ram_gib: float = 4.0,
    created_at: str | None = None,
) -> WorkerJobEnvelope:
    """Build a canonical WorkerJobEnvelope with computed payload_sha256."""
    resolved_payload = dict(payload or {})
    resolved_artifacts = list(input_artifacts or [])
    digest = _compute_job_payload_sha256(resolved_payload, resolved_artifacts)
    return WorkerJobEnvelope(
        job_id=job_id,
        attempt_id=attempt_id,
        project_id=project_id,
        provider_id=provider_id,
        task_type=task_type,
        gpu_tier=gpu_tier,
        cpu_cores=cpu_cores,
        ram_gib=ram_gib,
        payload=resolved_payload,
        input_artifacts=resolved_artifacts,
        payload_sha256=digest,
        created_at=created_at or datetime.now(UTC).isoformat(),
    )


def build_result_envelope(
    *,
    job_id: str,
    attempt_id: str,
    provider_id: str,
    status: str,
    gpu_tier: str,
    wall_seconds: float = 0.0,
    cold_start_seconds: float = 0.0,
    keep_warm_seconds: float = 0.0,
    cpu_cores: float = 0.0,
    ram_gib: float = 0.0,
    output_artifacts: list[ArtifactRef] | None = None,
    result: dict[str, Any] | None = None,
    completed_at: str | None = None,
) -> WorkerResultEnvelope:
    """Build a canonical WorkerResultEnvelope with computed result_sha256."""
    resolved_result = dict(result or {})
    resolved_artifacts = list(output_artifacts or [])
    digest = _compute_result_payload_sha256(resolved_result, resolved_artifacts)
    return WorkerResultEnvelope(
        job_id=job_id,
        attempt_id=attempt_id,
        provider_id=provider_id,
        status=status,
        gpu_tier=gpu_tier,
        wall_seconds=wall_seconds,
        cold_start_seconds=cold_start_seconds,
        keep_warm_seconds=keep_warm_seconds,
        cpu_cores=cpu_cores,
        ram_gib=ram_gib,
        output_artifacts=resolved_artifacts,
        result=resolved_result,
        result_sha256=digest,
        completed_at=completed_at or datetime.now(UTC).isoformat(),
    )


def verify_worker_envelope(envelope: WorkerJobEnvelope) -> bool:
    """Verify WorkerJobEnvelope integrity via payload_sha256 comparison."""
    expected = _compute_job_payload_sha256(envelope.payload, envelope.input_artifacts)
    return hmac.compare_digest(expected, envelope.payload_sha256.lower())


def verify_result_envelope(envelope: WorkerResultEnvelope) -> bool:
    """Verify WorkerResultEnvelope integrity via result_sha256 comparison."""
    expected = _compute_result_payload_sha256(envelope.result, envelope.output_artifacts)
    return hmac.compare_digest(expected, envelope.result_sha256.lower())


def select_blender_cycles_device(gpu_tier: str) -> str:
    """Select Blender Cycles compute backend based on GPU tier."""
    normalized = gpu_tier.strip().upper()
    if normalized in _OPTIX_GPU_TIERS:
        return "OPTIX"
    if normalized == "T4":
        return "CUDA"
    return "CPU"


def build_blender_cycles_command(
    blender_exe: str,
    scene_path: str | Path,
    output_pattern: str | Path,
    *,
    frame: int = 1,
    render_animation: bool = False,
    gpu_tier: str = "T4",
) -> list[str]:
    """Build headless Blender Cycles CLI command with strict left-to-right flag order.

    Flags appear BEFORE -f / -a; --cycles-device appears AFTER --.
    """
    cycles_device = select_blender_cycles_device(gpu_tier)
    cmd = [
        blender_exe,
        "-b",
        str(scene_path),
        "-E",
        "CYCLES",
        "-o",
        str(output_pattern),
    ]
    if render_animation:
        cmd.append("-a")
    else:
        cmd.extend(["-f", str(frame)])
    cmd.extend(["--", "--cycles-device", cycles_device])
    return cmd
