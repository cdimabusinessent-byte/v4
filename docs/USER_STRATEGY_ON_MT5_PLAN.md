# User strategy on a live MT5 account — plan

Status: plan only. Not built. Builds on TODO item 21 and the two-track strategy config design in ARCHITECTURE.md.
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

### Phase 1 — Plan gate and schema

- Add `require_user_live_strategy(db, scope)` to entitlements. It passes only when the entitlement row exists, status is ACTIVE, live_execution_allowed is true, and exec.live is in features.
- Add migration for a third track: `user_live`, plus mt5_profile_id FK on strategy_configs and a partial unique index for one active user_live config per profile.
- Add live_enabled_at and live_disabled_reason columns, or use the audit table only. Decide before coding.

### Phase 2 — Service layer

- Add create, update, activate, and deactivate methods for user_live configs in StrategyConfigService.
- Activation checks plan gate, profile ownership, profile verification, and the one-active-per-profile rule.
- Deactivation writes an audit event and tells the worker to stop.
- On plan downgrade or cancellation, deactivate every user_live config for that tenant, block queued live orders, and write audit plus a tenant notice.

### Phase 3 — Runtime and order path

- In the worker and preview settings build, load the active user_live config for the profile if one exists; otherwise load the active Beacon default.
- Pass strategy names and parameters to StrategyEngine.
- Stamp strategy_config_id on every Trade and ExecutionRequest.
- Before every live order send, re-check the plan gate and the demo or real account check. Refuse on failure, cancel the queued job, write audit, and halt new entries for that config.

### Phase 4 — API and UI

- Add endpoints for user live configs: list, create, update, activate with profile_id, deactivate, delete. Use CSRF, tenant scope, audit, and 402 PLAN_REQUIRED on gate failure.
- On the strategy page, show three sections: Beacon default (locked live), user paper configs, user live configs (paid only). Free tenants see the live section disabled with an upgrade link.
- Use clear labels: "Live — your strategy on <profile> (demo account)" or "(real funds)".
- Show typed confirmation and a risk warning before activation.
- Reuse the shared phone screen layout and Bento cards.

### Phase 5 — Scorecards and tests

- Add one live scorecard per user_live config version, kept apart from paper and from the Beacon default scorecard.
- Keep the leaderboard paper-only unless the product changes that rule.
- Test paid demo and real-funds profiles allow user live configs; free and expired tenants are refused at API, service, engine, and worker.
- Test activation on another tenant's profile fails; two active configs on one profile fails; a profile with no user live config keeps the Beacon default.
- Test every live Trade and ExecutionRequest carries strategy_config_id.
- Test downgrade or deactivation mid-run blocks the next order, cancels the queued job, writes audit and notice, and never falls back silently.

## Open decisions

1. Reuse exec.live or add a new strategies.live feature code.
2. Require a minimum paper scorecard before live activation, or allow immediate activation.
3. Whether to store live_enabled_at and live_disabled_reason in the config row or in the audit table only.

## Relation to existing work

- Reuses the StrategyConfigService, Mt5ProfileService, worker lease, and audit patterns already in place.
- Does not change the locked Beacon default track or governance rules.
- Keeps user decisions inside one tenant and one profile.