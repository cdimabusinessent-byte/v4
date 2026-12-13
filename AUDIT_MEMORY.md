# Beacon V4 - Audit Memory File

**Generated**: 2026-12-05
**Auditor**: Cline AI Assistant
**Purpose**: Context for future coding agents working on this codebase

---

## Executive Summary

Beacon V4 is a **feature-complete but architecturally strained** FastAPI trading bot with institutional ambitions. The codebase demonstrates sophisticated domain modeling (multi-tenancy, strategy governance, MT5 execution) but suffers from "god class" anti-patterns that will impede velocity.

**Current State**: Functional for single-user desktop deployment. **Not production-ready** for multi-tenant SaaS without significant refactoring.

---

## 🔴 2026-12-08 Production Readiness Audit Update

The original audit was correct that the project is not production-ready, but several details below were imprecise or stale. This section is authoritative; read it with `PRODUCTION_READINESS_PLAN.md`.

**Corrected test status at the pre-P0 baseline:** `148 passed, 10 skipped, 1 warning` — not 148/148. All 10 skips are PostgreSQL/RLS/worker tests gated by `RUN_POSTGRES_TESTS=1`. The official PG suite currently fails at setup (`password authentication failed for user "test"`), references removed model fields, and sets `app.current_tenant_id` instead of `app.tenant_id`. CI connects as the `postgres` superuser, so RLS is vacuous there.

**Current suite after the P0 commits (2026-12-08 re-audit):** `152 passed, 10 skipped, 1 warning`. The four added tests were route-registration checks, not P0 negative tests. **Superseded 2026-12-09:** the closure suite is `176 passed, 10 skipped, 1 warning` with real negative coverage; see "2026-12-09 P0 Closure Re-Audit" below.

**Pre-P0 baseline gaps (superseded below where the P0 commits or re-audit changed the state):**
- Anonymous localhost requests returned 200 for `/api/status`, `/metrics`, `/api/operations/events`, `/api/risk/emergency-stop`, `/api/strategies/governance`, `/api/reconciliation/status`, `/api/journal/executions`, `/api/ml/status`, `POST /api/ml/predict`, and `POST /api/operations/deployment-evidence`. They used IP/optional control-key auth, not the session principal.
- `/api/positions/manage` was session/CSRF protected but queried all `PositionManagementState` rows; tenant A successfully supplied tenant B’s exact ticket and the global `manage_open_positions(db)` ran. The P0.4 commit added an HTTP tenant filter, but the service/queue path remains global — see the post-commit re-audit below.
- `/legacy-dashboard` was outside session auth, hard-coded tenant `"local"`, and returned 500 in the probe. The P0.3 commit added `require_platform_access`, but the intended 307/410 branch is unreachable and the dev path still calls stale unscoped services — see below.
- Both tenants see the same platform-wide deployment evidence; `UiProjectionService` also exposes restore drills, secret rotations, global strategies, global emergency state, and all cost profiles.
- Under a non-superuser RLS role: `Mt5WorkerLeaseService.acquire()` inserts then fails on post-commit refresh; heartbeat without tenant context raises `PermissionError`; release without tenant context silently leaves the lease; `claim_next_job()` marks a job `CLAIMED` then fails on refresh with no fencing validation.
- Migration head is `20261202_000018`; `ARCHITECTURE.md`/`MEMORY.md` still claimed `20261202_000016`.
- Phase 2 line counts remain overstated versus the current files: `app/main.py` 839, `app/services/trading.py` 2,879, `app/services/pro_analysis.py` 806. P0.1 reduced `app/config/__init__.py` to 432 lines, but the dead `app/config.py` (373) and `app/models.py` (471) duplicates remain.
- No runnable Playwright suite/config exists; only `.playwright-cli` snapshots from 2026-12-02.

**Phase 2D correction:** the six analyzer classes **do exist**, but all inside `app/domain/analysis/timeframes/base.py` alongside the factory; they were not extracted into six modules. `app/services/pro_analysis.py` remains 880 lines and is still imported by `main.py` and tests.

**Active remediation plan:** `PRODUCTION_READINESS_PLAN.md` (P0 auth boundary → P1 RLS/worker fencing → P2 tenant data → P3 SaaS lifecycle → P4 architecture cleanup → P5 release gates). Do not execute the older Phase 2 “delete first” priorities below; they are superseded.

---

## 🔴 2026-12-08 P0 Re-Audit (post-commit verification)

> **Superseded 2026-12-09:** the P0 closure re-audit below records the repaired state. Read this section as the historical failure evidence that drove the fixes.

**Scope:** branch `production-readiness` at `6abdd8e`; tags `production-p0-auth-2026-12-08` (`bfdf806`), `production-p0-positions-2026-12-08` (`f231203`), `production-p0-emergency-legacy-2026-12-08` (`6abdd8e`); migration head `20261202_000018`.

**Verdict:** P0 is **partial, not complete**. The P0 exit gate in `PRODUCTION_READINESS_PLAN.md` is **FAILED**. Do not start P1, PWA launch work, or release activity until the items below are repaired and covered by negative tests.

### Runtime evidence (UPDATED 2026-12-08 after fixes)

| Probe | Original Result | Current Result (after fixes) |
|---|---|---|
| Anonymous `GET /api/risk/emergency-stop` | **500** — stale `app.api.risk` handler is registered first and shadows the fixed `app.main` handler | **FIXED** — duplicate route removed; tenant-scoped handler in `app.main.py` is now reachable |
| Anonymous `POST /api/bot/pairs` with `LEGACY_CONTROL_API_ENABLED=false` | **200** — `enforce_write_access` never checks the flag | **FIXED** — `enforce_write_access` now returns 401 when `LEGACY_CONTROL_API_ENABLED=false` |
| Anonymous `POST /api/settings/pro-analysis-overlap` with the flag false | **200** — mutates a process-global setting | **FIXED** — route now requires `require_platform_write` (platform auth) |
| `PositionManagementService.close_symbol(db, "EURUSD")` with tenant A and tenant B rows | **both tenants' positions closed** | **FIXED** — `close_symbol` now accepts optional `tenant_id` filter; cross-tenant isolation verified |
| Existing legacy halt row `scope="global"` checked with tenant `local` | **ignored** (`entry_block_reason` returned `None`) | **FIXED** — `get_state`/`entry_block_reason` now fall back to legacy global row for tenant "local" |
| Route registration | `/api/risk/emergency-stop` GET and POST are each registered twice; `app.api.risk` wins | **FIXED** — duplicate routes in `app.api.risk` removed; only `app.main.py` handlers remain |

### P0 scorecard (UPDATED 2026-12-08)

| Task | Verified state | Verdict |
|---|---|---|
| **P0.1** flags + production validation | Flags and production validation exist. No config failure-mode tests. `.env.production.example` still has `MT5_EXECUTION_MODE=direct`, which fails production validation. | Partial |
| **P0.2** platform dependencies | `PlatformScope`, `require_platform_access`, `require_platform_write`, and `require_tenant_session` exist. `require_platform_write` now passes `x_control_key` for legacy fallback. No PLATFORM_ADMIN bootstrap CLI/seed; platform access requires a manual DB role edit. No tests. | Partial |
| **P0.3** legacy dashboard | Dependency changed to `require_platform_access`, but it raises 401/403 before the handler can return 307/410 and does not set `request.state.principal`. `DashboardService.institutional_context` still calls stale unscoped service signatures. | Not met |
| **P0.4** positions IDOR | HTTP route filters `PositionManagementState`/`Trade` by tenant. `manage_open_positions` now uses `scope.tenant_id` as `owner_id` for tenant-scoped calls. Platform-wide `manage_open_positions_platform` uses "platform" owner. `close_symbol` now accepts `tenant_id` filter (cross-tenant isolation verified). `run_auto_cycle` still uses platform-wide variant. | Partial — HTTP filter complete; service/queue path partially fixed; auto-cycle still global |
| **P0.5** tenant emergency stop | Service keys and methods are tenant-qualified. Duplicate route removed; scoped route now reachable. Legacy global-row fallback added for tenant "local" (read/write). `TradingService._evaluate_execution_block_reason` defaults missing scope to tenant `"local"` (should fail closed). `TenantRuntimeService` checks a separate halt state and only gates `RUN_CYCLE`. | Partial — route fixed, fallback works; scope default and runtime halt unification remain |
| **P0.6** legacy route hardening | `/api/bot/*` and `/api/settings/*` now use `require_platform_write` (platform auth with legacy fallback). `/api/journal/executions` authenticates but does not tenant-filter the service query. `/api/analysis/pro/execute` passes `db=None` and uses global settings. `OperationsService.resolve_event` is unscoped. | Partial — bot/settings routes fixed; journal/analysis/operations paths remain |
| **P0.7** negative tests | `tests/test_route_security_matrix.py` is a placeholder (`assert len(...) >= 0`). The required tenant-isolation, positions-isolation, emergency-scope, and legacy-auth-mode tests are absent. | Not met |

### What is actually implemented (UPDATED)

- Security flags and production validation in `app/config/__init__.py`.
- `PlatformScope` and platform-access dependencies in `app/services/tenancy.py` and `app/api/dependencies.py`.
- Tenant filtering in the `/api/positions/manage` HTTP handler.
- Tenant-qualified emergency-stop storage and service methods with legacy fallback.
- `/api/bot/*` and `/api/settings/*` routes now require `require_platform_write` (platform auth with legacy fallback).
- Duplicate `/api/risk/emergency-stop` routes removed from `app.api.risk`.
- `PositionManagementService.close_symbol` accepts optional `tenant_id` filter (cross-tenant isolation verified).
- `TradingService.manage_open_positions` uses `scope.tenant_id` for tenant-scoped calls; platform variant uses "platform" owner.
- `EmergencyStopService` falls back to legacy global row for tenant "local" (read/write).
- Partial conversions of status, metrics, journal, ML, analysis, operations, and strategy routes.

