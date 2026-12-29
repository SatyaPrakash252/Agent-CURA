"""
Tests for Phase 2 authentication hardening:
- bcrypt hashing and 72-byte password boundary rejection
- 60-minute JWT access tokens with org_id claims
- refresh token rotation and revocation on logout
- first-login must_change_password enforcement and password change
- invitation-only signup in production
- 5-failure login lockout returning 429 for 15 minutes
- auth audit logging (IP + user agent) and zero secret/token/hash leakage in logs
"""

import logging
import sqlite3
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.middleware.auth import decode_token, hash_password, verify_password


@pytest.fixture
def auth_client(monkeypatch, tmp_path):
    db_file = tmp_path / "auth_flow.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("JWT_EXPIRY_MINUTES", "60")
    monkeypatch.setenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    monkeypatch.delenv("SIGNUP_INVITE_CODE", raising=False)
    get_settings.cache_clear()

    from app.api import routes_auth
    from app.models import database

    routes_auth._failed_logins.clear()
    monkeypatch.setattr(database, "DB_FILE", str(db_file))
    monkeypatch.setattr(database, "_local_db_initialized", False)

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.models.database.is_supabase_available", return_value=False),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            yield client, db_file

    get_settings.cache_clear()


def test_bcrypt_hash_verify_and_legacy_rejection():
    hashed = hash_password("ClinicPass123!")
    assert hashed.startswith("$2")
    assert len(hashed) >= 50
    assert verify_password("ClinicPass123!", hashed) is True
    assert verify_password("WrongPass!", hashed) is False
    # Malformed or legacy SHA-256 hex hash must fail safely without raising
    assert (
        verify_password(
            "admin123", "240be518fabd2724ddb6f04eeb1da5967448d7e831c08c8fa822809f74c720a9"
        )
        is False
    )


def test_rejects_passwords_exceeding_72_bytes(auth_client):
    client, _ = auth_client
    over_72 = "a" * 73
    resp = client.post(
        "/api/v1/auth/signup",
        json={
            "username": "longpassdoc",
            "password": over_72,
            "full_name": "Dr. Long",
            "expertise": "General Medicine",
            "credentials": "NPI-100",
        },
    )
    assert resp.status_code == 422

    # Multi-byte UTF-8 characters (>72 bytes even when <72 characters)
    utf8_over_72 = "é" * 37  # 74 UTF-8 bytes
    resp_utf8 = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": utf8_over_72},
    )
    assert resp_utf8.status_code == 422


def test_login_refresh_rotation_and_logout_flow(auth_client):
    client, db_file = auth_client

    # Sign up a regular clinician
    signup_resp = client.post(
        "/api/v1/auth/signup",
        json={
            "username": "dr_rotate",
            "password": "DocPassword!42",
            "full_name": "Dr. Rotate",
            "expertise": "Cardiology",
            "credentials": "NPI-777",
        },
        headers={"User-Agent": "pytest-agent/1.0"},
    )
    assert signup_resp.status_code == 200
    signup_data = signup_resp.json()
    assert signup_data["access_token"]
    assert signup_data["refresh_token"]
    assert signup_data["org_id"]

    # Access token claims must include org_id and 60-minute expiry
    assert Settings.model_fields["JWT_EXPIRY_MINUTES"].default == 60
    claims = decode_token(signup_data["access_token"])
    assert claims is not None
    assert claims["org_id"] == signup_data["org_id"]
    assert claims["exp"] - claims["iat"] == 3600

    # Refresh token stored in DB must be hashed (raw token must NOT be stored)
    conn = sqlite3.connect(db_file)
    rows = conn.execute("SELECT token_hash FROM refresh_tokens").fetchall()
    conn.close()
    assert len(rows) >= 1
    assert all(r[0] != signup_data["refresh_token"] for r in rows)

    # Login issues fresh access + refresh tokens
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_rotate", "password": "DocPassword!42"},
        headers={"User-Agent": "pytest-login/2.0"},
    )
    assert login_resp.status_code == 200
    r1 = login_resp.json()["refresh_token"]
    assert r1

    # Refresh rotates token: r1 -> r2
    ref1 = client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert ref1.status_code == 200
    ref1_data = ref1.json()
    r2 = ref1_data["refresh_token"]
    assert r2
    assert r2 != r1

    # Presenting old rotated token r1 again must fail with 401
    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert replay.status_code == 401

    # Logout revokes r2 (plus replay detection revoked r2 too if reused, so login fresh first)
    login2 = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_rotate", "password": "DocPassword!42"},
    )
    assert login2.status_code == 200
    r3 = login2.json()["refresh_token"]

    ref2 = client.post("/api/v1/auth/refresh", json={"refresh_token": r3})
    assert ref2.status_code == 200
    r4 = ref2.json()["refresh_token"]

    logout_resp = client.post("/api/v1/auth/logout", json={"refresh_token": r4})
    assert logout_resp.status_code == 200

    after_logout = client.post("/api/v1/auth/refresh", json={"refresh_token": r4})
    assert after_logout.status_code == 401


