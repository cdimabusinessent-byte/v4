# Beacon V4 — Production Readiness Remediation Plan

> **RECONCILED 2026-12-30 against `production-readiness` @ `a374e29` — baseline snapshot is obsolete; open gates still apply.** This plan was written against `master` @ `879b5e9`, migration `20261202_000018`, and a 328-test suite. Those baseline numbers are historical. Current verified facts: migration head `20261230_000075_annual_plans` (78 migrations); `app/main.py` is 635 lines with 24 routers; `app/services/trading.py` is 4171 lines; RLS manifest covers 58 tenant tables; P0, P1, and P2 passed on CI/local evidence (managed Supabase re-run pending); P3 is built (privacy, plans, entitlements, billing gateways, credit buckets/top-ups, referral codes and 100-credit bonuses, invites, API keys, MFA, SMTP email, tenant scorecards, paper ledger, AI companion with the forex course version 1, cross-pair Signals, Market Intelligence Engine); P4 is partly done (`trading.py` split deferred); **P5 release gates are open**. Live deployment config exists (Fly.io, Netlify, Supabase bootstrap, Windows worker) and the admin procedure is in [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md). Live trading and public signup stay off until P5 passes. See [`TODO_2026-12-15.md`](TODO_2026-12-15.md) for the reconciled work list.

**Status (historical snapshot):** Active — P0 exit gate **PASSED** (2026-12-09); P1 exit gate **PASSED** (2026-12-11); P2 exit gate **PASSED** (2026-12-11, CI/local evidence; managed Supabase re-run pending); no production release yet
**Created:** 2026-12-08
**Baseline:** `master` @ `879b5e9`, migration `20261202_000018`
**Evidence:** `AUDIT_REPORT_2026-12-06.md` plus the 2026-12-08/09 commits, the 2026-12-10 code/SQLite/TestClient/PostgreSQL probes, and the 2026-12-11 P1/P2 verification in `AUDIT_MEMORY.md` (CI runs `48765508488`, `48770689333`)
**Objective:** Reach a defensible production-ready state for multi-tenant SaaS without breaking existing local/desktop behavior or regressing the SQLite baseline. The current SQLite suite is `328 passed, 17 skipped, 6 warnings`; the 17 skips are PostgreSQL/RLS/worker/backup tests gated by `RUN_POSTGRES_TESTS=1`. CI runs those gates against PostgreSQL 16 as `beacon_app`.

**Cloud topology (revised 2026-12-13):** the delivery target for this plan is GitHub + Supabase (PostgreSQL) + a container host you control for the web/API tier + Netlify (front door/static), with a separate Windows execution host for MT5. Hugging Face Spaces is no longer part of the stack: [`PORTABILITY_PLAN.md`](PORTABILITY_PLAN.md) provides a `Dockerfile` and `compose.yaml`, so the web tier runs on any Linux container host with a real SLA. The platform-specific implementation, constraints, and runbooks are in [`CLOUD_DEPLOYMENT_PLAN.md`](CLOUD_DEPLOYMENT_PLAN.md). That plan maps onto P0–P5 and does not mark any gate complete.

**Current execution snapshot (2026-12-11):** P0 is **complete** (closure tag `production-p0-auth-2026-12-09`). P1 is **complete** (`06ad5fc` plus the CI/test repairs through `274457c`; tag `production-p1-rls-worker-fencing-2026-12-11`). P2 is **complete on CI/local evidence** at `ff607a4` (CI run `48770689333`): migrations 19–23 upgrade/downgrade and legacy backfill are tested on SQLite, the PostgreSQL fixture upgrades to migration head as `beacon_migrator`, tenant projections no longer expose the platform strategy registry, and execution-cost reads/writes are tenant-scoped with a cohort-gated anonymized platform aggregate. The full SQLite suite is `328 passed, 17 skipped, 6 warnings`; CI is green for SQLite, all three PostgreSQL jobs, and the fatal-lint gate. P2 was re-run locally against PostgreSQL 16 on 2026-12-13 (17 passed, including migrations as `beacon_migrator` and RLS checks as `beacon_app`). It has **not** yet been re-run against the managed Supabase project. P3 is built locally (see the P3 section). P4–P5 are not started. Managed Supabase/HF/Netlify provisioning remains the next deployment gate. See `AUDIT_MEMORY.md` → "2026-12-11 P2 Tenant Isolation Verification".

| P0 task | Current status | Remaining blocker |
|---|---|---|
| P0.1 | **Complete** | None for P0; production config failure matrix covered in `tests/test_config_validation.py`, template uses queue mode |
| P0.2 | **Complete** | Platform admin must be bootstrapped explicitly with `python -m app.platform_admin grant --email ...`; no seed automation by design |
| P0.3 | **Complete** | Production route returns 307/410; dev path uses the tenant-scoped UI projection |
| P0.4 | **Complete** | HTTP and service paths tenant-scoped; queued jobs stamp the tenant; platform auto-cycle manages positions per tenant |
| P0.5 | **Complete** | Tenant emergency stop and runtime halt both gate entries; legacy global-row fallback preserved |
| P0.6 | **Complete** | Journal/ML/operations/analysis/positions hardened; platform routes require platform access |
| P0.7 | **Complete** | 28 collected tests (23 test functions) across the four new suites; full suite `176 passed, 10 skipped` |

**Residual P0-adjacent gaps (not exit-gate blockers):** `run_auto_cycle` still opens new trades only for the reserved `local` tenant; per-tenant scheduled cycles are command-driven. P1 (PostgreSQL RLS, non-bypass roles, worker lease/fencing) and P2 (tenant projections, cost scoping, migration up/down/backfill) are now passed on CI/local evidence. Platform admin routes stay closed until an operator runs the bootstrap CLI.

**P3/P4 work may start; managed cloud provisioning is next.** P2 is accepted on CI/local evidence; re-run its migrations and RLS gates against Supabase before production. Do not treat the managed environment as verified until that re-run is attached.

---

## 0. Non-negotiable guardrails

These rules apply to every task in this plan.

1. **No live trading and no public signup** until the release gates in section 8 pass.
2. **Additive-first.** Add the new path, migrate callers, verify, then remove the old path. Never delete a legacy module, route, or column in the same release that introduces its replacement.
3. **Compatibility switches, fail closed in production.**
   - `SAAS_AUTH_REQUIRED` — existing master switch (default `true`). In production it is the enforcement switch; in development the legacy compatibility path below may still be used.
   - `LEGACY_CONTROL_API_ENABLED` — new boolean. Default `true` in development/CI, forced `false` in production.
   - `SAAS_PLATFORM_ADMIN_ENABLED` — new boolean. Default `false`; platform-wide routes stay closed until an explicit platform-admin role exists.
