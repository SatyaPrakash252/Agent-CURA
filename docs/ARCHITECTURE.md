# CURA System Architecture

CURA is a split-deployed clinical documentation research/portfolio application: a Next.js frontend on **Vercel Hobby** talking over HTTPS and WebSockets to a containerized FastAPI backend on **Render Free**, backed by **Supabase PostgreSQL/Storage**, **Upstash Redis REST**, **Groq Cloud**, and **Deepgram** (with local `faster-whisper` fallback).

---

## 1. Component Architecture

```mermaid
flowchart TD
    Browser["Next.js Web Client on Vercel Hobby"]
    Middleware["FastAPI ASGI Middlewares (CORS, RequestID, Upstash RateLimiter)"]
    AuthAPI["Auth Routes (/api/v1/auth/*)"]
    ConsultAPI["Consultation, Patients, FHIR & Admin Routes (/api/v1/*)"]
    WSGateway["WebSocket & Audio Upload (/ws/v1/audio/*, /api/v1/transcribe/*)"]
    QuotaGuard["Daily Free-Tier Quota Guard (LLM_CALLS_PER_DAY=90, AUDIO_MINUTES_PER_DAY=60)"]
    Worker["In-Process Async Worker Loop (SELECT ... FOR UPDATE SKIP LOCKED)"]
    Orchestrator["3-Agent Orchestrator (Scribe -> Auditor -> Billing + Safety + FHIR R4)"]
    Postgres["Supabase PostgreSQL (Normalized Schema, RLS Deny-Anon, public.jobs)"]
    Storage["Supabase Storage (audio-recordings bucket)"]
    Redis["Upstash Redis REST (Sliding Windows & Daily Counters, Memory Fallback)"]
    Deepgram["Deepgram Cloud WebSocket (Primary STT)"]
    Whisper["Local faster-whisper small CPU (Fallback STT)"]
    Groq["Groq Cloud (gpt-oss-120b / gpt-oss-20b)"]
    Sentry["Sentry Developer (PII-scrubbed errors)"]

    Browser -->|"HTTPS JSON + Bearer JWT"| Middleware
    Browser -->|"WSS 16kHz PCM + ?token=jwt"| WSGateway
    Middleware --> AuthAPI
    Middleware --> ConsultAPI
    Middleware -->|"EVAL Lua sliding window"| Redis
    AuthAPI --> Postgres
    ConsultAPI --> QuotaGuard
    ConsultAPI -->|"202 Accepted + enqueue job"| Postgres
    WSGateway -->|"max 3 concurrent/user"| Redis
    WSGateway --> QuotaGuard
    WSGateway -->|"Live audio stream"| Deepgram
    WSGateway -.->|"On Deepgram unavailable"| Whisper
    WSGateway -->|"WAV/WebM archive"| Storage
    Worker -->|"Poll every 2s"| Postgres
    Worker --> Orchestrator
    Orchestrator --> QuotaGuard
    Orchestrator -->|"Typed retry + circuit breaker"| Groq
    Orchestrator -->|"Save notes/codes/intents/flags/fhir"| Postgres
    ConsultAPI -.->|"Unhandled errors scrubbed"| Sentry
```

---

## 2. Consultation Request Path (Synchronous vs Queued)

### Live Audio Transcription (`WSS` — Streaming)
1. Client opens `/ws/v1/audio/{session_id}?token=<jwt>` (optionally fetching a 5-minute scoped Deepgram key via `GET /api/v1/transcribe/token` if direct streaming is enabled; never receives the master `DEEPGRAM_API_KEY`).
2. Backend decodes and validates the JWT **before calling `websocket.accept()`** (`4401` close on invalid/missing/password-change-pending tokens), then acquires a per-user concurrency slot in Redis/memory (`WS_MAX_CONCURRENT_PER_USER=3`, closing `4429` if exceeded).
3. If `DEEPGRAM_API_KEY` is configured and daily `AUDIO_MINUTES_PER_DAY` (`60` min) has capacity, backend streams incoming `16 kHz` 16-bit mono PCM bytes to Deepgram, billing each `32,000`-byte second via `quota.py` and terminating with `4429` (`code: "quota_exceeded"`) on exhaustion. If Deepgram is absent or fails to connect, binary frames buffer to local CPU `faster-whisper`. Both WS streaming and HTTP `/upload-audio` enforce a hard `25 MB` audio cap (`1009`/`413`).

