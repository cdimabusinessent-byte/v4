# Beacon V4 — Next Implementation Memory

Last updated: 2026-12-30 (reconciled against `production-readiness` @ `41d5a52`)

> **RECONCILED 2026-12-30 — this file contains historical status blocks; the block below is authoritative.** Migration head is `20261230_000075_annual_plans` (78 migrations). `app/main.py` is 635 lines with 24 routers; `app/services/trading.py` is 4171 lines. RLS manifest covers 58 tenant tables (`app/services/rls_manifest.py`). P0/P1/P2 passed on CI/local evidence; P3 built (including MFA, SMTP email, billing gateways, credit buckets/top-ups, referral codes and 100-credit bonuses, invites, tenant scorecards, paper ledger, AI companion with the forex course version 1, cross-pair Signals, Market Intelligence Engine); P4 partly done (`trading.py` split deferred); **P5 open; NOT PRODUCTION-READY**. PWA Phases A, B, C are built (not "B–D not started"); real-device install/push checks are open; Phase D decision is PWA-only. The mobile redesign phases 0–4 and 6–7 are in code (desktop gating removed, Trade tab renamed Signals, positions tabs, companion mobile bar, cross-pair Signals endpoint, billing/credits parity); phase 5 is partial (responsive chart height, timeframe chips, server FVG overlay, server RSI chip and an FVG/Volume overlay bottom sheet; full-screen chart mode and more indicators remain open); phase 8 is the manual device checklist. Credit `TRADER` is $15/month (1500 cents); course content review is `pending_human_review`; read-only referral summary/list/terms APIs and the billing-page progress ring are built, and the referral membership-discount reward is built (earn at 10 confirmed referrals, 10% off the next renewal checkout, applied on a paid invoice, expires after 365 days); the 30-day refund-window job, chargeback rejection, payment/device self-referral checks, audit events and bucket choice remain open; external signal tickets version 1 has only settings and parser/validation helpers, with no routes, storage, RLS or execution path. `PAPER` includes the AI companion (300 messages per month) and can start the 14-day `TRADER` trial; the referral and credit tables have forced RLS with PostgreSQL tests, and the billing webhook resolves its tenant before protected writes with PostgreSQL webhook and referral-flow tests. The live deployment config exists (Fly.io `beacon-go4wealth`, Netlify `beacon.go4wealth.org`, Supabase bootstrap, Windows worker). **For live deploys and publishing, use [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md).** For the reconciled work list, use [`TODO_2026-12-15.md`](TODO_2026-12-15.md). Old numbers below (migration head `000036`, 423 lines, "Phases B–D are not started", "mobile navigation is one scrolling strip") are superseded.

> **Production status (2026-12-13, historical): P0 PASSED; P1 PASSED; P2 PASSED on CI/local evidence; P3 built locally; P4.1/P4.2/P4.4/P4.5 done; NOT PRODUCTION-READY.**
> P0 remains green. P1 is verified (`06ad5fc` through `274457c`): the 39-table RLS manifest and startup guard match the schema (migration head `20261215_000036_one_active_user_paper`); `beacon_migrator` owns DDL and `beacon_app` runs `NOBYPASSRLS`; and worker claim/heartbeat/complete paths are tenant-scoped and fenced. P2 is verified at `ff607a4` (CI run `48770689333`): migrations 19–23 upgrade/downgrade on SQLite and PostgreSQL, legacy halt rows are not mis-tagged as platform, tenant projections no longer include the global strategy registry, and execution costs are tenant-scoped with cohort-gated anonymized platform aggregates. Test counts are recorded in the 2026-12-13 status section below; CI runs the PostgreSQL/RLS/worker gates. P3 SaaS lifecycle is built locally; P4 cleanup is partly done (P4.1/P4.2/P4.4/P4.5; `trading.py` P4.3 deferred), and P5 release gates remain open. Advisory Ruff baseline remains. P2 has not yet been re-run against managed Supabase. The active plan is **`PRODUCTION_READINESS_PLAN.md`**; see `AUDIT_MEMORY.md` → “2026-12-11 P2 Tenant Isolation Verification”. Windows MT5 worker live setup completed for tenant local profile 6; live execution allowed for the local tenant. Public signup remains disabled.

Phase D store wrappers: decision (2026-12-14) is PWA-only. No store submission. Reopen only if metrics or business needs change.

## Current product state

- The institutional UI shell, eight workspaces, typed projections, session/CSRF auth, tenant schema, profile encryption, and worker scaffolding exist.
- P0 closure (2026-12-09): all P0 tasks complete, negative suites green, tag `production-p0-auth-2026-12-09`. P1 closure (2026-12-11): PostgreSQL RLS/worker fencing verified as `beacon_app`, tag `production-p1-rls-worker-fencing-2026-12-11`. P2 closure on CI/local evidence (2026-12-11): commit `ff607a4`, CI run `48770689333`; managed Supabase re-run still pending.
- The project is **trusted-local / development only** until the P5 release gates of `PRODUCTION_READINESS_PLAN.md` are complete.
- **PWA Phase A implemented 2026-12-14 (`e616ce4`):** public manifest, root-scope service worker with network-first static caching, offline page, app icons, install/update banners, and security headers with `no-store` for authenticated responses. `tests/test_pwa.py` covers the assets and headers. A real-phone install test is still pending; the preview proxy returns 403 for Chrome's credential-less manifest fetch. Public installability remains gated until P5. Phases B–D are not started.
- Existing strategies remain in `RESEARCH`; there is no live-trading evidence.
- The next development program is production hardening. Feature work added on `production-readiness` after 2026-12-29: forex course version 1 (migration `000063`), credit buckets and top-ups (migration `000064`), referral codes/attributions with 100 bonus credits (migration `000065`), mobile parity, and cross-pair Signals opportunities.

## UI/UX objective

Build a professional control surface that lets an operator understand portfolio state, market context, strategy health, execution quality, and operational risk in seconds. The interface must prioritize capital preservation, auditability, and unambiguous system state over visual spectacle or trading frequency.

**Client delivery direction (2026-12-08):** ship the existing FastAPI/Jinja UI as an installable PWA before considering native/store wrappers. The plan covers manifest/service worker, standalone launch, bottom-tab mobile shell, install flow, safe-area/touch UX, offline states, and optional push. It is sequenced after the P0 authorization boundary and tenant-safe projections. See `PWA_APP_INTERFACE_PLAN.md`.

**PWA progress (2026-12-14):** Phase A (installable foundation) is implemented in `e616ce4`. Phase B (app-like mobile shell) is implemented: five bottom tabs with a More sheet, sticky compact top bar, safe areas, bottom-sheet confirmation dialog, labelled table cards on phones, View Transitions, and manifest shortcuts. Installability is staging-only and stays gated until P5. Pull-to-refresh and skeleton loaders are intentionally not added. Phase C (offline awareness and push) has started: an offline banner, disabled write actions while offline, and an expired-session banner that returns the operator to the same route after sign-in. On reconnect the page re-reads itself with a safe GET (no-store, same origin) and swaps only `data-recheck` nodes in place, so no full reload is needed; a freshness line shows the check time. Marked values exist on Command Center, Positions & Execution and Portfolio & Risk; add the attribute to any new live value. Data tables refresh by id (or order when they have no id) and re-apply the typed filter and phone card labels; a table with row controls is skipped. Push is built: a device opts in from the More sheet, and the push message is empty while the worker fetches a short generic alert list over the cookie session. VAPID keys come from `PUSH_VAPID_PUBLIC_KEY` / `PUSH_VAPID_PRIVATE_KEY`; development falls back to one in-process key. The server stores the endpoint against tenant, user and session, and revokes it on logout or on a 404/410 answer. A real-device delivery test is still open: the cloud browser stores the subscription and the worker fetches the pending list, but it denies notification permission, so no notification could be shown. Real-device testing remains open.

