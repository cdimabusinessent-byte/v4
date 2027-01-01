# Advanced trader customization (per account) — plan

Status: plan only. Not built. Builds on `docs/USER_STRATEGY_ON_MT5_PLAN.md`,
TODO item 21, and the two-track strategy config design in `ARCHITECTURE.md`.

## Goal

Let an advanced (paid) trader customize risk limits and other trading controls
for their own tenant, MT5 profile, and account. The customization affects only
that trader's account. It never changes Beacon's general configuration, other
tenants, platform governance, or the locked Beacon default strategy.

## Scope

- In scope: paid tenants (`TRADER`, `DESK`, `ENTERPRISE`) with an active
  subscription.
- In scope: one effective settings set per MT5 profile, built from Beacon's
  global defaults plus tenant and profile overrides.
- In scope: risk limits, symbol permissions, volume, signal engine, strategy
  selection, strategy parameters, exit plan, manual signal tickets, and
  auto-trading schedule.
- Out of scope: changing platform lifecycle governance, Beacon default strategy,
  global risk hard caps, or other tenants.
- Out of scope: arbitrary user code, MQL5, or external scripts.

## Isolation rules (must hold)

1. Beacon general config is read-only. `Settings` from `app/config/__init__.py`
   stays the platform default and source of truth. Advanced overrides are
   stored in tenant- and profile-scoped rows.
2. No mutation of shared state. Runtime code copies `Settings` and applies
   overrides to the copy. The base object is never changed.
3. Tenant scope: every override, profile, trade, and audit event is scoped to
   one tenant.
4. Profile scope: an override binds to one `mt5_profile_id` where the control
   is account-specific. Tenant-level defaults apply only when no profile
   override exists.
5. Worker scope: the MT5 worker builds effective settings per profile. An
   override changes only that profile's run.
6. No global effect: Beacon's locked default config and platform governance
   stay active for every tenant.
7. Fail closed: an invalid or out-of-bounds override is refused. There is no
   silent fallback to a looser value.
8. Risk controls stay on: emergency halt, worker lease, reconciliation, and
   profile quotas still run unchanged.
9. Existing open positions keep their saved policy. An override change does
   not rewrite an open position.
10. Plan gate: writes require an active paid entitlement. Downgrade disables
    writes and ignores overrides at runtime.

## Advanced areas

### A. Risk limits (per account)

Customizable fields (all optional; `NULL` means inherit the platform default):

- `risk_daily_loss_limit_pct`
- `risk_daily_loss_kill_switch_pct`
- `risk_weekly_loss_limit_pct`
- `risk_total_drawdown_limit_pct`
- `risk_max_consecutive_losses`
- `risk_correlation_cap`
- `risk_portfolio_var_limit_pct`
- `risk_portfolio_es_limit_pct`
- `risk_max_marginal_var_increase_pct`
- `risk_mt5_per_trade_pct` and `risk_max_per_trade_pct`
- `risk_mt5_max_active_positions`
- `risk_min_seconds_between_trades`
- `risk_max_quote_exposure_pct`
- `risk_max_loss_per_trade_pct`
- `risk_max_position_size_quote`
- `risk_max_portfolio_exposure_quote`
- `risk_max_concurrent_positions`
- `risk_max_spread_pct`
- `risk_max_slippage_pct`
- `risk_max_spread_pips`

Bounds:

- Every value must be non-negative.
- Percentage values must be between 0 and 100.
- An override cannot exceed the platform hard cap. If a field has no hard cap,
  it cannot exceed the platform default unless an operator raises that default.
- Overrides may tighten or loosen within those caps, but never beyond platform
  safety limits.

### B. Signal engine and strategy selection (already per profile)

Already stored on `Mt5Profile`:

- `signal_engine_key` (`v2`, `rsi`, `ema`, `beacon_v3`)
- `strategy_execution_mode` (`all` or `single`)
- `single_strategy_name`

Keep this design. Add audit and confirmation for active profiles.

### C. Strategy parameters and exit plan

- Catalog strategy parameters come from `STRATEGY_PARAMETER_SPECS` and are
  stored in `strategy_configs.parameters_json`.
- For user paper and (future) user live configs, parameters are per config.
- Exit plan values (`break_even_r`, `partial_target_r`, `partial_fraction`,
  `trailing_distance_r`, `maximum_holding_minutes`, `trailing_mode`) may be
  overridden per MT5 profile for live runs. Default to platform settings.
- An open position keeps the policy saved when it opened.

### D. Symbol permissions and volume (per profile)

Already stored on `Mt5Profile`:

- `symbols_csv`
- `volume_lots`

Advanced additions:

- Per-symbol maximum volume.
- Per-symbol enable/disable for live orders.
- Profile-scoped symbol allowlist that can be narrower than the tenant global
  list, never wider than the broker's available symbols.

### E. Manual signal tickets (per tenant opt-in)

From `docs/USER_SIGNAL_EXECUTION_PLAN.md`:

- Tenant opt-in default off.
- Advanced traders can enable manual signal execution for their account.
- Use the same risk override values for sizing and caps.
- Never bypass hard risk blocks.

### F. Auto-trading and schedule (per profile)

- `auto_trading_enabled` is currently global bot state.
- Advanced addition: per-profile auto-trading toggle and session filter.
- Platform still controls global arming (`live_trading_armed`).

