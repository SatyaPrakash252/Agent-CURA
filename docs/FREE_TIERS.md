# Free-Tier Limits & Verification Log

CURA operates strictly on free tiers. Every service limit must be verified against the vendor's published pricing/limits page before provisioning or scaling, with the verification date recorded here.

## Groq (LLM Inference)

- **Verified date:** 2026-12-29
- **Plan:** Free Plan (organization-level rate limits, per model; no credit card required)
- **Available free-tier chat models used / considered:**
  - `openai/gpt-oss-120b` (default for Scribe)
  - `openai/gpt-oss-20b` (default for Auditor, Billing, Diarizer Refiner)
  - `qwen/qwen3.8-27b` (alternative)
  - Note: Meta Llama models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) are Enterprise-only on Groq and return HTTP 404 (`model_not_found`) on Free Plan keys.
- **Rate limits per model (Free Plan):**
  - **Requests per minute (RPM):** 10
  - **Requests per day (RPD):** 100
  - **Tokens per minute (TPM):** 8,000
  - **Tokens per day (TPD):** 200,000
- **Implied operational constraints:**
  - Rate limits apply per model at the organization level across all API keys.
  - Note that `openai/gpt-oss-20b` is shared by Auditor and Billing (2 calls per consultation when Deepgram is active, 3 calls if Diarizer Refiner also runs), while `openai/gpt-oss-120b` handles Scribe (1 call per consultation).
  - At 100 RPD per model, `openai/gpt-oss-20b` caps at ~50 consultations/day (2 calls/consult) or ~33 consultations/day (3 calls/consult), and `8,000 TPM` means large prompts or transcripts can hit `429` before daily caps if retries/concurrency are not bounded.

## Supabase (PostgreSQL & Storage)

- **Verified date:** 2026-12-30
- **Plan:** Free Plan (Nano compute tier: shared CPU, up to 500 MB RAM; up to 2 active projects per organization)
- **Storage & Activity Quotas:**
  - **PostgreSQL database size:** 500 MB per active project
  - **File storage:** 1 GB (50 MB max per upload)
  - **Bandwidth egress:** 5 GB standard + 5 GB cached
  - **Auth:** 50,000 Monthly Active Users (MAUs)
  - **Inactivity rule:** Free projects pause automatically after 7 days of low database activity (manual restore up to 1 year; no automated backups included)
- **Connection Caps & Pooling Architecture:**
  - **Direct Postgres (`port 5432`):** `max_connections = 60` on Nano compute (shared with Supabase Auth, Storage, PostgREST, and management tools). Reserved exclusively for `alembic -c backend/alembic.ini upgrade head` via `DIRECT_URL`.
  - **Supavisor Transaction Pooler (`port 6543`):** up to **200** concurrent client connections multiplexed over a **15** backend connection pool size per role. `DATABASE_URL` points here in production with `NullPool` enabled automatically when port `6543` (or `pgbouncer=true`) is present.
  - **Local `postgres:16-alpine` Docker measurement (`2026-12-30`):** `SHOW max_connections` = `100`, active connections during Alembic check = `6`, non-pooled/local `QueuePool` defaults to `DB_POOL_SIZE=5` + `DB_MAX_OVERFLOW=5`.

## Upstash Redis (Distributed Rate Limiting & Daily Quotas)

- **Verified date:** 2026-12-31
- **Plan:** Free Tier (\$0/month, no credit card required, 1 database per account)
- **Limits:**
  - **Commands:** **500,000 commands/month** (~16,600 commands/day)
  - **Data storage:** **250 MB**
  - **Bandwidth:** **10 GB/month**
  - **Overage behavior:** Exceeding the monthly command allowance returns an error/exception rather than billing; [rate_limiter.py](file:///d:/Agent-CURA/backend/app/middleware/rate_limiter.py) and [quota.py](file:///d:/Agent-CURA/backend/app/services/quota.py) catch Redis errors, emit a warning log, and fall back to process memory.
- **Command-budget optimization:**
  - Sliding-window checks and daily quota `INCRBY` + `EXPIREAT` execute inside a **single Lua `EVAL` HTTP POST** via [redis_client.py](file:///d:/Agent-CURA/backend/app/core/redis_client.py) (1 Redis command per check, plus optional 1-second local allow cache).

## Deepgram (Speech-to-Text Streaming)

- **Verified date:** 2026-12-31
- **Plan:** Pay-As-You-Go with **\$200 free signup credit** (no card required, no expiry)
- **Per-second billing & rates:**
  - Batch Nova-3 monolingual: ~\$0.0043/min (~43,000 min across \$200 credit); multilingual/streaming rates are higher (Nova-3 streaming monolingual ~\$0.0048–\$0.0077/min)
  - **Overage risk:** Unlike Groq or Upstash, exceeding the free credit balance triggers a real invoice if billing details are attached.
- **In-code hard cap ("money guard"):**
  - `AUDIO_MINUTES_PER_DAY=60` (`3,600` seconds/day/org) is enforced before issuing temporary client tokens (`GET /api/v1/transcribe/token`), before opening a backend Deepgram WebSocket, and per second streamed (`32,000` PCM bytes/s). Exhaustion returns HTTP `429` (`code: "quota_exceeded"`) with UTC midnight `reset_at`.

## Daily Consultation Ceiling Under Configured Quotas

- With `LLM_CALLS_PER_DAY=90` (buffer below Groq Free's 100 RPD) and **3 LLM calls per consultation** (Scribe + Auditor + Billing), one organization is capped at **~30 consultations/day** (`90 / 3 = 30`; ~22/day if Stage 0 Diarizer Refiner also executes).

## Other Stack Services (Pending Re-Verification in Later Phases)

Baseline limits from the 2026-12-29 audit; each service below will be re-verified against its pricing page before provisioning or relying on it in code:

| Service | Baseline Free Tier (Audit 2026-12-29) | Re-verification Status |
| --- | --- | --- |
| GitHub Actions / CodeQL / Dependabot | Free on public repositories | Pending (Phase 6) |
| Supabase | Verified above (2026-12-30): Nano, 500 MB DB, 60 direct / 200 pooler clients, pauses after 7d idle | Verified (Phase 3) |
| Render | Free web service: 750 instance hrs/mo, 15m idle spin-down, ephemeral disk, no cron/workers | Pending (Phase 4) |
| Deepgram | Verified above (2026-12-31): \$200 signup credit, hard-capped at `AUDIO_MINUTES_PER_DAY=60` | Verified (Phase 8) |
| Upstash Redis | Verified above (2026-12-31): 250 MB, 500,000 commands/month, 1 database | Verified (Phase 8) |
| Sentry | Developer free plan: 1 user, 5,000 errors/month | Pending (Phase 7) |
| UptimeRobot / Better Stack | Free monitor, 5-minute interval | Pending (Phase 7) |