**PWA open items (2026-12-14):**

- **OPEN:** real-device install test on Android and iOS, including standalone launch, safe areas and the update banner.
- **OPEN:** Lighthouse installability audit on a public HTTPS origin.
- **FIXED 2026-12-14:** static assets used a one-year `immutable` HTTP cache and could serve an old `mobile-nav.js` despite the network-first worker. Static responses now send `Cache-Control: no-cache` and revalidate. Hashed asset URLs remain a later optimization.
- **FLAW:** mobile navigation is one scrolling strip of eight workspaces, with no primary/secondary split and no More sheet.
- **FLAW:** no `PWA_ENABLED` flag exists; public routes and headers ship on every deployment, so only written policy gates installability.

## Non-negotiable product principles

1. Risk state is always visible. Environment, dry/live mode, broker connectivity, emergency halt, reconciliation, database readiness, stale data, and last successful cycle belong in the persistent application header.
2. Read-only is the default. Mutating controls are visually distinct and require appropriate authentication, reason capture, and confirmation proportional to impact.
3. Entries and exits must never look equivalent. Risk-increasing actions use stronger friction; protective exits remain available during entry halts.
4. No metric without context. Every performance value shows evaluation stage, date range, sample size, cost basis, and data freshness.
5. No false precision. Missing evidence is displayed as `Insufficient evidence`, never zero or a fabricated score.
6. Accessibility is a release criterion: keyboard operation, visible focus, semantic landmarks, WCAG AA contrast, text alternatives, and no color-only state encoding.
7. Mobile is a full trading companion. Capital-impacting controls are available on every device with the same server authorization, typed confirmation, and audit reason; emergency entry halt is available everywhere.
8. The UI must not bypass backend lifecycle, risk, idempotency, or execution controls.

## Target information architecture

Use a persistent left navigation rail, compact top status bar, and page-level command area.

### 1. Command Center

The default landing page answers: Is the system safe, what is it doing, what changed, and what needs attention?

- Equity, realized/unrealized P&L, drawdown, available capital, gross/net exposure.
- Persistent environment and execution posture banner.
- Emergency entry halt and live-arming state.
- Broker, market-data, reconciliation, database, worker, and alert health.
- Open positions with risk-at-stop and next management action.
- Current market regime and multi-timeframe directional hierarchy.
- Active incidents, rejected risk decisions, and stale-data warnings.
- Daily risk consumption against hard limits.
- Recent execution and operational timeline.

### 2. Market Intelligence

- Instrument watchlist with regime, volatility, spread, session, freshness, and opportunity state.
- Hierarchical timeframe matrix: Daily bias, 4H structure, 1H opportunity, 15M setup, 5M execution, optional 1M refinement.
- Explicit disagreement display; do not imply that every timeframe must agree.
- Structure annotations: support/resistance, BOS, CHOCH, liquidity sweep, FVG, order block, displacement.
- Trade-idea drawer with hypothesis, entry zone, invalidation, targets, R multiple, expiry, and contributing strategies.
- Initially use server-generated data tables and lightweight SVG/CSS visualizations. Do not add a charting dependency until requirements and licensing are reviewed.

### 3. Strategies

- Registry table with lifecycle, enabled state, hypothesis, supported timeframes, suitable regimes, allocation, and evidence freshness.
- Strategy detail page with tabs: Overview, Logic, Scorecards, Regimes, Attribution, Parameters, Experiments, Audit Trail.
- Lifecycle progression visualization:
  `RESEARCH → BACKTESTING → VALIDATION → PAPER_TRADING → ACTIVE`
  plus `UNDERPERFORMING`, `SUSPENDED`, and `RETIRED` branches.
- Activation readiness checklist driven entirely by backend evidence.
- Standalone performance and marginal portfolio contribution displayed separately.
- Parameter changes require before/after comparison, reason, actor, and immutable audit evidence.

### 4. Portfolio & Risk

- Portfolio exposure by instrument, currency leg, strategy, direction, and factor.
- Correlation matrix and concentrated directional exposure warnings.
- VaR, expected shortfall, volatility target, drawdown, daily/weekly loss, and loss-streak consumption.
- Risk-decision inspector showing every rule as Passed, Failed, or Not Evaluated.
- Proposed-trade preview showing standalone risk and marginal portfolio effect before execution.
- Risk-limit editor reserved for administrators; show units, defaults, allowed range, current value, proposed value, and restart requirements.

### 5. Positions & Execution

- Open-position blotter with broker ticket, strategy attribution, entry/fill, quantity, current stop, targets, R multiple, realized/unrealized P&L, and management stage.
- Order and fill journal with intended versus actual price, spread, slippage, fees, latency, reconciliation, and idempotency identifier.
- Position detail timeline: signal → risk decision → order submission → fills → amendments → partial exits → close.
- Queue monitor for queued, claimed, filled, failed, and stale MT5 jobs.
- Exact-ticket identity must be visible before any manual amend or close action.
- Manual entry is out of scope until explicitly authorized. UI work must not introduce it implicitly.

### 6. Research Lab

- Experiment catalog with immutable artifact hash, dataset fingerprint, strategy, stage, status, and creation time.
- Backtest launcher with explicit train/validation/OOS boundaries and cost-source disclosure.
- Results tabs: Summary, Equity/Drawdown, Trade Distribution, Walk Forward, Sensitivity, Bootstrap, Monte Carlo, Regimes, Costs.
- Portfolio comparison workspace showing candidate standalone performance versus marginal portfolio impact.
- Empirical cost-profile viewer by provider, symbol, session, sample count, and observation window.
- Clear labels distinguishing configured fallback costs from empirical profiles.

### 7. Operations

- Service health, database readiness, migrations, broker connectivity, market-data freshness, queue worker, reconciliation, alert delivery, and last backup/restore drill.
- Incident list with severity, owner, status, timestamps, details, and resolution evidence.
- Staged deployment-evidence ladder from historical testing through gradual scaling.
- Alert delivery journal with attempts and errors.
- Backup/restore and secret-rotation evidence; never render secret material.
- Audit log optimized for filtering and export.

### 8. Administration

- MT5 profiles, symbol mappings, execution pair permissions, notification destinations, access/session management, and non-secret configuration.
- Credentials remain masked and write-only.
- Separate save, test, activate, and delete actions. Testing a profile must not activate it.
- Show whether a change applies immediately, on next cycle, or after restart.

## Persistent application shell

### Top status bar

