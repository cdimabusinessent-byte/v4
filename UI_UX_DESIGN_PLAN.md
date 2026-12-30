# Beacon — UI/UX Design Plan (wired to the backend)

> **IMPLEMENTED PLAN (reconciled 2026-12-30 against `production-readiness` @ `a374e29`).** UI-1 to UI-5 are built (commits `e399658`, `347474e`, `52f78ef`, `6a94ebd`, `6a5b9e3`; shell rebuilt in `ae6b41a`, `9827c9e`), G9 and B1 followed on 2026-12-28, then the desktop-only rule was replaced on 2026-12-29 by mobile parity (`a2017d4`): `.desktop-restricted` is dimmed on phones, not hidden, and phones get the same controls with typed confirmation. Section 2 "What is weak now" is the pre-work baseline, not current state. Later work (trading layout plan, charts, light theme, command palette, AI companion, Market Intelligence) is outside this plan. Treat this file as a historical implementation record; see `TRADING_APP_LAYOUT_PLAN.md` and `docs/UI_UX_AUDIT.md` for later work.

**Status:** Implemented — UI-1 to UI-5 are built; see section 12. G9 (disabled with reason, 2026-12-28) was superseded on 2026-12-29: mobile parity now makes capital-impacting controls usable on phones with typed confirmation and an audit reason.
**Created:** 2026-12-13
**Baseline:** `production-readiness` @ `3eee139`; 8 workspaces + strategy detail + login; `UiProjectionService` schema `1.0`
**Related:** [`PWA_APP_INTERFACE_PLAN.md`](PWA_APP_INTERFACE_PLAN.md) (installable shell), [`CLOUD_DEPLOYMENT_PLAN.md`](CLOUD_DEPLOYMENT_PLAN.md) (public domain), [`SAAS_SECURITY.md`](SAAS_SECURITY.md), [`ARCHITECTURE.md`](ARCHITECTURE.md), [`MEMORY.md`](MEMORY.md)

---

## 1. Purpose and rule

This plan makes the interface read like an operator instrument, not a demo. It keeps every screen tied to data the server already sends. It does not add a new backend model, a client data store, or a client-side rules engine.

**Hard rule:** the browser shows what the server says, with the server's labels and the server's freshness. The browser never computes risk, never infers a position, and never fills a gap with a zero.

---

## 2. What exists today

### 2.1 Served pages

`app/api/dashboard.py` → `build_dashboard_router()` renders eight workspaces through `base.html`:

| Page | Path | Template | `active_page` |
|---|---|---|---|
| Command Center | `/` | `pages/command_center.html` | `command-center` |
| Market Intelligence | `/ui/market-intelligence` | `pages/market_intelligence.html` | `market-intelligence` |
| Strategies | `/ui/strategies` | `pages/strategies.html` | `strategies` |
| Strategy detail | `/ui/strategies/{strategy_id}` | `pages/strategy_detail.html` | `strategies` |
| Portfolio & Risk | `/ui/portfolio-risk` | `pages/portfolio_risk.html` | `portfolio-risk` |
| Positions & Execution | `/ui/positions-execution` | `pages/positions_execution.html` | `positions-execution` |
| Research Lab | `/ui/research-lab` | `pages/research_lab.html` | `research-lab` |
| Operations | `/ui/operations` | `pages/operations.html` | `operations` |
| Administration | `/ui/administration` | `pages/administration.html` | `administration` |
| Sign in | `/login` | `login.html` | — |

Every page is rendered from `_page_context()`: the tenant projection, plus `snapshot`, `snapshot_error`, `symbol_indications`, `mt5_profiles`, `current_principal`.

### 2.2 Data the UI can read

`DashboardService.ui_context()` returns one dict, schema `1.0`:

```
schema_version, navigation, command_center, system_health, portfolio_risk,
operations_summary, strategies, positions, portfolio_exposures,
risk_decisions, executions, experiments, incidents, alerts,
deployment_evidence, restore_drills, secret_rotations, live_workers,
execution_cost_profiles, timeframe_hierarchy
```

Each summary carries `as_of`, `freshness_seconds` and an `EvidenceStatus`
(`HEALTHY`, `DEGRADED`, `CRITICAL`, `UNAVAILABLE`, `INSUFFICIENT_EVIDENCE`).

