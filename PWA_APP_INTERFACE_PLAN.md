# Beacon V4 — Installable App Interface (PWA) Plan

> **OBSOLETE PLAN WITH PROGRESS (reconciled 2026-12-30 against `production-readiness` @ `a374e29`).** The later [`docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`](docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md) supersedes the monitoring-first mobile rule: desktop gating is removed, the Trade tab is renamed Signals, and capital-impacting controls are available on every device with the same server authorization, typed confirmation and audit reason. This is an implementation record, not an unbuilt plan. Sections below that say "no manifest, service worker, or app icons" or "the app is not installable today" are the 2026-12-08 baseline and are false now.
>
> **Progressed state (verified in code):** Phase A is built: `/manifest.webmanifest`, root `/sw.js` with `Service-Worker-Allowed: /`, `/offline`, icons in `app/static/icons/` (192, 512, maskable 512, Apple 180), and security headers. Phase B is built: five bottom tabs + More sheet, safe areas, phone card tables, bottom-sheet dialogs, View Transitions. Phase C is built: offline banner, disabled writes offline, session-expired banner, reconnect re-read, web push with VAPID (`app/api/push.py`, `PUSH_VAPID_*`). Phase D decision (2026-12-14): PWA-only, no store wrappers. There is **no `PWA_ENABLED` flag**; the routes and headers ship on every deployment. Open items: real-device install/standalone/Lighthouse checks and a real-device push delivery test. Public installability stays gated until the P5 release gates pass. For deployment, see `LIVE_DEPLOYMENT.md`.

**Status:** Phase A implemented 2026-12-14 (`e616ce4`); Phase B implemented 2026-12-14; Phase C implemented 2026-12-14; Phase D decided PWA-only 2026-12-14. Real-device verification pending. P0 passed 2026-12-09; P1 passed 2026-12-11; P2 passed on CI/local evidence 2026-12-11. Public installability stays gated until the P5 release gates pass.
**Created:** 2026-12-08
**Baseline:** FastAPI + server-rendered Jinja UI, eight workspaces, session/CSRF auth, mobile monitoring mode
**Related:** `PRODUCTION_READINESS_PLAN.md`, `ARCHITECTURE.md`, `MEMORY.md`, `SAAS_SECURITY.md`

---

## 1. Recommendation

**Build an installable Progressive Web App (PWA) around the existing FastAPI/Jinja interface first. Do not rewrite Beacon as a native app or a separate SPA.**

The current stack is well suited to this:

- The UI is already server-rendered with shared layout, design tokens, responsive breakpoints, and small vanilla-JS controllers.
- Authentication is cookie/session based with CSRF protection; a PWA keeps the same origin, cookies, and server authorization boundary.
- Trading runs in backend services/workers, not in the browser. The app is a monitoring and control client, so it does not need native background execution.
- FastAPI can serve the manifest, service worker, icons, offline page, and deep-link assets from the same origin.

A PWA provides:

- “Add to Home Screen” / install prompt on Android,
- manual “Add to Home Screen” on iOS Safari,
- standalone launch without browser chrome,
- home-screen icon, splash/theme color, app shortcuts,
- fast repeat launches through cached static assets,
- an app-like navigation shell on phones,
- optional web push on Android and iOS 16.4+ (when installed).

Native wrappers remain an optional later distribution step, not the starting architecture.

| Option | Fit for Beacon | Recommendation |
|---|---|---|
| Responsive website only | Current state; no install, no standalone shell | Not sufficient for the requested app experience |
| Installable PWA | Reuses FastAPI/Jinja, cookies, CSRF, and existing CSS/JS; installable on Android and iOS | **Build this first** |
| Store wrapper (TWA/Capacitor) | Adds Play/App Store presence; wrapper maintenance and review overhead | Only if store discovery is required |
| Full native rewrite | Duplicates authorization, UI, and release pipelines; high regression risk | Reject for now |

### What “app interface” means here

It is primarily a UX change, not a technology rewrite:

- standalone display and safe-area-aware layout,
- bottom tab navigation and thumb-reachable actions,
- native-feeling sheets, confirmations, transitions, and loading states,
- no desktop-style wide tables on phones,
- clear offline/session-expired states,
- install and update flows,
- predictable back-button and deep-link behavior.

### Non-goals for the first PWA release

- No offline trading, order replay, or queued mutations.
- No public live-trading controls on mobile beyond the existing safety model.
- No separate mobile API or duplicated authorization logic.
- No React/Vue/React Native rewrite.
- No App Store/Play Store submission in the first phase.

---

## 2. Current constraints and gaps

| Current state | Implication |
|---|---|
| No `manifest.webmanifest`, service worker, or app icons beyond `favicon.svg` | The app is not installable and cannot launch standalone today. |
| Static files are mounted at `/static` | A service worker served from `/static/sw.js` would only control `/static`; it must be served from `/sw.js` with root scope. |
| No CSP or explicit `Cache-Control: no-store` on private HTML/API | A PWA/cache layer could accidentally retain tenant data. Fix headers before enabling caching. |
| Mobile navigation is a horizontal top strip; the desktop rail collapses to icons | It works as a responsive website but not as an app shell. Replace with bottom tabs on phones. |
| Mobile was originally monitoring-first with desktop-restricted controls | Superseded 2026-12-29 by mobile parity: controls are available on every device with server authorization, typed confirmation and an audit reason. |
| Session cookie is HttpOnly; CSRF token is kept in `sessionStorage` | This is a sound base. Do not move tokens to `localStorage` or cache them in the service worker. |
| `UiProjectionService` currently exposes platform-wide data (P2 gap) | PWA launch must wait for tenant-safe projections; otherwise the app would package a data leak. |
| Dense data tables and long forms dominate several pages | Phones need card summaries, expandable rows, and bottom sheets; desktop tables stay. |
| No web push/VAPID infrastructure | Notifications are a later phase, not required for installability. |
| Session login page is separate and lightweight | Reuse it inside the standalone shell; add an in-app session-expiry state. |

**Phase B status (2026-12-14):** app-like mobile shell implemented. Bottom tabs, More sheet, sticky header, bottom-sheet dialog, stacked table cards, View Transitions and safe areas are in place. Real-device checks remain open with the Phase A items.

**Launch dependency:** the PWA becomes publicly installable only after the release gates pass. Phase A routes exist in the app now, but that is staging evidence, not a launch approval. **Current status (2026-12-14): Phase A is implemented; public installability still waits for P5. P0, P1, and P2 passed on CI/local evidence** — CI run `48770689333` is green for SQLite, PostgreSQL RLS, worker fencing, and the PostgreSQL integration suite; tenant projections are separated and migrations 19–23 pass up/down/backfill. P2 has not yet been re-run against managed Supabase. PWA work can be designed and staged, but no public installability and no authenticated/tenant data caching until the managed staging evidence and the P5 release gates are green. See `AUDIT_MEMORY.md` → “2026-12-11 P2 Tenant Isolation Verification”.

---

## 3. Target experience

### First visit

1. User opens Beacon on a phone browser and signs in normally.
2. The responsive UI loads with a phone app shell: compact top bar, bottom tabs, card-based content.
3. After a meaningful action (not immediately on first paint), show a dismissible “Install Beacon” prompt on Android.
4. On iOS, show a short instruction sheet: Share → Add to Home Screen.

### Installed launch

- Launches standalone from the home screen with the Beacon icon and dark splash.
- Restores the signed-in session through the normal HttpOnly cookie.
- Starts on the Command Center or the last safe workspace.
- Shows a clear “Live / Paper / Disarmed” state and data freshness.
- Never displays cached account data as if it were live.

### Navigation

- Five bottom tabs: **Home, Markets, Positions, Risk, More**.
- “More” opens a sheet with Strategies, Research Lab, Operations, Administration, account/settings, and install/help.
- Emergency halt remains reachable from Home and from the persistent safety control area, with the same typed confirmation/audit reason.
- Desktop keeps the rail; tablet adapts; phone uses the app shell.

### Offline and slow-network behavior

