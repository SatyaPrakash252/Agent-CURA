"""
Phase 4 integration tests for idempotency keys, Postgres job queue (`SKIP LOCKED`),
background worker execution, `/internal/tick` keepalive, and local E2E p50/p95 timing.
"""

import statistics
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import DEFAULT_ORG_ID, get_settings
from app.main import _tick_calls
from app.middleware.auth import create_access_token
from app.models import database
from app.models.schemas import (
    BillingCode,
    ClinicalIntent,
    ConsultationResult,
    FailureReason,
    SOAPNote,
)
from app.worker import process_one_pending_job


def _setup_client_env(monkeypatch, db_url: str, *, worker_enabled: bool = False) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    monkeypatch.setenv("WORKER_ENABLED", "true" if worker_enabled else "false")
    monkeypatch.setenv("INTERNAL_TICK_SECRET", "super-secret-tick-token")
    get_settings.cache_clear()
    _tick_calls.clear()


async def _make_user_headers(username: str = "dr_queue") -> dict[str, str]:
    await database.create_user(
        username=username,
        password_hash="not-used",
        full_name="Dr. Queue",
        role="doctor",
        org_id=DEFAULT_ORG_ID,
    )
    token = create_access_token({"sub": username, "role": "doctor", "org_id": DEFAULT_ORG_ID})
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_idempotency_key_returns_same_job_and_creates_one_row(monkeypatch, postgres_db):
    """Sending identical Idempotency-Key twice creates exactly 1 consultation and 1 job."""
    db_url, pg_engine = postgres_db
    _setup_client_env(monkeypatch, db_url)
    headers = await _make_user_headers("dr_idem")

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            payload = {
                "session_id": "idem-sess-1",
                "patient_id": "PAT-IDEM-1",
                "transcript": "Doctor: Fever?\nPatient: Two days.",
                "patient_name": "Synthetic Idem",
            }
            req_headers = {**headers, "Idempotency-Key": "client-idem-abc-1"}

            r1 = client.post("/api/v1/consultation/finalize", headers=req_headers, json=payload)
            assert r1.status_code == 202
            d1 = r1.json()
            assert d1["status"] == "queued"
            assert d1["status_url"] == "/api/v1/consultation/idem-sess-1"

            # Repeat with different client session_id but SAME Idempotency-Key
            r2 = client.post(
                "/api/v1/consultation/finalize",
                headers=req_headers,
                json={**payload, "session_id": "idem-sess-retry"},
            )
            assert r2.status_code == 202
            d2 = r2.json()
            assert d2 == d1

    with pg_engine.connect() as conn:
        c_cnt = conn.execute(text("SELECT COUNT(*) FROM public.consultations")).scalar_one()
        j_cnt = conn.execute(text("SELECT COUNT(*) FROM public.jobs")).scalar_one()
    assert c_cnt == 1
    assert j_cnt == 1
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_worker_completes_queued_job_with_fake_provider(monkeypatch, postgres_db):
    """Queueing via 202 POST /finalize and running the worker flips status to 'succeeded'."""
    db_url, pg_engine = postgres_db
    _setup_client_env(monkeypatch, db_url)
    headers = await _make_user_headers("dr_worker")

    fake_result = ConsultationResult(
        session_id="worker-sess-1",
        patient_id="PAT-WRK-1",
        status="succeeded",
        soap=SOAPNote(
            subjective="Synthetic cough for 4 days.",
            objective="Lungs clear to auscultation.",
            assessment="Acute viral bronchitis (synthetic).",
            plan="Supportive hydration and rest.",
        ),
        billing_codes=[BillingCode(code="J20.9", description="Acute bronchitis, unspecified")],
        intents=[
            ClinicalIntent(type="FOLLOWUP", item="Return if fever worsens", urgency="routine")
        ],
        fhir_bundle={"resourceType": "Bundle", "type": "transaction", "entry": []},
        confidence_score=86.0,
    )
    fake_orch = MagicMock()
    fake_orch.process_consultation = AsyncMock(return_value=fake_result)

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            queued = client.post(
                "/api/v1/consultation/finalize",
                headers=headers,
                json={
                    "session_id": "worker-sess-1",
                    "patient_id": "PAT-WRK-1",
                    "transcript": "Doctor: Cough?\nPatient: 4 days.",
                },
            )
            assert queued.status_code == 202
            status_url = queued.json()["status_url"]

            before = client.get(status_url, headers=headers)
            assert before.status_code == 200
            assert before.json()["status"] == "queued"
            assert before.json()["soap"] is None

            did_run = await process_one_pending_job(orchestrator_factory=lambda: fake_orch)
            assert did_run is True
            assert await process_one_pending_job(orchestrator_factory=lambda: fake_orch) is False

            after = client.get(status_url, headers=headers)
            assert after.status_code == 200
            body = after.json()
            assert body["status"] == "succeeded"
            assert body["soap"]["assessment"] == "Acute viral bronchitis (synthetic)."
            assert body["billing_codes"][0]["code"] == "J20.9"
            assert body["intents"][0]["type"] == "FOLLOWUP"

    with pg_engine.connect() as conn:
        job_row = (
            conn.execute(text("SELECT status, locked_at, attempts FROM public.jobs LIMIT 1"))
            .mappings()
            .one()
        )
    assert job_row["status"] == "succeeded"
    assert job_row["locked_at"] is None
    assert job_row["attempts"] == 1
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_worker_reclaims_expired_lease_and_persists_scribe_failure(monkeypatch, postgres_db):
    """Stale running jobs are reclaimed past lease expiry, and failed Scribe records clean state."""
    db_url, pg_engine = postgres_db
    _setup_client_env(monkeypatch, db_url)
    headers = await _make_user_headers("dr_lease")

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            queued = client.post(
                "/api/v1/consultation/finalize",
                headers=headers,
                json={
                    "session_id": "lease-sess-1",
                    "patient_id": "PAT-LEASE-1",
                    "transcript": "Doctor: Hello\nPatient: Fever.",
                },
            )
            assert queued.status_code == 202

            # Simulate an expired worker lease on the running job
            with pg_engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        UPDATE public.jobs
                        SET status = 'running',
                            locked_at = NOW() - interval '300 seconds',
                            attempts = 1
                        """
                    )
                )

            failed_result = ConsultationResult(
                session_id="lease-sess-1",
                patient_id="PAT-LEASE-1",
                status="failed",
                failure_reason=FailureReason.llm_unavailable,
                soap=None,
                raw_transcript="Doctor: Hello\nPatient: Fever.",
            )
            fake_orch = MagicMock()
            fake_orch.process_consultation = AsyncMock(return_value=failed_result)

            assert await process_one_pending_job(orchestrator_factory=lambda: fake_orch) is True

            poll = client.get("/api/v1/consultation/lease-sess-1", headers=headers)
            assert poll.status_code == 200
            data = poll.json()
            assert data["status"] == "failed"
            assert data["failure_reason"] == "llm_unavailable"
            assert data["soap"] is None
            assert "Error" not in poll.text
            assert "does not exist" not in poll.text
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_internal_tick_auth_rate_limit_and_execution(monkeypatch, postgres_db):
    """POST /internal/tick enforces secret auth, 503 when unset, and per-minute rate limit."""
    db_url, _pg = postgres_db
    _setup_client_env(monkeypatch, db_url)

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            assert client.post("/internal/tick").status_code == 401
            assert (
                client.post(
                    "/internal/tick", headers={"X-Internal-Secret": "wrong-secret"}
                ).status_code
                == 401
            )

            for _ in range(6):
                ok = client.post(
                    "/internal/tick", headers={"X-Internal-Secret": "super-secret-tick-token"}
                )
                assert ok.status_code == 200
                assert ok.json()["db_ready"] is True

            limited = client.post(
                "/internal/tick", headers={"X-Internal-Secret": "super-secret-tick-token"}
            )
            assert limited.status_code == 429
            assert "Retry-After" in limited.headers

            # Missing server secret -> 503
            monkeypatch.setenv("INTERNAL_TICK_SECRET", "")
            get_settings.cache_clear()
            unconf = client.post(
                "/internal/tick", headers={"X-Internal-Secret": "super-secret-tick-token"}
            )
            assert unconf.status_code == 503
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_e2e_queued_worker_poll_latency_p50_p95(monkeypatch, postgres_db):
    """Measure local E2E queue -> worker (fake LLM) -> poll latency across 10 consultations."""
    db_url, _pg = postgres_db
    _setup_client_env(monkeypatch, db_url)
    headers = await _make_user_headers("dr_e2e")

    def _build_fake_orch():
        orch = MagicMock()

        async def _fake_run(**kwargs):
            return ConsultationResult(
                session_id=kwargs["session_id"],
                patient_id=kwargs["patient_id"],
                status="succeeded",
                soap=SOAPNote(
                    subjective="Synthetic sore throat.",
                    objective="Afebrile.",
                    assessment="Pharyngitis.",
                    plan="Rest.",
                ),
                billing_codes=[BillingCode(code="J02.9", description="Acute pharyngitis")],
                confidence_score=85.0,
            )

        orch.process_consultation = AsyncMock(side_effect=_fake_run)
        return orch

    latencies_ms: list[float] = []
    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
    ):
        from app.main import create_app

        with TestClient(create_app()) as client:
            for idx in range(10):
                t0 = time.perf_counter()
                resp = client.post(
                    "/api/v1/consultation/finalize",
                    headers={**headers, "Idempotency-Key": f"e2e-idem-{idx}"},
                    json={
                        "session_id": f"e2e-sess-{idx}",
                        "patient_id": f"PAT-E2E-{idx}",
                        "transcript": "Doctor: Sore throat?\nPatient: Yes.",
                    },
                )
                assert resp.status_code == 202
                assert await process_one_pending_job(orchestrator_factory=_build_fake_orch) is True
                polled = client.get(resp.json()["status_url"], headers=headers)
                assert polled.status_code == 200
                assert polled.json()["status"] == "succeeded"
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    sorted_ms = sorted(latencies_ms)
    p50 = statistics.median(sorted_ms)
    p95 = sorted_ms[min(len(sorted_ms) - 1, int(0.95 * len(sorted_ms)))]
    print(f"E2E_10_RUNS_P50_MS={p50:.2f} E2E_10_RUNS_P95_MS={p95:.2f}")
    assert len(latencies_ms) == 10
    get_settings.cache_clear()
