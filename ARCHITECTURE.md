# Beacon Quantitative Architecture

## Multi-user SaaS boundary

The target private-data path is `CurrentPrincipal -> TenantScope -> tenant-qualified service query`. Personal tenants, memberships, entitlements, audit events, runtime state, privacy requests, MT5 profile/job ownership, and worker leases are durable database records. PostgreSQL production is designed to add forced row-level security using a transaction-local tenant setting.

The web process does not activate an MT5 account. Profile selection creates durable tenant state; a dedicated `app.mt5_worker` process is intended to acquire a fenced `(tenant_id, profile_id)` lease, build process-local settings, and consume only matching commands/jobs. This prevents the MetaTrader5 package's process-global session from crossing customer boundaries. The 2026-12-08 audit found the original lease/claim implementation did not hold under enforced RLS; that defect was repaired in P1 (fenced tenant transactions, no post-commit refresh) and is covered by CI. See the status note below.

See `SAAS_SECURITY.md` for the threat model and deployment invariants.

> **Status (reconciled 2026-12-30 against the code on `production-readiness` @ `a374e29`): P0 PASSED; P1 PASSED; P2 PASSED on CI/local evidence; P3 built; P4 partly done; P5 OPEN — NOT PRODUCTION-READY.**
> The description below mixes the target design and the current implementation. Current facts: private routes resolve a session/platform principal or fail closed; positions, queue, and execution paths are tenant-scoped; emergency and runtime halts are tenant-isolated; `/legacy-dashboard` returns 307/410 in production. `app/services/rls_manifest.py` is the canonical tenant-table manifest, and the startup guard validates forced RLS plus `app.tenant_id` policies; `beacon_migrator` owns DDL while `beacon_app` runs `NOBYPASSRLS`; worker claim/heartbeat/complete paths are fenced in tenant transactions. P2 passed on CI/local evidence at `ff607a4`; the managed Supabase re-run is still pending. P3 is built with these gaps: privacy export/delete, plans/subscriptions/billing gateways, entitlements and quotas, credit buckets and top-ups, referral codes and 100-credit bonuses, the 10% referral renewal reward (earn/apply/expire/reject canceled), invites, API keys, MFA, password-reset and MFA-recovery email (SMTP), notices, tenant scorecards, paper ledger, paper journal, AI companion with the 6-module/17-lesson forex course (pending human review), cross-pair Signals, Market Intelligence, and the alert builder/dedup. P3 gaps closed for `require_entitlement` callers, account session revoke UI, and audit search/filter UI; `.env.production.example` verification remains open. Roadmap depth added: SSE summary UI, revocable track-record share links, daily risk history, strategy fact comparison, companion weekly recap, natural-language paper draft, parameter sweep, tenant goals, and external signal ticket storage/routes (live broker execution remains off). P4 is partly done: `app/main.py` is 651 lines with 26 routers, dead duplicate config/model files are deleted; the `app/services/trading.py` split is deferred (`trading.py` is 4171 lines). Migration head is `20261230_000080_manual_signal_optin` (83 migration files); the RLS manifest covers 62 tenant tables. P5 release gates are open. The live deployment and publishing procedure is in `LIVE_DEPLOYMENT.md`. The authoritative gate list is `PRODUCTION_READINESS_PLAN.md`; the work list is `TODO_2026-12-15.md`. Do not treat the system as production-ready until P5 passes.

## Strategy governance

Every registered strategy has a persistent lifecycle:

`RESEARCH -> BACKTESTING -> VALIDATION -> PAPER_TRADING -> ACTIVE`

Active strategies can move to `UNDERPERFORMING`, `SUSPENDED`, and finally `RETIRED`. Lifecycle transitions are validated by `StrategyGovernanceService`; a strategy cannot become active without current validation and paper-trading scorecards containing at least 30 observations, positive expectancy, acceptable profit factor, and positive marginal portfolio contribution.

The strategy registry stores the hypothesis, supported timeframes, suitable regimes, deployment status, and latest scorecard. Scorecards keep standalone performance separate from portfolio impact. No performance is fabricated during registration; untested strategies have a null scorecard and remain in research.

## Multi-timeframe hierarchy

`MultiTimeframeDecisionEngine` assigns distinct responsibilities:

| Timeframe | Responsibility |
|---|---|
| 1D | Overall market direction |
| 4H | Market structure and trend |
| 1H | Trading opportunity identification |
| 15M | Setup confirmation |
| 5M | Entry execution |
| 1M | Optional execution refinement |

The 1D/4H layers establish bias, 1H must present an aligned opportunity, and either 15M or 5M must confirm it. The optional 1M layer adjusts confidence but cannot veto an otherwise valid setup. An actively opposing 15M setup blocks entry. Only completed candles are passed into professional multi-timeframe analysis.

## Portfolio contribution

