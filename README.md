# Agent-CURA — Clinical Documentation Research & Portfolio Prototype

> Developed as a submission for the **Cognizant Technoverse Hackathon 2026** (Healthcare & Life Sciences track), then hardened for reliability, authorization, multi-tenant PostgreSQL persistence, evaluation, observability, and free-tier quota safety.

CURA streams consultation audio over WebSockets, transcribes speech with Deepgram (with local `faster-whisper` fallback), and runs a three-stage LLM pipeline (**Scribe → Auditor → Billing**) plus deterministic clinical/drug safety checks to draft a SOAP note, suggest ICD-10-CM codes from a `100`-code local subset, and build an HL7 FHIR R4 transaction bundle.

---

## What this is not

> CURA is a research and portfolio project. It is not a medical device, it is not clinically validated, and it is not HIPAA, DPDP or GDPR compliant. It must not be used with real patient data. Do not record a real consultation with it. Do not enter a real name, address, phone number or identifier. Everything in the demo database is invented. A clinician is responsible for every note; this tool drafts, it does not decide. ICD-10 codes are suggestions and are validated only against a 100-code local subset, not the full code set.

---

## Architecture Overview

CURA uses a split free-tier deployment (**Vercel Hobby** frontend + **Render Free** Docker backend) with **Supabase PostgreSQL**, **Supabase Storage**, **Upstash Redis REST**, **Groq Cloud**, **Deepgram**, and optional **Sentry Developer** / **UptimeRobot** monitoring. Detailed diagrams and constraints live in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

```mermaid
flowchart LR
    UI["Next.js Client on Vercel Hobby"] -->|"HTTPS JWT + REST"| API["FastAPI API on Render Free"]
    UI -->|"WSS Audio + ?token=jwt"| WS["WebSocket Audio Gateway"]
    API -->|"Rate Limits & Daily Quotas"| Redis["Upstash Redis REST"]
    API -->|"202 Accepted + jobs Queue"| PG["Supabase PostgreSQL"]
    WS -->|"Live Stream (capped 60 min/day)"| DG["Deepgram Cloud"]
    WS -.->|"Fallback"| Whisper["faster-whisper CPU"]
    WS -->|"WAV/WebM Upload"| Storage["Supabase Storage"]
    PG --> Worker["Single-Instance Async Worker"]
    Worker -->|"Scribe -> Auditor -> Billing"| Groq["Groq Cloud Free Models"]
```

---

## Measured

Every figure below traces directly to a repository command or CI check run; anything not measured in this environment is omitted or labeled **not measured**.

### 1. Test Suite & Static Checks

