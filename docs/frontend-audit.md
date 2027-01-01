# CURA Frontend Audit & Baseline (`Phase 0`)

**Branch:** `frontend-phase-0-audit` (from `master` @ `1696052`)
**Audit Date:** `2027-01-02`
**Scope:** Complete read of `frontend/` (43 files in `src/` plus 8 root/config/public files) with **zero visual or runtime changes**.

---

## 1. Three Worst Findings

1. **No Public `/` Product Experience & Broken Accessibility/Assets on First Paint:** Every route—including `/` and `/consultation`—is wrapped in `AuthWrapper` (`src/app/layout.tsx:31`), which blocks SSR output behind a client-side `AuthProvider` spinner and renders a centered dark `LoginPage` with **no `<main>` landmark**, **missing icons (`/favicon.ico` and `/icon-192.png` both HTTP `404`)**, third-party CSS `@import url(...)` font blocking (`Inter` + `JetBrains Mono`), and **failing WCAG 2.1 contrast** (`#52525b` at `2.57:1`, `#71717a` at `4.11:1`, and `#6366f1` at `4.45:1` on `#09090b`). Combined, mobile LCP measures **2,866 ms** on `/` (`2.9s`) and **2,703 ms** on `/consultation` (`2.7s`), failing both our `<= 2.0s` target and the `2.5s` web.dev Good threshold before authentication even occurs.
2. **Design & UI Sprawl (`44` Hex Colors, `7` Border Radii, `20+` Font Sizes, Neon Shield/Orb Theater, and Broken `390px` Mobile Views):** The codebase has no cohesive token discipline: `44` literal hex colors, `39` `rgba()` strings, `50` `#6366f1`/`indigo-*` hits, `34` `rounded-xl/2xl/full` hits, `27` emojis (including inside status icons, SOAP labels, nav arrays, and toast/button text), `6` `backdrop-blur` layers, a pulsing purple SVG shield (`MedicalAgentLogo.tsx`), and a `230x230` radial holographic orb canvas (`ClinicalAgentOrb.tsx`). Visually at `390px`, **`/history` overflows horizontally (`scrollWidth = 506px` vs `390px`, cutting off the fixed top header)**, **`/` Recent Consultations table clips `CONFIDENCE` (`CONFIDEN…`)**, **`/database` clips `CONTACT`**, and **`/consultation` clips the `Locale` select box (`Auto-Detec…`)**.
3. **Disjointed Toolchain, Dead Code, and Backend Drift:** `npm run lint` (`next lint`) fails to run non-interactively because **no `.eslintrc.*` config exists** in `frontend/`. Six files in `src/` are unused dead modules (`SessionControls.tsx`, `StatusBar.tsx`, `PatientCard.tsx`, `useApi.ts`, `useOfflineCache.ts`, `piiMasker.ts`), `lib/api.ts:132` points at a nonexistent `/api/patients/{id}/consultations` URL instead of `/history`, `Sidebar.tsx` links non-admins to `/database` (disabled with `404` in production), `Header.tsx` hardcodes avatar initial `D`, and `generateReport.ts` / `Sidebar.tsx` / `database/page.tsx` still display stale pre-hardening claims (`Llama 3.3 70B`, `SQLite / Supabase Fallback`).

---

## 2. Discrepancies Between Build Brief Section 1 and Actual Repository (`master` @ `1696052`)

Per Section 1 ("If something here disagrees with the repo, the repo wins"), these concrete differences exist between the brief and the current repo after backend Phases 0–9:

