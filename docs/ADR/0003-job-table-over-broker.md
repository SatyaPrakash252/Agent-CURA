# ADR 0003 — PostgreSQL `jobs` Table Worker Over External Message Broker

- **Date:** 2026-12-30
- **Status:** Accepted

## Context
`POST /api/v1/consultation/finalize` runs three sequential LLM stages (`Scribe -> Auditor -> Billing`) taking several seconds to tens of seconds, risking dropped HTTP connections and duplicate writes under client retries. Render Free allows only **one** web service inside its `750` instance-hour allowance, and external durable brokers add setup complexity and paid tiers as queues grow.

## Decision
Implement idempotent `202 Accepted` enqueueing backed by PostgreSQL (`consultations.idempotency_key` + `public.jobs` table) paired with an `asyncio` polling worker loop inside the FastAPI lifespan using `SELECT ... FOR UPDATE SKIP LOCKED` and a `120s` `locked_at` lease. Trigger `/internal/tick` every `10` minutes from GitHub Actions as a keepalive and fallback tick.

## Consequences
- Zero additional paid infrastructure or message brokers; client retries with `Idempotency-Key` deduplicate cleanly.
- Intentionally constrained to a **single Render web instance** (`WORKER_ENABLED=true`); scaling horizontally across multiple web replicas requires extracting dedicated workers ([ROADMAP.md](../ROADMAP.md)).
