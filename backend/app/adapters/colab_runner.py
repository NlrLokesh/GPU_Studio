"""Google Colab Free GPU (Lane B) adapter supporting official colab-mcp bridge and .ipynb export."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.adapters.base import (
    AdapterPolicyRejectedError,
    AdapterSoftCapError,
    ProviderAdapter,
)
from app.config import Settings
from app.core.contracts import JobSubmitRequest, ProvenanceBadge, ProviderView
from app.core.metering import MeteringService
from app.db.repositories import StudioRepository
from workers.templates.notebook_builder import (
    _assert_no_embedded_secrets,
    _assert_private_artifact_urls,
    generate_colab_notebook,
)
from workers.templates.tunnel_scanner import scan_payload_for_banned_tunnels

COLAB_MCP_COMMAND: list[str] = [
    "uvx",
    "--from",
    "git+https://github.com/googlecolab/colab-mcp",
    "colab-mcp",
]


def _policy_reason_from_value_error(message: str) -> str:
    if ":" in message:
        prefix = message.split(":", 1)[0].strip().upper()
        if prefix.replace("_", "").isalnum():
            return prefix
    return "COLAB_PAYLOAD_REJECTED"


class ColabRunnerAdapter(ProviderAdapter):
    """ToS-compliant Google Colab adapter (colab-mcp bridge or nbformat v4.5 export)."""

    provider_id = "colab"

    def __init__(
        self,
        repo: StudioRepository,
        metering: MeteringService,
        *,
        settings: Settings | None = None,
        output_dir: str | Path | None = None,
        uvx_probe: Callable[[], str | None] | None = None,
    ) -> None:
        self.repo = repo
        self.metering = metering
        self.settings = settings
        self._output_dir = Path(output_dir) if output_dir is not None else None
        self.uvx_probe = uvx_probe

    def _resolve_output_dir(self) -> Path:
        if self._output_dir is not None:
            return self._output_dir
        if self.settings is not None:
            return Path(self.settings.colab_output_dir)
        return Path("data/colab_notebooks")

    def _probe_uvx(self) -> str | None:
        if self.uvx_probe is not None:
            return self.uvx_probe()
        if self.settings is not None and self.settings.uvx_executable:
            configured = Path(self.settings.uvx_executable)
            if configured.is_file():
                return str(configured)
        which_path = shutil.which("uvx")
        if which_path:
            return which_path
        user_profile = os.environ.get("USERPROFILE", "")
        if user_profile:
            candidate = Path(user_profile) / ".local" / "bin" / "uvx.exe"
            if candidate.is_file():
                return str(candidate)
        return None

    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        _ = provider

        # 1. Static tunnel scan
        tunnel_hit = scan_payload_for_banned_tunnels(req.payload)
        if tunnel_hit is not None:
            raise AdapterPolicyRejectedError(
                self.provider_id,
                "TUNNEL_BANNED",
                f"Reverse tunnel pattern '{tunnel_hit}' is strictly prohibited on Google Colab.",
            )

        # 2. Reject embedded secrets & public *.r2.dev / insecure HTTP URLs
        input_artifacts = req.payload.get("input_artifacts")
        artifacts = list(input_artifacts) if isinstance(input_artifacts, list) else []
        try:
            _assert_no_embedded_secrets(req.payload)
            _assert_private_artifact_urls(artifacts)
        except ValueError as exc:
            msg = str(exc)
            raise AdapterPolicyRejectedError(
                self.provider_id,
                _policy_reason_from_value_error(msg),
                msg,
            ) from exc

        # 3. Check daily colab_sessions soft cap (3.0 / 4.0)
        quota = self.repo.get_quota("colab_sessions")
        if (
            quota is not None
            and quota.soft_stop_limit > 0.0
            and quota.effective_used >= quota.soft_stop_limit
        ):
            raise AdapterSoftCapError(
                self.provider_id,
                "COLAB_SOFT_CAP_REACHED",
                f"Colab quota colab_sessions reached soft cap "
                f"({quota.effective_used:.1f}/{quota.soft_stop_limit:.1f} sessions).",
            )

        colab_mode = str(req.payload.get("colab_mode", "ipynb_export")).strip().lower()

        # Mode A: Official ToS-compliant colab-mcp bridge spec
        if colab_mode == "colab_mcp":
            uvx_path = self._probe_uvx()
            return {
                "provider_id": self.provider_id,
                "mode": "COLAB_MCP_BRIDGE",
                "command": list(COLAB_MCP_COMMAND),
                "uvx_available": uvx_path is not None,
                "uvx_path": uvx_path,
                "tos_compliant": True,
                "estimated_usd_equiv": 0.0,
                "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
            }

        # Mode B: Valid nbformat 4.5 .ipynb export (default)
        checkpoint_target = str(req.payload.get("checkpoint_target", "drive"))
        checkpoint_interval_minutes = int(req.payload.get("checkpoint_interval_minutes", 15))
        try:
            notebook = generate_colab_notebook(
                job_id=job_id,
                task_type=str(req.task_type),
                payload=req.payload,
                input_artifacts=artifacts or None,
                checkpoint_target=checkpoint_target,
                checkpoint_interval_minutes=checkpoint_interval_minutes,
            )
        except ValueError as exc:
            msg = str(exc)
            raise AdapterPolicyRejectedError(
                self.provider_id,
                _policy_reason_from_value_error(msg),
                msg,
            ) from exc

        out_dir = self._resolve_output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        notebook_path = out_dir / f"{job_id}.ipynb"
        nb_bytes = json.dumps(notebook, indent=2, ensure_ascii=False).encode("utf-8")
        notebook_path.write_bytes(nb_bytes)
        notebook_sha256 = hashlib.sha256(nb_bytes).hexdigest()

        if quota is not None:
            await self.metering.record_usage(
                provider_id=self.provider_id,
                quota_id="colab_sessions",
                raw_quantity=1.0,
                unit="sessions",
                job_id=job_id,
                attempt_id=attempt_id,
                safety_multiplier=1.0,
                notes=f"Colab nbformat 4.5 export ({checkpoint_target})",
            )

        return {
            "provider_id": self.provider_id,
            "mode": "COLAB_IPYNB_EXPORT",
            "notebook_path": str(notebook_path),
            "notebook_sha256": notebook_sha256,
            "sha256": notebook_sha256,
            "nbformat": 4,
            "nbformat_minor": 5,
            "checkpoint_target": checkpoint_target,
            "checkpoint_interval_minutes": checkpoint_interval_minutes,
            "tos_compliant": True,
            "estimated_usd_equiv": 0.0,
            "provenance_badge": ProvenanceBadge.LOCAL_ESTIMATE.value,
        }