Refresh endpoints:

| Endpoint | Returns | Use |
|---|---|---|
| `GET /api/ui/summary` | the whole projection | full refresh |
| `GET /api/ui/workspaces/{workspace}` | only that workspace's keys | per-page poll |
| `GET /api/ui/journals/{dataset}` | `limit`, `offset`, `q`, `total`, `items` | server paging and search |
| `GET /api/ui/export/{dataset}.csv` | CSV, formula-injection escaped | export button |
| `GET /api/tenant/runtime` | `last_run`, `last_error`, `auto_trading_enabled` | 30 s status refresh |
| `GET /api/tenant/commands` | queued/recent commands | command receipt panel |
| `GET /api/me` | principal | account menu |

### 2.3 Actions the UI can call

| Control | Endpoint | Notes |
|---|---|---|
| Run cycle | `POST /api/tenant/commands` `RUN_CYCLE` | queued for the tenant worker |
| Start/stop automation | `POST /api/tenant/commands` `SET_AUTOMATION` | typed phrase `START` to start |
| Entry halt / release | `POST /api/tenant/commands` `EMERGENCY_HALT` | reason required; release needs `RELEASE` |
| Save pairs | `POST /api/tenant/commands` `SET_PAIRS` | |
| Set volume | `POST /api/tenant/commands` `SET_VOLUME` | |
| Manage positions | `POST /api/positions/manage` | exact `broker_tickets` + reason |
| Backtest | `POST /api/backtest/run`, `/run-mt5-batch`, `/portfolio` | long running |
| Pro analysis | `POST /api/analysis/pro`, `/api/analysis/pro/execute` | |
| Incidents | `POST /api/operations/events`, `/events/{id}/resolve` | |
| MT5 profiles | `GET/POST /api/mt5/profiles`, `/test`, `/preview`, `/{id}/activate`, `DELETE /{id}` | |
| Strategy lifecycle | `POST /api/strategies/{id}/lifecycle`, `/scorecards`, `/research-ingest` | platform operator |
| Privacy / sessions | `/api/me/sessions`, `/api/me/audit`, `/api/me/privacy-requests` | account menu |

All writes go through `BeaconApi.request()`, which adds `X-CSRF-Token` from `sessionStorage` and `X-Request-Id`. The backend also accepts `X-Idempotency-Key` on commands; **the client does not send it yet** (gap G4).

### 2.4 What is weak now

| # | Weak point | Effect |
|---|---|---|
| G1 | Mutation results print raw JSON into `.result-panel` | The user reads `{"status":"QUEUED"}` instead of "Cycle queued · command #42" |
| G2 | Commands are asynchronous, but no screen shows command state | A queued command looks finished |
| G3 | Tables render every row; filter is client-side (`tables.js`) | 200-row blotters on a phone; no paging despite `/api/ui/journals` |
| G4 | No `X-Idempotency-Key`, no double-submit guard beyond `disabled` | A retry after a timeout can enqueue twice |
| G5 | A `401` throws a red text block | No in-app re-authentication; the user loses context |
| G6 | `strategies` is `[]` for tenant scope until tenant-owned strategies exist | The Strategies page shows "0 registered" to a normal user; the catalog should be read-only for tenants (see §15.1) |
| G7 | `freshness_seconds` and `as_of` exist but only Command Center hints at staleness | Old data can look live |
| G8 | `login.html` uses inline styles; pages use inline `style` attributes | Blocks a strict CSP (PWA plan 6.4) |
| G9 | Desktop-only controls just disappear under 768 px | No reason is given on mobile |
| G10 | `app-shell.js` polls `GET /api/tenant/runtime` for `last_run`/`last_error`, but `TenantRuntimeService._state()` returns neither | After 30 s the Scheduler panel overwrites the correct server-rendered values with `Never` / `None` |

---

## 3. Design principles