### What remains before P0 can close (UPDATED)

1. ~~Remove the duplicate `/api/risk/emergency-stop` registration~~ **DONE**
2. ~~Make `enforce_write_access` fail closed when `LEGACY_CONTROL_API_ENABLED=false`~~ **DONE**
3. ~~Move `/api/bot/*` and `/api/settings/*` to session/platform auth~~ **DONE**
4. Bind queued jobs to `scope.tenant_id` in all paths (`_execute_buy`, `_execute_sell`, `run_auto_cycle`); scope `close_symbol`/`apply` in all callers; remove or per-tenant-iterate the platform-wide auto-cycle path.
5. Fix `TradingService._evaluate_execution_block_reason` to fail closed when scope is missing (instead of defaulting to tenant `"local"`).
6. Unify `TenantRuntimeState.emergency_halt_enabled` with `RiskControlState`; ensure runtime halt gates all execution paths.
7. Scope journal, operations events/alerts/resolve, analysis/ML, risk-ledger, and cost-profile reads/writes.
8. Replace the route-matrix placeholder with recursive dependency checks and add the missing P0.7 negative suites.
9. Add the explicit PLATFORM_ADMIN bootstrap/seed procedure and correct the P0 milestone statuses below.

### Phase status after the re-audit (2026-12-08; superseded 2026-12-10)

- **P1:** not started. No `deploy/postgres/roles.sql`, no `app/services/rls.py`, no startup RLS guard; PG tests still use `app.current_tenant_id` and the `postgres` superuser; worker `heartbeat`/`release` lack tenant context; no migration `000019` or claim fencing.
- **P2:** not started. No migrations `000020`/`000021`; evidence tables lack `tenant_id`; projections still expose platform evidence, restore drills, secret rotations, cost profiles, and global strategies; operations/risk-ledger/position service paths remain unscoped.
- **P3:** not started. Privacy requests have no processor; `require_entitlement` has no call sites; no platform-admin bootstrap; no password reset/MFA/audit search; production env example is still invalid.
- **P4:** not started. `app/config.py` and `app/models.py` still exist; `main.py`/`trading.py`/`pro_analysis.py` remain oversized; `app/config/__init__.py.backup` and `clean_main.py` are untracked leftovers.
- **P5:** release gates remain unchecked; CI does not run on this branch and its PostgreSQL jobs use a superuser.

**Documentation correction:** the three P0 milestone entries below were written at commit time. Their `Complete ✅` and `No regressions detected` claims are superseded by this re-audit. Read them as “code committed, acceptance not met.”

---

## ✅ 2026-12-09 P0 Closure Re-Audit

**Scope:** branch `production-readiness`, closure tag `production-p0-auth-2026-12-09`; migration head `20261202_000018`. The 2026-12-09 fixes are additive; the three original P0 commits remain intact.

**Verdict:** **P0 exit gate PASSED** by the definition in `PRODUCTION_READINESS_PLAN.md`: all anonymous private-route probes return 401/403/410, cross-tenant position/ticket probes return 404/409 and perform no action, the full existing suite is green, and the negative suites contain real assertions. P0 is complete; the project is still **not production-ready** because P1 (real PostgreSQL RLS/worker fencing), P2 (tenant-safe projections/data), P3 (SaaS lifecycle), and P5 (release gates) are open. Live trading, public signup, and public PWA installability remain blocked.

### Verification evidence

- **Full SQLite suite:** `176 passed, 10 skipped, 1 warning` (`pytest -q`, 2026-12-09). The 10 skips are the PostgreSQL/RLS/worker tests gated by `RUN_POSTGRES_TESTS=1`; they are not P0 coverage.
- **Route security matrix:** 7 tests in `tests/test_route_security_matrix.py` enumerate the live app's private routes and assert anonymous production-posture requests return 401/410, tenant `OWNER` gets 403 on platform routes, platform access requires `PLATFORM_ADMIN` **and** the flag, legacy controls require the flag + allowed IP + control key, authenticated `/legacy-dashboard` returns 307 with `Sunset`, and mobile logout validates the session token.
- **P0 isolation:** 9 tests in `tests/test_p0_isolation.py` cover journal isolation, operations create/list/resolve isolation (foreign event resolves 404), foreign position tickets 409 with no state change, mandatory tenant checks in `activate`/`apply`/`close_symbol`, tenant-scoped emergency stop, runtime-halt tenant isolation, deactivated-membership 401, execution-request cooldown/pending isolation, and FIFO accounting that does not consume another tenant's lots.
- **Platform admin:** 4 tests in `tests/test_platform_admin.py` prove registration only creates `OWNER`, bootstrap is refused when `SAAS_PLATFORM_ADMIN_ENABLED=false`, grant/revoke writes tenant audit, and unknown emails are rejected.
- **Production config:** 3 tests (one parametrized rejection matrix) in `tests/test_config_validation.py` prove unsafe production settings fail closed while development legacy controls remain available.
- **Runtime behavior:** `/legacy-dashboard` no longer 500s; in development it renders the shared tenant-scoped projection with `Sunset`/`Deprecation`; in production posture an authenticated session gets 307 and an anonymous request gets 410. `run_auto_cycle` iterates the tenants that own open positions and calls the tenant-scoped management path; it no longer manages positions through an unscoped query.

### P0 scorecard (closed)

| Task | Closure evidence | Verdict |
|---|---|---|
| **P0.1** flags + production validation | `SAAS_AUTH_REQUIRED`, `LEGACY_CONTROL_API_ENABLED`, `SAAS_PLATFORM_ADMIN_ENABLED`; production rejects auth-off, insecure cookies, short CSRF key, non-PostgreSQL, direct MT5 mode, and legacy controls on; `.env.production.example` uses queue mode. | **Complete** |
| **P0.2** platform dependencies | Session principal → `PLATFORM_ADMIN` + flag only; legacy fallback only when enabled; `app.platform_admin` grant/revoke CLI refuses when disabled and writes tenant audit; registration never grants platform access. | **Complete** |
| **P0.3** legacy dashboard | `require_legacy_dashboard_access` derives the principal; production 307 for sessions / 410 otherwise; development renders the tenant-scoped UI projection with deprecation headers. | **Complete** |
| **P0.4** positions/execution isolation | HTTP filters by tenant; `PositionManagementService.activate`/`apply`/`close_symbol` require an explicit tenant and reject/filter mismatches; `register_entry` stamps/filters; queued jobs pass `job.tenant_id`; trades and execution requests are tenant-stamped; duplicate execution paths stamp the tenant. | **Complete** |
| **P0.5** tenant emergency stop/halt | Tenant-qualified state/events with legacy `local` fallback; `_evaluate_execution_block_reason` checks both `RiskControlState` and `TenantRuntimeState` halts; tenant A's halt does not affect tenant B. | **Complete** |
| **P0.6** legacy route hardening | `/api/status`, `/metrics`, `/api/bot/*`, `/api/settings/*`, `/api/ml/train`, and governance writes require platform access; journal, ML training, operations, and professional-analysis execution are tenant-scoped; `/api/journal/executions` filters by tenant; analysis execution passes the DB session and `principal.scope`. | **Complete** |
| **P0.7** negative tests | 28 collected tests (23 test functions) across the four new suites, all passing; route matrix enumerates the live application rather than a placeholder. | **Complete** |

### Residual gaps carried into P1/P2

1. **PostgreSQL RLS is still unverified.** `tests/test_postgres_rls.py` uses `app.current_tenant_id` while `set_database_tenant` sets `app.tenant_id`; the suite is skipped, still references removed fields, and CI connects as the `postgres` superuser. P1.1/P1.2 must add the `NOBYPASSRLS` app role, align the GUC, and add the startup guard.
2. **Worker lease/claim fencing is still incomplete.** Heartbeat/release need tenant context; claim needs the fencing token and a tenant-bound session with `expire_on_commit=False` (P1.3–P1.5).
3. **Scheduling is command-driven per tenant.** `run_auto_cycle` manages open positions for every tenant but only opens new trades for the reserved `local` tenant. Tenant `RUN_CYCLE` commands work through `TenantRuntimeService`; per-tenant scheduled cycles remain P1/P2 work.
4. **Projections still expose platform-wide evidence.** `UiProjectionService` continues to include deployment evidence, restore drills, secret rotations, global strategies, and all cost profiles; tenant-safe filtering is P2.2/P2.5.
5. **Risk accounting is not fully tenant-qualified.** `RiskLedgerService._consecutive_losses` scans global trades and `AccountRiskLedger` is keyed by broker `account_scope`; P2.3 must scope these.
6. **Architecture debt remains.** `app/domain/trading/execution.py` still contains duplicate execution paths, `app/config.py`/`app/models.py` duplicates remain, and `app/config/__init__.py.backup`, `clean_main.py`, and the `PHASE2_*.md` files are untracked leftovers (not committed).
7. **Platform access is manual by design.** An operator must run `python -m app.platform_admin grant --email ...` with `SAAS_PLATFORM_ADMIN_ENABLED=true`; until then platform routes stay closed.
8. **Credential hygiene.** The real `.env` still contains MT5 credentials and a Fernet key; rotate them before any shared or production use and never print the values.

### Status by phase after closure (historical; superseded by the 2026-12-10 re-audit)

- **P0:** complete (this section).
- **P1:** not started — no `deploy/postgres/roles.sql`, startup RLS guard, tenant-bound worker session, or claim fencing.
- **P2:** not started — no migrations `000020`/`000021`; projections, risk ledger, costs, and research evidence still need tenant qualification.
- **P3:** not started — privacy processors, entitlement call sites, password reset/MFA/audit search, and production token lifecycle are absent.
- **P4:** not started as a cleanup workstream; P0 added isolation while preserving the legacy facade.
- **P5:** release gates remain unchecked; CI does not yet run the PostgreSQL non-superuser jobs.