| Area | Brief Section 1 Statement | Actual Ground Truth in Repo (`master` @ `1696052`) | Impact on Rebuild Plan |
| --- | --- | --- | --- |
| **Routes (`/dashboard` vs `/`)** | Names `src/app/dashboard` and route `/dashboard` | **No `src/app/dashboard` exists.** `/` (`src/app/page.tsx`) is currently the Dashboard (behind `AuthWrapper`); `GET /dashboard` returns **`404`**. | Phase 3 puts the public 6-section Instrument marketing page on `/`; Phase 5 creates `/dashboard` for authenticated clinicians and preserves all 6 app routes. |
| **LLM Pipeline Models** | Lists `Llama 3.3 70B` (Scribe) and `Llama 3.1 8B` (Auditor/Billing/Diarizer) | Groq moved those models to Enterprise-only (`404`). Backend Phase 0 switched to **`openai/gpt-oss-120b`** (Scribe) and **`openai/gpt-oss-20b`** (Auditor, Billing, Diarizer Refiner). | Phase 3 marketing copy & Phase 6 PDF export (`generateReport.ts:275`, which still hardcodes `"Groq Llama 3.3 70B"`) must reflect actual `gpt-oss` models. |
| **Storage Architecture** | Mentions `"self-healing fallback to local SQLite (cura_local.db)"` | Backend Phase 3 **deleted `cura_local.db` and SQLite fallback completely**. Backend uses **Supabase PostgreSQL + Alembic** with normalized tables and `DatabaseUnavailable` (`503`). | Update stale copy in `Sidebar.tsx:66` and `database/page.tsx:151`; surface DB unavailability honestly instead of claiming SQLite fallback. |
| **Rate Limits, Quotas & Auth Endpoints** | Mentions `"per-IP rate limiting at 30 req/min"` and omits `/auth/refresh`, `/auth/logout`, `/auth/change-password`, `/transcribe/token`, `/ready` | Backend Phases 1–8 enforce **Upstash Redis sliding windows** (`5/min` login/user, `20/min` login/IP, `10/hr` finalize & token, `60/min` API/user, `120/min` API/IP, `3` WS/user) + **daily org quotas** (`LLM_CALLS_PER_DAY=90`, `AUDIO_MINUTES_PER_DAY=60`), token rotation, `must_change_password`, invite-only prod signup, and `/api/v1/ready`. `frontend/src/hooks/useAuth.tsx` & `lib/authClient.ts` already implement refresh rotation & forced password change. | Keep `authClient.ts` + `useAuth.tsx` token rotation/invite/password-change flows intact; handle `429 quota_exceeded` and cold-start `/ready` cleanly in UI. |
| **Consultation Finalize Contract** | Describes finalize as standard request without mentioning async `202` queue | Backend Phase 4 made `POST /api/v1/consultation/finalize` asynchronous (`Idempotency-Key` -> **`202 Accepted`** `{job_id, status_url}` + polling `GET /api/v1/consultation/{id}` + `status=failed` + `failure_reason`). `frontend/src/app/consultation/page.tsx` & `types/index.ts` already support this. | Preserve `Idempotency-Key`, `202` polling, `FAILURE_REASON_MESSAGES`, and Retry Finalize behavior in Phase 6 while removing the fake 3-second blind timer UI theater where real polling applies. |
| **Visual Mark & Audio Visualizer** | Mentions `"glowing metallic SVG logo in public/"` and `"canvas waveform equaliser"` | Logo is a React SVG component at `src/components/ui/MedicalAgentLogo.tsx` (`public/` only has `manifest.json`), and audio UI is `src/components/consultation/ClinicalAgentOrb.tsx` (radial frequency orb). | Replace both cleanly in Phases 2 and 6 with the Instrument typographic wordmark (`CURA`) and a 12-bar `scaleY()` DOM level meter (`Meter.tsx`). |
| **`/database` Route & CI State** | Treats `/database` as always active; notes backend CI may be red | Backend `ci`, `codeql`, and `keepalive` on `master` (`1696052`) are all **`success`**. However, `/api/v1/database/*` is **admin-only and disabled (`404`) when `APP_ENV=production`**, while `/patients` API in `lib/api.ts:132` has a broken path (`/consultations` instead of `/history`). | Hide `/database` in nav when role !== `admin` or prod returns 404, handle 404 cleanly on `/database`, and fix or delete unused `lib/api.ts` drift. Add ESLint config + frontend CI check in future phases. |

---

## 3. Repository CI & Toolchain Baseline