### G. AI and news bias credentials (per tenant, already)

Already tenant-scoped in Administration. Keep.

### H. FVG sell setup condition (per tenant, already)

Already tenant-scoped in Administration. Keep.

## Data model (proposed)

### Option 1: separate override table (preferred)

New table `mt5_profile_risk_overrides`:

- `id`
- `tenant_id`
- `profile_id` (FK to `mt5_profiles.id`, unique)
- all risk fields above, nullable
- `exit_plan_json` (nullable)
- `symbol_volume_json` (nullable)
- `created_at`, `updated_at`, `updated_by`

Add to `app/services/rls_manifest.py`. Force RLS.

### Option 2: JSON column on `Mt5Profile`

Add `risk_overrides_json` and `exit_plan_overrides_json` to `Mt5Profile`.

Preferred option is Option 1 for queryability and audit.

### Tenant-level defaults (optional)

New table `tenant_risk_defaults` with the same nullable fields, keyed by
`tenant_id`. Used when a profile has no override row. This lets an advanced
trader set one default for all their profiles.

## Service layer (proposed)

New `RiskOverrideService`:

- `get_profile_overrides(db, scope, profile_id)` returns stored overrides or
  `None`.
- `get_effective_risk_settings(db, scope, profile_id, base_settings)` returns a
  copy of `base_settings` with overrides applied.
- `update_profile_overrides(db, scope, profile_id, payload)` validates bounds,
  checks the plan gate, checks profile ownership, writes audit, commits.
- `reset_profile_overrides(db, scope, profile_id)` deletes the override row and
  writes audit.
- `downgrade_tenant(db, scope)` disables writes and marks overrides inactive.

Plan gate:

- Add `require_advanced_customization(db, scope)` to
  `app/services/entitlements.py`.
- It passes for `TRADER`, `DESK`, and `ENTERPRISE` with active status.
- It raises `PlanRequired` for `PAPER`.

## Runtime overlay

`Mt5ProfileService` gains a helper:

`build_effective_settings(db, profile_id, scope, base_settings)`

Steps:

1. Copy `base_settings`.
2. Apply profile connection, symbols, volume, and signal settings (existing).
3. Apply live runtime update from the active Beacon default or user live
   config (existing).
4. Apply tenant-level risk defaults if present.
5. Apply profile-level risk overrides if present.
6. Apply exit plan overrides if present.
7. Return the copy. Never mutate `base_settings`.

All existing entry points use this helper:

- `build_preview_settings_from_profile`
- `build_worker_settings`
- `apply_active_profile`

Because risk checks read from `Settings`, no change is needed in the risk
logic itself.

## UI (proposed)

Administration Risk tab:

- Show platform defaults (read-only) as today.
- For advanced plans, show a "Risk overrides for this profile" section with a
  form bound to the selected profile.
- Show effective values and whether each is inherited or overridden.
- Provide a reset-to-platform-defaults action.

Profile cards:

- Show effective risk summary (daily loss, per-trade risk, max positions).
- Link to the override form.

Strategies page:

- Show strategy parameters and exit plan per config.
- For advanced plans, allow editing exit plan overrides per profile.

## Audit and safety

- Every override write records `RISK_OVERRIDES_UPDATED` or
  `RISK_OVERRIDES_RESET` with actor, profile, and changed fields.
- Downgrade records `RISK_OVERRIDES_DISABLED`.
- On downgrade, runtime ignores overrides and uses platform defaults.
- Stored override data is retained for re-upgrade but marked inactive.

## Tests (proposed)

- Override affects only the selected profile; another profile sees platform
  defaults.
- Cross-tenant read and update fail.
- Bounds validation rejects out-of-range and over-cap values.
- Downgrade disables writes and runtime ignores overrides.
- Worker uses effective settings with overrides.
- Base `Settings` is not mutated.
- Existing open positions keep saved policy after override change.
- Free tenants are refused at API, service, and worker.

## Open decisions

1. Separate table (Option 1) or JSON column (Option 2).
2. Whether risk overrides apply to all strategies on a profile or only to a
   bound user live config.
3. Whether advanced traders can loosen limits up to platform caps or only
   tighten them.
4. Whether exit plan overrides are per profile or per strategy config.
5. Whether to add a `risk.custom` feature code or reuse `exec.live`.
6. Whether tenant-level defaults are needed or profile-only is enough.

## Relation to existing work

- Reuses `Mt5ProfileService`, `StrategyConfigService`, worker lease, RLS, and
  audit patterns already in place.
- Does not change the locked Beacon default track or governance rules.
- Keeps user decisions inside one tenant and one profile.
## Build status (2027-01-01)

- Area A (risk limits): built. Migration `000083`, table `mt5_profile_risk_overrides`.
- Tenant-level defaults: built. Migration `000084`, table `tenant_risk_defaults`.
- Area C (exit plan overrides): built. `exit_plan_json` validated and applied at runtime.
- Area D (symbol permissions/volume): built. `symbol_volume_json`, disabled symbols filtered.
- Area E (manual signal tickets): built. Preview and gate use tenant risk defaults for caps.
- Area F (auto-trading toggle/session filter): built. `auto_trading_enabled` and `session_filter_json` are stored on override tables (migration `000085`), applied to settings, and enforced in entry gating and tenant run cycles.