---

## ⚠️ 2026-12-10 P1/P2 Verification Re-Audit

> **Superseded 2026-12-11:** P1 was repaired and verified (CI run `48765508488`), and P2 was repaired and verified at `ff607a4` (CI run `48770689333`). The findings and verdicts below are retained as the historical record of the 2026-12-10 state.

**Scope:** branch `production-readiness` at `b8180c4`; migration head `20261202_000022`. Commits and tags in scope:

| Commit | Milestone | Tag |
|---|---|---|
| `692bcf8` | P0 authorization boundary closure | `production-p0-auth-2026-12-09` |
| `7214b03` | P1 RLS/worker-fencing foundation | `production-p1-rls-worker-fencing-2026-12-09` |
| `b8180c4` | P2 tenant evidence/ledger/scoping | `production-p2-tenant-evidence-ledger-2026-12-09` |

**Verdict:** **P0 remains PASSED.** P1 and P2 are **foundation-only; their exit gates are NOT MET.** The P1/P2 tags record committed code, not accepted gates. Do not describe the project as production-ready, do not start P3/P5 release work, and do not enable public signup or live trading from this evidence.

**SQLite suite:** `181 passed, 10 skipped, 1 warning`. The 10 skips are still the PostgreSQL/RLS/worker tests. The previously uncommitted `tests/conftest.py` improvement (psycopg driver and password-preserving URL serialization) is included in this audit commit, but it does not make the PostgreSQL suite pass.

### P1 findings — exit gate not met

1. **The PostgreSQL suite aborts before any RLS assertion.** Running `RUN_POSTGRES_TESTS=1 pytest tests/test_postgres_rls.py::test_tenant_isolation_rls` fails during migration 20 with `psycopg.errors.UndefinedObject: role "beacon_app" does not exist`. The test fixture/CI never provisions the role. CI still connects as the `postgres` superuser, so even a passing run would bypass RLS. P1.6 is not done.
2. **The PG tests are still stale.** `tests/test_postgres_rls.py` and `tests/test_worker_leases.py` still use `Tenant(slug=..., owner_id=...)`, `Mt5Profile(primary_symbol=..., symbols=...)`, and `SET LOCAL app.current_tenant_id`; the application GUC is `app.tenant_id`. They cannot validate the implemented policies.
3. **The startup guard does not match the schema.** `app/services/rls.py` requires RLS on `tenants`, `tenant_memberships`, `app_users`, and `mobile_sessions`, but migrations never enable RLS/policies on those tables. It also checks a non-existent `strategies` table (the real table is `strategy_registry`) and `strategy_scorecards`, which has no `tenant_id` column or policy. In production `assert_rls_ready()` would raise before serving traffic even with a correctly provisioned `beacon_app` role. P1.2 is incomplete.
4. **The claim path still breaks under transaction-local RLS.** `Mt5ExecutionService.claim_next_job()` calls `db.commit()` and then `db.refresh(job)`; the commit ends the transaction and clears `app.tenant_id`. `release_stale_claims()` can also commit before the lease check, dropping the GUC. The P1 DTO/fencing foundation is useful, but the P1.3/P1.5 acceptance criterion (“no post-commit refresh”) is not met.
5. **`deploy/postgres/roles.sql` has a grant gap.** Its `ALTER DEFAULT PRIVILEGES` statements run as the superuser and therefore do not apply to tables created later by `beacon_migrator` (`FOR ROLE beacon_migrator` is missing). New migration-created tables may be inaccessible to `beacon_app`.
6. **What is real:** `roles.sql`, `app/services/rls.py`, `tenant_transaction()`, `WorkerSessionLocal`, `LeaseDTO`, migration 19 fencing columns, lease validation in `claim_next_job()`, and `_heartbeat_claim()` validation exist and are exercised by SQLite tests. They are a useful base, not a verified RLS gate.

### P2 findings — exit gate not met

1. **The scoping work is substantive.** Migrations 20/21/22 add evidence/cost tenant columns and policies; `OperationsService`, `RiskLedgerService._consecutive_losses`, `AccountRiskLedger` keys, `ExecutionCostService.list_profiles`, `ResearchValidationService.ingest`, and most `UiProjectionService` queries are tenant-qualified. A fresh SQLite `alembic upgrade head` succeeds through `20261202_000022`.
2. **SQLite downgrade fails.** `alembic downgrade 20261202_000018` fails at migration 22 because `op.drop_constraint(..., type_="unique")` is not wrapped in `batch_alter_table` for SQLite. The required upgrade/downgrade evidence is absent.
3. **Migration 21 can mis-tag the legacy global-halt classification.** It first sets `risk_control_state/events.tenant_id='platform'` for `scope IN ('platform','global')`, then rewrites `scope='global'` to `tenant:local:emergency_entry_halt`. A legacy local/global halt row can therefore end up with `tenant_id='platform'` and a local scope key. This must be fixed and tested before a production migration.
4. **Tenant projections still include global strategy data.** `UiProjectionService.build()` calls `strategy_governance.list_strategies(db)`, which returns the global `strategy_registry` (and scorecards) without tenant scope. `StrategyScorecard` still has no `tenant_id`; `/api/strategies/governance` exposes the same global catalog to every tenant. P2.2/P2.4 are not met.
5. **Platform cost profiles are an ambient all-tenant view.** `ExecutionCostService.list_profiles(platform_scope)` returns every tenant’s profiles. The plan requires platform/anonymized aggregates to use a separate method with a minimum cohort threshold, not an all-tenant list.
6. **`build_platform()` exists but no route uses it.** Platform evidence is therefore not available through the UI; that is a feature gap, not a tenant leak. More importantly, the tenant path still needs the global strategy removal above.

### P3/P4/P5 status

- **P3:** not started. `app/services/privacy.py` does not exist; privacy requests are recorded but never processed. `require_entitlement()` has no call sites outside its definition. Password reset, invite/approval registration, MFA/email hooks, and audit search remain absent.
- **P4:** not started. `app/config.py` (427 lines) and `app/models.py` (573 lines) duplicates remain; `app/main.py` is 841 lines, `app/services/trading.py` 3,171, and `app/services/pro_analysis.py` 880. No analyzer extraction or facade reduction was done.
- **P5:** not started. CI only triggers on `main`/`develop` (this work is on `production-readiness`), the PostgreSQL jobs still use the `postgres` superuser, no Playwright config/tests exist, and every release-gate checkbox remains unchecked.

### Project hygiene

- `.env` is correctly ignored and untracked; it still contains real MT5 credentials and a Fernet key. Rotate before any shared or production use; never print or commit the values.
- Untracked leftovers remain intentionally uncommitted: `PHASE2_FIX_PLAN.md`, `PHASE2_PLAN.md`, `PHASE2_WORK_SUMMARY.md`, `app/config/__init__.py.backup`, and `clean_main.py`.
- This audit updates `PRODUCTION_READINESS_PLAN.md`, `README.md`, `MEMORY.md`, `ARCHITECTURE.md`, `SAAS_SECURITY.md`, and `PWA_APP_INTERFACE_PLAN.md` to the 2026-12-10 state.

### Gate status after this audit

| Gate | Status |
|---|---|
| P0 | **PASSED** (2026-12-09) |
| P1 | **NOT MET at this date** — repaired 2026-12-11; see below |
| P2 | **NOT MET at this date** — repaired 2026-12-11; see below |
| P3 | **NOT STARTED** |
| P4 | **NOT STARTED** |
| P5 | **NOT STARTED** |

> **Superseded for P1 and P2:** this table records the 2026-12-10 state. P1 and P2 were repaired and passed on 2026-12-11; see “2026-12-11 P1 Remediation Verification” and “2026-12-11 P2 Tenant Isolation Verification” below.

**Next move (completed later on 2026-12-11):** fix P1.6 and the guard/claim defects before adding more P2 surface; then repair the migration 21/22 up-down path and remove global strategy/scorecard/cost exposure from tenant responses; then P3, P4, and the release gates.

---

## ✅ 2026-12-11 P1 Remediation Verification

**Scope:** branch `production-readiness` at `274457c`; migration head `20261202_000022`. Repair commits: `06ad5fc` (RLS guard/worker fencing/PG tests), `0cc2924` (Windows-only MT5 dependency), `786d397` (pytest import path), `53cb741` (Decimal shadowing), `e11b948`/`4367b1d`/`d0dbf13`/`7cdc10b`/`305522d` (CI PostgreSQL roles and failure annotations), `8b54b4f` (psycopg URL normalization), `274457c` (research-ingest scope fix; fatal-lint gate). Closing tag: `production-p1-rls-worker-fencing-2026-12-11`.

**Verdict:** **P0 remains PASSED; P1 is now PASSED; P2 remained NOT MET at this verification** and was repaired later the same day at `ff607a4` (see “2026-12-11 P2 Tenant Isolation Verification”). P1 was re-verified against a real PostgreSQL instance in CI with the application connected as a `NOBYPASSRLS` role. The 2026-12-10 findings above are historical; each P1 finding was repaired and is covered below.

### P1 findings — repaired