- **Backend CI (`master` @ `1696052`):**
  - `ci` run `53189001629` — **`success`**
  - `codeql` run `53189001520` — **`success`**
  - `keepalive` run `53184365881` (`f33eae4`) — **`success`**
- **Frontend Build (`$env:NEXT_PUBLIC_API_BASE_URL="http://localhost:8000"; npm --prefix frontend run build`):** **Succeeded** cleanly (`Next.js 14.2.35`).
- **Frontend Lint (`npm --prefix frontend run lint`):** **Blocked interactive prompt** (`? How would you like to configure ESLint?`) — no `.eslintrc.json` exists in `frontend/`. Must be configured cleanly in Phase 1 before lint becomes a blocking gate.
- **Live Site Check:** `https://agent-cura.vercel.app/` returned HTTP **`200`** (`2027-01-02`).

### First-Load JS Breakdown (`next build`)

| Route | Route Size | First Load JS | Budget Target (`<= 130 kB`) |
| --- | --- | --- | --- |
| `/` | `4.36 kB` | `101 kB` | Inside size cap today, *only* because `/` currently renders just `LoginPage`; Phase 3 replaces `/` cleanly |
| `/consultation` | `20.1 kB` | `108 kB` | Under `130 kB`, but dynamic `jspdf` chunk loads on export; `AuthWrapper` & `Sidebar` inflate shared bundle |
| `/database` | `7.33 kB` | `94.9 kB` | Shared `87.5 kB` |
| `/history` | `3.37 kB` | `90.9 kB` | Shared `87.5 kB` |
| `/login` | `173 B` | `92.2 kB` | Tiny route because `<LoginPage>` is statically bundled inside `AuthWrapper` -> `layout.tsx` on **every** page |
| `/patients` | `3.9 kB` | `91.4 kB` | Shared `87.5 kB` |
| **Shared JS across all routes** | — | **`87.5 kB`** | (`117-*.js` `31.7 kB` + `fd9d1056-*.js` `53.6 kB` + `2.16 kB`) |

---

## 4. Lighthouse Mobile Baseline & Playwright Verification

Captured against local `next build && next start` (`http://127.0.0.1:3099`, headless Chrome, Lighthouse simulated Slow 4G + 4× CPU throttling, `3` runs each, median taken by Performance score / LCP). Note: without an active browser session token, `AuthWrapper` causes both `/` and `/consultation` to render `LoginPage`.

### Lighthouse Mobile (3-Run Median)

| Route | Performance (Target `>=90`) | A11y (Target `100`) | Best Practices (Target `100`) | SEO (Target `100`) | LCP (Target `<=2.0s`) | CLS (Target `<=0.02`) | TBT (Target `<=150ms`) | TTFB (Target `<=500ms`) | Total Transfer | Median JSON |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `/` (all 3 runs: `93, 96, 95`) | **`95`** | **`93`** (FAIL) | **`96`** (FAIL) | `100` | **`2,866 ms`** (**FAIL**) | `0.0002` | `61 ms` | `2 ms` | `177 KB` | [lighthouse-root-mobile.json](baseline/lighthouse-root-mobile.json) |
| `/consultation` (all 3 runs: `93, 96, 96`) | **`96`** | **`93`** (FAIL) | **`96`** (FAIL) | `100` | **`2,703 ms`** (**FAIL**) | `0.0002` | `34 ms` | `3 ms` | `193 KB` | [lighthouse-consultation-mobile.json](baseline/lighthouse-consultation-mobile.json) |

**Exact failing Lighthouse audits on `/` and `/consultation`:**
- `color-contrast` (`score: 0`):
  - `p.text-[13px]` subtitle `#52525b` on `#09090b` (**2.57:1**, needs >= 4.5:1)
  - `label.label` `#71717a` on `#09090b` (**4.11:1**, needs >= 4.5:1)
  - `button.text-[#6366f1]` toggle link on `#09090b` (**4.45:1**, needs >= 4.5:1)