4. **Every change ships with negative tests.** A passing happy-path test is not acceptance evidence for an authorization or isolation change.
5. **No unscoped private-data query may remain reachable from HTTP.** SQLite tests must assert predicates even though SQLite has no RLS.
6. **Migrations use expand → backfill → verify → enforce → contract.** Downgrades must be tested. SQLite paths use `batch_alter_table`.
7. **One workstream at a time.** P0 before P1, P1 before P2. Architecture cleanup (P4) may run in parallel only after P0 is merged and green.
8. **Tag every milestone** (`production-p0-auth-2026-12-XX`, etc.) and record the tag in `AUDIT_MEMORY.md`.
9. **Documentation truth.** Update line counts, migration head, test counts, and completion status in the same PR that changes them. No “100%” claim while tests are skipped.

---

## 1. Current architecture snapshot

> **Status note (2026-12-11):** this table is the plan-creation baseline. P0 closed the authorization boundary and tenant-scoped the execution/position paths. P1 is now **passed**: the PostgreSQL suite runs as `beacon_app`, the startup guard matches the 26-table manifest, and claim/heartbeat/complete paths are fenced in tenant transactions. P2 is now **passed on CI/local evidence**: tenant projections omit the platform strategy registry, execution costs are tenant-scoped with cohort-gated aggregates, and migrations 19–23 pass the SQLite up/down/backfill tests. The remaining rows are tracked in P3–P5.

| Layer | Current implementation | Production gap |
|---|---|---|
| Web app | `app/main.py` (839 lines) creates the app, mounts 12 routers, and keeps legacy inline routes | Inline legacy routes use IP/optional control-key auth, not the session principal |
| New UI | 8 Jinja workspaces under `app/api/dashboard.py`, session-authenticated via `require_current_principal` | Tenant-safe projections (P2 passed); PWA remains gated by P5 |
| Auth | `CurrentPrincipal` → `TenantScope`; scrypt passwords; HttpOnly cookie; CSRF HMAC | Legacy `enforce_operator_access`/`enforce_write_access` only check IP + optional shared key |
| Tenancy | 26 tenant tables across migrations 17/20/22; forced RLS using `app.tenant_id`; `beacon_migrator` DDL / `beacon_app` DML; guard + CI verified (P1) | Managed Supabase roles/project not provisioned yet |
| Execution | Web queues `Mt5ExecutionJob`; one `app.mt5_worker` process per tenant/profile; fenced claim/heartbeat/complete in tenant transactions (P1) | Position-management bookkeeping still commits internally, so a post-fill failure can partially commit; managed Windows worker host not provisioned |
| Persistence | SQLite for dev; PostgreSQL required in production | PG suite is green as `beacon_app` in CI; the production Supabase project/roles are not provisioned yet |
| UI projections | Typed Pydantic contracts with `schema_version: "1.0"`; tenant and platform projections separated (P2) | Platform-admin projection surface is intentionally minimal until P3/P5 |
| Config/models | Packages exist, but dead `app/config.py` and `app/models.py` duplicates remain | Duplicate field definitions and duplicate placeholder classes create drift risk |

### Critical findings this plan must close

> These are the baseline findings at plan creation. The post-commit status snapshot at the top of this document is authoritative for what remains.

- **Closed in P0 (2026-12-09):** Anonymous localhost requests can no longer read private routes or write the global emergency stop, pro-analysis setting, or deployment evidence; legacy writes fail closed when the flag is off.
- **Closed in P0 (2026-12-09):** `/api/positions/manage` is session- and tenant-scoped, service/queue execution paths stamp and filter by tenant, and `close_symbol` cannot close another tenant's rows.
- PostgreSQL RLS is vacuous in CI (superuser) and broken for the worker lease/claim lifecycle (transaction-local GUC resets after commit).
- Tenant summaries expose platform-wide deployment/secret/restore evidence.
- Risk ledger, execution costs, research uniqueness, and operations records are not fully tenant-qualified.
- Phase 2 “completion” overstates `main.py`/`trading.py` reduction and leaves dead duplicate modules.
- The official PostgreSQL suite cannot currently validate any of this.

---

## 2. Target end state

1. **Every private HTTP route** resolves to either:
   - `CurrentPrincipal` (tenant user), or
   - an explicit `PlatformPrincipal` (platform operator).
   There is no third “localhost IP” path in production.
2. **Every private service method** takes a mandatory `TenantScope`; platform-wide methods take an explicit `PlatformScope` token with an actor and reason. `PlatformScope` maps to the reserved `platform` tenant for platform-only records; cross-tenant aggregation is a separate audited operation, never ambient access.
3. **RLS is real defense-in-depth:** the application connects as a `NOBYPASSRLS` role, every transaction sets `app.tenant_id`, and the worker uses a tenant-bound session with `expire_on_commit=False`.
4. **Execution is fenced:** a job can only be claimed by the worker holding the current lease and fencing token; heartbeat/release are tenant-aware and idempotent.
5. **Tenant projections are clean:** no tenant response contains another tenant’s or platform-wide evidence, costs, risk decisions, alerts, or positions.
6. **SaaS lifecycle is complete:** privacy export/delete processing, entitlement enforcement, session/device controls, and audit search are operational.
7. **Architecture debt is reduced without behavior change:** one config/model source of truth, `trading.py` facade ≤ 300 lines, `main.py` < 300 lines, each timeframe analyzer in its own module.
8. **Verification is honest:** SQLite suite green, PostgreSQL non-superuser RLS suite green, worker-fencing suite green, migration up/down green, two-context browser smoke green.

---

## 3. Auth and route target matrix

This matrix is the contract for P0 and the route-security regression test.

> **Current protection below is the pre-P0 baseline.** P0 closed the authorization boundary on 2026-12-09 and P1 passed on 2026-12-11; the remaining gaps are P2 and are tracked at the top. The target column is the contract.

