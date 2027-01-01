# CURA Manual Setup & Owner Actions

This file records every action that requires direct console access or private credentials and cannot be automated from the repository.

---

## Phase 1 — Close the Live Holes

### 1. Rotate the exposed Deepgram API key
The master Deepgram key was previously exposed when `GET /api/v1/transcribe/token` fell back to returning it on unauthenticated requests.
1. Open **Deepgram Console** (`https://console.deepgram.com`) → **API Keys**.
2. Create a new API key (or scoped server key) and revoke/delete the previously exposed key.
3. Update `DEEPGRAM_API_KEY` in:
   - Local `.env` (`d:\Agent-CURA\.env`)
   - **Render Dashboard** → `project-cura-backend` → **Environment** → `DEEPGRAM_API_KEY`.

### 2. Update Render & local secrets (mandatory before production boot)
In production (`APP_ENV=production`), `backend/app/config.py` refuses to start if defaults or weak values are present:
1. Open **Render Dashboard** → `project-cura-backend` → **Environment** and set:
   - `APP_ENV` = `production`
   - `JWT_SECRET_KEY` = random >= 32-character secret (never `change-this-to-a-random-64-char-string`)
   - `ADMIN_PASSWORD` = strong unique password (never `admin123`, `change-me-immediately`, or `change-this-password`)
   - `CORS_ORIGINS` = `https://agent-cura.vercel.app` (no `http://localhost:3000` and never `*`)
   - `SUPABASE_SERVICE_ROLE_KEY` = service role secret from **Supabase Dashboard** → **Project Settings → API** (`service_role` / `sb_secret_...`, **never** the `anon` / `sb_publishable_...` key)
   - Remove `SUPABASE_KEY` from Render once `SUPABASE_SERVICE_ROLE_KEY` is set.
2. Update your local `.env` with `SUPABASE_SERVICE_ROLE_KEY`, a strong `ADMIN_PASSWORD`, and a >= 32-char `JWT_SECRET_KEY`. Keep `SUPABASE_ANON_KEY` (if needed) solely for running `backend/scripts/check_rls.py`.

