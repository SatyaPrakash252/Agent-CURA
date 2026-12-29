"""
Tests for Phase 1.3 & 1.6 authentication, authorization, production lockdown,
WebSocket JWT enforcement, and upload size/content-type limits.
"""

import os
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import get_settings
from app.middleware.auth import create_access_token

PUBLIC_ROUTES = {
    ("/", "GET"),
    ("/api/v1/health", "GET"),
    ("/api/health", "GET"),
    ("/api/v1/auth/login", "POST"),
    ("/api/v1/auth/signup", "POST"),
    ("/api/v1/auth/refresh", "POST"),
    ("/api/v1/auth/logout", "POST"),
    ("/docs", "GET"),
    ("/docs/oauth2-redirect", "GET"),
    ("/redoc", "GET"),
    ("/openapi.json", "GET"),
}


def _build_test_client(monkeypatch, app_env: str = "test"):
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    if app_env == "production":
        monkeypatch.setenv("CORS_ORIGINS", "https://agent-cura.vercel.app")
    else:
        monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    get_settings.cache_clear()

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.init_db"),
        patch("app.models.database.sync_sqlite_to_supabase", new_callable=AsyncMock),
    ):
        from app.main import create_app

        app = create_app()
        return app


@pytest.fixture
def test_app(monkeypatch):
    app = _build_test_client(monkeypatch, app_env="test")
    yield app
    get_settings.cache_clear()


def _iter_api_routes(routes, prefix: str = ""):
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route.methods or set()
        elif hasattr(route, "original_router"):
            ctx = getattr(route, "include_context", None)
            nested_prefix = prefix + (getattr(ctx, "prefix", "") if ctx else "")
            yield from _iter_api_routes(route.original_router.routes, nested_prefix)
        elif hasattr(route, "router"):
            nested_prefix = prefix + getattr(route, "prefix", "")
            yield from _iter_api_routes(route.router.routes, nested_prefix)
        elif hasattr(route, "routes"):
            nested_prefix = prefix + getattr(route, "prefix", "")
            yield from _iter_api_routes(route.routes, nested_prefix)


def _discover_protected_routes():
    """Build (method, path_pattern) pairs from the FastAPI app route table."""
    env_defaults = {
        "APP_ENV": "test",
        "GROQ_API_KEY": "test-groq-key",
        "SUPABASE_URL": "https://test.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        "JWT_SECRET_KEY": "test-jwt-secret-that-is-32-chars-min",
        "ADMIN_PASSWORD": "StrongTestAdminPassword!99",
    }
    with patch.dict(os.environ, env_defaults, clear=False):
        get_settings.cache_clear()
        from app.main import app

        pairs = []
        seen = set()
        for path, methods in _iter_api_routes(app.routes):
            for method in sorted(methods):
                if method in {"HEAD", "OPTIONS"}:
                    continue
                if (path, method) in PUBLIC_ROUTES:
                    continue
                if (method, path) not in seen:
                    seen.add((method, path))
                    pairs.append((method, path))
        get_settings.cache_clear()
        return pairs


def _materialize_path(path: str) -> str:
    return (
        path.replace("{session_id}", "session-123")
        .replace("{patient_id}", "PAT-123")
        .replace("{table_name}", "patients")
        .replace("{row_id}", "1")
    )


@pytest.mark.parametrize("method,path", _discover_protected_routes())
def test_all_protected_routes_require_auth(test_app, method, path):
    """Every non-public route in the app must return 401 without a token."""
    url = _materialize_path(path)
    with TestClient(test_app) as client:
        resp = client.request(method, url)
    assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}, expected 401"


def test_health_suffix_path_cannot_bypass_auth(test_app):
    """Regression test: paths ending with /health must not bypass get_current_user."""
    with TestClient(test_app) as client:
        assert client.get("/api/v1/consultation/health").status_code == 401
        assert client.get("/api/v1/patients/health").status_code == 401


