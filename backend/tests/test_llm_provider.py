"""Unit tests for swappable LLMProvider, GroqProvider, FakeProvider, and Orchestrator DI."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents.orchestrator import Orchestrator, create_orchestrator
from app.core.errors import LLMInvalidOutput
from app.llm.provider import FakeProvider, GroqProvider, LLMProvider, get_llm_provider


def _set_min_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("SUPABASE_URL", "https://test.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-that-is-32-chars-min")
    monkeypatch.setenv("ADMIN_PASSWORD", "StrongTestAdminPassword!99")


@pytest.mark.asyncio
async def test_fake_provider_routes_roles_and_tracks_usage(tmp_path):
    """FakeProvider routes system prompts to fixture roles and tracks usage counts cleanly."""
    fixture_data = {
        "case_id": "unit-case-01",
        "synthetic": True,
        "scribe": {
            "detected_language": "English",
            "subjective": "Sore throat for two days.",
            "objective": "No exudates.",
            "assessment": "Acute pharyngitis.",
            "plan": "Warm salt water gargles and fluids.",
        },
        "auditor": {
            "safety_flags": [],
            "confidence_score": 88,
            "corrections": {},
        },
        "billing": {
            "billing_codes": [
                {"code": "J02.9", "description": "Acute pharyngitis", "code_type": "ICD-10-CM"}
            ],
            "intents": [
                {"type": "FOLLOWUP", "item": "Follow up if worsening", "urgency": "routine"}
            ],
        },
        "usage": {
            "scribe": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
            "auditor": {"prompt_tokens": 140, "completion_tokens": 40, "total_tokens": 180},
            "billing": {"prompt_tokens": 90, "completion_tokens": 50, "total_tokens": 140},
        },
    }
    (tmp_path / "unit-case-01.json").write_text(json.dumps(fixture_data), encoding="utf-8")

    provider = get_llm_provider("fake", case_id="unit-case-01", fixtures_dir=tmp_path)
    assert isinstance(provider, LLMProvider)
    assert isinstance(provider, FakeProvider)

    out_scribe = await provider.complete_json(
        "You are a professional medical scribe AI.",
        "Transcript...",
        model="fake-model",
        max_tokens=512,
    )
    out_scribe["subjective"] = "MUTATED"
    out_scribe_again = await provider.complete_json(
        "You are a professional medical scribe AI.",
        "Transcript...",
        model="fake-model",
        max_tokens=512,
    )
    assert out_scribe_again["subjective"] == "Sore throat for two days."

    snap = provider.snapshot_usage()
    assert snap["calls"] == 2
    assert snap["prompt_tokens"] == 240
    assert snap["completion_tokens"] == 160
    assert snap["total_tokens"] == 400


@pytest.mark.asyncio
async def test_fake_provider_errors_cleanly(tmp_path):
    """FakeProvider fails cleanly when case_id is missing or fixture file does not exist."""
    provider = FakeProvider(fixtures_dir=tmp_path)
    with pytest.raises(LLMInvalidOutput):
        await provider.complete_json("medical scribe ai", "hi", model="m", max_tokens=100)

    provider.set_case("does-not-exist")
    with pytest.raises(FileNotFoundError):
        await provider.complete_json("medical scribe ai", "hi", model="m", max_tokens=100)

    with pytest.raises(ValueError):
        get_llm_provider("unknown-provider")


@pytest.mark.asyncio
async def test_groq_provider_records_token_usage(monkeypatch):
    """GroqProvider parses JSON and aggregates usage metadata cleanly."""
    _set_min_env(monkeypatch)
    provider = GroqProvider(api_key="dummy-key")
    assert isinstance(provider, LLMProvider)

    fake_msg = SimpleNamespace(
        content='{"subjective": "cough", "objective": "clear", "assessment": "uri", "plan": "rest"}',
        usage_metadata={"input_tokens": 50, "output_tokens": 25, "total_tokens": 75},
        response_metadata={},
    )
    fake_llm = SimpleNamespace(ainvoke=AsyncMock(return_value=fake_msg))
    provider._llm_cache[("test-model", 256)] = fake_llm

    result = await provider.complete_json(
        "You are a professional medical scribe AI.",
        "Doctor: cough?",
        model="test-model",
        max_tokens=256,
    )
    assert result["assessment"] == "uri"
    assert provider.snapshot_usage() == {
        "calls": 1,
        "prompt_tokens": 50,
        "completion_tokens": 25,
        "total_tokens": 75,
    }


@pytest.mark.asyncio
async def test_orchestrator_with_fake_provider_and_drug_safety(monkeypatch, tmp_path):
    """Orchestrator executes offline via FakeProvider and catches drug_safety interactions."""
    _set_min_env(monkeypatch)
    fixture_data = {
        "case_id": "drug-int-test",
        "synthetic": True,
        "scribe": {
            "detected_language": "English",
            "subjective": "Patient currently takes warfarin daily for atrial fibrillation and reports knee pain.",
            "objective": "BP 124/78 mmHg. Right knee tender without effusion.",
            "assessment": "Osteoarthritis of knee; chronic atrial fibrillation.",
            "plan": "Start ibuprofen 400 mg three times daily for knee pain; continue warfarin 5 mg daily.",
        },
        "auditor": {
            "safety_flags": [
                {
                    "level": "INFO",
                    "message": "Assess bleeding history carefully.",
                    "requires_review": False,
                }
            ],
            "confidence_score": 82,
            "corrections": {},
        },
        "billing": {
            "billing_codes": [
                {
                    "code": "M17.9",
                    "description": "Osteoarthritis of knee",
                    "code_type": "ICD-10-CM",
                },
                {"code": "I48.91", "description": "Atrial fibrillation", "code_type": "ICD-10-CM"},
            ],
            "intents": [
                {"type": "MEDICINE", "item": "Ibuprofen 400 mg TID", "urgency": "routine"},
                {"type": "MEDICINE", "item": "Warfarin 5 mg daily", "urgency": "routine"},
            ],
        },
    }
    (tmp_path / "drug-int-test.json").write_text(json.dumps(fixture_data), encoding="utf-8")

    provider = FakeProvider(case_id="drug-int-test", fixtures_dir=tmp_path)
    orch = create_orchestrator(provider=provider)
    assert isinstance(orch, Orchestrator)

    result = await orch.process_consultation(
        transcript="Doctor: How is your knee?\nPatient: Hurts.\nDoctor: Let's prescribe ibuprofen alongside your warfarin.",
        patient_id="SYNTH-TEST-01",
        session_id="sess-fake-01",
        save_to_db=False,
    )
    assert result.status == "succeeded"
    assert provider.call_count == 3
    assert [c.code for c in result.billing_codes] == ["M17.9", "I48.91"]
    assert any(
        "Drug interaction:" in f.message and "warfarin" in f.message.lower()
        for f in result.safety_flags
    )
    assert set(orch.last_stage_timings_ms) == {"scribe", "auditor", "billing", "total"}
