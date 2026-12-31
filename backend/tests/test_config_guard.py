"""
Tests for Phase 1.1 configuration security guards and required secret settings.
"""

import base64
import json

import pytest
from pydantic import ValidationError

from app.config import Settings


def _make_jwt_like(role: str) -> str:
    """Build an unsigned JWT-shaped token for testing role inspection without real secrets."""
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
    return f"{header}.{payload}.sig"


def _base_valid_kwargs() -> dict:
    return {
        "APP_ENV": "production",
        "GROQ_API_KEY": "gsk_test_key_placeholder",
        "SUPABASE_URL": "https://example.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": _make_jwt_like("service_role"),
        "JWT_SECRET_KEY": "a" * 32,
        "ADMIN_PASSWORD": "StrongUniqueAdminPassword!99",
        "CORS_ORIGINS": ["https://agent-cura.vercel.app"],
        "_env_file": None,
    }


def test_production_rejects_default_jwt_secret():
    kwargs = _base_valid_kwargs()
    kwargs["JWT_SECRET_KEY"] = "change-this-to-a-random-64-char-string"
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(**kwargs)


def test_production_rejects_short_jwt_secret():
    kwargs = _base_valid_kwargs()
    kwargs["JWT_SECRET_KEY"] = "too-short-secret"
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(**kwargs)


@pytest.mark.parametrize(
    "placeholder",
    ["admin123", "change-me-immediately", "change-this-password"],
)
def test_production_rejects_placeholder_admin_password(placeholder):
    kwargs = _base_valid_kwargs()
    kwargs["ADMIN_PASSWORD"] = placeholder
    with pytest.raises(ValidationError, match="ADMIN_PASSWORD"):
        Settings(**kwargs)


def test_production_rejects_localhost_cors():
    kwargs = _base_valid_kwargs()
    kwargs["CORS_ORIGINS"] = ["https://agent-cura.vercel.app", "http://localhost:3000"]
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(**kwargs)


def test_rejects_missing_jwt_secret_and_admin_password(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            GROQ_API_KEY="gsk_test",
            SUPABASE_URL="https://example.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="test-service-role-key",
            _env_file=None,
        )


def test_rejects_anon_key_only_without_service_role_key(monkeypatch):
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with pytest.raises(ValidationError, match="SUPABASE_SERVICE_ROLE_KEY"):
        Settings(
            GROQ_API_KEY="gsk_test",
            SUPABASE_URL="https://example.supabase.co",
            SUPABASE_KEY="anon-key-only",
            JWT_SECRET_KEY="a" * 32,
            ADMIN_PASSWORD="StrongUniqueAdminPassword!99",
            _env_file=None,
        )


def test_rejects_anon_or_publishable_key_in_service_role_var():
    for bad_key in ("sb_publishable_123456", _make_jwt_like("anon")):
        kwargs = _base_valid_kwargs()
        kwargs["SUPABASE_SERVICE_ROLE_KEY"] = bad_key
        with pytest.raises(ValidationError, match="SUPABASE_SERVICE_ROLE_KEY"):
            Settings(**kwargs)


def test_rejects_wildcard_cors_with_credentials():
    kwargs = _base_valid_kwargs()
    kwargs["CORS_ORIGINS"] = ["*"]
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(**kwargs)


def test_valid_production_settings_succeeds():
    settings = Settings(**_base_valid_kwargs())
    assert settings.APP_ENV == "production"
    assert settings.WHISPER_MODEL_SIZE == "small"
