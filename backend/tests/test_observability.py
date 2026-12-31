"""Tests for Phase 7 observability: JSON logs, PHI redaction, X-Request-ID, /ready, Sentry, /metrics."""

from __future__ import annotations

import json
import logging
from io import StringIO
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import DEFAULT_ORG_ID, get_settings
from app.core.logging import (
    ClinicalLogRedactionFilter,
    JsonLogFormatter,
    bind_log_context,
    reset_log_context,
)
from app.core.metrics import increment_counter, observe_duration_ms
from app.core.sentry import init_sentry, scrub_sentry_event
from app.middleware.auth import create_access_token


def _make_client(monkeypatch: pytest.MonkeyPatch, **env_overrides: str) -> TestClient:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", env_overrides.get("GROQ_API_KEY", "test-groq-key"))
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", env_overrides.get("DEEPGRAM_API_KEY", ""))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1000")
    monkeypatch.setenv("SENTRY_DSN", env_overrides.get("SENTRY_DSN", ""))
    get_settings.cache_clear()

    with (
        patch("app.services.transcriber.load_model"),
        patch("app.services.transcriber.is_model_loaded", return_value=True),
        patch("app.middleware.auth.bootstrap_admin_user", new_callable=AsyncMock),
        patch("app.models.database.check_db_connection", new_callable=AsyncMock, return_value=True),
    ):
        from app.main import create_app

        return TestClient(create_app())


def test_json_log_formatter_and_redaction_filter_scrub_fake_transcript():
    """JSON logs contain structured context fields and never leak transcripts, notes, or secrets."""
    fake_transcript = (
        "Doctor: Good morning, what brings you in?\n"
        "Patient: My crushing substernal chest pain started at 9876543210 after eating."
    )
    fake_soap = "Take aspirin 325 mg daily for chest pain"
    sample_api_val = "gsk_" + "test_masked_key_value_12345"
    sample_jwt_val = "eyJhbGciOi" + ".payloadPart.sigPart"

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    formatter = JsonLogFormatter(service_name="cura-api")
    handler.setFormatter(formatter)
    handler.addFilter(ClinicalLogRedactionFilter())

    tokens = bind_log_context(
        request_id="req-redact-001",
        route="/api/v1/consultation/finalize",
        status=500,
        duration_ms=42.5,
        user_id="dr_synth",
        org_id=DEFAULT_ORG_ID,
        session_id="sess-redact-1",
    )
    try:
        record = logging.LogRecord(
            name="test.cura.observability.redaction",
            level=logging.ERROR,
            pathname=__file__,
            lineno=75,
            msg=(f"Pipeline error transcript=%s auth=%s Authorization: Bearer {sample_jwt_val}"),
            args=(fake_transcript, sample_api_val),
            exc_info=None,
        )
        record.transcript = fake_transcript
        record.subjective = fake_soap
        record.patient_name = "Synthetic Patient Alpha"
        handler.handle(record)
    finally:
        reset_log_context(tokens)

    raw_line = stream.getvalue().strip()
    parsed = json.loads(raw_line)
    assert parsed["timestamp"]
    assert parsed["level"] == "ERROR"
    assert parsed["service"] == "cura-api"
    assert parsed["request_id"] == "req-redact-001"
    assert parsed["route"] == "/api/v1/consultation/finalize"
    assert parsed["status"] == 500
    assert parsed["duration_ms"] == 42.5
    assert parsed["user_id"] == "dr_synth"
    assert parsed["org_id"] == DEFAULT_ORG_ID
    assert parsed["session_id"] == "sess-redact-1"

    for leaked in (
        "crushing substernal chest pain",
        "9876543210",
        fake_soap,
        sample_api_val,
        sample_jwt_val,
        "Synthetic Patient Alpha",
    ):
        assert leaked not in raw_line


