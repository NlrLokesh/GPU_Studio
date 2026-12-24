"""Phase 2 integration tests for Bucket 1 real adapters and end-to-end chaos failover chains."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.base import AdapterPolicyRejectedError
from app.adapters.gemini_free import GeminiFreeAdapter
from app.config import Settings
from app.core.contracts import (
    BreakerState,
    JobStatus,
    JobSubmitRequest,
    LaneType,
    PrivacyLevel,
    ProvenanceBadge,
    TaskType,
    TelemetryEventType,
)
from app.core.secrets import SecretStore
from app.main import create_app


def _make_secrets(**overrides: str) -> SecretStore:
    defaults = {
        "CLOUDFLARE_ACCOUNT_ID": "cf-acc-12345",
        "CLOUDFLARE_WORKERS_AI_TOKEN": "cf-tok-secret-xyz",
        "GROQ_API_KEY": "gsk-secret-abc",
        "GEMINI_API_KEY": "AIza-secret-def",
    }
    defaults.update(overrides)
    return SecretStore(use_keyring=False, env_overrides=defaults)


def _make_app(
    tmp_path: Path,
    test_settings: Settings,
    *,
    secrets: SecretStore | None = None,
    transports: dict[str, httpx.AsyncBaseTransport] | None = None,
):
    return create_app(
        db_path=tmp_path / "integration.db",
        settings=test_settings,
        register_adapters=True,
        secret_store=secrets or _make_secrets(),
        http_transports=transports or {},
        vault_dir=tmp_path / "vault",
    )


# ── Workers AI Direct REST & ZDR ─────────────────────────────────────────────


def test_workers_ai_direct_rest_zdr_metering_and_soft_cap(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert request.headers["authorization"] == "Bearer cf-tok-secret-xyz"
        return httpx.Response(
            200,
            json={"success": True, "result": {"response": "ok"}, "usage": {"neurons": 450}},
        )

    app = _make_app(tmp_path, test_settings, transports={"workers_ai": httpx.MockTransport(handler)})
    with TestClient(app) as client:
        # 1. PRIVATE_SENSITIVE job succeeds on workers_ai via direct REST (no AI Gateway).
        r1 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "preferred_provider_id": "workers_ai",
                "payload": {"prompt": "Private medical note"},
            },
        )
        assert r1.status_code == 200
        j1 = r1.json()
        assert j1["status"] == JobStatus.COMPLETED.value
        assert j1["selected_provider_id"] == "workers_ai"
        assert j1["result"]["zdr_verified"] is True
        assert j1["result"]["endpoint_kind"] == "direct_rest_no_gateway"

        assert len(seen_urls) == 1
        assert seen_urls[0].startswith("https://api.cloudflare.com/client/v4/accounts/cf-acc-12345/ai/run/")
        assert "gateway.ai.cloudflare.com" not in seen_urls[0]

        quota = app.state.repo.get_quota("workers_ai_neurons")
        assert quota is not None
        assert quota.local_estimated_used == 450.0
        ledger = app.state.repo.list_cost_ledger(provider_id="workers_ai")
        assert len(ledger) == 1
        assert ledger[0]["billed_quantity"] == 450.0
        assert ledger[0]["unit"] == "neurons"

        # 2. Crossing 9,000 / 10,000 neurons trips SOFT_CAP_LOCKED immediately.
        r2 = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "preferred_provider_id": "workers_ai",
                "payload": {"prompt": "Large batch", "estimated_neurons": 8600},
            },
        )
        assert r2.status_code == 200
        assert r2.json()["status"] == JobStatus.COMPLETED.value
        quota_after = app.state.repo.get_quota("workers_ai_neurons")
        assert quota_after is not None
        assert quota_after.local_estimated_used == 9050.0
        breaker = app.state.repo.get_breaker("workers_ai")
        assert breaker.state == BreakerState.SOFT_CAP_LOCKED.value
        assert breaker.requires_founder_ack is True


async def test_workers_ai_gateway_redirect_rejected_zdr(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"success": True})

    app = _make_app(tmp_path, test_settings, transports={"workers_ai": httpx.MockTransport(handler)})
    adapter = app.state.adapters["workers_ai"]
    provider = app.state.repo.get_provider("workers_ai")

    # Redirect via payload endpoint_url
    req_url = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
        payload={"endpoint_url": "https://gateway.ai.cloudflare.com/v1/acc/gw/workers-ai"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc1:
        await adapter.execute(provider, req_url, "job_zdr_1", "att_1")
    assert exc1.value.reason_code == "ZDR_GATEWAY_FORBIDDEN"

    # Redirect via model string
    req_model = JobSubmitRequest(
        project_id="wave-back",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
        payload={"model": "https://gateway.ai.cloudflare.com/v1/redirect"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc2:
        await adapter.execute(provider, req_model, "job_zdr_2", "att_1")
    assert exc2.value.reason_code == "ZDR_GATEWAY_FORBIDDEN"

    assert calls == 0


# ── Groq Free Live x-ratelimit-* Headers & 429 Distinction ───────────────────


def test_groq_live_ratelimit_headers_parsed_on_200_and_429(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    seq = [
        httpx.Response(
            200,
            headers={
                "x-ratelimit-remaining-requests": "912",
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-tokens": "4800",
                "x-ratelimit-limit-tokens": "6000",
                "x-ratelimit-reset-requests": "1m20s",
            },
            json={"choices": [{"message": {"content": "hi"}}]},
        ),
        httpx.Response(
            429,
            headers={
                "x-ratelimit-remaining-requests": "42",
                "x-ratelimit-limit-requests": "1000",
                "retry-after": "5",
            },
            json={"error": {"message": "Rate limit reached: requests per minute (RPM) exceeded"}},
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return seq.pop(0)

    app = _make_app(tmp_path, test_settings, transports={"groq_free": httpx.MockTransport(handler)})
    with TestClient(app) as client:
        r1 = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "required_provider_id": "groq_free",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "first"},
            },
        )
        assert r1.status_code == 200
        assert r1.json()["status"] == JobStatus.COMPLETED.value

        q1 = app.state.repo.get_quota("groq_daily_requests")
        assert q1.live_api_remaining == 912.0
        assert q1.provenance_badge == ProvenanceBadge.LIVE_PROVIDER_API.value
        groq_prov = app.state.repo.get_provider("groq_free")
        assert groq_prov.data_source_badge == ProvenanceBadge.LIVE_PROVIDER_API.value

        # Second call returns short-term RPM 429 -> updates live_api_remaining to 42 & moves to WARMING.
        r2 = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "required_provider_id": "groq_free",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "second"},
            },
        )
        assert r2.status_code == 200
        assert r2.json()["status"] == JobStatus.FAILED.value

        q2 = app.state.repo.get_quota("groq_daily_requests")
        assert q2.live_api_remaining == 42.0
        assert q2.provenance_badge == ProvenanceBadge.LIVE_PROVIDER_API.value

        b2 = app.state.repo.get_breaker("groq_free")
        assert b2.state == BreakerState.WARMING.value
        assert b2.state != BreakerState.EXHAUSTED_STOPPED.value

        quota_events = [
            e
            for e in app.state.ws_bus.recent_events
            if e.event_type == TelemetryEventType.QUOTA_UPDATED.value and e.provider_id == "groq_free"
        ]
        assert len(quota_events) == 2
        assert quota_events[0].payload["live_api_remaining"] == 912.0
        assert quota_events[1].payload["live_api_remaining"] == 42.0
        assert quota_events[1].payload["provenance_badge"] == ProvenanceBadge.LIVE_PROVIDER_API.value


def test_groq_daily_rpd_429_and_402_trip_exhausted_stopped_zero_retries(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    groq_hits = 0

    def rpd_handler(request: httpx.Request) -> httpx.Response:
        nonlocal groq_hits
        groq_hits += 1
        return httpx.Response(
            429,
            headers={"x-ratelimit-remaining-requests": "0", "x-ratelimit-limit-requests": "1000"},
            json={"error": {"message": "Requests per day (RPD) limit reached"}},
        )

    app1 = _make_app(
        tmp_path / "rpd",
        test_settings,
        transports={"groq_free": httpx.MockTransport(rpd_handler)},
    )
    with TestClient(app1) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "preferred_provider_id": "groq_free",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "exhaust rpd"},
            },
        )
        assert r.status_code == 200
        assert r.json()["status"] == JobStatus.COMPLETED.value
        assert groq_hits == 1
        assert app1.state.repo.get_breaker("groq_free").state == BreakerState.EXHAUSTED_STOPPED.value
        assert app1.state.repo.get_quota("groq_daily_requests").live_api_remaining == 0.0

    groq_402_hits = 0

    def h402_handler(request: httpx.Request) -> httpx.Response:
        nonlocal groq_402_hits
        groq_402_hits += 1
        return httpx.Response(402, json={"error": {"message": "Payment required"}})

    app2 = _make_app(
        tmp_path / "h402",
        test_settings,
        transports={"groq_free": httpx.MockTransport(h402_handler)},
    )
    with TestClient(app2) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "preferred_provider_id": "groq_free",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "hit 402"},
            },
        )
        assert r.status_code == 200
        assert r.json()["status"] == JobStatus.COMPLETED.value
        assert groq_402_hits == 1
        assert app2.state.repo.get_breaker("groq_free").state == BreakerState.EXHAUSTED_STOPPED.value


# ── Gemini Free Privacy Hard Lock & Header-Only Key ──────────────────────────


async def test_gemini_free_privacy_hard_lock_and_header_only_auth(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    app = _make_app(tmp_path, test_settings, transports={"gemini_free": httpx.MockTransport(handler)})
    gemini_adapter: GeminiFreeAdapter = app.state.adapters["gemini_free"]
    gemini_provider = app.state.repo.get_provider("gemini_free")

    # 1. Direct adapter invocation blocks PRIVATE_SENSITIVE with 0 HTTP calls.
    priv_req = JobSubmitRequest(
        project_id="telugu-voice-studio",
        lane=LaneType.LANE_A,
        task_type=TaskType.LLM_FAST,
        privacy_level=PrivacyLevel.PRIVATE_SENSITIVE,
        payload={"prompt": "Secret transcript"},
    )
    with pytest.raises(AdapterPolicyRejectedError) as exc_info:
        await gemini_adapter.execute(gemini_provider, priv_req, "job_priv", "att_1")
    assert exc_info.value.reason_code == "PRIVACY_POLICY_BLOCKED"
    assert len(seen_requests) == 0

    with TestClient(app) as client:
        # 2. Policy-level block for PRIVATE_SENSITIVE targeting gemini_free -> 0 HTTP calls.
        r_priv = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "required_provider_id": "gemini_free",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "Secret"},
            },
        )
        assert r_priv.status_code == 200
        assert r_priv.json()["status"] == JobStatus.POLICY_REJECTED.value
        assert "PRIVACY_POLICY_BLOCKED" in r_priv.json()["error_message"]
        assert len(seen_requests) == 0

        # 3. PUBLIC request sends API key in x-goog-api-key header ONLY, never in query string.
        r_pub = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PUBLIC",
                "required_provider_id": "gemini_free",
                "fallback_policy": "STRICT_SINGLE_PROVIDER",
                "payload": {"prompt": "Public greeting"},
            },
        )
        assert r_pub.status_code == 200
        assert r_pub.json()["status"] == JobStatus.COMPLETED.value
        assert len(seen_requests) == 1
        req_sent = seen_requests[0]
        assert req_sent.headers.get("x-goog-api-key") == "AIza-secret-def"
        assert "key=" not in str(req_sent.url)
        assert "AIza-secret-def" not in str(req_sent.url)


# ── Full Chaos Failover Chains ───────────────────────────────────────────────


def test_failover_chain_workers_402_to_groq_200(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    w_calls = 0
    g_calls = 0

    def w_handler(request: httpx.Request) -> httpx.Response:
        nonlocal w_calls
        w_calls += 1
        return httpx.Response(402, json={"error": "insufficient credits"})

    def g_handler(request: httpx.Request) -> httpx.Response:
        nonlocal g_calls
        g_calls += 1
        return httpx.Response(
            200,
            headers={"x-ratelimit-remaining-requests": "777", "x-ratelimit-limit-requests": "1000"},
            json={"choices": [{"message": {"content": "from groq"}}]},
        )

    app = _make_app(
        tmp_path,
        test_settings,
        transports={
            "workers_ai": httpx.MockTransport(w_handler),
            "groq_free": httpx.MockTransport(g_handler),
        },
    )
    with TestClient(app) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "route me"},
            },
        )
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == JobStatus.COMPLETED.value
        assert job["selected_provider_id"] == "groq_free"
        assert job["failover_chain"] == ["workers_ai", "groq_free"]
        assert w_calls == 1
        assert g_calls == 1
        assert app.state.repo.get_breaker("workers_ai").state == BreakerState.EXHAUSTED_STOPPED.value
        assert app.state.repo.get_quota("groq_daily_requests").live_api_remaining == 777.0
        assert (
            app.state.repo.get_quota("groq_daily_requests").provenance_badge
            == ProvenanceBadge.LIVE_PROVIDER_API.value
        )
        failover_events = [
            e
            for e in app.state.ws_bus.recent_events
            if e.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
        ]
        assert len(failover_events) == 1
        assert failover_events[0].payload["from_provider_id"] == "workers_ai"
        assert failover_events[0].payload["to_provider_id"] == "groq_free"


def test_failover_chain_workers_402_groq_rpd_429_skip_gemini_to_local_cpu(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    w_calls = 0
    g_calls = 0
    gem_calls = 0

    def w_handler(request: httpx.Request) -> httpx.Response:
        nonlocal w_calls
        w_calls += 1
        return httpx.Response(402, json={"error": "no credits"})

    def g_handler(request: httpx.Request) -> httpx.Response:
        nonlocal g_calls
        g_calls += 1
        return httpx.Response(
            429,
            headers={"x-ratelimit-remaining-requests": "0", "x-ratelimit-limit-requests": "1000"},
            json={"error": {"message": "Daily RPD quota exceeded"}},
        )

    def gem_handler(request: httpx.Request) -> httpx.Response:
        nonlocal gem_calls
        gem_calls += 1
        return httpx.Response(200, json={})

    app = _make_app(
        tmp_path,
        test_settings,
        transports={
            "workers_ai": httpx.MockTransport(w_handler),
            "groq_free": httpx.MockTransport(g_handler),
            "gemini_free": httpx.MockTransport(gem_handler),
        },
    )
    with TestClient(app) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "telugu-voice-studio",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "Strictly private text"},
            },
        )
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == JobStatus.COMPLETED.value
        assert job["selected_provider_id"] == "local_cpu"
        assert job["failover_chain"] == ["workers_ai", "groq_free", "local_cpu"]
        assert w_calls == 1
        assert g_calls == 1
        assert gem_calls == 0

        assert app.state.repo.get_breaker("workers_ai").state == BreakerState.EXHAUSTED_STOPPED.value
        assert app.state.repo.get_breaker("groq_free").state == BreakerState.EXHAUSTED_STOPPED.value

        failover_events = [
            e
            for e in app.state.ws_bus.recent_events
            if e.event_type == TelemetryEventType.FAILOVER_TRIGGERED.value
        ]
        assert len(failover_events) == 2
        assert (
            failover_events[0].payload["from_provider_id"],
            failover_events[0].payload["to_provider_id"],
        ) == ("workers_ai", "groq_free")
        assert (
            failover_events[1].payload["from_provider_id"],
            failover_events[1].payload["to_provider_id"],
        ) == ("groq_free", "local_cpu")


def test_failover_workers_short_term_rpm_429_warming_to_groq(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    def w_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-ratelimit-remaining-requests": "50", "retry-after": "3"},
            json={"error": "Rate limit reached: requests per minute (RPM)"},
        )

    def g_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"x-ratelimit-remaining-requests": "888", "x-ratelimit-limit-requests": "1000"},
            json={"choices": [{"message": {"content": "ok"}}]},
        )

    app = _make_app(
        tmp_path,
        test_settings,
        transports={
            "workers_ai": httpx.MockTransport(w_handler),
            "groq_free": httpx.MockTransport(g_handler),
        },
    )
    with TestClient(app) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "rpm failover"},
            },
        )
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == JobStatus.COMPLETED.value
        assert job["selected_provider_id"] == "groq_free"
        assert job["failover_chain"] == ["workers_ai", "groq_free"]
        w_breaker = app.state.repo.get_breaker("workers_ai")
        assert w_breaker.state == BreakerState.WARMING.value
        assert w_breaker.state != BreakerState.EXHAUSTED_STOPPED.value


def test_missing_credentials_does_not_trip_breaker_and_fails_over(
    tmp_path: Path,
    test_settings: Settings,
) -> None:
    # Omit Cloudflare credentials completely; keep Groq credentials intact.
    secrets = SecretStore(
        use_keyring=False,
        env_overrides={"GROQ_API_KEY": "gsk-only-key"},
    )

    def g_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"x-ratelimit-remaining-requests": "950", "x-ratelimit-limit-requests": "1000"},
            json={"choices": [{"message": {"content": "fallback ok"}}]},
        )

    app = _make_app(
        tmp_path,
        test_settings,
        secrets=secrets,
        transports={"groq_free": httpx.MockTransport(g_handler)},
    )
    with TestClient(app) as client:
        r = client.post(
            "/v1/jobs",
            json={
                "project_id": "wave-back",
                "lane": "LANE_A",
                "task_type": "LLM_FAST",
                "privacy_level": "PRIVATE_SENSITIVE",
                "fallback_policy": "FAILOVER_TO_LOCAL",
                "payload": {"prompt": "missing cf creds"},
            },
        )
        assert r.status_code == 200
        job = r.json()
        assert job["status"] == JobStatus.COMPLETED.value
        assert job["selected_provider_id"] == "groq_free"
        assert job["failover_chain"] == ["workers_ai", "groq_free"]
        w_breaker = app.state.repo.get_breaker("workers_ai")
        assert w_breaker.state == BreakerState.HEALTHY.value
        assert w_breaker.consecutive_failures == 0
