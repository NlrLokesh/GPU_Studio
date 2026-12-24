"""Base provider adapter contract, typed exceptions, and HTTP error classification."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any

from app.core.contracts import JobSubmitRequest, ProviderView

_DAILY_EXHAUSTION_MARKERS: tuple[str, ...] = (
    "insufficient_credits",
    "insufficient quota",
    "daily",
    "per day",
    "perday",
    "rpd",
    "tpd",
    "requests per day",
    "tokens per day",
    "requestsperday",
    "neurons",
    "exceeded your current quota",
    "daily limit",
    "quota exceeded for metric",
)

_SHORT_TERM_RATE_MARKERS: tuple[str, ...] = (
    "per minute",
    "perminute",
    "rpm",
    "tpm",
    "requests per minute",
    "tokens per minute",
    "rate limit reached for model",
    "try again in",
)


class AdapterError(Exception):
    """Base typed exception raised by provider adapters."""

    def __init__(
        self,
        provider_id: str,
        reason_code: str,
        message: str,
        *,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.reason_code = reason_code
        self.message = message
        self.http_status = http_status


class AdapterExhaustedError(AdapterError):
    """HTTP 402 or daily quota/neuron/RPD/TPD exhaustion -> EXHAUSTED_STOPPED (0 retries)."""


class AdapterSoftCapError(AdapterError):
    """Local software safety cutoff reached -> SOFT_CAP_LOCKED (0 retries)."""


class AdapterRateLimitedError(AdapterError):
    """Short-term RPM/TPM 429 burst -> transient WARMING/DEGRADED_SLOW (not EXHAUSTED_STOPPED)."""

    def __init__(
        self,
        provider_id: str,
        reason_code: str,
        message: str,
        *,
        http_status: int | None = 429,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(provider_id, reason_code, message, http_status=http_status)
        self.retry_after_seconds = retry_after_seconds


class AdapterServiceDiscontinuedError(AdapterError):
    """HTTP 410 or discontinued endpoint -> SERVICE_DISCONTINUED_HALTED."""


class AdapterPolicyRejectedError(AdapterError):
    """Adapter-level policy refusal (e.g., PRIVATE_SENSITIVE on gemini_free)."""


class AdapterCredentialsMissingError(AdapterError):
    """Required provider credentials missing from SecretStore."""


class AdapterTransientError(AdapterError):
    """Recoverable 5xx, network timeout, or subprocess failure."""


def _parse_float_header(headers: Mapping[str, str], name: str) -> float | None:
    lower_name = name.lower()
    for k, v in headers.items():
        if k.lower() == lower_name:
            try:
                return float(str(v).strip())
            except ValueError:
                return None
    return None


def classify_http_status_error(
    provider_id: str,
    status_code: int,
    body_text: str,
    headers: Mapping[str, str] | None = None,
) -> AdapterError:
    """Classify an HTTP error status into the exact breaker-mapped AdapterError subtype."""
    hdrs = headers or {}
    body_lower = (body_text or "").lower()
    snippet = (body_text or "").strip().replace("\n", " ")[:240]

    if status_code == 402:
        return AdapterExhaustedError(
            provider_id,
            "HTTP_402_EXHAUSTED",
            f"{provider_id} returned HTTP 402 (credits/payment required): {snippet}",
            http_status=402,
        )

    if status_code == 410:
        return AdapterServiceDiscontinuedError(
            provider_id,
            "SERVICE_DISCONTINUED",
            f"{provider_id} returned HTTP 410 (endpoint discontinued): {snippet}",
            http_status=410,
        )

    if status_code == 429:
        retry_after = _parse_float_header(hdrs, "retry-after")
        remaining_req = _parse_float_header(hdrs, "x-ratelimit-remaining-requests")

        if remaining_req is not None and remaining_req <= 0 or any(
            marker in body_lower for marker in _DAILY_EXHAUSTION_MARKERS
        ):
            # Explicit daily/quota exhaustion takes precedence even if body also says "try again in ...".
            is_daily_exhausted = True
        else:
            is_daily_exhausted = False

        if is_daily_exhausted:
            return AdapterExhaustedError(
                provider_id,
                "DAILY_QUOTA_EXHAUSTED",
                f"{provider_id} returned HTTP 429 (daily quota exhausted): {snippet}",
                http_status=429,
            )

        return AdapterRateLimitedError(
            provider_id,
            "RATE_LIMIT_RPM_429",
            f"{provider_id} returned HTTP 429 (short-term RPM/TPM limit): {snippet}",
            http_status=429,
            retry_after_seconds=retry_after,
        )

    if 500 <= status_code <= 599:
        return AdapterTransientError(
            provider_id,
            f"HTTP_{status_code}",
            f"{provider_id} returned HTTP {status_code}: {snippet}",
            http_status=status_code,
        )

    if status_code in (401, 403):
        return AdapterCredentialsMissingError(
            provider_id,
            f"HTTP_{status_code}_AUTH",
            f"{provider_id} rejected credentials (HTTP {status_code}): {snippet}",
            http_status=status_code,
        )

    return AdapterTransientError(
        provider_id,
        f"HTTP_{status_code}",
        f"{provider_id} returned HTTP {status_code}: {snippet}",
        http_status=status_code,
    )


class ProviderAdapter(ABC):
    """Abstract interface implemented by all real cloud/local provider adapters."""

    provider_id: str

    @abstractmethod
    async def execute(
        self,
        provider: ProviderView,
        req: JobSubmitRequest,
        job_id: str,
        attempt_id: str,
    ) -> dict[str, Any]:
        """Execute a job attempt and return a structured result payload."""