- Product name and current workspace/account.
- Environment badge: Development, Paper, Controlled Live, or Live.
- Execution badge: Dry Run, Disarmed, Armed, Entry Halted.
- Data freshness and last successful update.
- Broker/reconciliation/database health icons with text labels.
- Notifications and current operator menu.

### Navigation rail

- Command Center
- Market Intelligence
- Strategies
- Portfolio & Risk
- Positions & Execution
- Research Lab
- Operations
- Administration

Navigation items display small attention counts only for actionable conditions, not general activity.

### Global safety banner

Display a non-dismissible banner for any of:

- Live environment or armed execution.
- Emergency entry halt.
- Reconciliation mismatch.
- Stale or unavailable market data.
- Database not production-ready.
- Broker disconnected.
- Critical unresolved incident.

## Interaction and safety patterns

### Mutation levels

- Level 0 — Read-only: no confirmation.
- Level 1 — Reversible preference: inline confirmation and toast.
- Level 2 — Trading configuration: modal summary, reason required, actor recorded.
- Level 3 — Capital-impacting control: re-authentication/control key, typed confirmation phrase, explicit scope, reason, and audit record.

Emergency entry-halt activation should be fast: one prominent action plus mandatory reason. Releasing the halt requires stronger confirmation and a current health checklist. Live arming is separate from starting automation and must never be combined into one button.

### Feedback

- Use inline result panels for consequential operations; toasts are supplemental only.
- Show request state: Pending, Accepted, Broker Confirmed, Reconciled, Failed.
- Never present an API acceptance as a fill confirmation.
- Error messages include a human explanation, affected scope, safe next action, timestamp, and trace/reference ID.
- Disable duplicate submissions while preserving idempotency keys.

## Visual system

Adopt a restrained institutional dark theme with an optional light theme later.

- Use design tokens in `app/static/css/tokens.css` for color, typography, spacing, radius, elevation, and motion.
- Reserve red for critical/failed, amber for warning/degraded, blue for informational, green for healthy/confirmed, and neutral gray for unavailable/not evaluated.
- Profit and loss must include signs, labels, and icons—not color alone.
- Use tabular numerals for prices, quantities, percentages, and timestamps.
- Prefer compact 8px spacing increments, 12-16px control heights, and dense but scannable tables.
- Avoid glass effects and large decorative gradients in high-density operational views.
- Motion is limited to state transitions and must respect `prefers-reduced-motion`.

## Responsive behavior

- ≥1440px: full navigation rail and multi-column operational layout.
- 1024-1439px: compact rail and two-column panels.
- 768-1023px: drawer navigation; tables retain horizontal scrolling and sticky identity columns.
- <768px: monitoring cards and essential incident/emergency controls only. Hide or block complex risk-limit and live-arming mutations with an explanatory message.

## Technical implementation direction

Preserve FastAPI, Jinja, and progressive enhancement for the first program increment.

Target structure:

```text
app/
  api/
    dashboard.py
    market_intelligence.py
    strategies.py
    risk.py
    execution.py
    research.py
    operations.py
    administration.py
  services/
    dashboard.py
    ui_projections.py
  templates/
    base.html
    partials/
      status_bar.html
      navigation.html
      safety_banner.html
      metric_card.html
      data_table.html
      confirmation_dialog.html
    pages/
      command_center.html
      market_intelligence.html
      strategies.html
      strategy_detail.html
      portfolio_risk.html
      positions_execution.html
      research_lab.html
      operations.html
      administration.html
  static/
    css/
      tokens.css
      base.css
      components.css
      pages.css
    js/
      api-client.js
      app-shell.js
      dialogs.js
      tables.js
      pages/
```

Implementation rules:

- Extract inline CSS and JavaScript before significant visual redesign.
- Keep page projections read-only and typed; do not pass ORM rows directly to templates in new code.
- Add summary endpoints rather than making the browser combine many unrelated APIs.
- Use UTC timestamps in APIs and localize in the browser with the original UTC value available.
- Centralize fetch behavior, control-key handling, CSRF/security decisions, error normalization, and request IDs.
- Use polling with freshness metadata initially. Evaluate Server-Sent Events for health, position, and incident updates after the page split; do not introduce WebSockets without a demonstrated requirement.
- Avoid a SPA framework and new build chain during the first two phases. Reassess only if interaction complexity exceeds progressive enhancement.

## Required UI projection contracts

Create stable, versioned response models for:

- `CommandCenterSummary`
- `SystemHealthSummary`
- `MarketIntelligenceRow`
- `StrategyRegistryRow` and `StrategyDetail`
- `PortfolioRiskSummary`
- `PositionBlotterRow`
- `ExecutionTimelineEvent`
- `ResearchExperimentSummary`
- `OperationsSummary`

Every projection includes `as_of`, `freshness_seconds`, and an explicit `status` or evidence state where relevant.

## Implementation sequence

### UI-P0 — Foundation and safety shell

1. Add static asset mounting and extract CSS/JavaScript from the monolithic dashboard.
2. Create `base.html`, navigation, top status bar, and global safety banner.
3. Introduce design tokens, accessible focus states, semantic landmarks, and reduced-motion support.
4. Build a typed command-center summary projection and modular dashboard router.
5. Implement mutation-level confirmation components and standardized API error panels.
6. Preserve all current controls and endpoint behavior during extraction.

Acceptance:

- No inline application CSS or page JavaScript remains in `dashboard.html`.
- Existing backend and UI integration tests pass.
- Mode, emergency halt, stale data, reconciliation, broker, and database state are visible without scrolling.
- Keyboard-only navigation and control activation are tested.

### UI-P1 — Command Center, risk, and execution

1. Implement Command Center cards, attention queue, risk consumption, open positions, and operational timeline.
2. Build Portfolio & Risk with exposure breakdown, correlation, VaR/ES, drawdown, and rule-by-rule decision inspection.
3. Build Positions & Execution blotters and exact-ticket event timelines.
4. Add safe management-action dialogs and pending/confirmed/reconciled status presentation.
5. Add server-side pagination, filtering, and CSV export for large journals.

Acceptance:

- An operator can identify the largest current risk and failed control within 10 seconds.
- Order acceptance, fill confirmation, and reconciliation are visually distinct.
- No position mutation can omit its exact broker ticket or audit reason.

### UI-P2 — Strategies, market intelligence, and research

1. Implement lifecycle registry and strategy detail workspace.
2. Build the multi-timeframe hierarchy and disagreement visualization.
3. Implement research experiment catalog and evidence-first result views.
4. Add standalone-versus-portfolio comparison and empirical-cost disclosure.
5. Add lifecycle transition readiness checklists and evidence drill-down.

Acceptance:

- Every strategy displays lifecycle and a measured or insufficient-evidence scorecard.
- No lifecycle transition appears available when backend prerequisites fail.
- Timeframe roles are clear without requiring universal agreement.
- Backtest results always disclose splits, sample size, costs, and artifact hash.

### UI-P3 — Operations, administration, and production hardening

