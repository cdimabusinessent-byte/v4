> **Historical audit snapshot.** This document was written on the date in its title against commit `53cb741` of `cdimabusinessent-byte/v4` (migration head `20261202_000022`, about 183 tests passing). It is preserved as reference. The current codebase is at commit `486e903` on branch `production-readiness` (migration head `20261230_000075`, about 308 tests passing). Several items listed below as open defects have since been resolved in code. See the "Reconciliation with current code" section at the end of this file and `PRODUCTION_READINESS_PLAN.md`. Statements here describe the state at the audit date, not the current code. Do not treat them as the current state of the project.

# Beacon V4 — Independent Verification Audit (2026-12-10)

**Scope:** `cdimabusinessent-byte/v4` at `53cb741` (2026-12-10), migration head `20261202_000022`.
**Method:** read the plan/audit docs; installed `requirements.txt` + `requirements-test.txt`; ran the full pytest suite; ran Alembic upgrade and downgrade on a fresh SQLite file; read the code at every claimed defect site.

**Verdict:** P0 holds. P1 and P2 exit gates are still **NOT MET**. P3/P4/P5 are not started.
The project is **not production-ready**. Do not enable public signup or live trading.

The 2026-12-10 re-audit in `AUDIT_MEMORY.md` is partly out of date: several P1 defects it lists are now fixed in code, and it misses a real P2 tenant-data defect in execution costs. Details below.

---

## 1. What I ran (evidence)

| Check | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | **183 passed, 13 skipped** in 28.6 s. Exit 0. |
| Skips | 6 in `tests/test_postgres_rls.py`, 7 in `tests/test_worker_leases.py` (Docker/PG gated). |
| `alembic upgrade head` on fresh SQLite | Pass (migration head `20261202_000022`). |
| `alembic downgrade 20261202_000018` on SQLite | **FAIL** — `NotImplementedError: No support for ALTER of constraints in SQLite dialect` at migration 22. |
| PostgreSQL/RLS suite | Not run: needs Docker, not available here. CI config inspected instead. |

---

## 2. Doc drift — claims that are already fixed in code

These items are still listed as open in `PRODUCTION_READINESS_PLAN.md` / `AUDIT_MEMORY.md`, but the code or config is now correct.

| Doc claim | Actual state |
|---|---|
| `roles.sql` default privileges lack `FOR ROLE beacon_migrator` | `deploy/postgres/roles.sql` has `ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator ...` for tables and sequences. |
| `claim_next_job()` commits then `refresh()`es, losing the tenant GUC | `app/services/mt5_execution.py:272` uses `tenant_transaction()`, `flush()`, returns the job; sessions use `expire_on_commit=False`. No post-commit refresh. |
| Startup guard checks a non-existent `strategies` table | `app/services/rls.py` reads `app/services/rls_manifest.py`; the list has 26 real tables, no `strategies`. |
| `.env.production.example` sets `MT5_EXECUTION_MODE=direct` | It sets `queue` (line 42). |
| PG tests use `app.current_tenant_id` and removed model fields | No such strings remain in `tests/test_postgres_rls.py`. |
| CI only runs on `main`/`develop` | `ci.yml` runs on `main`, `master`, `production-readiness`, `develop`. |
| Suite is `181 passed, 10 skipped` | **183 passed, 13 skipped.** |
| `ARCHITECTURE.md` migration head `20261202_000018` | Head is `20261202_000022`. |

**Fix:** run the P4.6 documentation truth pass. Do not spend engineering time on the stale items above.

---

## 3. Confirmed open gaps

### P1 — PostgreSQL RLS is still unproven (blocker)

1. **CI runs as the `postgres` superuser.** `.github/workflows/ci.yml` sets `POSTGRES_USER: postgres` and `BEACON_TEST_POSTGRES_URL: postgresql://postgres:postgres@...` for all three PG jobs. A superuser bypasses RLS, so a green CI run proves nothing about tenant isolation.
2. **`beacon_app` / `beacon_migrator` are never provisioned in CI.** The comment in `ci.yml` describes the intended steps; no step runs `roles.sql`.
3. **The 13 PG tests are skipped everywhere I could run tests.** Local evidence for RLS and worker fencing is zero.
4. **Startup guard risk (unverified).** `assert_rls_ready()` requires all 26 manifest tables to have forced RLS plus a matching policy. The manifest is right, but no run has shown the migrated PostgreSQL schema satisfies it. A production start may fail closed on a table that has no policy.

