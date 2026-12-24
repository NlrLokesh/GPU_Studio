"""Shared pytest fixtures providing isolated SQLite WAL databases and silent test settings."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

# Guard module-level app = create_app() in app.main from creating stray workspace DB files
# or firing Windows toast notifications during test collection.
os.environ["STUDIO_DISABLE_OS_TOAST"] = "true"
if "STUDIO_DB_PATH" not in os.environ:
    _BOOTSTRAP_DIR = tempfile.mkdtemp(prefix="gpu_studio_pytest_bootstrap_")
    os.environ["STUDIO_DB_PATH"] = str(Path(_BOOTSTRAP_DIR) / "bootstrap.db")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.breaker import CircuitBreakerService
from app.core.chaos import ChaosRegistry
from app.core.metering import MeteringService
from app.core.policy import PolicyEngine
from app.core.router import GatewayRouter
from app.core.ws_bus import TelemetryBus
from app.db.repositories import StudioRepository
from app.main import create_app


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """Isolated temporary SQLite WAL database path per test."""
    return tmp_path / "studio.db"


@pytest.fixture()
def test_settings(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolated Settings instance with OS toast notifications strictly disabled."""
    monkeypatch.setenv("STUDIO_DISABLE_OS_TOAST", "true")
    monkeypatch.setenv("STUDIO_DB_PATH", str(db_path))
    return Settings(
        studio_db_path=str(db_path),
        studio_disable_os_toast=True,
        strict_no_card_mode=True,
        global_kill_switch=False,
        windows_toast_enabled=True,
        active_artifact_backend="local_cas",
        _env_file=None,
    )


@pytest.fixture()
def app(db_path: Path, test_settings: Settings) -> FastAPI:
    """Fresh FastAPI control-plane instance wired to the isolated temporary DB."""
    return create_app(db_path=db_path, settings=test_settings, register_adapters=False)


@pytest.fixture()
def client(app: FastAPI) -> Iterator[TestClient]:
    """FastAPI TestClient connected to the isolated test app."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def repo(app: FastAPI) -> StudioRepository:
    return app.state.repo


@pytest.fixture()
def router(app: FastAPI) -> GatewayRouter:
    return app.state.router


@pytest.fixture()
def policy(app: FastAPI) -> PolicyEngine:
    return app.state.policy


@pytest.fixture()
def breaker(app: FastAPI) -> CircuitBreakerService:
    return app.state.breaker


@pytest.fixture()
def metering(app: FastAPI) -> MeteringService:
    return app.state.metering


@pytest.fixture()
def chaos(app: FastAPI) -> ChaosRegistry:
    return app.state.chaos


@pytest.fixture()
def bus(app: FastAPI) -> TelemetryBus:
    return app.state.ws_bus
