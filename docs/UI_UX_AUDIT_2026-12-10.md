> **Historical audit snapshot.** This document was written on the date in its title against commit `53cb741` of `cdimabusinessent-byte/v4` (migration head `20261202_000022`, about 183 tests passing). It is preserved as reference. The current codebase is at commit `486e903` on branch `production-readiness` (migration head `20261230_000075`, about 308 tests passing). Several items listed below as open defects have since been resolved in code. See the "Reconciliation with current code" section at the end of this file and `PRODUCTION_READINESS_PLAN.md`. Statements here describe the state at the audit date, not the current code. Do not treat them as the current state of the project.

# Beacon V4 — UI/UX Audit and Premium App Recommendations (2026-12-10)

**Scope:** `cdimabusinessent-byte/v4` at `53cb741`; docs `PWA_APP_INTERFACE_PLAN.md`, `ARCHITECTURE.md` (UI section), `README.md`.
**Method:** read the plan and the full template/CSS/JS set; ran the app on a local SQLite database; opened every workspace in a browser at 1440×900 and 390×844; probed key routes and headers; read the server code behind each screen.

**Verdict:** the *visual* design (dark institutional theme, tokens, panels, badges) is good and consistent. The *app* experience is not there yet, and one blocker makes the UI unusable in practice:

> **Web sign-in returns HTTP 500.** `POST /api/auth/login` calls `AuthRateLimiter.check()`, which does not exist (`app/services/rate_limit.py` has `retry_after_seconds`). Nobody can sign in through the UI. The test suite passes because no test calls the login route.

I reached the screens only by setting a session cookie by hand.

---

## 1. Doc audit — `PWA_APP_INTERFACE_PLAN.md`

| Area | Assessment |
|---|---|
| Status claim ("Proposed, not implemented") | **Accurate.** `/manifest.webmanifest` and `/sw.js` return 404; no icons, no offline page, no install UI. |
| Current-state table | **Accurate on every row I checked:** horizontal mobile nav strip, dense tables, CSRF in `sessionStorage`, no CSP, no `no-store`. |
| Security sequencing (PWA after P1/P2) | **Correct and important.** Tenant projections still leak global strategy data, so packaging the app now would ship the leak. |
| Phases A–D, caching rules, headers, a11y, test matrix | **Strong.** More disciplined than most PWA plans. No change needed. |

**Gaps in the doc:**

1. **No visual design specification.** No type scale, spacing rhythm, icon set, elevation, motion, or brand mark. "Premium" is undefined and unmeasurable.
2. **The SaaS app information architecture stops at 5 tabs.** No workspace/organisation identity, plan and usage, members and roles, sessions and devices, notification settings, or billing. These are the screens that make it feel like a SaaS product, not a monitoring page.
3. **No sign-in / first-run / empty-account flow.** The plan starts after login. Current login page has a layout defect (below).
4. **No acceptance test for the primary path.** The test matrix has installability, offline and tenant isolation, but nothing as basic as "a user can sign in". That is why the 500 survived 183 passing tests.
5. **No quality bar.** No Lighthouse/INP/CLS budgets, no WCAG audit tool, no screenshot regression. Add numbers so "premium" can be checked.
6. **No locale, timezone, or number-format rules.** Timestamps are raw UTC strings sliced in Jinja (`created_at[:19]|replace('T',' ')`).

---

## 2. What exists (and is worth keeping)

- Token system (`tokens.css`): 8-step surface ramp, semantic colours, 4/8/12/16/24/32 spacing, 3 radii, mono for numbers. Small and coherent.
- Component layer (`components.css`): badges, panels, metric cards, tables, buttons, forms, tabs, timeline, dialog, toast. 74 lines — lean.
- 8 workspaces + strategy detail, shared `base.html`, skip link, `aria-current`, `role=alert` safety banner, `prefers-reduced-motion` handling, print styles.
- Safety copy is honest and unusually good ("This is not evidence of broker connectivity", "Submission, fill, and reconciliation remain distinct states").
- Vanilla JS, no framework, ~470 lines total. Fast and easy to extend.

This is a solid base. The recommendations below build on it; none require a rewrite.

---

## 3. Verified defects

### Blocker

1. **Sign-in 500.** Confirmed live and with a TestClient traceback: `AttributeError: 'AuthRateLimiter' object has no attribute 'check'` at `app/api/auth.py:55`. `record_failure` and `reset` are also called — check which of those exist.
2. **`GET /api/research/execution-cost-profiles` → 500.** Confirmed live. `ExecutionCostService.list_profiles(db)` is called without the required `scope` (`app/api/research.py:90`).

