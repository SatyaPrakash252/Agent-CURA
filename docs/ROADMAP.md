# CURA Roadmap & Deferred Capabilities

Items intentionally deferred either because they exceed `$0/month` free tiers ("needs money") or belong to upcoming product phases.

## Needs Money (Beyond Free-Tier Scope)

| Capability | Why Blocked on Free Tier | Notes |
| --- | --- | --- |
| **Dedicated Background Worker Service** | Render Free provides `750` instance hours/month per workspace; a second always-awake service doubles usage to `~1,488` hrs/mo and triggers suspension. | Enables horizontal web scaling without competing with `asyncio` worker loops. |
| **Managed Postgres Backups / PITR** | Supabase Free includes no automated daily backups or Point-in-Time Recovery (`$25+/mo` Pro plan). | Currently mitigated via manual `pg_dump` instructions in [RUNBOOK.md](RUNBOOK.md). |
| **Unified Custom Domain / Same-Site Reverse Proxy** | Required to serve Vercel frontend and Render backend under one origin so refresh tokens move from `localStorage` to `HttpOnly; SameSite=Lax` cookies cleanly ([ADR 0005](ADR/0005-jwt-memory-refresh-localstorage.md)). | Eliminates XSS readability of refresh tokens. |
| **Higher LLM Throughput (`>30` Consultations/Day)** | Groq Free limits models to `100` RPD, `10` RPM, `8,000` TPM; upgrading to Groq Developer/Enterprise or paid OpenAI/Anthropic tiers lifts `LLM_CALLS_PER_DAY=90`. | Required before any multi-clinician live pilot. |
| **Licensed Medical Terminologies & Clinical Validation** | Full ~70,000 ICD-10-CM, SNOMED CT, RxNorm drug databases, clinical studies, legal review, and HIPAA/DPDP vendor BAAs require funding. | Current lookups (`100` ICD-10 codes, `12` drug interaction pairs) are demo subsets only. |
| **Dedicated Managed Metrics / Tracing Stack** | Free tier lacks managed Prometheus/Grafana scraping hosts; CURA relies on JSON structured logs + Sentry Developer (`5k` errors/mo) + `/api/v1/metrics`. | Required for multi-instance telemetry aggregation. |

## Free-Tier Engineering Backlog (Upcoming)

- **Phase 10 — Clinician Sign-off & Frontend States:** `draft` -> `reviewed` -> `signed` workflow preserving immutable `source='model'` vs `source='clinician'` notes in `consultation_notes`, blocking FHIR transmission until signed, surfacing failed pipeline `failure_reason` + retry UX, reframing or removing raw LLM `confidence_score` percentage, and accessibility pass.
- **Weekly `pg_dump` GitHub Action Backup:** Scheduled free GitHub Actions workflow writing compressed `pg_dump` snapshots (synthetic/demo DB only) as workflow artifacts.
- **Optional Phase 11:** Local `locust` load test against `FakeProvider` (`20` concurrent consultations) and weekly scheduled live eval GitHub Action.