- The shell and static assets load from cache.
- Private pages and API responses are **network-only**.
- If offline, show a dedicated offline screen with last-attempt time and “Reconnect”; do not show stale balances, positions, or tickets as current.
- Actions that require the server are disabled offline with an explicit reason.

### Session expiry

- A `401` opens an in-app re-authentication sheet instead of a raw JSON error.
- After re-auth, return to the same safe page; never replay a mutation automatically.

---

## 4. Mobile information architecture

| Workspace | Mobile placement | Notes |
|---|---|---|
| Command Center | **Home** tab | Status, safety banner, emergency halt, recent activity, attention items. |
| Market Intelligence | **Markets** tab | Symbols, sessions, regime, opportunity cards. |
| Positions & Execution | **Positions** tab | Open / Orders / Closed tabs; management actions are available on mobile with typed confirmation and audit reason. |
| Portfolio & Risk | **Risk** tab | Exposure, limits, drawdown, risk decisions. |
| Strategies | More → Strategies | Summary list; detail pages open as full-screen views. |
| Research Lab | More → Research | Long-running jobs and evidence; mobile can start/monitor only if safe. |
| Operations | More → Operations | Incident/alert acknowledgement; admin visibility only. |
| Administration | More → Administration | Desktop-only initially; profile/account/session settings can be mobile-safe. |

**Bottom tabs:** Home, Markets, Positions, Risk, More.

**Top app bar:** page title, tenant/environment chip, data freshness, account avatar/menu. Detailed system badges move into a “System health” sheet so the header does not overflow on small screens.

**Emergency halt:** persistent on Home and reachable within two taps from any tab. Use the existing typed confirmation and reason; do not use a swipe or long-press gesture for a destructive control.

---

## 5. Phased delivery plan

### Phase A — Installable foundation

**Status (2026-12-14): IMPLEMENTED in `e616ce4`, real-device test PENDING.**

Shipped:

- public `/manifest.webmanifest` (name, scope, standalone display, icons, shortcuts);
- root `/sw.js` with `Service-Worker-Allowed: /`; static assets are network-first with a versioned offline cache (`beacon-static-v2`);
- `/offline` fallback page that never shows cached account data as live;
- 192, 512, maskable 512 and Apple 180 PNG icons;
- manifest link, Apple app meta tags and a `pwa.js` registration/install/update module in the shared layout;
- security headers: CSP, `nosniff`, Referrer-Policy, Permissions-Policy, `no-store` for authenticated HTML/API/exports, immutable cache for static files;
- `tests/test_pwa.py` covering the manifest, icon files, worker scope, offline page and header policy.

Not verified yet:

- **OPEN — real-device test:** install on a real Android phone and a real iPhone/iPad;
- **OPEN — standalone launch:** safe-area layout and one-handed use on a physical device;
- **OPEN — update banner:** behaviour on a real device;
- **OPEN — Lighthouse audit:** installability on a public HTTPS origin.

Known flaws (2026-12-14):

- ~~Static assets keep stable URLs but are served with a one-year `immutable` cache.~~ Fixed 2026-12-14 in Phase B: static files now send `Cache-Control: no-cache`, so they revalidate on every load. A real stale `mobile-nav.js` was served from the browser cache before this change. Content-hashed URLs remain a later optimization.
- The mobile navigation is one scrolling strip of all eight workspaces. It is not thumb-friendly and has no primary/secondary split. Phase B replaces it with five tabs and a More sheet.
- There is no `PWA_ENABLED` flag; the manifest, worker and headers are live on every deployment. Only the written policy keeps installability in staging.

The preview proxy rejects Chrome's credential-less manifest fetch with 403, so installability cannot be proven through the preview host. Use a real deployment or a local HTTPS tunnel for device tests.

**Goal:** installable standalone shell with no behavioral change to desktop.

Tasks:

