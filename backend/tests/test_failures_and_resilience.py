"""
Tests for Phase 4.1 & 4.2:
- Never writing error strings into clinical fields
- Typed error taxonomy & bounded FailureReason on Orchestrator
- Unified retry policy (retries 429/5xx/timeout; fails fast on 400/401/404)
- Timeout enforcement & circuit breaker (opens after 5 failures for 60s)
"""

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agents.auditor import AuditorAgent
from app.agents.billing import BillingAgent
from app.agents.orchestrator import Orchestrator
from app.agents.scribe import ScribeAgent
from app.config import get_settings
from app.core.errors import AppError, LLMTimeout, LLMUnavailable
from app.core.retry import CircuitBreaker, call_llm_with_resilience, with_retry
from app.models.schemas import ConsultationResult, FailureReason, SOAPNote

FORBIDDEN_ERROR_MARKERS = ("Error", "Traceback", "Error code", "does not exist")


def _iter_strings(obj: Any):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _iter_strings(v)


def assert_no_error_leakage(result: ConsultationResult) -> None:
    """Assert no clinical/output field of ConsultationResult contains error text."""
    payload = result.model_dump()
    for key in (
        "soap",
        "billing_codes",
        "intents",
        "safety_flags",
        "speaker_segments",
        "fhir_bundle",
    ):
        for text_val in _iter_strings(payload.get(key)):
            for marker in FORBIDDEN_ERROR_MARKERS:
                assert marker not in text_val, (
                    f"Clinical field '{key}' leaked marker '{marker}': {text_val!r}"
                )


def _set_test_env(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "2.0")
    get_settings.cache_clear()


class _FakeStatusError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


@pytest.mark.asyncio
async def test_scribe_raises_returns_failed_without_error_text(monkeypatch):
    """When Scribe raises, Orchestrator sets status='failed', failure_reason='llm_unavailable', and soap=None."""
    _set_test_env(monkeypatch)
    orch = Orchestrator()
    orch._scribe.generate_soap = AsyncMock(
        side_effect=RuntimeError(
            "Error code: 404 - The model `llama-3.3-70b-versatile` does not exist"
        )
    )

    result = await orch.process_consultation(
        transcript="Doctor: How are you?\nPatient: Sore throat for 2 days.",
        patient_id="PAT-FAIL-1",
        session_id="sess-fail-1",
        save_to_db=False,
    )

    assert result.status == "failed"
    assert result.failure_reason == FailureReason.llm_unavailable
    assert result.soap is None
    assert "Sore throat for 2 days." in result.raw_transcript
    assert_no_error_leakage(result)


@pytest.mark.asyncio
async def test_scribe_timeout_invalid_json_and_empty_transcript(monkeypatch):
    """Timeouts, malformed model JSON, and empty transcripts map to exact FailureReason values."""
    _set_test_env(monkeypatch)
    orch = Orchestrator()

    orch._scribe.generate_soap = AsyncMock(side_effect=TimeoutError("upstream timed out"))
    r_timeout = await orch.process_consultation(
        transcript="Doctor: Fever?\nPatient: Yes.",
        patient_id="PAT-TO",
        session_id="sess-to",
        save_to_db=False,
    )
    assert r_timeout.status == "failed"
    assert r_timeout.failure_reason == FailureReason.llm_timeout
    assert r_timeout.soap is None
    assert_no_error_leakage(r_timeout)

    orch._scribe.generate_soap = AsyncMock(
        side_effect=json.JSONDecodeError("Expecting value", "bad", 0)
    )
    r_bad_json = await orch.process_consultation(
        transcript="Doctor: Cough?\nPatient: Yes.",
        patient_id="PAT-JSON",
        session_id="sess-json",
        save_to_db=False,
    )
    assert r_bad_json.status == "failed"
    assert r_bad_json.failure_reason == FailureReason.invalid_model_output
    assert r_bad_json.soap is None
    assert_no_error_leakage(r_bad_json)

    r_empty = await orch.process_consultation(
        transcript="   ",
        patient_id="PAT-EMPTY",
        session_id="sess-empty",
        save_to_db=False,
    )
    assert r_empty.status == "failed"
    assert r_empty.failure_reason == FailureReason.transcription_empty
    assert r_empty.soap is None
    assert_no_error_leakage(r_empty)