### High

3. **No PWA.** Manifest, service worker, icons, offline page, install prompt all absent. Cannot be installed or launched standalone.
4. **No security headers.** No CSP, and no `Cache-Control: no-store` on authenticated HTML (checked response headers: null). Any proxy or future service worker could cache tenant pages.
5. **Mobile layout.** At 390×844: nav is a horizontal strip with a visible scrollbar; link height 42px (below the 44px minimum); the status bar wraps to four rows so the first metric card starts at ~540px; two tables scroll horizontally; no bottom tabs; no safe-area insets; `100vh` not `100dvh`; viewport lacks `viewport-fit=cover`.
6. **No sign-out, no account menu.** `grep logout app/templates app/static/js` → nothing. The logout API exists; no control calls it.
7. **No workspace identity.** The app never shows the tenant/organisation name, plan, or entitlements. Only "Beacon Institutional" and a role chip.
8. **Session expiry is raw.** `api-client.js` throws an `Error`; no re-auth sheet, no return-to-page. A 401 shows an error string in a result panel.
9. **Login form layout breaks.** `login.html` puts email, password and the submit button in one `.form-grid` (3 columns), so the button sits inline and the email field clips (`demo@example.cor` in the screenshot). Should be a single column, max 420px, button full width.
10. **Tenant-facing data leak in the UI.** `/api/strategies/governance` returns the global strategy registry (6.4 KB) to every tenant, and the Strategies page renders it.

### Medium

11. **Feedback is developer-grade.** Results render as pretty-printed JSON in a `<pre>`-like panel; errors show a timestamp as "Reference". No inline field errors, no page-level error state.
12. **No loading or freshness language.** No skeletons; pages wait on the market snapshot; the top bar shows `RECONCILIATION NOT_RUN` with no "as of" time and no explanation.
13. **No icon language.** Zero inline SVGs. Navigation uses 7px dots; the brand is a text "B" in a green square.
14. **Tabs are mouse-only.** No arrow-key handling or `tabindex` management in `tables.js`.
15. **Silent 30-second refresh.** `refreshStatus()` updates text nodes every 30s with no `aria-live` announcement (only 2 live regions in the whole template set).
16. **Empty plates.** The "Attention queue" panel reserves a large empty area; the daily risk grid wraps value labels at 1440px.
17. **No error, 404, or offline page.** Default FastAPI JSON for unknown routes.
18. **Dark only.** `color-scheme: dark`, no light theme option.
19. **No formatting policy.** Numbers and dates use mono everywhere; no locale or timezone handling; no relative time ("2 min ago").

---

## 4. Premium recommendations

Ordered by dependency. Effort is for one experienced full-stack developer.

### Phase 0 — Unblock and harden (1–3 days)

| # | Change | Why |
|---|---|---|
| 1 | **Done 2026-12-11** (`e1a9b2e`, `9e60ae0`). Web sign-in uses the real limiter calls; the cost-profiles route passes the tenant scope. | The app cannot be used or evaluated until sign-in works. |
| 2 | **Partly done 2026-12-11.** `tests/test_web_sign_in.py` signs in over HTTP and loads every workspace, plus a two-tenant cost-profile check. Still open: the browser test of `/login`. | This class of bug must never reach a demo again. |
| 3 | Security headers middleware: CSP, `Permissions-Policy`, `nosniff`, `Referrer-Policy`, `Cache-Control: no-store` on authenticated HTML/JSON. | Required before any caching or PWA work. |
| 4 | Account menu in the top bar: avatar → workspace name, plan, sessions, sign out. Wire the existing `/api/auth/logout` and `/api/me/sessions`. | The two most expected SaaS controls are missing. |
| 5 | 401 interceptor in `api-client.js` → in-app re-auth dialog, return to the same route, never replay a mutation. | Turns a dead page into a recoverable session. |
| 6 | Fix the login page: single column, 420px, full-width button, product mark, "Forgot password" placeholder only if the flow exists. | First impression, and it currently looks broken. |
| 7 | Bottom tab bar under 768px (Home, Markets, Positions, Risk, More), safe-area padding, `100dvh`, 44–48px targets. | The single biggest "app" signal. |
| 8 | Mobile card variant for the two blotter tables; keep tables on desktop. | Removes horizontal scrolling from the default path. |