| Route group | Current protection | Target production protection |
|---|---|---|
| `/health`, `/login`, `/static/*` | Public | Public |
| `/api/auth/login`, `/api/auth/register`, `/api/mobile/auth/*` | Public/rate-limited, registration flag | Public, registration disabled unless explicitly enabled |
| `/`, `/ui/*`, `/api/ui/*`, `/api/me/*` | Session | Session |
| `/api/mt5/profiles*` | Session | Session + tenant scope |
| `/api/tenant/runtime`, `/api/tenant/commands` | Session (+CSRF for writes) | Session + CSRF + tenant scope |
| `/api/positions/manage` | Session + CSRF | Session + CSRF + tenant-scoped ticket query + scoped service call |
| `/api/analysis/pro`, `/api/ml/predict` | Legacy IP/key or none | Session + tenant profile symbol scope |
| `/api/status` | Legacy IP/key | Platform operator only, or a new tenant-scoped `/api/ui/summary` |
| `/legacy-dashboard` | Legacy IP/key | Platform operator only in dev; redirect/410 in production |
| `/metrics` | Legacy IP/key | Platform operator only, or internal network binding |
| `/api/journal/executions`, `/api/reconciliation/status` | Legacy IP/key | Tenant session for own data; platform operator for all |
| `/api/operations/*` | Legacy IP/key | Platform operator for platform operations; tenant session for tenant events/alerts |
| `/api/risk/emergency-stop` | Legacy IP/key | Tenant session + CSRF for tenant stop; platform operator for platform stop |
| `/api/strategies/governance` | Legacy IP/key | Tenant read; platform operator for writes/lifecycle |
| `/api/settings/*`, `/api/ml/train`, deployment evidence, secret rotations | Legacy IP/key | Platform operator only |
| Dev/CI legacy control-key routes | IP + optional `X-Control-Key` | Same behavior only when `LEGACY_CONTROL_API_ENABLED=true`; otherwise 401 |

**Implementation pattern:** introduce `require_platform_access` and `require_platform_write` dependencies that:
- resolve the session principal first;
- require a platform-admin role;
- fall back to the existing IP/control-key check only when `LEGACY_CONTROL_API_ENABLED` is true;
- raise 401/403 otherwise.

Keep `enforce_write_access`/`enforce_operator_access` as thin wrappers so existing dev tests do not break.

**Route-security test:** enumerate `app.routes`; assert every `/api/*` route either appears in an explicit `PUBLIC_ROUTE_PATHS` allowlist or its dependency tree contains a session/platform dependency. This prevents future route additions from silently bypassing auth.

---

## 4. Workstreams

### P0 — Close the authorization boundary (priority: blocker)

**Goal:** no anonymous private access, no cross-tenant position mutation, tenant-scoped emergency halt. Target: 2–3 focused days.

> **Execution note (2026-12-09):** P0 is complete and the exit gate is green. The task descriptions below are the delivered contract; keep them for regression context. P1 starts from the PostgreSQL RLS workstream.

#### P0.1 Add security switches and startup validation
- Reuse the existing `saas_auth_required` switch; add `legacy_control_api_enabled` and `saas_platform_admin_enabled` to the `Settings` class (single definition; see P4.2).
- In `validate_saas_configuration()`:
  - production requires `saas_auth_required=true` (already enforced);
  - production requires `legacy_control_api_enabled=false`;
  - production rejects an empty `saas_csrf_signing_key`;
  - production rejects `MT5_EXECUTION_MODE=direct` (already present; fix `.env.production.example` in P3.5).
- Add tests for each failure mode.

**Files:** `app/config/__init__.py`, `.env.production.example`, `tests/test_config.py` (new).

#### P0.2 Add platform-access dependencies
- Add `require_platform_access` (read) and `require_platform_write` (mutating) to `app/api/dependencies.py`.
- Resolve the session principal. Tenant routes accept `OWNER`/`ADMIN`; platform-wide routes require `PLATFORM_ADMIN` **and** `saas_platform_admin_enabled`. An `OWNER` role alone must never unlock platform-wide data.
- When `legacy_control_api_enabled=true`, preserve the current IP/control-key behavior for dev and CI.
- When disabled, ignore `X-Control-Key` entirely and return 401 without a session.
- Bootstrap the first `PLATFORM_ADMIN` through an explicit CLI/seed step, never through public registration. Until one exists, platform routes stay closed; this is intentional fail-closed behavior.
- Add `require_tenant_session` as an explicit alias for readability.

**Compatibility:** existing tests that use `X-Control-Key` continue to pass because the test environment keeps the legacy flag enabled.

#### P0.3 Protect `/legacy-dashboard`
- Replace `Depends(enforce_operator_access)` with `Depends(require_platform_access)`.
- In production (`saas_auth_required=true` and `legacy_control_api_enabled=false`), return `307` to `/` for a valid session or `410` with a deprecation message; never render tenant `"local"` data.
- In development, keep rendering but derive the tenant from the principal (`principal.tenant_id`). Only when the legacy flag is explicitly enabled and no principal exists may it fall back to `local`, with a deprecation warning; never do that in production.
- Add a deprecation log line and `Sunset` header.

**Files:** `app/main.py`, `app/templates/dashboard.html`, `tests/test_app.py`.

#### P0.4 Fix `/api/positions/manage` IDOR
- Add `principal: CurrentPrincipal = Depends(require_csrf)` to the route.
- Filter both queries by `tenant_id == principal.tenant_id`:
  - `PositionManagementState.tenant_id`
  - `Trade.tenant_id`
- Change `TradingService.manage_open_positions` to accept a mandatory `scope: TenantScope` and use tenant-scoped state/trade queries.
- For the transition, keep a `manage_open_positions_platform(platform_scope)` method used only by tests/diagnostic CLIs; the HTTP route and workers must never call the global variant.
- Return generic `404`/`409` without revealing whether a foreign ticket exists.

**Files:** `app/api/positions.py`, `app/services/trading.py`, `app/domain/trading/*` as applicable, `tests/test_saas_tenancy.py`.

#### P0.5 Tenant-scoped emergency stop and execution halt
- Change `EmergencyStopService` to operate on `(tenant_id, scope)`:
  - `get_state(db, scope)`
  - `set_state(db, scope, ...)`
  - `entry_block_reason(db, action, scope)`
  - `list_events(db, scope, limit)`
- **P0 is schema-free:** keep the existing `risk_control_state.scope` PK and use a tenant-qualified key such as `tenant:{tenant_id}:emergency_entry_halt` (and the same key on `RiskControlEvent`). This isolates tenants without a migration. P2 keeps the same key convention; no primary-key swap is required.
- Keep a read-only fallback to the legacy global row for tenant `local` during transition; platform operators use an explicit platform key.
- Route `GET/POST /api/risk/emergency-stop` uses `principal.scope`; platform operator may pass the explicit platform scope.
- `Mt5ExecutionService.process_next_job` checks the tenant scope before claim and again immediately before submission.
- `TenantRuntimeService.process_next` blocks **all** execution paths when tenant `emergency_halt_enabled` is true, not only `RUN_CYCLE`.

**Acceptance:** tenant A’s halt does not block tenant B; tenant B cannot release tenant A’s halt; an anonymous request gets 401; a queued job for a halted tenant fails closed.

