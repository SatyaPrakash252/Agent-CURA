"""Unit and dataset-invariant tests for the Phase 5 evaluation harness."""

from __future__ import annotations

import json
from pathlib import Path

from app.services.safety import CuraSafety
from evals.run_eval import (
    compute_prf,
    compute_text_wer,
    detect_hallucinations,
    load_gold_cases,
    percentile,
    phrase_matches_section,
    strip_speaker_labels,
)

GOLD_PATH = Path(__file__).resolve().parents[1] / "evals" / "gold" / "consultations.jsonl"


def test_phrase_matches_section_and_one_word_edit_tolerance():
    """Supports exact match, 1-word edit tolerance, and rejects unrelated clinical text."""
    assert phrase_matches_section("sore throat", "Patient reports Sore Throat for 3 days.")
    assert phrase_matches_section(
        "return if fever persists",
        "Return if high fever persists beyond three days.",
    )
    assert not phrase_matches_section("tonsillitis", "Acute viral pharyngitis with fever.")
    assert not phrase_matches_section("chest pain", "Abdomen soft and non-tender.")


def test_detect_hallucinations_distinguishes_assertions_from_negations():
    """Flags unmentioned forbidden claims while ignoring explicit negations/questions."""
    hits = detect_hallucinations(
        ["antibiotic", "penicillin", "tonsillectomy"],
        {
            "subjective": "Patient asks whether antibiotics are needed.",
            "objective": "No exudates.",
            "assessment": "Viral pharyngitis.",
            "plan": "No antibiotics prescribed today; warm gargles only.",
        },
    )
    assert hits == []

    positive_hits = detect_hallucinations(
        ["antibiotic", "penicillin", "tonsillectomy"],
        {
            "subjective": "Sore throat.",
            "objective": "Red throat.",
            "assessment": "Pharyngitis.",
            "plan": "Start penicillin 500 mg and refer for tonsillectomy.",
        },
    )
    claims = {h["claim"] for h in positive_hits}
    assert claims == {"penicillin", "tonsillectomy"}


def test_prf_wer_and_percentile_helpers():
    """Verifies micro P/R/F1 math, jiwer WER computation, and percentiles."""
    assert compute_prf(3, 1, 1) == (0.75, 0.75, 0.75)
    assert compute_prf(0, 0, 0) == (1.0, 1.0, 1.0)
    assert compute_text_wer("sore throat for three days", "sore throat for three days") == 0.0
    assert compute_text_wer("sore throat today", "sore leg today") > 0.0
    assert strip_speaker_labels("Doctor: Hello.\nPatient: Hi.") == "Hello. Hi."
    assert percentile([10.0, 20.0, 30.0, 40.0], 50.0) == 20.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 95.0) == 40.0


def test_gold_dataset_meets_clinical_and_synthetic_invariants():
    """Enforces >=25 synthetic gold cases covering diversity, safety, language, and zero PII."""
    cases = load_gold_cases(GOLD_PATH)
    assert len(cases) >= 25

    safety = CuraSafety()
    body_systems = set()
    missing_obj = 0
    drug_interactions = 0
    hindi_hinglish = 0
    no_billing = 0

    for case in cases:
        assert case.get("synthetic") is True, f"{case['case_id']} must be marked synthetic=true"
        assert "No real patient" in str(case.get("note", ""))
        assert case.get("reference_transcript_text"), (
            f"{case['case_id']} missing reference_transcript_text"
        )

        redacted = safety.redact_pii(case["transcript"])
        for token in (
            "[PHONE_REDACTED]",
            "[EMAIL_REDACTED]",
            "[AADHAAR_REDACTED]",
            "[PAN_REDACTED]",
        ):
            assert token not in redacted, f"Unexpected {token} trigger in {case['case_id']}"

        body_systems.add(case.get("body_system"))
        if case.get("objective_present") is False:
            missing_obj += 1
        if case.get("expected_drug_interaction") is True:
            drug_interactions += 1
        if case.get("language") in {"hi", "hinglish"}:
            hindi_hinglish += 1
        if len(case.get("expected_icd10", [])) == 0:
            no_billing += 1

        # Verify corresponding FakeProvider fixture exists and parses cleanly
        fixture_path = GOLD_PATH.parents[1] / "fixtures" / f"{case['case_id']}.json"
        assert fixture_path.exists(), f"Missing FakeProvider fixture for {case['case_id']}"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        assert "scribe" in fixture and "auditor" in fixture and "billing" in fixture

    assert len(body_systems) >= 8
    assert missing_obj >= 5
    assert drug_interactions >= 3
    assert hindi_hinglish >= 2
    assert no_billing >= 2
