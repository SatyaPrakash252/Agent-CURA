"""
Tests for Phase 1.2 hardened Deepgram temporary transcription token endpoint.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.middleware.auth import create_access_token


@pytest.fixture
def client_and_settings(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-master-secret-do-not-leak")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-password-strong")
    get_settings.cache_clear()

    from app.api import ws_audio

    ws_audio._deepgram_project_ids.clear()
    ws_audio._token_rate_windows.clear()

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.init_db"),
        patch("app.models.database.sync_sqlite_to_supabase", new_callable=AsyncMock),
    ):
        from app.main import create_app

        app = create_app()
        with TestClient(app) as tc:
            yield tc, get_settings()

    get_settings.cache_clear()


def _auth_headers(username: str = "dr_test", role: str = "doctor") -> dict[str, str]:
    token = create_access_token({"sub": username, "role": role})
    return {"Authorization": f"Bearer {token}"}


def test_transcribe_token_requires_auth(client_and_settings):
    client, _ = client_and_settings
    resp = client.get("/api/v1/transcribe/token")
    assert resp.status_code == 401


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_transcribe_token_returns_503_on_deepgram_failure_and_never_leaks_master_key(
    mock_get_user, client_and_settings
):
    client, settings = client_and_settings
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}

    mock_http_client = MagicMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(
        return_value=SimpleNamespace(status_code=403, text="Forbidden")
    )

    with patch("httpx.AsyncClient", return_value=mock_http_client):
        resp = client.get("/api/v1/transcribe/token", headers=_auth_headers())

    assert resp.status_code == 503
    assert settings.DEEPGRAM_API_KEY not in resp.text


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_transcribe_token_returns_503_when_scoped_key_fails(mock_get_user, client_and_settings):
    client, settings = client_and_settings
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}

    mock_http_client = MagicMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"projects": [{"project_id": "proj-123"}]},
        )
    )
    mock_http_client.post = AsyncMock(
        return_value=SimpleNamespace(status_code=403, text="Insufficient permissions")
    )

    with patch("httpx.AsyncClient", return_value=mock_http_client):
        resp = client.get("/api/v1/transcribe/token", headers=_auth_headers())

    assert resp.status_code == 503
    assert settings.DEEPGRAM_API_KEY not in resp.text


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_transcribe_token_returns_scoped_key_and_caches_project_id(
    mock_get_user, client_and_settings
):
    client, settings = client_and_settings
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}

    mock_http_client = MagicMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"projects": [{"project_id": "proj-cached-1"}]},
        )
    )
    mock_http_client.post = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"key": "dg-scoped-temp-key-123"},
        )
    )

    with patch("httpx.AsyncClient", return_value=mock_http_client):
        r1 = client.get("/api/v1/transcribe/token", headers=_auth_headers())
        r2 = client.get("/api/v1/transcribe/token", headers=_auth_headers())

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == {"token": "dg-scoped-temp-key-123", "project_id": "proj-cached-1"}
    assert settings.DEEPGRAM_API_KEY not in r1.text
    assert mock_http_client.get.await_count == 1
    assert mock_http_client.post.await_count == 2


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_transcribe_token_rate_limited_10_per_hour_per_user(mock_get_user, client_and_settings):
    client, _ = client_and_settings

    def _user(username: str):
        return {"username": username, "role": "doctor", "is_active": True}

    mock_get_user.side_effect = _user

    mock_http_client = MagicMock()
    mock_http_client.__aenter__ = AsyncMock(return_value=mock_http_client)
    mock_http_client.__aexit__ = AsyncMock(return_value=False)
    mock_http_client.get = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"projects": [{"project_id": "proj-rl"}]},
        )
    )
    mock_http_client.post = AsyncMock(
        return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"key": "dg-scoped-rl"},
        )
    )

    with patch("httpx.AsyncClient", return_value=mock_http_client):
        for _ in range(10):
            resp = client.get("/api/v1/transcribe/token", headers=_auth_headers("dr_one"))
            assert resp.status_code == 200

        blocked = client.get("/api/v1/transcribe/token", headers=_auth_headers("dr_one"))
        assert blocked.status_code == 429

        other_user = client.get("/api/v1/transcribe/token", headers=_auth_headers("dr_two"))
        assert other_user.status_code == 200