- `landmark-one-main` (`score: 0`): Document has no `<main>` landmark when unauthenticated (`AuthWrapper` renders `<LoginPage>` above `<div className="flex min-h-screen"><main>...</main></div>`).
- `errors-in-console` (`score: 0`): HTTP `404` for `/favicon.ico` and `/icon-192.png` referenced in `layout.tsx` and `manifest.json`.
- `largest-contentful-paint`: `2.7–2.9s` caused by blocking Google Fonts `@import` in `globals.css` (`Inter` + `JetBrains Mono`) and client-side hydration behind `AuthWrapper` before paint.

### Playwright Captures (`390x844` & `1440x900`)

Unauthenticated routes captured directly; authenticated screens rendered with mocked synthetic non-PHI `/api/v1/*` fixtures (`Dr. Arjun Verma`, `PAT-DEMO-01/02`) to verify real layout behavior.

| Route & State | `390px` Horizontal Overflow | `1440px` Horizontal Overflow | Visual / Console Defects Observed in Screenshots | Screenshots |
| --- | --- | --- | --- | --- |
| `/` (unauth) | `390px` (none) | `1440px` (none) | Renders dark login card instead of product page; missing `<main>`, contrast failures, `/favicon.ico` + `/icon-192.png` `404`s | [390](baseline/root-unauth-390.png), [1440](baseline/root-unauth-1440.png) |
| `/login` | `390px` (none) | `1440px` (none) | Purple glow shield + frosted-blur card + gradient button + `rounded-full` pulse badge + failing grey contrast | [390](baseline/login-390.png), [1440](baseline/login-1440.png) |
| `/` (auth dashboard) | `390px` (none reported, inner column clipped) | `1440px` (none) | At `390px`, `CONFIDENCE` header clips to `CONFIDEN` and `PAT-DEMO-01` wraps onto 3 vertical lines; emojis (`🩺`, `💳`) in hero; hardcoded `D` avatar in top header; card grid instead of Instrument layout | [390](baseline/root-auth-390.png), [1440](baseline/root-auth-1440.png) |
| `/dashboard` | — (`404`) | — (`404`) | **Route does not exist** | — |
| `/consultation` (auth) | `390px` (none) | `1440px` (none) | Massive `230x230` glowing shield orb (`ClinicalAgentOrb`) dominates fold; `390px` clips `Auto-Detec…` select box & jams `AGENT SYSTEM: STANDBY SYS_VER_2.0.0`; `New Patient` / `Choose Registered` wraps onto 2 lines; `1440px` still hides SOAP/ICD/FHIR behind tab switch | [390](baseline/consultation-390.png), [1440](baseline/consultation-1440.png) |
| `/patients` (auth) | `390px` (none) | `1440px` (none) | Multi-line wrapped ID `PAT-DEMO-01/02` at `390px`; `#161618` hardcoded row hover mismatches dark tokens | [390](baseline/patients-390.png), [1440](baseline/patients-1440.png) |
| `/history` (auth) | **`506px` (> `390px`, FAIL)** | `1440px` (none) | **116px horizontal overflow at `390px`**: top fixed header stops at `390px` while row flex container forces `506px` page width; confidence badges wrap/squeeze awkwardly | [390](baseline/history-390.png), [1440](baseline/history-1440.png) |
| `/database` (auth) | `390px` (none, table scrolls) | `1440px` (none) | `CONTACT` header clipped inside scrollable box at `390px`; claims `"SQLite / Supabase Fallback"` in fallback text; `🖥️` and `⚠️` emojis; exposed in nav regardless of role/environment | [390](baseline/database-390.png), [1440](baseline/database-1440.png) |

---

## 5. Static Audit: Tailwind Class Families, Colors, Radii, Fonts & Banned Patterns

Scanned across all **43 files** in `frontend/src/`:

