"""
Phase 3 repository integration tests against real PostgreSQL (`docker compose up db`).

Covers:
- Alembic upgrade head (including 0001 -> 0002 JSONB backfill) and downgrade base
- Normalized relational consultation round-trip (billing codes, intents, flags, segments, notes, FHIR)
- Cursor-based consultation pagination (`limit`, `cursor`, `X-Next-Cursor`)
- `DatabaseUnavailable` propagation -> HTTP 503 (never silent fallback)
- 200-consultation list performance benchmark (< 300 ms)
"""

import json
import os
import time
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.errors import DatabaseUnavailable
from app.middleware.auth import create_access_token
from app.models import database
from app.models.schemas import (
    BillingCode,
    ClinicalIntent,
    ConsultationResult,
    SafetyFlag,
    SOAPNote,
    SpeakerSegment,
)
from tests.conftest import resolve_local_postgres_url


def _pg_url_for_db(base_url: str, db_name: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    return urllib.parse.urlunparse(parsed._replace(path=f"/{db_name}"))


def _sync_dsn(url: str) -> str:
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg2://" + cleaned[len("postgresql://") :]
    return cleaned


def test_alembic_upgrade_downgrade_and_jsonb_backfill():
    """
    Verify on a brand-new empty Postgres database:
    - upgrade to 0001_baseline creates baseline schema
    - existing fhir_payload JSONB rows backfill into normalized child tables in 0002
    - downgrade base leaves zero application tables
    - upgrade head restores the complete normalized schema cleanly
    """
    base_url = resolve_local_postgres_url()
    admin_url = _pg_url_for_db(base_url, "postgres")
    mig_db_name = "cura_phase3_mig_test"
    mig_url = _pg_url_for_db(base_url, mig_db_name)

    admin_engine = create_engine(_sync_dsn(admin_url), isolation_level="AUTOCOMMIT", future=True)
    with admin_engine.connect() as conn:
        conn.execute(
            text(
                f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{mig_db_name}' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(text(f"DROP DATABASE IF EXISTS {mig_db_name}"))
        conn.execute(text(f"CREATE DATABASE {mig_db_name}"))

    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = AlembicConfig(str(alembic_ini))
    mig_engine = create_engine(_sync_dsn(mig_url), future=True)

    try:
        with patch.dict(os.environ, {"DIRECT_URL": mig_url, "DATABASE_URL": mig_url}, clear=False):
            alembic_command.upgrade(cfg, "0001_baseline")

            legacy_payload = {
                "billing_codes": [
                    {
                        "code": "J02.9",
                        "description": "Acute pharyngitis",
                        "code_type": "ICD-10-CM",
                        "validated": True,
                    }
                ],
                "intents": [
                    {"type": "MEDICINE", "item": "Paracetamol 500mg", "urgency": "routine"}
                ],
                "safety_flags": [
                    {
                        "level": "WARNING",
                        "message": "Synthetic allergy check",
                        "requires_review": True,
                        "source": "rule_engine",
                    }
                ],
                "speaker_segments": [
                    {"speaker": "Doctor", "text": "Hello", "start_time": 0.0, "end_time": 1.2},
                    {
                        "speaker": "Patient",
                        "text": "Sore throat",
                        "start_time": 1.3,
                        "end_time": 3.0,
                    },
                ],
                "fhir_bundle": {"resourceType": "Bundle", "type": "transaction", "entry": []},
            }

            with mig_engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO public.consultations (
                            session_id, patient_id, org_id,
                            subjective, objective, assessment, plan,
                            raw_transcript, redacted_transcript, confidence_score, fhir_payload
                        ) VALUES (
                            'legacy-sess-1', 'PAT-LEG-1', CAST(:org_id AS uuid),
                            'Legacy S', 'Legacy O', 'Legacy A', 'Legacy P',
                            'raw', 'redacted', 80.0, CAST(:payload AS jsonb)
                        )
                        """
                    ),
                    {"org_id": DEFAULT_ORG_ID, "payload": json.dumps(legacy_payload)},
                )

            alembic_command.upgrade(cfg, "head")

            with mig_engine.connect() as conn:
                cols = {
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema = 'public' AND table_name = 'consultations'"
                        )
                    ).fetchall()
                }
                assert "fhir_payload" not in cols
                assert "fhir_bundle" in cols

                cid = conn.execute(
                    text("SELECT id FROM public.consultations WHERE session_id = 'legacy-sess-1'")
                ).scalar_one()
                bc = conn.execute(
                    text(
                        "SELECT code, validated FROM public.billing_codes WHERE consultation_id = :id"
                    ),
                    {"id": cid},
                ).fetchall()
                ci = conn.execute(
                    text(
                        "SELECT intent_type, item FROM public.clinical_intents WHERE consultation_id = :id"
                    ),
                    {"id": cid},
                ).fetchall()
                sf = conn.execute(
                    text(
                        "SELECT level, message, requires_review FROM public.safety_flags WHERE consultation_id = :id"
                    ),
                    {"id": cid},
                ).fetchall()
                ss = conn.execute(
                    text(
                        "SELECT seq, speaker, text FROM public.speaker_segments WHERE consultation_id = :id ORDER BY seq"
                    ),
                    {"id": cid},
                ).fetchall()
                cn = conn.execute(
                    text(
                        "SELECT version, source, subjective FROM public.consultation_notes WHERE consultation_id = :id"
                    ),
                    {"id": cid},
                ).fetchall()

                assert bc == [("J02.9", True)]
                assert ci == [("MEDICINE", "Paracetamol 500mg")]
                assert sf == [("WARNING", "Synthetic allergy check", True)]
                assert ss == [(0, "Doctor", "Hello"), (1, "Patient", "Sore throat")]
                assert cn == [(1, "model", "Legacy S")]

            # Downgrade back to base and verify empty schema
            alembic_command.downgrade(cfg, "base")
            with mig_engine.connect() as conn:
                tables = {
                    r[0]
                    for r in conn.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                    ).fetchall()
                }
                assert tables - {"alembic_version"} == set()

            # Re-upgrade cleanly from empty DB
            alembic_command.upgrade(cfg, "head")
    finally:
        mig_engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{mig_db_name}' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {mig_db_name}"))
        admin_engine.dispose()


@pytest.mark.asyncio
async def test_save_and_get_consultation_round_trip(postgres_db):
    """Create a consultation with billing codes, intents, flags, segments, and FHIR; read back via join."""
    _db_url, pg_engine = postgres_db

    result = ConsultationResult(
        session_id="repo-roundtrip-1",
        patient_id="PAT-RT-1",
        soap=SOAPNote(
            subjective="Synthetic sore throat for 3 days.",
            objective="Temp 100.4F, mild pharyngeal erythema.",
            assessment="Acute viral pharyngitis (synthetic).",
            plan="Supportive hydration and paracetamol 500mg PRN.",
        ),
        billing_codes=[
            BillingCode(code="J02.9", description="Acute pharyngitis, unspecified"),
            BillingCode(code="R50.9", description="Fever, unspecified", code_type="ICD-10-CM"),
        ],
        intents=[
            ClinicalIntent(type="MEDICINE", item="Paracetamol 500mg", urgency="routine"),
            ClinicalIntent(type="FOLLOWUP", item="Return in 72h if worse", urgency="urgent"),
        ],
        safety_flags=[
            SafetyFlag(level="WARNING", message="Check NSAID allergy", requires_review=True),
            SafetyFlag(level="INFO", message="Standard viral course", requires_review=False),
        ],
        speaker_segments=[
            SpeakerSegment(speaker="Doctor", text="How long?", start_time=0.0, end_time=1.0),
            SpeakerSegment(speaker="Patient", text="Three days.", start_time=1.2, end_time=2.5),
        ],
        raw_transcript="Doctor: How long?\nPatient: Three days.",
        redacted_transcript="Doctor: How long?\nPatient: Three days.",
        fhir_bundle={
            "resourceType": "Bundle",
            "type": "transaction",
            "entry": [{"resource": {"id": "1"}}],
        },
        confidence_score=84.5,
        created_at="2026-12-30T12:00:00+00:00",
    )

    saved = await database.save_consultation(
        "repo-roundtrip-1", "PAT-RT-1", result, org_id=DEFAULT_ORG_ID
    )
    assert saved is not None
    assert saved["session_id"] == "repo-roundtrip-1"

    fetched = await database.get_consultation("repo-roundtrip-1", org_id=DEFAULT_ORG_ID)
    assert fetched is not None
    assert fetched["patient_id"] == "PAT-RT-1"
    assert fetched["soap_subjective"] == result.soap.subjective
    assert fetched["soap_objective"] == result.soap.objective
    assert fetched["soap_assessment"] == result.soap.assessment
    assert fetched["soap_plan"] == result.soap.plan
    assert [(b["code"], b["description"]) for b in fetched["billing_codes"]] == [
        ("J02.9", "Acute pharyngitis, unspecified"),
        ("R50.9", "Fever, unspecified"),
    ]
    assert [(i["type"], i["item"], i["urgency"]) for i in fetched["intents"]] == [
        ("MEDICINE", "Paracetamol 500mg", "routine"),
        ("FOLLOWUP", "Return in 72h if worse", "urgent"),
    ]
    assert [(f["level"], f["message"], f["requires_review"]) for f in fetched["safety_flags"]] == [
        ("WARNING", "Check NSAID allergy", True),
        ("INFO", "Standard viral course", False),
    ]
    assert [(s["speaker"], s["text"]) for s in fetched["speaker_segments"]] == [
        ("Doctor", "How long?"),
        ("Patient", "Three days."),
    ]
    assert fetched["fhir_bundle"] == result.fhir_bundle

    # Verify normalized rows exist in relational child tables
    with pg_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM public.billing_codes")).scalar_one() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM public.clinical_intents")).scalar_one() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM public.safety_flags")).scalar_one() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM public.speaker_segments")).scalar_one() == 2
        assert (
            conn.execute(text("SELECT COUNT(*) FROM public.consultation_notes")).scalar_one() == 1
        )

    history = await database.get_patient_history("PAT-RT-1", org_id=DEFAULT_ORG_ID)
    assert len(history) == 1
    assert history[0]["session_id"] == "repo-roundtrip-1"


@pytest.mark.asyncio
async def test_consultation_cursor_pagination(monkeypatch, postgres_db):
    """GET /api/v1/consultation/ paginates deterministically with limit + created_at cursor."""
    db_url, _ = postgres_db
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    get_settings.cache_clear()

    base_dt = datetime(2026, 12, 30, 10, 0, 0, tzinfo=UTC)
    for i in range(5):
        await database.save_consultation(
            f"page-sess-{i}",
            "PAT-PAGE",
            ConsultationResult(
                session_id=f"page-sess-{i}",
                patient_id="PAT-PAGE",
                soap=SOAPNote(subjective=f"S-{i}"),
                created_at=(base_dt + timedelta(minutes=i)).isoformat(),
            ),
            org_id=DEFAULT_ORG_ID,
        )

    await database.create_user(
        username="dr_page",
        password_hash="not-used",
        full_name="Dr. Page",
        role="doctor",
        org_id=DEFAULT_ORG_ID,
    )
    token = create_access_token({"sub": "dr_page", "role": "doctor", "org_id": DEFAULT_ORG_ID})
    headers = {"Authorization": f"Bearer {token}"}

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            p1 = client.get("/api/v1/consultation/?limit=2", headers=headers)
            assert p1.status_code == 200
            assert [r["session_id"] for r in p1.json()] == ["page-sess-4", "page-sess-3"]
            cursor1 = p1.headers.get("X-Next-Cursor")
            assert cursor1

            p2 = client.get(
                f"/api/v1/consultation/?limit=2&cursor={urllib.parse.quote(cursor1)}",
                headers=headers,
            )
            assert p2.status_code == 200
            assert [r["session_id"] for r in p2.json()] == ["page-sess-2", "page-sess-1"]
            cursor2 = p2.headers.get("X-Next-Cursor")
            assert cursor2

            p3 = client.get(
                f"/api/v1/consultation/?limit=2&cursor={urllib.parse.quote(cursor2)}",
                headers=headers,
            )
            assert p3.status_code == 200
            assert [r["session_id"] for r in p3.json()] == ["page-sess-0"]
            assert "X-Next-Cursor" not in p3.headers

    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_database_unavailable_raises_and_returns_503(monkeypatch):
    """Unreachable Postgres must raise DatabaseUnavailable and yield HTTP 503."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:59999/cura_missing"
    )
    monkeypatch.setenv("DB_CONNECT_TIMEOUT", "1")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    get_settings.cache_clear()
    database.reset_engine()

    with pytest.raises(DatabaseUnavailable):
        await database.get_consultation("any-sess", org_id=DEFAULT_ORG_ID)

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
    ):
        from app.main import create_app

        token = create_access_token({"sub": "dr_down", "role": "doctor", "org_id": DEFAULT_ORG_ID})
        with TestClient(create_app()) as client:
            resp = client.get(
                "/api/v1/consultation/",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 503
            assert resp.json()["detail"] == "Database is temporarily unavailable"

    database.reset_engine()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_200_consultation_list_under_300ms(postgres_db):
    """Benchmark listing 200 normalized consultations from local Postgres (< 300 ms)."""
    _db_url, pg_engine = postgres_db
    base_dt = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)

    with pg_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO public.patients (patient_id, org_id, name, age, gender, created_at)
                VALUES ('PAT-BENCH', CAST(:org_id AS uuid), 'Synthetic Bench', 40, 'Other', :ts)
                ON CONFLICT (org_id, patient_id) DO NOTHING
                """
            ),
            {"org_id": DEFAULT_ORG_ID, "ts": base_dt},
        )
        rows = (
            conn.execute(
                text(
                    """
                INSERT INTO public.consultations (
                    session_id, patient_id, org_id,
                    subjective, objective, assessment, plan,
                    raw_transcript, redacted_transcript, confidence_score, fhir_bundle, created_at
                )
                SELECT
                    'bench-' || g,
                    'PAT-BENCH',
                    CAST(:org_id AS uuid),
                    'Synthetic subjective ' || g,
                    'Synthetic objective ' || g,
                    'Synthetic assessment ' || g,
                    'Synthetic plan ' || g,
                    'raw',
                    'redacted',
                    80.0,
                    '{"resourceType":"Bundle"}'::jsonb,
                    :ts + (g || ' seconds')::interval
                FROM generate_series(1, 200) AS g
                RETURNING id
                """
                ),
                {"org_id": DEFAULT_ORG_ID, "ts": base_dt},
            )
            .scalars()
            .all()
        )

        conn.execute(
            text(
                """
                INSERT INTO public.consultation_notes (
                    consultation_id, version, source, subjective, objective, assessment, plan
                )
                SELECT id, 1, 'model', 'S', 'O', 'A', 'P' FROM public.consultations
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO public.billing_codes (consultation_id, code, description, code_type, validated)
                SELECT id, 'J02.9', 'Acute pharyngitis', 'ICD-10-CM', true FROM public.consultations
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO public.clinical_intents (consultation_id, intent_type, item, urgency)
                SELECT id, 'FOLLOWUP', 'Follow up 1 week', 'routine' FROM public.consultations
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO public.safety_flags (consultation_id, level, message, requires_review)
                SELECT id, 'INFO', 'Synthetic check', false FROM public.consultations
                """
            )
        )
    assert len(rows) == 200

    # Warm pooler/engine once, then measure 200-row joined list
    await database.get_recent_consultations(limit=1, org_id=DEFAULT_ORG_ID)

    t0 = time.perf_counter()
    fetched = await database.get_recent_consultations(limit=200, org_id=DEFAULT_ORG_ID)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    print(f"BENCHMARK_200_CONSULTATIONS_MS={elapsed_ms:.2f}")
    assert len(fetched) == 200
    assert fetched[0]["billing_codes"][0]["code"] == "J02.9"
    assert elapsed_ms < 300.0
