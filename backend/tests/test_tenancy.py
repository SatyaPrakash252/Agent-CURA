"""
Tests for Phase 2 multi-tenant org_id isolation across consultations, patients,
FHIR transmissions, dashboard stats, and clinical audit logging.
"""

import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.middleware.auth import create_access_token, hash_password
from app.models.schemas import BillingCode, ConsultationResult, SOAPNote

ORG_A = "11111111-1111-1111-1111-111111111111"
ORG_B = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def tenancy_env(monkeypatch, tmp_path):
    db_file = tmp_path / "tenancy.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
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
            yield client, db_file, database

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_consultation_and_patient_isolation_across_orgs(tenancy_env):
    client, db_file, database = tenancy_env

    # Create one user in Org A and one user in Org B
    await database.create_user(
        username="doc_a",
        password_hash=hash_password("PassA!123"),
        full_name="Dr. Org A",
        role="doctor",
        org_id=ORG_A,
    )
    await database.create_user(
        username="doc_b",
        password_hash=hash_password("PassB!123"),
        full_name="Dr. Org B",
        role="doctor",
        org_id=ORG_B,
    )

    token_a = create_access_token({"sub": "doc_a", "role": "doctor", "org_id": ORG_A})
    token_b = create_access_token({"sub": "doc_b", "role": "doctor", "org_id": ORG_B})
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Finalize a consultation in Org A
    fake_result_a = ConsultationResult(
        session_id="sess-org-a-1",
        patient_id="PAT-A-1",
        soap=SOAPNote(subjective="S-A", objective="O-A", assessment="A-A", plan="P-A"),
        billing_codes=[BillingCode(code="J02.9", description="Acute pharyngitis")],
        fhir_bundle={"resourceType": "Bundle", "type": "transaction", "entry": []},
        confidence_score=88.0,
    )

    async def _fake_process_a(
        transcript, patient_id, session_id, speaker_segments=None, org_id=ORG_A
    ):
        await database.save_consultation(session_id, patient_id, fake_result_a, org_id=org_id)
        return fake_result_a

    with patch("app.api.routes_consultation.Orchestrator") as mock_orch_cls:
        mock_orch = MagicMock()
        mock_orch.process_consultation = AsyncMock(side_effect=_fake_process_a)
        mock_orch_cls.return_value = mock_orch

        fin_a = client.post(
            "/api/v1/consultation/finalize",
            headers=headers_a,
            json={
                "session_id": "sess-org-a-1",
                "patient_id": "PAT-A-1",
                "transcript": "Doctor: Hello",
                "patient_name": "Synthetic A",
            },
        )
        assert fin_a.status_code == 200

    # Save a second consultation directly in Org B
    fake_result_b = ConsultationResult(
        session_id="sess-org-b-1",
        patient_id="PAT-B-1",
        soap=SOAPNote(subjective="S-B", objective="O-B", assessment="A-B", plan="P-B"),
        confidence_score=75.0,
    )
    await database.save_consultation("sess-org-b-1", "PAT-B-1", fake_result_b, org_id=ORG_B)

    # Org A user sees Org A consultation, gets 404 for Org B consultation
    assert client.get("/api/v1/consultation/sess-org-a-1", headers=headers_a).status_code == 200
    assert client.get("/api/v1/consultation/sess-org-b-1", headers=headers_a).status_code == 404

    # Org B user gets 404 for Org A consultation, FHIR bundle, and FHIR transmit
    assert client.get("/api/v1/consultation/sess-org-a-1", headers=headers_b).status_code == 404
    assert (
        client.get("/api/v1/consultation/sess-org-a-1/fhir", headers=headers_b).status_code == 404
    )
    assert client.post("/api/v1/fhir/transmit/sess-org-a-1", headers=headers_b).status_code == 404

    # List endpoints return ONLY the caller's org
    list_a = client.get("/api/v1/consultation/", headers=headers_a).json()
    list_b = client.get("/api/v1/consultation/", headers=headers_b).json()
    assert [c["session_id"] for c in list_a] == ["sess-org-a-1"]
    assert [c["session_id"] for c in list_b] == ["sess-org-b-1"]

    # Patient endpoints are scoped by org_id
    patients_a = client.get("/api/v1/patients/", headers=headers_a).json()
    patients_b = client.get("/api/v1/patients/", headers=headers_b).json()
    assert [p["patient_id"] for p in patients_a] == ["PAT-A-1"]
    assert [p["patient_id"] for p in patients_b] == ["PAT-B-1"]
    assert client.get("/api/v1/patients/PAT-A-1", headers=headers_b).status_code == 404
    assert client.get("/api/v1/patients/PAT-A-1/history", headers=headers_b).json() == []

    # Dashboard stats scoped by org_id
    stats_a = client.get("/api/v1/consultation/stats/dashboard", headers=headers_a).json()
    assert stats_a["patient_count"] == 1
    assert stats_a["today_sessions"] == 1

    # Audit log recorded finalize and read for doc_a
    conn = sqlite3.connect(db_file)
    audits = conn.execute(
        "SELECT action, resource_id FROM audit_log WHERE username = ?",
        ("doc_a",),
    ).fetchall()
    conn.close()
    assert ("consultation_finalize", "sess-org-a-1") in audits
    assert ("consultation_read", "sess-org-a-1") in audits
