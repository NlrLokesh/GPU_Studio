"""Plain-English provider metadata, credential field specs, and lightweight live connection probes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from app.core.contracts import (
    PERMANENTLY_LOCKED_PROVIDERS,
    BreakerState,
    BucketType,
    ProviderConnectionField,
    ProviderConnectionInfo,
    ProviderView,
)
from app.core.secrets import SecretStore


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    secret: bool = True
    required: bool = True
    placeholder: str = ""


@dataclass(frozen=True)
class ProviderCatalogMeta:
    signup_url: str | None
    plain_english_guide: str
    fields: tuple[FieldSpec, ...]


PROVIDER_CATALOG: dict[str, ProviderCatalogMeta] = {
    "local_cpu": ProviderCatalogMeta(
        signup_url=None,
        plain_english_guide=(
            "Runs directly on your Windows 11 laptop CPU & Blender 5.3.0. "
            "Always connected, 100% private, zero cloud keys needed."
        ),
        fields=(),
    ),
    "local_cas": ProviderCatalogMeta(
        signup_url=None,
        plain_english_guide=(
            "Saves output files cleanly on your local disk with automatic SHA-256 verification. "
            "Zero cloud account needed."
        ),
        fields=(),
    ),
    "workers_ai": ProviderCatalogMeta(
        signup_url="https://dash.cloudflare.com/?to=/:account/ai/workers-ai",
        plain_english_guide=(
            "100% Free, No Card Needed (10,000 neurons/day). Uses Cloudflare's direct API "
            "with Zero Data Retention so private voice/text stays private."
        ),
        fields=(
            FieldSpec(
                key="CLOUDFLARE_ACCOUNT_ID",
                label="Cloudflare Account ID",
                secret=False,
                required=True,
                placeholder="32-character hex Account ID from Cloudflare Dashboard",
            ),
            FieldSpec(
                key="CLOUDFLARE_WORKERS_AI_TOKEN",
                label="Cloudflare Workers AI API Token",
                secret=True,
                required=True,
                placeholder="Workers AI Read/Run API token",
            ),
        ),
    ),
    "groq_free": ProviderCatalogMeta(
        signup_url="https://console.groq.com/keys",
        plain_english_guide=(
            "100% Free Developer Tier, No Card Needed. Ultra-fast inference with live provider "
            "rate-limit tracking and automatic pause if daily limits run low."
        ),
        fields=(
            FieldSpec(
                key="GROQ_API_KEY",
                label="Groq API Key",
                secret=True,
                required=True,
                placeholder="gsk_...",
            ),
        ),
    ),
    "gemini_free": ProviderCatalogMeta(
        signup_url="https://aistudio.google.com/apikey",
        plain_english_guide=(
            "100% Free, No Card Needed. Public data only — private voices, photos, or personal "
            "customer data are automatically kept off Gemini Free."
        ),
        fields=(
            FieldSpec(
                key="GEMINI_API_KEY",
                label="Google AI Studio API Key",
                secret=True,
                required=True,
                placeholder="AIza...",
            ),
        ),
    ),
    "b2_private": ProviderCatalogMeta(
        signup_url="https://www.backblaze.com/cloud-storage",
        plain_english_guide=(
            "10 GB Free Private S3 Storage (Zero Card for private buckets; soft-stopped at 8.5 GB "
            "and 20 GB/mo downloads). Public buckets are blocked."
        ),
        fields=(
            FieldSpec(
                key="B2_KEY_ID",
                label="Backblaze B2 Key ID",
                secret=False,
                required=True,
                placeholder="004...",
            ),
            FieldSpec(
                key="B2_APPLICATION_KEY",
                label="Backblaze B2 Application Key",
                secret=True,
                required=True,
                placeholder="K004...",
            ),
            FieldSpec(
                key="B2_BUCKET_NAME",
                label="Private Bucket Name",
                secret=False,
                required=True,
                placeholder="my-private-gpu-studio-bucket",
            ),
        ),
    ),
    "kaggle": ProviderCatalogMeta(
        signup_url="https://www.kaggle.com/settings",
        plain_english_guide=(
            "Free ~30 hrs/week T4 x2 GPUs (phone-verified, zero card). Strictly Personal / "
            "Non-Commercial jobs only; reverse tunnels are automatically blocked."
        ),
        fields=(
            FieldSpec(
                key="KAGGLE_USERNAME",
                label="Kaggle Username",
                secret=False,
                required=True,
                placeholder="your-kaggle-username",
            ),
            FieldSpec(
                key="KAGGLE_KEY",
                label="Kaggle API Key",
                secret=True,
                required=True,
                placeholder="From Settings -> API -> Create New Token",
            ),
        ),
    ),
    "colab": ProviderCatalogMeta(
        signup_url="https://colab.research.google.com",
        plain_english_guide=(
            "Free Google Colab T4 notebooks via official Colab MCP bridge or 1-click .ipynb export. "
            "No API key required."
        ),
        fields=(),
    ),
    "hf_zerogpu": ProviderCatalogMeta(
        signup_url="https://huggingface.co/settings/tokens",
        plain_english_guide=(
            "Optional Demo Viewer Only (5 GPU-min/day on Blackwell RTX Pro 6000). "
            "Automatically blocked from commercial, private, and batch jobs."
        ),
        fields=(
            FieldSpec(
                key="HF_TOKEN",
                label="Hugging Face Token (Optional)",
                secret=True,
                required=False,
                placeholder="hf_...",
            ),
        ),
    ),
    "modal": ProviderCatalogMeta(
        signup_url="https://modal.com/settings",
        plain_english_guide=(
            "Card-Verified Free Tier ($30/mo credits). Requires No-Card Mode OFF and Modal Portal "
            "Budget ($28) + Net Spend Limit ($0) confirmed; GPU Studio hard-stops at $27.00."
        ),
        fields=(
            FieldSpec(
                key="MODAL_TOKEN_ID",
                label="Modal Token ID",
                secret=False,
                required=True,
                placeholder="ak-...",
            ),
            FieldSpec(
                key="MODAL_TOKEN_SECRET",
                label="Modal Token Secret",
                secret=True,
                required=True,
                placeholder="as-...",
            ),
            FieldSpec(
                key="MODAL_ENDPOINT_URL",
                label="Modal Worker Endpoint URL (Optional)",
                secret=False,
                required=False,
                placeholder="https://...modal.run",
            ),
        ),
    ),
    "cloudflare_r2": ProviderCatalogMeta(
        signup_url="https://dash.cloudflare.com",
        plain_english_guide=(
            "Card-Verified Free Storage (10 GB/mo). Hard-stopped at 8.5 GB, 800k Class A, and "
            "8M Class B ops. Private presigned URLs only (*.r2.dev is blocked)."
        ),
        fields=(
            FieldSpec(
                key="R2_ACCOUNT_ID",
                label="Cloudflare Account ID",
                secret=False,
                required=True,
                placeholder="32-character Account ID",
            ),
            FieldSpec(
                key="R2_ACCESS_KEY_ID",
                label="R2 S3 Access Key ID",
                secret=False,
                required=True,
                placeholder="R2 S3 API Access Key ID",
            ),
            FieldSpec(
                key="R2_SECRET_ACCESS_KEY",
                label="R2 S3 Secret Access Key",
                secret=True,
                required=True,
                placeholder="R2 S3 Secret Key",
            ),
            FieldSpec(
                key="R2_BUCKET_NAME",
                label="Private R2 Bucket Name",
                secret=False,
                required=True,
                placeholder="gpu-studio-private-r2",
            ),
        ),
    ),
    "beam": ProviderCatalogMeta(
        signup_url="https://app.beam.cloud",
        plain_english_guide=(
            "Locked (Paid Plan): Beam moved to a $20/mo Developer baseline. Kept permanently "
            "quarantined to protect your $0.00 guarantee."
        ),
        fields=(),
    ),
}


def has_provider_credentials(provider_id: str, secrets: SecretStore) -> bool:
    """Return True if all required credentials for a provider are available in SecretStore."""
    if provider_id in PERMANENTLY_LOCKED_PROVIDERS:
        return False
    meta = PROVIDER_CATALOG.get(provider_id)
    if meta is None:
        return False
    required = [f for f in meta.fields if f.required]
    if not required:
        return True
    if provider_id == "kaggle":
        if all(secrets.has_secret(f.key) for f in required):
            return True
        return (Path.home() / ".kaggle" / "kaggle.json").is_file()
    return all(secrets.has_secret(f.key) for f in required)


def build_connection_info(
    provider: ProviderView,
    secrets: SecretStore,
) -> ProviderConnectionInfo:
    pid = provider.provider_id
    is_locked_paid = pid in PERMANENTLY_LOCKED_PROVIDERS or provider.bucket == BucketType.SUNSET_WATCHLIST
    meta = PROVIDER_CATALOG.get(
        pid,
        ProviderCatalogMeta(
            signup_url=provider.portal_url,
            plain_english_guide="Managed by Virtual GPU Studio.",
            fields=(),
        ),
    )

    fields = [
        ProviderConnectionField(
            key=f.key,
            label=f.label,
            secret=f.secret,
            required=f.required,
            configured=secrets.has_secret(f.key),
            placeholder=f.placeholder,
        )
        for f in meta.fields
    ]
    configured = has_provider_credentials(pid, secrets)
    breaker_state = BreakerState(provider.breaker.state)

    if is_locked_paid:
        conn_status = "LOCKED_PAID"
    elif breaker_state in {BreakerState.SOFT_CAP_LOCKED, BreakerState.EXHAUSTED_STOPPED}:
        conn_status = "STOPPED_AT_LIMIT"
    elif breaker_state in {BreakerState.SERVICE_DISCONTINUED_HALTED, BreakerState.MANUAL_RESET_REQUIRED}:
        conn_status = "NEEDS_ATTENTION"
    elif not configured:
        conn_status = "NOT_CONNECTED"
    elif not provider.settings.enabled:
        conn_status = "PAUSED"
    else:
        conn_status = "CONNECTED"

    return ProviderConnectionInfo(
        provider_id=pid,
        credentials_configured=configured,
        required_fields=fields,
        signup_url=meta.signup_url or provider.portal_url,
        plain_english_guide=meta.plain_english_guide,
        is_locked_paid=is_locked_paid,
        connection_status=conn_status,
    )


async def probe_provider_connection(
    provider_id: str,
    credentials: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_seconds: float = 6.0,
) -> tuple[str, str]:
    """Run a lightweight non-billing credential check.

    Returns (probe_status, message). Raises ValueError on HTTP 401/403 invalid credentials.
    """
    probe_targets: dict[str, tuple[str, dict[str, str]]] = {}

    if provider_id == "groq_free" and credentials.get("GROQ_API_KEY"):
        probe_targets["groq_free"] = (
            "https://api.groq.com/openai/v1/models",
            {"Authorization": f"Bearer {credentials['GROQ_API_KEY']}"},
        )
    elif provider_id == "gemini_free" and credentials.get("GEMINI_API_KEY"):
        probe_targets["gemini_free"] = (
            "https://generativelanguage.googleapis.com/v1beta/models",
            {"x-goog-api-key": credentials["GEMINI_API_KEY"]},
        )
    elif (
        provider_id == "workers_ai"
        and credentials.get("CLOUDFLARE_ACCOUNT_ID")
        and credentials.get("CLOUDFLARE_WORKERS_AI_TOKEN")
    ):
        acct = credentials["CLOUDFLARE_ACCOUNT_ID"].strip()
        probe_targets["workers_ai"] = (
            f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/models/search?per_page=1",
            {"Authorization": f"Bearer {credentials['CLOUDFLARE_WORKERS_AI_TOKEN']}"},
        )
    elif provider_id == "hf_zerogpu" and credentials.get("HF_TOKEN"):
        probe_targets["hf_zerogpu"] = (
            "https://huggingface.co/api/whoami-v2",
            {"Authorization": f"Bearer {credentials['HF_TOKEN']}"},
        )

    target = probe_targets.get(provider_id)
    if target is None:
        return "VALIDATED_LOCALLY", "Credentials validated and saved securely."

    url, headers = target
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout_seconds) as client:
            resp = await client.get(url, headers=headers)
    except (httpx.TimeoutException, httpx.RequestError) as exc:
        return (
            "SAVED_OFFLINE_UNVERIFIED",
            f"Saved securely, but live probe could not reach provider ({type(exc).__name__}).",
        )

    if resp.status_code in (401, 403):
        raise ValueError(
            f"Provider rejected these credentials (HTTP {resp.status_code}). Please double-check your key."
        )
    if 200 <= resp.status_code < 400:
        return "VERIFIED_LIVE", "Live connection probe succeeded (HTTP 200)."
    return (
        "SAVED_WITH_WARNING",
        f"Credentials saved, but provider probe returned HTTP {resp.status_code}.",
    )
