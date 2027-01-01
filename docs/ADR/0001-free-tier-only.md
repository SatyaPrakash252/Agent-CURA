# ADR 0001 — Strict Free-Tier-Only Infrastructure

- **Date:** 2026-12-29 (verified 2027-01-02)
- **Status:** Accepted

## Context
CURA is built and operated by a student owner with a `$0` infrastructure budget. Several cloud services require credit cards or convert silent usage spikes into invoices (notably dedicated background workers, managed Redis brokers, and pay-as-you-go STT streaming).

## Decision
Restrict every runtime, storage, CI, monitoring, and security dependency to published `$0/month` free tiers (Render Free web service, Vercel Hobby, Supabase Free, Groq Free, Upstash Redis Free, Sentry Developer, UptimeRobot Free, GitHub Actions/CodeQL/Dependabot on a public repository). Enforce hard daily quotas (`LLM_CALLS_PER_DAY=90`, `AUDIO_MINUTES_PER_DAY=60`) on Deepgram's `$200` signup credit so software bugs cannot trigger real invoices. Move capabilities that require paid plans into [ROADMAP.md](../ROADMAP.md) rather than provisioning paid add-ons.

## Consequences
- Zero monthly hosting bill.
- Capacity is hard-capped at `~30 consultations/day` and `60` Deepgram audio minutes/day per org, with single-instance execution and `~30-60s` Render cold starts when keepalive is paused.
