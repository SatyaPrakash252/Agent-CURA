# ADR 0002 — Single PostgreSQL Store Over SQLite Fallback

- **Date:** 2026-12-30
- **Status:** Accepted

## Context
Originally, `app/models/database.py` fell back transparently to a local SQLite file (`cura_local.db`) whenever Supabase failed and synced records on startup. On Render's free tier, container local filesystems are ephemeral and wiped on every deploy or 15-minute idle spin-down, turning the SQLite fallback into silent data loss and split-brain state across restarts. Clinical payloads also lived in a single JSONB blob requiring Python-side filtering.

## Decision
Delete the SQLite fallback and startup sync completely. Use Supabase PostgreSQL as the single source of truth (`DATABASE_URL` over Supavisor pooler `port 6543` with `NullPool` for runtime; `DIRECT_URL` `port 5432` for Alembic migrations), fail loudly with typed `DatabaseUnavailable` (`HTTP 503`), and normalize clinical entities (`billing_codes`, `clinical_intents`, `safety_flags`, `speaker_segments`, `consultation_notes`) with indexed `(org_id, created_at DESC)` cursor pagination.

## Consequences
- No silent write loss on ephemeral disks; queries fail loudly when DB is unreachable.
- Requires Postgres connectivity in integration tests (`docker compose up -d db`) and explicit `alembic upgrade head` runs on schema changes.
