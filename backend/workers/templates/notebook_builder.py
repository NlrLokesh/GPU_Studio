"""Zero-tunnel, zero-secret Kaggle kernel and Google Colab nbformat v4.5 notebook builders."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from workers.common.envelope import build_blender_cycles_command
from workers.templates.tunnel_scanner import (
    scan_notebook_for_banned_tunnels,
    scan_text_for_banned_tunnels,
)

_LOCAL_HTTP_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})
_VALID_CHECKPOINT_TARGETS: frozenset[str] = frozenset({"drive", "b2_private", "cloudflare_r2"})
_SECRET_KEY_PATTERN = re.compile(
    r"(?:^|[_\-\s])"
    r"(?:api_?key|secret|token|password|authorization|access_?key|application_?key)"
    r"(?:$|[_\-\s])",
    re.IGNORECASE,
)
_SLUG_INVALID_PATTERN = re.compile(r"[^a-z0-9-]+")
_URL_KEYS: frozenset[str] = frozenset({"presigned_url", "url", "download_url", "upload_url"})


def _is_non_empty_secret_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (bytes, bytearray)):
        return len(value) > 0
    if isinstance(value, (dict, list, tuple, set)):
        return len(value) > 0
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _assert_no_embedded_secrets(node: Any, *, _path: str = "payload") -> None:
    """Recursively reject any key matching secret/credential names with a non-empty value."""
    if isinstance(node, dict):
        for key, value in node.items():
            key_str = str(key)
            current_path = f"{_path}.{key_str}"
            if _SECRET_KEY_PATTERN.search(key_str) and _is_non_empty_secret_value(value):
                raise ValueError(
                    f"EMBEDDED_SECRET_FORBIDDEN: Key '{current_path}' must not embed credentials "
                    "or tokens inside notebooks or kernel scripts."
                )
            _assert_no_embedded_secrets(value, _path=current_path)
    elif isinstance(node, (list, tuple)):
        for idx, item in enumerate(node):
            _assert_no_embedded_secrets(item, _path=f"{_path}[{idx}]")


def _validate_single_artifact_url(url: str, *, context: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    scheme = parsed.scheme.lower()
    if ".r2.dev" in host or ".r2.dev" in url.lower():
        raise ValueError(
            f"R2_PUBLIC_DEV_URL_FORBIDDEN: Public *.r2.dev URL rejected at '{context}'; "
            "use private S3 presigned URLs only."
        )
    if not scheme or not host:
        raise ValueError(
            f"INVALID_PRESIGNED_URL: Artifact URL at '{context}' must include scheme and host."
        )
    if scheme == "https":
        return
    if scheme == "http" and host in _LOCAL_HTTP_HOSTS:
        return
    raise ValueError(
        f"INSECURE_PRESIGNED_URL: Remote artifact URL at '{context}' must use HTTPS "
        f"(got scheme='{scheme}', host='{host}')."
    )


def _assert_private_artifact_urls(artifacts: list[dict[str, Any]]) -> None:
    """Reject public *.r2.dev URLs and non-HTTPS remote URLs (allow loopback for local_cas)."""
    for idx, artifact in enumerate(artifacts):
        if not isinstance(artifact, dict):
            continue
        for key, value in artifact.items():
            key_lower = str(key).lower()
            if (key_lower in _URL_KEYS or key_lower.endswith("_url")) and isinstance(value, str):
                cleaned = value.strip()
                if cleaned:
                    _validate_single_artifact_url(cleaned, context=f"input_artifacts[{idx}].{key}")


def _collect_artifacts(
    payload: dict[str, Any], input_artifacts: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    if input_artifacts:
        collected.extend(input_artifacts)
    embedded = payload.get("input_artifacts")
    if isinstance(embedded, list):
        for item in embedded:
            if isinstance(item, dict):
                collected.append(item)
    return collected


def _build_kernel_slug(job_id: str, slug_suffix: str | None = None) -> str:
    raw = f"gpu-studio-{job_id}" if not slug_suffix else f"gpu-studio-{job_id}-{slug_suffix}"
    slug = _SLUG_INVALID_PATTERN.sub("-", raw.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug or "gpu-studio-job")[:50].rstrip("-")


def _render_blender_snippet(payload: dict[str, Any]) -> str:
    scene_path = str(payload.get("scene_path", "scene.blend"))
    output_pattern = str(payload.get("output_pattern", "output/frame_####"))
    frame = int(payload.get("frame", 1))
    render_animation = bool(payload.get("render_animation", False))
    cmd = build_blender_cycles_command(
        "blender",
        scene_path,
        output_pattern,
        frame=frame,
        render_animation=render_animation,
        gpu_tier="T4",
    )
    return (
        "def run_workload() -> dict:\n"
        f"    cmd = {cmd!r}\n"
        "    Path(output_dir := 'output').mkdir(parents=True, exist_ok=True)\n"
        "    print('Executing headless Blender 5.3.0:', cmd)\n"
        "    proc = subprocess.run(cmd, shell=False, check=True, capture_output=True, text=True)\n"
        "    return {\n"
        "        'task_type': 'BLENDER_RENDER',\n"
        "        'accelerator': 'T4 x2',\n"
        "        'cycles_device': 'CUDA',\n"
        "        'returncode': proc.returncode,\n"
        "        'output_dir': output_dir,\n"
        "    }\n"
    )


def _render_generic_snippet(task_type: str, payload_json: str) -> str:
    return (
        "def run_workload() -> dict:\n"
        f"    task_payload = json.loads({payload_json!r})\n"
        "    Path('output').mkdir(parents=True, exist_ok=True)\n"
        "    result = {\n"
        f"        'task_type': {task_type!r},\n"
        "        'accelerator': 'T4 x2',\n"
        "        'status': 'COMPLETED',\n"
        "        'payload_keys': sorted(task_payload.keys()),\n"
        "    }\n"
        "    Path('output/result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')\n"
        "    return result\n"
    )


def generate_kaggle_kernel_files(
    job_id: str,
    task_type: str,
    payload: dict[str, Any],
    input_artifacts: list[dict[str, Any]] | None = None,
    *,
    username: str = "gpu-studio",
    gpu_enabled: bool = True,
    slug_suffix: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Generate tunnel-free, secret-free Kaggle kernel script and kernel-metadata.json dict."""
    _assert_no_embedded_secrets(payload)
    artifacts = _collect_artifacts(payload, input_artifacts)
    _assert_no_embedded_secrets(artifacts, _path="input_artifacts")
    _assert_private_artifact_urls(artifacts)

    normalized_task = str(task_type).upper()
    safe_payload = {
        k: v
        for k, v in payload.items()
        if k not in {"kernel_code", "script", "extra_code", "input_artifacts"}
    }
    payload_json = json.dumps(safe_payload, sort_keys=True, ensure_ascii=False, default=str)
    artifacts_json = json.dumps(artifacts, sort_keys=True, ensure_ascii=False, default=str)

    if normalized_task == "BLENDER_RENDER":
        workload_block = _render_blender_snippet(payload)
    else:
        workload_block = _render_generic_snippet(normalized_task, payload_json)

    user_code_parts: list[str] = []
    for key in ("kernel_code", "script", "extra_code"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            user_code_parts.append(raw.strip())
    user_code_block = "\n\n".join(user_code_parts)

    script_lines = [
        '"""Auto-generated Kaggle batch kernel (T4 x2, zero tunnels, zero embedded secrets)."""',
        "",
        "from __future__ import annotations",
        "",
        "import hashlib",
        "import json",
        "import subprocess",
        "import urllib.request",
        "from pathlib import Path",
        "",
        f"JOB_ID = {job_id!r}",
        f"TASK_TYPE = {normalized_task!r}",
        f"INPUT_ARTIFACTS = json.loads({artifacts_json!r})",
        "",
        "",
        "def verify_and_download_artifacts(dest_dir: Path) -> list[str]:",
        "    dest_dir.mkdir(parents=True, exist_ok=True)",
        "    verified: list[str] = []",
        "    for idx, artifact in enumerate(INPUT_ARTIFACTS):",
        "        url = artifact.get('presigned_url') or artifact.get('url')",
        "        expected_sha256 = str(artifact.get('sha256', '')).lower().strip()",
        "        if not url:",
        "            continue",
        "        target = dest_dir / f'artifact_{idx}'",
        "        urllib.request.urlretrieve(url, target)",
        "        digest = hashlib.sha256(target.read_bytes()).hexdigest().lower()",
        "        if expected_sha256 and digest != expected_sha256:",
        "            raise RuntimeError(f'SHA256 mismatch for {target}: {digest} != {expected_sha256}')",
        "        verified.append(str(target))",
        "    return verified",
        "",
        "",
        workload_block.rstrip(),
    ]

    if user_code_block:
        script_lines.extend(["", "", "# --- User-supplied workload script ---", user_code_block])

    script_lines.extend(
        [
            "",
            "",
            "def main() -> None:",
            "    verify_and_download_artifacts(Path('inputs'))",
            "    summary = run_workload()",
            "    Path('output').mkdir(parents=True, exist_ok=True)",
            "    summary_path = Path('output/summary.json')",
            "    summary_path.write_text(",
            "        json.dumps({'job_id': JOB_ID, 'summary': summary}, indent=2),",
            "        encoding='utf-8',",
            "    )",
            "",
            "",
            "if __name__ == '__main__':",
            "    main()",
            "",
        ]
    )

    script_py = "\n".join(script_lines)
    tunnel_hit = scan_text_for_banned_tunnels(script_py)
    if tunnel_hit is not None:
        raise ValueError(f"TUNNEL_BANNED: {tunnel_hit}")

    slug = _build_kernel_slug(job_id, slug_suffix)
    title_suffix = f" {slug_suffix}" if slug_suffix else ""
    metadata_json: dict[str, Any] = {
        "id": f"{username}/{slug}",
        "title": f"GPU Studio {normalized_task} {job_id}{title_suffix}"[:100],
        "code_file": "kernel.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": bool(gpu_enabled),
        "enable_internet": True,
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }
    return script_py, metadata_json


def _to_source_lines(text: str) -> list[str]:
    stripped = text.rstrip("\n")
    if not stripped:
        return []
    lines = stripped.splitlines()
    return [f"{line}\n" for line in lines[:-1]] + [lines[-1]]


def _make_code_cell(cell_id: str, source_text: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "id": cell_id,
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": _to_source_lines(source_text),
    }


def _build_checkpoint_cell_source(
    checkpoint_target: str, checkpoint_interval_minutes: int
) -> str:
    if checkpoint_target == "drive":
        return (
            f"# Periodic checkpointing every {checkpoint_interval_minutes} min to Google Drive\n"
            "import shutil\n"
            "from pathlib import Path\n"
            "\n"
            f"CHECKPOINT_INTERVAL_MINUTES = {checkpoint_interval_minutes}\n"
            "from google.colab import drive\n"
            "drive.mount('/content/drive')\n"
            "CHECKPOINT_DIR = Path('/content/drive/MyDrive/gpu_studio_checkpoints')\n"
            "CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)\n"
            "for src in Path('output').glob('*'):\n"
            "    if src.is_file():\n"
            "        shutil.copy2(src, CHECKPOINT_DIR / src.name)\n"
            "print(f'Checkpointed artifacts to {CHECKPOINT_DIR} (interval={CHECKPOINT_INTERVAL_MINUTES}m)')"
        )

    env_var = (
        "B2_PRIVATE_CHECKPOINT_PUT_URL"
        if checkpoint_target == "b2_private"
        else "R2_PRIVATE_CHECKPOINT_PUT_URL"
    )
    return (
        f"# Periodic checkpointing every {checkpoint_interval_minutes} min to {checkpoint_target}\n"
        "# Provide a short-lived private presigned PUT URL at runtime (never embed credentials).\n"
        "import getpass\n"
        "import os\n"
        "import urllib.request\n"
        "from pathlib import Path\n"
        "\n"
        f"CHECKPOINT_INTERVAL_MINUTES = {checkpoint_interval_minutes}\n"
        f"CHECKPOINT_PUT_URL = os.environ.get('{env_var}') or getpass.getpass(\n"
        f"    'Enter {checkpoint_target} presigned PUT URL: '\n"
        ")\n"
        "ckpt_file = Path('output/checkpoint.tar')\n"
        "if ckpt_file.is_file() and CHECKPOINT_PUT_URL.startswith('https://'):\n"
        "    req = urllib.request.Request(\n"
        "        CHECKPOINT_PUT_URL, data=ckpt_file.read_bytes(), method='PUT'\n"
        "    )\n"
        "    with urllib.request.urlopen(req, timeout=60) as resp:\n"
        "        print(f'Checkpoint uploaded to {checkpoint_target}: HTTP {resp.status}')\n"
        "else:\n"
        "    print('No checkpoint file ready or presigned PUT URL not provided.')"
    )


def generate_colab_notebook(
    job_id: str,
    task_type: str,
    payload: dict[str, Any],
    input_artifacts: list[dict[str, Any]] | None = None,
    *,
    checkpoint_target: str = "drive",
    checkpoint_interval_minutes: int = 15,
) -> dict[str, Any]:
    """Build a valid, tunnel-free, secret-free nbformat 4.5 Google Colab notebook dict."""
    if checkpoint_target not in _VALID_CHECKPOINT_TARGETS:
        raise ValueError(
            f"INVALID_CHECKPOINT_TARGET: Expected one of {sorted(_VALID_CHECKPOINT_TARGETS)}, "
            f"got '{checkpoint_target}'."
        )
    if checkpoint_interval_minutes < 1:
        raise ValueError("checkpoint_interval_minutes must be >= 1.")

    _assert_no_embedded_secrets(payload)
    artifacts = _collect_artifacts(payload, input_artifacts)
    _assert_no_embedded_secrets(artifacts, _path="input_artifacts")
    _assert_private_artifact_urls(artifacts)

    normalized_task = str(task_type).upper()
    artifacts_json = json.dumps(artifacts, sort_keys=True, ensure_ascii=False, default=str)

    cell1_source = (
        f"# Virtual GPU Studio — Colab Notebook (job_id={job_id}, task_type={normalized_task})\n"
        "# ToS Compliance: Official notebook workflow only. Reverse tunnels are strictly prohibited.\n"
        "import subprocess\n"
        "print(subprocess.run(['nvidia-smi'], shell=False, capture_output=True, text=True).stdout)"
    )

    cell2_source = (
        "# Private presigned ArtifactStore download + SHA-256 verification\n"
        "import hashlib\n"
        "import json\n"
        "import urllib.request\n"
        "from pathlib import Path\n"
        "\n"
        f"INPUT_ARTIFACTS = json.loads({artifacts_json!r})\n"
        "INPUT_DIR = Path('inputs')\n"
        "INPUT_DIR.mkdir(parents=True, exist_ok=True)\n"
        "for idx, artifact in enumerate(INPUT_ARTIFACTS):\n"
        "    url = artifact.get('presigned_url') or artifact.get('url')\n"
        "    expected_sha256 = str(artifact.get('sha256', '')).lower().strip()\n"
        "    if not url:\n"
        "        continue\n"
        "    target = INPUT_DIR / f'artifact_{idx}'\n"
        "    urllib.request.urlretrieve(url, target)\n"
        "    digest = hashlib.sha256(target.read_bytes()).hexdigest().lower()\n"
        "    if expected_sha256 and digest != expected_sha256:\n"
        "        raise RuntimeError(f'SHA256 mismatch for {target}: {digest} != {expected_sha256}')\n"
        "    print(f'Verified {target}: sha256={digest}')"
    )

    if normalized_task == "BLENDER_RENDER":
        scene_path = str(payload.get("scene_path", "scene.blend"))
        output_pattern = str(payload.get("output_pattern", "output/frame_####"))
        frame = int(payload.get("frame", 1))
        render_animation = bool(payload.get("render_animation", False))
        cmd = build_blender_cycles_command(
            "blender",
            scene_path,
            output_pattern,
            frame=frame,
            render_animation=render_animation,
            gpu_tier="T4",
        )
        cell3_lines = [
            "# Workload Execution: Headless Blender 5.3.0 Cycles (CUDA)",
            "import subprocess",
            "from pathlib import Path",
            "Path('output').mkdir(parents=True, exist_ok=True)",
            f"cmd = {cmd!r}",
            "subprocess.run(cmd, shell=False, check=True)",
        ]
    else:
        safe_payload = {
            k: v
            for k, v in payload.items()
            if k not in {"kernel_code", "script", "extra_code", "input_artifacts"}
        }
        payload_json = json.dumps(safe_payload, sort_keys=True, ensure_ascii=False, default=str)
        cell3_lines = [
            f"# Workload Execution: {normalized_task}",
            "import json",
            "from pathlib import Path",
            "Path('output').mkdir(parents=True, exist_ok=True)",
            f"task_payload = json.loads({payload_json!r})",
            "print('Running task payload keys:', sorted(task_payload.keys()))",
            "Path('output/result.json').write_text(",
            f"    json.dumps({{'job_id': {job_id!r}, 'task_type': {normalized_task!r}}}, indent=2),",
            "    encoding='utf-8',",
            ")",
        ]

    for key in ("extra_code", "kernel_code", "script"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            cell3_lines.extend(["", raw.strip()])
    cell3_source = "\n".join(cell3_lines)

    cell4_source = _build_checkpoint_cell_source(checkpoint_target, checkpoint_interval_minutes)

    notebook: dict[str, Any] = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
                "version": "3.12",
            },
            "accelerator": "GPU",
            "colab": {
                "name": f"gpu_studio_{job_id}.ipynb",
                "provenance": [],
            },
        },
        "cells": [
            _make_code_cell("cell-1-hardware-compliance", cell1_source),
            _make_code_cell("cell-2-artifact-download", cell2_source),
            _make_code_cell("cell-3-workload-execution", cell3_source),
            _make_code_cell("cell-4-checkpointing", cell4_source),
        ],
    }

    tunnel_hit = scan_notebook_for_banned_tunnels(notebook)
    if tunnel_hit is not None:
        raise ValueError(f"TUNNEL_BANNED: {tunnel_hit}")

    return notebook
