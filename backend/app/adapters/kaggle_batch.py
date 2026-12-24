"""Kaggle Free Notebooks (Lane B) batch adapter with queue watchdog and zero-tunnel enforcement."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.adapters.base import (
    AdapterPolicyRejectedError,
    AdapterSoftCapError,
    AdapterTransientError,
    ProviderAdapter,
)
from app.config import Settings
from app.core.alerts import AlertService
from app.core.breaker import CircuitBreakerService
from app.core.contracts import (
    AlertSeverity,
    BreakerState,
    JobSubmitRequest,
    ProvenanceBadge,
    ProviderView,
    TelemetryEventType,
)
from app.core.metering import MeteringService
from app.db.database import utc_now_iso
from app.db.repositories import StudioRepository
from workers.common.envelope import compute_canonical_sha256
from workers.templates.notebook_builder import generate_kaggle_kernel_files
from workers.templates.tunnel_scanner import scan_payload_for_banned_tunnels

CliRunner = Callable[[list[str], Path], Awaitable[tuple[int, str, str]]]


def _policy_reason_from_value_error(message: str) -> str:
    if ":" in message:
        prefix = message.split(":", 1)[0].strip().upper()
        if prefix.replace("_", "").isalnum():
            return prefix
    return "KAGGLE_PAYLOAD_REJECTED"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class KaggleBatchAdapter(ProviderAdapter):
    """Official Kaggle CLI batch adapter targeting free T4 x2 notebooks (non-commercial only)."""

    provider_id = "kaggle"

    def __init__(
        self,
        repo: StudioRepository,
        breaker: CircuitBreakerService,
        metering: MeteringService,
        alerts: AlertService,
        *,
        settings: Settings | None = None,
        cli_runner: CliRunner | None = None,
        work_dir: str | Path | None = None,
        queued_watchdog_seconds: float | None = None,
        poll_interval_seconds: float | None = None,
    ) -> None:
        self.repo = repo
        self.breaker = breaker
        self.metering = metering
        self.alerts = alerts
        self.settings = settings
        self.cli_runner = cli_runner
        self._work_dir = Path(work_dir) if work_dir is not None else None
        self._queued_watchdog_seconds = queued_watchdog_seconds
        self._poll_interval_seconds = poll_interval_seconds

    def _resolve_work_dir(self) -> Path:
        if self._work_dir is not None:
            return self._work_dir
        if self.settings is not None:
            return Path(self.settings.kaggle_work_dir)
        return Path("data/kaggle_runs")

    def _resolve_watchdog_seconds(self) -> float:
        if self._queued_watchdog_seconds is not None:
            return float(self._queued_watchdog_seconds)
        if self.settings is not None:
            return float(self.settings.kaggle_queued_watchdog_seconds)
        return 900.0

    def _resolve_poll_interval_seconds(self) -> float:
        if self._poll_interval_seconds is not None:
            return float(self._poll_interval_seconds)
        if self.settings is not None:
            return float(self.settings.kaggle_poll_interval_seconds)
        return 10.0

    def _resolve_max_session_hours(self) -> float:
        if self.settings is not None:
            return float(self.settings.kaggle_max_session_hours)
        return 12.0

    def _resolve_kaggle_exe(self) -> str:
        if self.settings is not None and self.settings.kaggle_cli_executable:
            return self.settings.kaggle_cli_executable
        which_path = shutil.which("kaggle")
        return which_path or "kaggle"

    async def _run_cli(self, cmd: list[str], cwd: Path) -> tuple[int, str, str]:
        if self.cli_runner is not None:
            return await self.cli_runner(cmd, cwd)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(cwd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise AdapterTransientError(
                self.provider_id,
                "KAGGLE_CLI_NOT_FOUND",
                f"Failed to execute official Kaggle CLI '{cmd[0]}': {exc}",
            ) from exc

        stdout_bytes, stderr_bytes = await proc.communicate()
        return (
            int(proc.returncode or 0),
            stdout_bytes.decode("utf-8", errors="replace"),
            stderr_bytes.decode("utf-8", errors="replace"),
        )

    async def _trip_queue_watchdog(self, job_id: str, watchdog_s: float) -> None:
        msg = (
            f"Kaggle kernel stayed QUEUED for >= {watchdog_s:.2f}s and was aborted for fallback."
        )
        now = utc_now_iso()
        current = self.repo.get_breaker(self.provider_id)
        updated = self.repo.update_breaker(
            self.provider_id,
            state=BreakerState.DEGRADED_SLOW,
            consecutive_failures=max(current.consecutive_failures, 1),
            first_failure_at=current.first_failure_at or now,
            update_first_failure_at=True,
            last_failure_at=now,
            update_last_failure_at=True,
            last_error_code="KAGGLE_QUEUE_WATCHDOG_TIMEOUT",
            update_last_error_code=True,
            last_error_message=msg,
            update_last_error_message=True,
            requires_founder_ack=False,
        )
        await self.breaker.ws_bus.emit(
            TelemetryEventType.PROVIDER_STATE_CHANGED,
            {
                "provider_id": updated.provider_id,
                "state": updated.state,
                "consecutive_failures": updated.consecutive_failures,
                "requires_founder_ack": updated.requires_founder_ack,
                "last_error_code": updated.last_error_code,
                "last_error_message": updated.last_error_message,
                "reason": "KAGGLE_QUEUE_WATCHDOG_TIMEOUT",
            },
            provider_id=self.provider_id,
            job_id=job_id,
        )
        await self.alerts.fire(
            severity=AlertSeverity.WARNING,
            category="QUEUE_WATCHDOG",
            title="Kaggle queue watchdog aborted stalled job",
            message=msg,
            provider_id=self.provider_id,
            job_id=job_id,
        )
        raise AdapterTransientError(
            self.provider_id,
            "KAGGLE_QUEUE_WATCHDOG_TIMEOUT",
            msg,
        )

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = provider

        # 1. NON_COMMERCIAL_ONLY guardrail
        if req.commercial_flag:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "COMMERCIAL_POLICY_BLOCKED",
                "Kaggle Free Notebooks prohibit commercial workloads.",
            )

        # 2. Static reverse-tunnel scan guardrail
        tunnel_hit = scan_payload_for_banned_tunnels(req.payload)
        if tunnel_hit is not None:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "TUNNEL_BANNED",
                f"Reverse tunnel pattern '{tunnel_hit}' is strictly prohibited on Kaggle.",
            )

        # 3. Max session cap (12.0 hours default)
        max_session_hours = self._resolve_max_session_hours()
        raw_session_hours = req.payload.get("session_hours", 1.0)
        try:
            session_hours = float(raw_session_hours)
        except (TypeError, ValueError) as exc:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "KAGGLE_SESSION_CAP_EXCEEDED",
                f"Invalid session_hours value: {raw_session_hours!r}.",
            ) from exc
        if not math.isfinite(session_hours) or session_hours <= 0.0 or session_hours > max_session_hours:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "KAGGLE_SESSION_CAP_EXCEEDED",
                f"Requested session_hours={session_hours:.2f} exceeds Kaggle max {max_session_hours:.2f}h.",
            )

        # 4. Rolling 7-day kaggle_gpu_hours soft cap (27.0 / 30.0)
        quota = self.repo.get_quota("kaggle_gpu_hours")
        if quota is not None and quota.soft_stop_limit > 0.0 and (
            quota.effective_used >= quota.soft_stop_limit
            or quota.effective_used + session_hours > quota.soft_stop_limit
        ):
            raise AdapterSoftCapError(
                self.provider_id,
                "KAGGLE_SOFT_CAP_REACHED",
                f"Kaggle quota kaggle_gpu_hours would exceed soft cap "
                f"({quota.effective_used:.2f} + {session_hours:.2f} > {quota.soft_stop_limit:.2f}h).",
            )

        # 5. Generate tunnel-free, secret-free kernel files
        input_artifacts = req.payload.get("input_artifacts")
        username = str(req.payload.get("kaggle_username") or "gpu-studio")
        gpu_enabled = bool(req.payload.get("gpu_enabled", True))
        slug_suffix = str(req.payload["slug_suffix"]) if req.payload.get("slug_suffix") else None
        try:
            script_py, metadata_json = generate_kaggle_kernel_files(
                job_id=job_id,
                task_type=str(req.task_type),
                payload=req.payload,
                input_artifacts=input_artifacts if isinstance(input_artifacts, list) else None,
                username=username,
                gpu_enabled=gpu_enabled,
                slug_suffix=slug_suffix,
            )
        except ValueError as exc:
            msg = str(exc)
            raise AdapterPolicyRejectedError(
                self.provider_id,
                _policy_reason_from_value_error(msg),
                msg,
            ) from exc

        run_dir = self._resolve_work_dir() / job_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "kernel.py").write_text(script_py, encoding="utf-8")
        (run_dir / "kernel-metadata.json").write_text(
            json.dumps(metadata_json, indent=2), encoding="utf-8"
        )

        # 6. Official Kaggle CLI push -> poll status -> download output
        kaggle_exe = self._resolve_kaggle_exe()
        kernel_ref = str(metadata_json["id"])

        push_rc, push_out, push_err = await self._run_cli(
            [kaggle_exe, "kernels", "push", "-p", str(run_dir)], run_dir
        )
        if push_rc != 0:
            snippet = (push_err or push_out).strip().replace("\n", " ")[:400]
            raise AdapterTransientError(
                self.provider_id,
                "KAGGLE_PUSH_FAILED",
                f"Kaggle kernels push failed (exit {push_rc}): {snippet}",
            )

        watchdog_s = self._resolve_watchdog_seconds()
        poll_interval_s = self._resolve_poll_interval_seconds()
        queued_since: float | None = None

        while True:
            status_rc, status_out, status_err = await self._run_cli(
                [kaggle_exe, "kernels", "status", kernel_ref], run_dir
            )
            if status_rc != 0:
                snippet = (status_err or status_out).strip().replace("\n", " ")[:400]
                raise AdapterTransientError(
                    self.provider_id,
                    "KAGGLE_STATUS_FAILED",
                    f"Kaggle kernels status failed (exit {status_rc}): {snippet}",
                )

            combined_upper = f"{status_out} {status_err}".upper()
            if "QUEUED" in combined_upper:
                now_mono = time.monotonic()
                if queued_since is None:
                    queued_since = now_mono
                if (now_mono - queued_since) >= watchdog_s:
                    await self._trip_queue_watchdog(job_id, watchdog_s)
            elif "COMPLETE" in combined_upper:
                break
            elif "ERROR" in combined_upper or "CANCEL" in combined_upper:
                snippet = (status_out or status_err).strip().replace("\n", " ")[:400]
                raise AdapterTransientError(
                    self.provider_id,
                    "KAGGLE_KERNEL_FAILED",
                    f"Kaggle kernel '{kernel_ref}' terminated with error/cancel: {snippet}",
                )
            else:
                queued_since = None

            if poll_interval_s > 0.0:
                await asyncio.sleep(poll_interval_s)

        out_dir = run_dir / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        dl_rc, dl_out, dl_err = await self._run_cli(
            [kaggle_exe, "kernels", "output", kernel_ref, "-p", str(out_dir)], out_dir
        )
        if dl_rc != 0:
            snippet = (dl_err or dl_out).strip().replace("\n", " ")[:400]
            raise AdapterTransientError(
                self.provider_id,
                "KAGGLE_OUTPUT_FAILED",
                f"Kaggle kernels output failed (exit {dl_rc}): {snippet}",
            )

        output_files: list[dict[str, Any]] = []
        for file_path in sorted(p for p in out_dir.rglob("*") if p.is_file()):
            output_files.append(
                {
                    "path": str(file_path),
                    "sha256": _sha256_file(file_path),
                    "size_bytes": file_path.stat().st_size,
                }
            )

        primary_sha256 = (
            str(output_files[0]["sha256"])
            if output_files
            else compute_canonical_sha256({"kernel_ref": kernel_ref, "job_id": job_id})
        )

        billed_hours = max(0.0, float(req.payload.get("actual_gpu_hours", session_hours)))
        if quota is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="kaggle_gpu_hours",
                raw_quantity=billed_hours,
                unit="gpu_hours",
                job_id=job_id,
                attempt_id=attempt_id,
                safety_multiplier=1.0,
                notes=f"Kaggle kernel {kernel_ref} (T4 x2)",
            )

        return {
            "provider_id": self.provider_id,
            "accelerator": "T4 x2",
            "kernel_ref": kernel_ref,
            "output_files": output_files,
            "sha256": primary_sha256,
            "gpu_hours_used": billed_hours,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
