"""
Tests for Phase 8 distributed sliding-window rate limiting and free-tier daily quota guard.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import QuotaExceeded
from app.llm.provider import GroqProvider
from app.middleware.auth import create_access_token
from app.middleware.rate_limiter import (
    check_rate_limit,
    extract_client_ip_from_headers,
    reset_rate_limiter_state,
)
from app.services.quota import (
    BYTES_PER_AUDIO_SECOND,
    consume_audio_seconds,
    consume_llm_quota,
    get_quota_usage,
    reset_quota_state,
)


def _configure_env(monkeypatch, *, deepgram_key: str = "") -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", deepgram_key)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "")
    get_settings.cache_clear()
    reset_rate_limiter_state()
    reset_quota_state()


@contextmanager
def _make_client(monkeypatch, *, deepgram_key: str = ""):
    _configure_env(monkeypatch, deepgram_key=deepgram_key)
    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.check_db_connection", new_callable=AsyncMock, return_value=True),
    ):
        from app.main import create_app

        app = create_app()
        with TestClient(app) as client:
            yield client


def _auth_header(
    username: str = "dr_limit",
    role: str = "doctor",
    org_id: str = DEFAULT_ORG_ID,
) -> dict[str, str]:
    token = create_access_token({"sub": username, "role": role, "org_id": org_id})
    return {"Authorization": f"Bearer {token}"}


def test_trusted_proxy_uses_render_last_hop_not_spoofed_leftmost():
    headers = {b"x-forwarded-for": b"203.0.113.9, 198.51.100.77"}
    assert extract_client_ip_from_headers(headers, ("10.0.0.1", 1234)) == "198.51.100.77"
    assert extract_client_ip_from_headers({}, ("10.0.0.9", 5555)) == "10.0.0.9"


@pytest.mark.asyncio
async def test_redis_sliding_window_executes_lua_once_with_expected_key(monkeypatch):
    _configure_env(monkeypatch)
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "upstash-test-token")
    get_settings.cache_clear()

    recorded_commands: list[list[str]] = []
    mock_http = MagicMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)

    async def _fake_post(url, headers=None, json=None, timeout=None):
        recorded_commands.append(json)
        return SimpleNamespace(status_code=200, json=lambda: {"result": [1, 1, 0]}, text="")

    mock_http.post = AsyncMock(side_effect=_fake_post)

    with patch("app.core.redis_client.httpx.AsyncClient", return_value=mock_http):
        allowed, retry_after, backend = await check_rate_limit(
            scope="finalize",
            identity="dr_redis",
            limit=10,
            window_seconds=3600,
            use_short_cache=True,
        )
        # Second call within 1s hits short allow cache without extra Redis command
        allowed2, retry2, backend2 = await check_rate_limit(
            scope="finalize",
            identity="dr_redis",
            limit=10,
            window_seconds=3600,
            use_short_cache=True,
        )

    assert allowed is True and retry_after == 0 and backend == "redis"
    assert allowed2 is True and retry2 == 0 and backend2 == "cache"
    assert len(recorded_commands) == 1
    assert recorded_commands[0][0] == "EVAL"
    assert recorded_commands[0][3] == "rl:finalize:dr_redis:3600"


@pytest.mark.asyncio
async def test_rate_limiter_falls_back_to_memory_when_redis_raises(monkeypatch, caplog):
    _configure_env(monkeypatch)
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://failing.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "upstash-test-token")
    get_settings.cache_clear()

    mock_http = MagicMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.post = AsyncMock(side_effect=httpx.ConnectError("Redis unreachable"))

    logging.getLogger("app.middleware.rate_limiter").disabled = False
    caplog.set_level(logging.WARNING)
    caplog.set_level(logging.WARNING, logger="app.middleware.rate_limiter")
    with patch("app.core.redis_client.httpx.AsyncClient", return_value=mock_http):
        for idx in range(3):
            allowed, retry_after, backend = await check_rate_limit(
                scope="api_ip",
                identity="198.51.100.1",
                limit=3,
                window_seconds=60,
            )
            assert allowed is True, f"attempt {idx + 1} should pass"
            assert retry_after == 0
            assert backend == "memory"

        blocked, retry_blocked, backend_blocked = await check_rate_limit(
            scope="api_ip",
            identity="198.51.100.1",
            limit=3,
            window_seconds=60,
        )

    assert blocked is False
    assert retry_blocked >= 1
    assert backend_blocked == "memory"
    assert any("falling back to in-memory limiter" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_quota_falls_back_to_memory_when_redis_errors(monkeypatch, caplog):
    _configure_env(monkeypatch)
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://failing.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "upstash-test-token")
    monkeypatch.setenv("LLM_CALLS_PER_DAY", "2")
    get_settings.cache_clear()

    mock_http = MagicMock()
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=False)
    mock_http.post = AsyncMock(return_value=SimpleNamespace(status_code=503, text="unavailable"))

    logging.getLogger("app.services.quota").disabled = False
    caplog.set_level(logging.WARNING)
    caplog.set_level(logging.WARNING, logger="app.services.quota")
    with patch("app.core.redis_client.httpx.AsyncClient", return_value=mock_http):
        assert await consume_llm_quota(org_id=DEFAULT_ORG_ID) == 1
        assert await consume_llm_quota(org_id=DEFAULT_ORG_ID) == 2
        with pytest.raises(QuotaExceeded) as exc_info:
            await consume_llm_quota(org_id=DEFAULT_ORG_ID)

    assert exc_info.value.http_status == 429
    assert exc_info.value.reset_at
    assert any("falling back to memory" in rec.message for rec in caplog.records)


def test_login_limits_5_per_min_per_user_and_20_per_min_per_ip(monkeypatch):
    valid_user = {
        "username": "dr_valid",
        "password_hash": "irrelevant",
        "role": "doctor",
        "org_id": DEFAULT_ORG_ID,
        "full_name": "Dr. Valid",
        "is_active": True,
        "must_change_password": False,
    }
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.api.routes_auth.get_user_by_username",
            new_callable=AsyncMock,
            return_value=valid_user,
        ),
        patch("app.api.routes_auth.verify_password", return_value=True),
        patch("app.api.routes_auth.create_refresh_token", new_callable=AsyncMock),
        patch("app.api.routes_auth.update_user_last_login", new_callable=AsyncMock),
        patch("app.api.routes_auth.log_audit", new_callable=AsyncMock),
    ):
        # 5 valid logins/min succeed; 6th login for same username returns 429
        for i in range(5):
            r = client.post(
                "/api/v1/auth/login",
                json={"username": "dr_valid", "password": "ValidPassword!1"},
                headers={"X-Forwarded-For": f"10.0.0.{i}, 198.51.100.10"},
            )
            assert r.status_code == 200

        blocked_user = client.post(
            "/api/v1/auth/login",
            json={"username": "dr_valid", "password": "ValidPassword!1"},
            headers={"X-Forwarded-For": "10.0.0.99, 198.51.100.10"},
        )
        assert blocked_user.status_code == 429
        assert "Retry-After" in blocked_user.headers

        # Even spoofing X-Forwarded-For[0], 20 total login attempts per IP -> 21st blocked
        # (6 already consumed from 198.51.100.10, so 14 more pass before #21 blocks)
        for idx in range(14):
            ok = client.post(
                "/api/v1/auth/login",
                json={"username": f"other_user_{idx}", "password": "ValidPassword!1"},
                headers={"X-Forwarded-For": f"203.0.113.{idx}, 198.51.100.10"},
            )
            assert ok.status_code == 200

        blocked_ip = client.post(
            "/api/v1/auth/login",
            json={"username": "other_user_overflow", "password": "ValidPassword!1"},
            headers={"X-Forwarded-For": "203.0.113.250, 198.51.100.10"},
        )
        assert blocked_ip.status_code == 429
        assert "Retry-After" in blocked_ip.headers


def test_finalize_rate_limited_10_per_hour_per_user(monkeypatch):
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            side_effect=lambda u: {
                "username": u,
                "role": "doctor",
                "org_id": DEFAULT_ORG_ID,
                "is_active": True,
            },
        ),
        patch(
            "app.api.routes_consultation.enqueue_consultation_job",
            new_callable=AsyncMock,
            side_effect=lambda **kw: {
                "job_id": 1,
                "session_id": kw["session_id"],
                "status": "queued",
            },
        ),
    ):
        headers = _auth_header("dr_fin")
        for idx in range(10):
            resp = client.post(
                "/api/v1/consultation/finalize",
                headers=headers,
                json={
                    "session_id": f"fin-{idx}",
                    "patient_id": "PAT-FIN",
                    "transcript": "Doctor: cough\nPatient: 2 days",
                },
            )
            assert resp.status_code == 202

        blocked = client.post(
            "/api/v1/consultation/finalize",
            headers=headers,
            json={
                "session_id": "fin-overflow",
                "patient_id": "PAT-FIN",
                "transcript": "Doctor: cough\nPatient: 2 days",
            },
        )
        assert blocked.status_code == 429

        # Separate clinician still allowed
        other = client.post(
            "/api/v1/consultation/finalize",
            headers=_auth_header("dr_fin_other"),
            json={
                "session_id": "fin-other",
                "patient_id": "PAT-FIN",
                "transcript": "Doctor: cough\nPatient: 2 days",
            },
        )
        assert other.status_code == 202


def test_general_api_limits_60_per_user_and_120_per_ip(monkeypatch):
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            side_effect=lambda u: {
                "username": u,
                "role": "doctor",
                "org_id": DEFAULT_ORG_ID,
                "is_active": True,
            },
        ),
        patch(
            "app.api.routes_consultation.get_recent_consultations",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        # User 1 sends 60 requests from a single last-hop IP -> 61st fails on 60/min user cap
        for _ in range(60):
            r = client.get(
                "/api/v1/consultation/",
                headers={**_auth_header("dr_api_1"), "X-Forwarded-For": "198.51.100.55"},
            )
            assert r.status_code == 200

        r61 = client.get(
            "/api/v1/consultation/",
            headers={**_auth_header("dr_api_1"), "X-Forwarded-For": "198.51.100.55"},
        )
        assert r61.status_code == 429

        # Another 59 requests from different users on the same IP succeed (61 + 59 = 120)
        for _ in range(59):
            r = client.get(
                "/api/v1/consultation/",
                headers={**_auth_header("dr_api_2"), "X-Forwarded-For": "198.51.100.55"},
            )
            assert r.status_code == 200

        # Request 121 from that same IP (even for a brand-new user) hits 120/min IP cap
        r121_ip = client.get(
            "/api/v1/consultation/",
            headers={**_auth_header("dr_api_3"), "X-Forwarded-For": "198.51.100.55"},
        )
        assert r121_ip.status_code == 429


def test_websocket_caps_3_concurrent_connections_per_user(monkeypatch):
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            return_value={"username": "dr_ws_cap", "role": "doctor", "is_active": True},
        ),
    ):
        tok1 = create_access_token({"sub": "dr_ws_cap", "role": "doctor", "org_id": DEFAULT_ORG_ID})
        tok2 = create_access_token(
            {"sub": "dr_ws_other", "role": "doctor", "org_id": DEFAULT_ORG_ID}
        )
        with (
            client.websocket_connect(f"/ws/v1/audio/ws-1?token={tok1}") as ws1,
            client.websocket_connect(f"/ws/v1/audio/ws-2?token={tok1}") as _ws2,
            client.websocket_connect(f"/ws/v1/audio/ws-3?token={tok1}") as _ws3,
        ):
            ws1.send_json({"type": "pong"})
            with (
                pytest.raises(WebSocketDisconnect) as exc_overflow,
                client.websocket_connect(f"/ws/v1/audio/ws-4?token={tok1}"),
            ):
                pass
            assert exc_overflow.value.code == 4429

            # Another user is unaffected
            with client.websocket_connect(f"/ws/v1/audio/ws-other?token={tok2}") as ws_other:
                ws_other.send_json({"type": "pong"})

        # After closing the 3 connections, user can connect again cleanly
        with client.websocket_connect(f"/ws/v1/audio/ws-after?token={tok1}") as ws_reopen:
            ws_reopen.send_json({"type": "pong"})


@pytest.mark.asyncio
async def test_91st_llm_call_in_day_returns_quota_exceeded(monkeypatch):
    _configure_env(monkeypatch)
    provider = GroqProvider(api_key="test-key")
    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value={"ok": True})
    provider._llm_cache[("openai/gpt-oss-120b", 2048)] = mock_llm

    for _ in range(90):
        res = await provider.complete_json(
            "Medical Scribe AI",
            "Patient presents with mild fever",
            model="openai/gpt-oss-120b",
            max_tokens=2048,
        )
        assert res == {"ok": True}

    assert mock_llm.ainvoke.await_count == 90

    with pytest.raises(QuotaExceeded) as exc_info:
        await provider.complete_json(
            "Medical Scribe AI",
            "Call #91 must not reach Groq",
            model="openai/gpt-oss-120b",
            max_tokens=2048,
        )

    assert exc_info.value.code == "quota_exceeded"
    assert exc_info.value.http_status == 429
    assert exc_info.value.reset_at
    # Must never have invoked Groq for call #91
    assert mock_llm.ainvoke.await_count == 90


@pytest.mark.asyncio
async def test_finalize_returns_429_quota_exceeded_after_90_llm_calls(monkeypatch):
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            return_value={
                "username": "dr_quota",
                "role": "doctor",
                "org_id": DEFAULT_ORG_ID,
                "is_active": True,
            },
        ),
        patch(
            "app.api.routes_consultation.enqueue_consultation_job", new_callable=AsyncMock
        ) as mock_enq,
    ):
        await consume_llm_quota(org_id=DEFAULT_ORG_ID, calls=90)

        resp = client.post(
            "/api/v1/consultation/finalize",
            headers=_auth_header("dr_quota"),
            json={
                "session_id": "over-quota-1",
                "patient_id": "PAT-Q",
                "transcript": "Doctor: headache?\nPatient: yes",
            },
        )
        assert resp.status_code == 429
        body = resp.json()
        assert body["code"] == "quota_exceeded"
        assert body["reset_at"]
        mock_enq.assert_not_awaited()


@pytest.mark.asyncio
async def test_audio_quota_blocks_token_and_deepgram_stream_when_exhausted(monkeypatch):
    with (
        _make_client(monkeypatch, deepgram_key="dg-test-key") as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            return_value={
                "username": "dr_dg",
                "role": "doctor",
                "org_id": DEFAULT_ORG_ID,
                "is_active": True,
            },
        ),
        patch("app.api.ws_audio.websockets.connect", new_callable=AsyncMock) as mock_dg_ws,
    ):
        # Pre-consume 59 minutes + 59 seconds (3599s) out of 60 min (3600s)
        await consume_audio_seconds(org_id=DEFAULT_ORG_ID, seconds=3599)

        # Streaming 2 seconds (64,000 bytes) pushes over 3600s and cuts Deepgram stream cleanly
        fake_dg_sock = MagicMock()
        fake_dg_sock.closed = False

        async def _slow_recv():
            await asyncio.sleep(5)
            return "{}"

        async def _close_dg():
            fake_dg_sock.closed = True

        fake_dg_sock.recv = _slow_recv
        fake_dg_sock.send = AsyncMock()
        fake_dg_sock.close = AsyncMock(side_effect=_close_dg)
        mock_dg_ws.return_value = fake_dg_sock

        token = create_access_token({"sub": "dr_dg", "role": "doctor", "org_id": DEFAULT_ORG_ID})
        with client.websocket_connect(f"/ws/v1/audio/dg-cap?token={token}") as ws:
            status_msg = ws.receive_json()
            assert status_msg["type"] == "status"
            ws.send_bytes(b"\x01\x00" * BYTES_PER_AUDIO_SECOND)  # 2 seconds at 16kHz 16-bit PCM
            err_msg = ws.receive_json()
            assert err_msg["type"] == "error"
            assert err_msg["code"] == "quota_exceeded"
            assert err_msg["reset_at"]

        # Quota is now exhausted (>= 3600s consumed via 3599, or top off last second)
        usage = await get_quota_usage(org_id=DEFAULT_ORG_ID)
        assert usage["audio_minutes"]["used_seconds"] == 3599
        await consume_audio_seconds(org_id=DEFAULT_ORG_ID, seconds=1)

        # /api/v1/transcribe/token must also return 429 quota_exceeded without contacting Deepgram
        tok_resp = client.get("/api/v1/transcribe/token", headers=_auth_header("dr_dg"))
        assert tok_resp.status_code == 429
        assert tok_resp.json()["code"] == "quota_exceeded"
        assert tok_resp.json()["reset_at"]

        # New Deepgram WS connection is closed with quota_exceeded before opening Deepgram WS
        prior_connects = mock_dg_ws.await_count
        with client.websocket_connect(f"/ws/v1/audio/dg-cap-2?token={token}") as ws2:
            err2 = ws2.receive_json()
            assert err2["type"] == "error"
            assert err2["code"] == "quota_exceeded"
        assert mock_dg_ws.await_count == prior_connects


@pytest.mark.asyncio
async def test_admin_quota_endpoint_requires_admin_and_reports_usage(monkeypatch):
    with (
        _make_client(monkeypatch) as client,
        patch(
            "app.middleware.auth.get_user_by_username",
            new_callable=AsyncMock,
            side_effect=lambda u: {
                "username": u,
                "role": "admin" if u == "admin" else "doctor",
                "org_id": DEFAULT_ORG_ID,
                "is_active": True,
            },
        ),
    ):
        await consume_llm_quota(org_id=DEFAULT_ORG_ID, calls=12)
        await consume_audio_seconds(org_id=DEFAULT_ORG_ID, seconds=180)

        assert client.get("/api/v1/admin/quota").status_code == 401
        assert (
            client.get(
                "/api/v1/admin/quota", headers=_auth_header("dr_doc", role="doctor")
            ).status_code
            == 403
        )

        admin_resp = client.get("/api/v1/admin/quota", headers=_auth_header("admin", role="admin"))
        assert admin_resp.status_code == 200
        data = admin_resp.json()
        assert data["org_id"] == DEFAULT_ORG_ID
        assert data["storage"] == "memory"
        assert data["llm_calls"] == {"used": 12, "limit": 90, "remaining": 78}
        assert data["audio_minutes"]["used"] == 3.0
        assert data["audio_minutes"]["used_seconds"] == 180
        assert data["audio_minutes"]["limit"] == 60
        assert data["audio_minutes"]["remaining"] == 57.0
