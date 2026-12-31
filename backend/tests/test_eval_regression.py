"""Regression gate comparing FakeProvider evaluation runs against committed baseline."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evals.run_eval import run_evaluation

BACKEND_DIR = Path(__file__).resolve().parents[1]
GOLD_PATH = BACKEND_DIR / "evals" / "gold" / "consultations.jsonl"
BASELINE_PATH = BACKEND_DIR / "evals" / "baseline.json"
LAST_RUN_PATH = BACKEND_DIR / "evals" / "last_run.json"


def assert_no_eval_regression(
    current: dict,
    baseline: dict,
    *,
    max_f1_drop: float = 0.02,
) -> None:
    """Fail if exact ICD-10 code_f1 regresses > 0.02 or any hallucination is detected."""
    curr_summary = current["summary"]
    base_summary = baseline["summary"]

    hallucinations = int(curr_summary["hallucination_count"])
    assert hallucinations == 0, f"Expected 0 hallucinations, found {hallucinations}"

    curr_f1 = float(curr_summary["code_f1"])
    base_f1 = float(base_summary["code_f1"])
    assert curr_f1 >= base_f1 - max_f1_drop, (
        f"ICD-10 code_f1 regressed from {base_f1:.4f} to {curr_f1:.4f} "
        f"(allowed drop <= {max_f1_drop:.4f})"
    )


@pytest.mark.asyncio
async def test_eval_matches_baseline_without_regression():
    """Runs offline 26-case evaluation against FakeProvider and checks against baseline.json."""
    assert BASELINE_PATH.exists(), "Committed backend/evals/baseline.json is missing"
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))

    current = await run_evaluation(GOLD_PATH, provider_name="fake")
    assert_no_eval_regression(current, baseline)
    assert (
        current["summary"]["drug_interaction_check"]["caught"]
        == (current["summary"]["drug_interaction_check"]["expected"])
    )

    if LAST_RUN_PATH.exists():
        last_run = json.loads(LAST_RUN_PATH.read_text(encoding="utf-8"))
        assert_no_eval_regression(last_run, baseline)


def test_regression_guard_catches_f1_drop_and_hallucinations():
    """Verifies the regression assertion fails on F1 drop > 0.02 or hallucinations > 0."""
    baseline = {
        "summary": {
            "code_f1": 0.90,
            "hallucination_count": 0,
        }
    }

    dropped_f1 = copy.deepcopy(baseline)
    dropped_f1["summary"]["code_f1"] = 0.87
    with pytest.raises(AssertionError, match="code_f1 regressed"):
        assert_no_eval_regression(dropped_f1, baseline)

    hallucinated = copy.deepcopy(baseline)
    hallucinated["summary"]["hallucination_count"] = 1
    with pytest.raises(AssertionError, match="hallucinations"):
        assert_no_eval_regression(hallucinated, baseline)