### Phase 1 — Installable app (per the existing plan, 1–2 weeks)

9. Manifest, root service worker (static-only cache, network-first HTML, network-only API), 192/512/maskable icons + Apple touch icon, offline page, install prompt and iOS sheet, update toast.
10. App bar: page title, workspace chip, **data freshness** ("as of 12:04:31", amber after 60s), system-health sheet for the badge row.
11. Skeleton loaders for KPI cards and tables; empty states that state the cause and the next action; friendly 404/500 pages with a reference ID.
12. Motion pass: View Transitions where supported, 150–200ms ease, `prefers-reduced-motion` respected; bottom sheets for filters and details.

### Phase 2 — SaaS product surface (1–2 weeks)

13. **Workspace switcher** for users with several tenants; show organisation name, plan code, and entitlement usage (profiles used/limit, workers used/limit) in a "Plan & usage" panel. Data already exists in `tenant_entitlements`.
14. **Members and roles** screen (OWNER/ADMIN/VIEWER), invite flow or invite-code placeholder, role explanation. Backend roles exist; no UI.
15. **Security screen:** active sessions with device label, last seen, revoke, "sign out everywhere" (`/api/me/sessions*` already exists).
16. **Onboarding checklist** for a new tenant: create MT5 profile → verify encryption key → choose symbols → run dry cycle → review risk limits → arm live (desktop only).
17. **Command palette (⌘K / Ctrl-K)** that jumps to workspaces, symbols, strategies and actions, with the same confirmations for destructive items. Cheap to build, reads as premium.
18. **Number and time policy:** locale-aware formatting, tabular numerals, relative timestamps, explicit timezone in the header, "UTC" label where raw.
19. **Light theme** plus a density toggle (comfortable/compact), both driven by the existing tokens.

### Phase 3 — Polish that signals quality (ongoing)

20. Real brand: SVG mark, favicon set, app icons, splash colour, one accent gradient used sparingly.
21. Inline SVG icon set (16/20/24) for nav, statuses and actions; replace status dots.
22. KPI cards with sparklines and deltas where data allows; keep the current labels and copy.
23. Audit-trail viewer with filters and CSV export UI (endpoints exist), plus a "why is this blocked?" popover on every rejected decision.
24. Push notifications for incidents and risk rejections (Phase C of the plan), payload redaction as specified.
25. Store wrappers only if install and retention metrics justify them.

### Measurable acceptance bar

- Sign-in smoke test green in CI; zero 500s across the route inventory.
- Installable in Chrome Android; standalone launch on iOS; offline page never shows private data.
- Lighthouse mobile: performance ≥ 90, accessibility = 100; LCP < 2.0 s on 4G.
- WCAG 2.2 AA: contrast, focus visible, 44px targets, keyboard tabs, one live region per dynamic status.
- No horizontal scrolling at 320–430px on any primary page.
- CSP enforced with no inline-script exceptions; `no-store` on all authenticated responses.

---

## 5. What I did not check

- Real PostgreSQL or MT5 behaviour; this ran on SQLite with live market data unavailable.
- VoiceOver/TalkBack, real iOS install, Chrome install prompt, push, or Lighthouse scores.
- Screenshots were taken with a manually injected session cookie because the login route 500s.
---

## Reconciliation with current code (2026-12-31)

The following defects listed in section 3 are **now resolved** in code on `production-readiness`:

- Web sign-in HTTP 500: `app/api/auth.py` uses `AuthRateLimiter.retry_after_seconds()`.
- `GET /api/research/execution-cost-profiles` HTTP 500: route passes `principal.scope`.
- PWA absent: `app/api/pwa.py` serves manifest, service worker and offline page.
- Bento grid redesign: 15 workspace pages now use Bento anatomy, including Members and Administration; see `docs/BENTO_GRID_REDESIGN_PLAN.md`.

Items that **may still be open**: account menu and sign-out control, 401 interceptor in `api-client.js`, login form single-column layout, bottom tab bar under 768px, skeleton loaders, light theme, number/time formatting policy, empty states, friendly 404/500 pages. Re-check against the current templates and `docs/UI_UX_REDESIGN_REPORT.md` before acting.

Cross-reference: `docs/UI_UX_REDESIGN_REPORT.md`, `docs/BENTO_GRID_REDESIGN_PLAN.md`, `docs/PRODUCT_IMPROVEMENT_ROADMAP.md`.
