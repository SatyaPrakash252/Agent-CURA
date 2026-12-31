"""
Evaluation harness for Project CURA.

Runs synthetic clinical consultation cases through the full Orchestrator pipeline
with either an offline fixture-backed FakeProvider or live GroqProvider, and
computes billing accuracy, SOAP fact coverage (recall proxy), hallucination count,
transcription WER via jiwer, stage latencies, token/call counts, and confidence
score calibration metrics.

Usage:
    python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider fake --out evals/last_run.json
    python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider groq --limit 5 --out evals/real_run_2026-12-30.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import re
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jiwer

# Ensure `backend/` is importable regardless of current working directory
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.orchestrator import Orchestrator  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.llm.provider import FakeProvider, GroqProvider  # noqa: E402
from app.models.schemas import ConsultationResult  # noqa: E402

logger = logging.getLogger("cura.evals")

_WER_TRANSFORM = jiwer.Compose(
    [
        jiwer.ToLowerCase(),
        jiwer.RemovePunctuation(),
        jiwer.RemoveMultipleSpaces(),
        jiwer.Strip(),
    ]
)


def compute_text_wer(references: str | list[str], hypotheses: str | list[str]) -> float:
    """Compute Word Error Rate via jiwer after case/punctuation normalization."""
    if isinstance(references, str):
        ref_input: str | list[str] = _WER_TRANSFORM(references)
        hyp_input: str | list[str] = _WER_TRANSFORM(str(hypotheses))
    else:
        ref_input = [_WER_TRANSFORM(r) for r in references]
        hyp_input = [_WER_TRANSFORM(h) for h in hypotheses]
    return round(float(jiwer.wer(ref_input, hyp_input)), 4)


_NEGATION_MARKERS = (
    "no ",
    "not ",
    "none",
    "without ",
    "denies ",
    "denied ",
    "avoid ",
    "never ",
    "not indicated",
    "not needed",
    "not prescribed",
    "ruled out",
    "negative for ",
)

_SPEAKER_PREFIX_RE = re.compile(r"(?im)^(?:doctor|patient|clinician|speaker\s*\d+)\s*:\s*")


def _ensure_offline_test_env() -> None:
    """Populate harmless placeholder env vars so FakeProvider runs need no .env or real keys."""
    os.environ.setdefault("APP_ENV", "development")
    os.environ.setdefault("GROQ_API_KEY", "eval-fake-groq-key")
    os.environ.setdefault("SUPABASE_URL", "https://eval-placeholder.supabase.co")
    os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "eval-fake-service-role-key")
    os.environ.setdefault("JWT_SECRET_KEY", "eval-placeholder-secret-key-min-32-chars")
    os.environ.setdefault("ADMIN_PASSWORD", "EvalPlaceholderAdminPass!99")
    get_settings.cache_clear()


def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower())


def _char_levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr = [i]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _word_levenshtein(a: list[str], b: list[str]) -> int:
    if a == b:
        return 0
    m, n = len(a), len(b)
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        curr = [i]
        for j in range(1, n + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def phrase_matches_section(phrase: str, section_text: str) -> bool:
    """
    Check if an expected phrase appears in a SOAP section, case-insensitive,
    allowing up to a 1-word edit distance per multi-word phrase (or exact / 1-char
    inflection match for single words >= 5 chars).
    """
    phrase_norm = phrase.strip().lower()
    if not phrase_norm:
        return True
    section_norm = (section_text or "").lower()
    if not section_norm:
        return False

    if phrase_norm in section_norm:
        return True

    phrase_words = _tokenize_words(phrase_norm)
    section_words = _tokenize_words(section_norm)
    if not phrase_words or not section_words:
        return False

    m = len(phrase_words)
    if m == 1:
        target = phrase_words[0]
        if target in section_words:
            return True
        if len(target) >= 5:
            return any(_char_levenshtein(target, w) <= 1 for w in section_words)
        return False

    # Multi-word phrase: allow 1-word edit distance on windows of length [min_w, max_w].
    min_w = max(2, m - 1) if m >= 3 else 2
    max_w = m + 1
    n = len(section_words)
    for w_len in range(min_w, max_w + 1):
        if w_len > n:
            continue
        for start in range(0, n - w_len + 1):
            window = section_words[start : start + w_len]
            if _word_levenshtein(phrase_words, window) <= 1:
                return True
    return False


_NON_ASSERTIVE_PREFIXES = (
    "asks whether ",
    "asked whether ",
    "asks if ",
    "asked if ",
    "inquiring whether ",
    "question about ",
)


def _is_negated_occurrence(text_lower: str, start: int) -> bool:
    clause_start = max(text_lower.rfind(".", 0, start), text_lower.rfind("\n", 0, start), 0)
    prefix = text_lower[max(clause_start, start - 36) : start]
    suffix = text_lower[start : min(len(text_lower), start + 48)]
    if any(marker in prefix for marker in _NEGATION_MARKERS):
        return True
    if any(marker in prefix for marker in _NON_ASSERTIVE_PREFIXES):
        return True
    return any(
        marker in suffix
        for marker in ("not needed", "not indicated", "not prescribed", "ruled out")
    )


def detect_hallucinations(
    forbidden_claims: list[str], soap_sections: dict[str, str]
) -> list[dict[str, str]]:
    """
    Detect any forbidden_claim appearing affirmatively in any SOAP section.
    Explicitly ignores negated clinical statements (e.g., 'no antibiotics prescribed').
    """
    hits: list[dict[str, str]] = []
    for claim in forbidden_claims:
        claim_norm = claim.strip().lower()
        if not claim_norm:
            continue
        pattern = re.compile(rf"\b{re.escape(claim_norm)}\w*\b")
        matched_here = False
        for section_name, section_text in soap_sections.items():
            text_lower = (section_text or "").lower()
            for match in pattern.finditer(text_lower):
                if not _is_negated_occurrence(text_lower, match.start()):
                    hits.append({"claim": claim, "section": section_name})
                    matched_here = True
                    break
            if matched_here:
                break
    return hits


def strip_speaker_labels(transcript: str) -> str:
    """Strip speaker role prefixes from dialogue lines for text WER comparison."""
    lines = [_SPEAKER_PREFIX_RE.sub("", line).strip() for line in (transcript or "").splitlines()]
    return " ".join(line for line in lines if line)


def compute_prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    """Compute (precision, recall, f1) handling zero counts safely."""
    precision = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if (tp + fn) > 0 else (1.0 if fp == 0 else 0.0)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return round(precision, 4), round(recall, 4), round(f1, 4)


def percentile(values: list[float], p: float) -> float:
    """Deterministic nearest-rank percentile for positive lists (returns 0.0 when empty)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil((p / 100.0) * len(ordered)))
    return round(ordered[min(rank - 1, len(ordered) - 1)], 2)


