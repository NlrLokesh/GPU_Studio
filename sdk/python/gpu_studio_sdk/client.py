"""Sync and async httpx clients for the Virtual GPU Studio control plane."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from types import TracebackType
from typing import Any

import httpx

from gpu_studio_sdk.errors import (
    AuthenticationError,
    ConfirmationRequiredError,
    GpuStudioError,
    KillSwitchActiveError,
    PolicyRejectedError,
    QuotaExhaustedError,
)
from gpu_studio_sdk.models import (
    AlertItem,
    ClusterStatus,
    FanoutResult,
    JobResult,
    ProviderStatus,
    StudioSettings,
)

DEFAULT_BASE_URL = "http://127.0.0.1:8787"
_QUOTA_ERROR_MARKERS: tuple[str, ...] = (
    "SOFT_CAP_LOCKED",
    "EXHAUSTED_STOPPED",
    "SOFT_CAP_REACHED",
    "HTTP_402_EXHAUSTED",
    "DAILY_QUOTA_EXHAUSTED",
)


def _resolve_headers(api_key: str | None) -> dict[str, str]:
    resolved = api_key if api_key is not None else os.environ.get("GPU_STUDIO_API_KEY")
    headers = {"Accept": "application/json"}
    if isinstance(resolved, str) and resolved.strip():
        headers["X-API-Key"] = resolved.strip()
    return headers


def _extract_error_code(detail: str, fallback: str) -> str:
    head, sep, _ = detail.partition(":")
    if sep and head.strip() and head.strip().replace("_", "").isalnum():
        return head.strip()
    return fallback


def _parse_response_json(response: httpx.Response) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return response.text


def _raise_for_http_error(response: httpx.Response, parsed: Any) -> None:
    if response.status_code < 400:
        return

    payload = dict(parsed) if isinstance(parsed, Mapping) else None
    detail = (
        str(parsed.get("detail"))
        if isinstance(parsed, Mapping) and "detail" in parsed
        else f"HTTP {response.status_code} from {response.request.method} {response.request.url.path}"
    )
    upper_detail = detail.upper()

    if response.status_code == 401:
        raise AuthenticationError(
            detail,
            code=_extract_error_code(detail, "AUTHENTICATION_ERROR"),
            status_code=401,
            detail=detail,
            payload=payload,
        )

    if response.status_code in {402, 429} or any(marker in upper_detail for marker in _QUOTA_ERROR_MARKERS):
        raise QuotaExhaustedError(
            detail,
            code=_extract_error_code(detail, "QUOTA_EXHAUSTED"),
            status_code=response.status_code,
            detail=detail,
            payload=payload,
        )

    if "KILL_SWITCH" in upper_detail:
        raise KillSwitchActiveError(
            detail,
            code=_extract_error_code(detail, "KILL_SWITCH_ACTIVE"),
            status_code=response.status_code,
            detail=detail,
            payload=payload,
        )

    if response.status_code == 403:
        raise PolicyRejectedError(
            detail,
            code=_extract_error_code(detail, "POLICY_REJECTED"),
            status_code=403,
            detail=detail,
            payload=payload,
        )

    raise GpuStudioError(
        detail,
        code=_extract_error_code(detail, f"HTTP_{response.status_code}"),
        status_code=response.status_code,
        detail=detail,
        payload=payload,
    )


def _check_job_submission_result(job: JobResult) -> JobResult:
    err_text = job.error_message or ""
    upper_err = err_text.upper()

    if job.status == "BLOCKED_KILL_SWITCH":
        raise KillSwitchActiveError(
            err_text or "Global kill switch is engaged.",
            code=_extract_error_code(err_text, "KILL_SWITCH_ACTIVE"),
            status_code=200,
            detail=err_text or "Global kill switch is engaged.",
            payload=job.model_dump(mode="json"),
        )

    if job.status == "POLICY_REJECTED":
        if any(marker in upper_err for marker in _QUOTA_ERROR_MARKERS):
            raise QuotaExhaustedError(
                err_text or "Provider quota exhausted or soft-cap locked.",
                code=_extract_error_code(err_text, "QUOTA_EXHAUSTED"),
                status_code=200,
                detail=err_text,
                payload=job.model_dump(mode="json"),
            )
        raise PolicyRejectedError(
            err_text or "Job rejected by studio policy engine.",
            code=_extract_error_code(err_text, "POLICY_REJECTED"),
            status_code=200,
            detail=err_text or "Job rejected by studio policy engine.",
            payload=job.model_dump(mode="json"),
        )

    if job.status == "FAILED" and any(marker in upper_err for marker in _QUOTA_ERROR_MARKERS):
        raise QuotaExhaustedError(
            err_text,
            code=_extract_error_code(err_text, "QUOTA_EXHAUSTED"),
            status_code=200,
            detail=err_text,
            payload=job.model_dump(mode="json"),
        )

    return job


def _check_fanout_result(result: FanoutResult, *, raise_on_preview: bool) -> FanoutResult:
    if result.status == "PREVIEW_REQUIRED" or result.requires_confirmation:
        if raise_on_preview:
            reason = result.confirmation_reason or "Fan-out batch requires explicit confirmation."
            raise ConfirmationRequiredError(
                reason,
                code="PREVIEW_REQUIRED",
                status_code=200,
                detail=reason,
                payload=result.model_dump(mode="json"),
            )
        return result

    if result.status == "BLOCKED_KILL_SWITCH":
        raise KillSwitchActiveError(
            result.confirmation_reason or "Global kill switch is engaged.",
            code="KILL_SWITCH_ACTIVE",
            status_code=200,
            detail=result.confirmation_reason or "Global kill switch is engaged.",
            payload=result.model_dump(mode="json"),
        )

    if result.status == "POLICY_REJECTED":
        reason = result.confirmation_reason or "Fan-out batch rejected by policy engine."
        raise PolicyRejectedError(
            reason,
            code=_extract_error_code(reason, "POLICY_REJECTED"),
            status_code=200,
            detail=reason,
            payload=result.model_dump(mode="json"),
        )

    return result


def _build_cluster_status(
    health: Any,
    providers: Any,
    studio_settings: Any,
    alerts: Any,
) -> ClusterStatus:
    health_map = dict(health) if isinstance(health, Mapping) else {}
    studio_model = (
        StudioSettings.model_validate(studio_settings) if isinstance(studio_settings, Mapping) else None
    )
    provider_models = [
        ProviderStatus.model_validate(item)
        for item in (providers if isinstance(providers, list) else [])
        if isinstance(item, Mapping)
    ]
    alert_models = [
        AlertItem.model_validate(item)
        for item in (alerts if isinstance(alerts, list) else [])
        if isinstance(item, Mapping) and not bool(item.get("acknowledged", False))
    ]
    return ClusterStatus(
        status=str(health_map.get("status", "ok")),
        version=health_map.get("version"),
        strict_no_card_mode=(
            studio_model.strict_no_card_mode
            if studio_model is not None
            else bool(health_map.get("strict_no_card_mode", True))
        ),
        global_kill_switch=(
            studio_model.global_kill_switch
            if studio_model is not None
            else bool(health_map.get("global_kill_switch", False))
        ),
        active_artifact_backend=(
            studio_model.active_artifact_backend if studio_model is not None else None
        ),
        active_providers_count=int(health_map.get("active_providers_count", 0) or 0),
        blender_53_detected=bool(health_map.get("blender_53_detected", False)),
        providers=provider_models,
        alerts=alert_models,
        health=health_map,
        studio_settings=studio_model,
    )


def _build_inference_payload(
    *,
    project_id: str,
    task_type: str,
    payload: dict[str, Any] | None,
    privacy_level: str,
    commercial_flag: bool,
    vram_min_gb: float,
    max_budget_usd_equiv: float,
    fallback_policy: str,
    preferred_provider_id: str | None,
    required_provider_id: str | None,
    idempotency_key: str | None,
) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "lane": "LANE_A",
        "execution_mode": "SINGLE_FASTEST",
        "task_type": task_type,
        "payload": payload or {},
        "privacy_level": privacy_level,
        "commercial_flag": commercial_flag,
        "vram_min_gb": vram_min_gb,
        "max_budget_usd_equiv": max_budget_usd_equiv,
        "fallback_policy": fallback_policy,
        "preferred_provider_id": preferred_provider_id,
        "required_provider_id": required_provider_id,
        "idempotency_key": idempotency_key,
    }


def _build_training_payload(
    *,
    project_id: str,
    payload: dict[str, Any] | None,
    task_type: str,
    target: str,
    privacy_level: str,
    commercial_flag: bool,
    vram_min_gb: float,
    max_budget_usd_equiv: float,
    fallback_policy: str,
    idempotency_key: str | None,
) -> dict[str, Any]:
    normalized_target = target.lower()
    if normalized_target not in {"auto", "kaggle", "colab"}:
        raise ValueError(f"Unsupported training target '{target}'. Use 'auto', 'kaggle', or 'colab'.")
    preferred = normalized_target if normalized_target in {"kaggle", "colab"} else None
    required = normalized_target if normalized_target in {"kaggle", "colab"} else None
    return {
        "project_id": project_id,
        "lane": "LANE_B",
        "execution_mode": "SINGLE_FASTEST",
        "task_type": task_type,
        "payload": payload or {},
        "privacy_level": privacy_level,
        "commercial_flag": commercial_flag,
        "vram_min_gb": vram_min_gb,
        "max_budget_usd_equiv": max_budget_usd_equiv,
        "fallback_policy": fallback_policy,
        "preferred_provider_id": preferred,
        "required_provider_id": required,
        "idempotency_key": idempotency_key,
    }


def _build_fanout_payload(
    *,
    project_id: str,
    task_type: str,
    shards: list[dict[str, Any]],
    lane: str,
    privacy_level: str,
    commercial_flag: bool,
    vram_min_gb: float,
    max_budget_usd_equiv: float,
    estimated_usd_per_shard: float,
    fallback_policy: str,
    preferred_provider_id: str | None,
    confirmed: bool,
    idempotency_key: str | None,
) -> dict[str, Any]:
    if not shards:
        raise ValueError("shards must contain at least one shard payload.")
    return {
        "project_id": project_id,
        "task_type": task_type,
        "lane": lane,
        "shards": shards,
        "privacy_level": privacy_level,
        "commercial_flag": commercial_flag,
        "vram_min_gb": vram_min_gb,
        "max_budget_usd_equiv": max_budget_usd_equiv,
        "estimated_usd_per_shard": estimated_usd_per_shard,
        "fallback_policy": fallback_policy,
        "preferred_provider_id": preferred_provider_id,
        "confirmed": confirmed,
        "idempotency_key": idempotency_key,
    }


class GpuStudioClient:
    """Synchronous typed client for the Virtual GPU Studio gateway."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=_resolve_headers(api_key),
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> GpuStudioClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = self._client.request(method, path, json=json_body, params=params)
        parsed = _parse_response_json(response)
        _raise_for_http_error(response, parsed)
        return parsed

    def cluster_status(self) -> ClusterStatus:
        health = self._request("GET", "/v1/health")
        providers = self._request("GET", "/v1/providers")
        studio_settings = self._request("GET", "/v1/settings/studio")
        alerts = self._request("GET", "/v1/alerts", params={"unacked_only": "true"})
        return _build_cluster_status(health, providers, studio_settings, alerts)

    def run_inference(
        self,
        *,
        project_id: str = "telugu-voice-studio",
        task_type: str = "LLM_FAST",
        payload: dict[str, Any] | None = None,
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        preferred_provider_id: str | None = None,
        required_provider_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> JobResult:
        body = _build_inference_payload(
            project_id=project_id,
            task_type=task_type,
            payload=payload,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            fallback_policy=fallback_policy,
            preferred_provider_id=preferred_provider_id,
            required_provider_id=required_provider_id,
            idempotency_key=idempotency_key,
        )
        raw = self._request("POST", "/v1/jobs", json_body=body)
        return _check_job_submission_result(JobResult.model_validate(raw))

    def fanout_batch(
        self,
        *,
        project_id: str = "3d-blender-studio",
        task_type: str = "BLENDER_RENDER",
        shards: list[dict[str, Any]],
        lane: str = "LANE_A",
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.50,
        estimated_usd_per_shard: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        preferred_provider_id: str | None = None,
        confirmed: bool = False,
        idempotency_key: str | None = None,
        raise_on_preview: bool = False,
    ) -> FanoutResult:
        body = _build_fanout_payload(
            project_id=project_id,
            task_type=task_type,
            shards=shards,
            lane=lane,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            estimated_usd_per_shard=estimated_usd_per_shard,
            fallback_policy=fallback_policy,
            preferred_provider_id=preferred_provider_id,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )
        raw = self._request("POST", "/v1/fanout", json_body=body)
        return _check_fanout_result(
            FanoutResult.model_validate(raw),
            raise_on_preview=raise_on_preview,
        )

    def submit_training(
        self,
        *,
        project_id: str = "3d-blender-studio",
        payload: dict[str, Any] | None = None,
        task_type: str = "TRAIN_JOB",
        target: str = "auto",
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        idempotency_key: str | None = None,
    ) -> JobResult:
        body = _build_training_payload(
            project_id=project_id,
            payload=payload,
            task_type=task_type,
            target=target,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            fallback_policy=fallback_policy,
            idempotency_key=idempotency_key,
        )
        raw = self._request("POST", "/v1/jobs", json_body=body)
        return _check_job_submission_result(JobResult.model_validate(raw))

    def poll_job(self, job_id: str) -> JobResult:
        raw = self._request("GET", f"/v1/jobs/{job_id}")
        return JobResult.model_validate(raw)

    def emergency_stop(
        self,
        *,
        scope: str = "global",
        provider_id: str | None = None,
        reason: str = "SDK emergency stop triggered",
        engaged: bool = True,
    ) -> dict[str, Any]:
        normalized = scope.lower()
        if normalized == "global":
            resp = self._request(
                "POST",
                "/v1/settings/kill-switch",
                json_body={"engaged": engaged, "reason": reason, "actor": "python_sdk"},
            )
            return dict(resp) if isinstance(resp, Mapping) else {"result": resp}
        if normalized == "provider":
            if not provider_id:
                raise ValueError("provider_id is required when scope='provider'.")
            resp = self._request(
                "POST",
                f"/v1/providers/{provider_id}/trip",
                json_body={
                    "action": "trip",
                    "state": "MANUAL_RESET_REQUIRED",
                    "error_code": "SDK_EMERGENCY_STOP",
                    "error_message": reason,
                    "actor": "python_sdk",
                },
            )
            return dict(resp) if isinstance(resp, Mapping) else {"result": resp}
        raise ValueError(f"Unsupported emergency_stop scope '{scope}'. Use 'global' or 'provider'.")

    def release_kill_switch(self, reason: str = "SDK kill switch released") -> dict[str, Any]:
        return self.emergency_stop(scope="global", reason=reason, engaged=False)


class AsyncGpuStudioClient:
    """Asynchronous typed client for the Virtual GPU Studio gateway."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=_resolve_headers(api_key),
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> AsyncGpuStudioClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self._client.request(method, path, json=json_body, params=params)
        parsed = _parse_response_json(response)
        _raise_for_http_error(response, parsed)
        return parsed

    async def cluster_status(self) -> ClusterStatus:
        health, providers, studio_settings, alerts = await asyncio.gather(
            self._request("GET", "/v1/health"),
            self._request("GET", "/v1/providers"),
            self._request("GET", "/v1/settings/studio"),
            self._request("GET", "/v1/alerts", params={"unacked_only": "true"}),
        )
        return _build_cluster_status(health, providers, studio_settings, alerts)

    async def run_inference(
        self,
        *,
        project_id: str = "telugu-voice-studio",
        task_type: str = "LLM_FAST",
        payload: dict[str, Any] | None = None,
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        preferred_provider_id: str | None = None,
        required_provider_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> JobResult:
        body = _build_inference_payload(
            project_id=project_id,
            task_type=task_type,
            payload=payload,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            fallback_policy=fallback_policy,
            preferred_provider_id=preferred_provider_id,
            required_provider_id=required_provider_id,
            idempotency_key=idempotency_key,
        )
        raw = await self._request("POST", "/v1/jobs", json_body=body)
        return _check_job_submission_result(JobResult.model_validate(raw))

    async def fanout_batch(
        self,
        *,
        project_id: str = "3d-blender-studio",
        task_type: str = "BLENDER_RENDER",
        shards: list[dict[str, Any]],
        lane: str = "LANE_A",
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.50,
        estimated_usd_per_shard: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        preferred_provider_id: str | None = None,
        confirmed: bool = False,
        idempotency_key: str | None = None,
        raise_on_preview: bool = False,
    ) -> FanoutResult:
        body = _build_fanout_payload(
            project_id=project_id,
            task_type=task_type,
            shards=shards,
            lane=lane,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            estimated_usd_per_shard=estimated_usd_per_shard,
            fallback_policy=fallback_policy,
            preferred_provider_id=preferred_provider_id,
            confirmed=confirmed,
            idempotency_key=idempotency_key,
        )
        raw = await self._request("POST", "/v1/fanout", json_body=body)
        return _check_fanout_result(
            FanoutResult.model_validate(raw),
            raise_on_preview=raise_on_preview,
        )

    async def submit_training(
        self,
        *,
        project_id: str = "3d-blender-studio",
        payload: dict[str, Any] | None = None,
        task_type: str = "TRAIN_JOB",
        target: str = "auto",
        privacy_level: str = "PUBLIC",
        commercial_flag: bool = False,
        vram_min_gb: float = 0.0,
        max_budget_usd_equiv: float = 0.0,
        fallback_policy: str = "FAILOVER_TO_LOCAL",
        idempotency_key: str | None = None,
    ) -> JobResult:
        body = _build_training_payload(
            project_id=project_id,
            payload=payload,
            task_type=task_type,
            target=target,
            privacy_level=privacy_level,
            commercial_flag=commercial_flag,
            vram_min_gb=vram_min_gb,
            max_budget_usd_equiv=max_budget_usd_equiv,
            fallback_policy=fallback_policy,
            idempotency_key=idempotency_key,
        )
        raw = await self._request("POST", "/v1/jobs", json_body=body)
        return _check_job_submission_result(JobResult.model_validate(raw))

    async def poll_job(self, job_id: str) -> JobResult:
        raw = await self._request("GET", f"/v1/jobs/{job_id}")
        return JobResult.model_validate(raw)

    async def emergency_stop(
        self,
        *,
        scope: str = "global",
        provider_id: str | None = None,
        reason: str = "SDK emergency stop triggered",
        engaged: bool = True,
    ) -> dict[str, Any]:
        normalized = scope.lower()
        if normalized == "global":
            resp = await self._request(
                "POST",
                "/v1/settings/kill-switch",
                json_body={"engaged": engaged, "reason": reason, "actor": "python_sdk"},
            )
            return dict(resp) if isinstance(resp, Mapping) else {"result": resp}
        if normalized == "provider":
            if not provider_id:
                raise ValueError("provider_id is required when scope='provider'.")
            resp = await self._request(
                "POST",
                f"/v1/providers/{provider_id}/trip",
                json_body={
                    "action": "trip",
                    "state": "MANUAL_RESET_REQUIRED",
                    "error_code": "SDK_EMERGENCY_STOP",
                    "error_message": reason,
                    "actor": "python_sdk",
                },
            )
            return dict(resp) if isinstance(resp, Mapping) else {"result": resp}
        raise ValueError(f"Unsupported emergency_stop scope '{scope}'. Use 'global' or 'provider'.")

    async def release_kill_switch(self, reason: str = "SDK kill switch released") -> dict[str, Any]:
        return await self.emergency_stop(scope="global", reason=reason, engaged=False)