1. Implement operations health, incidents, alerts, deployment evidence, backup/restore, and rotation evidence.
2. Rebuild MT5 profile administration with masked/write-only secrets and separate test/activate flows.
3. Add role-aware navigation and action authorization presentation.
4. Add responsive monitoring layouts, print/export views, light performance profiling, and empty/loading/error states.
5. Evaluate SSE for live status updates after measuring polling behavior.

Acceptance:

- Critical incidents and failed alerts are visible globally.
- Backup/restore and secret-rotation evidence can be audited without exposing paths or secrets unnecessarily.
- Mobile can perform capital-impacting changes with typed confirmation and audit reason; no control is desktop-only.
- Core pages meet WCAG AA automated checks and manual keyboard review.

## Testing plan

- Template rendering tests for every page and major empty/degraded state.
- API projection schema tests and permission tests.
- Playwright flows for navigation, filters, confirmations, emergency halt, lifecycle inspection, and profile test/activation separation.
- Accessibility checks using axe plus manual keyboard and screen-reader spot checks.
- Responsive screenshots at 375, 768, 1024, and 1440 widths.
- Visual regression baselines for safety banners, risk failures, stale data, and live-armed state.
- Performance budgets: initial HTML under 250 KB, no blocking third-party scripts, and Command Center usable within 2 seconds on the target local network.
- Security checks for masked secrets, control-key handling, authorization failures, injection-safe rendering, and no sensitive values in browser logs.

## Deferred decisions

- Charting library selection.
- SPA framework adoption.
- WebSocket transport.
- Manual order-entry interface.
- Multi-tenant white-label theming.
- Native mobile execution controls.

These require explicit evidence or authorization and must not be assumed during UI-P0.

## UI implementation completion — 2026-12-02 (status revised 2026-12-08)

UI-P0 through UI-P3 shipped the eight-workspace FastAPI/Jinja interface, typed/versioned projections, and disarmed-by-default controls. The persistence head is now `20261213_000031_api_keys_notifications` (report below supersedes the older `20261202_000018` line).

However, the 2026-12-08 audit does not support the original “complete and verified” wording. **P0 closed on 2026-12-09; the failure bullets below are historical evidence for the P0 regression tests.**

- The passing suite was **148 passed with 10 skipped** PostgreSQL/worker tests, not 145 or 148/148. After the original P0 commits it was **152 passed, 10 skipped**; the four added tests were route-registration checks, not negative auth tests. The 2026-12-09 closure suite is **176 passed, 10 skipped** with real negative coverage.
- No runnable Playwright config/tests were found; only `.playwright-cli` snapshots from 2026-12-02 are present, so browser coverage is not reproducible.
- `/legacy-dashboard` originally had a `require_platform_access` dependency whose intended 307/410 branch was unreachable and whose dev path called stale unscoped services. **Fixed 2026-12-09:** production returns 307/410; development renders the tenant-scoped projection.
- `UiProjectionService` exposed platform-wide deployment evidence, restore drills, secret rotations, global strategies, and global emergency state to every authenticated tenant. **Fixed 2026-12-11 (P2):** tenant builds filter evidence by `tenant_id`, return no strategy registry, and read tenant-scoped emergency state; `build_platform()` retains platform data.
- The header’s emergency/reconciliation values are global, not tenant runtime state. **Emergency state is now tenant-scoped; reconciliation process state remains global (P3/P4 follow-up).**
- **P0 re-audit (HEAD `6abdd8e`, superseded 2026-12-09): the P0 exit gate failed at that time.** Anonymous `POST /api/bot/pairs` and `/api/settings/pro-analysis-overlap` returned 200 with `LEGACY_CONTROL_API_ENABLED=false`; `GET /api/risk/emergency-stop` returned 500 from a shadowed duplicate; `PositionManagementService.close_symbol` closed both tenants; queued jobs used the global `local` owner; the legacy `scope="global"` halt was ignored. Each item now has a passing negative test.

The UI shell is implemented; tenant-safe projections passed their P2 gate on 2026-12-11. The two-tenant API matrix is expanded but not exhaustive: `tests/test_two_tenant_matrix.py` now has 39 scenarios; remaining private resources are tracked in `PRODUCTION_READINESS_PLAN.md` P2.5/P5.

## Scale and growth (2026-12-13)

Decision, recorded in [`SCALE_GROWTH_PLAN.md`](SCALE_GROWTH_PLAN.md):

- **Keep Supabase** for PostgreSQL. Free is staging only (500 MB, no backups, pauses after 7 days of low activity). Pro at $25/month gives 8 GB, 250 GB outgoing data, daily backups and no pausing.
- **Remove Netlify from the request path.** Its credit plans charge 20 credits per GB of bandwidth and count proxied API answers as bandwidth, so the free 300 credits cover about one live dashboard user. Our cookies and CSRF also need one origin.
- **Preferred front door: Cloudflare Free** in front of the one container host, with pages and API on the same hostname. Then Cloudflare Pro only if a customer wants a written uptime promise.
- Netlify removal runs in five steps (N1 to N5): record the decision, give the app its own hostname, prove one origin for cookies and CSRF, move the DNS name, then delete `netlify.toml` and `tools/netlify_build.py` after 30 quiet days. Keep the Netlify site alive as the rollback until then.
- Database growth: session pooler 5432 at first; shared pooler in transaction mode on 6543 only with `prepare_threshold=None` and `NullPool`, because psycopg3 prepares statements by itself and that breaks in transaction mode.

## Container image (2026-12-13)

The web tier image is host-neutral. `docker/entrypoint.py` reads `PORT` (default 7860), turns on `--proxy-headers`, and stops with one sentence on a bad port. The container runs as the non-root user `beacon` (uid 10001). `compose.yaml` uses `APP_PORT` for the container and `WEB_PORT` for the machine. Proved locally: build ok, `PORT=8080` served `/health` with `{"status":"ok"}`, Docker reported `healthy`. Not yet run on a real host or against Supabase.

## UI/UX design plan (2026-12-13)

[`UI_UX_DESIGN_PLAN.md`](UI_UX_DESIGN_PLAN.md) maps every screen to the projection keys and endpoints it already reads, and lists the small backend additions it needs. It is a plan only; no markup has been rewritten. Five phases: UI-1 trust layer (freshness, evidence badges, empty states), UI-2 action feedback (toasts, command receipts, idempotency, `401` re-auth), UI-3 server-paged tables, UI-4 screen refinement, UI-5 app shell. Two defects found while writing it: `app-shell.js` polls `/api/tenant/runtime` for `last_run`/`last_error` that the endpoint does not return (it overwrites correct values with `Never` after 30 s), and tenant scope returns `strategies: []`, so the Strategies page shows "0 registered" to normal users.

## Trading app layout plan (2026-12-24)

[`TRADING_APP_LAYOUT_PLAN.md`](TRADING_APP_LAYOUT_PLAN.md) is the approved plan to move the UI from the current dashboard layout to a trading-workstation layout on desktop and a chart-first app layout on mobile. It was written after reviewing every main page with screenshots at 1440 px and 390 px. It lists the gaps against TradingView, MT5, Bloomberg-style terminals, Binance/Bybit, and Robinhood/Webull. It gives the target desktop shell (icon rail, top strip, watchlist, chart, right order ticket, bottom dock), the target mobile shell (compact header, chart-first, sticky Buy/Sell, bottom sheet), page-by-page changes, four implementation phases, files, and guardrails. The coding agent must follow it exactly and must not change auth, CSRF, API contracts, or existing tests. Start with Phase 0 and the desktop Command Center shell.

