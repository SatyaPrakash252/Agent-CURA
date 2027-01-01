# CURA Free-Tier Quota Model

CURA has no paid cost model because every component runs on `$0/month` free tiers (with zero credit cards required for hosting, database, cache, LLM, CI, or observability). Capacity is therefore governed by **daily and monthly quota arithmetic** rather than cloud spend.

---

## 1. Per-Consultation Resource Consumption

Each clinical consultation triggers the following free-tier calls:

| Step | Component | Requests / Units Consumed | Empirical Measurement |
| --- | --- | --- | --- |
| Live audio stream (optional) | Deepgram WebSocket (`/ws/v1/audio/{session_id}`) | `1` concurrent WS + `32,000` bytes/sec audio (`16 kHz * 16-bit mono`) | Hard-capped at `AUDIO_MINUTES_PER_DAY=60` (`3,600` sec/day/org) |
| Stage 0 (only when Deepgram absent & segments need relabeling) | Groq (`DiarizerRefinerAgent`, `openai/gpt-oss-20b`) | `0` or `1` LLM call | Bypassed when `DEEPGRAM_API_KEY` is configured |
| Stage 1 | Groq (`ScribeAgent`, `openai/gpt-oss-120b`) | `1` LLM call | Measured live mean across Stages 1–3 (`5` synthetic consults) below |
| Stage 2 | Groq (`AuditorAgent`, `openai/gpt-oss-20b`) | `1` LLM call | — |
| Stage 3 | Groq (`BillingAgent`, `openai/gpt-oss-20b`) | `1` LLM call | — |
| Rate-limit & quota accounting | Upstash Redis REST (`EVAL`) | `1` command per HTTP rate-limit/quota check | Sliding window + UTC midnight `EXPIREAT` |
| Persistence | Supabase PostgreSQL + Storage | Enqueue (`consultations` + `jobs`), worker completion (`5` normalized child tables), optional `.wav`/`.webm` upload | Indexed on `(org_id, created_at DESC)` |

### Empirical Groq Token Usage (Measured `2026-12-31`)

From [backend/evals/real_run_2026-12-30.json](../backend/evals/real_run_2026-12-30.json) across `5` synthetic gold consultations:

- **Total Groq calls:** `15` (`3.0` mean calls per consultation)
- **Total tokens:** `17,664` (`9,702` prompt + `7,962` completion)
- **Mean tokens per consultation:** **`3,532.8`** tokens (`1,940.4` prompt + `1,592.4` completion)
- **Observed max tokens in one synthetic case (`sore-throat-01`):** `4,724` tokens (`2,598` prompt + `2,126` completion)

*(Real clinical consultations longer than the synthetic vignettes will consume proportionally more prompt tokens.)*

---

## 2. Daily Consultation & Audio Arithmetic

### LLM Ceiling (Groq Free Plan: `100` RPD / `10` RPM / `8,000` TPM / `200,000` TPD per model)