#### P0.6 Legacy route hardening
Move these routes to platform access or tenant access per the matrix:
- `/api/status`, `/metrics`, `/api/reconciliation/status`, `/api/journal/executions`
- `/api/ml/status`, `/api/ml/train`, `/api/ml/predict`
- `/api/analysis/pro`, `/api/analysis/pro/execute`
- `/api/operations/*`, `/api/settings/*`, `/api/strategies/governance` writes
- Duplicate inline `/api/risk/emergency-stop` route in `main.py` (keep one implementation)

Prefer extracting them into `app/api/legacy.py` or the existing domain routers; do not leave duplicate route definitions. For `/api/analysis/pro` and `/api/ml/*`, resolve symbols/settings from the active tenant profile rather than global process settings; if that is not ready, make the route platform-admin-only until it is.

#### P0.7 P0 tests
- `tests/test_route_security_matrix.py` — every private route has session/platform auth or is explicitly public.
- `tests/test_tenant_isolation_api.py` — two principals; list/get/create/delete permutations; foreign IDs return 404.
- `tests/test_positions_isolation.py` — exact-ticket cross-tenant attempt denied.
- `tests/test_emergency_scope.py` — tenant isolation and queued-job fail-closed.
- `tests/test_legacy_auth_mode.py` — dev legacy flag works; production flag denies.

**P0 exit gate:** all anonymous probes return 401/403; cross-tenant ticket probe returns 404/409 and performs no action; full existing suite still green.

**Current result (2026-12-09): PASSED.** The full SQLite suite is `176 passed, 10 skipped`. Anonymous production-posture probes return 401/410, tenant owners receive 403 on platform routes, legacy writes require the flag plus the allowed IP and control key, foreign tickets return 404/409 with no state change, tenant runtime halts block only their own tenant, and the authenticated `/legacy-dashboard` redirects with 307. The 28 collected P0 tests (23 test functions) in `tests/test_route_security_matrix.py`, `tests/test_p0_isolation.py`, `tests/test_platform_admin.py`, and `tests/test_config_validation.py` are real assertions; the four PostgreSQL/worker skip groups remain for P1.

---

### P1 — Make PostgreSQL RLS real (priority: blocker)

> **Status (2026-12-11): PASSED.** P1.1–P1.6 are verified. `06ad5fc` adds the canonical `app/services/rls_manifest.py` (26 tenant tables), makes the startup guard validate `ENABLE`/`FORCE` RLS plus an applicable policy, reapplies `app.tenant_id` on every new transaction, and moves claim/release/heartbeat/complete into fenced tenant transactions. The PG fixture now provisions `beacon_migrator`/`beacon_app`, migrates as the migrator, and runs assertions as `NOBYPASSRLS`; CI run `48765508488` is green for all three PG jobs. Historical context: the 2026-12-10 re-audit found the original `7214b03` foundation red; see `AUDIT_MEMORY.md` → "2026-12-10 P1/P2 Verification Re-Audit".

**Goal:** the production database enforces tenant isolation even if an application predicate is missed. Target: 3–5 days.

#### P1.1 Provision a non-bypass application role
- Add `deploy/postgres/roles.sql`:
  - `CREATE ROLE beacon_app LOGIN PASSWORD :'app_password' NOBYPASSRLS;`
  - `GRANT CONNECT ON DATABASE beacon TO beacon_app;`
  - `GRANT USAGE ON SCHEMA public TO beacon_app;`
  - `GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beacon_app;`
  - `GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beacon_app;`
  - `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beacon_app;`
- Do **not** grant `SUPERUSER`, `BYPASSRLS`, table ownership, or DDL.
- Run migrations as a separate `beacon_migrator`/owner role.
- Document the two-role model in `SAAS_SECURITY.md` and `.env.production.example`.

#### P1.2 Startup RLS guard
- Add `app/services/rls.py` with `assert_rls_ready(db, settings)`:
  - query `pg_roles` for `rolsuper`/`rolbypassrls`;
  - in production, raise if the current role is superuser or bypasses RLS;
  - verify `pg_policies` has policies for every table in the private-table list and that `pg_class.relrowsecurity`/`relforcerowsecurity` are true;
  - log role name and policy count (never passwords).
- Call it from `lifespan` after migrations and before serving traffic.
- Add a unit test with a fake result and a PG integration test.

#### P1.3 Tenant-bound worker sessions
- Add `get_worker_session()` / `WorkerSessionLocal` with `expire_on_commit=False`.
- Add a `tenant_transaction(db, tenant_id)` context manager that:
  - calls `set_database_tenant(db, tenant_id)`;
  - yields;
  - commits on success and rolls back on error.
- Replace `db.refresh()` after `commit()` in worker paths with:
  - `db.flush()` while the transaction is open, then capture the needed scalar values; or
  - re-`set_database_tenant` before any post-commit read; or
  - `expire_on_commit=False` plus a DTO return.
- Never return a live ORM object whose attributes will lazily refresh outside the tenant transaction.

#### P1.4 Fix lease acquire/heartbeat/release
- `acquire`: set tenant context, validate profile/quota, create or update lease, `flush`, capture `fencing_token`/timestamps, commit. No post-commit refresh without re-setting the GUC.
- `heartbeat`: call `set_database_tenant` **before** the SELECT; update; commit; return a DTO or refreshed-with-GUC row.
- `release`: call `set_database_tenant`; return `False` when no matching lease exists (idempotent), `True` when deleted; never silently leave a live lease behind.
- Add tests that run these against a non-superuser RLS role with no ambient tenant context.

**Files:** `app/services/mt5_workers.py`, `app/database.py`, `tests/test_worker_leases.py`.

#### P1.5 Fenced job claims
- Migration 19 adds to `mt5_execution_jobs`:
  - `claimed_by_worker_id` (string, nullable, indexed)
  - `lease_fencing_token` (integer, nullable)
- `claim_next_job(db, scope, profile_id, *, worker_id, fencing_token)`:
  - set tenant context;
  - verify a non-expired `Mt5WorkerLease` matches `(tenant_id, profile_id, worker_id, fencing_token)`;
  - select one `QUEUED` job with `FOR UPDATE SKIP LOCKED` on PostgreSQL (plain select on SQLite);
  - mark `CLAIMED`, stamp worker/fencing fields, commit;
  - return `None` if no valid lease or no job.
- `_heartbeat_claim` validates the lease too; if the lease was lost, fail the job instead of submitting.
- Update `app/mt5_worker.py` to pass the lease identity into every claim.
- Add a concurrency test: two workers race; only the current lease holder can claim; a stale fencing token claims nothing.