`PortfolioContributionEvaluator` compares a strategy's standalone metrics with the portfolio before and after a proposed allocation. It measures correlation, marginal Sharpe, and marginal drawdown. A profitable strategy can therefore be rejected when it duplicates existing exposures or worsens portfolio risk-adjusted performance.

## Operator APIs

- `GET /api/strategies/governance`
- `POST /api/strategies/{strategy_id}/scorecards`
- `POST /api/strategies/{strategy_id}/lifecycle`

Write operations use the existing operator access controls. Submitted return streams must be aligned and net of the costs being assessed. Raw research artifacts should remain immutable outside the operational database.

## Safety behavior

Newly discovered strategies enter `RESEARCH`, disabled for signals. When governance is loaded at application startup, only strategies in `ACTIVE` are passed to the strategy engine. If none are active, the engine returns `HOLD` with regime `governance-hold`.

## MT5 execution intent

MT5 position state is signed: long volume is positive and short volume is negative. A strategy `SELL` is currently an explicit `CLOSE_LONG` intent, not permission to originate a short. Direct and queued closes must carry the broker position ticket through to the MT5 `position` request field. Automatic closure fails closed when broker state contains zero or multiple positions for the symbol, requiring reconciliation instead of risking an unintended hedge or reversal.

Account position caps, entry cooldowns, daily-loss entry gates, and entry spread limits apply to risk-increasing BUY orders. Position-reducing exits retain idempotency, pending-request, broker-state, and reconciliation protections but are not blocked by entry limits.

## Durable emergency entry halt

The emergency entry halt is persisted in `risk_control_state` using tenant-qualified keys (`tenant:{tenant_id}:emergency_entry_halt` and `platform:emergency_entry_halt`); every activation, confirmation, and release is appended to `risk_control_events` with the reason, operator identity, prior state, and timestamp. The control blocks all new `BUY` exposure before broker submission in dry-run and live modes. Queue workers re-check the durable state immediately before submission, so jobs queued before activation are failed safely. It deliberately does not block `SELL`/`CLOSE_LONG` position reductions. Tenant `local` retains a read/write fallback to the legacy `scope="global"` row so a pre-upgrade halt is not ignored. Entry execution also checks `TenantRuntimeState.emergency_halt_enabled`, so a halt issued through `/api/tenant/commands` blocks both queued runs and direct web execution paths.

- `GET /api/risk/emergency-stop`
- `POST /api/risk/emergency-stop` with `{"enabled": true|false, "reason": "..."}`

The registered `GET`/`POST` handlers resolve the session principal and use `principal.scope` for tenant-scoped state read/write with CSRF on the mutating route. The stale duplicate `app.api.risk` registration was removed in P0, and the legacy `scope="global"` fallback is implemented for tenant `local`. Platform operators can use the explicit platform scope. This is an entry halt, not an automatic liquidation command.

## P0 position sizing and durable loss limits

Live MT5 BUY volume is calculated from account equity, configured risk percentage, entry-to-stop distance, broker tick size/value, and broker lot constraints. The configured per-symbol lot value is a maximum ceiling. If the broker minimum would exceed the risk budget, execution fails closed.

`account_risk_ledger` persists daily and ISO-week equity anchors, account high-water equity, current equity, and consecutive realized losses by execution account scope. Daily loss, daily kill, weekly loss, total drawdown, and loss-streak limits are evaluated before every risk-increasing live order. Position-reducing exits bypass these entry limits.

## Research evidence and attribution

Strategies execute through a common `StrategyModule` contract. Every contributing BUY signal is persisted in `strategy_trade_attribution` and closed against realized exit P&L. Empirical win probabilities use a Jeffreys-prior calibration and cannot replace execution confidence until each contributor has the configured minimum closed sample.

Research runs are seeded and deterministic, use stop-first same-bar ordering, select confidence thresholds only on training data, keep validation/OOS capital independent, and emit walk-forward, Monte Carlo, bootstrap, parameter-sensitivity, and synchronized portfolio evidence. Accepted artifacts are immutable and content-addressed in `research_experiments` before scorecard creation.

## Portfolio risk and position management

Every directional execution attempt produces a durable `RiskDecision` with passed, failed, and unevaluated rules. `PortfolioRiskAllocator` represents FX/crypto exposures as signed base/quote currency legs and assigns risk budgets using quality divided by volatility.

Each entry has a versioned management state covering pending entry, open, break-even, partial profit, trailing protection, exit pending, failure, and closure. Stale management actions fail optimistic-version checks. MT5 stop amendments carry the exact broker position ticket in both direct and queued modes.

## Production operations

Live production startup requires PostgreSQL. SQLite remains supported for local research and development. Operational incidents and ordered deployment-stage evidence are durable, domain APIs use modular routers, backup copies receive an integrity check, and the dashboard exposes emergency, lifecycle, research, incident, risk-decision, and managed-position state.