1. **Evidence before decoration.** Every number carries a source and a time. A missing number says *Unavailable* or *Insufficient evidence*.
2. **Safety state is the loudest thing on the screen.** Armed live trading, an active entry halt, a failed reconciliation, and a not-ready database get a persistent banner, not a badge in a corner.
3. **One reading path per screen.** Eyebrow → H1 → one-sentence purpose → the state → the data → the actions. Actions sit at the end of the path, never beside a number that could be mistaken for a button.
4. **Density with air.** Monospace, tabular numbers for values; one accent colour per state; no gradients, no glass, no shadows inside panels.
5. **Nothing moves without a reason.** No animation except a 120 ms state fade; respect `prefers-reduced-motion`.
6. **The server owns meaning.** Labels such as `QUEUED`, `BREAK_EVEN`, `INSUFFICIENT_EVIDENCE` are shown as the server writes them, humanised only for case and underscores.

---

## 4. Visual direction

Keep the existing token set (`app/static/css/tokens.css`) — it is already coherent and dark-first. Refinements only:

| Token area | Change | Reason |
|---|---|---|
| `--text-dim` `#718198` on `--bg-0` `#070b12` | Raise to `#8294ab` | ~5.0:1 contrast for 12 px text (WCAG 2.2 AA) |
| Status colour | `--red` only for armed/CRITICAL; `--amber` for DEGRADED/WARNING; `--green` for HEALTHY/PASSED | Today red is also used for "SELL", which reads as an alarm |
| Direction | BUY/SELL use neutral text plus `↑`/`↓`, not red/green | Direction is not health |
| Type scale | 11 / 12 / 14 / 16 / 20 / 26 / clamp(24–34) | One scale for headings, labels, data |
| Radius | Keep 6 / 10 / 14 | |
| Elevation | Panel shadow only at page level; rows flat | |
| Iconography | 16 px inline SVG, `currentColor`, no icon font | |

Number formatting rules (one helper, used everywhere):

- Prices: 5 significant decimals for FX, 2 elsewhere, tabular.
- Percentages: one decimal, always with `%`.
- Money: two decimals, no currency symbol unless the account currency is known.
- Durations: `12s`, `4m 05s`, `2h 13m`.
- Timestamps: `2026-12-13 14:02:11 UTC`, `<time datetime>` always set.
- Empty value: `—`. Never `0`, never `N/A` for a number.

---

## 5. Information architecture

Two nav groups in the rail, in this order:

**Monitor** — Command Center, Market Intelligence, Positions & Execution, Portfolio & Risk
**Operate** — Strategies, Research Lab, Operations, Administration

The group label already exists as `.nav-label`. Add a second label; keep ids and paths unchanged so links and tests stay valid.

Account menu in the top bar (from `GET /api/me`): email, environment, sessions, audit, privacy requests, sign out. Move the six status badges into a **System health** sheet, opened from the top bar, so the bar stops wrapping on tablets.

---

## 6. Screen specifications

Each row states: what the screen is for, the exact data keys, the primary action, and the two states that decide whether the screen is trustworthy.

### 6.1 Command Center (`/`)

- **Purpose:** answer "is the system safe and what needs me now?" in five seconds.
- **Data:** `system_health`, `portfolio_risk`, `operations_summary`, `command_center.attention_items`, `positions[:8]`, `executions[:8]`, `snapshot`, `snapshot_error`.
- **Primary action:** `RUN_CYCLE`; secondary `SET_AUTOMATION`, `EMERGENCY_HALT`.
- **Layout:** safety banner → four metric cards → two columns (attention queue + open positions + execution timeline | risk envelope + emergency control + scheduler).
- **Change:** the "current opportunity" card shows `snapshot.suggested_action` with `execution_symbol`, `confidence`, and the snapshot age; when `snapshot_error` is set the card says *Unavailable* and the banner carries the message verbatim.
- **Change:** after a command, show a receipt line: `Cycle queued · command #N · queued 14:02:11`, read back from `GET /api/ui/workspaces/command-center` and `GET /api/tenant/commands`.
- **Trust states:** older than 60 s → amber "Data 4m old"; `snapshot_error` → red banner; `database_ready=false` → red banner above all cards.

### 6.2 Market Intelligence (`/ui/market-intelligence`)

- **Purpose:** show the decision hierarchy and per-instrument context.
- **Data:** `timeframe_hierarchy` (static, six layers), `symbol_indications` (per-symbol snapshots built by `build_snapshot_for_symbol`), `snapshot_error`.
- **Change:** one card per instrument with a 6-step timeframe strip; a table view stays behind a "Table" toggle for wide screens.
- **Trust states:** a symbol whose snapshot raised an exception already carries `suggested_action: "UNAVAILABLE"` and `error` — render it as a grey card with the error and no numbers.