def test_admin_bootstrap_forces_password_change_on_first_login(auth_client):
    client, _ = auth_client

    # Bootstrapped admin logs in with env password -> must_change_password=True
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "StrongAdminPassword!99"},
    )
    assert login_resp.status_code == 200
    data = login_resp.json()
    assert data["must_change_password"] is True
    token = data["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # PHI route blocked until password changed
    blocked = client.get("/api/v1/consultation/", headers=headers)
    assert blocked.status_code == 403

    # /me still reachable
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    # Wrong current password rejected
    bad_change = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "wrong", "new_password": "NewStrongAdminPassword!100"},
    )
    assert bad_change.status_code == 401

    # Valid password change succeeds and clears must_change_password
    ok_change = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={
            "current_password": "StrongAdminPassword!99",
            "new_password": "NewStrongAdminPassword!100",
        },
    )
    assert ok_change.status_code == 200
    new_token = ok_change.json()["access_token"]
    assert ok_change.json()["must_change_password"] is False

    # Now consultation route succeeds
    allowed = client.get(
        "/api/v1/consultation/",
        headers={"Authorization": f"Bearer {new_token}"},
    )
    assert allowed.status_code == 200


def test_production_signup_is_invitation_only(monkeypatch, tmp_path):
    db_file = tmp_path / "prod_invite.db"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("JWT_EXPIRY_MINUTES", "60")
    monkeypatch.setenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "https://agent-cura.vercel.app")
    monkeypatch.setenv("SIGNUP_INVITE_CODE", "INVITE-ONLY-2026")
    get_settings.cache_clear()

    from app.models import database

    monkeypatch.setattr(database, "DB_FILE", str(db_file))
    monkeypatch.setattr(database, "_local_db_initialized", False)

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.models.database.is_supabase_available", return_value=False),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            payload = {
                "username": "dr_invited",
                "password": "DocPassword!42",
                "full_name": "Dr. Invited",
                "expertise": "Internal Medicine",
                "credentials": "NPI-888",
            }
            no_code = client.post("/api/v1/auth/signup", json=payload)
            assert no_code.status_code == 403

            bad_code = client.post(
                "/api/v1/auth/signup", json={**payload, "invite_code": "wrong-code"}
            )
            assert bad_code.status_code == 403

            ok_code = client.post(
                "/api/v1/auth/signup", json={**payload, "invite_code": "INVITE-ONLY-2026"}
            )
            assert ok_code.status_code == 200

    get_settings.cache_clear()