## SaaS membership plan (2026-12-13)

[`SAAS_MEMBERSHIP_PLAN.md`](SAAS_MEMBERSHIP_PLAN.md) turns the product into a plan-gated membership service. Four plans (`PAPER` free, `TRADER` $49, `DESK` $149, `ENTERPRISE` custom), a stable feature-code catalog, and these rules: locked features stay visible, a downgrade never blocks an exit, live execution stops at once on downgrade, reads stay open for 30 days in grace. Code today has only `TenantEntitlement(plan_code, max_profiles, max_active_workers, live_execution_allowed)` and three quota helpers; the plan adds `plans`, `subscriptions`, `subscription_events`, `usage_counters`, `tenant_invites` and `invoices` (migration 27), a single `require_feature`/`require_quota` gate, 402/429/403 error codes, Stripe Checkout + portal + webhook inbox, and roles OWNER/ADMIN/TRADER/VIEWER with seats. Six phases M1–M6; M1–M3 work before Stripe with manual grants.

**M1 is done (2026-12-13).** `plans` and `subscriptions` tables, the four entitlement snapshot columns, migration `20261213_000027_saas_plans` with seed and backfill, `app/services/plans.py` (catalog is the source of truth in code), registration through `provision_tenant_plan()`, `GET /api/plans` and `GET /api/billing/plan`. Evidence: SQLite `334 passed`, PostgreSQL RLS `6 passed`, migration up/down and legacy backfill covered. **M2 is done (2026-12-13).** `app/services/entitlements.py` holds the gates; 402/429/403 handlers live in `app/main.py`. Gated: backtests, portfolio and batch backtests, CSV and audit exports, `SET_AUTOMATION`/`RUN_CYCLE` commands, and the second MT5 profile. Never gated: emergency halt, pair/volume commands, exits, privacy requests. Quotas use the new `usage_counters` table (migration 28). Evidence: SQLite `342 passed`, PostgreSQL RLS `6 passed`, migration seed compared to `PLAN_CATALOG` row by row. **M5 picker and repair (2026-12-13).** Sign-in page and account top bar both carry a workspace picker (shown only with more than one workspace; home marked, opens by default). **Picker data now comes after the password check only.** The first build's public `GET /api/auth/workspaces?email=` was removed in fix 3: it leaked names and roles. Sign-in is probe-first: `workspaces_only` checks the password and returns the list with no session, then Continue signs in once with the chosen `tenant_id`. No script stores the list (`beacon.workspaces` writes removed), register/switch answers omit the field, and `GET /api/me/csrf` re-mints the token for new tabs. A wrong password returns no list. **M5 fix 5 display (2026-12-13).** The sign-in form is one column (`.login-form` in `components.css`, full panel width for the picker); the duplicate `#workspace-help` element and its script writes are gone, so the password-accepted message shows once in the status line. Probe-first flow unchanged. Evidence: `tests/test_members.py` 18 pass, wider set 109 pass, browser check confirms full-name picker and single message, Atlas choice still opens as TRADER. The top bar picker is one row (`.topbar-actions .field` and `.select` in `base.css`); the shared `.field` grid style stacked it full-width. `repair_home_tenants()` restores home for accounts the first M5 build moved (own active personal workspace + accepted invite for the current home + personal workspace older than the acceptance); the invited membership stays, a second run changes nothing, and `login_user` runs it per account so a moved account self-repairs at next sign-in. Evidence: `tests/test_members.py` 17 pass, wider set 108 pass, ruff clean. **M5 seat-gate and accept-flow fix (2026-12-13).** The seat gate reads `max_members` from the stored snapshot (`TenantEntitlement.limits_json`) through `entitlements._limits`, with the catalog only as the empty-snapshot fallback. Accepting an invite now adds a membership only: the home workspace (`AppUser.tenant_id`) does not move and no session ends. The joined workspace is opened by choosing it at sign-in (`tenant_id` on the login request) or with `POST /api/me/workspaces/switch`; `GET /api/me/workspaces` lists every active workspace, home first. Removing a member ends only sessions in that workspace. Evidence: `tests/test_members.py` 15 pass, wider set 106 pass, ruff clean. **M3 is done (2026-12-13).** The top bar shows the plan badge, `partials/locked_panel.html` renders every locked feature with the plan that unlocks it (Command Center automation, Research Lab portfolio and export, Positions export, Administration second profile), `/pricing` is public, and `/ui/billing` is read-only and renders `GET /api/billing/plan`'s payload. 'Plan & usage' is the ninth nav item. Viewed in a browser on a local server: pricing, billing, badge and locked panels render; Enterprise price shows `Custom`. Evidence: SQLite `347 passed`, ruff clean. **M4 is done (2026-12-13).** Billing is provider-neutral: `app/services/billing_gateways.py` holds four adapters (Stripe, Paystack, Coinbase Commerce, and a custom signed gateway for Bybit Pay or an own checkout); `app/services/billing.py` holds checkout, portal, the webhook inbox, the event state machine, trial, dunning and the invoice mirror. New tables `billing_webhook_events` and `invoices`, plus `subscriptions.trial_used`, in migration `20261213_000029_billing_gateways` with RLS and manifest entries. Endpoints: checkout, portal, invoices, trial, providers, webhook, and a platform-admin maintenance job. Evidence: `tests/test_billing_gateways.py` 14 pass, route matrix 7 pass, full SQLite suite `361 passed, 17 deselected` (the one failure in that run was the route matrix before its public-route entry was added; it passes after), billing page viewed in a browser with Stripe keys set. Gateways are off until keys exist (`BILLING_ENABLED=true`), so nothing charges anyone yet. **M5 is done (2026-12-13).** `app/services/members.py` owns invites, roles and seat quotas: one seat per active member plus one per open invite against the snapshot's `max_members`, over-seat is 429 `QUOTA_EXCEEDED`. OWNER invites/removes/changes roles; ADMIN invites (not as ADMIN) and removes but never the owner; TRADER cannot invite; VIEWER reads. Last owner is protected. `tenant_invites` (hash only, seven days, single-use) lands in migration `20261213_000030_tenant_invites` with RLS and a manifest entry. Accepting moves the account and its sessions to the inviting tenant (`AppUser.tenant_id` follows, old sessions revoked); a session's tenant now comes from the session row. `/ui/members` is nav item ten. Evidence: `tests/test_members.py` 12 pass, wider set 103 pass, migration up/down/re-upgrade on SQLite, ruff clean. Not pushed. Next is M6 (product extras).

## Status — 2026-12-13 (P4.6 documentation truth pass)

Measured at commit `9ba94ce` (P4.5). This section supersedes older counts above.