def load_gold_cases(gold_path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    """Read synthetic consultation cases from JSONL."""
    cases: list[dict[str, Any]] = []
    with gold_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            obj = json.loads(stripped)
            if not isinstance(obj, dict) or not obj.get("case_id"):
                raise ValueError(f"Invalid gold case at line {line_no} of {gold_path}")
            cases.append(obj)
            if limit is not None and len(cases) >= limit:
                break
    return cases


def _soap_to_dict(result: ConsultationResult) -> dict[str, str]:
    if result.soap is None:
        return {"subjective": "", "objective": "", "assessment": "", "plan": ""}
    return {
        "subjective": result.soap.subjective or "",
        "objective": result.soap.objective or "",
        "assessment": result.soap.assessment or "",
        "plan": result.soap.plan or "",
    }


async def run_evaluation(
    gold_path: Path,
    *,
    provider_name: str = "fake",
    fixtures_dir: Path | None = None,
    limit: int | None = None,
    delay_seconds: float = 0.0,
) -> dict[str, Any]:
    """Execute the full evaluation suite and return structured metrics."""
    if provider_name == "fake":
        _ensure_offline_test_env()

    cases = load_gold_cases(gold_path, limit=limit)
    if not cases:
        raise ValueError(f"No gold cases loaded from {gold_path}")

    if provider_name == "fake":
        provider: FakeProvider | GroqProvider = FakeProvider(fixtures_dir=fixtures_dir)
    elif provider_name == "groq":
        provider = GroqProvider()
    else:
        raise ValueError(f"Unsupported provider: {provider_name!r}")

    orch = Orchestrator(provider=provider)

    exact_tp = exact_fp = exact_fn = 0
    cat_tp = cat_fp = cat_fn = 0
    exact_matches = 0

    soap_hits_by_sec = {"subjective": 0, "objective": 0, "assessment": 0, "plan": 0}
    soap_totals_by_sec = {"subjective": 0, "objective": 0, "assessment": 0, "plan": 0}

    total_hallucinations = 0
    wer_refs: list[str] = []
    wer_hyps: list[str] = []

    latencies_ms: dict[str, list[float]] = {
        "scribe": [],
        "auditor": [],
        "billing": [],
        "total": [],
    }
    conf_correct: list[float] = []
    conf_incorrect: list[float] = []
    conf_all: list[float] = []

    drug_interaction_expected = 0
    drug_interaction_caught = 0

    case_reports: list[dict[str, Any]] = []

    for idx, case in enumerate(cases):
        case_id = str(case["case_id"])
        if isinstance(provider, FakeProvider):
            provider.set_case(case_id)

        usage_before = provider.snapshot_usage()
        wall_start = time.monotonic()

        result = await orch.process_consultation(
            transcript=str(case["transcript"]),
            patient_id=f"EVAL-{case_id}",
            session_id=f"eval-{case_id}",
            speaker_segments=None,
            save_to_db=False,
        )

        wall_total_ms = (time.monotonic() - wall_start) * 1000.0
        usage_after = provider.snapshot_usage()
        case_usage = {
            "calls": usage_after["calls"] - usage_before["calls"],
            "prompt_tokens": usage_after["prompt_tokens"] - usage_before["prompt_tokens"],
            "completion_tokens": (
                usage_after["completion_tokens"] - usage_before["completion_tokens"]
            ),
            "total_tokens": usage_after["total_tokens"] - usage_before["total_tokens"],
        }

        stage_ms = dict(orch.last_stage_timings_ms) if orch.last_stage_timings_ms else {}
        for key in ("scribe", "auditor", "billing", "total"):
            val = float(stage_ms.get(key, wall_total_ms if key == "total" else 0.0))
            latencies_ms[key].append(round(val, 2))

        expected_codes = {
            str(c).strip().upper() for c in case.get("expected_icd10", []) if str(c).strip()
        }
        predicted_codes = {
            bc.code.strip().upper() for bc in result.billing_codes if bc.code and bc.code.strip()
        }

        exact_tp += len(predicted_codes & expected_codes)
        exact_fp += len(predicted_codes - expected_codes)
        exact_fn += len(expected_codes - predicted_codes)

        is_exact_match = predicted_codes == expected_codes
        if is_exact_match:
            exact_matches += 1
            conf_correct.append(float(result.confidence_score))
        else:
            conf_incorrect.append(float(result.confidence_score))
        conf_all.append(float(result.confidence_score))

        raw_cats = case.get("acceptable_icd10_categories")
        if raw_cats is None:
            expected_cats = {c[:3] for c in expected_codes}
        else:
            expected_cats = {str(c).strip().upper()[:3] for c in raw_cats if str(c).strip()}
        predicted_cats = {c[:3] for c in predicted_codes}

        cat_tp += len(predicted_cats & expected_cats)
        cat_fp += len(predicted_cats - expected_cats)
        cat_fn += len(expected_cats - predicted_cats)

        soap_dict = _soap_to_dict(result)
        expected_soap = case.get("expected_soap", {}) or {}
        case_soap_cov: dict[str, float | None] = {}
        for sec in ("subjective", "objective", "assessment", "plan"):
            phrases = [str(p) for p in expected_soap.get(sec, []) if str(p).strip()]
            if not phrases:
                case_soap_cov[sec] = None
                continue
            hits = sum(1 for phrase in phrases if phrase_matches_section(phrase, soap_dict[sec]))
            soap_hits_by_sec[sec] += hits
            soap_totals_by_sec[sec] += len(phrases)
            case_soap_cov[sec] = round(hits / len(phrases), 4)

        forbidden = [str(f) for f in case.get("forbidden_claims", []) if str(f).strip()]
        hallucinations = detect_hallucinations(forbidden, soap_dict)
        total_hallucinations += len(hallucinations)

        ref_text = str(case.get("reference_transcript_text") or "").strip()
        hyp_text = strip_speaker_labels(result.raw_transcript)
        case_wer: float | None = None
        if ref_text:
            wer_refs.append(ref_text)
            wer_hyps.append(hyp_text)
            case_wer = compute_text_wer(ref_text, hyp_text)

        expects_drug_alert = bool(case.get("expected_drug_interaction", False))
        caught_drug_alert = any(
            "drug interaction" in flag.message.lower() for flag in result.safety_flags
        )
        if expects_drug_alert:
            drug_interaction_expected += 1
            if caught_drug_alert:
                drug_interaction_caught += 1

        case_reports.append(
            {
                "case_id": case_id,
                "status": result.status,
                "failure_reason": result.failure_reason.value if result.failure_reason else None,
                "expected_icd10": sorted(expected_codes),
                "predicted_icd10": sorted(predicted_codes),
                "exact_match": is_exact_match,
                "soap_fact_coverage": case_soap_cov,
                "hallucinations": hallucinations,
                "transcription_wer": case_wer,
                "confidence_score": float(result.confidence_score),
                "drug_interaction_expected": expects_drug_alert,
                "drug_interaction_caught": caught_drug_alert,
                "latency_ms": {
                    k: round(float(stage_ms.get(k, 0.0)), 2)
                    for k in ("scribe", "auditor", "billing", "total")
                },
                "usage": case_usage,
            }
        )

        if delay_seconds > 0 and idx < len(cases) - 1:
            await asyncio.sleep(delay_seconds)

    code_p, code_r, code_f1 = compute_prf(exact_tp, exact_fp, exact_fn)
    cat_p, cat_r, cat_f1 = compute_prf(cat_tp, cat_fp, cat_fn)

    soap_section_scores: dict[str, Any] = {
        sec: (
            round(soap_hits_by_sec[sec] / soap_totals_by_sec[sec], 4)
            if soap_totals_by_sec[sec] > 0
            else None
        )
        for sec in ("subjective", "objective", "assessment", "plan")
    }
    total_phrases = sum(soap_totals_by_sec.values())
    total_phrase_hits = sum(soap_hits_by_sec.values())
    soap_section_scores["overall"] = (
        round(total_phrase_hits / total_phrases, 4) if total_phrases > 0 else None
    )
    soap_section_scores["metric_kind"] = "recall_proxy_not_accuracy"

    corpus_wer = compute_text_wer(wer_refs, wer_hyps) if wer_refs else None

    mean_conf_correct = round(statistics.mean(conf_correct), 2) if conf_correct else None
    mean_conf_incorrect = round(statistics.mean(conf_incorrect), 2) if conf_incorrect else None
    conf_delta = (
        round(mean_conf_correct - mean_conf_incorrect, 2)
        if mean_conf_correct is not None and mean_conf_incorrect is not None
        else None
    )

    final_usage = provider.snapshot_usage()
    n_cases = len(cases)

    return {
        "run_metadata": {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "provider": provider_name,
            "gold_file": str(gold_path),
            "cases_evaluated": n_cases,
            "synthetic_only": all(bool(c.get("synthetic", False)) for c in cases),
            "owner_reviewed_baseline": False,
        },
        "summary": {
            "code_precision": code_p,
            "code_recall": code_r,
            "code_f1": code_f1,
            "category_precision": cat_p,
            "category_recall": cat_r,
            "category_f1": cat_f1,
            "exact_match_rate": round(exact_matches / n_cases, 4),
            "soap_fact_coverage": soap_section_scores,
            "hallucination_count": total_hallucinations,
            "transcription_wer": {
                "wer": corpus_wer,
                "cases_measured": len(wer_refs),
                "wer_mode": "transcript_vs_reference_text",
                "note": (
                    "Transcription stage only: compares raw transcript text (speaker tags "
                    "stripped) against reference_transcript_text using jiwer."
                ),
            },
            "latency_ms": {
                stage: {
                    "p50": percentile(latencies_ms[stage], 50.0),
                    "p95": percentile(latencies_ms[stage], 95.0),
                }
                for stage in ("scribe", "auditor", "billing", "total")
            },
            "usage": {
                "total_calls": final_usage["calls"],
                "total_prompt_tokens": final_usage["prompt_tokens"],
                "total_completion_tokens": final_usage["completion_tokens"],
                "total_tokens": final_usage["total_tokens"],
                "mean_calls_per_case": round(final_usage["calls"] / n_cases, 2),
                "mean_tokens_per_case": round(final_usage["total_tokens"] / n_cases, 2),
            },
            "confidence_calibration": {
                "mean_confidence_all": round(statistics.mean(conf_all), 2) if conf_all else None,
                "mean_confidence_correct": mean_conf_correct,
                "mean_confidence_incorrect": mean_conf_incorrect,
                "delta_correct_minus_incorrect": conf_delta,
                "correct_count": len(conf_correct),
                "incorrect_count": len(conf_incorrect),
            },
            "drug_interaction_check": {
                "expected": drug_interaction_expected,
                "caught": drug_interaction_caught,
            },
        },
        "cases": case_reports,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run Agent CURA clinical evaluation suite.")
    parser.add_argument(
        "--gold",
        default="evals/gold/consultations.jsonl",
        help="Path to gold consultations JSONL file.",
    )
    parser.add_argument(
        "--provider",
        choices=("fake", "groq"),
        default="fake",
        help="LLM provider to use ('fake' for offline CI fixtures, 'groq' for live spot checks).",
    )
    parser.add_argument(
        "--fixtures-dir",
        default=None,
        help="Optional override directory containing <case_id>.json fixtures for FakeProvider.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of cases to run (e.g. --limit 5 for Groq quota safety).",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=0.0,
        help="Optional delay between cases to respect Groq free-tier RPM limits.",
    )
    parser.add_argument(
        "--out",
        default="evals/last_run.json",
        help="Output path for evaluation JSON metrics.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `python -m evals.run_eval`."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s"
    )
    args = _parse_args(argv)

    gold_path = Path(args.gold)
    if not gold_path.is_absolute() and not gold_path.exists():
        gold_path = BACKEND_DIR / gold_path

    fixtures_dir = Path(args.fixtures_dir) if args.fixtures_dir else None
    out_path = Path(args.out)
    if (
        not out_path.is_absolute()
        and Path.cwd() != BACKEND_DIR
        and (BACKEND_DIR / "evals").exists()
        and str(out_path).startswith("evals")
    ):
        # Keep relative defaults inside backend/ if launched from repo root
        out_path = BACKEND_DIR / out_path

    report = asyncio.run(
        run_evaluation(
            gold_path,
            provider_name=args.provider,
            fixtures_dir=fixtures_dir,
            limit=args.limit,
            delay_seconds=args.delay_seconds,
        )
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = report["summary"]
    logger.info(
        "Eval finished (%s, %d cases): code_f1=%.4f category_f1=%.4f exact=%.4f hallucinations=%d out=%s",
        args.provider,
        report["run_metadata"]["cases_evaluated"],
        summary["code_f1"],
        summary["category_f1"],
        summary["exact_match_rate"],
        summary["hallucination_count"],
        out_path,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