1. Add root routes for `/manifest.webmanifest` and `/sw.js` (plus `/offline` or a precached offline HTML file).
2. Add app icons: 192/512 PNG, maskable variants, Apple touch icon, favicon; dark splash background.
3. Add manifest metadata: name, short name, `start_url`, `scope`, `display: standalone`, theme/background colors, orientation, shortcuts.
4. Add `viewport-fit=cover`, `apple-mobile-web-app-*` meta tags, theme color, and a `pwa.js` registration/install module.
5. Implement the service worker with **static-only precache** and a network-first navigation fallback.
6. Add cache-control and CSP headers. Private HTML/API must be `no-store`.
7. Add install UI: Android deferred prompt, iOS instruction sheet, standalone detection, update-available toast.
8. Add tests for manifest, service worker, headers, and offline fallback.

**Acceptance:** Chrome Android shows installability; iOS Add to Home Screen launches standalone; no private data is recoverable from cache; desktop UI unchanged; full suite green.

### Phase B — App-like mobile shell

**Status (2026-12-14): IMPLEMENTED in `00bfc66` and `8420e03`, with this delivery.**

Shipped:

- five bottom tabs (Home, Markets, Positions, Risk, More) with a More sheet; the eight-item scrolling strip is gone;
- safe-area padding, `100dvh` shell, sticky compact top bar and 48 px tab targets;
- the confirmation dialog becomes a bottom sheet below 768 px with pinned actions, scroll lock and settled Escape;
- data tables stack into labelled cards on phones; desktop and tablet keep normal tables with sticky headers;
- View Transitions for page navigation, disabled under `prefers-reduced-motion`;
- manifest shortcuts to Positions and Risk.

Not added: pull-to-refresh (it conflicts with scrolling and adds no server value) and skeleton loaders (pages render on the server, so there is no client fetch to cover). Push belongs to Phase C.

Tasks:

1. Replace the mobile top navigation strip with bottom tabs + “More” sheet.
2. Add safe-area padding, `100dvh` layout, sticky compact header, and touch-target sizing (minimum 44–48px).
3. Convert key mobile pages to cards/expandable rows; keep desktop tables.
4. Convert dialogs to bottom sheets on small screens; preserve focus trapping, escape/back behavior, and audit confirmations.
5. Add page transitions via the View Transitions API where supported, respecting `prefers-reduced-motion`.
6. Add skeletons and a consistent loading/empty/error state.
7. Add pull-to-refresh only where it is safe and does not conflict with scrolling.
8. Add deep links and manifest shortcuts to Home, Positions, and Risk.

**Acceptance:** primary mobile tasks are usable one-handed; no horizontal table scrolling in the default path; back button and deep links behave correctly; accessibility checks pass.

### Phase C — Offline awareness and notifications

**Status (2026-12-14): IMPLEMENTED, real-device push check open.**

Shipped so far:

- an offline banner that appears when the browser loses the connection, with a Retry button; it hides again when the connection returns;
- write actions (`button[data-action]`) are disabled while offline, and their previous state is restored on reconnect; nothing is queued or replayed;
- an expired-session banner when an API call returns 401. It puts the current route in `?next=` so sign-in returns the operator to the same page, and it does not replay the failed call;
- the login screen only follows `next` values that are local paths on this origin.

- when the connection returns, the page re-reads itself with a safe GET (`cache: no-store`, same origin, no body). Only nodes marked `data-recheck` change, so form text, focus and scroll stay as the operator left them. A freshness line shows the check time and whether values changed; a 401 on that read opens the session-expired banner. No action is replayed. Data tables and the safety banner refresh too: table rows are replaced and their phone card labels and the typed filter text are re-applied. A table whose rows hold their own controls is left alone, because a replaced row would lose its handlers.

- web push is built: a device opts in from the More sheet, subscriptions are stored against user, tenant and session, and a wake-up makes the service worker fetch a short generic list over the cookie session. The push message itself is empty, so no balance, ticket or strategy detail ever travels through a push service. Alerts are revoked on logout and when a push service answers 404/410. **OPEN — real delivery:** notification display could not be proven here, because the cloud browser denies notification permission to the service worker. On the test device the server stored the subscription (FCM endpoint, tenant, user and session) and the worker fetched `/api/push/pending` correctly, but no notification was shown. Run this on a real phone install before release gate P5.

Still open: a real-device push delivery test, and the Phase D store-wrapper decision gate.

**Goal:** app-grade continuity without weakening trading safety.