- **Top Tailwind Class Families (count):** `text-` (`702`), `bg-` (`266`), `font-` (`191`), `border-` (`158`), `py-` (`150`), `px-` (`147`), `w-` (`111`), `rounded-` (`96`), `h-` (`88`), `gap-` (`81`), `animate-` (`52`), `flex-` (`46`), `tracking-` (`44`), `space-` (`36`), `p-` (`35`), `shadow-` (`23`), `grid-` (`17`), `max-w-` (`16`), `to-` (`14`), `leading-` (`10`), `mx-` (`8`), `min-h-` (`7`), `from-` (`7`), `backdrop-` (`5`), `via-` (`1`).
- **44 Hex Colors in `src/`:** `#6366f1` (`57`), `#10b981` (`31`), `#52525b` (`26`), `#71717a` (`22`), `#a1a1aa` (`18`), `#f87171` (`15`), `#555` (`14`), `#09090b` (`11`), `#8b5cf6` (`11`), `#22d3ee` (`7`), `#3f3f46` (`6`), `#27272a` (`6`), `#444` (`5`), `#888` (`5`), `#34d399` (`4`), `#818cf8` (`4`), `#5558e6` (`4`), `#111113` (`3`), `#18181b` (`3`), `#00d4ff` (`3`), `#f59e0b` (`3`), `#d4d4d8` (`2`), `#fff` (`2`), `#1c1c1f` (`2`), `#fafafa` (`2`), `#fbbf24` (`2`), `#ffffff` (`2`), `#0a0a0b` (`2`), `#7c4ee6` (`2`), `#4f46e5` (`2`), `#f4f4f6` (`1`), `#f9f9fb` (`1`), `#ececee` (`1`), `#161618` (`1`), `#d946ef` (`1`), `#0a1628` (`1`), `#111d32` (`1`), `#1a2940` (`1`), `#1e3a5f` (`1`), `#ef4444` (`1`), `#e2e8f0` (`1`), `#94a3b8` (`1`), `#64748b` (`1`), `#3b82f6` (`1`), plus **39 `rgba()` expressions** (`tailwind.config.ts`, `globals.css`, `ClinicalAgentOrb.tsx`, `Toast.tsx`, etc.).
- **7 Border Radii Scales:** `rounded-md` (`32`), `rounded-lg` (`27`), `rounded` (`23`), `rounded-full` (`16`), `rounded-xl` (`15`), `rounded-sm` (`3`), `rounded-2xl` (`3`).
- **20+ Arbitrary Text Sizes:** `text-[8px]`, `9px`, `10px`, `10.5px`, `11px`, `11.5px`, `12px`, `12.5px`, `13px`, `13.5px`, `14px`, `14.5px`, `15px`, `17px`, `text-sm`, `text-2xl`, `text-3xl`.
- **Fonts:** External `@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap')` and `JetBrains+Mono:wght@400;500` in `globals.css:1-2` (render-blocking, not `next/font`).
- **Section 2.7 Grep Gate Baseline Hits:**
  - `tw3_indigo_defaults`: **`50`** hits
  - `rounded_xl_full`: **`34`** hits
  - `uppercase`: **`32`** hits (labels, section headers, buttons, table headers)
  - `emoji`: **`27`** hits (`constants.ts`, `consultation/page.tsx`, `database/page.tsx`, `page.tsx`, `Header.tsx`, `Toast.tsx`)
  - `animate_utils`: **`22`** hits (`animate-in`, `animate-fadeIn`)
  - `backdrop_blur`: **`6`** hits (`Header.tsx`, `Toast.tsx`, `ClinicalAgentOrb.tsx`, `login/page.tsx`, `consultation/page.tsx`)
  - `gradients`: **`5`** hits (`login/page.tsx`, `AudioRecorder.tsx`, `ClinicalAgentOrb.tsx`)
  - `lucide`: **`0`** hits | `banned_adj`: **`0`** hits

---

## 6. Section 10 Reference Decisions (What We Take Into Phases 1–8)