def test_failed_login_lockout_returns_429_for_15_minutes(auth_client, monkeypatch):
    client, _ = auth_client
    client.post(
        "/api/v1/auth/signup",
        json={
            "username": "dr_lock",
            "password": "CorrectPassword!1",
            "full_name": "Dr. Lock",
            "expertise": "Neurology",
            "credentials": "NPI-123",
        },
    )
    client.post(
        "/api/v1/auth/signup",
        json={
            "username": "dr_other",
            "password": "OtherPassword!1",
            "full_name": "Dr. Other",
            "expertise": "Pediatrics",
            "credentials": "NPI-456",
        },
    )

    clock = [1000.0]
    monkeypatch.setattr("app.api.routes_auth.time.monotonic", lambda: clock[0])

    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={"username": "dr_lock", "password": "wrong"})
        assert r.status_code == 401

    # Next attempt (even with correct password) must be locked out with 429
    locked = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_lock", "password": "CorrectPassword!1"},
    )
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers

    # Unrelated user is unaffected
    other = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_other", "password": "OtherPassword!1"},
    )
    assert other.status_code == 200

    # After 15 minutes (900s), dr_lock can log in again
    clock[0] += 901.0
    unlocked = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_lock", "password": "CorrectPassword!1"},
    )
    assert unlocked.status_code == 200


def test_auth_events_audit_logged_and_no_secrets_in_logs(auth_client, caplog):
    client, db_file = auth_client
    caplog.set_level(logging.DEBUG)

    secret_pw = "FixtureSecretPass!789"
    new_pw = "FixtureNewPass!999"

    s_resp = client.post(
        "/api/v1/auth/signup",
        json={
            "username": "dr_audit",
            "password": secret_pw,
            "full_name": "Dr. Audit",
            "expertise": "General Medicine",
            "credentials": "NPI-321",
        },
        headers={"User-Agent": "CuraTestBrowser/9.0"},
    )
    assert s_resp.status_code == 200

    bad_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_audit", "password": "WrongPassword!1"},
        headers={"User-Agent": "CuraTestBrowser/9.0"},
    )
    assert bad_resp.status_code == 401

    l_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "dr_audit", "password": secret_pw},
        headers={"User-Agent": "CuraTestBrowser/9.0"},
    )
    assert l_resp.status_code == 200
    l_data = l_resp.json()

    r_resp = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": l_data["refresh_token"]},
        headers={"User-Agent": "CuraTestBrowser/9.0"},
    )
    assert r_resp.status_code == 200
    r_data = r_resp.json()

    cp_resp = client.post(
        "/api/v1/auth/change-password",
        headers={
            "Authorization": f"Bearer {r_data['access_token']}",
            "User-Agent": "CuraTestBrowser/9.0",
        },
        json={"current_password": secret_pw, "new_password": new_pw},
    )
    assert cp_resp.status_code == 200
    cp_data = cp_resp.json()

    lo_resp = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": cp_data["refresh_token"]},
        headers={"User-Agent": "CuraTestBrowser/9.0"},
    )
    assert lo_resp.status_code == 200

    # Verify audit_log captured all auth actions with user_agent & ip_address
    conn = sqlite3.connect(db_file)
    actions = conn.execute(
        "SELECT action, ip_address, details FROM audit_log WHERE username = ?",
        ("dr_audit",),
    ).fetchall()
    conn.close()
    action_names = {row[0] for row in actions}
    assert {"signup", "failed_login", "login", "password_change", "logout"}.issubset(action_names)
    assert all("CuraTestBrowser/9.0" in (row[2] or "") for row in actions)

    # Assert NO password, token, or bcrypt hash appeared in captured logs
    log_text = caplog.text
    for sensitive in (
        secret_pw,
        new_pw,
        l_data["access_token"],
        l_data["refresh_token"],
        r_data["access_token"],
        r_data["refresh_token"],
        cp_data["access_token"],
        cp_data["refresh_token"],
        "$2b$",
        "$2a$",
    ):
        assert sensitive not in log_text, f"Sensitive material leaked into logs: {sensitive[:8]}..."
