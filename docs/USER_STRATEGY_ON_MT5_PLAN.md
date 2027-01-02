# User strategy on a live MT5 account — plan

Status: Phases 1–5 built (2027-01-01). Builds on TODO item 21 and the two-track strategy config design in ARCHITECTURE.md.
Related: `docs/ADVANCED_TRADER_CUSTOMIZATION_PLAN.md` for per-account risk and other advanced trader customization.

## Goal

Let an advanced trader tune one of Beacon's catalog strategies in the Beacon UI and run it on a live MT5 account (demo or real funds) through Beacon's automation. The trader's choices affect only that trader's tenant, MT5 profile, and account. They never change Beacon's locked default strategy, other tenants, or platform governance.

## Scope

- In scope: paid tenants (TRADER, DESK, ENTERPRISE) with an active subscription and live execution allowed.
- In scope: one active user strategy config per MT5 profile.
- In scope: strategies chosen from Beacon's governed catalog, with tuned parameters, risk limits, and exit plan.
- Out of scope: uploading or running arbitrary user code, MQL5, or external scripts.
- Out of scope: changing platform lifecycle governance or the Beacon default live strategy.

## Isolation rules (must hold)

1. Tenant scope: every config, profile, trade, and audit event is scoped to one tenant.
2. Profile scope: a user live config binds to one mt5_profile_id. A profile has at most one active user live config.
3. Worker scope: the MT5 worker builds settings per profile. A user live config changes only that profile's run.
4. No global effect: Beacon's locked default config stays active in every tenant. Governance stays on the default track.
5. Fail closed: if the plan gate fails or the config is deactivated, the next order is refused. There is no silent fallback to the Beacon default.
6. Risk controls apply unchanged: entry limits, emergency halt, worker lease, and profile quotas still run.
7. Existing open positions keep their saved policy. A config change does not rewrite an open position.

## Build phases

### Phase 1 — Plan gate and schema (Done 2027-01-01)

- `require_user_live_strategy(db, scope)` added to `app/services/entitlements.py`. It passes only when the entitlement row exists, status is ACTIVE, live_execution_allowed is true, and `exec.live` is in features. Missing entitlement raises `PlanRequired`; non-ACTIVE status raises `SubscriptionInactive`.
- Migration `20261231_000081_user_live_strategy` (after `20261230_000080_manual_signal_optin`) adds the `user_live` track to the check constraint, `strategy_configs.mt5_profile_id` FK, `live_enabled_at`, `live_disabled_reason`, and the partial unique index `uq_strategy_configs_one_active_user_live_per_profile`. SQLite batch and PostgreSQL paths are both handled; downgrade removes `user_live` rows.
- `StrategyConfig` model has the same columns, check constraint, and index.
- Tests: `tests/test_user_live_strategy_phase1.py`.
- No new table was added, so `RLS_TENANT_TABLES` is unchanged.

### Phase 2 — Service layer (Done 2027-01-01)

- `StrategyConfigService` has `get_active_user_live_config`, `create_user_live_config`, `update_user_live_config`, `activate_user_live_config`, and `deactivate_user_live_config` in `app/services/strategy_configs.py`.
- Create and update call `require_user_live_strategy` and validate one catalog strategy plus parameters.
- Activation checks the plan gate, profile ownership (tenant match), profile verification (`last_connection_ok` true and proven login/server/trade mode matching the saved profile), and the one-active-per-profile rule. A second active user live config on the same profile is refused with a clear message.
- Deactivation always works, even after a downgrade, sets `live_disabled_reason`, and writes an audit event. Runtime active-config lookup sees no active row, so the worker stops using it.
- Audit events: `STRATEGY_CONFIG_CREATED`, `STRATEGY_CONFIG_UPDATED`, `STRATEGY_CONFIG_ACTIVATED`, `STRATEGY_CONFIG_DEACTIVATED` (details carry track, profile id, reason, version).
- Automatic deactivation on plan downgrade, cancellation, or read-only status (Done 2027-01-01): `deactivate_user_live_configs_for_tenant` in `app/services/strategy_configs.py` turns off every active `user_live` config for the tenant, saves the reason (`plan_downgrade`, `plan_inactive`, `subscription_canceled`), and writes a `STRATEGY_CONFIG_DEACTIVATED` audit event per config. It runs from `apply_plan` (downgrade, trial end, period close, non-ACTIVE status), the billing cancellation webhook, and dunning read-only. Paid-to-paid plan changes keep active configs.
- Tests: `tests/test_user_live_strategy_phase2.py` and `tests/test_user_live_strategy_downgrade.py`.
- Still open from the plan: block queued live orders and write a tenant notice on downgrade. This belongs with the Phase 3 runtime and order path.

### Phase 3 — Runtime and order path (Done 2027-01-01)