def test_request_id_header_and_failed_finalize_logs_no_clinical_text(monkeypatch):
    """Failed POST /finalize emits JSON log with X-Request-ID and zero transcript leakage."""
    fake_transcript = (
        "Doctor: Any symptoms?\n"
        "Patient: Severe throbbing occipital headache and photophobia for three days."
    )

    with (
        patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock) as mock_user,
        patch(
            "app.api.routes_consultation.enqueue_consultation_job",
            new_callable=AsyncMock,
            side_effect=RuntimeError(f"boom while reading {fake_transcript}"),
        ),
        _make_client(monkeypatch) as client,
    ):
        mock_user.return_value = {
            "username": "dr_obs",
            "role": "doctor",
            "org_id": DEFAULT_ORG_ID,
            "is_active": True,
        }
        token = create_access_token({"sub": "dr_obs", "role": "doctor", "org_id": DEFAULT_ORG_ID})

        # Capture structured JSON line directly from root stream handler
        root_stream = StringIO()
        for h in logging.getLogger().handlers:
            if isinstance(h, logging.StreamHandler) and not type(h).__module__.startswith(
                "_pytest"
            ):
                h.stream = root_stream

        resp = client.post(
            "/api/v1/consultation/finalize",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Request-ID": "req-fail-finalize-42",
            },
            json={
                "session_id": "sess-fail-42",
                "patient_id": "PAT-SYNTH-42",
                "transcript": fake_transcript,
            },
        )

    assert resp.status_code == 500
    assert resp.headers.get("X-Request-ID") == "req-fail-finalize-42"
    assert resp.json()["request_id"] == "req-fail-finalize-42"
    assert "throbbing occipital headache" not in resp.text

    log_lines = [line for line in root_stream.getvalue().splitlines() if line.strip()]
    json_records = []
    for line in log_lines:
        try:
            json_records.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    assert any(
        rec.get("request_id") == "req-fail-finalize-42"
        and rec.get("session_id") == "sess-fail-42"
        and rec.get("user_id") == "dr_obs"
        for rec in json_records
    )
    full_logs = root_stream.getvalue()
    assert "throbbing occipital headache" not in full_logs
    assert "Any symptoms" not in full_logs
    get_settings.cache_clear()


