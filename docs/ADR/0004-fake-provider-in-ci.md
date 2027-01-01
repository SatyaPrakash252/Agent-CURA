# ADR 0004 — Swappable `LLMProvider` with Fixture-Backed `FakeProvider` in CI

- **Date:** 2026-12-31
- **Status:** Accepted

## Context
Running end-to-end evaluations (`26` gold cases × `3` agent calls = `78` LLM calls) against live Groq Cloud in CI would consume `78%` of Groq Free's `100` RPD org limit per pull request, expose API keys to untrusted PR runs, and introduce non-deterministic CI flakiness.

## Decision
Introduce a minimal `LLMProvider` protocol in `app/llm/provider.py` with `GroqProvider` for runtime and `FakeProvider` backed by deterministic JSON fixtures in `backend/evals/fixtures/<case_id>.json` for CI. Gate every PR in `ci.yml` on `python -m evals.run_eval --provider fake` + `test_eval_regression.py` (`code_f1` regression <= `0.02`, `hallucination_count == 0`, deterministic drug interactions caught), and run `GroqProvider` manual spot checks (`--limit 5`, `15` calls) separately.

## Consequences
- CI runs `26` end-to-end synthetic pipeline evaluations in seconds with zero network calls and zero Groq quota spent.
- Green CI proves pipeline wiring, rule checks, and regression guards—not live LLM model weights; real model changes still require manual `--provider groq` spot checks ([EVALS.md](../EVALS.md)).
