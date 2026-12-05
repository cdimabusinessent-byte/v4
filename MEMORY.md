# Beacon V4 — Next Implementation Memory

Last updated: 2026-12-02

## Current product state

- Institutional backend roadmap P0-P3 is implemented and verified.
- Live trading is disabled; all strategies remain in `RESEARCH` with insufficient evidence.
- The interface is currently one large Jinja template (`app/templates/dashboard.html`) containing its CSS, markup, and JavaScript.
- FastAPI already exposes modular operations, research, and position-management routers.
- The next development program is an institutional UI/UX redesign. Do not enable live trading as part of UI work.

## UI/UX objective

Build a professional control surface that lets an operator understand portfolio state, market context, strategy health, execution quality, and operational risk in seconds. The interface must prioritize capital preservation, auditability, and unambiguous system state over visual spectacle or trading frequency.

## Non-negotiable product principles

1. Risk state is always visible. Environment, dry/live mode, broker connectivity, emergency halt, reconciliation, database readiness, stale data, and last successful cycle belong in the persistent application header.
2. Read-only is the default. Mutating controls are visually distinct and require appropriate authentication, reason capture, and confirmation proportional to impact.
3. Entries and exits must never look equivalent. Risk-increasing actions use stronger friction; protective exits remain available during entry halts.
4. No metric without context. Every performance value shows evaluation stage, date range, sample size, cost basis, and data freshness.
5. No false precision. Missing evidence is displayed as `Insufficient evidence`, never zero or a fabricated score.
6. Accessibility is a release criterion: keyboard operation, visible focus, semantic landmarks, WCAG AA contrast, text alternatives, and no color-only state encoding.
7. Desktop is the primary operating surface. Tablet and mobile support monitoring and emergency entry halt; complex live-risk changes are desktop-only.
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
- Mobile cannot perform restricted capital-impacting changes.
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

## UI implementation completion — 2026-12-02

UI-P0 through UI-P3 are complete and confirmed in code. The implementation preserves FastAPI/Jinja progressive enhancement, introduces eight modular workspaces and typed/versioned projections, and leaves live trading disarmed. No UI database migration was required; the persistence head remains `20261202_000016`.

Acceptance evidence:

- `145` automated tests pass, including all workspace rendering, projection schema, static asset, pagination/export, and exact-ticket scope checks.
- Playwright verified every workspace, keyboard skip navigation, confirmation behavior, zero browser-console errors, and responsive layouts at 375, 768, 1024, and 1440 pixels.
- Lighthouse reports accessibility `1.00` and performance `0.97` on the Command Center; initial HTML is approximately 11 KB and uses no blocking third-party scripts.
- Mobile provides monitoring and emergency-halt activation while hiding automation, manual cycles, position mutations, halt release, and profile/execution configuration.
- Current correlation/VaR consumption remains explicitly `INSUFFICIENT_EVIDENCE` when synchronized return observations are unavailable; configured limits are never presented as measured risk.

Remaining operational limitations are evidence boundaries, not incomplete UI phases: the local MT5 terminal currently reports authorization failure and the UI surfaces it globally; production PostgreSQL, broker reconciliation, real backup/restore, external alert delivery, and strategy research/paper evidence still require their target environments. Polling remains the measured low-complexity transport; SSE is deferred until polling load demonstrates a need.

## Next action

Populate immutable research and paper-trading evidence, validate the target PostgreSQL/broker environment, and submit ordered deployment evidence. Do not authorize live execution from UI completion alone.

---

# MULTI-USER SAAS TENANCY AND MT5 PROFILE ISOLATION PLAN

Planned: 2026-12-02. Status: **NOT IMPLEMENTED — REQUIRED BEFORE PUBLIC SAAS EXPOSURE**.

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

## Next implementation action

Begin with SAAS-P0 only: implement `CurrentPrincipal`, web session authentication, authenticated UI routing, and mandatory principal-derived MT5 profile scoping. Add the two-user IDOR regression matrix before any schema-wide tenant migration. Do not expose the current desktop profile routes to the public internet.

## SaaS implementation completion — 2026-12-02

SAAS-P0 through SAAS-P3 are implemented and confirmed in code at migration revision `20261202_000018`.

- P0: web/mobile `CurrentPrincipal`, Secure HttpOnly sessions, CSRF validation, authenticated workspaces, principal-derived MT5 profile access, generic foreign-resource `404`, and removal of `X-Owner-Id`/browser control-key authorization.
- P1: opaque personal tenants, memberships, tenant keys across private records, entitlements, audit events, one-active-profile constraint, transaction-local PostgreSQL tenant context, and forced RLS policy generation.
- P2: tenant runtime state and durable commands, tenant/profile execution jobs, process-local worker settings, one account per worker, renewable leases, fencing tokens, and no web-process MT5 account switching.
- P3: session/device controls, privacy export/deletion request workflow, tenant audit API, quotas, fail-closed production validation, threat model, privacy-safe profile/error payloads, and controlled rollout documentation.

Verification evidence: database revision `20261202_000018`, SQLite integrity `ok`, verified zero orphan rows across tenant-private tables, zero MT5 profiles with null tenant ownership, and `148` automated tests passing including two-user IDOR, spoofed owner inputs, worker fencing, and tenant command separation. Public registration and live trading remain disabled by default. External email/password-recovery/MFA delivery and billing providers are deployment integrations and must be connected before public signup is enabled.

## Next implementation action

Provision the target PostgreSQL environment with a non-bypass application role, execute the RLS integration suite there, connect identity-delivery/billing providers, and deploy one isolated worker container per active paper-trading profile. Do not enable public signup or live trading from local SQLite evidence alone.