Tasks:

1. Add an offline state model: online, degraded, offline, session-expired. Show data freshness explicitly.
2. Keep private data network-only. If last-known read-only summaries are added later, scope them to the session/tenant, encrypt at rest where feasible, purge on logout, and label them “last synced.”
3. Add web push (VAPID) for alert/incident notifications:
   - subscriptions bound to user, tenant, device, and session;
   - payloads contain no balances, tickets, credentials, or strategy secrets;
   - tap opens an authenticated deep link;
   - revocation on logout/device removal.
4. Add app badge support where available; never rely on it as the only alert.
5. Add install/usage analytics: install prompt shown/accepted, standalone sessions, offline fallback rate, notification opt-in.
6. Do not add background sync for mutations.

**Acceptance:** push permission is optional and revocable; offline mode never presents stale trades as live; notification deep links require authentication; no tenant data appears in push payloads or shared caches.

### Phase D — Store wrappers (decision gate)

**Decision (2026-12-14): stay PWA-only.** No Android TWA or iOS Capacitor wrapper is built. The installable PWA remains the only app surface. Reopen this gate only if install rate, standalone retention, push opt-in, support requests, or a business need for store discovery change the picture.

Only after the PWA is stable and metrics justify store distribution.

- **Android:** Trusted Web Activity via Bubblewrap, with `/.well-known/assetlinks.json` and Digital Asset Links verification. This gives a Play Store listing while keeping the web UI.
- **iOS:** no TWA equivalent. Use a Capacitor/WKWebView wrapper only if App Store presence is a business requirement. Add genuinely native capabilities (push, biometrics, widgets, deep links) because a thin website wrapper risks App Store rejection under minimum-functionality rules.
- **Alternative:** remain PWA-only. For many SaaS tools this is sufficient and avoids store review, wrapper maintenance, and duplicated release pipelines.

**Decision inputs:** install rate, standalone retention, push opt-in, support requests, and whether customers require store discovery.

---

## 6. Technical design

### 6.1 Routes and files

| Path | Purpose | Auth | Cache |
|---|---|---|---|
| `GET /manifest.webmanifest` | Web app manifest, `application/manifest+json` | Public | `public, max-age=3600` |
| `GET /sw.js` | Service worker at root scope; `Service-Worker-Allowed: /` | Public | `no-cache` |
| `GET /offline` | Static offline fallback HTML | Public | precache/short cache |
| `GET /.well-known/assetlinks.json` | Android TWA verification (Phase D) | Public | short cache |
| `/static/icons/*` | App icons and splash assets | Public | immutable, versioned |
| `/static/js/pwa.js` | Registration, install prompt, standalone/update UI | Public | versioned static |
| `/static/css/mobile.css` (or existing CSS) | App-shell/media-query refinements | Public | versioned static |

**Important:** do not serve the service worker from `/static` unless the `Service-Worker-Allowed: /` header is set. A root route is simpler and safer.

### 6.2 Manifest outline

```json
{
  "name": "Beacon Institutional",
  "short_name": "Beacon",
  "id": "/",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "background_color": "#070b12",
  "theme_color": "#0b111b",
  "orientation": "any",
  "icons": [
    {"src": "/static/icons/beacon-192.png", "sizes": "192x192", "type": "image/png"},
    {"src": "/static/icons/beacon-512.png", "sizes": "512x512", "type": "image/png"},
    {"src": "/static/icons/beacon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
  ],
  "shortcuts": [
    {"name": "Positions", "url": "/ui/positions-execution"},
    {"name": "Risk", "url": "/ui/portfolio-risk"}
  ]
}
```

Keep the manifest public and tenant-neutral. Tenant branding, if ever added, must not require a per-tenant service worker.

### 6.3 Service worker caching policy

| Request class | Strategy |
|---|---|
| `/static/*` versioned CSS/JS/icons | Cache-first or stale-while-revalidate, versioned cache name |
| App navigation (HTML) | Network-first; fall back to a static offline page, never a cached private page |
| `/api/*`, `/api/auth/*`, `/metrics` | Network-only; never cache |
| `/login`, `/logout`, auth mutations | Network-only; never cache |
| CSV/export/download responses | Network-only; never cache |
| POST/PUT/PATCH/DELETE | Not intercepted; never replay |
| Push notification clicks | Open/focus the app at the authenticated deep link |

