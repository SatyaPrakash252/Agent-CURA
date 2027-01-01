# CURA Incident & Operations Runbook

Quick diagnostics and recovery steps for operating CURA on free tiers.

---

## 1. Quick Health Matrix

| Check Endpoint | Purpose | Expected `200` Response | Unhealthy Behavior |
| --- | --- | --- | --- |
| `GET /api/v1/health` | Process liveness (no DB/network call; UptimeRobot 5m monitor) | `{"status": "healthy", ...}` | Timeout / `5xx` = Render container stopped, crashed, or cold-starting (`~30-60s`). |
| `GET /api/v1/ready` | Dependency readiness (Render health check, cached `30s`) | `{"status": "ready", "checks": {"database": true, ...}}` | `503 {"status": "not_ready"}` = Postgres down/paused, missing `GROQ_API_KEY`, or unreachable Deepgram. |
| `GET /api/v1/admin/quota` | Admin UTC daily usage (`admin` JWT) | `llm_calls` (`0–90`), `audio_minutes` (`0–60`), `storage` | Shows `storage: "memory"` if Upstash failed/unset; shows exhausted caps. |
| `GET /api/v1/metrics` | Admin in-process counters & latency stats (`admin` JWT) | `counters` & `timings_ms` | Resets on Render restart. |

---

## 2. Incident Playbooks

### A. Demo Is Down or Slow (`502` / Timeout / `503` on `/ready`)
1. **Check Render cold start / service state:** Open Render Dashboard → `project-cura-backend` → **Logs** & **Events**. Free services spin down after `15` min idle (`~30-60s` startup delay). Confirm [keepalive.yml](../.github/workflows/keepalive.yml) secrets (`CURA_KEEPALIVE_URL`, `CURA_INTERNAL_TICK_SECRET`) are configured in GitHub Repo Settings.
2. **Check if Supabase paused (`503` database check):** Free Supabase projects pause after `7` days of low activity. Open **Supabase Dashboard** → project → click **Restore project** if paused, then verify `DATABASE_URL` points to Supavisor port `6543` (`?sslmode=require` if required) in Render env vars.
3. **Verify startup security validation didn't abort boot:** In `APP_ENV=production`, startup fails intentionally if `JWT_SECRET_KEY` (`<32` chars or default), `ADMIN_PASSWORD` (placeholder), `CORS_ORIGINS` (`localhost:3000` or `*`), or `SUPABASE_SERVICE_ROLE_KEY` (anon/publishable key) is misconfigured. Inspect Render deploy logs and fix env vars per [SETUP-MANUAL.md](SETUP-MANUAL.md).

### B. Groq `429` Rate Limit, `404` Model Deprecated, or Daily Quota Exhausted
1. **Daily org quota reached (`429 {"code": "quota_exceeded"}`):**
   - Inspect `GET /api/v1/admin/quota` with an admin token.
   - Counter resets automatically at `00:00 UTC`. Emergency demo override: adjust `LLM_CALLS_PER_DAY` (never above `100` on Groq Free) in Render Dashboard → Environment.
2. **Groq upstream `429` (TPM/RPM spike) or Circuit Breaker Open:**
   - Circuit breaker opens for `60s` after `5` consecutive non-quota LLM failures (`LLMUnavailable`). Wait `60s`; check if oversized transcripts exceed Groq's `8,000` TPM free cap.
3. **Groq `404 model_not_found`:**
   - Update `LLM_MODEL_SCRIBE`, `LLM_MODEL_AUDITOR`, `LLM_MODEL_BILLING`, or `LLM_MODEL_REFINER` in Render Environment without code changes (supported free models checked `2026-12-29`: `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`).

### C. Deepgram Credit Exhausted or `GET /api/v1/transcribe/token` Returns `503`/`429`
1. **If HTTP `429 {"code": "quota_exceeded"}`:** `AUDIO_MINUTES_PER_DAY` (`60` min) was reached for today UTC; resets at `00:00 UTC`.
2. **If `503 Temporary transcription token unavailable`:** Check `DEEPGRAM_API_KEY` validity and remaining Deepgram credit at `https://console.deepgram.com`.
   - Note: Clients automatically fall back to backend WebSocket streaming (`/ws/v1/audio/{session_id}`), and if `DEEPGRAM_API_KEY` is removed/cleared from Render env, CURA falls back to CPU `faster-whisper` (`small`, `int8`).
   - **Never** leave an expired/exposed key active; clear `DEEPGRAM_API_KEY` if you want Whisper-only mode cleanly until rotated.

### D. Upstash Redis Errors or Reaching `500,000` Commands/Month
- Rate limiting and quotas log a `WARNING` (`falling back to in-memory limiter` / `falling back to memory`) and continue operating per-process automatically with zero API outage. Check Upstash Console → database usage; limits reset on the monthly billing cycle.

---

## 3. Secret Rotation Procedures

After rotating any credential below in its vendor console, update Render Dashboard → `project-cura-backend` → **Environment** and trigger **Manual Deploy** (restart):

| Secret | Console Path | Impact During Rotation |
| --- | --- | --- |
| `DEEPGRAM_API_KEY` | Deepgram Console → API Keys → Create new key, delete old | Immediate once restarted; zero client exposure since master key is never returned. |
| `GROQ_API_KEY` | Groq Console → API Keys → Create / Revoke | Re-uses updated key cleanly after restart. |
| `JWT_SECRET_KEY` | Generate random `>= 64`-char secret | Invalidates all active `60`-min JWTs immediately; users must re-login or hit `/refresh`. |
| `ADMIN_PASSWORD` | Set strong unique password in Render | Existing DB `admin` hash stays unchanged; rotate via `POST /api/v1/auth/change-password`. |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase → Project Settings → API | Restart backend so Storage/scripts pick up the new key. |
| `DATABASE_URL` / `DIRECT_URL` | Supabase → Project Settings → Database (Reset DB password) | Update both `DATABASE_URL` (port `6543` pooler) and `DIRECT_URL` (port `5432`). |
| `UPSTASH_REDIS_REST_TOKEN` | Upstash Console → Database → REST API | Falls back briefly to memory until restarted with new token. |
| `INTERNAL_TICK_SECRET` | Generate random token | Update BOTH Render (`INTERNAL_TICK_SECRET`) and GitHub Repo Secrets (`CURA_INTERNAL_TICK_SECRET`). |

---

## 4. Database Backup & Restore (Supabase Free Tier)

Supabase Free does not provide automated PITR backups. Run manual logical backups using `DIRECT_URL` (port `5432`, **not** transaction pooler port `6543`):

```bash
# Export custom-format compressed dump (run before risky schema/data operations)
pg_dump "$DIRECT_URL" --format=custom --no-owner --no-privileges -f "cura_backup_$(date -u +%Y%m%d).dump"

# Verify schema state and restore into a target database
alembic -c backend/alembic.ini current
pg_restore --dbname="$TARGET_DIRECT_URL" --clean --if-exists --no-owner --no-privileges cura_backup_YYYYMMDD.dump
```

*(Automating a weekly `pg_dump` artifact workflow in GitHub Actions is tracked in [ROADMAP.md](ROADMAP.md).)*