#### P1.6 Repair the PostgreSQL test suite and CI
- Rewrite `tests/test_postgres_rls.py` and `tests/test_worker_leases.py` against current models:
  - remove `Tenant(slug=..., owner_id=...)`, `Mt5Profile(primary_symbol=..., symbols=...)`, `TenantAuditEvent(actor=...)`;
  - use `SET LOCAL app.tenant_id = :tenant_id` (not `app.current_tenant_id`);
  - connect as `beacon_app`, not `postgres`;
  - add negative tests: no GUC → 0 rows; wrong GUC → 0 rows; superuser → startup guard fails.
- CI:
  - create `beacon_migrator` and `beacon_app` roles;
  - run Alembic as migrator;
  - run `pytest -m postgres` as `beacon_app`;
  - keep the SQLite job separate.
- Remove the misleading “tests require Docker” skip narrative; the suite must run in CI.

**P1 exit gate:** PG suite passes as `beacon_app`; worker lease/claim tests pass; no `InvalidRequestError: Could not refresh instance`; no silent lease retention; CI cannot run RLS as superuser.

**Current result (2026-12-11): PASSED.** Local `RUN_POSTGRES_TESTS=1 pytest` is `196 passed`; the CI jobs at `274457c` (run `48765508488`) are green for SQLite, worker leases, RLS, and the full PostgreSQL suite. The 26-table manifest matches `pg_policies`; the startup guard accepts `beacon_app` and rejects a superuser; claims validate the live lease/fencing token; stale claims are requeued only after the owning lease is gone/superseded/expired; and no worker path refreshes after commit. The full Ruff baseline is advisory until P4 (564 pre-existing findings at the P3 commit); fatal `E9/F63/F7/F82` checks are blocking and pass.

---

### P2 — Close tenant data gaps (priority: high)

> **Status (2026-12-11): PASSED on CI/local evidence.** Commit `ff607a4` repairs the P2 gaps found against `b8180c4`: migrations 19/20/22 downgrade under SQLite (index/constraint handling), migration 21 maps legacy `scope='global'` halt rows to `tenant_id='local'` and only `scope='platform'` to `platform`, and migration 23 repairs databases that ran the old revision. Tenant projections no longer include the global strategy registry, execution-cost paths are tenant-scoped, and platform cost reporting is a cohort-gated, tenant-identifier-free aggregate. CI run `48770689333` is green for SQLite, all PostgreSQL jobs, and fatal lint. Not yet re-run against managed Supabase. See `AUDIT_MEMORY.md` → "2026-12-11 P2 Tenant Isolation Verification".

**Goal:** every private read/write is tenant-qualified in the service layer, not only at the route. Target: 3–5 days.

#### P2.1 Migrations 20/21: tenant evidence, ledger, and constraints
Migration 20 (P2 expand; migration 19 already added worker fencing in P1):
- add `tenant_id` (nullable in migration 20; backfilled and made non-null in 21) and index to `deployment_evidence`, `restore_drill_records`, `secret_rotation_records`; insert a reserved `platform` tenant row with no memberships, and grant RLS access by exact `tenant_id` equality. Platform-only evidence is never returned to a tenant;
- keep existing primary keys and use tenant-qualified keys: `tenant:{tenant_id}:emergency_entry_halt` for risk controls and `{tenant_id}:{account_scope}` for the risk ledger. Add indexes on `(tenant_id, scope)` / `(tenant_id, account_scope)`; no PK swap;
- add unique constraint `(tenant_id, strategy_id, artifact_hash)` on `research_experiments`;
- add RLS policies for the three evidence tables and any table added to the private list;
- reserve the `platform` tenant ID in registration and profile creation so a real user can never claim it.

Migration 21 (backfill/verify/enforce):
- backfill `tenant_id='local'` for existing local rows and `tenant_id='platform'` for platform evidence; rewrite legacy `scope`/`account_scope` values to the tenant-qualified form; verify the reserved tenant row has no memberships/entitlements;
- verify no orphan rows and validate the new unique constraints;
- drop the old global research unique constraint only in the later contract revision, after the new path has served a release;
- provide downgrade paths.

**Rule:** there is no primary-key swap in this plan. Tenant-qualified keys avoid cross-tenant collisions while preserving the existing PK shape and ORM behavior.

#### P2.2 Scope operations and evidence
- `OperationsService` methods take an explicit `scope: TenantScope | PlatformScope`:
  - `record_event`, `list_events`, `resolve_event`;
  - `route_alert`, `list_alerts`;
  - `record_deployment_evidence`, restore-drill, and secret-rotation methods.
- Stamp `tenant_id` on writes; tenant queries filter exactly; platform queries require `PlatformScope` and resolve to the reserved `platform` tenant.
- Deployment-stage sequencing is scoped per tenant; platform evidence uses the reserved `platform` tenant and is never included in a tenant summary. Do not add an ambient “platform admin sees all” RLS bypass; if cross-tenant aggregation is required, implement it as an audited query over per-tenant scopes.
- `UiProjectionService.build(scope)` removes `deployment_evidence`, `restore_drills`, `secret_rotations`, global strategies, global emergency state, and all cost profiles from tenant output. Add a separate `build_platform(platform_scope)`.
- `/api/operations/*` routes use `require_platform_access` for platform records; tenant event/alerts routes use the principal scope.

#### P2.3 Scope risk and execution
- `RiskLedgerService._consecutive_losses(db, tenant_id)` filters `Trade.tenant_id`; `evaluate_entry` passes the scope.
- `AccountRiskLedger` lookups use `(tenant_id, account_scope)` with tenant-qualified `account_scope` values; existing local rows are rewritten in migration 21.
- `EmergencyStopService` per P0.5; queued execution checks tenant state.
- `RiskDecisionRecord` queries already filter tenant; audit all call sites.

#### P2.4 Scope positions, costs, and research
- `PositionManagementService.register_entry/activate/close_symbol` require `TenantScope` and filter `PositionManagementState.tenant_id`/`Trade.tenant_id`.
- `ExecutionCostService.list_profiles(db, scope)` returns tenant-owned profiles only; platform/anonymized aggregates use a separate method with a minimum cohort threshold.
- `ResearchValidationService` and `ResearchExperiment` lookups filter `tenant_id`; the unique constraint includes `tenant_id`.
- `DashboardService.institutional_context` accepts `scope` and passes it to every service.

#### P2.5 P2 tests
- Two-tenant matrix over: profiles, runtime, commands, positions, trades, journals, risk decisions, research experiments, cost profiles, operations events/alerts, evidence, projections, CSV exports.
- Assert tenant B never appears in tenant A’s JSON/HTML/CSV; platform evidence is invisible to tenants.
- Assert platform routes return only platform-scoped records with an explicit `PlatformScope`; they do not become an ambient all-tenant bypass.
- Add a static grep/AST test that private service call sites pass a scope (best-effort guard).

