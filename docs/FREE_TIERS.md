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

## Other Stack Services (Pending Re-Verification in Later Phases)

Baseline limits from the 2026-12-29 audit; each service below will be re-verified against its pricing page before provisioning or relying on it in code:

| Service | Baseline Free Tier (Audit 2026-12-29) | Re-verification Status |
| --- | --- | --- |
| GitHub Actions / CodeQL / Dependabot | Free on public repositories | Pending (Phase 6) |
| Supabase | 500 MB DB, 1 GB storage, pauses after 7 days low activity, no auto backups | Pending (Phase 1 / 3) |
| Render | Free web service: 750 instance hrs/mo, 15m idle spin-down, ephemeral disk, no cron/workers | Pending (Phase 1 / 4) |
| Deepgram | \$200 signup credit, no expiry, no card; overage is billed | Pending (Phase 1 / 8) |
| Upstash Redis | 250 MB, 500,000 commands/month, 1 database | Pending (Phase 8) |
| Sentry | Developer free plan: 1 user, 5,000 errors/month | Pending (Phase 7) |
| UptimeRobot / Better Stack | Free monitor, 5-minute interval | Pending (Phase 7) |
