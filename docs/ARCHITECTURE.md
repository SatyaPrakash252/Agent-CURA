# CURA System Architecture

## Consultation Request & Background Worker Flow

1. Client calls `POST /api/v1/consultation/finalize` with an optional `Idempotency-Key` header.
2. API atomically creates a `consultations` row (`status = 'queued'`) and a row in PostgreSQL `public.jobs` (`kind = 'finalize_consultation'`), returning HTTP **`202 Accepted`** with `{job_id, session_id, status, status_url}`. Repeat submissions with the same `Idempotency-Key` inside the same `org_id` return the existing `{job_id, status_url}` without double-writing.
3. Inside FastAPI's lifespan, [worker.py](file:///d:/Agent-CURA/backend/app/worker.py) polls `public.jobs` every `WORKER_POLL_INTERVAL_SECONDS` (default `2.0s`) using PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` with a `locked_at` lease (`JOB_LEASE_SECONDS = 120`).
4. The worker runs `Orchestrator.process_consultation`:
   - Calls Scribe -> Auditor -> Billing through shared [`call_llm_with_resilience`](file:///d:/Agent-CURA/backend/app/core/retry.py), enforcing per-request timeouts (`LLM_TIMEOUT_SECONDS`), exponential backoff on `429`/`5xx`/timeouts (failing immediately on `400`/`401`/`403`/`404`), and a 5-failure / 60s circuit breaker.
   - If the Scribe fails, no SOAP note is built: `consultations.status` becomes `'failed'` with a bounded `failure_reason` (`llm_unavailable`, `llm_timeout`, `invalid_model_output`, `transcription_empty`) and raw exception text is never stored in clinical fields.
5. Frontend polls `GET /api/v1/consultation/{session_id}` until `status` leaves `'queued'`/`'running'`, showing either the clinical note or the preserved transcript + retry button.

## Free-Tier Keepalive & Worker Limits

- **Single-instance worker limitation:** Running the `asyncio` worker loop inside the FastAPI web process is intentionally limited to **one instance** (matching Render Free's single web service allowance of 750 instance hours/month; two services would consume 1,500 hours/month). Horizontal web scaling must move job execution to dedicated workers before adding web replicas.
- **Keepalive safety net:** [keepalive.yml](file:///d:/Agent-CURA/.github/workflows/keepalive.yml) pings `POST /internal/tick` every 10 minutes with `X-Internal-Secret`, keeping Render's free instance warm and executing a `SELECT 1` + single job tick against Supabase so the free Supabase project stays active across the 7-day inactivity window.

## Observability (Free-Tier Design)

- **Request Correlation & Structured JSON Logs:** Pure ASGI [`RequestIDMiddleware`](file:///d:/Agent-CURA/backend/app/middleware/request_id.py) honours inbound `X-Request-ID` headers (or generates a UUID), echoes `X-Request-ID` back on every HTTP response, and binds ContextVars read by [`JsonLogFormatter`](file:///d:/Agent-CURA/backend/app/core/logging.py) (`timestamp`, `level`, `service`, `request_id`, `route`, `status`, `duration_ms`, `user_id`, `org_id`, `session_id`).
- **Clinical & Secret Redaction:** [`ClinicalLogRedactionFilter`](file:///d:/Agent-CURA/backend/app/core/logging.py) scrubs dialogue transcripts, SOAP note fields, patient fields, PII patterns, JWTs, and API keys before log emission and inside Sentry's `before_send` hook ([`scrub_sentry_event`](file:///d:/Agent-CURA/backend/app/core/sentry.py)).
- **Liveness vs Readiness Split:** `GET /api/v1/health` is pure dependency-free liveness (used by external 5-minute uptime checks); `GET /api/v1/ready` checks PostgreSQL (`SELECT 1`), `GROQ_API_KEY` presence, and Deepgram reachability (when configured), caching the result for 30 seconds and returning `503` if unhealthy (used by Render's health check).
- **Why No Prometheus:** Render's free plan provides a single ephemeral web service without a free managed Prometheus/Grafana scraper host, so CURA omits Prometheus and relies on structured JSON logs plus lightweight in-process counters and stage percentiles at `GET /api/v1/metrics` (`admin` role only).

## Rate Limiting & Daily Quota Guard

- **Trusted proxy IP assumption (Render single-hop):** CURA runs behind Render's single reverse proxy hop, which appends the true peer IP as the **last entry** in `X-Forwarded-For`. Clients can inject arbitrary values at `X-Forwarded-For[0]`, so [rate_limiter.py](file:///d:/Agent-CURA/backend/app/middleware/rate_limiter.py) exclusively reads `parts[-1]` when `X-Forwarded-For` is present (falling back to the direct TCP peer host). Multi-hop proxy deployments (e.g., adding a CDN in front of Render) must adjust the trusted hop offset before relying on `parts[-1]`.
- **Upstash Redis REST + in-memory fallback:** Sliding windows (`rl:{scope}:{identity}:{window}`) and UTC daily quotas (`quota:llm:{org_id}:{YYYY-MM-DD}`, `quota:audio:{org_id}:{YYYY-MM-DD}`) execute atomic Lua scripts over HTTPS via [redis_client.py](file:///d:/Agent-CURA/backend/app/core/redis_client.py), falling back automatically with a warning log to process-local memory when Redis is unconfigured or unreachable.
- **Configured ceilings:** Login `5/min` per username & `20/min` per IP; finalize `10/hr` per user; `/transcribe/token` `10/hr` per user; general API `60/min` per user & `120/min` per IP; WebSocket `3` concurrent connections per user (`4429` before `accept()`); daily caps `LLM_CALLS_PER_DAY=90` (~30 consultations/day at 3 LLM calls each) and `AUDIO_MINUTES_PER_DAY=60` (monitored by admins via `GET /api/v1/admin/quota`).
