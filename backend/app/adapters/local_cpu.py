"""Local CPU adapter supporting headless Blender 5.3.0 Cycles CLI and lightweight CPU fallback."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from pathlib import Path
from typing import Any

from app.adapters.base import AdapterPolicyRejectedError, AdapterTransientError, ProviderAdapter
from app.config import Settings, detect_blender_executable
from app.core.contracts import JobSubmitRequest, ProvenanceBadge, ProviderView, TaskType


def build_blender_command(
    blender_exe: str,
    scene_path: str | Path,
    output_pattern: str | Path,
    *,
    frame: int = 1,
    render_animation: bool = False,
    cycles_device: str = "CPU",
) -> list[str]:
    """Build headless Blender CLI args with strict left-to-right flag order.

    Matches: blender -b scene.blend -E CYCLES -o out/frame_#### -f 1 -- --cycles-device CPU
    """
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


class LocalCpuAdapter(ProviderAdapter):
    """Executes headless Blender CPU renders or deterministic lightweight local CPU tasks."""

    provider_id = "local_cpu"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        blender_executable: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.settings = settings
        self.blender_executable = blender_executable
        self.timeout_seconds = timeout_seconds

    def _resolve_blender_exe(self) -> str | None:
        if self.blender_executable is not None:
            return self.blender_executable or None
        configured = self.settings.blender_executable if self.settings is not None else ""
        return detect_blender_executable(configured)

    def _resolve_timeout(self, req: JobSubmitRequest) -> float:
        payload_timeout = req.payload.get("timeout_seconds")
        if payload_timeout is not None:
            return float(payload_timeout)
        if self.timeout_seconds is not None:
            return float(self.timeout_seconds)
        if self.settings is not None:
            return float(self.settings.blender_timeout_seconds)
        return 120.0

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = (provider, job_id, attempt_id)
        scene_path = req.payload.get("scene_path")
        if TaskType(req.task_type) == TaskType.BLENDER_RENDER and scene_path:
            return await self._execute_blender_render(req, str(scene_path))
        return self._execute_cpu_fallback(req)

    async def _execute_blender_render(self, req: JobSubmitRequest, scene_path: str) -> dict[str, Any]:
        blender_exe = self._resolve_blender_exe()
        if not blender_exe:
            raise AdapterTransientError(
                self.provider_id,
                "BLENDER_NOT_FOUND",
                "Blender executable could not be located via config, PATH, or default Windows 5.3 path.",
            )

        output_pattern = str(req.payload.get("output_pattern", "out/frame_####"))
        raw_frame = req.payload.get("frame", 1)
        if isinstance(raw_frame, (bool, float)):
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "INVALID_FRAME_NUMBER",
                "Frame number must be a non-negative integer, "
                f"got {type(raw_frame).__name__}: {raw_frame!r}.",
            )
        try:
            frame = int(raw_frame)
        except (TypeError, ValueError) as exc:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "INVALID_FRAME_NUMBER",
                f"Frame number must be a non-negative integer, got: {raw_frame!r}.",
            ) from exc
        if frame < 0:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "INVALID_FRAME_NUMBER",
                f"Frame number must be >= 0, got: {frame}.",
            )
        render_animation = bool(req.payload.get("render_animation", False))
        cycles_device = str(req.payload.get("cycles_device", "CPU"))
        cmd = build_blender_command(
            blender_exe,
            scene_path,
            output_pattern,
            frame=frame,
            render_animation=render_animation,
            cycles_device=cycles_device,
        )
        timeout_s = self._resolve_timeout(req)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise AdapterTransientError(
                self.provider_id,
                "BLENDER_LAUNCH_FAILED",
                f"Failed to launch Blender subprocess: {exc}",
            ) from exc

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except TimeoutError as exc:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            raise AdapterTransientError(
                self.provider_id,
                "BLENDER_TIMEOUT",
                f"Blender headless render exceeded timeout of {timeout_s:.1f}s.",
            ) from exc

        stdout_text = stdout_bytes.decode("utf-8", errors="replace")
        stderr_text = stderr_bytes.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            snippet = (stderr_text or stdout_text).strip().replace("\n", " ")[:400]
            raise AdapterTransientError(
                self.provider_id,
                "BLENDER_FAILED",
                f"Blender exited with code {proc.returncode}: {snippet}",
            )

        return {
            "provider_id": self.provider_id,
            "mode": "BLENDER_HEADLESS_CPU",
            "command": cmd,
            "returncode": 0,
            "stdout_tail": stdout_text[-500:],
            "output_pattern": output_pattern,
            "frame": None if render_animation else frame,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }

    def _execute_cpu_fallback(self, req: JobSubmitRequest) -> dict[str, Any]:
        serialized = json.dumps(req.payload, sort_keys=True, ensure_ascii=False)
        prompt_text = str(req.payload.get("prompt", serialized))
        raw_bytes = prompt_text.encode("utf-8")
        digest = hashlib.sha256(f"{req.task_type}:{serialized}".encode()).hexdigest()
        blender_exe = self._resolve_blender_exe()
        return {
            "provider_id": self.provider_id,
            "mode": "LOCAL_CPU_FALLBACK",
            "task_type": str(req.task_type),
            "work_digest_sha256": digest,
            "byte_count": len(raw_bytes),
            "word_count": len(prompt_text.split()),
            "blender_53_detected": blender_exe is not None,
            "blender_executable": blender_exe,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