**P2 exit gate:** no unscoped `select()` of a private tenant table reachable from HTTP; tenant projections contain no platform-wide records.

**Current result (2026-12-11): PASSED on CI/local evidence.** Migrations 19–23 upgrade and downgrade on SQLite (including legacy backfill and the repair revision), and CI applies them to PostgreSQL 16 as `beacon_migrator`. `UiProjectionService.build()` returns no strategy registry; `build_platform()` retains it; `/api/strategies/governance` is platform-only. Execution-cost record/rebuild/resolve/list are tenant-scoped, and `platform_aggregates()` requires a minimum cohort and returns no tenant IDs. The remaining P2.5 gap is breadth: the two-tenant matrix is incremental rather than exhaustive per resource/export.

---

### P3 — Complete the SaaS lifecycle (priority: high)

> **Status (2026-12-13): built locally.** `app/services/privacy.py` processes
> privacy requests (`PENDING → PROCESSING → COMPLETED/FAILED`): export writes a
> tenant-scoped JSON archive (no passwords, ciphertext or tokens) with a hash
> and expiry; delete removes tenant data and sessions, anonymises users, and
> empties audit detail. `require_profile_slot`/`require_worker_slot`/
> `require_live_execution` enforce `TenantEntitlement` limits: profile and
> worker quotas at creation, live execution at submission. Password reset
> uses single-use tokens in the new `password_reset_tokens` table; confirming
> a reset revokes every session. `SAAS_REGISTRATION_INVITE_REQUIRED` gates
> sign-up behind one-use `registration_invites` codes. `/api/me/audit` filters
> by action, resource type and result, with paging and a detail-free export.
> Production startup now also refuses the development CSRF fallback key.
> `tests/test_p3_lifecycle.py` (8 tests) covers all of it. Managed Supabase /
> HF / Netlify evidence is still pending; MFA and email delivery remain
> deployment integrations, not faked features.

**Goal:** the product can operate multi-tenant accounts safely, not just isolate them. Target: ~1 week.

#### P3.1 Privacy export/delete processor
- Add `app/services/privacy.py` with request state transitions `PENDING → PROCESSING → COMPLETED/FAILED`.
- Export: produce a tenant-scoped JSON archive (profiles without secrets, trades, positions, risk decisions, audit events); store hash and expiry; never include passwords/ciphertext/session tokens.
- Delete: soft-delete/anonymize tenant data with retention rules; revoke sessions; preserve audit events required by law; require explicit confirmation and a cooling-off period.
- Add a CLI/worker entry point and audit events for every transition.
- Tests: export contains only own tenant; deletion cannot target another tenant; repeat requests are idempotent.

#### P3.2 Entitlement enforcement
- Enforce `max_profiles`, `max_active_workers`, strategy/research quotas, and API rate limits at the service boundary.
- Add `require_entitlement(db, scope, capability)` checks for live execution and worker counts.
- Return 402/403 with a stable error code; never leak another tenant’s usage.

#### P3.3 Session, device, and audit completeness
- Verify login rotates session tokens and revokes prior sessions as configured.
- Add session/device list + revoke-all UI wiring; ensure `revoke-others` cannot target another user.
- Add tenant audit search/filter/export with pagination and redaction.
- Add rate limits for login/register/password reset; add password reset with single-use tokens.
- Keep MFA and email delivery as explicit deployment integrations; do not fake them.

#### P3.4 Registration and platform admin
- Keep `SAAS_REGISTRATION_ENABLED=false` by default.
- Add invite-code or admin-approval mode before enabling public signup; add abuse controls and email verification hooks.
- Add a `PLATFORM_ADMIN` role or membership flag with break-glass audit; platform routes require it.
- Document the bootstrap CLI/seed procedure and require a second approver for granting platform admin.
- Never grant platform access from an IP allowlist in production.

#### P3.5 Production configuration and secrets
- Fix `.env.production.example`: `MT5_EXECUTION_MODE=queue` (the current `direct` value fails startup validation).
- Document `beacon_migrator` vs `beacon_app`, `SAAS_AUTH_REQUIRED=true`, `LEGACY_CONTROL_API_ENABLED=false`, `SAAS_COOKIE_SECURE=true`, random CSRF key.
- Add a secrets-rotation runbook for the Fernet key and MT5 credentials; rotate the current `.env` credentials before any shared deployment.
- Add a startup check that refuses production with the development CSRF fallback key.

#### P3.6 P3 tests
- Privacy export/delete integration tests.
- Entitlement/quota tests.
- Session rotation/revocation tests.
- Registration-disabled and invite-mode tests.
- Production config matrix tests.

---

### P4 — Architecture cleanup without behavior change (priority: medium, after P0)

**Goal:** remove the debt that makes the security work fragile, without a big-bang rewrite.

#### P4.1 Remove dead duplicate modules
- Delete `app/config.py` and `app/models.py` **only after**:
  - `rg` confirms no import path depends on the module file;
  - `import app.config` / `import app.models` resolve to the packages;
  - the full suite passes on a branch;
  - a tag preserves the pre-deletion state.
- Add `tests/test_import_contract.py` asserting the resolved paths end in `app/config/__init__.py` and `app/models/__init__.py`.
- Do not delete `app/services/strategy_engine.py` yet: `app/domain/strategy/engine.py`, `composition.py`, and tests still import `StrategySignal`/`StrategyDecision` from it. First move those symbols to `app/domain/strategy/base.py` (or `types.py`), update imports, then deprecate the old module.

#### P4.2 Make config a single source of truth
- Remove the four duplicate `saas_registration_enabled`/`saas_cookie_secure` field blocks.
- Remove duplicate placeholder classes (`SaaSSettings`, `RiskSettings`, `MLSettings`, `ProAnalysisSettings`, `TelegramSettings` are defined twice).
- Keep the flat `Settings` API and environment variable names; add computed properties only where needed.
- Add `tests/test_config_contract.py`: no duplicate field names, required production validations, and settings snapshot equality for a fixed env.

#### P4.3 Decompose `trading.py` behind a facade
- Current: 3,030 lines. Target: ≤300-line facade.
- Sequence:
  1. Add golden/snapshot tests for `build_snapshot`, execution, risk, reconciliation, symbols, and backtesting responses.
  2. Move one domain at a time into `app/domain/trading/`; keep the old method as a one-line delegate.
  3. Switch callers/tests to the domain service.
  4. Delete the old implementation only after a full release cycle with no references.
- Do not change public method names or return shapes during the move.
- Track line counts in the PR description; update `AUDIT_MEMORY.md`.