1. **By configured quota guard (`LLM_CALLS_PER_DAY=90`):**
   - Typical path (Deepgram active, `3` calls/consult): `90 / 3 =` **`30 consultations/day`** per org (leaving a `10`-call headroom buffer below Groq's `100` RPD per model).
   - Fallback path (Diarizer Refiner also runs, `4` calls/consult): `90 / 4 =` **`22 consultations/day`**.
2. **By Groq `openai/gpt-oss-20b` per-model sharing (`100` RPD):**
   - Auditor + Billing both run on `openai/gpt-oss-20b` (`2` calls/consult). Even without the `90`-call global guard, `openai/gpt-oss-20b` alone hits `100 RPD` at **`50 consultations/day`** (or `33/day` when Diarizer Refiner also calls `20b`).
3. **By Groq `200,000` TPD token allowance:**
   - At the observed synthetic mean of `3,532.8` tokens/consultation across all stages, `200,000 / 3,532.8 ≈ 56` consultations/day if every call hit the same model; since `120b` (Scribe) and `20b` (Auditor + Billing) have separate `200k TPD` pools, request count (`90` calls/day → `30` consults/day) binds first.
4. **By Groq `8,000` TPM burst limit & single worker:**
   - The background worker processes jobs **sequentially** (`1` job at a time from `public.jobs`), naturally pacing Scribe + Auditor + Billing (`~2.7s` p50, `~4.6s` p95 total LLM latency in the 5-case live run) to avoid parallel `8,000 TPM` collisions.

### Audio Ceiling (`AUDIO_MINUTES_PER_DAY=60`)

- Audio streams are metered in `32,000`-byte seconds (`16 kHz × 16-bit mono PCM`).
- **`60` minutes/day = `3,600` seconds/day/org**, enforced before temporary token creation (`GET /api/v1/transcribe/token`), before opening a backend Deepgram WebSocket, and per second streamed (`429` `quota_exceeded` + `4429` WS close).
- Assuming average consultation audio of `5` minutes, `60` min/day supports `12` fully streamed 5-minute sessions/day (or `30` short `2`-minute sessions/day), preserving Deepgram's `$200` initial credit across hundreds of days and preventing unbudgeted billing if payment details are ever attached.

---

## 3. Storage & Monthly Free Ceilings

| Resource | Free Cap | Per-Unit Footprint | Approximate Capacity Before Cap |
| --- | --- | --- | --- |
| **Upstash Redis** | `500,000` cmds/mo (`~16,666`/day) | `1` Lua `EVAL` per HTTP IP/user check + per-route/quota checks (`~3–6` cmds per consult finalize + checks) | Thousands of consults/mo under typical demo load; bot floods capped at edge by `120` req/min/IP sliding window |
| **Supabase Storage** | `1 GB` | 5 min PCM/WAV (`16 kHz` 16-bit mono) ≈ `9.6 MB`; `5` min compressed WebM is smaller | `~104` uncompressed 5-minute WAV recordings (exceeding `1 GB` requires pruning old audio or upgrading) |
| **Supabase Postgres** | `500 MB` | Normalized consultation rows + ~15–20 KB FHIR/text per case | Tens of thousands of text consultations before `500 MB` |
| **Render Web Service** | `750` instance hrs/mo | `1` continuous service (`~744` hrs/31-day mo) | Exceeding `1` always-awake service exhausts `750` hrs mid-month |
| **Sentry Developer** | `5,000` errors/mo | `1` error event (traces `5%`) | Hard-dropped past `5,000` errors/mo; no billing |

---

## 4. What Breaks First as Usage Grows

Ordered from earliest to latest failure point under growing clinic or public-demo traffic:

1. **Daily Consultation Quota / Groq `100` RPD (`30` consultations/day):** Hitting `LLM_CALLS_PER_DAY=90` immediately rejects new `POST /api/v1/consultation/finalize` requests with HTTP `429 {"code": "quota_exceeded"}` until `00:00 UTC`.
2. **Groq `8,000` TPM / Render Single-Worker Queue Depth:** Heavy bursts of long transcripts stall behind the single-instance polling loop or trigger transient Groq `429` backoffs (`2s / 4s` retries) and open the 5-failure circuit breaker (`60s`).
3. **Render Cold Starts & Single-Worker Concurrency:** Without keepalive (`INTERNAL_TICK_SECRET` / UptimeRobot), idle spin-down adds a `~30–60s` (`26s` measured in `2026-12-29` baseline) startup delay; adding a second worker container breaks the `750`-hour workspace pool.
4. **Supabase `1 GB` Storage (WAV audio):** Retaining raw uncompressed `.wav` session audio fills `1 GB` after `~100` five-minute recordings.
5. **Upstash `500,000` Monthly Commands / Supabase `500 MB` DB:** Uncached high-frequency API polling or heavy bot traffic pushes Upstash commands first; rate-limiter error handling fails safe to process-local memory rather than taking down the API.