- Migration head: `20261213_000031_api_keys_notifications` (32 revisions). The `20261211_000025` merge joins the two `000023` branches, so the head is unique.
- RLS manifest: 33 tenant tables in `app/services/rls_manifest.py`.
- Line counts: `app/main.py` 423, `app/api/pages.py` 419, `app/services/bot_runtime.py` 390, `app/services/trading.py` 3226 (P4.3 deferred), `app/config/__init__.py` 479, `app/models/__init__.py` 68. Dead duplicates `app/config.py` and `app/models.py` are deleted (P4.1).
- P3 is built locally. P4.1, P4.2, P4.4, and P4.5 are done. P4.3 (`trading.py` facade) and P5 release gates remain open.
- Tests: a fresh run of ten test files (billing, config, import, members, SaaS plans/tenancy, API keys/notifications, RLS manifest) passed 105 tests on 2026-12-13. The wider set recorded in `CHANGELOG.md` (139 + 37 in `test_app.py`) passed before this doc-only change. Ruff fatal checks (`E9/F63/F7/F82`) pass; the full Ruff baseline stays advisory.

## Next action

Provision the managed staging stack (Supabase PostgreSQL, a container host running the repo Dockerfile, Netlify front door, separate Windows MT5 worker), reproduce P1/P2 there, then execute P3–P5. The UI shell is not the blocker; managed-environment evidence and the remaining SaaS lifecycle are.

---

# MULTI-USER SAAS TENANCY AND MT5 PROFILE ISOLATION PLAN

Planned: 2026-12-02. Status: **FOUNDATION IMPLEMENTED; PRODUCTION HARDENING IN PROGRESS** — see `PRODUCTION_READINESS_PLAN.md`.

## Objective

Transform Beacon from a trusted single-operator process into a multi-user SaaS application in which every request is bound to an authenticated principal and every private record is scoped to that principal's personal tenant. A logged-in user must be able to list, create, test, activate, preview, and delete only that user's MT5 profiles. Supplying another user's profile ID, `owner_id`, header, query parameter, export name, or background-job ID must never disclose whether that resource exists.

The first SaaS release will create one non-shareable personal tenant per user. Organization sharing, delegated trading, support impersonation, and white-label tenancy remain explicitly out of scope until separate authorization and audit designs are approved.

## Current-state findings

### Reusable foundations

- `AppUser`, `MobileSession`, `MobileAuthService`, hashed session tokens, session expiry/revocation, and authentication rate limiting already exist.
- Mobile profile endpoints derive `owner_id` from `require_mobile_session`; tests already cover two-user separation for portions of that API.
- `Mt5Profile.owner_id` and `Mt5ExecutionJob.owner_id` exist, profile secrets are encrypted, serializers mask passwords, and most profile service methods can apply an owner filter.
- PostgreSQL is already mandatory for live production and can provide row-level security as a defense-in-depth boundary.

### P0 isolation defects blocking public launch

1. Desktop `/api/mt5/profiles` routes trust caller-controlled `X-Owner-Id` or `owner_id` query values. A control key proves operator access but does not prove ownership; this is an IDOR/cross-user disclosure boundary.
2. `require_profile_owner` and `resolve_profile_owner` accept identity from the request instead of deriving it from the authenticated session.
3. `Mt5ProfileService.list_profiles`, `get_profile`, and `get_active_profile` permit `owner_id=None`, creating an unsafe unscoped query mode.
4. Institutional UI context is hard-coded to `owner_id="local"`; it has no logged-in web principal.
5. The browser stores an operator control key in `sessionStorage`; this is not a user authentication or tenancy mechanism.
6. Profile responses expose internal `owner_id` values unnecessarily, and user owner IDs are derived from email prefixes rather than opaque identifiers.
7. `mt5_profiles.owner_id` has no enforced foreign key to an authenticated user/tenant and there is no database constraint guaranteeing one active profile per owner.
8. Application settings, `TradingService`, `bot_state`, selected symbols, scheduler state, and the MetaTrader connection are process-global. Activating a second user's profile can mutate the first user's runtime context.
9. Trades, execution requests, broker journals, risk decisions, managed positions, and several exports/projections are not consistently tenant-keyed. Protecting only `mt5_profiles` would leave indirect disclosure and cross-account action paths.

## Target tenancy model

Introduce these durable identities:

- `users`: authentication identity with an opaque UUID primary key; email is login data, not an ownership key.
- `tenants`: opaque UUID primary key and lifecycle/status fields.
- `tenant_memberships`: `(tenant_id, user_id, role, status)` with roles initially limited to `OWNER` and platform-only `SUPPORT_ADMIN` outside tenant routes.
- Each signup transaction creates one personal tenant and one `OWNER` membership. Personal tenants cannot add members in the first release.
- `CurrentPrincipal`: immutable request context containing `user_id`, `tenant_id`, membership role, session ID, authentication method, and request/trace ID.

All private-domain service methods receive a required `TenantScope`; none accepts an optional tenant or caller-supplied owner. Resource lookup uses `(tenant_id, resource_id)` in one query and returns a generic `404` for missing or foreign resources.

## Data classification and ownership

### Tenant-private tables

Add a non-null `tenant_id` foreign key and indexed tenant/resource access path to:

- `mt5_profiles`, `mt5_execution_jobs`
- `trades`, `execution_requests`, `broker_fill_journal`, `broker_position_journal`
- `risk_control_state`, `risk_control_events`, `account_risk_ledger`, `risk_decisions`
- `strategy_trade_attribution`, tenant strategy allocations/overrides, and user-created research experiments
- `position_management_state`, tenant incidents, tenant alert deliveries, and notification destinations

`created_by_user_id` and `updated_by_user_id` are audit fields, not authorization substitutes.

### Platform-shared tables

The canonical strategy registry, approved platform strategy versions, public market data, and anonymized execution-cost aggregates may remain platform-scoped. Tenant observations must be stored separately and aggregated only after minimum cohort/privacy thresholds. Deployment evidence, restore drills, secret-rotation evidence, and platform incidents remain accessible only through separately authenticated platform-admin routes.

### Database enforcement

- Foreign keys: every tenant-private row references `tenants.id`; sessions reference `users.id`.
- Unique constraints are tenant-qualified. For MT5 profiles, add label uniqueness if desired as `(tenant_id, normalized_label)` and a PostgreSQL partial unique index allowing at most one active profile per tenant.
- PostgreSQL Row-Level Security policies require `tenant_id = current_setting('app.tenant_id')::uuid` for select/insert/update/delete. The application sets this with `SET LOCAL` inside each transaction and never through a pooled session-global setting.
- The application service account must not own/bypass RLS policies. A distinct migration/admin role performs schema operations.
- Service-layer tenant predicates remain mandatory so SQLite unit tests and non-RLS code paths fail safely too.

## Authentication and session design

Unify mobile and web authentication behind `CurrentPrincipal`:

1. Keep bearer/session-token support for mobile clients.
2. Add web login/logout/session endpoints using a `Secure`, `HttpOnly`, `SameSite=Lax` or stricter session cookie. Do not place bearer tokens or control keys in browser storage.
3. Add CSRF protection for cookie-authenticated mutations, rotate session tokens after login and privilege changes, and revoke all sessions after password reset or user deactivation.
4. Upgrade password storage through a versioned password-hash service, preferably Argon2id, with transparent rehash on successful login. Existing PBKDF2 hashes remain readable only for migration.
5. Add email verification, password reset, optional MFA for profile activation/execution controls, login audit events, generic authentication errors, and existing rate-limit integration.
6. The control API key becomes an internal platform-operations credential only. It cannot select a tenant and cannot access user profile routes.
7. Add explicit platform-admin authentication and audited break-glass procedures. Do not implement support impersonation in the initial release.