Cache version example: `beacon-static-v1`. On activate, delete old caches. On logout, broadcast a `CLEAR_PRIVATE_CACHES` message; today only static caches exist, so the main action is clearing any future private state and `sessionStorage`.

**Hard rule:** service worker storage is origin-wide, not tenant-scoped. Never put authenticated HTML, API JSON, tenant identifiers, tickets, balances, or exports in the Cache API.

### 6.4 Headers and CSP

Add a small security-headers middleware (or extend the existing middleware configuration) with:

```text
Content-Security-Policy:
  default-src 'self';
  script-src 'self';
  style-src 'self' 'unsafe-inline';
  img-src 'self' data:;
  connect-src 'self';
  manifest-src 'self';
  worker-src 'self';
  frame-ancestors 'none';
  base-uri 'self';
  form-action 'self'
Permissions-Policy: camera=(), microphone=(), geolocation=()
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
```

Notes:

- `style-src 'unsafe-inline'` is needed while templates use inline `style` attributes; remove it later by moving those styles to CSS.
- All authenticated HTML and JSON must send `Cache-Control: no-store` (and `Vary: Cookie` where appropriate).
- Static assets can be long-lived and versioned.
- Do not add third-party scripts or CDNs; the current system font stack and local assets are an advantage.

### 6.5 Authentication and session rules

- Keep the session in the existing Secure/HttpOnly/SameSite cookie.
- Keep the CSRF token in `sessionStorage` for the current app session; do not move it to `localStorage`.
- The service worker must not synthesize authenticated requests or retry mutations.
- On `401`, show re-auth; do not silently refresh the page into a login screen and lose context.
- On logout/device revoke, clear session storage and any future private cache; navigate to `/login`.

### 6.6 Push design (Phase C)

- VAPID keys in backend configuration; never in client code.
- `PushSubscription` stored against `user_id`, `tenant_id`, device label, created/last-seen, revoked-at.
- Payload: event type, severity, generic message, deep link path, timestamp. No account numbers, balances, tickets, or strategy details.
- Respect notification preferences and entitlements.
- Revoke on logout, device removal, password reset, and tenant suspension.
- iOS requires the app to be installed to the Home Screen and uses the standard Web Push API; treat push as best-effort.

### 6.7 Icons and splash

- Generate from the existing `B` brand mark: 192/512 standard, 512 maskable with safe padding, Apple 180 touch icon.
- Dark background `#070b12`, theme `#0b111b`.
- Add iOS startup images only if launch polish justifies the asset matrix; otherwise rely on the system splash + theme color.
- Keep icon assets in `app/static/icons/` with cache-busting names or a version query.

### 6.8 Deep links and shortcuts

- Manifest shortcuts: Positions, Risk, and optionally Research.
- Android TWA intent filters (Phase D) map `https://<host>/ui/...` into the wrapper.
- On launch, validate auth first; then resolve the deep link. Unknown/private paths fall back to Home.
- Do not encode tenant IDs in URLs; tenant comes from the session.

### 6.9 Store wrapper details (Phase D)

**Android TWA**

- Bubblewrap project pointing at the production HTTPS origin.
- `assetlinks.json` with the app signing certificate SHA-256.
- Keep Digital Asset Links verified before every release.
- Ensure the PWA meets Chrome’s installability criteria.

**iOS wrapper**

- Capacitor or a minimal WKWebView shell.
- Add native push, biometric re-auth, universal links, and at least one meaningful native capability.
- Plan for App Store review: privacy nutrition labels, no thin-wrapper rejection, no external payment links that violate store rules.

---

## 7. UX specification

### 7.1 Layout

- `viewport-fit=cover`; safe-area insets for notch/home indicator.
- Use `100dvh` rather than `100vh` for mobile shell height.
- Phone: fixed bottom tab bar, compact sticky top bar, scrollable content with bottom padding.
- Tablet: rail + content; bottom tabs only below 768px.
- Desktop: current rail/topbar layout unchanged.
- Respect landscape and large text; do not lock orientation.

