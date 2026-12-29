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