### 6.3 Strategies (`/ui/strategies`) and detail

- **Purpose:** show lifecycle evidence.
- **Data:** `strategies[]` with `latest_scorecard` (`evaluation_stage`, `sample_size`, `expectancy`, `max_drawdown_pct`, `improves_portfolio`), `missing_activation_evidence`.
- **Decision (§15.1):** the catalog is platform-owned and every tenant reads it, with plan-gated actions and an honest empty state — "The strategy registry is published by Beacon. Your plan can run these strategies." Do not show "0 registered" as if it were a measurement.
- **Detail:** keep `activation_ready` and `missing_activation_evidence`; the lifecycle strip highlights only stages the server reports.

### 6.4 Portfolio & Risk (`/ui/portfolio-risk`)

- **Purpose:** limits versus measured consumption.
- **Data:** `portfolio_risk` (eight limits, `correlation_evidence`, `var_evidence`), `portfolio_exposures`, `risk_decisions`.
- **Change:** split "limits" (configured) from "consumption" (measured) into two columns with different badges. `INSUFFICIENT_EVIDENCE` gets its own neutral badge, not amber.
- **Change:** the decisions table uses server paging and search through `/api/ui/journals/risk_decisions?q=&limit=&offset=`, plus the CSV export link.

### 6.5 Positions & Execution (`/ui/positions-execution`)

- **Purpose:** exact tickets, management stage, fill quality, reconciliation.
- **Data:** `positions`, `executions`.
- **Primary action:** `POST /api/positions/manage` with the exact tickets on screen.
- **Change:** two tabs — Positions and Executions — each with server paging (`/api/ui/journals/executions`), a filter box, and an export button. Stop rendering 200 rows at once.
- **Change:** the manage button states the selected ticket count: `Evaluate 3 positions`. If none are open, it is disabled with a reason.
- **Trust states:** `broker_position_id` pending → amber "identity pending", never a spinner.

### 6.6 Research Lab (`/ui/research-lab`)

- **Purpose:** reproducible evidence.
- **Data:** `experiments`, `execution_cost_profiles`, `dashboard_mt5_primary_symbol`.
- **Change:** the backtest form becomes a two-step panel: inputs → preview of what will run (symbol, candles, balance, fee source) → run. The fee source must say *empirical profile* or *configured fallback* before the run.
- **Long runs:** the run button reports `QUEUED` and the result arrives as a job result; the browser must not hold a 26 s proxy timeout open without a progress state.

### 6.7 Operations (`/ui/operations`)

- **Purpose:** durable operational evidence.
- **Data:** `operations_summary`, `incidents`, `alerts`, `deployment_evidence`, `restore_drills`, `secret_rotations`, `live_workers`, `system_health`.
- **Primary action:** `POST /api/operations/events`, resolve per row.
- **Change:** worker leases get a heartbeat bar (age vs expiry) so a stalled worker is visible without reading numbers.

### 6.8 Administration (`/ui/administration`)

- **Purpose:** execution permissions and MT5 profiles.
- **Data:** `mt5_profiles`, `mt5_profile_encryption_ready`, `selected_execution_symbols`, `symbol_execution_volumes`, `dashboard_mt5_symbols`, `current_principal`.
- **Change:** profile intake becomes a stepped form (label → credentials → symbols/volume → test → save). Password field is write-only and never re-displayed.
- **Change:** activation and deletion use the existing typed-phrase dialog; the dialog names the profile label and login, not the id.

### 6.9 Sign in (`/login`)

- **Change:** move inline styles into `base.css`/`login.css` (G8), add the same focus ring and error panel shape as the app, and return the user to the requested path after sign-in.
- **Change:** rate-limit `429` messages show the retry countdown.

---

## 7. Shared components to build