| Reference Site | Concrete Decision Adopted for CURA ("The Instrument") |
| --- | --- |
| **Linear** (`linear.app`) | Zero-gradient monochrome precision; two font weights only (`400`, `500` — never bold/heavy); tight negative tracking on headings (`-0.025em` to `-0.03em`); right-hand hero renders real DOM product components instead of screenshots. |
| **Stripe** (`stripe.com`) | Crisp hairline structural grid instead of card shadows; live quantitative figure and code/telemetry tables carrying authority in the layout with restrained palette discipline. |
| **Resend** (`resend.com`) | Unapologetic typographic hierarchy carrying sparse, quiet negative space so one deliberate contrast decision does the work without background noise. |
| **Abridge** (`abridge.com`) | Clinical warm-neutral ground (`#F4F3EF` paper + white `#FFFFFF` working surfaces + deep neutral `#131614` ink) paired with a single red-orange/oxide `#9B2C1F` signal and combined sans + serif + mono editorial/product voice. |
| **Heidi Health** (`heidihealth.com`) | Clinical confidence without startup clichés: interactive transcript/workspace controls and one deliberate dark full-bleed contrast band (`#131614`) rather than dark mode as a default theme. |
| **Granola** (`granola.ai`) | Tight 68px display / ~0.98–1.0 line-height scale coupled with ~16px neutral UI voice and crisp `13px` tabular monospace timestamps/metadata on transcript turns. |
| **Vercel** (`vercel.com`) | Strict grayscale workspace chrome (`Sidebar` -> minimal top rail) where color (`#9B2C1F` oxide accent) appears **exclusively** when real output requires human clinical review. |

---

## 7. Complete File Inventory & Rebuild Touch Plan

Every file currently inside `frontend/` (`43` in `src/`, `8` config/root/public):

### Root, Config & Public (`8` files)
- `frontend/package.json` — Phase 1/2/4/8: add `.eslintrc.json`/dev deps as approved (record `LICENSES.md` first), install `three` dynamically if approved in Phase 4. Keep `jspdf`, `next`, `react`, `tailwindcss`.
- `frontend/package-lock.json` — Lockfile updates matching `package.json`.
- `frontend/next.config.js` — Phase 1: move to `next.config.mjs` (or configure clean `images`, experimental View Transitions check behind feature detection).
- `frontend/tailwind.config.ts` — **Phase 1 Rewrite:** replace all default/indigo/glow/pulse extensions with CSS-variable token references (`paper`, `surface`, `ink`, `rule`, `accent`) so off-palette classes like `bg-indigo-500` fail to compile.
- `frontend/tsconfig.json` — Verify paths (`@/*`) and strict mode cleanly after deleting dead files.
- `frontend/tsconfig.tsbuildinfo` — Delete tracked build artifact (should not bloat diffs; ignore/clean).
- `frontend/postcss.config.js`, `frontend/vercel.json`, `frontend/Dockerfile`, `frontend/.prettierrc` — **Keep unchanged** (deployment/build contract).
- `frontend/public/manifest.json` — Phase 1/5: align `background_color` (`#F4F3EF`), `theme_color` (`#131614`), clean description (no `"AI-powered"`), and add real SVG/PNG icons (`icon-192.png`, `icon-512.png`, `favicon.ico`) so 404 console errors drop to zero.

