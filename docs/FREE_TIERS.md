# Free-Tier Limits & Verification Log

CURA operates strictly on free tiers (`$0/month`, no credit cards required for hosting/database/cache/LLM/CI). Every service limit is verified against published vendor documentation and recorded here with its verification date.

## Summary Matrix

| Service | Free Plan Allowance | Hard Cap / Constraint That Bites | Status (Verified Date) |
| --- | --- | --- | --- |
| GitHub Actions / CodeQL / Dependabot | Free on public repositories (standard runners) | Would drop to `2,000` min/mo if repo became private | Verified (`2027-01-02`) |
| Vercel Hobby | `100 GB`/mo Fast Data Transfer, `10 GB` origin transfer, `1M` CDN reqs/mo, `100` deploys/day | Non-commercial/personal use only; pauses on limit rather than billing | Verified (`2027-01-02`) |
| Render Free Web Service | `750` instance hours/month per workspace | Spins down after `15` min idle (`~30-60s` cold start); ephemeral disk; no cron/workers | Verified (`2027-01-02`) |
| Groq Cloud | Free Plan: `10` RPM, `100` RPD, `8,000` TPM, `200,000` TPD per model/org | Llama 3.3/3.1 models are Enterprise-only (`404`); `100` RPD caps consult volume | Verified (`2026-12-29`) |
| Supabase | `500 MB` Postgres DB, `1 GB` file storage, `5 GB` egress, `50k` MAU (Nano compute) | Pauses after `7` days low DB activity; no automated PITR backups | Verified (`2026-12-30`) |
| Upstash Redis | `$0/mo`, `250 MB` storage, `500,000` commands/month, `10 GB` bandwidth, `1` DB | Over-limit commands fail with errors rather than auto-billing | Verified (`2026-12-31`) |
| Deepgram | `$200` signup credit, no card, no expiry | **Billed overage after `$200` if billing is later enabled** (`AUDIO_MINUTES_PER_DAY=60` cap) | Verified (`2026-12-31`) |
| Sentry | Developer Plan: `1` user, `5,000` errors/month, `30`-day history | Events beyond `5,000`/month are dropped; no overage billing | Verified (`2027-01-02`) |
| UptimeRobot | Free Plan: `50` monitors, `5`-minute check interval | `5`-minute minimum granularity | Verified (`2027-01-02`) |

---

## Groq (LLM Inference)

- **Verified date:** `2026-12-29`
- **Plan:** Free Plan (organization-level rate limits, per model; no credit card required)
- **Available free-tier chat models configured:**
  - `openai/gpt-oss-120b` (default for Scribe)
  - `openai/gpt-oss-20b` (default for Auditor, Billing, Diarizer Refiner)
  - `qwen/qwen3.8-27b` (available alternative)
  - Note: Meta Llama models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) moved to Enterprise-only on Groq and return HTTP `404` (`model_not_found`) on Free Plan keys.
- **Rate limits per model (Free Plan):**
  - **Requests per minute (RPM):** `10`
  - **Requests per day (RPD):** `100`
  - **Tokens per minute (TPM):** `8,000`
  - **Tokens per day (TPD):** `200,000`
- **CURA safeguard:** Global per-org daily limit `LLM_CALLS_PER_DAY=90` returns HTTP `429` (`code: "quota_exceeded"`) before exhausting Groq's `100` RPD.

## Supabase (PostgreSQL & Storage)

- **Verified date:** `2026-12-30`
- **Plan:** Free Plan (Nano compute tier: shared CPU, up to `500 MB` RAM; up to `2` active projects per org)
- **Quotas:**
  - **PostgreSQL database:** `500 MB` per project
  - **File storage:** `1 GB` (`50 MB` max upload)
  - **Egress:** `5 GB` standard + `5 GB` cached
  - **Inactivity rule:** Free projects pause after `7` days of low database activity (no automated backups). [keepalive.yml](../.github/workflows/keepalive.yml) hits `POST /internal/tick` every `10` minutes to keep DB activity alive.
