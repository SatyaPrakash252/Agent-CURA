# ADR 0005 — In-Memory JWT Access Tokens & `localStorage` Refresh Tokens Across Split Origins

- **Date:** 2026-12-30
- **Status:** Accepted (Known Free-Tier Limitation)

## Context
The frontend is deployed on Vercel (`agent-cura.vercel.app`) and the backend runs on Render (`*.onrender.com`). Because they sit on different top-level sites (`vercel.app` vs `onrender.com` — both on the Public Suffix List) and CURA uses free tiers with no custom apex domain or reverse proxy unifying both under one origin, `SameSite=Lax` cookies are omitted on cross-site XHR/fetch requests and modern browsers progressively block third-party `SameSite=None` cookies.

## Decision
Do not introduce Supabase Auth browser sessions or proxy middleware yet. Authenticate browser clients directly against FastAPI JWT endpoints: store the short-lived (`60`-min) JWT access token strictly in React memory (`useAuth.tsx` / `authClient.ts`) and store the opaque rotatable `refresh_tokens` secret in `localStorage`, rotating on every `/auth/refresh` call with reuse detection (`revoked_at` invalidates all user tokens) and explicit `/auth/logout` revocation. Never expose Supabase keys in the browser.

## Consequences
- Works reliably across the free Vercel/Render split without paying for a unified domain proxy, while keeping `org_id` and `role` verified server-side.
- Refresh token in `localStorage` remains readable to same-origin XSS if a script injection bug occurred (short access-token lifetime and refresh reuse revocation limit replay damage; moving refresh tokens to `HttpOnly` first-party cookies under a shared custom domain is deferred in [ROADMAP.md](../ROADMAP.md)).