### Styles, Layout, Types & Core Libs (`10` files)
- `frontend/src/styles/tokens.css` — **Phase 1 New:** canonical design tokens (Section 2.2–2.4 & 4.2 type scale, 6+1 colors, 4/8/12/16/24/32/48/64/96/128 spacing, 0/2px radius, durations, easings).
- `frontend/src/app/globals.css` — **Phase 1 Rewrite:** remove `@import url(...)`, gradients, shimmer/orbit/neural-pulse animations, multi-theme hacks, and `backdrop-blur`; wire `tokens.css`, tabular numbers, `text-wrap`, `:focus-visible`, and `prefers-reduced-motion` contract.
- `frontend/src/app/layout.tsx` — **Phase 1 Rewrite:** wire self-hosted `next/font/google` (`Instrument_Sans`, `Source_Serif_4`, `IBM_Plex_Mono`), remove blanket `AuthWrapper`/`Sidebar`/`Header` lock from public `/` so marketing page renders server-side cleanly with valid `<main>` landmark.
- `frontend/src/types/index.ts` — **Audit / Phase 5–6 Extend:** add optional stage timing / job metadata fields matching backend while remaining backward-compatible.
- `frontend/src/lib/constants.ts` — **Phase 1–5 Cleanup:** remove unused `Colors`, emoji `StatusIcons`, emoji `SOAPSections`, emoji `NavItems`; enforce explicit `NEXT_PUBLIC_API_BASE_URL` awareness cleanly with safe dev fallback docs.
- `frontend/src/lib/authClient.ts` — **Keep behavior intact.**
- `frontend/src/lib/api.ts` — **Phase 5 Fix/Cleanup:** fix stale `/api/patients/${patientId}/consultations` bug to `/api/patients/${patientId}/history` or consolidate typed helpers used by routes cleanly.
- `frontend/src/lib/generateReport.ts` — **Phase 6 Update:** remove stale `"Groq Llama 3.3 70B"` & indigo pill styling in generated PDF; align header/disclaimer with factual pipeline metadata.
- `frontend/src/lib/offlineDb.ts` & `frontend/src/lib/piiMasker.ts` — **Phase 5 Evaluate/Clean:** `piiMasker.ts` and `useOfflineCache.ts`/`offlineDb.ts` are currently dead/unused in UI; either wire accessible `[redacted: ...]` wording cleanly or delete dead abstractions cleanly without breaking contracts.

### Hooks (`6` files)
- `frontend/src/hooks/useAuth.tsx` — **Keep auth & token rotation flow intact.**
- `frontend/src/hooks/useAudioRecorder.ts` — **Phase 2/6 Update:** expose clean 12-bar RMS/frequency level buckets (`number[]`) for DOM `scaleY()` `<Meter>` while preserving exact 16 kHz PCM AudioWorklet streaming and WAV recording upload.
- `frontend/src/hooks/useWebSocket.ts` — **Keep WS protocol (`?token=`, Deepgram temp token fallback, heartbeat pong, 4401 handling) intact**; add clean cold-start/retry status messaging helper if needed.
- `frontend/src/hooks/useToast.ts` — **Keep / adapt** for non-emoji Instrument notifications.
- `frontend/src/hooks/useApi.ts`, `frontend/src/hooks/useOfflineCache.ts` — Currently **unused dead files**; remove or consolidate cleanly in Phase 5.

