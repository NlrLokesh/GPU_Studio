"""Alert persistence, telemetry emission, optional Windows Toast, and Discord webhook dispatch."""

from __future__ import annotations

import logging
import os
import subprocess
import sys

import httpx

from app.config import Settings
from app.core.contracts import AlertSeverity, AlertView, TelemetryEventType
from app.core.ws_bus import TelemetryBus
from app.db.repositories import StudioRepository

logger = logging.getLogger(__name__)

_WINRT_TOAST_SCRIPT = r"""
$title = $env:GSTUDIO_TOAST_TITLE
$body = $env:GSTUDIO_TOAST_BODY
$mgr = [Windows.UI.Notifications.ToastNotificationManager,
    Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument,
    Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$tmplType = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$template = $mgr::GetTemplateContent($tmplType)
$textNodes = $template.GetElementsByTagName("text")
$null = $textNodes.Item(0).AppendChild($template.CreateTextNode($title))
$null = $textNodes.Item(1).AppendChild($template.CreateTextNode($body))
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
$notifier = $mgr::CreateToastNotifier("Virtual GPU Studio")
$notifier.Show($toast)
"""


def _resolve_webhook_url(ref: str | None) -> str | None:
    if not ref:
        return None
    stripped = ref.strip()
    if stripped.startswith("https://"):
        return stripped
    if stripped.startswith("env:"):
        env_val = os.environ.get(stripped[4:].strip(), "").strip()
        return env_val if env_val.startswith("https://") else None
    env_val = os.environ.get(stripped, "").strip()
    return env_val if env_val.startswith("https://") else None


class AlertService:
    """Creates durable alerts and fans out to WebSocket, optional Windows Toast, and optional Discord."""

    def __init__(self, repo: StudioRepository, ws_bus: TelemetryBus, settings: Settings) -> None:
        self.repo = repo
        self.ws_bus = ws_bus
        self.settings = settings

    async def fire(
        self,
        *,
        severity: AlertSeverity,
        category: str,
        title: str,
        message: str,
        provider_id: str | None = None,
        job_id: str | None = None,
    ) -> AlertView:
        alert = self.repo.create_alert(
            severity=severity,
            category=category,
            title=title,
            message=message,
            provider_id=provider_id,
            job_id=job_id,
        )
        studio_settings = self.repo.get_studio_settings()

        if studio_settings.windows_toast_enabled and not self.settings.studio_disable_os_toast:
            self._dispatch_windows_toast(severity, title, message)

        webhook_url = _resolve_webhook_url(studio_settings.webhook_discord_url_ref)
        if webhook_url:
            dispatched = await self._dispatch_discord_webhook(webhook_url, alert)
            if dispatched:
                self.repo.mark_alert_webhook_dispatched(alert.alert_id)
                alert = alert.model_copy(update={"webhook_dispatched": True})

        await self.ws_bus.emit(
            TelemetryEventType.ALERT_FIRED,
            alert.model_dump(mode="json"),
            provider_id=provider_id,
            job_id=job_id,
        )
        return alert

    def _dispatch_windows_toast(self, severity: AlertSeverity, title: str, message: str) -> None:
        if sys.platform != "win32":
            return
        try:
            env = os.environ.copy()
            env["GSTUDIO_TOAST_TITLE"] = f"[{severity.value}] {title}"[:120]
            env["GSTUDIO_TOAST_BODY"] = message[:240]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINRT_TOAST_SCRIPT],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception:
            logger.debug("Windows toast dispatch failed; continuing safely.", exc_info=True)

    async def _dispatch_discord_webhook(self, webhook_url: str, alert: AlertView) -> bool:
        try:
            content = f"**[{alert.severity}] {alert.title}**\n{alert.message}"
            if alert.provider_id:
                content += f"\nProvider: `{alert.provider_id}`"
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(webhook_url, json={"content": content[:1900]})
                return 200 <= resp.status_code < 300
        except Exception:
            logger.debug("Discord webhook dispatch failed; continuing safely.", exc_info=True)
            return False