1. **Non-superuser PostgreSQL evidence exists.** `tests/conftest.py` provisions `beacon_migrator` (DDL, `BYPASSRLS`) and `beacon_app` (DML, `NOBYPASSRLS`), migrates as the migrator, and runs assertions through an app-role engine. CI run `48765508488` (commit `274457c`) is green for `PostgreSQL RLS Tests`, `Integration Tests (PostgreSQL)`, and `Worker Lease Fencing Tests`. The suite keeps the admin connection only for role/database provisioning.
2. **Fenced worker lifecycle.** `Mt5ExecutionService.claim_next_job()`, `release_stale_claims()`, `heartbeat_claim()`, `complete_job()`, and `fail_job()` operate inside tenant transactions, validate the live lease/fencing token, and avoid post-commit refreshes. `app/mt5_worker.py` uses `WorkerSessionLocal` with `expire_on_commit=False`.
3. **Startup guard matches the schema.** `app/services/rls_manifest.py` is the canonical list of **26** tenant tables enabled by migrations `000017`, `000020`, and `000022`. `app/services/rls.py` requires each manifest table to exist with `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, and an applicable policy referencing `app.tenant_id`; production fails closed. Auth tables, `tenants`, `tenant_memberships`, `app_users`, `mobile_sessions`, and global strategy tables are intentionally excluded.
4. **Tenant GUC survives nested commits.** `set_database_tenant()` installs an `after_begin` hook that reapplies `app.tenant_id` on every new transaction, so internal commits in `PositionManagementService.activate()/apply()` and `ExecutionCostService.record()` no longer drop tenant scope.
5. **Grants/default privileges are database-agnostic.** `deploy/postgres/roles.sql` no longer depends on `CREATE DATABASE`; default privileges are granted for objects created by `beacon_migrator`, and the fixture applies the bootstrap before Alembic runs.

### Verification evidence

- **CI (authoritative, Linux + PostgreSQL 16):** run `48765508488` at `274457c` — all jobs green: `Unit Tests (SQLite)`, `PostgreSQL RLS Tests`, `Integration Tests (PostgreSQL)`, `Worker Lease Fencing Tests`, `Lint & Typecheck` (fatal `E9/F63/F7/F82` blocking; full 587-finding Ruff baseline and MyPy advisory until P4). `Build Docker Image` is skipped by design on this branch.
- **Local SQLite:** `183 passed, 13 skipped, 1 warning` on Python 3.13 and 3.14; the 13 skips are the PostgreSQL/RLS/worker tests gated by `RUN_POSTGRES_TESTS=1`.
- **Local PostgreSQL:** `196 passed` as `beacon_app` (before the Decimal test fix; CI re-ran the full suite after it).

### P2 — status at this verification (superseded)

The 2026-12-10 P2 findings were still open at this P1 verification: the SQLite downgrade failed at migration 22, migration 21 could mis-tag legacy global-halt rows as the platform tenant, tenant projections still included the global strategy registry/scorecards, and platform cost profiles returned every tenant. These are repaired by the 2026-12-11 P2 verification below; P2 is now PASSED on CI/local evidence.

### Gate status after this verification

| Gate | Status |
|---|---|
| P0 | **PASSED** (2026-12-09) |
| P1 | **PASSED** (2026-12-11) — PG suite green as `beacon_app`; CI run `48765508488` |
| P2 | **NOT MET at this verification** — later repaired; **PASSED 2026-12-11** (see below) |
| P3 | **NOT STARTED** |
| P4 | **NOT STARTED** — full Ruff baseline (587 findings) and MyPy are advisory |
| P5 | **NOT STARTED** — managed Supabase/HF/Netlify provisioning not started |

**Net assessment of the selected fixes 1–4:** they are **net progress, not breakage.** The SQLite/local path is unchanged and green, the PostgreSQL path now executes the same tests as a genuinely restricted role, and the worker/guard defects found on 2026-12-10 are closed with regression coverage. Two caveats remain honest: P1 is verified against CI PostgreSQL, not yet against the managed Supabase project, and P2’s downgrade/projection gaps were still real at this date (repaired below on 2026-12-11).

**Next move (completed 2026-12-11):** repair P2 — make migration 22 downgrade SQLite-safe, make migration 21 backfill deterministic for legacy halt rows, and tenant-scope the strategy/scorecard and platform cost projections. Then provision Supabase/HF/Netlify and re-run the gates against the managed environment.

---

## ✅ 2026-12-11 P2 Tenant Isolation Verification

**Scope:** branch `production-readiness` at `ff607a4`; migration head `20261202_000023`. Repair commit: `ff607a4` ("fix: close P2 tenant isolation gaps"). CI run `48770689333`.

**Verdict:** **P0 and P1 remain PASSED; the P2 exit gate is PASSED** on the CI/local evidence below. This is not a production deployment: managed Supabase/HF/Netlify provisioning is still pending, and P3–P5 remain open. Live trading and public signup stay disabled.

### P2 findings — repaired

1. **SQLite up/down path.** Migrations 19, 20, and 22 now drop dependent indexes and swap unique constraints under `batch_alter_table`; migration 21 uses SQLite-compatible `substr`/`instr` for the ledger downgrade. `tests/test_migrations_p2.py` upgrades through the legacy data backfill, applies migration 23, then downgrades from head to `20261202_000018` successfully.
2. **Legacy halt ownership.** Migration 21 now maps `scope='global'` to `tenant_id='local'` and only `scope='platform'` to `tenant_id='platform'` before rewriting the scope key. Migration 23 repairs databases that already ran the old revision and replaces the legacy SQLite execution-cost unique constraint with `(tenant_id, provider, execution_symbol, session_label)`.
3. **Projection exposure.** `UiProjectionService.build()` returns no strategy registry to tenants; `build_platform()` retains the platform registry; `DashboardService.institutional_context` routes `PlatformScope` to `build_platform`; and `/api/strategies/governance` now requires `require_platform_access`.
4. **Cost scoping.** `ExecutionCostService.record()`, `rebuild_profile()`, `resolve()`, and `list_profiles()` filter/stamp `tenant_id`; TCA writes in `trading.py`/`mt5_execution.py` and backtest cost resolution pass the tenant scope. `platform_aggregates()` reads each tenant under its own transaction-local `app.tenant_id`, requires a minimum cohort (`minimum_tenants`, default 3, floor 2), and returns no tenant identifiers. `/api/research/execution-cost-aggregates` is platform-only.

### Verification evidence

- **CI (authoritative, Linux + PostgreSQL 16):** run `48770689333` at `ff607a4` — `Unit Tests (SQLite)`, `Integration Tests (PostgreSQL)`, `PostgreSQL RLS Tests`, `Worker Lease Fencing Tests`, and `Lint & Typecheck` all green; `Build Docker Image` skipped by design on this branch.
- **Local SQLite:** `186 passed, 13 skipped, 6 warnings`; the 13 skips are the PostgreSQL/RLS/worker gates.
- **New regression coverage:** `tests/test_migrations_p2.py` (upgrade, legacy backfill, repair, downgrade, legacy constraint repair), tenant-vs-platform projection separation, and two-tenant cost isolation/cohort aggregates.

### Remaining caveats

- P2 is verified against SQLite and CI PostgreSQL 16, not yet against the managed Supabase project; the same up/down and RLS gates must be re-run there before production.
- P2.5's full two-tenant API/browser matrix remains incremental coverage, not an exhaustive resource-by-resource suite.
- P3 (SaaS lifecycle), P4 (cleanup; the 587-finding Ruff baseline and MyPy are advisory), and P5 (release gates) remain open.

**Next move:** provision Supabase/HF/Netlify for staging, reproduce P1/P2 there (including migrations 19–23 up/down), then execute P3 and the remaining release gates.

---

## 📌 Baseline Commit (Revert Point)

**CRITICAL**: Before any refactoring, a git baseline was created:

| Property | Value |
|----------|-------|
| **Commit Hash** | `ee0e5cc` |
| **Tag** | `baseline-pre-audit-2026-12-05` |
| **Date** | 2026-12-05 |
| **Message** | `BASELINE: Pre-audit snapshot 2026-12-05 - Original code before Phase 1 refactoring` |
| **Files** | 165 files, 33,403 lines |

### **Revert Commands (for future agents)**
```bash
# Option 1: Hard reset to baseline (DESTROYS all changes)
git reset --hard ee0e5cc

# Option 2: Checkout baseline to new branch (SAFE - preserves current work)
git checkout -b baseline-restore ee0e5cc

# Option 3: Revert specific file to baseline
git checkout ee0e5cc -- path/to/file.py