| Component | Spec | Data / endpoint |
|---|---|---|
| `metric_card` | label, value, meta, optional freshness chip | projection summaries |
| `status_badge` | maps `EvidenceStatus` + domain status to colour; `INSUFFICIENT_EVIDENCE` is neutral | `status` fields |
| `freshness_chip` | `as_of`, `freshness_seconds` → "Live", "42s", "4m old" | every summary |
| `data_table` | server paging, column sort, filter box, export, sticky first column, row count | `/api/ui/journals/{dataset}` |
| `result_toast` | success text from the server, id + timestamp; errors keep `error.status` | all writes |
| `command_receipt` | command id, type, state, age, retry hint | `/api/tenant/commands` |
| `confirm_dialog` | typed phrase, optional reason, focus trap | `dialogs.js` (extend) |
| `empty_state` | three variants: no data, insufficient evidence, load failure | templates |
| `sheet` | mobile bottom sheet for filters and details; desktop uses a side panel | CSS only |
| `skeleton` | header + 3 rows, `aria-busy` on the region | CSS only |
| `locked_panel` | feature name, required plans, one "Compare plans" link; sits where the control would be | `GET /api/billing/plan` |
| `plan_badge` | current plan, state, trial days left | `GET /api/billing/plan` |

`result-panel` (raw JSON) is retired from read paths. It stays only inside Administration's *Advanced* disclosure for support.

---

## 8. Trust, freshness and wording

- Every panel header gets a `freshness_chip`. Poll `/api/ui/workspaces/{workspace}` every 30 s while the tab is visible; pause on `document.hidden`.
- Wording is fixed:
  - *Unavailable* — the server could not produce a value.
  - *Insufficient evidence* — the server measured nothing yet. Never *0*.
  - *Not evaluated* — a rule did not run.
  - *Queued* / *Claimed* / *Filled* / *Reconciled* — never merged into "done".
- A stale view (older than 3× the poll interval) dims its numbers by 40 % and shows an amber chip. It never hides them.
- The browser never writes "safe", "healthy" or "all good" on its own. It shows the server's status.

---

## 9. Interaction rules

1. **Destructive and capital-relevant actions** keep the typed-phrase dialog with a reason where the endpoint needs one: `START`, `MANAGE`, `RELEASE`, `DELETE`, `ACTIVATE`.
2. **Idempotency:** `api-client.js` sends `X-Idempotency-Key` (a `crypto.randomUUID()` made once per user intent, kept until the request succeeds) for every `POST`. Backend support exists (G4).
3. **One in-flight action per panel:** disable the panel's buttons while a request is open; show `aria-busy` on the region.
4. **`401` → re-authentication sheet:** keep the current route in `sessionStorage`, open a small sign-in sheet over the page, resume afterwards. No automatic mutation replay.
5. **`429`** shows the retry time. **`5xx`** shows the `X-Request-Id` for support.
6. **No optimistic updates** for commands, positions, or profiles. The server response is the first truth.
7. **Keyboard:** every dialog traps focus and restores it; `Esc` closes; the skip link stays first in the tab order.

---

## 10. Responsive and mobile

Follows [`PWA_APP_INTERFACE_PLAN.md`](PWA_APP_INTERFACE_PLAN.md) phases A–B. This plan adds:

- Tables become card lists below 768 px: one card per row, 4–6 labelled fields, "Details" opens a sheet that fetches the full row.
- **Superseded 2026-12-29 (`a2017d4`):** `.desktop-restricted` is dimmed on phones (not hidden) and the "Available on a desktop browser" note is removed. Capital actions are available on every device with server authorization, typed confirmation and audit reason. See `docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`.
- Bottom tabs and the "More" sheet per the PWA plan; the rail keeps its current markup for desktop.
- Touch targets ≥ 44 px; `padding-bottom` clears the safe area.

---

## 11. Backend contracts this plan needs

Small, additive, server-side. No new tables.

| # | Need | Where | Size |
|---|---|---|---|
| B1 | **Done 2026-12-28:** `total` maps each list key in the workspace answer to its row count | `app/api/dashboard.py` | S |
| B2 | **Already present:** `GET /api/tenant/commands` returns `id`, `command_type`, `status`, `payload`, `result`, `error`, `created_at`, `completed_at` | `app/services/tenant_runtime.py` | — |
| B2b | Fix G10: read `last_run`/`last_error` from `system_health.last_cycle` / `last_error` in `/api/ui/workspaces/command-center`, or add the two fields to `GET /api/tenant/runtime` | `app-shell.js` or `tenant_runtime.py` | S |
| B3 | Selectable page size is already capped at 200; expose `limit` default 25 in the UI only | UI | — |
| B4 | `GET /api/ui/summary` sets `Cache-Control: no-store` | `app/main.py` middleware | S |
| B5 | Strategy registry visibility for tenants: decide read-only exposure or an explicit "platform-owned" flag | `UiProjectionService.build` | M |
| B6 | Account currency and broker symbols available for formatting | settings/profiles | S |