**Fix:** in CI, run `psql -f deploy/postgres/roles.sql` as superuser, migrate as `beacon_migrator`, run `pytest -m postgres` with `BEACON_TEST_POSTGRES_URL` pointing at `beacon_app`. Add one test that asserts `current_user = beacon_app` and `rolsuper = false`. Run `assert_rls_ready()` against that database as a test.

### P2 — Migration 21 mis-tags legacy halt rows (blocker for upgrade)

`alembic/versions/20261202_000021_tenant_backfill_and_enforce.py` does this in order:

```sql
UPDATE risk_control_state SET tenant_id='platform' WHERE scope IN ('platform','global');
...
UPDATE risk_control_state SET scope='tenant:local:emergency_entry_halt' WHERE scope='global';
```

A legacy `scope='global'` row (the local tenant's halt) gets `tenant_id='platform'` and then a `tenant:local:...` key. The local tenant loses its halt; the platform tenant inherits it. The same pattern is repeated for `risk_control_events`.

**Fix:** classify first, then backfill. Select `global` rows as `local` (and rewrite the key in the same statement), and reserve `platform` for `scope='platform'` only. Add a migration test that seeds one `global` row and asserts `(tenant_id='local', scope='tenant:local:...')` after upgrade.

### P2 — SQLite downgrade is broken (reproduced)

Migration 22 `downgrade()` calls `op.drop_constraint("uq_execution_cost_profile_tenant_scope", ..., type_="unique")` outside `batch_alter_table`. SQLite cannot drop constraints, so `alembic downgrade 20261202_000018` fails.

**Fix:** wrap the drop, and the following `create_unique_constraint`, in `op.batch_alter_table("execution_cost_profiles")`. Add an upgrade→downgrade test to CI.

### P2 — Execution-cost tenant leak (new finding, not in the 2026-12-10 memo)

- `ExecutionCostService.record()` (`app/services/execution_costs.py`) takes no scope and never sets `tenant_id`.
- `rebuild_profile()` aggregates observations by `(provider, execution_symbol, session_label)` only — no `tenant_id` filter.
- Both models default `tenant_id` to `"local"` (`app/models/execution.py:66,84`).
- `POST /api/research/execution-cost-observations` calls `record()` with no scope.

Effect: every tenant's fills are written into tenant `local`, and the cost profile is computed across all tenants. Tenant A's slippage influences tenant B's backtest costs.

- `GET /api/research/execution-cost-profiles` calls `ExecutionCostService.list_profiles(db)` with no scope (`app/api/research.py:90`). The signature requires `scope`, so the route raises `TypeError` → HTTP 500.

**Fix:** add a mandatory `scope` to `record()`, `rebuild_profile()`, and the route; filter observations and profiles by `tenant_id`; drop the `"local"` default so a missing tenant fails loudly. Pass `principal.scope` from the route. Add a two-tenant test: tenant B's observations must not change tenant A's profile.

### P2 — Global strategy catalog shown to every tenant

`StrategyGovernanceService.list_strategies(db)` reads the global `strategy_registry` with no scope. It is called from `UiProjectionService.build()` (`app/services/ui_projections.py:174`) and from `GET /api/strategies/governance` (`app/api/strategies.py:39`) — both authenticated tenant routes. `StrategyScorecard` has no `tenant_id`. Separately, `ExecutionCostService.list_profiles(platform_scope)` returns every tenant's profiles instead of a cohort aggregate.

**Fix:** decide the model. Either scope the registry and scorecards by `tenant_id`, or expose a read-only global catalog that contains no tenant data and say so in `ARCHITECTURE.md`. For platform cost view, use a separate aggregate method with a minimum cohort size.

### P3 — SaaS lifecycle absent

- No `app/services/privacy.py`; `TenantPrivacyRequest` rows are recorded and never processed.
- `require_entitlement()` exists in `app/services/tenancy.py:113` with **zero call sites**. Quotas are not enforced.
- No password reset, invite/approval registration, MFA hooks, or audit search.

**Fix:** implement P3.1–P3.4 in the plan order, starting with the privacy processor and entitlement checks at the service boundary.

### P4 — Architecture debt unchanged

`app/config.py` (427 lines) and `app/models.py` (573) duplicates remain next to the packages. `app/services/trading.py` is 3,171 lines, `app/main.py` 841, `app/services/pro_analysis.py` 880. Targets are ≤300 for the facade and main.py.

**Fix:** delete the dead duplicates first (import-contract test + tag), then the analyzer split. Defer the `trading.py` facade.

### Hygiene — tracked secret

`old env.txt` is committed and contains a 46-character `TELEGRAM_BOT_TOKEN` (other secret fields are empty). `.env` itself is correctly untracked.

**Fix:** rotate the Telegram token, remove `old env.txt` from the repo, add it to `.gitignore`, and purge it from history if the repo is shared. Do not copy the value anywhere.

### Documented residual, still true

`run_auto_cycle()` opens new trades only for the reserved `local` tenant (`trading.py:1653`). Multi-tenant scheduled cycles depend on tenant commands. This matches the plan; keep it documented.

---

## 4. Recommended order

1. Rotate the Telegram token and untrack `old env.txt` (minutes, highest real-world risk).
2. Fix CI: provision the two roles, run PG tests as `beacon_app`, add the `current_user` assertion. This turns P1 from "unknown" into measured.
3. Fix migration 21 backfill and migration 22 downgrade; add an upgrade/downgrade test.
4. Fix the execution-cost tenant leak and the `TypeError` route.
5. Remove or scope the global strategy catalog in tenant responses.
6. Refresh the docs (test counts, migration head, items fixed above).
7. Then start P3, and P4 only after the P1 gate is green.

## 5. What I could not check

- PostgreSQL RLS behaviour, worker lease/fencing concurrency, and `assert_rls_ready()` against a real database — no Docker in this environment.
- Live app behaviour through the browser: I did not start the server or view the UI.
- Whether deployed Supabase/HF/Windows MT5 hosts match `CLOUD_DEPLOYMENT_PLAN.md`.
---

## Reconciliation with current code (2026-12-31)

The following claims in this audit are **now resolved** in code on `production-readiness`:

- Web sign-in HTTP 500: `app/api/auth.py` now uses `AuthRateLimiter.retry_after_seconds()`; sign-in works.
- `GET /api/research/execution-cost-profiles` HTTP 500: the route now passes `principal.scope` to `ExecutionCostService.list_profiles()`.
- Execution-cost tenant leak: `record()`, `rebuild_profile()` and `list_profiles()` take a scope and filter by `tenant_id` (default `"local"` only when no scope is given).
- Global strategy catalog in tenant responses: tenant views use `list_tenant_strategies()` with per-tenant attribution; `/api/strategies/governance` is platform-gated.
- Bento grid redesign: 15 workspace pages now use Bento anatomy (`bento.css`, `bento-viz.js`), including Members and Administration.
- PWA assets: `app/api/pwa.py` serves the manifest, service worker and offline page.
- Security headers: `app/services/bot_runtime.py` sets `X-Content-Type-Options: nosniff` and a Content-Security-Policy.
- Migration head is now `20261230_000075` (was `20261202_000022`); test count is about 308 passing (was 183).

Items that **may still be open** and should be re-checked against the current code before acting:

- PostgreSQL RLS CI running as a superuser and the two roles not provisioned in CI.
- Migration 21 legacy halt-row backfill classification.
- Migration 22 SQLite downgrade wrapped in `batch_alter_table`.
- Tracked secret `old env.txt` (rotate and untrack if still present).
- Architecture debt in `app/config.py`, `app/models.py`, `app/services/trading.py`.

Cross-reference: `PRODUCTION_READINESS_PLAN.md`, `docs/PRODUCT_IMPROVEMENT_ROADMAP.md`, `docs/BENTO_GRID_REDESIGN_PLAN.md`.