# Option 4: View baseline diff vs current
git diff ee0e5cc HEAD -- path/to/file.py
```

### **What's Captured in Baseline**
- All source code (`app/`, `alembic/`, `tests/`, root scripts)
- Configuration examples (`.env.example`, `.env.production.example`)
- Documentation (`README.md`, `ARCHITECTURE.md`, `MEMORY.md`, etc.)
- **NOT captured**: `.env` (contains real credentials - correctly gitignored), `__pycache__/`, `.venv/`, `*.db` files

> **⚠️ WARNING**: If Phase 1+ edits break functionality, use the revert commands above. The baseline represents the last known working state before any refactoring.

---

## ✅ Phase 1 Progress (2026-12-05)

**Commit**: `126d0f0` | **Tag**: `phase1-domain-extracted-2026-12-05`

### **Completed**
- Created `app/domain/trading/` package with 7 modules:
  - `snapshots.py` - `MarketSnapshot`, `ExecutionBlockedError`, `trade_to_dict` (extracted from trading.py)
  - `execution.py` - `ExecutionService` with idempotency, BUY/SELL execution logic
  - `risk.py` - `RiskService` with reconciliation, position limits, market guards, daily loss limits
  - `reconciliation.py` - `ReconciliationService` for broker state sync
  - `symbols.py` - `SymbolService` for execution symbol/volume management
  - `backtesting.py` - `BacktestingService` stub (full impl remains in trading.py for now)
  - `service.py` - `TradingService` facade delegating to domain services

- Added imports in `app/domain/trading/__init__.py` for public API
- Original `trading.py` imports from new domain modules (pending full delegation)

### **Next Steps (Phase 1 Continuation)**
1. Complete `TradingService` delegation in original `trading.py` to use domain services
2. Remove duplicated logic from `trading.py` as it delegates to domain services
4. Run tests to verify no regression

### **Test Results (2026-12-05)**
✅ **All 148 tests pass** - No regressions from domain extraction
- `tests/test_app.py`: 41 tests passed
- `tests/test_decision_policy.py`: 5 tests passed
- `tests/test_execution_costs.py`: 4 tests passed
- `tests/test_indicators.py`: 2 tests passed
- `tests/test_operations.py`: 5 tests passed
- `tests/test_p0_risk.py`: 5 tests passed
- `tests/test_p2_portfolio_risk.py`: 5 tests passed
- `tests/test_position_management.py`: 6 tests passed
- `tests/test_position_orchestration.py`: 4 tests passed
- `tests/test_pro_analysis.py`: 6 tests passed
- `tests/test_quant_governance.py`: 6 tests passed
- `tests/test_research_validation.py`: 3 tests passed
- `tests/test_risk_controls.py`: 3 tests passed
- `tests/test_saas_tenancy.py`: 3 tests passed
- `tests/test_strategy_attribution.py`: 4 tests passed
- `tests/test_telegram.py`: 10 tests passed
- `tests/test_trade_accounting.py`: 4 tests passed
- `tests/test_trading.py`: 32 tests passed

---

## Codebase Structure (Verified)

```
C:\Users\21\Desktop\trading bot versions\Beacon V4\
├── app/
│   ├── api/                    # 12 files (9 functional routers + dependencies + __init__)
│   ├── services/               # 30+ service modules (see critical files below)
│   ├── config/                 # 702-line Settings package (pydantic-settings)
│   ├── models/                 # 9 domain model modules
│   ├── config.py               # 427 lines, dead duplicate shadowed by app/config/ ⚠️
│   ├── models.py               # 573 lines, dead duplicate shadowed by app/models/ ⚠️
│   ├── main.py                 # 892 lines, FastAPI app + inline legacy routes ⚠️
│   ├── database.py             # Alembic + SQLAlchemy setup
│   └── schemas.py              # Pydantic request/response models
├── alembic/versions/           # 18 migrations (latest: 20261202_000018)
├── tests/                      # 17 test files, ~20K LOC
├── .env                        # DEV CONFIG - CONTAINS REAL CREDENTIALS ⚠️
├── requirements.txt            # 13 deps (FastAPI, SQLAlchemy, MT5, etc.)
└── start_Beacon_V4_Production.ps1
```

---

## Critical Files Requiring Attention (Verified by Line Count)

| File | Lines | Issue | Priority |
|------|-------|-------|----------|
| `app/services/trading.py` | **3,030** | God class: snapshots, execution, risk, reconciliation, MT5, strategy coordination | P4 cleanup (after P0/P1 security) |
| `app/main.py` | **892** | Inline legacy routes + duplicate emergency route + app lifecycle | P0 for route extraction/auth; P4 for full split |
| `app/services/pro_analysis.py` | **880** | Monolithic analysis engine; 6 analyzers exist but inside `base.py` | P4 cleanup |
| `app/services/strategy_engine.py` | **691** | Legacy engine still imported by domain modules/tests; do not delete before moving `StrategySignal`/`StrategyDecision` | P4 cleanup |
| `app/models.py` | **573** | Dead duplicate shadowed by `app/models/` package; not imported | P4 cleanup |
| `app/config.py` | **427** | Dead duplicate shadowed by `app/config/` package; not imported | P4 cleanup |

---

## Verified Weaknesses (Code-Confirmed)

### 1. **Security - REAL CREDENTIALS IN REPO** 🔴
```env
# .env:69-71 - ACTUAL MT5 CREDENTIALS COMMITTED
MT5_LOGIN=435178638
MT5_PASSWORD=$Account07
MT5_SERVER=Exness-MT5Trial9
MT5_PROFILE_ENCRYPTION_KEY=d65hkmXNQoAHVD2L33HY6zb5N3YpbKO7Q8BXx3L_z4E=
```
**Action**: Rotate immediately. Use `.env.example` only. Add pre-commit secret scanning.

### 2. **No PostgreSQL RLS Testing** 🔴
- Migration `20261202_000017_saas_tenancy.py:246-254` creates RLS policies
- **All 17 test files use SQLite only** - RLS never exercised
- Worker lease fencing (`mt5_workers.py`) untested under concurrency

### 3. **Async/Sync Mismatch** 🟡
- `Mt5TradingClient` uses `asyncio.to_thread()` for blocking MT5 calls (`mt5.py:69-99`)
- `SessionLocal` is synchronous - blocks event loop in async endpoints
- No connection pooling for MT5 (new connection per operation)

### 4. **Testing Gaps** 🟡
| Missing | Evidence |
|---------|----------|
| PostgreSQL integration tests | All tests use `:memory:` SQLite |
| MT5 terminal integration | Only `FakeMt5Client` in tests |
| API contract tests | Tests mock services, no `TestClient` full cycles |
| Load/concurrency tests | Worker lease fencing untested |
| Coverage reporting | No `pytest-cov` configured |

### 5. **Observability Gaps** 🟡
- Structured logging exists (`main.py:52-54`) but no correlation IDs
- No OpenTelemetry, Prometheus metrics, or distributed tracing
- `ObservabilityStore` is in-memory only

---

## Architecture Strengths (Verified)

| Area | Implementation |
|------|----------------|
| **Multi-tenancy** | Complete `CurrentPrincipal → TenantScope → tenant-qualified queries` with worker leases (`tenancy.py`, `mt5_workers.py`) |
| **Strategy Governance** | Lifecycle: RESEARCH → BACKTESTING → VALIDATION → PAPER_TRADING → ACTIVE with scorecards (`strategy_governance.py`) |
| **Multi-timeframe Analysis** | 6 timeframes, session-aware, VWAP/ATR/Smart Money (`pro_analysis.py`, `multi_timeframe.py`) |
| **MT5 Execution** | Dual-mode (direct/queue), idempotency keys, position management, reconciliation (`mt5_execution.py`) |
| **Database Migrations** | 18 Alembic versions, irreversible SaaS migration documented |
| **Risk Controls** | Daily loss limits, correlation caps, VaR/ES, emergency halt (`risk_controls.py`, `risk_ledger.py`) |

---

## Immediate Action Items (Priority Order)

### **P0 - Do First (Blockers for Production)**

1. **Rotate all secrets in `.env`** - MT5 login, password, Fernet key
2. **Split `trading.py`** into:
   - `app/domain/trading/snapshots.py` - MarketSnapshot, snapshot building
   - `app/domain/trading/execution.py` - Order placement, reconciliation
   - `app/domain/trading/risk.py` - Risk blocks, position limits
   - `app/domain/trading/service.py` - TradingService orchestration
2. **Split `main.py`** into router modules + `app/main.py` < 200 lines
3. **Add PostgreSQL test container** to CI - test RLS policies, worker leases

### **P1 - Do Next (Velocity Enablers)**

5. **Extract strategy modules** to `app/domain/strategy/modules/` (12 strategies)
6. **Decompose `pro_analysis.py`** into timeframe analyzers + composition service
7. **Add `pytest-cov`** with `--cov-fail-under=80` gate
8. **Implement async SQLAlchemy** (`sqlalchemy.ext.asyncio`) for true async DB
9. **Add structured logging** with `structlog` + correlation IDs

### **P2 - Production Hardening**

10. **OpenTelemetry instrumentation** (FastAPI, SQLAlchemy, HTTPX)
11. **Prometheus metrics** + `/metrics` endpoint
12. **Health check depth** (DB, MT5, Redis connectivity)
13. **Graceful shutdown** for in-flight trades
14. **API versioning** (`/api/v1/...`)
15. **Rate limiting** on all public endpoints

---

## Configuration for Future Agents

### **Environment Setup**
```bash
cd "C:\Users\21\Desktop\trading bot versions\Beacon V4"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   # EDIT WITH YOUR CREDENTIALS
alembic upgrade head
./start_Beacon_V4_Production.ps1 -OpenBrowser
```

### **Test Commands**
```bash
# Run all tests
pytest tests/ -v

# With coverage (after adding pytest-cov)
pytest tests/ --cov=app --cov-report=term-missing --cov-fail-under=80