### UI & Layout Components (`11` files)
- `frontend/src/components/ui/MedicalAgentLogo.tsx` — **Phase 2 Delete** (Banned #20 glowing shield); replace with clean typographic wordmark component `"CURA"`.
- `frontend/src/components/ui/Button.tsx` — **Phase 2 Rewrite** (ink primary, crisp outline secondary, oxide accent danger only for destructive/review, 44px touch targets, 90ms press state).
- `frontend/src/components/ui/Badge.tsx`, `Card.tsx`, `Loader.tsx`, `Modal.tsx`, `Toast.tsx` — **Phase 2 Replace/Rewrite:** remove rounded cards/pills/blur/emoji; build `TextField.tsx`, `Field.tsx`, `Rule.tsx`, `StatusChip.tsx`, `Table.tsx`, `Dialog.tsx`, `Toast.tsx`, `Meter.tsx`, `CopyButton.tsx` + `src/components/icons/*.svg.tsx` (6 hand-drawn 1.5px stroke icons).
- `frontend/src/components/layout/AuthWrapper.tsx` — **Phase 5 Refactor:** wrap `(app)` route group rather than `RootLayout`, so `/` and `/login` render directly with SSR `<main>` landmarks and zero cold splash blocker.
- `frontend/src/components/layout/Header.tsx`, `Sidebar.tsx`, `StatusBar.tsx` — **Phase 5 Replace/Delete:** replace fixed sidebar + floating blurred header + dead `StatusBar` with a single sticky top Instrument rail (wordmark, 5–6 routes, user identity/sign-out, consistent help affordance, cold-start `/ready` indicator; remove misleading SQLite claim).

### Consultation, Clinical & Patient Components (`11` files)
- `frontend/src/components/consultation/ClinicalAgentOrb.tsx` — **Phase 6 Delete** (Banned #12 radial orb + cyber grid).
- `frontend/src/components/consultation/AudioRecorder.tsx` — **Phase 6 Rewrite:** use clean DOM 12-bar `<Meter>`, explicit permission/WS/STT telemetry readout, accessible start/stop control, and Render cold-start feedback.
- `frontend/src/components/consultation/LiveTranscript.tsx` — **Phase 6 Rewrite:** `<ol>` + `<li>` semantic turns with `<strong>` speaker toggle button, `<time>` metadata, inline edit, and 2px focus/hover left rule.
- `frontend/src/components/consultation/SpeakerLabels.tsx` — **Phase 6 Rewrite:** square hairline speaker count strip.
- `frontend/src/components/consultation/SessionControls.tsx` — Unused duplicate of inline controls in `consultation/page.tsx`; **delete or adopt cleanly in Phase 6**.
- `frontend/src/components/clinical/SOAPNote.tsx` — **Phase 6 Rewrite:** 4 `<section aria-labelledby>` blocks, remove `DEMO_SOAP` auto-illusion in clinical flow or mark explicitly, re-frame/de-emphasize uncalibrated `confidence_score`, `CopyButton` per section.
- `frontend/src/components/clinical/BillingCodes.tsx` — **Phase 6 Rewrite:** real semantic `<table>` with `<caption>`, `<th scope="col">`, monospace code column, tabular figures, `CopyButton`.
- `frontend/src/components/clinical/SafetyAlerts.tsx` — **Phase 6 Rewrite:** `#9B2C1F` rule + warning triangle SVG + literal `"Requires review"` words (`requires_review`), never green badge/pulse fluff.
- `frontend/src/components/clinical/FHIRActions.tsx` — **Phase 6 Rewrite:** semantic intent table + `<pre><code>` FHIR bundle viewer + copy button; clean transmit states.
- `frontend/src/components/patients/PatientList.tsx`, `PatientCard.tsx` — **Phase 5 Rewrite / Delete:** remove `DEMO_PATIENTS` masquerading on empty real DB views; use unified responsive `<Table>` (fixing mobile overflow); remove unused `PatientCard.tsx`.

### Routes (`6` existing + `1` new `/dashboard` in Phase 5)
- `frontend/src/app/page.tsx` — **Phase 3 Rewrite:** public 6-section Instrument marketing page (`Hero` + live DOM transcript preview -> `The Ribbon` -> `Pipeline` table -> `Evidence` -> `Limits` -> `Footer`).
- `frontend/src/app/(app)/dashboard/page.tsx` — **Phase 5 New:** authenticated clinical overview (`/dashboard`) relocated out of `/`.
- `frontend/src/app/(app)/consultation/page.tsx` — **Phase 6 Rewrite:** single continuous readable workflow (`Recording & Meter -> Live Transcript <ol> + Swap Speakers -> SOAPNote -> SafetyAlerts -> BillingCodes <table> -> FHIRActions <pre><code>`), `aria-live="polite"` pipeline status, Render cold-start feedback, `320px`-safe responsive grid.
- `frontend/src/app/(app)/patients/page.tsx` — **Phase 5 Rewrite:** searchable semantic `<table>` + inline patient history panel + accessible dialog form.
- `frontend/src/app/(app)/history/page.tsx` — **Phase 5 Rewrite:** fix `506px` mobile horizontal overflow, use semantic `<table>` / expandable record details with `billing_codes`, `safety_flags`, `SOAP` sections.
- `frontend/src/app/(app)/database/page.tsx` — **Phase 5 Rewrite:** admin/non-prod tool with graceful `404` explanation in production, tabular display without emojis or `390px` clipping.
- `frontend/src/app/login/page.tsx` — **Phase 5 Rewrite:** high-contrast Instrument sign-in & invite signup (no blurred card, no gradient button, WCAG 2.2 AA paste-friendly auth, `must_change_password` screen intact).