def test_websocket_rejects_missing_or_invalid_token_before_accept(test_app):
    with TestClient(test_app) as client:
        with (
            pytest.raises(WebSocketDisconnect) as exc_missing,
            client.websocket_connect("/ws/v1/audio/session-1"),
        ):
            pass
        assert exc_missing.value.code == 4401

        with (
            pytest.raises(WebSocketDisconnect) as exc_bad,
            client.websocket_connect("/ws/v1/audio/session-1?token=not-a-valid-jwt"),
        ):
            pass
        assert exc_bad.value.code == 4401


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_websocket_allows_valid_token(mock_get_user, test_app):
    mock_get_user.return_value = {"username": "dr_ws", "role": "doctor", "is_active": True}
    token = create_access_token({"sub": "dr_ws", "role": "doctor"})
    with (
        TestClient(test_app) as client,
        client.websocket_connect(f"/ws/v1/audio/session-ws?token={token}") as ws,
    ):
        ws.send_json({"type": "pong"})


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_clinician_cannot_access_admin_database_routes(mock_get_user, test_app):
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}
    token = create_access_token({"sub": "dr_test", "role": "doctor"})
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(test_app) as client:
        assert client.get("/api/v1/database/tables", headers=headers).status_code == 403
        assert client.get("/api/v1/database/tables/patients", headers=headers).status_code == 403
        assert (
            client.delete("/api/v1/database/tables/patients/1", headers=headers).status_code == 403
        )


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
@patch("app.api.routes_database.is_supabase_available", return_value=False)
@patch("app.api.routes_database._get_sqlite_row_count", return_value=0)
def test_admin_can_access_database_routes_in_non_production(
    _mock_count, _mock_supa, mock_get_user, test_app
):
    mock_get_user.return_value = {"username": "admin", "role": "admin", "is_active": True}
    token = create_access_token({"sub": "admin", "role": "admin"})
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(test_app) as client:
        resp = client.get("/api/v1/database/tables", headers=headers)
        assert resp.status_code == 200


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
@patch("app.api.routes_consultation.get_consultation", new_callable=AsyncMock)
def test_valid_clinician_can_access_consultation(mock_get_consult, mock_get_user, test_app):
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}
    mock_get_consult.return_value = {"session_id": "s-1", "patient_id": "PAT-1"}
    token = create_access_token({"sub": "dr_test", "role": "doctor"})

    with TestClient(test_app) as client:
        resp = client.get(
            "/api/v1/consultation/s-1",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert resp.status_code == 200
    assert resp.json()["session_id"] == "s-1"


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_production_disables_docs_openapi_and_database_routes(mock_get_user, monkeypatch):
    mock_get_user.return_value = {"username": "admin", "role": "admin", "is_active": True}
    prod_app = _build_test_client(monkeypatch, app_env="production")
    admin_token = create_access_token({"sub": "admin", "role": "admin"})

    with TestClient(prod_app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert (
            client.get(
                "/api/v1/database/tables",
                headers={"Authorization": f"Bearer {admin_token}"},
            ).status_code
            == 404
        )
    get_settings.cache_clear()


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
@patch("app.api.ws_audio.save_audio_to_storage", new_callable=AsyncMock)
def test_upload_audio_enforces_content_type_and_size_cap(mock_save, mock_get_user, test_app):
    mock_get_user.return_value = {"username": "dr_test", "role": "doctor", "is_active": True}
    mock_save.return_value = "https://example.supabase.co/storage/s1.wav"
    token = create_access_token({"sub": "dr_test", "role": "doctor"})
    headers = {"Authorization": f"Bearer {token}"}

    with TestClient(test_app) as client:
        bad_type = client.post(
            "/api/v1/transcribe/upload-audio/s1",
            headers=headers,
            data={"patient_id": "PAT-1"},
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
        assert bad_type.status_code == 415

        bad_octet = client.post(
            "/api/v1/transcribe/upload-audio/s1",
            headers=headers,
            data={"patient_id": "PAT-1"},
            files={"file": ("note.pcm", b"\x00\x01", "application/octet-stream")},
        )
        assert bad_octet.status_code == 415

        too_large = client.post(
            "/api/v1/transcribe/upload-audio/s1",
            headers=headers,
            data={"patient_id": "PAT-1"},
            files={"file": ("big.wav", b"RIFF" + b"\x00" * (25 * 1024 * 1024 + 1), "audio/wav")},
        )
        assert too_large.status_code == 413

        ok_wav = client.post(
            "/api/v1/transcribe/upload-audio/s1",
            headers=headers,
            data={"patient_id": "PAT-1"},
            files={"file": ("clip.wav", b"RIFF\x00\x00\x00\x00WAVEfmt ", "audio/wav")},
        )
        assert ok_wav.status_code == 200

        ok_webm = client.post(
            "/api/v1/transcribe/upload-audio/s1",
            headers=headers,
            data={"patient_id": "PAT-1"},
            files={"file": ("clip.webm", b"\x1a\x45\xdf\xa3", "audio/webm;codecs=opus")},
        )
        assert ok_webm.status_code == 200


@patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
def test_websocket_enforces_25mb_audio_cap(mock_get_user, test_app):
    mock_get_user.return_value = {"username": "dr_ws", "role": "doctor", "is_active": True}
    token = create_access_token({"sub": "dr_ws", "role": "doctor"})
    with (
        patch("app.api.ws_audio.transcribe_audio", return_value=[]),
        TestClient(test_app) as client,
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect(f"/ws/v1/audio/s-cap?token={token}") as ws,
    ):
        chunk = b"\x00" * (5 * 1024 * 1024)
        for _ in range(6):
            ws.send_bytes(chunk)
        ws.receive_json()
    assert exc_info.value.code == 1009