## MT5 profile API and UI contract

Replace caller-selected ownership with session ownership:

- Remove `owner_id` from `Mt5ProfileCreateRequest`, `Mt5ProfileActivateRequest`, `OwnerScopedRequest`, query strings, `X-Owner-Id`, forms, and JavaScript API calls.
- `GET /api/mt5/profiles` lists only `principal.tenant_id` profiles.
- Create/test/preview/activate/delete endpoints derive tenant and actor exclusively from `CurrentPrincipal`.
- Saved-resource operations query by both `tenant_id` and `profile_id`; foreign IDs receive the same `404` as nonexistent IDs.
- Profile list/detail payloads omit tenant IDs, encrypted values, terminal filesystem paths, raw broker errors containing local paths, and internal ownership metadata unless operationally necessary.
- The Administration page removes the editable Owner ID field, shows the signed-in account identity, and obtains all profile data server-side from the current principal.
- Add `/api/me` and a session-management view for the current user; navigation renders login/logout and role-appropriate controls.
- CSV exports, UI projections, polling endpoints, caches, and pagination queries receive the same principal scope. Cache keys must begin with the opaque tenant ID.

## Multi-user MT5 runtime architecture

Do not mutate global `Settings`, a singleton `TradingService`, or a process-global MT5 terminal session when a user activates a profile.

Target execution flow:

```text
Authenticated request
  -> CurrentPrincipal / TenantScope
  -> tenant-scoped command + idempotency key
  -> durable execution job containing tenant_id and profile_id
  -> scheduler routes job to isolated account worker
  -> worker decrypts that tenant's profile just in time
  -> dedicated MT5 terminal process/container for that active account
  -> broker confirmation and reconciliation written with tenant_id
  -> tenant-scoped projection returned to that user
```

Rules:

- Web/API processes never hold an activated user's broker credentials in mutable global settings.
- Use one isolated worker/terminal runtime per active MT5 account because the MetaTrader5 Python integration is process-global and account switching is unsafe under concurrency.
- Worker leases are keyed by `(tenant_id, profile_id)`, include heartbeats and fencing tokens, and prevent two workers from controlling the same account simultaneously.
- Queue claims always include tenant/profile scope, broker account identity, idempotency key, and expected state version.
- Automation, selected symbols, per-symbol volume, emergency halt, risk ledger, reconciliation, scheduler status, and bot state become tenant/account scoped.
- Activation changes the tenant's selected validated profile in the database; it does not directly mutate a shared runtime. Starting automation is a separate audited command.
- Credential decryption occurs only inside the assigned worker. Replace the single Fernet key with versioned envelope encryption backed by a production secret manager/KMS; persist ciphertext, key version, and non-secret fingerprint only.
- Logs, metrics, traces, and alerts may include opaque tenant/profile IDs but never credentials, login tokens, raw passwords, or account balances in platform-wide labels.

## Implementation sequence

### SAAS-P0 — Close identity and profile IDOR boundaries

1. Add `CurrentPrincipal` dependencies for web and mobile; add authenticated web login/logout and `/api/me`.
2. Protect every institutional UI/API route with session authentication, with separately defined platform-admin routes.
3. Remove request-controlled owner resolution and all browser Owner ID controls.
4. Make owner/tenant scope mandatory in `Mt5ProfileService`; delete unscoped list/get modes.
5. Scope dashboard context, profile endpoints, exports, tests, and error responses to the principal.
6. Add CSRF protection for cookie mutations and stop storing control credentials in `sessionStorage`.

Acceptance:

- Anonymous profile/UI requests return `401` or redirect to login.
- Changing headers, query values, payload fields, route IDs, pagination, or export names cannot select another user.
- User A cannot infer User B's profile existence, label, login, server, validation result, or count.
- Existing mobile authentication remains functional through the unified principal contract.

### SAAS-P1 — Durable tenant schema and defense in depth

1. Add `tenants`, memberships, opaque user IDs, required profile `tenant_id`, actor audit fields, and qualified constraints in a new Alembic migration.
2. Create a bootstrap personal tenant for every existing user. Map legacy `owner_id="local"` profiles to an explicitly configured bootstrap admin user; never guess ownership from email or broker login.
3. Add tenant IDs to all private trading, execution, position, risk, research, incident, and alert records.
4. Backfill in batches, compare source/target row counts and hashes, reject orphan rows, then enforce non-null foreign keys.
5. Enable and test PostgreSQL RLS with a non-bypass application role.

Acceptance:

- No tenant-private table contains a null/orphan tenant after migration.
- Every uniqueness/idempotency constraint is tenant-qualified where appropriate.
- Direct SQL through the application role cannot read or mutate a second tenant even if an application predicate is accidentally omitted.
- Backup/restore drills preserve tenants, memberships, RLS policies, ciphertext, and ownership counts.

### SAAS-P2 — Isolated execution and portfolio state

1. Replace global runtime profile mutation with durable tenant/profile activation commands.
2. Add a worker supervisor and isolated MT5 terminal worker contract with leases, fencing, heartbeats, retry limits, and reconciliation.
3. Tenant-scope automation, bot state, execution jobs, idempotency, trades, positions, risk limits, emergency controls, notifications, and projections.
4. Make every background loop enumerate eligible tenant/account work without reusing another tenant's service/settings object.
5. Add per-tenant quotas and concurrency limits; fail closed when a worker or tenant context is unavailable.

Acceptance:

- Concurrent User A/User B cycles use different credentials, terminals, ledgers, positions, and broker tickets.
- Activating or stopping one user's account cannot change another user's runtime, schedule, emergency state, or selected symbols.
- A worker cannot claim a job outside its leased tenant/profile scope.
- Restart/retry/reconciliation tests prove no duplicate or cross-account order submission.

### SAAS-P3 — SaaS operations, privacy, and controlled rollout

1. Add tenant-aware audit search, session/device management, account deletion/export workflows, retention policies, quotas, billing-entitlement hooks, and privacy-safe telemetry.
2. Add email verification, password recovery, MFA for sensitive controls, abuse detection, and platform-admin break-glass auditing.
3. Run threat modeling for IDOR, CSRF, session fixation/theft, cache leakage, queue poisoning, worker escape, log leakage, and tenant enumeration.
4. Add load/soak tests for many idle tenants and concurrent active workers; define worker capacity and backpressure budgets.
5. Deploy behind a feature flag to a fresh PostgreSQL staging environment, migrate synthetic multi-user data, run isolation tests, then paper trade. Public signup and live trading remain disabled until separate approvals.

Acceptance:

- Cross-tenant integration and browser suites pass for every read, mutation, export, poll, background job, and error path.
- Security review finds no high/critical tenant-isolation issue; audit events identify actor, tenant, request, resource, and result without secrets.
- Account deletion/export behavior is documented and verified against retention requirements.
- Capacity tests establish safe per-worker/per-host limits and observable backpressure.