@pytest.mark.asyncio
async def test_agents_never_write_errors_into_clinical_fields(monkeypatch):
    """Total agent failure returns typed error metadata and clean empty clinical structures."""
    _set_test_env(monkeypatch)

    scribe = ScribeAgent()
    scribe._chain = MagicMock()
    scribe._chain.ainvoke = AsyncMock(
        side_effect=_FakeStatusError("Error code: 404 - model does not exist", 404)
    )
    s_out = await scribe.generate_soap("Doctor: Headache?\nPatient: Yes.")
    assert s_out["soap"] is None
    assert isinstance(s_out["error"], LLMUnavailable)

    auditor = AuditorAgent()
    auditor._chain = MagicMock()
    auditor._chain.ainvoke = AsyncMock(
        side_effect=_FakeStatusError("Error code: 404 - Traceback model does not exist", 404)
    )
    a_out = await auditor.audit_soap(SOAPNote(subjective="Headache"), "Doctor: Headache?")
    assert a_out["safety_flags"] == []
    assert isinstance(a_out["error"], AppError)

    billing = BillingAgent()
    billing._chain = MagicMock()
    billing._chain.ainvoke = AsyncMock(
        side_effect=_FakeStatusError("Error code: 404 - does not exist", 404)
    )
    b_out = await billing.extract_billing(SOAPNote(assessment="Pharyngitis", plan="Rest"))
    assert b_out["billing_codes"] == []
    assert b_out["intents"] == []
    assert isinstance(b_out["error"], AppError)

    # Full orchestrator with Scribe succeeding and Auditor/Billing failing
    orch = Orchestrator()
    orch._scribe = scribe
    orch._scribe.generate_soap = AsyncMock(
        return_value={
            "soap": SOAPNote(
                subjective="Headache for 2 days.",
                objective="Afebrile.",
                assessment="Tension headache.",
                plan="Hydration and rest.",
            ),
            "detected_language": "English",
            "error": None,
        }
    )
    orch._auditor = auditor
    orch._billing = billing

    result = await orch.process_consultation(
        transcript="Doctor: Headache?\nPatient: Two days.",
        patient_id="PAT-PARTIAL",
        session_id="sess-partial",
        save_to_db=False,
    )
    assert result.status == "succeeded"
    assert result.soap is not None
    assert_no_error_leakage(result)


@pytest.mark.asyncio
async def test_retry_policy_retries_429_5xx_timeout_and_skips_400_401_404(monkeypatch):
    """Transient 429/5xx/timeouts retry cleanly; 400/401/404 fail immediately in 1 attempt."""
    _set_test_env(monkeypatch)
    monkeypatch.setattr("app.core.retry.asyncio.sleep", AsyncMock())

    from app.core.errors import classify_llm_error

    # Retries 429 and 503 then succeeds on attempt 3
    calls = 0

    async def flaky_ok():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise _FakeStatusError("429 rate_limit", 429)
        if calls == 2:
            raise _FakeStatusError("503 service unavailable", 503)
        return {"ok": True}

    res = await with_retry(
        flaky_ok,
        attempts=3,
        base_delay=0.01,
        jitter=0.0,
        classifier=classify_llm_error,
    )
    assert res == {"ok": True}
    assert calls == 3

    # Non-retryable 400/401/404 fails on attempt 1 without sleeping or retrying
    for status_code in (400, 401, 404):
        attempts_seen = 0

        async def bad_client_req(code=status_code):
            nonlocal attempts_seen
            attempts_seen += 1
            raise _FakeStatusError(f"Error code: {code}", code)

        with pytest.raises(LLMUnavailable) as exc_info:
            await with_retry(
                bad_client_req,
                attempts=3,
                base_delay=0.01,
                jitter=0.0,
                classifier=classify_llm_error,
            )
        assert exc_info.value.retryable is False
        assert attempts_seen == 1

    # Hung call hits per-request timeout and maps to LLMTimeout (retried up to attempts)
    timeout_calls = 0

    async def hang_forever():
        nonlocal timeout_calls
        timeout_calls += 1
        await asyncio.Event().wait()

    with pytest.raises(LLMTimeout):
        await with_retry(
            hang_forever,
            attempts=2,
            base_delay=0.01,
            jitter=0.0,
            timeout_seconds=0.05,
            classifier=classify_llm_error,
        )
    assert timeout_calls == 2


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_5_failures_and_closes_after_cooldown(monkeypatch):
    """After 5 consecutive LLM failures, breaker stays open for 60s and recovers on success."""
    _set_test_env(monkeypatch)
    now = [100.0]
    breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60.0, clock=lambda: now[0])

    async def fail_404():
        raise _FakeStatusError("Error code: 404 - model does not exist", 404)

    for _ in range(5):
        with pytest.raises(LLMUnavailable):
            await call_llm_with_resilience(fail_404, attempts=1, breaker=breaker)

    assert breaker.state == "open"
    assert breaker.consecutive_failures == 5

    # 6th call fails fast without even invoking downstream provider
    invoked = False

    async def should_not_run():
        nonlocal invoked
        invoked = True
        return {"ok": True}

    now[0] += 59.0
    with pytest.raises(LLMUnavailable, match="circuit breaker is open"):
        await call_llm_with_resilience(should_not_run, attempts=1, breaker=breaker)
    assert invoked is False

    # Past 60s cooldown, half-open probe succeeds and closes circuit
    now[0] += 2.0
    assert breaker.state == "half_open"
    probe_result = await call_llm_with_resilience(should_not_run, attempts=1, breaker=breaker)
    assert invoked is True
    assert probe_result == {"ok": True}
    assert breaker.state == "closed"
    assert breaker.consecutive_failures == 0