- **Connection limits:**
  - **Direct Postgres (`port 5432`):** `max_connections = 60` (shared across Supabase services); used only for `alembic -c backend/alembic.ini upgrade head` via `DIRECT_URL`.
  - **Supavisor Transaction Pooler (`port 6543`):** up to `200` client connections multiplexed over a `15`-connection backend pool; app `DATABASE_URL` uses port `6543` with `NullPool`.
  - **Local `postgres:16-alpine` measurement (`2026-12-30`):** `SHOW max_connections = 100`, active connections during Alembic check = `6`.

## Upstash Redis (Distributed Rate Limiting & Daily Quotas)

- **Verified date:** `2026-12-31`
- **Plan:** Free Tier (`$0/month`, no credit card required, `1` database per account)
- **Limits:** `500,000` commands/month (`~16,600`/day), `250 MB` storage, `10 GB`/month bandwidth. Exceeding monthly commands returns errors rather than billing.
- **Command-budget optimization:** Sliding windows and daily `INCRBY` + `EXPIREAT` execute inside single Lua `EVAL` HTTP calls via [redis_client.py](../backend/app/core/redis_client.py) (`1` command per check + optional `1s` local allow cache), falling back to process memory on error.

## Deepgram (Speech-to-Text Streaming)

- **Verified date:** `2026-12-31`
- **Plan:** Pay-As-You-Go with `$200` free signup credit (no card required, no expiry)
- **Per-second billing & rates:**
  - Batch Nova-3 monolingual: `~$0.0043/min` (`~43,000` minutes across `$200` credit); live streaming (`wss://api.deepgram.com/v1/listen?model=nova-2`) and diarization consume slightly more per minute (`~$0.0048–$0.0077/min` for streaming monolingual Nova-3).
- **In-code hard cap:** `AUDIO_MINUTES_PER_DAY=60` (`3,600` seconds/day/org at `32,000` PCM bytes/sec) blocks token issuance (`GET /api/v1/transcribe/token`), WebSocket Deepgram connects, and mid-stream audio when reached.

## Render (Backend Docker Host)

- **Verified date:** `2027-01-02`
- **Plan:** Free Web Service (`750` instance hours/month per workspace)
- **Constraints:**
  - Automatically spins down after `15` minutes without inbound HTTP/WebSocket traffic (`~30–60s` cold start on next request; measured `26s` during the `2026-12-29` baseline audit).
  - Ephemeral local filesystem (wiped on every restart/deploy; CURA never relies on local SQLite or local disk for durable records).
  - Workspace shares `750` active hours across all free services: keeping `1` service continuously warm consumes `~744` hours in a 31-day month (`2` always-warm services would exceed `750` hours and suspend free services).

## Vercel (Frontend Hosting)

- **Verified date:** `2027-01-02`
- **Plan:** Hobby (`$0/month`, strictly non-commercial/personal)
- **Limits:** `100 GB`/month Fast Data Transfer, `10 GB`/month Fast Origin Transfer, `1,000,000` CDN requests/month, `45`-min max build, `1` concurrent build, `100` deployments/day. Projects pause rather than auto-billing if limits are hit.

## GitHub Actions, CodeQL & Dependabot

- **Verified date:** `2027-01-02`
- **Plan:** Free on **public** repositories
- **Limits:** Standard GitHub-hosted runners (`ubuntu-latest`), CodeQL Python scanning, and Dependabot alerts/version PRs run at `$0` and do not draw against the `2,000` min/month private-repo cap while the repository remains public.

## Sentry & UptimeRobot

- **Sentry Developer (`2027-01-02`):** `1` user, `5,000` errors/month (hard drop past `5,000`, no overage billing), `30`-day retention, email alerts. Code sets `send_default_pii=False`, `traces_sample_rate=0.05` default, and strips transcripts/SOAP fields in `before_send`.
- **UptimeRobot Free (`2027-01-02`):** Up to `50` monitors at a `5`-minute check interval on `/api/v1/health`.