## Required tests

- A reusable two-principal test matrix for list/get/create/test/preview/activate/delete and every profile-ID permutation.
- Header/query/body owner-injection tests proving those values are ignored or rejected.
- Foreign resource IDs return generic `404`; unauthorized requests return `401`; insufficient roles return `403`.
- Tenant-filter tests for dashboard projections, journals, CSV exports, research artifacts, alerts, positions, risk decisions, and execution timelines.
- PostgreSQL RLS tests executed using the real application role, not SQLite alone.
- Cookie security, CSRF, session rotation/revocation, logout, password reset, rate-limit, and inactive-user tests.
- Concurrency tests for one-active-profile constraints, worker leases/fencing, job claims, idempotency, and simultaneous user activation.
- Secret-safety tests ensuring passwords, ciphertext, session tokens, terminal paths, and cross-tenant identifiers never enter HTML, JSON, logs, metrics, or errors.
- Playwright flows with two isolated browser contexts proving that User A and User B see only their own profiles and account state.

## Planned code impact

- `app/models.py` and new Alembic migrations: users/tenants/memberships, tenant keys, constraints, and audit fields.
- `app/services/auth.py`: unified principal/session service and password-hash migration.
- New `app/services/tenancy.py`: `CurrentPrincipal`, `TenantScope`, membership checks, and transaction/RLS context.
- `app/services/mt5_profiles.py`: mandatory scope, composite lookups, envelope encryption, and no global runtime mutation.
- `app/main.py`: remove `require_profile_owner`/`resolve_profile_owner`, split user and platform-admin authorization, and migrate profile routes.
- `app/api/dashboard.py`, `app/services/dashboard.py`, `app/services/ui_projections.py`: principal-scoped pages and projections.
- `app/services/trading.py`, execution/position/risk services, and `app/mt5_worker.py`: tenant/account context and isolated-worker orchestration.
- `app/templates/base.html`, `pages/administration.html`, and browser JavaScript: login/session UI, no owner selector, no browser-stored control credential.
- Tests: real PostgreSQL isolation suite plus two-user API, browser, queue, worker, export, and failure-path coverage.

## Migration and rollout safeguards

- Freeze public registration until SAAS-P0 and SAAS-P1 pass; the current application remains trusted-local only.
- Take a verified encrypted backup before ownership migration and rehearse restore/rollback in staging.
- Produce a dry-run ownership mapping report for every legacy profile and require explicit approval for ambiguous rows.
- Use expand/backfill/verify/enforce/contract migrations; do not rename or drop legacy ownership columns in the same release that backfills them.
- Dual-read comparisons may be used temporarily for verification; authorization always uses the new principal/tenant path once enabled. Never fall back to caller-supplied owner data.
- Keep live trading disabled throughout migration and multi-user worker validation. Advance only through historical, isolated integration, paper, and controlled-live evidence gates.

> **Superseded (2026-12-09):** the original SAAS-P0 “next action” is complete as a foundation, and the route-wide P0 authorization boundary is now closed. P1 and P2 were verified on 2026-12-11; use `PRODUCTION_READINESS_PLAN.md` P3–P5 for the remaining SaaS lifecycle and release work.

## SaaS implementation status — 2026-12-02 (revised 2026-12-11)

The P0–P3 foundations now extend through migration `20261202_000023` (P1 added 19; P2 added 20–22 and the repair revision 23) on top of `CurrentPrincipal`/`TenantScope`, web/mobile sessions, CSRF, tenant columns, profile quotas/encryption, runtime/commands, worker leases, and audit/privacy request records.

The 2026-12-08 audit found the gaps below; P0 closed the authorization/IDOR rows on 2026-12-09, and the 2026-12-11 remediation closed P1 and P2 on CI/local evidence:

- **Auth boundary (fixed 2026-12-09):** `/api/bot/*`, `/api/settings/*`, `/api/status`, `/metrics`, `/api/ml/train`, and governance writes require platform access; journal/ML/operations/analysis execution are tenant-scoped; legacy controls require the flag + allowed IP + key. The scoped emergency-stop route is the only registered handler.
- **IDOR (fixed 2026-12-09):** `/api/positions/manage` filters by tenant; `manage_open_positions`, queued jobs, `register_entry`, `activate`, `apply`, and `close_symbol` require/filter an explicit tenant; cross-tenant tickets return 409 with no state change.
- **RLS (P1 fixed 2026-12-11):** `deploy/postgres/roles.sql` provisions `beacon_migrator` (DDL, `BYPASSRLS`) and `beacon_app` (DML, `NOBYPASSRLS`); the canonical 33-table manifest and startup guard validate `ENABLE`/`FORCE` plus a policy; the PG fixture migrates as the migrator and runs assertions as the app role. CI run `48765508488` is green.
- **Worker (P1 fixed 2026-12-11):** lease acquire/heartbeat/release use tenant transactions and `LeaseDTO`; claim/heartbeat/complete validate the live lease/fencing token; `release_stale_claims()` requeues only after the owning lease is gone/superseded/expired; no post-commit refresh remains in the worker path.
- **Data scope (P2 fixed 2026-12-11):** operations, evidence, risk-ledger consecutive losses, cost profiles/observations, research ingest, trades, positions, journals, and execution requests are tenant-qualified. Migrations 19–23 upgrade/downgrade on SQLite; migration 21 preserves legacy `global` halt ownership as `local`; migration 23 repairs databases that ran the earlier revision. Tenant projections omit the global strategy registry, and platform cost reporting is a cohort-gated, tenant-identifier-free aggregate.
- **Tests:** See the 2026-12-13 status section below for current counts. The full Ruff baseline is advisory P4; fatal `E9/F63/F7/F82` checks are blocking and pass. The two-tenant matrix is incremental, not yet exhaustive per resource/export.

This is a real foundation, not a finished SaaS. Public registration and live trading remain disabled. Execute `PRODUCTION_READINESS_PLAN.md` P3 → P4 → P5, and re-run P1/P2 against managed Supabase before treating tenant isolation and release readiness as fully verified.

## Next implementation action

Provision the managed staging stack next: Supabase PostgreSQL (`beacon_migrator`/`beacon_app`), a container host running the repo Dockerfile, Netlify front door, and a separate Windows MT5 worker host. Reproduce the migration up/down and the RLS/worker gates there, then start P3 (privacy/entitlements/token lifecycle). Do not enable public signup or live trading from CI/local evidence alone.

## Signal Engine (2026-12-20)

- Module: `app/domain/strategy/signal_engine.py` + shared `feature_engineering.py`.
- Model: `artifacts/signal_model.pkl` (44 features, classes flat/long/short).
- Integration: `TradingService` loads model, caches last signal per symbol, exposes
  auto-trade toggle and shadow logging. Veto and flip-exit are shadow-only by default.
- Backtest comparison: `scratchpad/bt_compare.py`, `scratchpad/bt_replay.py`.
  Currently 0 trades on recorded bars (quorum engine does not fire). Phase 0
  (strategy tuning) is next.
- Phase 4 (per-pair auto-trade toggle): done and persisted.
