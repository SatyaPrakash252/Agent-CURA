# Agent CURA Evaluation Harness

This directory documents the synthetic clinical documentation evaluation suite (`backend/evals/`).

> **Important disclaimer:** All 26 consultations in [`backend/evals/gold/consultations.jsonl`](../backend/evals/gold/consultations.jsonl) are **synthetic** vignettes written solely for automated engineering evaluation. They contain **no real patient data (no PHI)**. The `owner_reviewed_baseline` flag stays `false` until the repository owner manually reviews every gold case and fixture.

## 1. Two Modes: Offline Regression (`fake`) vs Live Spot Check (`groq`)

- **CI / Offline Regression (`--provider fake`):** Uses `FakeProvider` ([`backend/app/llm/provider.py`](../backend/app/llm/provider.py)) backed by canned JSON responses in `backend/evals/fixtures/<case_id>.json`. Runs all 26 cases through the full `Orchestrator` pipeline (`ScribeAgent -> AuditorAgent -> BillingAgent -> CuraSafety -> FHIR`) in seconds with zero network calls and zero Groq quota usage.
  - **What this proves:** Deterministic pipeline wiring, schema parsing, `icd10_lookup` normalization, `drug_safety` interaction catching, regression detection, and metric computation.
  - **What this does NOT prove:** Live LLM reasoning quality. Because fixture outputs are static, `--provider fake` verifies the harness and post-processing rather than upstream model weights.
- **Live Spot Check (`--provider groq --limit 5`):** Uses `GroqProvider` against live Groq Cloud models configured in `Settings`. Because Groq's free tier is capped at `10 RPM` / `100 RPD`, limit live checks to small batches (e.g. `5` cases = `15` LLM calls, spaced cleanly via `--delay-seconds`).
  - See [`backend/evals/real_run_2026-12-30.json`](../backend/evals/real_run_2026-12-30.json) for a measured 5-case live spot check.

## 2. What Each Metric Means (and What It Does Not Mean)

