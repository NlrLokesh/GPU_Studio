"""Structured exceptions for the Virtual GPU Studio Python SDK."""

from __future__ import annotations

from typing import Any


class GpuStudioError(Exception):
    """Base error raised by the Virtual GPU Studio SDK."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "GPU_STUDIO_ERROR",
        status_code: int | None = None,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.detail = detail if detail is not None else message
        self.payload = payload


class AuthenticationError(GpuStudioError):
    """Raised when the gateway rejects an API key (HTTP 401)."""

    def __init__(
        self,
        message: str = "Authentication failed against Virtual GPU Studio gateway.",
        *,
        code: str = "AUTHENTICATION_ERROR",
        status_code: int | None = 401,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            detail=detail,
            payload=payload,
        )


class PolicyRejectedError(GpuStudioError):
    """Raised when a job or batch is blocked by studio privacy, commercial, or tunnel policies."""

    def __init__(
        self,
        message: str = "Request rejected by Virtual GPU Studio policy engine.",
        *,
        code: str = "POLICY_REJECTED",
        status_code: int | None = None,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            detail=detail,
            payload=payload,
        )


class KillSwitchActiveError(GpuStudioError):
    """Raised when execution is blocked because the global kill switch is engaged."""

    def __init__(
        self,
        message: str = "Global kill switch is engaged; execution blocked.",
        *,
        code: str = "KILL_SWITCH_ACTIVE",
        status_code: int | None = None,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            detail=detail,
            payload=payload,
        )


class QuotaExhaustedError(GpuStudioError):
    """Raised on HTTP 402/429 or SOFT_CAP_LOCKED/EXHAUSTED_STOPPED provider states."""

    def __init__(
        self,
        message: str = "Provider quota exhausted or soft-cap locked.",
        *,
        code: str = "QUOTA_EXHAUSTED",
        status_code: int | None = None,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            detail=detail,
            payload=payload,
        )


class ConfirmationRequiredError(GpuStudioError):
    """Raised when a fan-out batch requires explicit operator confirmation (PREVIEW_REQUIRED)."""

    def __init__(
        self,
        message: str = "Fan-out batch requires confirmation before execution.",
        *,
        code: str = "PREVIEW_REQUIRED",
        status_code: int | None = None,
        detail: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            detail=detail,
            payload=payload,
        )