- **Step 1 done 2026-12-13:** `tests/test_trading_golden.py` (14 tests) pins current values for snapshot, execution (buy/sell/lot volume), risk (spread block), reconciliation, symbols, and backtesting (single + portfolio). Tests call the public `TradingService` API only, so the same goldens must hold after steps 2–3 move code. `app/services/trading.py` is 4171 lines today (was 3226 at this step); several methods already delegate to `app/domain/trading/` services, but the real logic still sits in the big file. Steps 2–4 (move one domain at a time, switch callers, delete after a release cycle) are not started.

#### P4.4 Finish pro-analysis decomposition
- `app/domain/analysis/timeframes/base.py` already contains `TimeframeAnalyzerFactory` plus `TimeframeAnalyzer1m/5m/15m/1h/4h/1d`. Move each class into `analyzer_1m.py` … `analyzer_1d.py`; keep re-exports in `base.py`/`__init__.py`.
- Point `composition.py` at the new modules; keep `app/services/pro_analysis.py` as a compatibility re-export until tests and `main.py` migrate.
- Then remove the duplicate 880-line implementation.
- Add a test that each module exposes the expected analyzer class and the factory returns six distinct types.

#### P4.5 Continue `main.py` router extraction
- Move `/api/status`, `/api/reconciliation/status`, `/api/journal/executions`, `/metrics`, `/api/ml/*`, and `/legacy-dashboard` into routers.
- Keep exact paths and response shapes; add deprecation headers where behavior changes.
- Target < 500 lines after P0, < 300 after cleanup; do not chase < 200 at the cost of compatibility.
- **Done 2026-12-13:** `app/main.py` is 423 lines (from 1101). The public pages, `/api/status`, reconciliation status, journal, metrics, and ML routes now live in `app/api/pages.py` (`build_pages_router`, same paths and shapes). Startup helpers, no-store middleware, background loops, and billing maintenance moved to `app/services/bot_runtime.py`. `app/main.py` keeps lifespan, app creation, and re-exports, so old imports (`app.main.build_bot_state`, `get_trading_service`, the billing maintenance names) still work. Route parity check: 124 routes before and after, no missing or extra route. The legacy dashboard now passes the real plan payload, which fixes a `plan is undefined` crash in the shared shell (pre-existing bug, visible only with the legacy flag on).

#### P4.6 Documentation truth pass
- Update `ARCHITECTURE.md`, `MEMORY.md`, `AUDIT_MEMORY.md`, and `SAAS_SECURITY.md` with actual line counts, migration head, test results, and open gaps.
- Add a CI doc check or release checklist item so stale claims are caught.
- **Done 2026-12-13:** `ARCHITECTURE.md`, `MEMORY.md`, `AUDIT_MEMORY.md`, and `SAAS_SECURITY.md` updated with measured line counts, migration head `20261213_000031_api_keys_notifications`, the 33-table RLS manifest, P4.1/P4.2/P4.4/P4.5 status, and fresh test counts. Older dated sections remain as history.

---

## 5. Migration plan

| Revision | Purpose | Expand/contract | Reversible |
|---|---|---|---|
| `20261202_000019_worker_fencing` | Add `claimed_by_worker_id`/`lease_fencing_token` to `mt5_execution_jobs`, indexes; no data loss | Expand only | Yes |
| `20261202_000020_tenant_evidence_and_keys` | Add nullable evidence tenant columns, reserved `platform` tenant, tenant-qualified key indexes, research uniqueness, RLS policies | Expand only; backfill in 21 | Yes |
| `20261202_000021_tenant_backfill_and_enforce` | Backfill `local`/`platform`, rewrite legacy scope keys, validate orphans/constraints, enforce NOT NULL where safe | Backfill + verify | Yes |
| Later contract revision | Drop the legacy global research unique constraint and dead columns | Contract after one release | Yes |

Rules:
- Existing rows: map to tenant `local` unless they are platform evidence, which maps to the reserved `platform` tenant. Create that tenant row before adding non-null constraints; it must never receive a membership or login.
- SQLite: use `batch_alter_table`; test upgrade/downgrade on a copy.
- PostgreSQL: run as `beacon_migrator`; app role gets DML only.
- Never run destructive DDL while the old app version is still serving.
- Add a migration test that seeds two tenants, upgrades, and proves RLS counts.

---

## 6. Compatibility and rollback

| Change | Compatibility mechanism | Rollback |
|---|---|---|
| New auth enforcement | `SAAS_AUTH_REQUIRED` / `LEGACY_CONTROL_API_ENABLED`; dev keeps legacy path | Flip flag; revert dependency wiring |
| Tenant-scoped services | Keep old method as delegate during transition; add `_platform` variant | Revert route to old dependency; old method still exists |
| Emergency stop scope | Read tenant row; fallback to legacy `local`/global for local only | Keep old global row; feature flag per route |
| Worker claim fencing | New columns nullable; old claims remain readable; worker passes identity | Revert worker/claim code; columns remain |
| Evidence tenant columns | Nullable in migration 20, non-null after 21 with reserved `platform` tenant; tenant queries filter exactly; platform evidence hidden | Revert projections; columns remain |
| Dead module deletion | Only after import audit + tag | Restore from tag |
| `trading.py` facade | One-line delegates preserve public API | Revert individual domain move |

No API response shape changes without a versioned/deprecated alias. No column drops in the first release.

---

## 7. Test and CI matrix

| Suite | Environment | Must cover |
|---|---|---|
| Unit/integration | SQLite | Existing 148 + new authz/tenant tests |
| PostgreSQL RLS | `beacon_app` (NOBYPASSRLS) | No GUC/wrong GUC/correct GUC; foreign CRUD; evidence visibility |
| Worker leases/fencing | PostgreSQL non-superuser | acquire/heartbeat/release; stale token; concurrent claim; no post-commit refresh |
| Migrations | SQLite + PostgreSQL | upgrade/downgrade; orphan checks; backfill |
| Route security matrix | SQLite | Every private route has auth; public allowlist is explicit |
| Two-tenant API | SQLite + PG | Every private endpoint and export |
| Browser smoke | Playwright, two contexts | Login, own data only, emergency halt, CSRF, no console errors |
| Config contract | No DB | Production validation, no duplicate fields, example env boots |
| Privacy lifecycle | SQLite + PG | Export/delete idempotency, redaction, retention |

CI jobs:
1. `test-sqlite` — full suite, no skips except explicitly platform-gated.
2. `test-postgres-rls` — create roles, migrate as migrator, run as app role.
3. `test-worker-fencing` — PG non-superuser, concurrency.
4. `test-migrations` — upgrade/downgrade.
5. `test-browser-smoke` — Playwright config + two contexts (non-blocking until stable, then required).

---

## 8. Release gates

Production release is blocked until all are true:

- [ ] No anonymous access to any private route; route-security matrix green.
- [ ] Two-tenant API matrix is expanding but not yet exhaustive: tests/test_two_tenant_matrix.py now covers 39 scenarios (journal executions/signals, operations events/alerts, emergency stop, tenant commands, audit export/list, all 5 CSV exports, MT5 profiles, strategy configs, paper ledger/accounts/entries, billing invoices/credits/plan, alert rules, API keys, favorite symbols, referrals, privacy requests, AI credentials, tenant members/invites, notifications, execution-cost profiles, research experiment detail, AI companion conversations/preferences/usage/course, intelligence preferences, tenant scorecards, account risk ledger, tenant runtime state, push notifications/subscriptions, deployment/restore/secret evidence, risk decisions journal). Remaining private resources with no tenant JSON API endpoint in this codebase: credit_packs catalog, broker_fill_journal and broker_position_journal, mt5_execution_jobs and mt5_worker_leases, strategy_trade_attribution, ai_idempotency_keys, and usage_counters (rendered only in page context, not a JSON endpoint). Browser smoke remains a separate gate.
- [ ] PostgreSQL RLS runs as `beacon_app` with `NOBYPASSRLS`; wrong-GUC tests return zero rows.
- [ ] Worker claim requires a valid lease + fencing token; heartbeat/release are tenant-aware.
- [ ] Tenant projections contain no platform evidence, global emergency state, or foreign costs. — P2 projection/cost suites green (`ff607a4`); two-tenant API matrix expanded but not exhaustive (`tests/test_two_tenant_matrix.py`, 39 scenarios).
- [ ] Privacy export/delete and entitlement enforcement are operational.
- [ ] `SAAS_REGISTRATION_ENABLED=false`, `LIVE_TRADING_ARMED=false`, `AUTO_TRADING_ENABLED=false` by default.
- [ ] `.env.production.example` validates with `MT5_EXECUTION_MODE=queue`.
- [ ] Migrations 19–23 upgrade/downgrade tested on a production-like copy. — SQLite and CI PostgreSQL 16 green; managed Supabase copy pending.
- [ ] Docs reflect actual test counts, migration head, and remaining gaps.

Staged rollout: synthetic two-tenant staging → two isolated paper workers → backup/restore drill → controlled paper trading → separate approval for live.

---

## 9. Execution order and milestones

| Milestone | Work | Depends on | Exit evidence |
|---|---|---|---|
| M0 | Tag baseline; add switches/dependencies; route matrix test skeleton | — | Tag + test file committed |
| M1 | P0.3–P0.7: legacy dashboard, positions IDOR, emergency scope, legacy route hardening | M0 | **Complete 2026-12-09** — tag `production-p0-auth-2026-12-09`; anonymous/cross-tenant probes pass; `176 passed, 10 skipped` |
| M2 | P1.1–P1.6: app role, startup guard, worker sessions, lease/claim fencing, PG suite/CI | M1 | **Complete 2026-12-11** — tag `production-p1-rls-worker-fencing-2026-12-11`; PG suite green as `beacon_app` (`196 passed`); CI run `48765508488` green for SQLite + all PG jobs |
| M3 | P2.1–P2.5: migrations 20/21, operations/risk/positions/costs/research/projection scoping | M2 | **Complete on CI/local evidence 2026-12-11** — `ff607a4`; migrations 19–23 up/down/backfill green on SQLite and CI PostgreSQL; tenant projections/cost scoping green; CI run `48770689333`; Supabase re-run pending |
| M4 | P3.1–P3.6: privacy, entitlements, sessions, registration/admin, production config | M3 | SaaS lifecycle tests green |
| M5 | P4.1–P4.6: dead modules, config dedupe, trading/pro-analysis/main decomposition, docs | M1 (parallel after) | Line-count targets + full suite |
| M6 | P5 release gates and staging rollout | M2–M5 | Signed release checklist |

Do not start M5 refactors before M1 is merged. Do not start M3 migrations before M2 proves RLS.

---

## 10. Definition of done

A task is done only when:

1. The new path is implemented behind a compatible switch or additive API.
2. Positive and negative tests exist and pass.
3. The full SQLite suite passes (no new skips).
4. PostgreSQL tests pass as the non-bypass role when the task touches tenant data or workers.
5. The old path still works or has a documented deprecation window.
6. Rollback is documented and exercised for migrations.
7. `MEMORY.md`/`AUDIT_MEMORY.md`/`ARCHITECTURE.md` are updated in the same PR.
8. No secrets, credentials, session tokens, or tenant identifiers leak into logs/JSON/HTML/errors.

---

## 11. Risk register

| Risk | Mitigation |
|---|---|
| Auth change breaks dev/test flows | Feature flags; legacy path preserved in dev; route matrix test |
| RLS role lacks permissions | Separate migrator/app roles; grant DML only; startup guard with clear error |
| `expire_on_commit` causes lazy-load failures | Worker session with `expire_on_commit=False`; DTOs; no post-commit refresh |
| SQLite lacks RLS | Always enforce SQL predicates; PG tests as the real gate |
| Migration locks large tables | Expand/backfill in batches; run in maintenance window; test on copy |
| Big-bang trading.py rewrite regresses behavior | One domain at a time; golden tests; delegates; tags |
| Platform evidence disappears from UI | Add explicit platform-admin projection; keep local fallback during transition |
| Docs drift again | Same-PR documentation updates; release checklist |

---

## 12. Immediate next actions (start here)

1. P0 is complete and tagged `production-p0-auth-2026-12-09`; do not reopen it without a failing negative test.
2. P1 is complete and tagged `production-p1-rls-worker-fencing-2026-12-11`; the PostgreSQL suite runs as `beacon_app`, and claim/heartbeat/complete paths are fenced.
3. P2 is complete on CI/local evidence at `ff607a4` (CI run `48770689333`): migrations 19–23 up/down/backfill, tenant projections, and cost scoping are green.
4. **Next: provision staging on Supabase + a container host + Netlify**, reproduce P1/P2 there (including the migration up/down as `beacon_migrator`, RLS as `beacon_app`), and attach the evidence to `AUDIT_MEMORY.md`. Setup files: `deploy/supabase/bootstrap.sql`, `netlify.toml`, `tools/netlify_build.py`.
5. Then start P3 (privacy/entitlements/token lifecycle), P4 cleanup, and P5 release gates. Keep the Windows MT5 worker on a separate host, one terminal instance per broker account/tenant.
6. Keep live trading and public signup disabled until the P5 release gates are signed.

**Do not** begin with `trading.py` or `main.py` refactors or PWA launch work. The immediate blocker is managed-environment provisioning and evidence, then P3.