### 7.2 Components

- **Cards** for status, positions, markets, risk, incidents.
- **Bottom sheets** for filters, details, confirmations, install instructions, and “More.”
- **Full-screen confirmations** for capital-impacting actions; keep typed phrase/audit reason.
- **Toasts** above the bottom nav, not behind it.
- **Tables**: desktop only by default; mobile uses summary cards with drill-down.
- **Skeletons** instead of blank panels; show data freshness on every live view.
- **Empty states** explain whether there is no data, insufficient evidence, or a loading failure.

### 7.3 Install flow

- Detect `display-mode: standalone` and `navigator.standalone`; hide install UI when installed.
- Android: capture `beforeinstallprompt`, show a dismissible prompt after login and a second meaningful visit, and expose “Install app” in the account/More menu.
- iOS: no programmatic prompt; show a concise Share → Add to Home Screen sheet with an illustration.
- Track dismissed state locally (not on the server) and do not nag repeatedly.
- Show an “Update available” toast when a new service worker is waiting; apply on user confirmation, not mid-form.

### 7.4 Offline, error, and session states

- Offline: static shell + explicit “No connection — live data unavailable” message; retry button.
- Degraded: show last-updated timestamp and mark stale projections.
- Session expired: in-app re-auth sheet; preserve the current route.
- Server error: friendly retry; keep the correlation/reference ID for support.
- Never show a stale position/ticket as actionable.

### 7.5 Accessibility and performance

- Maintain WCAG 2.2 AA contrast and focus states.
- Focus trap and restore focus for sheets/dialogs.
- Announce live status changes without stealing focus.
- Support reduced motion; avoid parallax/continuous animation.
- Touch targets ≥44px with adequate spacing.
- Initial installable shell target: <1 MB compressed static assets, <2 s on a mid-range phone/4G; lazy-load workspace scripts.
- Test with VoiceOver/TalkBack and large text.

---

## 8. File-level change map

| Area | Likely files | Change |
|---|---|---|
| Manifest/SW routes | `app/main.py`, new `app/api/pwa.py` or dashboard router | Serve manifest, SW, offline, assetlinks |
| Layout/meta | `app/templates/base.html`, `app/templates/login.html` | Manifest link, Apple meta, theme color, viewport-fit, mobile nav include |
| Mobile nav | new `app/templates/partials/mobile_nav.html` | Bottom tabs + More sheet |
| Styles | `app/static/css/base.css`, `components.css`, `pages.css`, new `mobile.css` | Safe areas, bottom nav, cards/sheets, touch sizing |
| Client JS | new `app/static/js/pwa.js`, `app-shell.js`, `api-client.js` | Registration, install/update UI, 401 handling, auth-aware fetches |
| Icons | `app/static/icons/*`, `app/static/favicon.png`, `app/static/favicon-32.png` | PNG/maskable/Apple icons, built by `tools/make_brand_icons.py` from the brand art |
| Headers | middleware in `app/main.py` | CSP, no-store, Permissions-Policy |
| Tests | new `tests/test_pwa.py`, `tests/test_security_headers.py`, Playwright specs | Manifest/SW/headers/install/offline/two-tenant |
| Docs | `ARCHITECTURE.md`, `MEMORY.md`, this file | Delivery direction and current status |

No authorization or tenant-scoping logic moves into client code. The server remains the source of truth.

---

## 9. Test and acceptance matrix

| Area | Checks |
|---|---|
| Manifest | 200, correct content type, valid JSON, required icons exist, `start_url`/`scope` correct |
| Service worker | 200, JavaScript MIME, root scope header, no-cache, registers/activates |
| Headers | CSP present; private HTML/API `no-store`; static assets cacheable |
| Installability | Android install prompt/Chrome criteria; iOS Add to Home Screen manual checklist |
| Standalone | Launches without browser chrome; safe-area layout; session cookie works |
| Navigation | Bottom tabs, More sheet, back button, deep links, shortcuts |
| Offline | Offline page appears; no private HTML/API cached; actions disabled with reason |
| Session | 401 → re-auth; logout clears session storage/caches; no mutation replay |
| Tenant isolation | Two tenants/two browser contexts; no cached cross-tenant data; platform evidence invisible |
| Push | Opt-in, payload redaction, deep link auth, revocation |
| Accessibility | Axe/Playwright checks, keyboard/focus, screen-reader spot check |
| Performance | Lighthouse mobile performance/accessibility budgets; no console errors |
| Regression | Full SQLite suite unchanged; desktop screenshots unchanged except intentional app-shell refinements |