---

## 12. Delivery phases

| Phase | Scope | Files | Effort |
|---|---|---|---|
| **UI-1 — Trust layer** | freshness chips, status and evidence badges, empty-state variants, number/time helpers, `Cache-Control: no-store` | `components.css`, `base.css`, `templates/partials/`, `app/main.py` | 3–4 days |
| **UI-2 — Action feedback** | `result_toast`, `command_receipt`, idempotency key, one-in-flight guard, `401` sheet, G10 status-poll fix | `api-client.js`, `app-shell.js`, `partials/` | 3–4 days |
| **UI-3 — Data tables** | server paging/search/export on Positions, Risk, Operations, Research; card lists below 768 px | `tables.js`, four templates, `dashboard.py` (B1) | 4–5 days |
| **UI-4 — Screen refinement** | Command Center hierarchy, Market cards, Research two-step run, Administration stepper, login restyle | templates, `pages.css` | 5–6 days |
| **UI-5 — Shell** | nav groups, account menu, system-health sheet, mobile tabs and sheets (PWA phase B) | `base.html`, `mobile.css`, `pwa.js` | 5–7 days |

Each phase ends with the full SQLite suite green and one screenshot review per changed screen.

Built: UI-1 `e399658`, UI-2 `347474e`, UI-3 `52f78ef`, UI-4 `6a94ebd`, UI-5 `6a5b9e3`; the shell was rebuilt in `ae6b41a` and `9827c9e`. G9 and B1 followed on 2026-12-28.

---

## 13. Acceptance matrix

| Area | Check |
|---|---|
| Freshness | Every summary panel shows `as_of`; a 5-minute-old projection is visibly stale |
| No invented values | No screen prints `0` for a missing number; `INSUFFICIENT_EVIDENCE` renders as a neutral badge |
| Commands | A `RUN_CYCLE` shows a receipt with id and state; a repeat click while in flight does nothing |
| Idempotency | Two identical POSTs with the same key enqueue one command |
| Auth | A `401` opens the re-auth sheet and returns to the same page |
| Paging | 200 executions render as 25 per page; filter and export use the server |
| Mobile | No horizontal scroll in the default path; disabled capital controls state the reason |
| Accessibility | Axe: no serious/critical; keyboard-only run of each dialog; 44 px targets |
| Regression | `python -m pytest tests/ -q -m "not postgres"` unchanged; existing `Beacon` and `MT5 Profile Intake` assertions still pass |

---

## 14. Do not

- Do not add a client-side risk, PnL, or position calculation.
- Do not cache projections in `localStorage`; a page refresh must ask the server.
- Do not show a stale number without the stale marker.
- Do not merge submission, fill, and reconciliation into one "success" state.
- Do not put a destructive control behind a hover, swipe, or long-press.
- Do not move authorisation or tenant scoping into the browser.
- Do not restyle pages that this phase does not list.

---

## 15. Answered (2026-12-13)

1. **Strategies** — every tenant sees the published catalog **read-only**; only a platform operator publishes or retires a strategy. Owning and running a strategy is plan-gated. See [`SAAS_MEMBERSHIP_PLAN.md`](SAAS_MEMBERSHIP_PLAN.md) §1.
2. **Balance** — not in v1. The Command Center shows open notional and account currency instead; a balance card needs a new broker data path.
3. **Command receipts** — durable. Read the last 5 from `GET /api/tenant/commands` on render, so a receipt survives a reload.

## 16. Plan gating in the UI

The product is a membership SaaS. Every screen must show what the tenant's plan includes, and must show locked features as locked, not hidden. The rules live in [`SAAS_MEMBERSHIP_PLAN.md`](SAAS_MEMBERSHIP_PLAN.md) §8:

- plan badge and trial countdown in the top bar;
- a `locked_panel` where a control would be, naming the plan that unlocks it;
- a `402 PLAN_REQUIRED` reply opens the same panel inline;
- usage meters only where the server reports a real number;
- exits, stops, privacy requests and account deletion are never locked.