### 3. Apply RLS & Tenancy Migration in Supabase
1. Open **Supabase Dashboard** → your project → **SQL Editor** → **New query**.
2. Paste the contents of [003_tenancy_and_rls.sql](file:///d:/Agent-CURA/backend/migrations/003_tenancy_and_rls.sql) and run it.
3. Verify anonymous key access is denied by running:
   ```bash
   python backend/scripts/check_rls.py
   ```
   Expected output: `PASS: Anon key denied as expected (...)`.

### 4. Verify & clean synthetic audit rows
After `SUPABASE_SERVICE_ROLE_KEY` is set in `.env`:
```bash
python backend/scripts/cleanup_audit_rows.py
```
Confirm `Before` and `After` counts are `0` for `session_id = 'audit-synthetic-20261229'` and `patient_id = 'TEST-SYNTHETIC-001'`.

### 5. Deploy backend and frontend together
Because `WS /ws/v1/audio/{session_id}`, `GET /api/v1/transcribe/token`, and `POST /api/v1/transcribe/upload-audio/{session_id}` now require JWT auth and `audio/wav` / `audio/webm` content types:
1. Trigger a deploy on **Render** (`project-cura-backend`) after setting all Phase 1 env vars.
2. Deploy the matching **Vercel** frontend (`agent-cura.vercel.app`) so browser clients send `Authorization: Bearer <token>`, `?token=<jwt>` on WebSockets, and `audio/wav` blobs.

---

## Phase 2 — Real Authentication, Roles, and Tenancy

### 1. Apply Auth Hardening Migration in Supabase
1. Open **Supabase Dashboard** → your project → **SQL Editor** → **New query**.
2. Paste the contents of [004_auth_hardening.sql](file:///d:/Agent-CURA/backend/migrations/004_auth_hardening.sql) and run it.
   - Enforces `users.org_id NOT NULL`, adds `users.must_change_password`, and creates the `refresh_tokens` table with RLS denying `anon`/`authenticated`.

### 2. Reset legacy SHA-256 users (if your Supabase `users` table predates Phase 2)
Because Phase 2 replaces SHA-256 password hashing with bcrypt:
1. In **Supabase Dashboard → Table Editor → `users`** (or SQL Editor), delete any pre-Phase-2 `admin` row (`DELETE FROM public.users WHERE username = 'admin' AND password_hash NOT LIKE '$2%';`).
2. Restart the backend so `bootstrap_admin_user()` creates `admin` with a bcrypt hash and `must_change_password = true`.
3. Sign in once with `ADMIN_PASSWORD` and immediately complete the mandatory password change via `/auth/change-password` (or the login screen).

### 3. Configure invitation-only signup in Render
1. In **Render Dashboard** → `project-cura-backend` → **Environment**:
   - Ensure `JWT_EXPIRY_MINUTES` = `60` and `REFRESH_TOKEN_EXPIRE_DAYS` = `7`.
   - Set `SIGNUP_INVITE_CODE` to a secret invite code if you want clinicians to self-register; leave it unset to disable public signup in production.

---

## Phase 3 — One Database, Alembic Migrations & Normalized Schema

### 1. Set Postgres Connection Strings in Render and Local `.env`
CURA now stores all relational data exclusively in PostgreSQL (the ephemeral SQLite fallback and startup sync are removed):
1. Open **Supabase Dashboard** → your project → **Connect** (top bar) or **Project Settings → Database**.
2. Copy the **Transaction pooler** URI (`port 6543`):
   - Set `DATABASE_URL` in **Render Dashboard → Environment** (and your local `.env` if pointing at Supabase) to this port `6543` URI.
   - Because `psycopg2` connects directly to Supavisor in transaction mode, `app/models/database.py` automatically uses `NullPool` whenever port `6543` (or `pgbouncer=true`) is present.
3. Copy the **Direct connection** URI (`port 5432`) for running schema migrations:
   - Set `DIRECT_URL` locally when running Alembic migrations (or use the Session pooler URI on port `5432` if your local network is IPv4-only).

### 2. Run Alembic Migrations Once Against Supabase
1. Set `DIRECT_URL` in your shell to your Supabase port `5432` URI (and `DATABASE_URL` if needed).
2. If your Supabase project already has the Phase 1–2 manual SQL migrations (`001`–`004`) applied, stamp the baseline first and then upgrade to head:
   ```bash
   alembic -c backend/alembic.ini stamp 0001_baseline
   alembic -c backend/alembic.ini upgrade head
   ```
   *(On a brand-new empty database such as `docker compose up -d db`, omit `stamp` and run `alembic -c backend/alembic.ini upgrade head` directly.)*
3. `0002_normalize_consultations` automatically copies existing `consultations.fhir_payload` billing codes, intents, safety flags, speaker segments, and SOAP notes into the normalized child tables before renaming the document column to `fhir_bundle`.

### 3. Local Postgres Development (`docker compose`)
Start only Postgres locally before running repository tests:
```bash
docker compose up -d db
```
Tests default to `postgresql://postgres:postgres@localhost:5432/cura` (or `TEST_DATABASE_URL`) and never touch remote Supabase databases.

---

## Phase 4 — Failures, Idempotency, and Background Jobs

### 1. Apply the Jobs & Idempotency Migration
Once Phase 4 is merged (or on `phase-4-failures-idempotency-queue`), upgrade your Supabase schema:
```bash
alembic -c backend/alembic.ini upgrade head
```

### 2. Configure the Keepalive Shared Secret (Free-Tier Spin-Down / Pause Protection)
1. Generate a random secret string and set `INTERNAL_TICK_SECRET` in **Render Dashboard → `project-cura-backend` → Environment**.
2. In your GitHub repository → **Settings → Secrets and variables → Actions → Repository secrets**, add:
   - `CURA_KEEPALIVE_URL` = `https://project-cura-backend.onrender.com/internal/tick`
   - `CURA_INTERNAL_TICK_SECRET` = the exact same secret you set as `INTERNAL_TICK_SECRET` in Render.
3. Without these secrets, [keepalive.yml](file:///d:/Agent-CURA/.github/workflows/keepalive.yml) exits cleanly without failing; once set, it triggers `POST /internal/tick` every 10 minutes.

---

## Phase 6 — Continuous Integration, CodeQL & Branch Protection

### 1. Enable Branch Protection on `master` (require CI `test` check)
1. Open your GitHub repository → **Settings → Branches** (or **Settings → Rules → Rulesets**).
2. Click **Add branch protection rule** (or edit the existing rule) for branch name pattern `master`.
3. Enable:
   - **Require a pull request before merging** (so nothing lands without a PR).
   - **Require status checks to pass before merging**, and search/select the `test` status check from [ci.yml](file:///d:/Agent-CURA/.github/workflows/ci.yml) (wait for one PR CI run if it does not appear immediately in the search box).
   - **Require branches to be up to date before merging**.
4. Save changes.

### 2. Verify CodeQL & Dependabot Alerts
- On a public GitHub repository, [codeql.yml](file:///d:/Agent-CURA/.github/workflows/codeql.yml) and [dependabot.yml](file:///d:/Agent-CURA/.github/dependabot.yml) run on GitHub's free tier without billing.
- Keep the repository **public** so GitHub Actions minutes and CodeQL/Dependabot stay within the free allowance (private repositories cap Actions at 2,000 min/month).
- Under **Settings → Security & analysis** (or **Code security**), verify **Dependabot alerts** and **Dependabot security updates** are enabled.

---

## Phase 7 — Observability (Sentry Free Developer Plan & UptimeRobot)

### 1. Optional Free Sentry Error Tracking (No Card Required)
1. Create a free account at **Sentry** (`https://sentry.io`, **Developer** plan: 1 user, 5,000 errors/month hard cap, nothing billed).
2. Create a **Python / FastAPI** project and copy its **DSN**.
3. Open **Render Dashboard → `project-cura-backend` → Environment** and set:
   - `SENTRY_DSN` = `<your-sentry-dsn>`
   - `SENTRY_TRACES_SAMPLE_RATE` = `0.05`
   - `LOG_LEVEL` = `INFO`
4. Verify: `init_sentry()` automatically sets `send_default_pii=False` and strips clinical transcripts/SOAP fields via `before_send`. Never log raw clinical payloads.

### 2. Free UptimeRobot Liveness Monitor (5-Minute Interval)
1. Create a free monitor at **UptimeRobot** (`https://uptimerobot.com`, free plan supports 5-minute intervals):
   - **Monitor Type:** HTTP(s)
   - **Friendly Name:** `CURA API Liveness`
   - **URL:** `https://project-cura-backend.onrender.com/api/v1/health`
   - **Monitoring Interval:** `5 minutes`
2. Verify in **Render Dashboard → Settings → Health Check Path** that Render points at **`/api/v1/ready`** (already updated in [render.yaml](file:///d:/Agent-CURA/render.yaml)) while UptimeRobot watches **`/api/v1/health`**.

---

## Phase 8 — Upstash Redis Rate Limiting & Daily Quota Guard

### 1. Provision a free Upstash Redis database
Upstash's free tier provides 1 database, 250 MB storage, and **500,000 commands/month** without a credit card (over-limit commands return errors rather than billing automatically).
1. Sign in to **Upstash Console** (`https://console.upstash.com`).
2. Click **Create Database**:
   - Choose **Regional** in the region closest to your Render web service.
   - Select the **Free** tier (ensure **$0/mo** is shown; never attach a payment method).
3. In the database's **Details → REST API** panel, copy:
   - `UPSTASH_REDIS_REST_URL`
   - `UPSTASH_REDIS_REST_TOKEN`
4. Add both variables to:
   - **Render Dashboard → `project-cura-backend` → Environment**
   - Your local `.env` if testing distributed limits locally (leave unset locally to use the in-memory fallback).

### 2. Review Free-Tier Daily Quota Env Vars (Optional Tuning)
Default limits in `backend/app/config.py` and `.env.example`:
- `LLM_CALLS_PER_DAY=90` (leaves buffer under Groq Free's 100 RPD; ~30 consultations/day at 3 calls/consultation).
- `AUDIO_MINUTES_PER_DAY=60` (hard-caps daily Deepgram streaming seconds so the \$200 signup credit cannot silently roll into paid overage).
- `RATE_LIMIT_LOGIN_USER_PER_MIN=5`, `RATE_LIMIT_LOGIN_IP_PER_MIN=20`, `RATE_LIMIT_FINALIZE_PER_HOUR=10`, `RATE_LIMIT_TRANSCRIBE_TOKEN_PER_HOUR=10`, `RATE_LIMIT_API_USER_PER_MIN=60`, `RATE_LIMIT_API_IP_PER_MIN=120`, `WS_MAX_CONCURRENT_PER_USER=3`.
- Inspect current UTC daily consumption as an admin at `GET /api/v1/admin/quota`.


