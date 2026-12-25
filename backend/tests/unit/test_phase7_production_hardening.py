"""Phase 7 production hardening, release version sync, and launcher security tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import STUDIO_VERSION, Settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[3]
START_STUDIO_PS1 = REPO_ROOT / "scripts" / "start_studio.ps1"


def _find_powershell() -> str | None:
    """Return an available PowerShell executable on the current host, if any."""
    return shutil.which("powershell") or shutil.which("pwsh")


def _make_app_for_env(tmp_path: Path, studio_env: str):
    """Build an isolated FastAPI app configured with the requested studio_env."""
    db_path = tmp_path / f"studio_{studio_env.lower()}.db"
    settings = Settings(
        studio_db_path=str(db_path),
        studio_env=studio_env,
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        _env_file=None,
    )
    return create_app(db_path=db_path, settings=settings, register_adapters=False)


@pytest.mark.parametrize("prod_env", ["production", "PRODUCTION"])
def test_chaos_routes_blocked_in_production_and_audited(
    tmp_path: Path,
    prod_env: str,
) -> None:
    """All /v1/chaos/* endpoints return 403, audit each attempt, and leave chaos untouched."""
    application = _make_app_for_env(tmp_path, prod_env)
    with TestClient(application) as client:
        inject_payload = {
            "provider_id": "workers_ai",
            "fault_type": "SIMULATE_HTTP_402",
            "remaining_hits": 1,
        }

        resp_inject = client.post("/v1/chaos/inject", json=inject_payload)
        resp_delete = client.delete("/v1/chaos/inject/workers_ai")
        resp_list = client.get("/v1/chaos/faults")

        for resp in (resp_inject, resp_delete, resp_list):
            assert resp.status_code == 403
            detail = resp.json().get("detail", "")
            assert "CHAOS_DISABLED_IN_PRODUCTION" in detail

        # Chaos registry must remain completely empty (no fault injected).
        assert application.state.chaos.list_faults() == []

        # Each blocked call must write an audit_logs record with CHAOS_BLOCKED_IN_PRODUCTION.
        audit_logs = application.state.repo.list_audit_logs(limit=50)
        blocked_entries = [
            entry
            for entry in audit_logs
            if entry["action"] == "CHAOS_BLOCKED_IN_PRODUCTION"
        ]
        assert len(blocked_entries) == 3

        recorded_methods_and_paths = {
            (entry["detail"]["method"], entry["detail"]["path"])
            for entry in blocked_entries
        }
        assert recorded_methods_and_paths == {
            ("POST", "/v1/chaos/inject"),
            ("DELETE", "/v1/chaos/inject/workers_ai"),
            ("GET", "/v1/chaos/faults"),
        }
        for entry in blocked_entries:
            assert entry["actor"] == "security_guard"
            assert entry["target_type"] == "chaos"
            assert entry["detail"]["studio_env"] == "production"


@pytest.mark.parametrize("non_prod_env", ["development", "local"])
def test_chaos_routes_enabled_in_development_and_local(
    tmp_path: Path,
    non_prod_env: str,
) -> None:
    """All /v1/chaos/* endpoints remain enabled (200) in development and local environments."""
    application = _make_app_for_env(tmp_path, non_prod_env)
    with TestClient(application) as client:
        inject_payload = {
            "provider_id": "workers_ai",
            "fault_type": "SIMULATE_HTTP_402",
            "remaining_hits": 2,
        }

        resp_inject = client.post("/v1/chaos/inject", json=inject_payload)
        assert resp_inject.status_code == 200
        assert resp_inject.json()["provider_id"] == "workers_ai"
        assert resp_inject.json()["fault_type"] == "SIMULATE_HTTP_402"

        resp_list = client.get("/v1/chaos/faults")
        assert resp_list.status_code == 200
        faults = resp_list.json()
        assert len(faults) == 1
        assert faults[0]["provider_id"] == "workers_ai"

        resp_delete = client.delete("/v1/chaos/inject/workers_ai")
        assert resp_delete.status_code == 200
        assert resp_delete.json() == {"provider_id": "workers_ai", "cleared": True}
        assert application.state.chaos.list_faults() == []

        audit_logs = application.state.repo.list_audit_logs(limit=50)
        assert not any(
            entry["action"] == "CHAOS_BLOCKED_IN_PRODUCTION" for entry in audit_logs
        )


def test_release_version_1_1_1_across_config_app_and_health(
    tmp_path: Path,
) -> None:
    """Verify STUDIO_VERSION, FastAPI app.version, and GET /v1/health all report 1.1.1."""
    assert STUDIO_VERSION == "1.1.1"

    application = _make_app_for_env(tmp_path, "development")
    assert application.version == "1.1.1"

    with TestClient(application) as client:
        resp = client.get("/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["version"] == "1.1.1"


def test_start_studio_ps1_static_loopback_and_hygiene_checks() -> None:
    """Verify scripts/start_studio.ps1 exists, enforces loopback, and has no personal paths."""
    assert START_STUDIO_PS1.is_file()
    content = START_STUDIO_PS1.read_text(encoding="utf-8")
    assert "Refusing non-loopback BindHost" in content
    assert '"127.0.0.1"' in content
    assert ("C:" + "\\Users\\") not in content
    assert "-WorkingDirectory $FrontendDir" in content
    assert '"--prefix", $FrontendDir' not in content


def test_start_studio_ps1_parses_cleanly_and_refuses_non_loopback() -> None:
    """Parse scripts/start_studio.ps1 via PowerShell AST and verify non-loopback refusal."""
    ps_exe = _find_powershell()
    if ps_exe is None:
        pytest.skip("PowerShell executable not available on this platform")

    parse_cmd = (
        "$tokens = $null; $errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{START_STUDIO_PS1}', [ref]$tokens, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { "
        "$errors | ForEach-Object { Write-Error $_.Message }; exit 1 "
        "} "
        "Write-Output 'PARSE_OK'"
    )
    parse_proc = subprocess.run(
        [ps_exe, "-NoProfile", "-NonInteractive", "-Command", parse_cmd],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert parse_proc.returncode == 0, f"PowerShell parse failed: {parse_proc.stderr}"
    assert "PARSE_OK" in parse_proc.stdout

    for bad_host in ("0.0.0.0", "192.168.1.50"):
        refuse_proc = subprocess.run(
            [
                ps_exe,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(START_STUDIO_PS1),
                "-BindHost",
                bad_host,
                "-BackendOnly",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert refuse_proc.returncode != 0, (
            f"Expected scripts/start_studio.ps1 to refuse non-loopback host {bad_host}"
        )
        combined = f"{refuse_proc.stdout}\n{refuse_proc.stderr}"
        assert "Refusing non-loopback BindHost" in combined
        assert bad_host in combined
