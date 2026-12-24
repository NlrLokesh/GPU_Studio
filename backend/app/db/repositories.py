"""Typed SQLite repository covering all 13 tables in Virtual GPU Studio."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    AlertSeverity,
    AlertView,
    ArtifactBackend,
    BreakerState,
    BucketType,
    CircuitBreakerView,
    ExecutionMode,
    JobAttemptView,
    JobView,
    PrivacyLevel,
    ProjectKeyCreatedResponse,
    ProjectKeyView,
    ProjectType,
    ProjectView,
    ProvenanceBadge,
    ProviderSettingsView,
    ProviderView,
    QuotaBucketView,
    StudioSettingsView,
    VaultObjectView,
)
from app.db.database import get_connection, utc_now_iso


def _hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _slugify_project_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return (slug[:48] or "custom-app").strip("-")


def _row_to_studio_settings(row: sqlite3.Row) -> StudioSettingsView:
    keys = set(row.keys())
    return StudioSettingsView(
        strict_no_card_mode=bool(row["strict_no_card_mode"]),
        global_kill_switch=bool(row["global_kill_switch"]),
        active_artifact_backend=ArtifactBackend(row["active_artifact_backend"]),
        webhook_discord_url_ref=row["webhook_discord_url_ref"],
        windows_toast_enabled=bool(row["windows_toast_enabled"]),
        mcp_bridge_enabled=bool(row["mcp_bridge_enabled"]) if "mcp_bridge_enabled" in keys else True,
        last_mcp_activity_at=row["last_mcp_activity_at"] if "last_mcp_activity_at" in keys else None,
        updated_at=row["updated_at"],
    )


def _row_to_provider_settings(row: sqlite3.Row) -> ProviderSettingsView:
    return ProviderSettingsView(
        provider_id=row["provider_id"],
        enabled=bool(row["enabled"]),
        portal_spend_limit_confirmed=bool(row["portal_spend_limit_confirmed"]),
        soft_cap_pct=float(row["soft_cap_pct"]),
        warning_pct=float(row["warning_pct"]),
        cost_safety_multiplier=float(row["cost_safety_multiplier"]),
        custom_concurrency_cap=row["custom_concurrency_cap"],
        priority_weight=int(row["priority_weight"]),
        updated_at=row["updated_at"],
    )


def _row_to_breaker(row: sqlite3.Row) -> CircuitBreakerView:
    return CircuitBreakerView(
        provider_id=row["provider_id"],
        state=BreakerState(row["state"]),
        consecutive_failures=int(row["consecutive_failures"]),
        first_failure_at=row["first_failure_at"],
        last_failure_at=row["last_failure_at"],
        last_error_code=row["last_error_code"],
        last_error_message=row["last_error_message"],
        tripped_at=row["tripped_at"],
        cooldown_until=row["cooldown_until"],
        requires_founder_ack=bool(row["requires_founder_ack"]),
    )


def _row_to_quota(row: sqlite3.Row) -> QuotaBucketView:
    local_used = float(row["local_estimated_used"])
    operator_used = (
        float(row["operator_verified_used"]) if row["operator_verified_used"] is not None else None
    )
    live_rem = float(row["live_api_remaining"]) if row["live_api_remaining"] is not None else None
    hard_allowance = float(row["hard_allowance"])

    if live_rem is not None:
        badge = ProvenanceBadge.LIVE_PROVIDER_API
    elif operator_used is not None:
        badge = ProvenanceBadge.OPERATOR_VERIFIED
    else:
        badge = ProvenanceBadge.LOCAL_ESTIMATE

    effective_used = max(operator_used, local_used) if operator_used is not None else local_used
    if hard_allowance > 0.0:
        utilization_pct = round((effective_used / hard_allowance) * 100.0, 2)
    else:
        utilization_pct = 100.0 if effective_used > 0.0 else 0.0

    return QuotaBucketView(
        quota_id=row["quota_id"],
        provider_id=row["provider_id"],
        unit=row["unit"],
        reset_cadence=row["reset_cadence"],
        reset_day_of_month=row["reset_day_of_month"],
        period_start_at=row["period_start_at"],
        period_end_at=row["period_end_at"],
        hard_allowance=hard_allowance,
        soft_stop_limit=float(row["soft_stop_limit"]),
        local_estimated_used=local_used,
        operator_verified_used=operator_used,
        operator_verified_at=row["operator_verified_at"],
        live_api_remaining=live_rem,
        live_api_updated_at=row["live_api_updated_at"],
        effective_used=effective_used,
        utilization_pct=utilization_pct,
        provenance_badge=badge,
    )


def _row_to_alert(row: sqlite3.Row) -> AlertView:
    return AlertView(
        alert_id=row["alert_id"],
        severity=AlertSeverity(row["severity"]),
        category=row["category"],
        provider_id=row["provider_id"],
        job_id=row["job_id"],
        title=row["title"],
        message=row["message"],
        acknowledged=bool(row["acknowledged"]),
        webhook_dispatched=bool(row["webhook_dispatched"]),
        created_at=row["created_at"],
    )


def _row_to_attempt(row: sqlite3.Row) -> JobAttemptView:
    return JobAttemptView(
        attempt_id=row["attempt_id"],
        job_id=row["job_id"],
        attempt_number=int(row["attempt_number"]),
        provider_id=row["provider_id"],
        status=row["status"],
        http_status=row["http_status"],
        cold_start_ms=row["cold_start_ms"],
        wall_duration_ms=row["wall_duration_ms"],
        estimated_usd_equiv=float(row["estimated_usd_equiv"]),
        remote_job_ref=row["remote_job_ref"],
        error_detail=row["error_detail"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )


def _row_to_job(row: sqlite3.Row, attempts: list[JobAttemptView] | None = None) -> JobView:
    attempt_list = attempts or []
    result_raw = row["result_json"]
    return JobView(
        job_id=row["job_id"],
        parent_batch_id=row["parent_batch_id"],
        project_id=row["project_id"],
        lane=row["lane"],
        execution_mode=ExecutionMode(row["execution_mode"]),
        task_type=row["task_type"],
        vram_min_gb=float(row["vram_min_gb"]),
        privacy_level=PrivacyLevel(row["privacy_level"]),
        commercial_flag=bool(row["commercial_flag"]),
        max_budget_usd_equiv=float(row["max_budget_usd_equiv"]),
        fallback_policy=row["fallback_policy"],
        status=row["status"],
        selected_provider_id=row["selected_provider_id"],
        idempotency_key=row["idempotency_key"],
        payload=json.loads(row["payload_json"]),
        result=json.loads(result_raw) if result_raw else None,
        error_message=row["error_message"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        updated_at=row["updated_at"],
        attempts=attempt_list,
        failover_chain=[a.provider_id for a in attempt_list],
    )


def _row_to_vault_object(row: sqlite3.Row) -> VaultObjectView:
    return VaultObjectView(
        object_key=row["object_key"],
        storage_backend=row["storage_backend"],
        bucket_name=row["bucket_name"],
        project_id=row["project_id"],
        object_type=row["object_type"],
        size_bytes=int(row["size_bytes"]),
        sha256=row["sha256"],
        pinned=bool(row["pinned"]),
        expires_at=row["expires_at"],
        deleted_at=row["deleted_at"],
        created_at=row["created_at"],
    )


class StudioRepository:
    """Data access layer for all 13 tables in the Virtual GPU Studio SQLite database."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    # ── Diagnostics ──────────────────────────────────────────────────────────

    def list_table_names(self) -> list[str]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            return [str(r["name"]) for r in rows]

    def get_journal_mode(self) -> str:
        with get_connection(self.db_path) as conn:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]) if row else "unknown"

    # ── studio_settings ──────────────────────────────────────────────────────

    def get_studio_settings(self) -> StudioSettingsView:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM studio_settings WHERE id = 1").fetchone()
            if row is None:
                raise RuntimeError("studio_settings singleton row (id=1) is missing; run init_db first.")
            return _row_to_studio_settings(row)

    def update_studio_settings(
        self,
        *,
        strict_no_card_mode: bool | None = None,
        global_kill_switch: bool | None = None,
        active_artifact_backend: ArtifactBackend | str | None = None,
        webhook_discord_url_ref: str | None = None,
        update_webhook_ref: bool = False,
        windows_toast_enabled: bool | None = None,
        mcp_bridge_enabled: bool | None = None,
        last_mcp_activity_at: str | None = None,
    ) -> StudioSettingsView:
        updates: list[str] = []
        params: list[Any] = []
        if strict_no_card_mode is not None:
            updates.append("strict_no_card_mode = ?")
            params.append(int(strict_no_card_mode))
        if global_kill_switch is not None:
            updates.append("global_kill_switch = ?")
            params.append(int(global_kill_switch))
        if active_artifact_backend is not None:
            backend_val = (
                active_artifact_backend.value
                if isinstance(active_artifact_backend, ArtifactBackend)
                else str(active_artifact_backend)
            )
            updates.append("active_artifact_backend = ?")
            params.append(backend_val)
        if update_webhook_ref:
            updates.append("webhook_discord_url_ref = ?")
            params.append(webhook_discord_url_ref)
        if windows_toast_enabled is not None:
            updates.append("windows_toast_enabled = ?")
            params.append(int(windows_toast_enabled))
        if mcp_bridge_enabled is not None:
            updates.append("mcp_bridge_enabled = ?")
            params.append(int(mcp_bridge_enabled))
        if last_mcp_activity_at is not None:
            updates.append("last_mcp_activity_at = ?")
            params.append(last_mcp_activity_at)

        updates.append("updated_at = ?")
        params.append(utc_now_iso())

        with get_connection(self.db_path) as conn:
            conn.execute(f"UPDATE studio_settings SET {', '.join(updates)} WHERE id = 1", params)
            row = conn.execute("SELECT * FROM studio_settings WHERE id = 1").fetchone()
            assert row is not None
            return _row_to_studio_settings(row)

    # ── providers / provider_settings ────────────────────────────────────────

    def _assemble_provider(self, conn: sqlite3.Connection, row: sqlite3.Row) -> ProviderView:
        pid = str(row["provider_id"])
        settings_row = conn.execute(
            "SELECT * FROM provider_settings WHERE provider_id = ?", (pid,)
        ).fetchone()
        breaker_row = conn.execute("SELECT * FROM circuit_breakers WHERE provider_id = ?", (pid,)).fetchone()
        quota_rows = conn.execute(
            "SELECT * FROM quota_buckets WHERE provider_id = ? ORDER BY quota_id", (pid,)
        ).fetchall()
        assert settings_row is not None and breaker_row is not None

        bucket = BucketType(row["bucket"])
        locked_reason = PERMANENTLY_LOCKED_PROVIDERS.get(pid)
        if locked_reason is None and bucket == BucketType.SUNSET_WATCHLIST:
            locked_reason = "SUNSET_WATCHLIST_BLOCKED"

        return ProviderView(
            provider_id=pid,
            display_name=row["display_name"],
            bucket=bucket,
            lane=row["lane"],
            supports_commercial=bool(row["supports_commercial"]),
            allows_private_data=bool(row["allows_private_data"]),
            max_vram_gb=float(row["max_vram_gb"]),
            max_concurrency=int(row["max_concurrency"]),
            supported_tasks=json.loads(row["supported_tasks_json"]),
            pricing_rates=json.loads(row["pricing_rates_json"]),
            data_source_badge=ProvenanceBadge(row["data_source_badge"]),
            portal_url=row["portal_url"],
            locked_reason=locked_reason,
            settings=_row_to_provider_settings(settings_row),
            breaker=_row_to_breaker(breaker_row),
            quotas=[_row_to_quota(qr) for qr in quota_rows],
        )

    def list_providers(self) -> list[ProviderView]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT p.* FROM providers p
                JOIN provider_settings ps ON p.provider_id = ps.provider_id
                ORDER BY ps.priority_weight ASC, p.provider_id ASC
                """
            ).fetchall()
            return [self._assemble_provider(conn, row) for row in rows]

    def get_provider(self, provider_id: str) -> ProviderView | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM providers WHERE provider_id = ?", (provider_id,)).fetchone()
            if row is None:
                return None
            return self._assemble_provider(conn, row)

    def update_provider_settings(
        self,
        provider_id: str,
        *,
        enabled: bool | None = None,
        portal_spend_limit_confirmed: bool | None = None,
        soft_cap_pct: float | None = None,
        warning_pct: float | None = None,
        cost_safety_multiplier: float | None = None,
        custom_concurrency_cap: int | None = None,
        priority_weight: int | None = None,
    ) -> ProviderSettingsView:
        updates: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(int(enabled))
        if portal_spend_limit_confirmed is not None:
            updates.append("portal_spend_limit_confirmed = ?")
            params.append(int(portal_spend_limit_confirmed))
        if soft_cap_pct is not None:
            updates.append("soft_cap_pct = ?")
            params.append(soft_cap_pct)
        if warning_pct is not None:
            updates.append("warning_pct = ?")
            params.append(warning_pct)
        if cost_safety_multiplier is not None:
            updates.append("cost_safety_multiplier = ?")
            params.append(cost_safety_multiplier)
        if custom_concurrency_cap is not None:
            updates.append("custom_concurrency_cap = ?")
            params.append(custom_concurrency_cap)
        if priority_weight is not None:
            updates.append("priority_weight = ?")
            params.append(priority_weight)

        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(provider_id)

        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                f"UPDATE provider_settings SET {', '.join(updates)} WHERE provider_id = ?",
                params,
            )
            if cur.rowcount == 0:
                raise LookupError(f"Provider not found: {provider_id}")
            row = conn.execute(
                "SELECT * FROM provider_settings WHERE provider_id = ?", (provider_id,)
            ).fetchone()
            assert row is not None
            return _row_to_provider_settings(row)

    def update_provider_badge(self, provider_id: str, badge: ProvenanceBadge) -> None:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE providers SET data_source_badge = ? WHERE provider_id = ?",
                (badge.value, provider_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Provider not found: {provider_id}")

    # ── circuit_breakers ─────────────────────────────────────────────────────

    def get_breaker(self, provider_id: str) -> CircuitBreakerView:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM circuit_breakers WHERE provider_id = ?", (provider_id,)
            ).fetchone()
            if row is None:
                raise LookupError(f"Circuit breaker not found for provider: {provider_id}")
            return _row_to_breaker(row)

    def update_breaker(
        self,
        provider_id: str,
        *,
        state: BreakerState | str | None = None,
        consecutive_failures: int | None = None,
        first_failure_at: str | None = None,
        update_first_failure_at: bool = False,
        last_failure_at: str | None = None,
        update_last_failure_at: bool = False,
        last_error_code: str | None = None,
        update_last_error_code: bool = False,
        last_error_message: str | None = None,
        update_last_error_message: bool = False,
        tripped_at: str | None = None,
        update_tripped_at: bool = False,
        cooldown_until: str | None = None,
        update_cooldown_until: bool = False,
        requires_founder_ack: bool | None = None,
    ) -> CircuitBreakerView:
        updates: list[str] = []
        params: list[Any] = []
        if state is not None:
            updates.append("state = ?")
            params.append(state.value if isinstance(state, BreakerState) else str(state))
        if consecutive_failures is not None:
            updates.append("consecutive_failures = ?")
            params.append(consecutive_failures)
        if update_first_failure_at:
            updates.append("first_failure_at = ?")
            params.append(first_failure_at)
        if update_last_failure_at:
            updates.append("last_failure_at = ?")
            params.append(last_failure_at)
        if update_last_error_code:
            updates.append("last_error_code = ?")
            params.append(last_error_code)
        if update_last_error_message:
            updates.append("last_error_message = ?")
            params.append(last_error_message)
        if update_tripped_at:
            updates.append("tripped_at = ?")
            params.append(tripped_at)
        if update_cooldown_until:
            updates.append("cooldown_until = ?")
            params.append(cooldown_until)
        if requires_founder_ack is not None:
            updates.append("requires_founder_ack = ?")
            params.append(int(requires_founder_ack))

        if not updates:
            return self.get_breaker(provider_id)

        params.append(provider_id)
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                f"UPDATE circuit_breakers SET {', '.join(updates)} WHERE provider_id = ?",
                params,
            )
            if cur.rowcount == 0:
                raise LookupError(f"Circuit breaker not found for provider: {provider_id}")
            row = conn.execute(
                "SELECT * FROM circuit_breakers WHERE provider_id = ?", (provider_id,)
            ).fetchone()
            assert row is not None
            return _row_to_breaker(row)

    # ── quota_buckets ────────────────────────────────────────────────────────

    def get_quotas(self, provider_id: str | None = None) -> list[QuotaBucketView]:
        with get_connection(self.db_path) as conn:
            if provider_id is not None:
                rows = conn.execute(
                    "SELECT * FROM quota_buckets WHERE provider_id = ? ORDER BY quota_id",
                    (provider_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM quota_buckets ORDER BY provider_id, quota_id").fetchall()
            return [_row_to_quota(r) for r in rows]

    def get_quota(self, quota_id: str) -> QuotaBucketView | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            return _row_to_quota(row) if row else None

    def increment_local_usage(self, quota_id: str, delta: float) -> QuotaBucketView:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE quota_buckets SET local_estimated_used = local_estimated_used + ? WHERE quota_id = ?",
                (delta, quota_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Quota bucket not found: {quota_id}")
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            assert row is not None
            return _row_to_quota(row)

    def set_operator_recalibration(
        self, quota_id: str, observed_used: float, now: str | None = None
    ) -> QuotaBucketView:
        ts = now or utc_now_iso()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE quota_buckets
                SET local_estimated_used = ?, operator_verified_used = ?, operator_verified_at = ?
                WHERE quota_id = ?
                """,
                (observed_used, observed_used, ts, quota_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Quota bucket not found: {quota_id}")
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            assert row is not None
            return _row_to_quota(row)

    def set_live_api_remaining(
        self, quota_id: str, remaining: float, now: str | None = None
    ) -> QuotaBucketView:
        ts = now or utc_now_iso()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE quota_buckets SET live_api_remaining = ?, live_api_updated_at = ? WHERE quota_id = ?",
                (remaining, ts, quota_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Quota bucket not found: {quota_id}")
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            assert row is not None
            return _row_to_quota(row)

    def set_local_estimated_used(self, quota_id: str, used_value: float) -> QuotaBucketView:
        """Set local_estimated_used directly (clamped >= 0.0) after storage pruning/resync."""
        clamped = max(0.0, float(used_value))
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE quota_buckets SET local_estimated_used = ? WHERE quota_id = ?",
                (clamped, quota_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Quota bucket not found: {quota_id}")
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            assert row is not None
            return _row_to_quota(row)

    def reset_quota_period(
        self, quota_id: str, period_start_at: str, period_end_at: str | None = None
    ) -> QuotaBucketView:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE quota_buckets
                SET period_start_at = ?, period_end_at = ?,
                    local_estimated_used = 0.0,
                    operator_verified_used = NULL, operator_verified_at = NULL
                WHERE quota_id = ?
                """,
                (period_start_at, period_end_at, quota_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Quota bucket not found: {quota_id}")
            row = conn.execute("SELECT * FROM quota_buckets WHERE quota_id = ?", (quota_id,)).fetchone()
            assert row is not None
            return _row_to_quota(row)

    # ── cost_ledger ──────────────────────────────────────────────────────────

    def record_cost_ledger(
        self,
        *,
        provider_id: str,
        unit: str,
        raw_quantity: float,
        safety_multiplier: float,
        billed_quantity: float,
        usd_equiv: float = 0.0,
        source: ProvenanceBadge = ProvenanceBadge.LOCAL_ESTIMATE,
        job_id: str | None = None,
        attempt_id: str | None = None,
        notes: str | None = None,
    ) -> str:
        ledger_id = f"led_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO cost_ledger (
                    ledger_id, provider_id, job_id, attempt_id, unit, raw_quantity,
                    safety_multiplier, billed_quantity, usd_equiv, source, notes, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ledger_id,
                    provider_id,
                    job_id,
                    attempt_id,
                    unit,
                    raw_quantity,
                    safety_multiplier,
                    billed_quantity,
                    usd_equiv,
                    source.value,
                    notes,
                    now,
                ),
            )
        return ledger_id

    def list_cost_ledger(
        self,
        *,
        provider_id: str | None = None,
        job_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if provider_id is not None:
            clauses.append("provider_id = ?")
            params.append(provider_id)
        if job_id is not None:
            clauses.append("job_id = ?")
            params.append(job_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM cost_ledger {where_sql} ORDER BY recorded_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ── alerts ───────────────────────────────────────────────────────────────

    def create_alert(
        self,
        *,
        severity: AlertSeverity,
        category: str,
        title: str,
        message: str,
        provider_id: str | None = None,
        job_id: str | None = None,
        webhook_dispatched: bool = False,
    ) -> AlertView:
        alert_id = f"alt_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO alerts (
                    alert_id, severity, category, provider_id, job_id,
                    title, message, acknowledged, webhook_dispatched, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    alert_id,
                    severity.value,
                    category,
                    provider_id,
                    job_id,
                    title,
                    message,
                    int(webhook_dispatched),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
            assert row is not None
            return _row_to_alert(row)

    def list_alerts(self, *, unacked_only: bool = False, limit: int = 100) -> list[AlertView]:
        where_sql = "WHERE acknowledged = 0" if unacked_only else ""
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM alerts {where_sql} ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [_row_to_alert(r) for r in rows]

    def ack_alert(self, alert_id: str) -> AlertView:
        with get_connection(self.db_path) as conn:
            cur = conn.execute("UPDATE alerts SET acknowledged = 1 WHERE alert_id = ?", (alert_id,))
            if cur.rowcount == 0:
                raise LookupError(f"Alert not found: {alert_id}")
            row = conn.execute("SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)).fetchone()
            assert row is not None
            return _row_to_alert(row)

    def mark_alert_webhook_dispatched(self, alert_id: str) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute("UPDATE alerts SET webhook_dispatched = 1 WHERE alert_id = ?", (alert_id,))

    # ── projects & project_api_keys ──────────────────────────────────────────

    @staticmethod
    def _row_to_project(r: sqlite3.Row) -> ProjectView:
        keys = set(r.keys())
        raw_ptype = str(r["project_type"]) if "project_type" in keys and r["project_type"] else "OTHER"
        try:
            ptype = ProjectType(raw_ptype)
        except ValueError:
            ptype = ProjectType.OTHER
        return ProjectView(
            project_id=r["project_id"],
            name=r["name"],
            default_commercial=bool(r["default_commercial"]),
            default_privacy=PrivacyLevel(r["default_privacy"]),
            daily_usd_equiv_cap=float(r["daily_usd_equiv_cap"]),
            rpm_limit=int(r["rpm_limit"]),
            active=bool(r["active"]),
            project_type=ptype,
            local_origin=r["local_origin"] if "local_origin" in keys else None,
            is_sample=bool(r["is_sample"]) if "is_sample" in keys else False,
            created_at=r["created_at"],
            active_key_count=int(r["active_key_count"]),
        )

    def list_projects(self) -> list[ProjectView]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM project_api_keys k
                        WHERE k.project_id = p.project_id AND k.revoked = 0) AS active_key_count
                FROM projects p
                ORDER BY p.is_sample ASC, p.project_id ASC
                """
            ).fetchall()
            return [self._row_to_project(r) for r in rows]

    def get_project(self, project_id: str) -> ProjectView | None:
        with get_connection(self.db_path) as conn:
            r = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM project_api_keys k
                        WHERE k.project_id = p.project_id AND k.revoked = 0) AS active_key_count
                FROM projects p
                WHERE p.project_id = ?
                """,
                (project_id,),
            ).fetchone()
            if r is None:
                return None
            return self._row_to_project(r)

    def create_project(
        self,
        *,
        name: str,
        project_type: ProjectType | str = ProjectType.WEBSITE,
        default_commercial: bool = False,
        default_privacy: PrivacyLevel | str = PrivacyLevel.PRIVATE_SENSITIVE,
        local_origin: str | None = None,
        daily_usd_equiv_cap: float = 0.0,
        rpm_limit: int = 60,
    ) -> ProjectView:
        base_slug = _slugify_project_name(name)
        now = utc_now_iso()
        ptype_val = project_type.value if isinstance(project_type, ProjectType) else str(project_type)
        priv_val = (
            default_privacy.value
            if isinstance(default_privacy, PrivacyLevel)
            else str(default_privacy)
        )

        with get_connection(self.db_path) as conn:
            candidate_id = base_slug
            suffix = 2
            while (
                conn.execute(
                    "SELECT 1 FROM projects WHERE project_id = ?", (candidate_id,)
                ).fetchone()
                is not None
            ):
                candidate_id = f"{base_slug}-{suffix}"
                suffix += 1

            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, default_commercial, default_privacy,
                    daily_usd_equiv_cap, rpm_limit, active, project_type,
                    local_origin, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 0, ?)
                """,
                (
                    candidate_id,
                    name.strip(),
                    int(default_commercial),
                    priv_val,
                    float(daily_usd_equiv_cap),
                    int(rpm_limit),
                    ptype_val,
                    local_origin,
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT p.*, 0 AS active_key_count FROM projects p WHERE p.project_id = ?
                """,
                (candidate_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_project(row)

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        project_type: ProjectType | str | None = None,
        default_commercial: bool | None = None,
        default_privacy: PrivacyLevel | str | None = None,
        active: bool | None = None,
        local_origin: str | None = None,
        update_local_origin: bool = False,
        daily_usd_equiv_cap: float | None = None,
        rpm_limit: int | None = None,
    ) -> ProjectView:
        updates: list[str] = []
        params: list[Any] = []
        if name is not None:
            updates.append("name = ?")
            params.append(name.strip())
        if project_type is not None:
            ptype_val = project_type.value if isinstance(project_type, ProjectType) else str(project_type)
            updates.append("project_type = ?")
            params.append(ptype_val)
        if default_commercial is not None:
            updates.append("default_commercial = ?")
            params.append(int(default_commercial))
        if default_privacy is not None:
            priv_val = (
                default_privacy.value
                if isinstance(default_privacy, PrivacyLevel)
                else str(default_privacy)
            )
            updates.append("default_privacy = ?")
            params.append(priv_val)
        if active is not None:
            updates.append("active = ?")
            params.append(int(active))
        if update_local_origin:
            updates.append("local_origin = ?")
            params.append(local_origin)
        if daily_usd_equiv_cap is not None:
            updates.append("daily_usd_equiv_cap = ?")
            params.append(float(daily_usd_equiv_cap))
        if rpm_limit is not None:
            updates.append("rpm_limit = ?")
            params.append(int(rpm_limit))

        if not updates:
            existing = self.get_project(project_id)
            if existing is None:
                raise LookupError(f"Project not found: {project_id}")
            return existing

        params.append(project_id)
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                f"UPDATE projects SET {', '.join(updates)} WHERE project_id = ?",
                params,
            )
            if cur.rowcount == 0:
                raise LookupError(f"Project not found: {project_id}")
            r = conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM project_api_keys k
                        WHERE k.project_id = p.project_id AND k.revoked = 0) AS active_key_count
                FROM projects p
                WHERE p.project_id = ?
                """,
                (project_id,),
            ).fetchone()
            assert r is not None
            return self._row_to_project(r)

    def delete_project(self, project_id: str) -> bool:
        """Delete a project, revoking all keys and safely cleaning job FK references."""
        with get_connection(self.db_path) as conn:
            exists = conn.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if exists is None:
                raise LookupError(f"Project not found: {project_id}")

            conn.execute(
                "UPDATE project_api_keys SET revoked = 1 WHERE project_id = ?",
                (project_id,),
            )
            conn.execute(
                "UPDATE r2_objects SET project_id = NULL WHERE project_id = ?",
                (project_id,),
            )
            conn.execute(
                "DELETE FROM job_attempts WHERE job_id IN (SELECT job_id FROM jobs WHERE project_id = ?)",
                (project_id,),
            )
            conn.execute("DELETE FROM jobs WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
        return True

    def create_project_key(
        self, project_id: str, label: str, scopes: list[str]
    ) -> ProjectKeyCreatedResponse:
        key_id = f"key_{uuid.uuid4().hex[:16]}"
        raw_api_key = f"gstudio_{secrets.token_urlsafe(32)}"
        key_prefix = raw_api_key[:14]
        key_hash = _hash_api_key(raw_api_key)
        now = utc_now_iso()

        with get_connection(self.db_path) as conn:
            exists = conn.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
            if exists is None:
                raise LookupError(f"Project not found: {project_id}")
            conn.execute(
                """
                INSERT INTO project_api_keys (
                    key_id, project_id, label, key_prefix, key_hash, scopes_json,
                    revoked, last_used_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?)
                """,
                (key_id, project_id, label, key_prefix, key_hash, json.dumps(scopes), now),
            )

        return ProjectKeyCreatedResponse(
            key_id=key_id,
            project_id=project_id,
            label=label,
            key_prefix=key_prefix,
            raw_api_key=raw_api_key,
            scopes=scopes,
            created_at=now,
        )

    def verify_project_api_key(self, raw_api_key: str) -> dict[str, Any] | None:
        """Verify raw API key via SHA-256 against active project_api_keys and update last_used_at."""
        if not raw_api_key:
            return None
        key_hash = _hash_api_key(raw_api_key)
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT key_id, project_id, label, key_prefix, scopes_json
                FROM project_api_keys
                WHERE key_hash = ? AND revoked = 0
                """,
                (key_hash,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE project_api_keys SET last_used_at = ? WHERE key_id = ?",
                (now, row["key_id"]),
            )
            return {
                "key_id": str(row["key_id"]),
                "project_id": str(row["project_id"]),
                "label": str(row["label"]),
                "key_prefix": str(row["key_prefix"]),
                "scopes": json.loads(row["scopes_json"]),
                "last_used_at": now,
            }

    def list_project_keys(self, project_id: str) -> list[ProjectKeyView]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT key_id, project_id, label, key_prefix, scopes_json,
                       revoked, last_used_at, created_at
                FROM project_api_keys
                WHERE project_id = ?
                ORDER BY created_at DESC
                """,
                (project_id,),
            ).fetchall()
            return [
                ProjectKeyView(
                    key_id=r["key_id"],
                    project_id=r["project_id"],
                    label=r["label"],
                    key_prefix=r["key_prefix"],
                    scopes=json.loads(r["scopes_json"]),
                    revoked=bool(r["revoked"]),
                    last_used_at=r["last_used_at"],
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def revoke_project_key(self, project_id: str, key_id: str) -> ProjectKeyView:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE project_api_keys SET revoked = 1 WHERE project_id = ? AND key_id = ?",
                (project_id, key_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Project API key not found: {project_id}/{key_id}")
            r = conn.execute(
                """
                SELECT key_id, project_id, label, key_prefix, scopes_json,
                       revoked, last_used_at, created_at
                FROM project_api_keys WHERE key_id = ?
                """,
                (key_id,),
            ).fetchone()
            assert r is not None
            return ProjectKeyView(
                key_id=r["key_id"],
                project_id=r["project_id"],
                label=r["label"],
                key_prefix=r["key_prefix"],
                scopes=json.loads(r["scopes_json"]),
                revoked=bool(r["revoked"]),
                last_used_at=r["last_used_at"],
                created_at=r["created_at"],
            )

    # ── jobs & job_attempts ──────────────────────────────────────────────────

    def create_job(
        self,
        *,
        project_id: str,
        lane: str,
        execution_mode: str,
        task_type: str,
        vram_min_gb: float,
        privacy_level: str,
        commercial_flag: bool,
        max_budget_usd_equiv: float,
        fallback_policy: str,
        status: str,
        payload: dict[str, Any],
        parent_batch_id: str | None = None,
        selected_provider_id: str | None = None,
        idempotency_key: str | None = None,
        error_message: str | None = None,
    ) -> JobView:
        job_id = f"job_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, parent_batch_id, project_id, lane, execution_mode, task_type,
                    vram_min_gb, privacy_level, commercial_flag, max_budget_usd_equiv,
                    fallback_policy, status, selected_provider_id, idempotency_key,
                    payload_json, result_json, error_message,
                    created_at, started_at, completed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL, ?)
                """,
                (
                    job_id,
                    parent_batch_id,
                    project_id,
                    lane,
                    execution_mode,
                    task_type,
                    vram_min_gb,
                    privacy_level,
                    int(commercial_flag),
                    max_budget_usd_equiv,
                    fallback_policy,
                    status,
                    selected_provider_id,
                    idempotency_key,
                    json.dumps(payload),
                    error_message,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            assert row is not None
            return _row_to_job(row, [])

    def get_job(self, job_id: str) -> JobView | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                return None
            attempt_rows = conn.execute(
                "SELECT * FROM job_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
                (job_id,),
            ).fetchall()
            return _row_to_job(row, [_row_to_attempt(ar) for ar in attempt_rows])

    def get_job_by_idempotency_key(self, idempotency_key: str) -> JobView | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
            if row is None:
                return None
            attempt_rows = conn.execute(
                "SELECT * FROM job_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
                (row["job_id"],),
            ).fetchall()
            return _row_to_job(row, [_row_to_attempt(ar) for ar in attempt_rows])

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        selected_provider_id: str | None = None,
        update_selected_provider: bool = False,
        result: dict[str, Any] | None = None,
        update_result: bool = False,
        error_message: str | None = None,
        update_error_message: bool = False,
        started_at: str | None = None,
        completed_at: str | None = None,
    ) -> JobView:
        updates: list[str] = []
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if update_selected_provider:
            updates.append("selected_provider_id = ?")
            params.append(selected_provider_id)
        if update_result:
            updates.append("result_json = ?")
            params.append(json.dumps(result) if result is not None else None)
        if update_error_message:
            updates.append("error_message = ?")
            params.append(error_message)
        if started_at is not None:
            updates.append("started_at = ?")
            params.append(started_at)
        if completed_at is not None:
            updates.append("completed_at = ?")
            params.append(completed_at)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(job_id)

        with get_connection(self.db_path) as conn:
            cur = conn.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE job_id = ?", params)
            if cur.rowcount == 0:
                raise LookupError(f"Job not found: {job_id}")
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            attempt_rows = conn.execute(
                "SELECT * FROM job_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
                (job_id,),
            ).fetchall()
            assert row is not None
            return _row_to_job(row, [_row_to_attempt(ar) for ar in attempt_rows])

    def list_jobs(
        self,
        *,
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[JobView]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM jobs {where_sql} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            jobs: list[JobView] = []
            for row in rows:
                attempt_rows = conn.execute(
                    "SELECT * FROM job_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
                    (row["job_id"],),
                ).fetchall()
                jobs.append(_row_to_job(row, [_row_to_attempt(ar) for ar in attempt_rows]))
            return jobs

    def create_job_attempt(
        self,
        *,
        job_id: str,
        attempt_number: int,
        provider_id: str,
        status: str = "RUNNING",
    ) -> JobAttemptView:
        attempt_id = f"att_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO job_attempts (
                    attempt_id, job_id, attempt_number, provider_id, status,
                    http_status, cold_start_ms, wall_duration_ms, estimated_usd_equiv,
                    remote_job_ref, error_detail, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 0.0, NULL, NULL, ?, NULL)
                """,
                (attempt_id, job_id, attempt_number, provider_id, status, now),
            )
            row = conn.execute("SELECT * FROM job_attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()
            assert row is not None
            return _row_to_attempt(row)

    def complete_job_attempt(
        self,
        attempt_id: str,
        *,
        status: str,
        http_status: int | None = None,
        cold_start_ms: int | None = None,
        wall_duration_ms: int | None = None,
        estimated_usd_equiv: float = 0.0,
        remote_job_ref: str | None = None,
        error_detail: str | None = None,
    ) -> JobAttemptView:
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE job_attempts
                SET status = ?, http_status = ?, cold_start_ms = ?, wall_duration_ms = ?,
                    estimated_usd_equiv = ?, remote_job_ref = ?, error_detail = ?, completed_at = ?
                WHERE attempt_id = ?
                """,
                (
                    status,
                    http_status,
                    cold_start_ms,
                    wall_duration_ms,
                    estimated_usd_equiv,
                    remote_job_ref,
                    error_detail,
                    now,
                    attempt_id,
                ),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Job attempt not found: {attempt_id}")
            row = conn.execute("SELECT * FROM job_attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()
            assert row is not None
            return _row_to_attempt(row)

    def list_job_attempts(self, job_id: str) -> list[JobAttemptView]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM job_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
                (job_id,),
            ).fetchall()
            return [_row_to_attempt(r) for r in rows]

    # ── r2_objects (Artifact Vault) ──────────────────────────────────────────

    def list_vault_objects(
        self,
        *,
        storage_backend: str | None = None,
        include_deleted: bool = False,
    ) -> list[VaultObjectView]:
        clauses: list[str] = []
        params: list[Any] = []
        if storage_backend is not None:
            clauses.append("storage_backend = ?")
            params.append(storage_backend)
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM r2_objects {where_sql} ORDER BY created_at DESC",
                params,
            ).fetchall()
            return [_row_to_vault_object(r) for r in rows]

    def insert_vault_object(
        self,
        *,
        object_key: str,
        storage_backend: str,
        bucket_name: str,
        object_type: str,
        size_bytes: int,
        sha256: str,
        project_id: str | None = None,
        pinned: bool = False,
        expires_at: str | None = None,
    ) -> VaultObjectView:
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO r2_objects (
                    object_key, storage_backend, bucket_name, project_id, object_type,
                    size_bytes, sha256, pinned, expires_at, deleted_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    object_key,
                    storage_backend,
                    bucket_name,
                    project_id,
                    object_type,
                    size_bytes,
                    sha256,
                    int(pinned),
                    expires_at,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM r2_objects WHERE object_key = ?", (object_key,)).fetchone()
            assert row is not None
            return _row_to_vault_object(row)

    def get_vault_object(
        self,
        object_key: str,
        *,
        storage_backend: str | None = None,
        include_deleted: bool = False,
    ) -> VaultObjectView | None:
        clauses: list[str] = ["object_key = ?"]
        params: list[Any] = [object_key]
        if storage_backend is not None:
            clauses.append("storage_backend = ?")
            params.append(storage_backend)
        if not include_deleted:
            clauses.append("deleted_at IS NULL")
        where_sql = " AND ".join(clauses)
        with get_connection(self.db_path) as conn:
            row = conn.execute(f"SELECT * FROM r2_objects WHERE {where_sql}", params).fetchone()
            return _row_to_vault_object(row) if row is not None else None

    def get_vault_objects_by_keys(self, object_keys: list[str]) -> list[VaultObjectView]:
        if not object_keys:
            return []
        placeholders = ",".join("?" for _ in object_keys)
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM r2_objects WHERE object_key IN ({placeholders})",
                object_keys,
            ).fetchall()
            return [_row_to_vault_object(r) for r in rows]

    def get_active_vault_bytes(self, storage_backend: str) -> int:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) AS total_bytes "
                "FROM r2_objects WHERE storage_backend = ? AND deleted_at IS NULL",
                (storage_backend,),
            ).fetchone()
            return int(row["total_bytes"]) if row is not None else 0

    def count_active_vault_refs_by_sha256(
        self,
        sha256: str,
        *,
        storage_backend: str | None = None,
    ) -> int:
        clauses = ["sha256 = ?", "deleted_at IS NULL"]
        params: list[Any] = [sha256]
        if storage_backend is not None:
            clauses.append("storage_backend = ?")
            params.append(storage_backend)
        where_sql = " AND ".join(clauses)
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM r2_objects WHERE {where_sql}",
                params,
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0

    def mark_vault_objects_deleted(
        self,
        object_keys: list[str],
        *,
        now: str | None = None,
    ) -> None:
        if not object_keys:
            return
        ts = now or utc_now_iso()
        placeholders = ",".join("?" for _ in object_keys)
        with get_connection(self.db_path) as conn:
            conn.execute(
                f"UPDATE r2_objects SET deleted_at = ? WHERE object_key IN ({placeholders})",
                [ts, *object_keys],
            )

    def prune_expired_vault_objects(
        self,
        *,
        now: str | None = None,
        storage_backend: str | None = None,
        dry_run: bool = False,
    ) -> tuple[list[str], int]:
        ts = now or utc_now_iso()
        clauses = ["deleted_at IS NULL", "pinned = 0", "expires_at IS NOT NULL", "expires_at <= ?"]
        params: list[Any] = [ts]
        if storage_backend is not None:
            clauses.append("storage_backend = ?")
            params.append(storage_backend)
        where_sql = " AND ".join(clauses)

        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT object_key, size_bytes FROM r2_objects WHERE {where_sql}",
                params,
            ).fetchall()
            keys = [str(r["object_key"]) for r in rows]
            reclaimed = sum(int(r["size_bytes"]) for r in rows)
            if not dry_run and keys:
                placeholders = ",".join("?" for _ in keys)
                conn.execute(
                    f"UPDATE r2_objects SET deleted_at = ? WHERE object_key IN ({placeholders})",
                    [ts, *keys],
                )
            return keys, reclaimed

    # ── audit_logs ───────────────────────────────────────────────────────────

    def log_audit(
        self,
        *,
        actor: str,
        action: str,
        target_type: str,
        target_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> str:
        audit_id = f"aud_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    audit_id, actor, action, target_type, target_id, detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (audit_id, actor, action, target_type, target_id, json.dumps(detail or {}), now),
            )
        return audit_id

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            result: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                item["detail"] = json.loads(item.pop("detail_json"))
                result.append(item)
            return result