| Metric | How it is computed | What it means | What it does NOT mean |
| --- | --- | --- | --- |
| `code_precision`, `code_recall`, `code_f1` | Micro-averaged TP/FP/FN across exact uppercase ICD-10-CM code strings predicted vs `expected_icd10`. Empty expected == empty predicted yields exact match. | Exact billing code agreement against our synthetic target set. | Not clinical coding validity against the full ~70,000-code ICD-10-CM standard; `BillingAgent` only validates locally against the 100-code subset in `icd10_lookup.py`. |
| `category_f1` | Micro-averaged P/R/F1 using the first 3 characters of each code (`acceptable_icd10_categories`). | Captures whether the model identified the right disease category even when an 8B/20B model picks a different fourth-character subcode. | Does not mean subcode specificity is sufficient for real claim submission. |
| `exact_match_rate` | Fraction of consultations where `set(predicted_codes) == set(expected_codes)`. | Strict case-level code set agreement. | Does not score `ClinicalIntent` extraction or code ordering. |
| `soap_fact_coverage` | Per section (`subjective`, `objective`, `assessment`, `plan`), fraction of `expected_soap` phrases matched case-insensitively allowing up to a **1-word edit distance** per multi-word phrase (exact or 1-char edit for single words >= 5 chars). | A **coarse recall proxy** showing whether key clinical phrases were retained in the draft note. | **Not accuracy or clinical quality.** A note can contain extra incorrect facts or miss phrasing synonyms and still skew this number. |
| `hallucination_count` | Count of `forbidden_claims` appearing affirmatively in any SOAP section, excluding explicit negations (`no ...`, `not prescribed`, `not needed`) and non-assertive patient questions (`asks whether ...`). | Catches gross unmentioned interventions (e.g., antibiotics prescribed for viral pharyngitis or vitals fabricated during a phone visit). Must stay `0`. | Does **not** prove the absence of other unenumerated hallucinations outside each case's `forbidden_claims` list. |
| `transcription_wer.wer` | Corpus and per-case Word Error Rate via `jiwer` comparing normalized transcript text (speaker tags stripped) against `reference_transcript_text`. | Reported for the transcription stage only. In text-only gold runs without WAV audio, `wer_mode` is `transcript_vs_reference_text` (`0.0` when text matches verbatim). | Does **not** measure real acoustic Deepgram/Whisper microphone WER unless WAV inputs are transcribed first. |
| `latency_ms` (`p50`, `p95`) | Nearest-rank 50th and 95th percentiles of `time.monotonic()` durations around Scribe, Auditor, Billing, and total pipeline execution. | Stage latency distribution for capacity and timeout budgeting. | Cold-start Spin-up on Render free and queueing delays are excluded when running locally. |
| `usage` | Request counts and `prompt_tokens` / `completion_tokens` / `total_tokens` accumulated per call. | Real input for CURA's free-tier quota budgeting (`calls` and tokens per consultation). | `FakeProvider` uses fixture token placeholders; check `real_run_*.json` for empirical Groq usage. |
| `confidence_calibration` | Mean Auditor self-reported `confidence_score` partitioned into `exact_match == True` vs `exact_match == False`. | Tests whether the Auditor's numeric `confidence_score` separates correct vs incorrect coding cases. Historically nearly flat/meaningless (`~85–92` regardless). | **Not calibrated diagnostic certainty.** Never interpret it as a validated probability. |
| `drug_interaction_check` | Verifies whether cases flagged with `expected_drug_interaction: true` emitted a deterministic `Drug interaction:` `SafetyFlag` from `drug_safety.py`. | Confirms deterministic interaction rules fire for test pairs (e.g., `warfarin + ibuprofen`, `warfarin + aspirin`, `clopidogrel + omeprazole`, `fluoxetine + tramadol`). | Limited strictly to the 12 static pairs in `app/services/drug_safety.py`, not a clinical pharmacology engine. |

## 3. Running Evaluations

From `backend/`:

```bash
# Offline regression suite (< 10s, no network, no API quota spent)
python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider fake --out evals/last_run.json

# Live Groq spot check (5 cases * 3 agents = 15 calls; 7s spacing stays well under 10 RPM)
python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider groq --limit 5 --delay-seconds 7 --out evals/real_run_2026-12-30.json

# Run pytest regression gate against baseline.json
pytest tests/test_eval_harness.py tests/test_eval_regression.py -q
```

## 4. Adding a New Gold Case

1. Invent a synthetic dialogue containing **zero real patient information**. Verify with `CuraSafety().redact_pii(...)` that no fake number resembles a real phone/Aadhaar/PAN pattern.
2. Append one JSON object to [`backend/evals/gold/consultations.jsonl`](../backend/evals/gold/consultations.jsonl) with:
   - `"case_id"`, `"synthetic": true`, `"note": "Written for evaluation. No real patient."`
   - `"body_system"`, `"language"`, `"objective_present"`, `"expected_drug_interaction"`
   - `"transcript"`, `"speaker_turns"`, `"reference_transcript_text"`
   - `"expected_icd10"` (cross-checked against `app/utils/icd10_lookup.py` when possible), `"acceptable_icd10_categories"`
   - `"expected_soap"` (`subjective`, `objective`, `assessment`, `plan` concise clinical phrase lists)
   - `"forbidden_claims"` (high-risk fabrications or inappropriate treatments to catch hallucinations)
3. Add a matching offline fixture at `backend/evals/fixtures/<case_id>.json` containing `"scribe"`, `"auditor"`, `"billing"`, and `"usage"` keys.
4. Regenerate and review `baseline.json` carefully before updating it:
   ```bash
   python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider fake --out evals/baseline.json
   pytest tests/test_eval_harness.py tests/test_eval_regression.py -q
   ```