# Specific test modules
pytest tests/test_saas_tenancy.py -v
pytest tests/test_trading.py -v
```

### **Key Entry Points for Development**
| Task | File/Command |
|------|--------------|
| Add new strategy | `app/services/strategy_modules.py` + register in `strategy_engine.py` |
| New API endpoint | Add to appropriate router in `app/api/` |
| New DB model | Add to `app/models.py` + create Alembic migration |
| MT5 execution changes | `app/services/mt5_execution.py` + `mt5.py` |
| Risk rule changes | `app/services/risk_controls.py` + `central_risk.py` |

---

## Known Technical Debt (Documented for Tracking)

| Debt Item | Location | Effort | Risk |
|-----------|----------|--------|------|
| 200+ flat settings | `config.py` | Medium | Config errors |
| Magic strings ("direct", "queue", "auto") | Throughout | Low | Typos |
| No startup self-check implementation | `config.py:28` | Low | Silent misconfig |
| Irreversible SaaS migration | `alembic/versions/20261202_000017...` | N/A | Data loss if rolled back |
| In-memory `ObservabilityStore` | `observability.py` | Medium | No prod observability |
| MT5 connection per operation | `mt5.py:69-99` | Medium | Latency, connection limits |

---

## Next Steps for Coding Agents

### **If asked to "add a feature"**
1. Check if it belongs in existing god class → **refactor first**
2. Follow domain-driven structure: `app/domain/<area>/`
3. Add tests in `tests/test_<area>.py`
4. Update this memory file

### **If asked to "fix a bug"**
1. Reproduce with test first
2. Check if bug stems from god class coupling
3. Fix + add regression test
4. Consider if refactor would prevent recurrence

### **If asked to "prepare for production"**
Follow `PRODUCTION_READINESS_PLAN.md`, not this historical list:
1. P0 — close the authorization boundary; P1 — make PostgreSQL RLS real with a non-bypass role and fenced workers.
2. Rotate all secrets before sharing or deploying; `.env` currently holds real MT5 credentials.
3. Provision PostgreSQL with separate migrator/app roles; run the two-tenant and non-superuser RLS suites.
4. Add monitoring only after P0/P1 gate: OTel + Prometheus + Grafana.
5. Do not enable live trading or public signup before the release gates pass.

---

## Context for LLM Agents

**This codebase rewards**: Domain knowledge (trading, MT5, SaaS), incremental refactoring, test-first changes.

**This codebase punishes**: Large sweeping changes without tests, ignoring tenant isolation, adding to god classes.

**Best approach**: Small PRs, each with tests, gradually extracting domain modules from god classes while keeping tests green.

---

*Update this file after every significant change. It is the source of truth for project state.*

---

## 📋 Phase 2 Strategic Plan (2026-12-05)

**Baseline**: Commit `9b2294f` — Phase 1 complete, 148 tests pass

### Phase 2A — API Router Modularization (Week 1)
Split `main.py` (1,830 lines) into 8 router modules + thin `create_app()` < 200 lines.

| Step | Action | Verification |
|------|--------|--------------|
| 2A.1 | Create `app/api/dependencies.py` — extract auth/dependency helpers | Import test passes |
| 2A.2 | Create `app/api/market_intelligence.py` | Import test passes |
| 2A.3 | Create `app/api/strategies.py` | Import test passes |
| 2A.4 | Create `app/api/risk.py` | Import test passes |
| 2A.5 | Create `app/api/execution.py` + `_background_trading_loop` | Import test passes |
| 2A.6 | Create `app/api/administration.py` (MT5 profiles, mobile, tenant, auth) | Import test passes |
| 2A.7 | Create `app/api/auth.py` | Import test passes |
| 2A.8 | Update `main.py` imports + wire routers in `create_app()` | All router imports work |
| 2A.9 | Remove ALL inline route handlers now in routers (keep only lifespan, /login, /legacy-dashboard, /api/status, /api/journal/executions, /api/reconciliation/status, /metrics, /api/ml/*, /health) | **148 tests pass** |
| 2A.10 | Tag: `phase2a-routers-complete-<date>` | Baseline for rollback |

### Phase 2B Completion Status (2026-12-05) ⚠️ PARTIAL — DELEGATION ADDED, ORIGINAL LOGIC RETAINED
**Tag**: `phase2b-trading-delegated-2026-12-05`

| Step | Action | Domain Module | Status |
|------|--------|---------------|--------|
| 2B.1 | Move MarketSnapshot/ExecutionBlockedError | `snapshots.py` | ✅ Done |
| 2B.2 | Move order execution, idempotency, MT5 queue | `execution.py` | ✅ Done |
| 2B.3 | Move pre-trade risk blocks, position limits, daily loss | `risk.py` | ✅ Done |
| 2B.4 | Move reconcile_broker_state, hydrate_authoritative_state | `reconciliation.py` | ✅ Done |
| 2B.5 | Move symbol/volume management | `symbols.py` | ✅ Done (existing) |
| 2B.6 | Move run_backtest, run_portfolio_backtest | `backtesting.py` | ✅ Done |
| 2B.7 | Wire TradingService.__init__ → create domain services, delegate all | `service.py` | ⚠️ Delegation exists; original methods retained |
| 2B.8 | Add delegation methods for public API | `trading.py` | ⚠️ Added, but file still ~3,030 lines |
| 2B.9 | **148 passed, 10 skipped** | — | ✅ Done |
| 2B.10 | Tag: `phase2b-trading-delegated-2026-12-05` | — | ✅ Done |

**Metrics**:
- `app/services/trading.py`: ~3,030 lines (delegation layer added, original methods NOT removed)
- All 5 domain services wired: ExecutionService, RiskService, ReconciliationService, SymbolService, BacktestingService
- Delegation layer established for: build_snapshot, run_auto_cycle, run_cycle, run_backtest, run_portfolio_backtest, reconcile_broker_state, hydrate_authoritative_state, symbol management
- 148 passed, 10 skipped

### Phase 2C Completion Status (2026-12-05) ⚠️ PARTIAL — DOMAIN MODULES EXIST, LEGACY ENGINE STILL LOADED
**Tag**: `phase2c-strategies-decomposed-2026-12-05`

| Step | Action | Status |
|------|--------|--------|
| 2C.1 | Create `app/domain/strategy/modules/base.py` with `StrategySignal`, `CallableStrategyModule`, abstract base | ✅ Done |
| 2C.2 | Extract each of 12 strategies to its own module in `app/domain/strategy/modules/` | ✅ Done (12 files) |
| 2C.3 | Create `app/domain/strategy/engine.py` — thin `StrategyEngine` registry with shared utils | ✅ Done |
| 2C.4 | Update `app/services/trading.py` → import from `app.domain.strategy.engine` | ✅ Done |
| 2C.5 | **148 passed, 10 skipped** | ✅ Done |
| 2C.6 | Tag: `phase2c-strategies-decomposed-2026-12-05` | ✅ Done |

**Metrics**:
- 12 strategy modules extracted: trend_following, breakout, scalping, mean_reversion, momentum, smart_money_concepts, grid, sentiment_bias, pattern_heuristic, multi_timeframe_confluence, pivot_breakout
- Shared utilities module with helpers: _ema, _macd, _atr_pct, _safe_rsi, _build_signal, _detect_regime, _weight_by_regime, _combine_risk_levels
- Thin StrategyEngine registry (~200 lines) using domain modules
- 148 passed, 10 skipped

### Phase 2D Completion Status (2026-12-05) ⚠️ PARTIAL
**Tag**: `phase2d-pro-analysis-decomposed-2026-12-05`

| Step | Action | Status |
|------|--------|--------|
| 2D.1 | Create base `TimeframeAnalyzer` ABC + `TimeframeAnalysis` dataclass | ✅ Done |
| 2D.2 | Extract 6 timeframe analyzers (1m, 5m, 15m, 1h, 4h, 1d) | ⚠️ **PARTIAL** - `base.py` defines the factory and all 6 analyzer classes in one file; separate modules were not created |
| 2D.3 | Extract session/overlap logic → `session_analyzer.py` | ✅ Done |
| 2D.4 | Extract style profiles (Scalping/Day/Swing) → `style_analyzer.py` | ✅ Done |
| 2D.5 | Create `composition.py` — `ProfessionalAnalysisService` orchestrates analyzers | ✅ Done |
| 2D.6 | Update imports in `trading.py` / `market_intelligence.py` | ✅ Done |
| 2D.7 | **148 passed, 10 skipped** | ✅ Done (tests use `ProfessionalAnalysisService` which works) |
| 2D.8 | Tag: `phase2d-pro-analysis-decomposed-2026-12-05` | ✅ Created (but incomplete) |

**Metrics**:
- `app/domain/analysis/composition.py`: 651 lines - `ProfessionalAnalysisService` composes all analyzers
- `app/domain/analysis/session_analyzer.py`: 110 lines
- `app/domain/analysis/style_analyzer.py`: 119 lines
- `app/domain/analysis/timeframes/`: `base.py` (268 lines) holds `TimeframeAnalysis`, the `TimeframeAnalyzer` base class and `TimeframeAnalyzerFactory`; each analyzer now lives in `analyzer_1m.py` … `analyzer_1d.py` and the package re-exports them (dedupe Step 5)
- `pro_analysis.py` is now a 12-line re-export of `app.domain.analysis`; the live code is `composition.py` (dedupe Step 4)
- 148 passed, 10 skipped (not 148/148)

### Phase 2E Completion Status (2026-12-05) ⚠️ PARTIAL — INFRASTRUCTURE EXISTS, VALIDATION NOT PASSING
**Tag**: `phase2e-postgres-tests-2026-12-05`

| Step | Action | Status |
|------|--------|--------|
| 2E.1 | Add `testcontainers` + `psycopg2`/`psycopg3` to `requirements-test.txt` | ✅ Done |
| 2E.2 | Create `conftest.py` fixture: `postgres_db` — spins up PostgreSQL, runs Alembic | ✅ Done |
| 2E.3 | Add `pytest.ini` marker: `@pytest.mark.postgres` | ✅ Done |
| 2E.4 | Create `tests/test_postgres_rls.py` — test RLS with two tenants | ✅ Done |
| 2E.5 | Create `tests/test_worker_leases.py` — test `mt5_workers.py` fencing under concurrency | ✅ Done |
| 2E.6 | Update CI (GitHub Actions) to run PostgreSQL tests | ✅ Done |
| 2E.7 | Tag: `phase2e-postgres-tests-2026-12-05` | ✅ Done |

**Metrics (verified 2026-12-08)**:
- PostgreSQL test files exist, but `tests/test_postgres_rls.py` and `tests/test_worker_leases.py` use removed model fields and `app.current_tenant_id` instead of `app.tenant_id`.
- The official suite fails at setup with `password authentication failed for user "test"`; it is not a passing CI gate.
- CI connects as the `postgres` superuser, so RLS is bypassed even if the tests ran.
- Worker lease/claim tests skip the enforced-RLS failures found in the manual non-superuser probe.
- 148 passed, 10 skipped (PostgreSQL/RLS/worker).

### Phase 2F Completion Status (2026-12-05) ⚠️ PARTIAL
**Tag**: `phase2f-config-models-2026-12-05`

| Step | Action | Status |
|------|--------|--------|
| 2F.1 | Create `app/config/` package with nested settings modules | ✅ Done |
| 2F.2 | `Settings` composes nested models with backward-compatible accessors | ✅ Done |
| 2F.3 | Split `models.py` into domain-organized modules (9 files) | ✅ Done |
| 2F.4 | Update imports across codebase | ✅ Done |
| 2F.5 | **148 passed, 10 skipped** | ✅ Done |
| 2F.6 | Tag: `phase2f-config-models-2026-12-05` | ✅ Done |

**Metrics**:
- `app/config/__init__.py`: 702 lines, but duplicate field blocks remain in that one file
- `app/models/`: 9 domain-organized modules (tenancy, trading, mt5, users, risk, strategy, execution, operations, analytics)
- `models.py` 573 lines → **NOT DELETED**; dead duplicate shadowed by `app/models/`
- `config.py` 427 lines → **NOT DELETED**; dead duplicate shadowed by `app/config/`
- 148 passed, 10 skipped

### Phase 2 Acceptance Gates (UPDATED)
- `app/main.py` < 200 lines → **892 lines** (NOT MET)
- `app/services/trading.py` < 300 lines → **3,030 lines** (NOT MET)
- All 12 strategies in `app/domain/strategy/modules/` → ✅ Done
- `pro_analysis.py` decomposed into ≥ 6 timeframe analyzers → ⚠️ PARTIAL — 6 classes exist inside `base.py`, not separate modules
- 148 tests pass on SQLite (default) → ✅ 148 passed, 10 skipped
- PostgreSQL RLS tests pass in CI (`pytest -m postgres`) → ❌ NOT VERIFIED — suite stale, CI role is superuser
- No new lint/type errors (`ruff check . && mypy app/`) → ❌ NOT VERIFIED — ruff/mypy are not installed in the venv
- Each phase tagged for safe rollback → ✅ Done

### Phase 2A Completion Status (2026-12-05) ⚠️ PARTIAL — ROUTERS MOVED, MAIN.PY STILL 892 LINES WITH INLINE ROUTES
**Tag**: `phase2a-routers-complete-2026-12-05`

| Step | Action | Status |
|------|--------|--------|
| 2A.1 | Create `app/api/dependencies.py` — extract auth/dependency helpers | ✅ Done |
| 2A.2 | Create `app/api/market_intelligence.py` | ✅ Done |
| 2A.3 | Create `app/api/strategies.py` | ✅ Done |
| 2A.4 | Create `app/api/risk.py` | ✅ Done |
| 2A.5 | Create `app/api/execution.py` + `_background_trading_loop` | ✅ Done |
| 2A.6 | Create `app/api/administration.py` (MT5 profiles, mobile, tenant, auth) | ✅ Done |
| 2A.7 | Create `app/api/auth.py` | ✅ Done |
| 2A.8 | Wire all routers in `main.py` `create_app()` | ✅ Done |
| 2A.9 | Remove inline routes from `main.py` (keep only essential) | ⚠️ Partial — many inline legacy routes remain |
| 2A.10 | **148 passed, 10 skipped** | ✅ Done |
| 2A.11 | Tag: `phase2a-routers-complete-2026-12-05` | ✅ Done |

**Metrics**:
- `main.py`: 1,830 → **892 lines** (51% reduction, NOT < 200)
- 12 files in `app/api/` (9 functional routers + dependencies + `__init__`)
- Duplicate helpers removed, centralized in `app.api.dependencies`
- Test imports updated to use `app.api.dependencies`

---

## ❌ INCOMPLETE WORK - REASONS FOR FALSE COMPLETION VERDICTS

### 1. **Phase 2B - TradingService Delegation (CLAIMED ✅, ACTUALLY ⚠️ PARTIAL)**
**Claimed**: "148/148 tests pass" with delegation layer (actual: 148 passed, 10 skipped)
**Reality**:
- `trading.py` still **3,030 lines** (not < 300)
- `_build_snapshot` method (205 lines) STILL EXISTS in `trading.py`
- Original methods NOT removed - delegation layer ADDED on top
- `strategy_engine.py` (691 lines) STILL EXISTS
- `pro_analysis.py` (880 lines) STILL EXISTS
- **Root cause**: Delegation layer ADDED on top of original code, NOT REPLACED

### 2. **Phase 2D - Pro Analysis Decomposition (CLAIMED ✅, ACTUALLY ⚠️ PARTIAL)**
**Claimed**: "6 timeframe analyzers extracted"
**Reality**:
- Only `app/domain/analysis/timeframes/base.py` EXISTS (1 file) and it contains the factory plus all 6 analyzer classes.
- Separate analyzer modules (1m, 5m, 15m, 1h, 4h, 1d) were **NOT CREATED**.
- `pro_analysis.py` 880 lines STILL EXISTS at root and is still imported by `main.py`/tests.
- `ProfessionalAnalysisService` (651 lines) in `composition.py` works and uses the analyzer classes, but the module split is incomplete.

### 3. **Phase 2F - Config/Models Cleanup (CLAIMED ✅, ACTUALLY ⚠️ PARTIAL)**
**Claimed**: "Split `models.py` and `config.py` into domain modules"
**Reality**:
- `models.py` 573 lines **STILL EXISTS** alongside `app/models/` (9 modules)
- `config.py` 427 lines STILL EXISTS alongside `app/config/__init__.py` (702 lines)
- Both originals NOT DELETED - both coexist causing confusion

### 4. **Phase 2A - Main.py Reduction (CLAIMED ✅, ACTUALLY ⚠️ PARTIAL)**
**Claimed**: "main.py 1,830 → ~500 lines"
**Reality**: **892 lines** (51% reduction, NOT the < 200 target)
- 12 files in `app/api/` (9 functional routers + dependencies + `__init__`)
- Many inline legacy routes remain, including duplicate emergency routes

---

## ROOT CAUSES OF FALSE COMPLETION VERDICTS

| Issue | Root Cause |
|-------|------------|
| Delegation without removal | Added delegation layer ON TOP of original code instead of REPLACING |
| Timeframe analyzers not extracted | Implemented all 6 classes inside `base.py`; forgot to split them into modules |
| Original files not deleted | "Decomposed" meant "added new modules alongside" not "replaced" |
| Premature victory declarations | Checked "tests pass" but didn't verify structural changes |
| No structural validation | Relied on test pass rate only, not structural metrics |

---

## TEST STATUS: **148 PASSED, 10 SKIPPED** ✅

```
148 passed, 10 skipped (PostgreSQL/RLS/worker tests gated by RUN_POSTGRES_TESTS=1)
```

The 10 skipped tests are not passing evidence. The official PG suite is currently stale and fails at setup; CI uses the `postgres` superuser, so RLS is not exercised. See the 2026-12-08 update at the top and `PRODUCTION_READINESS_PLAN.md`.

---

## ROLLBACK COMMANDS (UPDATED)
```bash
# Phase 2A - Routers
git reset --hard phase2a-routers-complete-2026-12-05