### Clinical Note Generation (`HTTP 202` — Queued + Polled)
| Phase / Endpoint | Execution Mode | Behavior |
| --- | --- | --- |
| `POST /api/v1/auth/*` | Synchronous | `bcrypt` verification, 60-min `org_id`-scoped JWT, hashed refresh token rotation in `refresh_tokens`, 5-failure lockout, audit logging. |
| `POST /api/v1/consultation/finalize` | Synchronous enqueue -> **`202 Accepted`** | Enforces `10/hr/user` rate limit + `LLM_CALLS_PER_DAY=90` pre-check, atomically upserts patient/consultation (`status='queued'`) and `public.jobs` row (deduplicated by `(org_id, idempotency_key)`), returns `{job_id, session_id, status_url}`. |
| Background worker ([worker.py](../backend/app/worker.py)) | Asynchronous (`asyncio` loop inside FastAPI lifespan) | Polls `public.jobs` every `2s` using `SELECT ... FOR UPDATE SKIP LOCKED` with a `120s` `locked_at` lease. Executes `Orchestrator` (`Scribe -> Auditor -> Billing -> CuraSafety -> FHIR R4`). |
| `GET /api/v1/consultation/{session_id}` | Synchronous poll | Returns current status (`queued`, `running`, `succeeded`, `failed`), bounded `failure_reason`, normalized child records (`billing_codes`, `clinical_intents`, `safety_flags`, `speaker_segments`, `consultation_notes`), and `fhir_bundle`. |
| `GET /api/v1/patients/*`, `POST /api/v1/fhir/transmit/{id}` | Synchronous | `org_id`-scoped queries via `asyncio.to_thread(...)` over SQLAlchemy 2.0 Postgres connections. |

*Follow-up note:* Database calls currently wrap synchronous SQLAlchemy sessions in `asyncio.to_thread(...)` (Phase 3.4); migrating to SQLAlchemy 2.0 async + `asyncpg` is deferred until scale warrants it.

---

## 3. Where State Lives

| Data | Store | Persistence & Tenancy Guarantees |
| --- | --- | --- |
| Users, refresh tokens, patients, consultations, normalized clinical tables (`billing_codes`, `clinical_intents`, `safety_flags`, `speaker_segments`, `consultation_notes`), `jobs`, `audit_log`, `fhir_transmissions` | **Supabase PostgreSQL** (via Supavisor transaction pooler `6543`, Alembic migrations via direct `5432`) | Durable across Render restarts; RLS enabled with zero `anon`/`authenticated` policies; every PHI query filters by `org_id`. |
| Consultation audio recordings (`.wav` / `.webm`) | **Supabase Storage** (`audio-recordings` bucket, service-role access) | Durable cloud object storage; falls back to Render ephemeral disk only if Storage is unreachable. |
| Sliding-window rate limits (`rl:{scope}:{identity}:{window}`), WS concurrency slots, UTC daily LLM & audio quotas (`quota:*`) | **Upstash Redis REST** | Shared across restarts via HTTPS Lua `EVAL`; fails safe to process-local memory with warning logs on network/limit error. |
| Local container filesystem (`backend/`) | **Render Ephemeral Disk** | **Lost on every restart or 15-minute idle spin-down.** Never holds authoritative database state. |

---

## 4. Single-Instance Worker Limit & Keepalive Design

- **Single-instance limitation:** The `asyncio` worker runs inside the FastAPI web container intentionally as **one instance** because Render's free tier grants `750` active instance hours per workspace per month (`~744` hours covers one continuously running service in a 31-day month; adding a second worker container would double usage to `~1,488` hours/month and suspend both services). Horizontal scaling requires external workers ([ROADMAP.md](ROADMAP.md)).
- **Keepalive safety net:** [keepalive.yml](../.github/workflows/keepalive.yml) triggers `POST /internal/tick` every `10` minutes with `X-Internal-Secret`, keeping the Supabase free project active (preventing the `7`-day pause) and executing `SELECT 1` + one pending job tick.

---

## 5. Observability & Trusted-Proxy Rate Limiting

- **Correlation & JSON logging:** Pure ASGI [`RequestIDMiddleware`](../backend/app/middleware/request_id.py) echoes/generates `X-Request-ID` and binds ContextVars emitted by [`JsonLogFormatter`](../backend/app/core/logging.py) (`timestamp`, `level`, `service`, `request_id`, `route`, `status`, `duration_ms`, `user_id`, `org_id`, `session_id`). [`ClinicalLogRedactionFilter`](../backend/app/core/logging.py) and [`scrub_sentry_event`](../backend/app/core/sentry.py) strip transcripts, SOAP text, patient fields, PII, and auth secrets.
- **Liveness vs Readiness:** `/api/v1/health` is dependency-free liveness for external 5-minute monitors (UptimeRobot); `/api/v1/ready` checks Postgres + Groq key + Deepgram reachability (`30s` cache) for Render health checks (`healthCheckPath: /api/v1/ready`). Admin metrics (`GET /api/v1/metrics`) and daily quota usage (`GET /api/v1/admin/quota`) replace Prometheus on free tiers.
- **Render single-hop `X-Forwarded-For` rule:** Render appends the peer IP at the **end** of `X-Forwarded-For`, whereas clients can spoof `X-Forwarded-For[0]`. [rate_limiter.py](../backend/app/middleware/rate_limiter.py) reads `parts[-1]` cleanly; multi-hop reverse proxies added in front of Render would need hop-count adjustment.

See [FREE_TIERS.md](FREE_TIERS.md) (`2027-01-02`) and [QUOTA_MODEL.md](QUOTA_MODEL.md) for verified vendor caps and capacity arithmetic.