| Check | Exact Scope & Command | Observed Result |
| --- | --- | --- |
| **Lint & Format** | `ruff check backend` ; `ruff format --check backend` | `All checks passed!`; `73 files already formatted` |
| **Non-DB Backend Unit Suite** | `PYTHONPATH=backend pytest backend/tests -q --ignore=backend/tests/test_auth_flow.py --ignore=backend/tests/test_tenancy.py --ignore=backend/tests/test_repository.py --ignore=backend/tests/test_jobs_and_idempotency.py --cov=backend/app --cov-fail-under=60 --cov-report=term-missing` | **`148 passed`**; **`69%`** line coverage (`3,552` stmts; `4` Postgres integration suites skipped locally without local DB, verified in CI) |
| **Full CI (`ci / test` incl. Postgres 16)** | GitHub Actions workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) on `master` commit [`f33eae4`](https://github.com/SatyaPrakash252/Agent-CURA/actions/runs/53181981685) | **`success`** (Alembic `upgrade head`, offline eval, full `pytest backend/tests` incl. 4 Postgres suites, `>=60%` coverage gate) |
| **CodeQL SAST** | GitHub Actions workflow [`.github/workflows/codeql.yml`](.github/workflows/codeql.yml) on `master` commit [`f33eae4`](https://github.com/SatyaPrakash252/Agent-CURA/actions/runs/53181981556) | **`success`** (`0` alerts in changed code) |

### 2. Evaluation Harness (Synthetic Vignettes Only — No Real Patients)

| Run | Command | Measured Numbers |
| --- | --- | --- |
| **Offline Regression (`FakeProvider`, `26` synthetic cases)** | `cd backend && python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider fake --out evals/last_run.json` | `code_precision=0.9429`, `code_recall=0.9706`, **`code_f1=0.9565`**, `category_f1=0.9855`, `exact_match_rate=0.9231`, `soap_fact_coverage.overall=0.9353` (*recall proxy, not accuracy*), **`hallucination_count=0`**, `drug_interaction_check=4/4` *(proves deterministic pipeline wiring, not live LLM weights)* |
| **Live Groq Spot Check (`5` synthetic cases, `2026-12-31`)** | `cd backend && python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider groq --limit 5 --delay-seconds 7 --out evals/real_run_2026-12-30.json` ([`real_run_2026-12-30.json`](backend/evals/real_run_2026-12-30.json)) | `code_precision=0.8333`, `code_recall=0.8333`, **`code_f1=0.8333`**, `category_f1=0.8333`, `exact_match_rate=0.60`, `soap_fact_coverage.overall=1.0` (*recall proxy*), **`hallucination_count=0`**, total LLM latency `p50=2704.0 ms` / `p95=4562.0 ms`, `15` Groq calls (`3.0` mean/case), **`3,532.8`** mean total tokens/case, confidence delta `+2.5` (`95.0` exact-match vs `92.5` non-exact) |
| **Live Acoustic WER (`faster-whisper` / Deepgram mic)** | — | **Not measured** (text-input evals report `0.0` WER on verbatim transcripts against `reference_transcript_text`) |
| **Clinical Diagnostic Accuracy / Time Saved** | — | **Not measured** (`gold` cases are author-created synthetic vignettes; `owner_reviewed_baseline` is currently `false`) |

### 3. Free-Tier Daily Ceilings

- **`~30` consultations/day per org** under `LLM_CALLS_PER_DAY=90` at `3` LLM calls per consultation (Scribe + Auditor + Billing; `~22/day` if Stage 0 Diarizer Refiner also runs), keeping a buffer under Groq Free's `100` RPD limit.
- **`60` audio minutes/day (`3,600` seconds) per org** (`AUDIO_MINUTES_PER_DAY=60`) across Deepgram streaming/tokens before returning HTTP `429` (`quota_exceeded`).
- See [`docs/QUOTA_MODEL.md`](docs/QUOTA_MODEL.md) and [`docs/FREE_TIERS.md`](docs/FREE_TIERS.md) for the full arithmetic.

---

## Multi-Agent Pipeline & Guardrails

| Stage | Component | Model / Rule Engine (Configurable via Env) | Behavior |
| --- | --- | --- | --- |
| **0 (Conditional)** | `DiarizerRefinerAgent` | `openai/gpt-oss-20b` (`LLM_MODEL_REFINER`) | Relabels fallback speaker segments; bypassed when `DEEPGRAM_API_KEY` is active |
| **1** | `ScribeAgent` | `openai/gpt-oss-120b` (`LLM_MODEL_SCRIBE`) | Generates structured SOAP fields; on total failure returns `soap=None` + bounded `failure_reason` (`llm_unavailable`, `llm_timeout`, `invalid_model_output`, `transcription_empty`) so raw errors are never saved as clinical notes |
| **2** | `AuditorAgent` | `openai/gpt-oss-20b` (`LLM_MODEL_AUDITOR`) | Produces safety flags & optional corrections; emits self-reported score (not calibrated accuracy) |
| **3** | `BillingAgent` | `openai/gpt-oss-20b` (`LLM_MODEL_BILLING`) | Extracts clinical intents and ICD-10-CM candidates checked against the `100`-code local table [`icd10_lookup.py`](backend/app/utils/icd10_lookup.py) |
| **Post** | `CuraSafety` & `fhir_bridge` | Regex PII + `12` interaction pairs / `10` dosage ranges | Flags critical terms & drug interactions in [`drug_safety.py`](backend/app/services/drug_safety.py) and builds an FHIR R4 transaction `Bundle` |

---

## Tech Stack

- **Frontend:** Next.js 14 (App Router), TypeScript, Tailwind CSS (deployed on Vercel Hobby).
- **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic v2 (`pydantic-settings`), LangChain (`langchain-groq`), PyJWT + `passlib[bcrypt]`, SQLAlchemy 2.0, `psycopg2-binary`, Alembic, `httpx`, `websockets`, `sentry-sdk[fastapi]`.
- **Speech-to-Text:** Deepgram Cloud WebSocket (`nova-2`) with local `faster-whisper` (`small`, CPU `int8`) fallback.
- **Database & Storage:** Supabase PostgreSQL (Supavisor transaction pooler `6543` runtime / direct `5432` Alembic migrations) + Supabase Storage (`audio-recordings` bucket).
- **Rate Limiting & Quotas:** Upstash Redis REST (`EVAL` Lua sliding windows & UTC daily counters) with automatic process-local memory fallback.

---

## Local Quick Start

### Prerequisites
- Python `3.11+` and Node.js `18+`
- Docker Desktop (for local `postgres:16-alpine`) or a Supabase PostgreSQL project
- Groq API key ([`console.groq.com`](https://console.groq.com))
- Deepgram API key ([`console.deepgram.com`](https://console.deepgram.com)) — optional; falls back to local CPU `faster-whisper` when unset

### 1. Configure Environment & Start Local PostgreSQL
```bash
git clone https://github.com/SatyaPrakash252/Agent-CURA.git
cd Agent-CURA
cp .env.example .env
# Edit .env with GROQ_API_KEY, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY,
# strong JWT_SECRET_KEY (>=32 chars), strong ADMIN_PASSWORD, and DATABASE_URL / DIRECT_URL

docker compose up -d db
```

### 2. Install Dependencies & Run Alembic Migrations
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

pip install -r backend/requirements.txt -r backend/requirements-dev.txt
alembic -c backend/alembic.ini upgrade head
```

### 3. Start Backend & Frontend
```bash
# Terminal 1 — Backend (from backend/)
cd backend
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Terminal 2 — Frontend (from frontend/)
cd frontend
npm install
npm run dev
```
- Frontend: `http://localhost:3000`
- Local API Docs (`APP_ENV=development` only): `http://localhost:8000/docs`
- First-run admin login uses `ADMIN_USERNAME` (default `admin`) and your `ADMIN_PASSWORD` from `.env`, then requires an immediate password change via `/api/v1/auth/change-password`.

---

## Testing & Evaluation

```bash
# Code style & lint
ruff check backend
ruff format --check backend

# Full test suite (requires local Postgres via `docker compose up -d db`)
PYTHONPATH=backend pytest backend/tests -q --cov=backend/app --cov-fail-under=60 --cov-report=term-missing

# Offline evaluation regression suite (zero network / zero Groq quota)
cd backend
python -m evals.run_eval --gold evals/gold/consultations.jsonl --provider fake --out evals/last_run.json
```

---

## API Endpoints

| Method | Path | Auth & Limits | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/auth/login` | Public (`5/min`/user, `20/min`/IP, 5-fail lockout) | Authenticate and receive 60-min JWT + refresh token |
| `POST` | `/api/v1/auth/signup` | Invite code (`SIGNUP_INVITE_CODE`) required in prod | Register clinician account |
| `POST` | `/api/v1/auth/refresh` | Public refresh token | Rotate refresh token and issue fresh JWT pair |
| `POST` | `/api/v1/auth/logout` | Public refresh token | Revoke refresh token and audit-log logout |
| `POST` | `/api/v1/auth/change-password` | Bearer JWT (allowed with `must_change_password`) | Update password and revoke prior refresh tokens |
| `GET` | `/api/v1/auth/me` | Bearer JWT (allowed with `must_change_password`) | Return current user profile & `org_id` |
| `POST` | `/api/v1/consultation/start` | Bearer JWT | Initialize a synthetic consultation session ID |
| `POST` | `/api/v1/consultation/finalize` | Bearer JWT (`10/hr`/user, daily LLM quota check) | Enqueue idempotent (`Idempotency-Key`) job -> `202 Accepted` |
| `GET` | `/api/v1/consultation/` | Bearer JWT (`limit<=100`, `cursor`, `X-Next-Cursor`) | Paginated org-scoped consultation list |
| `GET` | `/api/v1/consultation/{session_id}` | Bearer JWT (org-scoped) | Poll job status, normalized notes/codes/flags/intents |
| `GET` | `/api/v1/consultation/{session_id}/fhir` | Bearer JWT (org-scoped) | Fetch generated FHIR R4 bundle |
| `GET` | `/api/v1/consultation/stats/dashboard` | Bearer JWT (org-scoped) | Org-scoped counts & dashboard aggregates |
| `GET` | `/api/v1/patients/` | Bearer JWT (org-scoped) | List/search patients |
| `POST` | `/api/v1/patients/` | Bearer JWT (org-scoped) | Create patient record |
| `GET` | `/api/v1/patients/{patient_id}` | Bearer JWT (org-scoped) | Fetch patient details |
| `GET` | `/api/v1/patients/{patient_id}/history` | Bearer JWT (org-scoped) | Fetch consultation history for a patient |
| `POST` | `/api/v1/fhir/transmit/{session_id}` | Bearer JWT (org-scoped) | Record synthetic FHIR bundle transmission + audit event |
| `GET` | `/api/v1/transcribe/token` | Bearer JWT (`10/hr`/user, audio quota check) | Issue short-lived Deepgram client token (`503` on failure) |
| `POST` | `/api/v1/transcribe/upload-audio/{session_id}` | Bearer JWT (`audio/wav` or `audio/webm`, `25 MB` max) | Upload session audio to Supabase Storage |
| `WS` | `/ws/v1/audio/{session_id}?token=...` | JWT pre-`accept()` (`4401`), max `3` concurrent (`4429`) | Stream 16 kHz PCM audio (`25 MB` cap, `60` min/day Deepgram cap) |
| `GET` | `/api/v1/health` (`/api/health`) | Public | Dependency-free liveness probe |
| `GET` | `/api/v1/ready` | Public (`30s` cache) | Checks Postgres, Groq key, and Deepgram reachability |
| `GET` | `/api/v1/metrics` | Admin JWT (`require_role("admin")`) | In-process counters and stage duration stats |
| `GET` | `/api/v1/admin/quota` | Admin JWT (`require_role("admin")`) | Today's UTC LLM call & Deepgram audio usage |
| `POST` | `/internal/tick` | `X-Internal-Secret` (`6/min` cap) | Keepalive DB check + single pending job tick |
| `GET` / `DELETE` | `/api/v1/database/tables*` | Admin JWT (non-production only; `404` in prod) | Development database browser endpoints |

---

## Key Environment Variables

See [`.env.example`](.env.example) for the complete annotated template and [`docs/SETUP-MANUAL.md`](docs/SETUP-MANUAL.md) for console setup instructions.

| Variable | Purpose | Default / Example |
| --- | --- | --- |
| `APP_ENV` | Runtime mode (`development`, `test`, `production`) | `development` (`production` enforces strict secret/CORS guards & hides `/docs` + `/database`) |
| `GROQ_API_KEY`, `LLM_MODEL_*` | Groq auth + per-agent model overrides | `openai/gpt-oss-120b` (Scribe), `openai/gpt-oss-20b` (Auditor/Billing/Refiner) |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | Storage & server-only RLS-bypass key | Required (`anon` keys rejected at startup) |
| `DATABASE_URL`, `DIRECT_URL` | Postgres runtime pooler (`6543`) & Alembic (`5432`) | Local Docker Postgres in dev; Supabase URIs in prod |
| `DEEPGRAM_API_KEY` | Deepgram Cloud STT key | Optional (Whisper fallback when unset) |
| `JWT_SECRET_KEY`, `ADMIN_PASSWORD`, `SIGNUP_INVITE_CODE` | Auth signing, bootstrap admin, prod invite gate | Required; placeholder defaults fail production startup |
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Distributed sliding-window rate limits & daily quotas | Optional (in-memory fallback when unset/unreachable) |
| `LLM_CALLS_PER_DAY`, `AUDIO_MINUTES_PER_DAY` | Org daily quota caps ("money guard") | `90` calls/day, `60` min/day |
| `INTERNAL_TICK_SECRET`, `SENTRY_DSN` | Scheduled `/internal/tick` secret & optional Sentry | Disabled when unset |
| `CORS_ORIGINS`, `NEXT_PUBLIC_API_BASE_URL` | Allowed browser origins & frontend backend URL | `https://agent-cura.vercel.app` in prod |

---

## Documentation Index

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Component diagram, sync vs queued paths, state map, and worker limits
- [`docs/FREE_TIERS.md`](docs/FREE_TIERS.md) — Verified free-tier vendor limits and dates
- [`docs/QUOTA_MODEL.md`](docs/QUOTA_MODEL.md) — Per-consult usage, `30 consults/day` ceiling arithmetic, and bottlenecks
- [`docs/SECURITY.md`](docs/SECURITY.md) — Threat model, controls implemented, and deferred items
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md) — Outage playbooks, secret rotation, and manual Postgres backup/restore
- [`docs/EVALS.md`](docs/EVALS.md) — Synthetic evaluation metrics, limits, and regression harness
- [`docs/SETUP-MANUAL.md`](docs/SETUP-MANUAL.md) — Manual vendor console steps (Upstash, Render, Supabase, Sentry, GitHub)
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — "Needs money" items and upcoming engineering backlog
- [`docs/ADR/`](docs/ADR/) — Architecture Decision Records (`0001`–`0005`)

## License

For educational, research, and portfolio evaluation purposes only.