# Phase 2B - Trading Delegation
git reset --hard phase2b-trading-delegated-2026-12-05

# Phase 2C - Strategies
git reset --hard phase2c-strategies-decomposed-2026-12-05

# Phase 2D - Pro Analysis
git reset --hard phase2d-pro-analysis-decomposed-2026-12-05

# Phase 2E - PostgreSQL Tests
git reset --hard phase2e-postgres-tests-2026-12-05

# Phase 2F - Config/Models
git reset --hard phase2f-config-models-2026-12-05

# Fixes
git reset --hard phase2-fixes-complete-2026-12-06

# Full Phase 2 (return to Phase 1 baseline)
git reset --hard phase1-domain-extracted-2026-12-05
```

---

## NEXT ACTIONS REQUIRED TO COMPLETE PHASE 2

> **SUPERSEDED (2026-12-09):** Do not execute the delete-first priorities below. The active sequence is `PRODUCTION_READINESS_PLAN.md` P1 → P2 → P3 → P4 (P0 is complete). Refactors must wait until PostgreSQL RLS is verified. The items below remain as historical context only.

### Priority 1: Fix Phase 2D - Create 6 Timeframe Analyzers
Create in `app/domain/analysis/timeframes/`:
- `analyzer_1m.py`
- `analyzer_5m.py`
- `analyzer_15m.py`
- `analyzer_1h.py`
- `analyzer_4h.py`
- `analyzer_1d.py`

Each implements `TimeframeAnalyzer` ABC from `base.py`.

### Priority 2: Complete Phase 2B - Remove Original Methods from trading.py
- Remove `_build_snapshot` (205 lines) from `trading.py`
- Remove all methods that have delegation equivalents
- Keep only delegation layer + `TradingService` orchestration logic

### Priority 3: Complete Phase 2D - Remove pro_analysis.py
- Delete `app/services/pro_analysis.py` (880 lines)
- Ensure `ProfessionalAnalysisService` in `composition.py` uses new timeframe analyzers

### Priority 4: Complete Phase 2F - Delete Original Files
- Delete `app/services/trading.py` original methods (keep delegation only)
- Delete `app/services/strategy_engine.py` (691 lines)
- Delete `app/services/pro_analysis.py` (880 lines)
- Delete `app/models.py` (573 lines) - verify all imports use `app.models.*`
- Delete `app/config.py` (427 lines) - verify all imports use `app.config`

### Priority 5: Complete Phase 2A - Reduce main.py Further
- Target: < 200 lines
- Remove any remaining inline routes

---

## CORRECTED TEST STATUS
- **148 passed, 10 skipped** at the pre-P0 baseline — not 148/148. **Current P0-closure suite (2026-12-09): `176 passed, 10 skipped`.**
- 10 skipped = PostgreSQL/RLS/worker tests gated by `RUN_POSTGRES_TESTS=1`; they currently fail at setup and use stale fields/GUC.
- 0 failures in the SQLite suite; that does not validate tenant isolation.
- Production readiness is tracked in `PRODUCTION_READINESS_PLAN.md`.

---

## HISTORICAL P0 MILESTONE ENTRIES (2026-12-08)

> These entries record the code as committed on 2026-12-08. Their "Partial" status and open items were superseded by the **2026-12-09 P0 Closure Re-Audit** above. Read them as history; do not treat their failures as current.

## MILESTONE: P0 Auth Boundary - 2026-12-08

- **Tag**: `production-p0-auth-2026-12-08`
- **Commit**: `bfdf806`
- **Status**: Historical — code committed as partial; **P0 closed 2026-12-09** (see closure section above)

### Changes Implemented:
- **P0.1**: Added security switches (`legacy_control_api_enabled`, `saas_platform_admin_enabled`) to Settings
- **P0.1**: Updated `validate_saas_configuration()` to require `legacy_control_api_enabled=false` in production
- **P0.1**: Removed duplicate settings blocks from config (cleaned up 3x duplicate sections)
- **P0.2**: Added `PlatformScope` dataclass for platform-wide operations
- **P0.2**: Added `require_platform_access` and `require_platform_write` dependencies
- **P0.2**: Added route security matrix test skeleton (`tests/test_route_security_matrix.py`)
- **P0.2**: Added `require_tenant_session` alias for readability

### Test Results:
- **152 passed, 10 skipped** (baseline 148 + 4 route-registration tests)
- The four added tests are not negative auth tests; the route matrix is a placeholder.
- The re-audit found regressions in the emergency-stop route and anonymous legacy writes; see above.

### Next Steps:
P0.3/P0.4 and P0.7 remain incomplete. Repair the auth boundary before starting P1.

---

## MILESTONE: P0 Legacy Dashboard & Positions IDOR - 2026-12-08

- **Tag**: `production-p0-positions-2026-12-08`
- **Commit**: `f231203`
- **Status**: Historical — code committed as partial; **P0 closed 2026-12-09** (see closure section above)

### Changes Implemented:
- **P0.3**: Added `require_platform_access` to `/legacy-dashboard`
  - Intended production behavior (legacy_control_api_enabled=false): redirect to `/` (307) or return 410 Gone. Re-audit found this branch is unreachable because the dependency raises 401/403 before the handler.
  - Intended development behavior: derive tenant from the principal and add Sunset/Deprecation headers. The handler currently does not set `request.state.principal`, and `DashboardService.institutional_context` still calls stale unscoped service signatures.
  - Never renders hardcoded "local" tenant data in production

- **P0.4**: Fixed `/api/positions/manage` IDOR vulnerability
  - Added `principal: CurrentPrincipal = Depends(require_csrf)` to route
  - Filter `PositionManagementState` and `Trade` queries by `tenant_id == principal.tenant_id`
  - Updated `TradingService.manage_open_positions(db, scope: TenantScope)` with mandatory tenant scope in the signature; the service/queue path still stamps jobs with the global `mt5_runtime_owner_id`
  - Added `manage_open_positions_platform(db, scope: PlatformScope)` for tests/diagnostics only
  - Changed `run_auto_cycle` to call `manage_open_positions_platform`; this violates the plan rule that workers must never call the global variant and remains a defect
  - Returns generic 404/409 without revealing foreign ticket existence in the HTTP route

### Test Results:
- **152 passed, 10 skipped** (baseline maintained)
- Position orchestration tests pass, but no cross-tenant HTTP test exists.
- The HTTP filter is real; the service/queue path still uses global `mt5_runtime_owner_id` and `close_symbol` is unscoped.

### Next Steps:
P0.4 is not end-to-end complete. Proceed to P0.5 only after the service/queue tenant binding is fixed.
Proceed to P0.6: Legacy route hardening per auth matrix.
Then P0.7: P0 tests (route security matrix, tenant isolation, positions isolation, emergency scope, legacy auth mode).

---

## MILESTONE: P0 Tenant-scoped Emergency Stop & Legacy Route Hardening - 2026-12-08

- **Tag**: `production-p0-emergency-legacy-2026-12-08`
- **Commit**: `6abdd8e`
- **Status**: Historical — code committed as partial; **P0 closed 2026-12-09** (see closure section above)

### Changes Implemented:

#### P0.5: Tenant-scoped Emergency Stop
- Updated `EmergencyStopService` to use tenant-qualified keys: `tenant:{tenant_id}:emergency_entry_halt` and `platform:emergency_entry_halt`
- Modified all methods (`get_state`, `set_state`, `entry_block_reason`, `list_events`) to accept `TenantScope` or `PlatformScope`
- Added scoped `/api/risk/emergency-stop` handlers in `main.py` using `principal.scope` for tenants and platform scope for operators. A stale `app.api.risk` duplicate is registered first and returns 500, so the working handlers are unreachable.
- Updated `Mt5ExecutionService.process_next_job` to check tenant-scoped emergency stop before job submission.
- Updated `TradingService._evaluate_execution_block_reason` to accept a scope; when omitted it silently defaults to tenant `"local"` instead of failing closed.
- Updated `UiProjectionService.build` to use tenant-scoped emergency stop.
- Tests updated to pass `TenantScope`; no cross-tenant or legacy-row fallback test exists.

#### P0.6: Legacy Route Hardening (per auth matrix)
- `/api/status`, `/metrics` → `require_platform_access` (platform operator only)
- `/api/reconciliation/status` → `require_current_principal` (tenant session)
- `/api/journal/executions` → `require_tenant_or_platform` (auth added, but the service query still lacks a tenant filter)
- `/api/ml/status`, `/api/ml/predict` → `require_current_principal` (tenant session)
- `/api/ml/train` → `require_platform_write` (platform operator only)
- `/api/analysis/pro`, `/api/analysis/pro/execute` → `require_current_principal`/`require_csrf` (auth added, but `/execute` passes `db=None` and still uses global settings)
- `/api/operations/*` split:
  - `events`, `alerts` → tenant session (service defaults still list all tenants; `resolve_event` fetches by ID only)
  - `deployment-evidence`, `secret-rotations`, `database-readiness` → platform access
- `/api/strategies/governance` writes → `require_platform_write` (platform operator only)
- Added `require_tenant_or_platform` dependency for endpoints needing both tenant and platform access with legacy control key fallback
- `/api/bot/*` and `/api/settings/*` were not converted and remain legacy IP/control-key-only; `enforce_write_access` never checks `legacy_control_api_enabled`

### Test Results:
- **152 passed, 10 skipped** (baseline maintained)
- No negative route/tenant tests were added; the “legacy control key tests” claim has no matching test file.
- The scoped emergency-stop route is shadowed by a duplicate and returns 500; see above.

### Next Steps:
P0.7 is still required. Do not start P1 until the P0 exit gate is actually green.

---

## MILESTONE: Web Sign-In and Cost-Profile Scope — 2026-12-11

**Scope:** branch `freebuff/908e03dbea1a0c380fd80bc1`, commits `e1a9b2e` and `9e60ae0`. Suite: **310 passed, 13 skipped**.

### Fixed

1. **Web sign-in returned HTTP 500.** `app/api/auth.py` called `AuthRateLimiter.check()`, which does not exist. The web route now uses the same calls as the mobile route: `retry_after_seconds()` returns 429 when limited, `record_failure()` on a bad password, `reset()` on success.
2. **The cost-profile list returned HTTP 500.** `GET /api/research/execution-cost-profiles` called `ExecutionCostService.list_profiles(db)` with no scope. The route now passes `request.state.principal.scope`, so a tenant sees only its own rows.

### Tests added (`tests/test_web_sign_in.py`)

- `test_web_sign_in_loads_every_workspace` — a wrong password returns 401; a good sign-in returns 200 with a CSRF token and a session cookie; all eight workspace pages return 200 and HTML.
- `test_research_lab_shows_only_the_signed_in_tenant` — the API lists only the signed-in tenant's cost profile; the Research Lab page shows that profile and not the other tenant's.

### Still open — UI Phase 0 (`UI_UX_AUDIT_2026-12-10.md`)

- Playwright smoke test. HTTP-level tests exist; no browser test does.
- Security headers: CSP, `Permissions-Policy`, `nosniff`, `Referrer-Policy`, `Cache-Control: no-store`.
- Account menu and sign out. No template contains "logout"; `/api/auth/logout` and `/api/me/sessions` have no UI.
- 401 interceptor in `api-client.js`; login page layout; bottom tab bar; mobile card tables.

### Still open — tenant data

- `strategy_governance.list_strategies(db)` is still called with no tenant scope in `app/api/strategies.py:39`, `app/services/ui_projections.py:174` and `app/services/ui_projections.py:289`.
- `require_entitlement()` in `app/services/tenancy.py` has no call sites.
- `ExecutionCostService.rebuild_profile()` does not set `tenant_id` on a new profile, so it falls to the `"local"` default. Seen by code reading, not run. The record route is not tenant-scoped.

### Still open — production gates

- PostgreSQL suite: 13 tests skip without Docker; migrations have not run against PostgreSQL.
- No broker fills, so calibration cells stay empty and the EV gate keeps mean confidence (`STRATEGY_TUNING_GUIDE.md` items 1 and 2).
- Strategy guide items 4 (size from the number of independent views) and 7 (1m time stop) are not started.


---

## P4.6 Documentation Truth Pass — 2026-12-13

**Commit:** `9ba94ce` baseline (P4.5). This pass changed documents only.

### Verified facts

- Migration head `20261213_000031_api_keys_notifications`, 32 revisions, one head.
- RLS manifest: 33 tenant tables.
- `app/main.py` 423 lines; `app/api/pages.py` 419; `app/services/bot_runtime.py` 390; `app/services/trading.py` 3226; `app/config/__init__.py` 479; `app/models/__init__.py` 68.
- `app/config.py` and `app/models.py` are deleted. `app/services/strategy_engine.py` (13 lines) and `app/services/pro_analysis.py` (12 lines) remain as re-export shims.
- P3 built locally; P4.1/P4.2/P4.4/P4.5 done; P4.3 deferred; P5 and managed Supabase staging open.
- Fresh ten-file test run: 105 passed. Doc-only change: no code test impact.

### What changed

- `ARCHITECTURE.md`: status block, 33-table manifest, migration head, router layout, P4 roadmap line.
- `SAAS_SECURITY.md`: status block, manifest count, API key login note.
- `MEMORY.md`: status block, migration head, dated status section.
- `AUDIT_MEMORY.md`: this section. Older dated sections stay as history; do not read their counts as current.