- `profile_live_runtime_update(db, tenant_id, profile_id)` in `app/services/strategy_runtime.py` loads the active `user_live` config bound to the profile, otherwise the active Beacon default. An inactive bound `user_live` config stays in force so the order gate refuses the next order; there is no silent fallback to the Beacon default.
- `Mt5ProfileService.build_worker_settings` and `build_preview_settings_from_profile` use that lookup. Worker hot reload also rebuilds the engine when the config id, track, strategy list, or parameters change.
- Strategy names and parameters reach `StrategyEngine` and `SingleStrategyEngine` in the worker, preview, and profile runtime update paths (`strategy_parameters_from_settings`, `TradingService.__init__`).
- `Trade` and `ExecutionRequest` rows carry `strategy_config_id` from the runtime settings or snapshot.
- `enforce_user_live_order_gate` in `app/services/strategy_runtime.py` runs before direct and queued MT5 entry orders (`place_market_buy`, `_queue_job`, and `process_next_job`). The queue path resolves the profile's active (or inactive bound) user live config before the job row is created, so base or stale settings cannot skip the gate. The worker runs one entry re-check in `process_next_job` after it loads runtime settings and the fresh terminal account facts. Direct mode also fetches fresh `get_account_info()` facts before the gate and does not rely on stored facts. The gate checks the plan, config active state, profile binding, and fresh demo or real account facts. On failure it halts the config, writes a `STRATEGY_CONFIG_DEACTIVATED` audit event with `trigger: "order_gate"`, cancels the queued job, and refuses the order. Position-closing exits (`SELL`, `CLOSE_LONG`, `AMEND_PROTECTION`) are never blocked by this gate or by the downgrade job block.
- `deactivate_user_live_configs_for_tenant` and `deactivate_user_live_config` cancel queued MT5 BUY entry jobs that belong to the deactivated configs, mark their `ExecutionRequest` and `Trade` failed, write a `MT5_ORDER_BLOCKED` audit event per job, and write a tenant notice (`Live strategy stopped` or `Live strategy deactivated`). Queued SELL and CLOSE_LONG exit jobs stay queued and can still run.
- Tests: `tests/test_user_live_strategy_phase3.py`.

### Phase 4 — API and UI (Done 2027-01-01)

- `app/api/strategy_configs.py` adds user live routes under `/api/strategy-configs/live`: `GET /live` (configs, tenant MT5 profiles, `live_allowed`), `POST /live` (create), `PATCH /live/{config_id}` (update), `POST /live/{config_id}/activate` with `profile_id`, `POST /live/{config_id}/deactivate`, and `DELETE /live/{config_id}`. Reads need the signed-in principal; writes use `require_scoped_write("strategies.write")` (CSRF for sessions, scope for API keys). Rows stay tenant-scoped and every change writes audit. Create, update and activate call the plan gate; free plans get 402 `PLAN_REQUIRED`, inactive subscriptions get 403 `SUBSCRIPTION_INACTIVE`. Deactivate stays open after a downgrade.
- `StrategyConfigService.delete_user_live_config` deletes an inactive user live config with no trade or execution-request history, and writes a `STRATEGY_CONFIG_DELETED` audit event. An active config must be deactivated first.
- The strategies page context in `app/api/dashboard.py` adds `user_live_configs` (with profile label and verified trade mode), `mt5_profiles`, and `live_allowed`.
- `app/templates/pages/strategies.html` shows the three sections: Beacon default (locked live), user live configs (paid only), and user paper configs. Free tenants see the live section locked with an upgrade link to `/ui/billing` and no live controls. Paid tenants get create/edit/activate/deactivate/delete controls, clear labels (`Live — your strategy on <profile> (demo account)` or `(real funds)`), and an activation panel with a risk warning, profile selector, and typed `ACTIVATE` confirmation. The page keeps the shared phone screen layout and Bento cards.
- `app/static/js/strategies.js` adds the live actions and activation confirmation flow, with `BeaconPlanError` handling for plan refusals.
- Tests: `tests/test_user_live_strategy_phase4.py`.

### Phase 5 — Scorecards and tests (Done 2027-01-01)

- Migration `20270101_000082_user_live_scorecards` (after `20261231_000081_user_live_strategy`) adds `user_live` to the `tenant_strategy_scorecards.track` check constraint. SQLite batch and PostgreSQL paths are handled. Downgrade deletes `user_live` scorecard rows before restoring the older check.
- `TenantStrategyScorecard` and `TenantScorecardService` support the `user_live` track. One scorecard is saved per `user_live` config version, reads live trades only (`is_dry_run` false), has `evaluation_stage` `ACTIVE`, `simulated` false, and no paper disclaimer. It stays apart from paper results and the Beacon default scorecard. Scorecard API routes (`/api/strategy-configs/scorecards`, `/{config_id}/scorecard`, `/{config_id}/scorecard/refresh`) work for `user_live` configs.
- The strategies page shows live scorecard metrics on each user live card and in the fact sheet. The live card shows closed live trades, win rate, profit factor, net, and the live evidence note.
- The opt-in paper leaderboard (TODO item 16) is built: paper scorecards only, explicit consent, pseudonyms by default, monthly frozen snapshots, minimum cohort, and withdrawal.
- Tests: `tests/test_user_live_strategy_phase5.py` covers live scorecard separation, per-version rows, refresh, API routes, migration upgrade/downgrade, free and expired refusals, and paid demo/real profile activation. `tests/test_user_live_strategy_phase4.py` covers the real-funds label and live scorecard on the strategy page. Earlier phase tests cover foreign-profile refusal, two active configs on one profile, Beacon default fallback for unbound profiles, `strategy_config_id` tagging on `Trade` and `ExecutionRequest`, and downgrade or deactivation mid-run with queue cancel, audit, notice, and no silent fallback.

## Open decisions (decided 2027-01-01)

1. Plan gate: reuse `exec.live`. No new feature code and no pricing table change. All paid plans already have it.
2. Scorecard gate: allow immediate activation in Phase 2. No minimum paper scorecard is required now. The UI must show the risk warning and typed confirmation. A later change can add a configurable minimum (for example 30 closed paper trades) in `activate_user_live_config`.
3. Audit fields: store `live_enabled_at` and `live_disabled_reason` in the config row, and also write audit events.

## Relation to existing work

- Reuses the StrategyConfigService, Mt5ProfileService, worker lease, and audit patterns already in place.
- Does not change the locked Beacon default track or governance rules.
- Keeps user decisions inside one tenant and one profile.