---

## 10. Rollout and flags

Suggested flags (added only when the phase is implemented):

- `PWA_ENABLED` — serve manifest/registration and install UI.
- `PWA_PUSH_ENABLED` — enable push subscription endpoints.
- `PWA_STORE_WRAPPER_ENABLED` — only if a store build is approved.

Status (2026-12-14): no enable flag exists yet. The manifest, worker and offline routes are public and the security headers apply site-wide. Treat installability as internal/staging only until the P5 gates pass. Do not promote an install link or app-store listing before then.

Rollout:

1. Internal/staging with `PWA_ENABLED=true`; verify headers, install, offline, tenant isolation.
2. Production behind a small allowlist or beta cohort; monitor install/JS errors.
3. General availability after the normal production release gates pass.
4. Store wrappers only after a separate decision gate.

Metrics: install prompt acceptance, standalone sessions, retention, offline-fallback rate, notification opt-in, JS error rate, mobile task completion, support tickets.

---

## 11. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Authenticated data cached and shown to another user/tenant | Static-only cache; network-only private HTML/API; no private data in Cache API |
| Long-lived `immutable` HTTP cache serves old CSS/JS (fixed) | Static files now send `no-cache` and revalidate; content-hash the URLs later |
| Stale offline positions look live | Explicit offline state; no private cache; freshness labels |
| Service worker serves an old app version | Versioned cache names; update toast; skipWaiting only on user confirmation |
| Install prompt harms onboarding | Delay until after login/meaningful action; dismissible; never nag |
| iOS limitations | Manual Add to Home Screen instructions; treat push as best-effort; no background-sync promises |
| TWA/store wrapper rejected or drifts | Decide after PWA metrics; maintain assetlinks; add native value for iOS |
| Security headers break inline styles | Start with style-src unsafe-inline, then migrate inline styles; test CSP reports |
| PWA work distracts from security blockers | Sequence after P0; public launch after P2/P5 gates |
| Mobile exposes dangerous controls | Same server authorization, typed confirmation and audit reason on every device; no optimistic trading updates; emergency halt stays reachable |

---

## 12. What not to do

- Do not rewrite the app in React Native or a separate SPA to get an “app feel.”
- Do not cache authenticated HTML, API JSON, exports, or tenant identifiers.
- Do not store session/CSRF tokens in `localStorage` or the service worker.
- Do not replay trades or commands while offline.
- Do not put destructive controls behind swipe/long-press gestures.
- Do not create a separate mobile authorization path.
- Do not force desktop tables/forms into phone layouts.
- Do not submit a thin iOS wrapper without native value.
- Do not make PWA launch a reason to skip P1/P2/P5 security and release gates.

---

## 13. Recommendation summary

1. **Adopt PWA-first**: manifest, root service worker, icons, standalone launch, install flow, app-shell navigation.
2. **Keep FastAPI/Jinja and server-side auth**: no rewrite, no split mobile backend.
3. **Make the phone experience intentional**: bottom tabs, safe areas, cards/sheets, offline state, no stale trades.
4. **Sequence after security**: design/stage after the P0 exit gate is verified; make installable publicly only after P2/P5 gates.
5. **Defer store wrappers**: use Android TWA or iOS Capacitor only if discovery/retention data justifies the cost.

**Estimated effort:** Phase A 1–2 weeks; Phase B 2–3 weeks; Phase C 2 weeks; Phase D 3–4 weeks per platform, excluding design review and store review. A small team can ship the installable shell and mobile navigation independently of the backend hardening work once P0 is green.