Research, position-management, operations, public/legacy pages, and ML endpoints now live in independent routers (`app/api/pages.py` holds the pages and ML routes); `app/main.py` (635 lines) keeps lifespan, app creation, plan error handlers, and re-exports. Institutional dashboard projections are isolated from HTTP orchestration. Alerts retain delivery attempts and errors, restore drills compare restored table counts and integrity, and secret rotations store only SHA-256 fingerprints and external evidence references. Migration head is `20261230_000075_annual_plans` (78 revisions; the `20261211_000025` merge joins the two `000023` branches). Migrations 19–23 added worker fencing and tenant scope; 26–31 added password reset, invites, plans, usage counters, billing gateways, tenant invites, API keys, and notices; 32–33 merge the push branch and turn off RLS on global tables; 34–35 add per-tenant strategy configs (`strategy_configs`, two-track design) and the paper ledger (`paper_accounts`, `paper_ledger_entries`); 36 enforces one active `user_paper` config per tenant; 61–62 add the FVG sell toggle and MT5 algo-trading status; 63 adds `ai_course_progress`; 64 adds credit buckets, transactions and packs with forced RLS; 65 adds `referral_codes` and `referral_attributions`; 66 gives the `PAPER` plan `ai.companion` and a 300-message monthly limit; 67 adds forced RLS policies for both referral tables and lists them in the manifest; 68 adds the billing webhook tenant lookup and unmatched inbox policies and scopes `record_webhook` before protected reads and writes; 69 adds the alerts center (`notification_preferences`); 70 adds `referral_rewards` with forced RLS; 71 adds the paper journal (equity curve, P&L calendar, weekly review, entry notes/tags); 72 adds the alert builder; 73 adds alert rule dedup; 74 adds the intelligence reminder lead time; 75 adds annual plans (`TRADER_ANNUAL`, `DESK_ANNUAL`).

Confirmed fills feed provider/symbol/session execution-cost profiles. Backtests use those medians after the configured sample floor and otherwise label configured costs as a fallback. Live snapshots and simulations share the same deterministic confidence, candle, session, quality, and naked-exit decision policy.

Position management is evaluated before new auto-cycle risk. Exact-ticket MT5 amendments and partial/full exits apply local state only after direct confirmation; queued actions carry state ID and expected version, are deduplicated, and advance state when the worker confirms broker completion. The exit plan values (`break_even_r`, `partial_target_r`, `partial_fraction`, `trailing_distance_r`, `maximum_holding_minutes`) come from `Settings` when a position opens and are saved in `position_management_state.policy_json`; an open position keeps its saved policy.

Strategy configs use two tracks in `strategy_configs` (migration `20261215_000034_strategy_configs`): one locked active `beacon_default` config per tenant (the only live track), plus many saved `user_paper` configs that run only in the paper ledger (`paper_accounts`, `paper_ledger_entries`, migration `20261215_000035_paper_ledger`). A `user_paper` config holds exactly one catalog strategy; the Beacon default holds the full set. Only one user paper config may be active at a time: migration `20261215_000036_one_active_user_paper` adds the second partial unique index (`uq_strategy_configs_one_active_user_paper_per_tenant`) and keeps only the newest active user config per tenant. `StrategyConfigService` in `app/services/strategy_configs.py` enforces tenant scope, the locked Beacon default, unique names, catalog strategy names, exactly one strategy for `user_paper`, and the switch-off of the previous active user config in the same transaction, plus the small per-strategy parameter list in `STRATEGY_PARAMETER_SPECS` (`app/domain/strategy/engine.py`). Governance stays on the Beacon default live track only; user paper configs may use any catalog strategy and are never governed into the live engine. Runtime lookup (Step 6) lives in `app/services/strategy_runtime.py`: `live_runtime_update` / `paper_runtime_update` resolve the active rows into `Settings` fields (`strategy_config_id`, `strategy_config_track`, `enabled_strategies`, `strategy_parameters_json`, `strategy_runtime_mode`), and `Mt5ProfileService` applies the live update in `apply_active_profile`, `build_preview_settings_from_profile`, and `build_worker_settings`. With no active user paper config, `paper_runtime_update` returns `None` and the paper track makes no trades. Order tagging (Step 7) stamps `strategy_config_id` on every `Trade` and `ExecutionRequest` from `MarketSnapshot` / `Settings` at all four trade sites (`app/services/trading.py`, `app/domain/trading/execution.py`) and both registration sites; `trade_to_dict` and cycle results expose the id. The strategy config API and UI are built (`app/api/strategy_configs.py`, `app/static/js/strategies.js`).

## Institutional operator interface

