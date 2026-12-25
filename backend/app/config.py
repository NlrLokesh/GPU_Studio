"""Application configuration and environment detection for Virtual GPU Studio."""

from __future__ import annotations

import shutil
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_BLENDER_WINDOWS_PATH = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
STUDIO_VERSION = "1.1.1"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or an optional local .env file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    studio_host: str = "127.0.0.1"
    studio_port: int = 8787
    studio_db_path: str = "data/gpu_studio.db"
    studio_env: str = "development"
    studio_require_api_key: bool = False
    antigravity_mcp_config_path: str = ""
    strict_no_card_mode: bool = True
    global_kill_switch: bool = False
    windows_toast_enabled: bool = True
    studio_disable_os_toast: bool = False
    webhook_discord_url_ref: str | None = None
    active_artifact_backend: str = "local_cas"
    blender_executable: str = ""
    studio_vault_dir: str = "vault/cas"
    b2_endpoint_url: str = ""
    b2_bucket_name: str = ""
    b2_region: str = "us-west-004"
    blender_timeout_seconds: int = 120
    adapter_http_timeout_seconds: float = 30.0
    r2_account_id: str = ""
    r2_bucket_name: str = ""
    r2_endpoint_url: str = ""
    modal_app_name: str = "gpu-studio-worker"
    modal_endpoint_url: str = ""
    beam_endpoint_url: str = ""
    kaggle_cli_executable: str = ""
    kaggle_queued_watchdog_seconds: float = 900.0
    kaggle_poll_interval_seconds: float = 10.0
    kaggle_max_session_hours: float = 12.0
    kaggle_work_dir: str = "data/kaggle_runs"
    colab_output_dir: str = "data/colab_notebooks"
    uvx_executable: str = ""


def detect_blender_executable(configured: str = "") -> str | None:
    """Locate a Blender executable via explicit config, PATH, or the default Windows 5.3 path."""
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)

    which_path = shutil.which("blender")
    if which_path:
        return which_path

    if DEFAULT_BLENDER_WINDOWS_PATH.is_file():
        return str(DEFAULT_BLENDER_WINDOWS_PATH)

    return None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached default Settings instance."""
    return Settings()