def test_health_is_dependency_free_and_ready_returns_503_when_db_down(monkeypatch):
    """/api/v1/health stays fast liveness while /api/v1/ready caches 30s and 503s when DB stops."""
    with (
        patch(
            "app.models.database.check_db_connection",
            new_callable=AsyncMock,
            side_effect=[True, False, True],
        ) as mock_db,
        _make_client(monkeypatch, DEEPGRAM_API_KEY="dg-fake-configured") as client,
    ):
        # Reset readiness cache cleanly after lifespan
        from app.main import reset_readiness_cache

        reset_readiness_cache()

        # Liveness never touches DB even if DB flips down
        with patch(
            "app.models.database.check_db_connection",
            new_callable=AsyncMock,
            side_effect=AssertionError("health must not call check_db_connection"),
        ):
            live = client.get("/api/v1/health")
            assert live.status_code == 200
            assert live.json()["status"] == "healthy"
            assert live.headers.get("X-Request-ID")

        # Readiness fails 503 immediately when DB check fails (second call in side_effect -> False)
        with patch(
            "app.main._check_deepgram_reachable",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_dg:
            r1 = client.get("/api/v1/ready")
            assert r1.status_code == 503
            assert r1.json()["status"] == "not_ready"
            assert r1.json()["checks"]["database"] is False
            assert r1.json()["cached"] is False

            # Second probe within 30s TTL hits cache (no extra DB or Deepgram call)
            r2 = client.get("/api/v1/ready")
            assert r2.status_code == 503
            assert r2.json()["cached"] is True
            assert mock_dg.await_count == 1
            assert mock_db.await_count == 2  # 1 during lifespan, 1 during first /ready

            # Expire TTL -> re-checks DB (now True) and Deepgram -> returns 200 ready
            from app.main import _readiness_cache

            _readiness_cache["expires_at"] = 0.0
            r3 = client.get("/api/v1/ready")
            assert r3.status_code == 200
            assert r3.json()["status"] == "ready"
            assert r3.json()["checks"]["database"] is True
            assert r3.json()["checks"]["deepgram"] == {"configured": True, "reachable": True}
    get_settings.cache_clear()


def test_sentry_init_and_before_send_strips_transcript_and_notes(monkeypatch):
    """Sentry initializes only with SENTRY_DSN, disables PII, samples 5%, and strips PHI."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("SENTRY_DSN", "")
    get_settings.cache_clear()

    with patch("sentry_sdk.init") as mock_init:
        assert init_sentry() is False
        mock_init.assert_not_called()

    monkeypatch.setenv("SENTRY_DSN", "https://public@example.ingest.sentry.io/1")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.05")
    get_settings.cache_clear()

    with patch("sentry_sdk.init") as mock_init:
        assert init_sentry() is True
        mock_init.assert_called_once()
        kwargs = mock_init.call_args.kwargs
        assert kwargs["send_default_pii"] is False
        assert kwargs["traces_sample_rate"] == 0.05
        assert kwargs["before_send"] is scrub_sentry_event

    fake_event = {
        "message": "Consultation failed: Doctor: fever 102F\nPatient: chills.",
        "request": {
            "url": "/api/v1/consultation/finalize",
            "headers": {"Authorization": "Bearer eyJhbGciOi.secret.sig"},
            "data": {
                "transcript": "Doctor: cough?\nPatient: yes for five days",
                "patient_name": "Invented Name",
                "soap": {
                    "subjective": "Five days cough",
                    "plan": "Acetaminophen 500 mg",
                },
            },
        },
        "exception": {
            "values": [
                {"type": "RuntimeError", "value": "Error processing transcript='coughing nightly'"}
            ]
        },
        "breadcrumbs": {
            "values": [{"message": "Doctor: When did chest pain start?"}],
        },
    }
    scrubbed = scrub_sentry_event(fake_event, {})
    serialized = json.dumps(scrubbed)
    for forbidden in (
        "yes for five days",
        "Five days cough",
        "Acetaminophen 500 mg",
        "Invented Name",
        "eyJhbGciOi.secret.sig",
        "coughing nightly",
        "chest pain",
    ):
        assert forbidden not in serialized
    get_settings.cache_clear()


def test_metrics_endpoint_requires_admin_role(monkeypatch):
    """GET /api/v1/metrics requires admin role and returns counters + stage timing stats."""
    with (
        patch("app.middleware.auth.get_user_by_username", new_callable=AsyncMock) as mock_user,
        _make_client(monkeypatch) as client,
    ):
        assert client.get("/api/v1/metrics").status_code == 401

        mock_user.return_value = {"username": "dr_doc", "role": "doctor", "is_active": True}
        doc_tok = create_access_token({"sub": "dr_doc", "role": "doctor"})
        assert (
            client.get(
                "/api/v1/metrics", headers={"Authorization": f"Bearer {doc_tok}"}
            ).status_code
            == 403
        )

        increment_counter("consultation_jobs_total", status="succeeded")
        observe_duration_ms("stage_scribe_ms", 420.0)
        observe_duration_ms("stage_scribe_ms", 680.0)

        mock_user.return_value = {"username": "admin", "role": "admin", "is_active": True}
        adm_tok = create_access_token({"sub": "admin", "role": "admin"})
        resp = client.get("/api/v1/metrics", headers={"Authorization": f"Bearer {adm_tok}"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["counters"]["consultation_jobs_total{status=succeeded}"] == 1
        assert data["timings_ms"]["stage_scribe_ms"]["count"] == 2
        assert data["timings_ms"]["stage_scribe_ms"]["p95_ms"] == 680.0
    get_settings.cache_clear()
