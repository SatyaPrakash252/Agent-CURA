"""
Project Cura - API Route Tests.

Tests REST API endpoints using FastAPI TestClient.
"""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    """Create a test client with mocked dependencies."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    monkeypatch.delenv("SIGNUP_INVITE_CODE", raising=False)
    from app.config import get_settings

    get_settings.cache_clear()

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.init_db"),
        patch("app.models.database.sync_sqlite_to_supabase", new_callable=AsyncMock),
    ):
        from app.main import create_app

        yield TestClient(create_app())
    get_settings.cache_clear()


class TestRootEndpoint:
    def test_root(self, client):
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert "message" in data
        assert data["version"] == "2.0.0"
        assert "api_prefix" in data


class TestHealthEndpoint:
    def test_health_v1(self, client):
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "whisper_loaded" in data
        assert "groq_configured" in data
        assert "supabase_connected" in data

    def test_health_legacy(self, client):
        response = client.get("/api/health")
        assert response.status_code == 200


class TestAuthEndpoints:
    @patch("app.api.routes_auth.get_user_by_username", new_callable=AsyncMock)
    @patch("app.api.routes_auth.update_user_last_login", new_callable=AsyncMock)
    @patch("app.api.routes_auth.log_audit", new_callable=AsyncMock)
    def test_login_success(self, mock_audit, mock_update, mock_get_user, client):
        from app.middleware.auth import hash_password

        mock_get_user.return_value = {
            "username": "admin",
            "password_hash": hash_password("admin123"),
            "full_name": "Administrator",
            "role": "admin",
            "is_active": True,
        }

        response = client.post(
            "/api/v1/auth/login",
            json={
                "username": "admin",
                "password": "admin123",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["username"] == "admin"

    @patch("app.api.routes_auth.get_user_by_username", new_callable=AsyncMock)
    @patch("app.api.routes_auth.create_user", new_callable=AsyncMock)
    @patch("app.api.routes_auth.update_user_last_login", new_callable=AsyncMock)
    @patch("app.api.routes_auth.log_audit", new_callable=AsyncMock)
    def test_signup_success(self, mock_audit, mock_update, mock_create, mock_get_user, client):
        mock_get_user.return_value = None
        mock_create.return_value = {
            "username": "newdoctor",
            "full_name": "Dr. House",
            "role": "doctor",
            "expertise": "Diagnostic Medicine",
            "credentials": "NPI-55555",
        }

        response = client.post(
            "/api/v1/auth/signup",
            json={
                "username": "newdoctor",
                "password": "doctorpassword",
                "full_name": "Dr. House",
                "expertise": "Diagnostic Medicine",
                "credentials": "NPI-55555",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["username"] == "newdoctor"
        assert data["expertise"] == "Diagnostic Medicine"
        assert data["credentials"] == "NPI-55555"

    @patch("app.api.routes_auth.get_user_by_username", new_callable=AsyncMock)
    def test_login_invalid_password(self, mock_get_user, client):
        from app.middleware.auth import hash_password

        mock_get_user.return_value = {
            "username": "admin",
            "password_hash": hash_password("correct-password"),
            "full_name": "Admin",
            "role": "admin",
            "is_active": True,
        }

        response = client.post(
            "/api/v1/auth/login",
            json={
                "username": "admin",
                "password": "wrong-password",
            },
        )
        assert response.status_code == 401

    @patch("app.api.routes_auth.get_user_by_username", new_callable=AsyncMock)
    def test_login_user_not_found(self, mock_get_user, client):
        mock_get_user.return_value = None

        response = client.post(
            "/api/v1/auth/login",
            json={
                "username": "nonexistent",
                "password": "pass",
            },
        )
        assert response.status_code == 401


class TestConsultationEndpoints:
    def _get_auth_token(self, client) -> str:
        """Helper to get a valid JWT token for protected routes."""
        from app.middleware.auth import create_access_token

        return create_access_token({"sub": "test-user", "role": "doctor"})

    @patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
    @patch("app.api.routes_consultation.get_recent_consultations", new_callable=AsyncMock)
    def test_list_consultations(self, mock_recent, mock_get_user, client):
        mock_get_user.return_value = {"username": "test-user", "role": "doctor", "is_active": True}
        mock_recent.return_value = []
        token = self._get_auth_token(client)
        response = client.get(
            "/api/v1/consultation/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200

    @patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock)
    @patch("app.api.routes_consultation.get_dashboard_stats", new_callable=AsyncMock)
    def test_dashboard_stats(self, mock_stats, mock_get_user, client):
        mock_get_user.return_value = {"username": "test-user", "role": "doctor", "is_active": True}
        mock_stats.return_value = {
            "patient_count": 10,
            "today_sessions": 3,
            "avg_confidence": 91.5,
        }
        token = self._get_auth_token(client)
        response = client.get(
            "/api/v1/consultation/stats/dashboard",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["patient_count"] == 10