The UI is a progressive-enhancement FastAPI/Jinja application with eight independent workspaces under a shared shell. `app/api/dashboard.py` owns page routes, versioned summary projections, paginated journal reads, and CSV exports. `UiProjectionService` converts durable domain state into JSON-safe typed contracts; new templates never receive ORM rows.

Static design tokens, components, page CSS, API normalization, dialogs, filtering, and page controllers live under `app/static`. Global status exposes execution mode, emergency state, database readiness, reconciliation, incidents, and failed alerts. Mobile is a full trading companion: capital-impacting controls are available on every device with the same server authorization, typed confirmation, and audit reason; emergency-halt activation remains available.

**Client delivery:** the web interface is built as an installable Progressive Web App (root manifest, root service worker, offline page, icons, bottom-tab app shell, offline/session-expired states, web push). Store wrappers were decided against (PWA-only); real-device install and push checks are still open. See `PWA_APP_INTERFACE_PLAN.md`.

No UI action arms live trading. Position management requires an exact current broker-ticket set, typed confirmation, and an audit reason; the server rejects stale ticket scopes and writes an operational audit event. Strategy screens separate standalone metrics from marginal portfolio contribution and do not expose lifecycle transitions when evidence is incomplete.

## Future: paid user strategy on a live MT5 account

Planned feature (TODO item 21, not built): a paid tenant can run one of their own strategy configs on a live MT5 account, either a broker demo account or a real-funds account. The free `PAPER` plan cannot.

- **Gate:** the stored entitlement snapshot must have `status == ACTIVE`, `live_execution_allowed == true`, and the `exec.live` feature (paid plans `TRADER`, `DESK`, `ENTERPRISE`). A new helper `require_user_live_strategy(db, scope)` is called at config activation, before every live order send, and on downgrade. A missing entitlement row keeps old local desktop behaviour only; cloud tenants need a paid row.
- **Schema:** migration after `000035_paper_ledger` adds a third `strategy_configs.track` value `user_live`, a nullable `mt5_profile_id` FK, and a partial unique index for one active `user_live` config per profile. The active Beacon default config stays active and locked in every tenant. `trades.strategy_config_id` and `execution_requests.strategy_config_id` already exist.
- **Service:** `StrategyConfigService` gains create/update/activate/deactivate for `user_live` configs with the plan gate, profile ownership and verification checks, audit events, and automatic deactivation on plan downgrade or cancellation.
- **Runtime:** the worker and preview resolve the profile's live config: the active `user_live` config bound to the profile, otherwise the active `beacon_default` config. A profile has one live strategy owner at a time. Every Trade and ExecutionRequest carries `strategy_config_id`. Strategy names and parameters feed `StrategyEngine`.
- **Order guard:** before each live order send the gate is re-checked together with the item 18 demo/real trade-mode check. A failed gate or a deactivated config refuses the order, cancels the queued job, writes audit, and halts new entries for that config. It never falls back to Beacon default silently. Risk controls, emergency halt, worker leases, and plan quotas apply unchanged.
- **UI/API:** paid-only endpoints and a third section on the strategy page (Beacon default locked live, user paper configs, user live configs) with clear `Live — your strategy on <profile> (demo account / real funds)` labels, a typed confirmation, the risk warning, and the shared phone screen layout.
- **Scorecards:** one live scorecard per `user_live` config version, kept apart from paper results and from the Beacon default scorecard. The leaderboard stays paper-only unless changed.

## Production hardening roadmap

The gap between this design and a production-ready deployment is tracked in `PRODUCTION_READINESS_PLAN.md`:

1. **P0 — Authorization boundary:** **complete 2026-12-09** — session/platform dependencies, legacy-route hardening, tenant-scoped positions/queue/execution, tenant-scoped emergency and runtime halts, negative suites green.
2. **P1 — Real RLS:** **complete 2026-12-11** — `beacon_migrator`/`beacon_app` roles, canonical guard, fenced worker paths; CI PostgreSQL suite green as `beacon_app`.
3. **P2 — Tenant data completeness:** **complete on CI/local evidence 2026-12-11** — migrations 19–23 up/down/backfill green, tenant projections omit the platform strategy registry, and costs are tenant-scoped with cohort-gated aggregates; managed Supabase re-run pending.
4. **P3 — SaaS lifecycle:** privacy export/delete processing, entitlements, session/device controls, registration/admin, production config.
5. **P4 — Architecture cleanup:** partly done — dead `app/config.py`/`app/models.py` deleted (P4.1), config deduped (P4.2), pro-analysis split (P4.4), `main.py` routes extracted (P4.5, 635 lines with 24 routers); `trading.py` (4171 lines) facade work (P4.3) deferred.
6. **P5 — Release gates:** two-tenant API/browser suites, non-superuser RLS, migration up/down, staging rollout.

Do not describe the system as production-ready until the managed staging evidence and the release checklist in that plan are complete.
