# Beacon V4 — Cloud Deployment and Delivery Plan

**Status:** Proposed — **not implemented**. No production gate is marked complete by this document.
**Created:** 2026-12-10
**Target stack:** GitHub (source + CI/CD), Supabase (managed PostgreSQL), Hugging Face Spaces (web/API tier), Netlify (web front door + static assets), and a Windows execution host for MetaTrader 5.
**Baseline:** `production-readiness` @ `ff607a4`; migration head `20261202_000023`; SQLite suite `186 passed, 13 skipped`; CI run `48770689333` green for SQLite and all PostgreSQL jobs.
**Authoritative gates:** [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md) P0–P5 and the 2026-12-11 verifications in [`AUDIT_MEMORY.md`](AUDIT_MEMORY.md). This plan maps those gates onto the cloud stack. It does not replace them, relax them, or mark the managed environment as verified.

> **Read this first:** P0, P1, and P2 passed on CI/local evidence. P1 is green in CI against PostgreSQL with a `NOBYPASSRLS` app role, and P2's migrations/projections/cost scoping are green at `ff607a4`; neither has yet been run against the managed Supabase project. This plan exists to reproduce P1/P2 on managed infrastructure, then carry P3–P5 forward. Live trading and public signup stay disabled throughout.

---

## 0. Repository hygiene (non-blocking)

`old env.txt` is **tracked in the public repository** and has been present since the baseline commit `ee0e5cc`. It contains non-empty values for MT5 login/password and a Telegram bot token, among other settings. **The project owner confirmed on 2026-12-10 that these values are no longer useful/valid.** Do not reuse them, and do not print or copy them into any plan, issue, CI log, or chat.

Because the values are reported dead, this is **hygiene, not a deployment blocker**:

1. Keep the values retired; do not restore them later.
2. Remove the file from the current tree and add an exact ignore rule.
3. Decide whether to purge the file from Git history. Because it was added in the baseline commit, a purge rewrites every commit, tag, and clone. That requires explicit approval and a coordinated force-push; it is optional defense-in-depth now that the values are dead.
4. Enable GitHub secret scanning and push protection for the repository.
5. Check GitHub Actions logs/artifacts and any forks for copies of the file.

This workstream is **W0** below. It is **non-blocking** per the owner's 2026-12-10 confirmation; it still should be completed before the repository is shared more widely.

---

## 1. Decisions at a glance

| Workload | Platform | Decision | Hard constraint |
|---|---|---|---|
| Source, reviews, CI/CD | GitHub | `production-readiness` is the release branch; PR + required checks | Public repo: never store database dumps or secrets in artifacts |
| Relational database | Supabase | Managed PostgreSQL with two custom roles: `beacon_migrator` and `beacon_app` (`NOBYPASSRLS`) | Runtime must connect over TLS through the session pooler; migrations run separately |
| Web/API tier | Hugging Face Spaces | Docker Space running the existing FastAPI app on port 7860 | Linux container; MetaTrader5 is Windows-only and must not be imported there |
| Web front door + static assets | Netlify | Phase 1: serve `/static/*` from the edge and reverse-proxy everything else to the Space, preserving same-origin cookies/CSRF | Netlify is not a Python host; long requests need async endpoints |
| MT5 execution | Windows host (existing desktop or Windows VPS) | One `python -m app.mt5_worker` process per tenant/profile | Must remain Windows; HF Spaces cannot run MT5 |
| Scheduling | Database + worker | Enqueue tenant commands with Supabase `pg_cron` (or an external scheduler); worker consumes them | No trading-critical loop inside a sleeping Space |
| Object storage | Supabase Storage (later) | Private bucket for ML artifacts if cloud ML is enabled | Never expose the service-role key to Netlify or the browser |
| Identity | Existing app auth | Keep the current session + CSRF model; **do not enable Supabase Auth** in this phase | Avoid two identity systems and a second cookie/session path |
| Observability | Platform logs + Sentry + uptime checks | HF logs, Supabase metrics, worker heartbeat table, external uptime monitor | Free Spaces sleep; monitoring must not assume 24/7 availability |

---

## 2. Non-negotiable constraints

1. **MetaTrader5 is Windows-only.** The Python package and terminal cannot run in a Linux Hugging Face Space. The web/API tier can run on HF; the execution worker cannot. Any plan that puts the MT5 worker in the Space is invalid.
2. **HF Spaces is a staging/demo host, not a production SLA platform.** Free CPU Spaces sleep on inactivity, have ephemeral disk, and are intended for ML demos. Production trading needs a container host with an SLA (or a paid private Space with verified terms). Treat HF as the P1/staging web tier until that decision is made.
3. **Supabase is the database, not the identity provider.** Keep the application's `CurrentPrincipal` + HttpOnly cookie + CSRF model. Disable Supabase Auth and the Supabase Data API for this project unless a later P3 decision explicitly migrates identity.
4. **Netlify is an edge front door in Phase 1.** It serves static assets and proxies HTML/API to the Space so cookies stay first-party. A full SPA rewrite is a P4/PWA workstream, not a P1 prerequisite.
5. **One migration owner.** Cloud runtime sets `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`; CI runs Alembic as `beacon_migrator` before deploying. No app instance or worker migrates on boot.
6. **No live trading, no public signup, no PWA installability** until the P5 gates pass.
7. **Secrets live only in platform secret stores.** No secrets in Git, Netlify build output, HF build layers, browser bundles, logs, or GitHub artifacts.
8. **P1 must be proven as `beacon_app`.** A passing test run as `postgres`/owner is not RLS evidence. CI and staging must assert `current_user = beacon_app` and `rolbypassrls = false`.

---

## 3. Target topology

```text
                        ┌──────────────────────────────┐
                        │ Browser                      │
                        │ app.<domain> (Netlify TLS)   │
                        └──────────────┬───────────────┘
                                       │ same-origin
                        ┌──────────────▼───────────────┐
                        │ Netlify                      │
                        │ /static/*  -> edge cache     │
                        │ everything -> reverse proxy  │
                        └──────────────┬───────────────┘
                                       │ HTTPS
                        ┌──────────────▼───────────────┐
                        │ Hugging Face Space (Docker)  │
                        │ FastAPI app.main:app :7860   │
                        │ no startup migrations        │
                        │ no in-process trading loop   │
                        └──────────────┬───────────────┘
                                       │ TLS, session pooler
                        ┌──────────────▼───────────────┐
                        │ Supabase PostgreSQL          │
                        │ RLS + FORCE RLS              │
                        │ beacon_app (NOBYPASSRLS)     │
                        │ beacon_migrator (DDL only)   │
                        └───────▲──────────────▲───────┘
                                │              │
             queue/leases/jobs  │              │  commands (pg_cron)
                                │              │
                  ┌─────────────┴──────┐   ┌───┴─────────────────┐
                  │ Windows execution  │   │ Supabase pg_cron    │
                  │ host(s)            │   │ enqueue commands    │
                  │ MT5 terminal +     │   │ (no HTTP trading)   │
                  │ app.mt5_worker     │   └─────────────────────┘
                  │ outbound only      │
                  └────────────────────┘

GitHub: source, PR checks, Alembic job, HF Space sync, backups, tags
```

**Why this split:** the web tier is stateless and replaceable; the database enforces tenant isolation; the execution plane is the only place with MT5 and broker credentials; the edge keeps cookies first-party and caches static assets.

---

## 4. Environment matrix

| Concern | Local / desktop | CI | Staging | Production (target) |
|---|---|---|---|---|
| Database | SQLite (`beacon.db`) | PostgreSQL 16 container with both roles | Supabase project (staging) | Supabase project (production, paid plan) |
| Web/API | `uvicorn app.main:app` | Tests only | HF Space (Docker) | Container host with SLA (HF only if terms are accepted) |
| Frontend | FastAPI-served templates/static | None | Netlify site + proxy | Netlify site + custom domain |
| MT5 worker | Direct mode or local worker | Not run | Windows host, queue mode | One or more Windows hosts, queue mode |
| Scheduler | In-process loop for dev | None | `pg_cron` command enqueue; worker consumes | Same, with alerting |
| Migrations | `alembic upgrade head` | `beacon_migrator` | CI job before deploy | CI job with approval |
| Live trading | Off | Off | Off | Off until P5 |
| Public signup | Off | Off | Off | Off until P5 |
| Secrets | `.env` (ignored) | GitHub secrets | HF/Netlify/Supabase secret stores | Platform secret stores + rotation |

---

## 5. Platform contracts and limits

### 5.1 GitHub

- Default branch is `production-readiness`; `master` is stale. CI currently triggers only `main` and `develop`, **neither of which exists on the remote**, so the workflow has never run for this branch. W4 fixes the triggers.
- Use PRs with required checks: lint, SQLite suite, PostgreSQL non-superuser suite, worker-fencing suite.
- Protect `production-readiness`: no direct pushes after the initial bootstrap, no force pushes, required review, required status checks, include administrators.
- Keep milestone tags. A tag records a commit, not an accepted gate; `AUDIT_MEMORY.md` remains the acceptance record.
- Public repository: Actions artifacts and logs are public. **Never** upload database dumps, `.env` files, decrypted backups, or customer data as artifacts. Use a private Supabase Storage bucket or an external encrypted store.
- Use GitHub Environments (`staging`, `production`) with required reviewers for production deploys. Use `HF_TOKEN`, `NETLIFY_AUTH_TOKEN`, and Supabase credentials as environment secrets, not repository-wide secrets where possible.

### 5.2 Supabase

- Managed PostgreSQL. Confirm the project's PostgreSQL version and available extensions before relying on them.
- Create `beacon_migrator` (DDL, `BYPASSRLS`) and `beacon_app` (DML only, `NOBYPASSRLS`). The migrations create policies `TO beacon_app`; the role must exist **before** `alembic upgrade head`.
- The repository's `deploy/postgres/roles.sql` hardcodes database `beacon`; Supabase's default database is `postgres`. Parameterize or replace this file for Supabase.
- Default privileges must include `FOR ROLE beacon_migrator`, because migrations create tables as the migrator. The current file's `ALTER DEFAULT PRIVILEGES` statements run for the executing role and do not cover migrator-created tables.
- Use the **session pooler** for the app and worker (port 5432 on the pooler host) so `SET LOCAL app.tenant_id` and prepared statements behave predictably. The transaction pooler (port 6543) is not approved for P1. Verify the exact pooler hostname and username format (`beacon_app.<project-ref>`) in the dashboard; do not hardcode a region.
- Prefer the pooler over direct `db.<ref>.supabase.co` connections: direct connections may be IPv6-only unless the project has the IPv4 add-on, and pooler usernames differ.
- Disable the Supabase Data API (PostgREST) for this project and revoke `anon`/`authenticated` access to application tables. The app uses SQLAlchemy, not PostgREST; leaving the Data API enabled adds an unnecessary public surface.
- Disable Supabase Auth signups. The app's own sessions remain authoritative.
- Free projects pause after inactivity. Staging can accept that; production must use a plan with backups and no surprise pauses.
- Backups: confirm the plan's retention/PITR. A nightly logical dump is still required (section 18).

### 5.3 Hugging Face Spaces

- Docker Space, port `7860` (`app_port: 7860` in the Space README frontmatter). The Space is a separate repository; GitHub Actions syncs the app into it.
- Free CPU Spaces sleep on inactivity, have ephemeral disk, and are designed for ML demos. Do not run trading-critical scheduling there. Keep the worker on Windows.
- The container runs as a non-root user (UID 1000 is the convention). Do not write to the app directory at runtime.
- Build-time secrets are not available; inject configuration as **runtime** Space secrets/variables.
- `MetaTrader5` must be excluded from Linux installation with a platform marker and must stay lazily imported. The current `app/services/mt5.py` already guards the import; verify all paths.
- **Spike before committing:** confirm the Space can open outbound TCP to the Supabase pooler (5432 and, if needed, 6543) over TLS. If outbound Postgres is blocked, the Space cannot be the web tier without an HTTPS data proxy; test this early.
- Private Spaces require a paid plan. A private Space cannot be proxied by a plain Netlify redirect without an auth header; use a Netlify Edge Function with a server-side HF token, or keep the staging Space public with app auth and registration disabled. Decide explicitly (section 20).
- Persistent storage is limited/paid. ML model artifacts currently write to local disk; either disable cloud ML in staging or move artifacts to a private Supabase Storage bucket in P3/P4.
- The Space must expose `GET /health` (already present) for smoke tests and uptime checks.
- Confirm Hugging Face's current Terms of Service for a commercial trading SaaS backend. If they exclude this use case, keep HF for staging/demo and move production to a container host using the same Dockerfile.

### 5.4 Netlify

- Phase 1 serves `app/static/*` from the edge and proxies HTML/API to the Space. Because the browser only sees the Netlify origin, the existing `HttpOnly`, `Secure`, `SameSite=Lax` cookie and CSRF HMAC continue to work without CORS changes.
- Netlify's proxy has a request timeout (historically ~26 seconds; verify current limits). Long backtests, ML training, and bulk exports must be asynchronous jobs, not proxied synchronous requests.
- Set `Cache-Control: no-store` for HTML and `/api/*`; allow short-lived caching for `/static/*` until filenames are content-hashed.
- Add security headers: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, and a report-only CSP first. A strict CSP needs nonces/hashes and belongs with the P4 template cleanup.
- Deploy previews must point at the staging Space, never production. Use Netlify deploy contexts/environment variables.
- No secrets in the Netlify build. The frontend is static; only the edge proxy may hold the HF token, and only in a server-side Edge Function.
- Custom domain + automatic TLS. Enable HSTS only after the domain is stable.

### 5.5 Windows execution plane

- MT5 terminal installed and logged in; one worker process per tenant/profile; never switch broker accounts in-process.
- Worker connects outbound to Supabase over TLS. No inbound ports, no public worker URL.
- `python -m app.mt5_worker --tenant <tenant-id> --profile <profile-id>`; service wrapper (NSSM or Task Scheduler) with restart and log rotation.
- Worker uses the `beacon_app` role, not the migrator and not the project owner.
- Queue mode is mandatory in production (`MT5_EXECUTION_MODE=queue`); `validate_saas_configuration` already enforces this for production.
- Lease heartbeat and fencing tokens prevent two workers from executing the same job. The worker must use tenant-bound sessions (P1 code fix) for this to hold under RLS.
- Updates: stop worker, deploy the tagged commit, restart; jobs remain queued in the database.

### 5.6 Scheduling

- Do not rely on the Space's in-process `asyncio` loop for trading cycles. It stops when the Space sleeps and duplicates if the Space is scaled.
- Preferred: `pg_cron` inserts `tenant_commands` rows on a schedule; the Windows worker processes them. This keeps scheduling transactional and observable.
- Fallback: an external scheduler calls a signed, idempotent endpoint; protect it with a dedicated secret and rate limits. Do not expose a public "run cycle" endpoint without authentication.

---

## 6. Workstreams

### W0 — Repository hygiene (non-blocking)

- Do not reuse the values from `old env.txt`; the owner reports them dead as of 2026-12-10.
- Remove `old env.txt` from the current tree and add an exact ignore rule.
- Decide on history purge (optional; requires approval, rewrites all commit/tag hashes, force-push).
- Enable secret scanning/push protection; review Actions logs and forks.
- **Acceptance:** the values stay retired; the file is absent from the current tree; the purge decision is recorded.

### W1 — Supabase foundation

- Create staging project in the region closest to the worker/users.
- Bootstrap roles and grants with an idempotent SQL script (section 11).
- Prove `alembic upgrade head` runs as `beacon_migrator` from a clean database.
- Configure session-pooler connection strings for `beacon_app` and `beacon_migrator`; store them as secrets.
- Disable Data API/Auth surface; revoke `anon`/`authenticated`.
- **Acceptance:** `SELECT current_user` is `beacon_app`; `rolbypassrls=false`; all tenant tables have `ENABLE` + `FORCE` RLS and a policy applicable to `beacon_app`; migration head is `20261202_000023` (or later).

### W2 — Application portability for the Linux web tier

- Add a `Dockerfile` (Python 3.12 slim, non-root UID 1000, port 7860, uvicorn `app.main:app`).
- Change the MetaTrader5 pin to `MetaTrader5==5.0.5640; sys_platform == "win32"` and verify every import is lazy/guarded.
- Set `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false` in cloud environments.
- Set `AUTO_TRADING_ENABLED=false`, `LIVE_TRADING_ARMED=false`, `SAAS_REGISTRATION_ENABLED=false`, `MT5_EXECUTION_MODE=queue`.
- Verify `/health` without MT5 installed.
- Decide ML artifact handling (disable in staging or externalize).
- **Acceptance:** the image builds on Linux, starts without MetaTrader5, serves `/health`, and the SQLite/Postgres tests still pass.

### W3 — P1 code correctness (the actual gate)

Detailed in section 7. Acceptance is the P1 exit gate in `PRODUCTION_READINESS_PLAN.md`, run against Supabase as `beacon_app`.

### W4 — CI/CD on GitHub

- Fix workflow triggers to the real branches (`production-readiness`, and `main` when it exists).
- Provision both roles in the PostgreSQL test environment; run migrations as migrator and tests as `beacon_app`.
- Add a deploy workflow: tests → Alembic as migrator → sync the Space → smoke `/health` → Netlify deploy (or let Netlify auto-build).
- Add an encrypted nightly backup workflow (section 18).
- Add branch protection and Environments with required reviewers.
- **Acceptance:** a PR to `production-readiness` runs lint + SQLite + non-superuser PostgreSQL + worker tests; a failing RLS test blocks merge; staging deploy is reproducible from a tag.

### W5 — Netlify front door

- Create the Netlify site, set the publish directory and proxy redirects (section 13).
- Serve `/static/*` from the edge; proxy the rest to the staging Space.
- Verify login, CSRF writes, cookies, logout, and a long request against the proxy.
- Add headers and a report-only CSP; no secrets in the build.
- **Acceptance:** the app is usable at the Netlify URL; the session cookie is first-party; CSRF-protected writes succeed; no mixed content or CORS errors.

### W6 — Windows execution plane

- Prepare the Windows host, MT5 terminal, Python venv, and service wrapper.
- Configure `beacon_app` DB access, queue mode, and worker env.
- Register one worker per tenant/profile; verify lease heartbeat and fencing.
- **Acceptance:** a queued test job is claimed by the worker, executes in dry-run/safe mode, and no duplicate claim is possible after a forced worker restart.

### W7 — Operations, backup, and observability

- Uptime checks on `/health`; alerts to Telegram/email.
- Sentry (or equivalent) for the web tier and worker; structured logs.
- Supabase connection/metrics dashboards; alert on connection saturation.
- Nightly encrypted logical backup; quarterly restore drill into staging; record in `restore_drill_records`.
- Secret rotation runbook and incident checklist.
- **Acceptance:** restore drill passes; alerts fire on a killed staging Space/worker; backup failure alerts.

---

## 7. P1 implementation detail

This is the first real gate. Platform setup does not substitute for these code changes.

### P1.1 — Roles, grants, and default privileges

Files: `deploy/postgres/roles.sql`, new `deploy/supabase/bootstrap.sql` (or equivalent).

- Replace the hardcoded database name `beacon` with a psql variable/`current_database()` or a Supabase-specific script.
- Make role creation idempotent; passwords come from psql variables or the Supabase SQL editor, never from Git.
- Grant `CONNECT` on the actual database, `USAGE`/`CREATE` on `public` for the migrator, `USAGE` only for the app.
- Add `ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public ...` for tables and sequences.
- Revoke `CREATE` on `public` from `beacon_app`.
- Revoke `anon`/`authenticated` access to application tables and sequences.
- Verify: `beacon_app` is not superuser, has `rolbypassrls=false`, and cannot create objects.

**Order matters:** create roles → run migrations as `beacon_migrator` → apply grants/default privileges. Migration 20's policies are `TO beacon_app`, so it fails if the role is missing (this is the current failure: `role "beacon_app" does not exist`).

If the Supabase project owner cannot grant `BYPASSRLS`, run migrations as the project owner and treat `beacon_migrator` as optional; the app role must still be `NOBYPASSRLS` and the tests must still run as it.

### P1.2 — Startup guard must match the schema

File: `app/services/rls.py`.

- Replace the hand-maintained list with a single canonical manifest shared by the guard, tests, and migration checks. The current list includes:
  - `strategies`, which does not exist (the real table is `strategy_registry`);
  - `tenants`, `tenant_memberships`, `app_users`, `mobile_sessions`, which do not have RLS policies in the migrations;
  - `strategy_scorecards`, which has no `tenant_id` and no policy.
- Decide the auth-table boundary explicitly. Recommended for P1: exclude authentication/lookup tables from the tenant-RLS manifest, document why, and keep them least-privilege; harden them in P3 if needed. Do not claim RLS coverage for tables that have none.
- In production, require `relrowsecurity` **and** `relforcerowsecurity`; fail on missing policies.
- Verify the policy applies to `beacon_app` (check `pg_policies.polroles`/`pg_policy`), not merely that some policy exists.
- Add a test that starts the app with `ENVIRONMENT=production` as `beacon_app` and expects the guard to pass; add negative tests for a missing role/policy.
- Keep `get_rls_status()` consistent with the same manifest.

### P1.3 — Worker sessions

Files: `app/mt5_worker.py`, `app/database.py`, `app/services/mt5_workers.py`.

- The worker still imports and uses `SessionLocal` in `app/mt5_worker.py`; switch to `WorkerSessionLocal` and establish the tenant GUC for each unit of work.
- Wrap each loop iteration in `tenant_transaction(db, tenant_id)` (or an equivalent explicit `SET LOCAL` transaction). Do not rely on a GUC set in a previous transaction; it is transaction-local.
- Keep one worker process per tenant/profile; never switch tenant context inside a process.
- Ensure graceful shutdown releases the lease.

### P1.4 — Lease heartbeat and release

Files: `app/services/mt5_workers.py`, `app/services/mt5_execution.py`.

- `heartbeat()` and `release()` must run inside a tenant transaction and validate the fencing token.
- `release_stale_claims()` must not commit before the lease check; a commit ends the transaction and drops `app.tenant_id`.
- Return DTOs; do not refresh ORM objects after commit.

### P1.5 — Fenced claim path

File: `app/services/mt5_execution.py`.

- `claim_next_job()` currently commits and then refreshes the job; under transaction-local RLS the GUC is gone and the refresh can fail or leak. Replace with:
  1. one transaction that sets `app.tenant_id`;
  2. `SELECT ... FOR UPDATE SKIP LOCKED` for a claimable job;
  3. validate the worker lease and fencing token;
  4. update the job to `CLAIMED` with the fencing token and lease identity;
  5. commit once, return a DTO (no post-commit `refresh()`).
- Add a regression test that asserts no `refresh()` occurs after commit and that a second worker cannot claim the same job.
- Add a test for `release_stale_claims()` preserving the tenant GUC and not releasing a live lease.

### P1.6 — PostgreSQL suite and CI as `beacon_app`

Files: `tests/conftest.py`, `tests/test_postgres_rls.py`, `tests/test_worker_leases.py`, `.github/workflows/ci.yml`.

- The current Testcontainers fixture connects as the container superuser and runs Alembic on that engine. Change it to:
  1. start PostgreSQL;
  2. create `beacon_migrator` and `beacon_app` as the superuser;
  3. run Alembic as `beacon_migrator`;
  4. yield sessions/engines for `beacon_app`;
  5. assert `current_user = beacon_app` and `rolbypassrls = false`.
- Update stale test models: `Tenant(slug=..., owner_id=...)`, `Mt5Profile(primary_symbol=..., symbols=...)`, and `SET LOCAL app.current_tenant_id` are no longer valid; use the current fields and `app.tenant_id`.
- Run the RLS/worker suites with `RUN_POSTGRES_TESTS=1` in CI. The current CI's `services.postgres` is not used by the Testcontainers fixture; either provision roles inside the container or make the fixture honor a CI-provided URL. Do not leave a superuser service container as the advertised RLS path.
- CI triggers must include `production-readiness` (and the eventual `main`); the current `main`/`develop` triggers never fire.
- **P1 acceptance:**
  - `pytest tests/test_postgres_rls.py tests/test_worker_leases.py` passes as `beacon_app`;
  - migration 20 succeeds after role bootstrap;
  - the startup guard passes in production mode;
  - claim/lease tests show no post-commit refresh and no double claim;
  - CI cannot pass these jobs as `postgres` or any `BYPASSRLS` role.

---

## 8. P2–P5 mapping to the cloud stack

| Gate | Current gap | Cloud-specific work | Exit evidence |
|---|---|---|---|
| P2 | Repaired at `ff607a4`: migrations 19–23 up/down/backfill green on SQLite, tenant projections omit the global strategy registry, and costs are tenant-scoped with cohort-gated aggregates. Managed Supabase re-run pending. | Run up/down against Supabase staging as `beacon_migrator`; run two-tenant checks as `beacon_app`; attach evidence | Two-tenant staging matrix; no platform records in tenant responses; up/down green on Supabase |
| P3 | Privacy processors, entitlements, password reset/MFA, audit search absent | Decide whether Supabase Storage/Auth is used; if Auth is adopted, design a one-time identity migration (do not run dual auth); encrypt exports; retention jobs | Privacy export/delete completes; entitlement denied/allowed tests; session/device controls |
| P4 | Duplicate `app/config.py`/`app/models.py`; oversized `main.py`, `trading.py`, `pro_analysis.py`; server-rendered templates | Extract static assets to Netlify; optional SPA/PWA; reduce facades; content-hash assets for long cache | Size targets; no behavior change; Lighthouse/PWA checks |
| P5 | CI on nonexistent branches, no Playwright two-context smoke, release gates unchecked | Branch protection, staging deploy, two-context browser smoke through Netlify, restore drill, secret rotation drill | All release-gate checkboxes with links to runs |

---

## 9. Delivery sequence and PR plan

### Phase 0 — Safety and accounts (blocking, 1–2 days)

1. W0 file removal (owner reports the old values are dead).
2. Create Supabase staging project; bootstrap roles; store secrets.
3. Create HF Space (public staging or private if budget allows) and Netlify site.
4. Confirm outbound Supabase connectivity from the Space (spike).

**Exit:** old values confirmed retired by the owner; file removed; Supabase reachable; Space can reach the pooler; secrets stored.

### Phase 1 — P1 gate (the priority, ~3–5 days)

PRs, in order:

1. `chore/security-remove-old-env` — remove file, ignore rule, document the retirement decision (no values).
2. `deploy/supabase-bootstrap-roles` — idempotent roles/grants; fix DB name; default privileges.
3. `feat/p1-rls-manifest-and-guard` — canonical table list; guard parity; production test.
4. `feat/p1-worker-tenant-sessions` — `WorkerSessionLocal`, per-iteration tenant transaction.
5. `feat/p1-fenced-claim-transaction` — claim/release/heartbeat under one transaction; DTOs.
6. `test/p1-postgres-nonbypass-suite` — fixture roles, current models/GUC, negative tests.
7. `ci/p1-nonbypass-postgres` — real branch triggers, role bootstrap, non-superuser assertion.
8. `deploy/hf-space-docker` — Dockerfile, Linux marker, startup flags.
9. `deploy/netlify-front-door` — static/proxy config, headers, smoke.
10. `deploy/staging-smoke` — health, login, CSRF write, tenant isolation checks.

**Exit:** P1 acceptance in section 7 passes on Supabase staging; CI blocks superuser RLS runs; Netlify + HF staging is usable; worker connects in queue mode.

### Phase 2 — P2 tenant data (code complete; Supabase evidence pending)

Migration 19–23 fixes and repair revision, strategy/scorecard projection separation, cost cohorts, and projection tests are committed at `ff607a4` (CI run `48770689333`). Remaining: Supabase up/down evidence as `beacon_migrator` and the two-tenant staging matrix as `beacon_app`.

### Phase 3 — P3 SaaS lifecycle (~1–2 weeks)

Privacy processing, entitlements, token/session lifecycle, admin/audit search; decide storage/auth integrations.

### Phase 4 — P4 cleanup + frontend extraction (parallel after P1)

Config/model deduplication, facade reduction, static asset extraction, optional SPA/PWA.

### Phase 5 — P5 release gates

Production host decision, branch protection, Playwright two-context smoke, restore drill, secret rotation, go-live checklist.

---

## 10. Configuration and secrets matrix

Names only. Values are set in the platform secret store, never committed.

| Variable | Local | CI | Staging | Production | Notes |
|---|---|---|---|---|---|
| `ENVIRONMENT` | `development` | `test` | `production` | `production` | Enables production validation |
| `DATABASE_URL` | `sqlite:///./beacon.db` | app role URL | Supabase `beacon_app` session pooler | same | `postgresql+psycopg://...?sslmode=require` |
| `MIGRATION_DATABASE_URL` | n/a | `beacon_migrator` | Supabase `beacon_migrator` | same | CI-only; never given to the app |
| `DATABASE_RUN_MIGRATIONS_ON_STARTUP` | `true` | `false` | `false` | `false` | CI owns migrations |
| `SAAS_AUTH_REQUIRED` | `true` | `true` | `true` | `true` | Keep on |
| `SAAS_REGISTRATION_ENABLED` | `false` | `false` | `false` | `false` | No public signup |
| `SAAS_COOKIE_SECURE` | `false` | `false` | `true` | `true` | Required in production |
| `SAAS_CSRF_SIGNING_KEY` | dev value | test value | 32+ chars | 32+ chars | Rotate with sessions |
| `MT5_PROFILE_ENCRYPTION_KEY` | dev value | test value | staging value | production value | Fernet; rotate deliberately |
| `MT5_EXECUTION_MODE` | `direct` | `direct` | `queue` | `queue` | Production requires queue |
| `LIVE_TRADING_ARMED` | `false` | `false` | `false` | `false` | Until P5 |
| `AUTO_TRADING_ENABLED` | `false` | `false` | `false` | `false` | Web tier never self-schedules |
| `LEGACY_CONTROL_API_ENABLED` | `true` | `false` | `false` | `false` | Fail closed |
| `TRUSTED_HOSTS` | local hosts | testserver | Netlify domain, Space host | custom domain | Include proxy host |
| `CORS_ALLOWED_ORIGINS` | empty | empty | empty (same-origin proxy) | empty | Only if bypassing the proxy |
| `CONTROL_API_KEY` | empty | test | staging secret | production secret | Not for tenant auth |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | optional | none | staging bot | production bot | Rotate old token |
| `MT5_LOGIN` / `MT5_PASSWORD` / `MT5_SERVER` | local | none | worker only | worker only | Never in HF/Netlify |
| `HF_TOKEN` | n/a | deploy secret | n/a | n/a | Write scope to the Space |
| `NETLIFY_AUTH_TOKEN` | n/a | deploy secret | n/a | n/a | Site-scoped |
| `SUPABASE_ACCESS_TOKEN` / project ref | n/a | migration/backup secret | n/a | n/a | Management API |
| `SENTRY_DSN` | optional | none | staging | production | Optional |

**Rule:** `MIGRATION_DATABASE_URL` is available only to the migration job. The web app and worker receive `DATABASE_URL` for `beacon_app`.

---

## 11. Supabase runbook

### 11.1 Bootstrap roles (template)

Run in the Supabase SQL editor as the project owner. Replace placeholders in the secret store; do not paste real passwords into Git or chat.

```sql
-- Roles must exist before migration 20 creates policies TO beacon_app.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_migrator') THEN
    CREATE ROLE beacon_migrator LOGIN PASSWORD '<MIGRATOR_PASSWORD>' BYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_app') THEN
    CREATE ROLE beacon_app LOGIN PASSWORD '<APP_PASSWORD>' NOBYPASSRLS;
  END IF;
END $$;

GRANT CONNECT ON DATABASE postgres TO beacon_migrator, beacon_app;
GRANT USAGE ON SCHEMA public TO beacon_migrator, beacon_app;
GRANT CREATE ON SCHEMA public TO beacon_migrator;
REVOKE CREATE ON SCHEMA public FROM beacon_app;
```

Run Alembic as `beacon_migrator`. Then apply grants/default privileges as the migrator (or project owner):

```sql
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beacon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beacon_app;

ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beacon_app;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO beacon_app;
```

Disable the unused Data API surface:

```sql
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated;
```

Verify:

```sql
SELECT rolname, rolsuper, rolbypassrls FROM pg_roles
WHERE rolname IN ('beacon_app', 'beacon_migrator');

SELECT relname, relrowsecurity, relforcerowsecurity
FROM pg_class
WHERE relname IN ('trades', 'mt5_execution_jobs', 'mt5_worker_leases', 'deployment_evidence')
ORDER BY relname;
```

### 11.2 Connection rules

- App/worker: `postgresql+psycopg://beacon_app.<project-ref>:<password>@<pooler-host>:5432/postgres?sslmode=require` (session pooler).
- Migrations: `beacon_migrator` through the same session pooler, or the direct connection if the environment has IPv6.
- Do not use the transaction pooler for P1.
- Set `pool_pre_ping=True` (already in `app/database.py`) and keep pool sizes below the Supabase/pooler limit. For a single small Space, a pool of 5–10 is enough; confirm the plan's connection limit.
- Long-running migrations may need a direct connection and a longer statement timeout.

### 11.3 Verification and drift

- After migration, run `SELECT current_user, current_setting('app.tenant_id', true);` from the app role; the GUC should be set only inside a tenant transaction.
- Compare the guard manifest to `pg_class`/`pg_policies` in a test; fail on drift.
- Record the migration head and role/bootstrap version in the deployment notes.

### 11.4 Backups

- Enable the plan's automated backups/PITR.
- Add an independent nightly `pg_dump` (section 18), encrypted before upload.
- Test a restore into a separate staging project; never restore over production.

---

## 12. Hugging Face Space runbook

### 12.1 Space definition

Create a Docker Space (e.g., `beacon-v4-api`) with a README frontmatter:

```yaml
---
title: Beacon V4 API
sdk: docker
app_port: 7860
pinned: false
---
```

### 12.2 Dockerfile sketch

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860

RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
USER user

EXPOSE 7860
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860"]
```

`requirements.txt` must carry the Windows-only marker:

```text
MetaTrader5==5.0.5640; sys_platform == "win32"
```

### 12.3 Runtime configuration

Set as Space secrets/variables (not build args):

- `ENVIRONMENT=production`
- `DATABASE_URL=<beacon_app session pooler URL>`
- `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`
- `SAAS_AUTH_REQUIRED=true`
- `SAAS_REGISTRATION_ENABLED=false`
- `SAAS_COOKIE_SECURE=true`
- `SAAS_CSRF_SIGNING_KEY=<32+ chars>`
- `MT5_PROFILE_ENCRYPTION_KEY=<Fernet key>`
- `MT5_EXECUTION_MODE=queue`
- `LIVE_TRADING_ARMED=false`
- `AUTO_TRADING_ENABLED=false`
- `LEGACY_CONTROL_API_ENABLED=false`
- `TRUSTED_HOSTS=<netlify-domain>,<space-host>`
- `TELEGRAM_*` (only if notifications are needed)
- Do **not** set MT5 broker credentials in the Space.

### 12.4 Operational checks

- `GET /health` returns 200 without MetaTrader5 installed.
- Logs show `RLS guard: role=beacon_app superuser=False bypassrls=False` and no guard errors.
- No migration runs on startup.
- No background trading loop starts.
- Outbound TLS to the Supabase pooler works; if not, stop and revisit the topology.
- The Space sleeps: an uptime monitor should alert on cold starts, and no trading logic depends on it.

### 12.5 Private Space decision

If the Space is private, a plain Netlify redirect cannot fetch it. Options:

1. **Netlify Edge Function proxy** that adds `Authorization: Bearer <HF_TOKEN>` server-side and forwards cookies/body. This is the recommended private option, at the cost of an Edge Function.
2. Keep the staging Space public, rely on app auth, disable registration, and restrict admin bootstrap. Acceptable only for short-lived staging.
3. Put the web tier on a host with built-in access control for production.

Record the decision; do not silently leave a private Space behind a broken proxy.

---

## 13. Netlify runbook

### 13.1 `netlify.toml` (Phase 1 sketch)

```toml
[build]
  publish = "dist"
  command = "mkdir -p dist/static && cp -r app/static/. dist/static/"

[[redirects]]
  from = "/api/*"
  to = "https://<space-host>/api/:splat"
  status = 200
  force = true

[[redirects]]
  from = "/*"
  to = "https://<space-host>/:splat"
  status = 200
  force = false

[[headers]]
  for = "/static/*"
  [headers.values]
    Cache-Control = "public, max-age=3600, must-revalidate"

[[headers]]
  for = "/*"
  [headers.values]
    X-Frame-Options = "DENY"
    X-Content-Type-Options = "nosniff"
    Referrer-Policy = "strict-origin-when-cross-origin"
    Permissions-Policy = "camera=(), microphone=(), geolocation=()"
```

Existing files in `dist` are served before the catch-all proxy; `/static/*` is cached at the edge, while HTML and API requests are proxied.

### 13.2 Smoke tests through Netlify

- `GET /health` → 200.
- `POST /api/auth/login` (or the current login route) → `Set-Cookie` is accepted; the cookie is first-party for the Netlify origin.
- A CSRF-protected write succeeds with the token returned by the login/session endpoint.
- `GET /` renders the dashboard shell; `/static/css/*` is served by Netlify (check the `server`/cache headers).
- Logout clears the cookie.
- A deliberately long request documents the proxy timeout; convert it to an async job if needed.
- No CORS errors in the browser console; if direct API calls are added later, revisit `SameSite`/CORS together.

### 13.3 Deployment contexts

- Production context: production Netlify site + production Space.
- Deploy previews/branch deploys: staging Space only.
- Keep `TRUSTED_HOSTS` aligned with each context; a wrong host yields 400s.
- Custom domain + TLS; HSTS after the domain is stable.

---

## 14. GitHub runbook

### 14.1 Branches and protection

- `production-readiness` is the release branch and default branch.
- `master` is a historical branch; decide whether to merge it forward or archive it. Do not let two branches diverge silently.
- Protect the release branch: PR required, review required, status checks required, linear history, no force pushes, include administrators.
- Tag milestones only after the corresponding gate is accepted; a tag alone is not acceptance.

### 14.2 Workflows

1. **`ci.yml`** — triggers on `production-readiness` and PRs; jobs:
   - lint/typecheck (keep advisory until the baseline is clean);
   - SQLite suite;
   - PostgreSQL suite with role bootstrap, migration as migrator, tests as `beacon_app`;
   - worker lease/fencing suite.
2. **`deploy-staging.yml`** — on push to `production-readiness` (or manual):
   - run tests;
   - `alembic upgrade head` with `MIGRATION_DATABASE_URL`;
   - sync the repo to the HF Space (Docker rebuild);
   - poll `/health` and fail on non-200;
   - trigger Netlify deploy or rely on its Git integration;
   - smoke login/CSRF/tenant checks.
3. **`backup.yml`** — nightly encrypted `pg_dump` to a private bucket; alert on failure.
4. **`keepalive.yml`** (optional) — only if a warm Space is required for the UI; never for trading correctness.

### 14.3 Secrets and environments

- Use GitHub Environments `staging` and `production`; production requires a reviewer.
- Store `HF_TOKEN`, `NETLIFY_AUTH_TOKEN`, `MIGRATION_DATABASE_URL`, `SUPABASE_ACCESS_TOKEN`, and backup credentials as environment secrets.
- Do not put `DATABASE_URL` in workflow logs; pass it via env and rely on GitHub's masking.
- Public repo: Actions artifacts are public. No dumps. If a debug artifact is needed, keep it short-lived and non-sensitive.

### 14.4 Versioning and rollback

- Build and optionally push an image to GHCR for rollback; HF rebuilds from the tagged commit.
- Rollback = redeploy the previous tag + run the matching migration state. Expand/contract migrations so the previous app version can run during rollback.
- Record the deployed commit/tag in the staging smoke output and `AUDIT_MEMORY.md`.

---

## 15. Windows execution host runbook

### 15.1 Host setup

- Windows 10/11 or Windows Server, stable network, UPS if possible.
- MT5 terminal installed; each broker/account logged in; terminal path matches `MT5_TERMINAL_PATH`.
- Python 3.12 venv; `pip install -r requirements.txt` (the marker installs MetaTrader5 on Windows).
- Copy the repo at the deployed tag; do not run from a developer working tree.

### 15.2 Configuration

- `DATABASE_URL` = Supabase `beacon_app` session pooler URL, TLS required.
- `MT5_EXECUTION_MODE=queue`
- `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`
- `MT5_PROFILE_ENCRYPTION_KEY`, broker credentials, `TELEGRAM_*` as needed.
- `ENVIRONMENT=production`, `LIVE_TRADING_ARMED=false` until P5.

### 15.3 Process management

- One process per tenant/profile:
  `python -m app.mt5_worker --tenant <tenant-id> --profile <profile-id>`
- Run under NSSM or Task Scheduler with restart-on-failure, a dedicated service account, and log rotation.
- Worker ID must be stable enough for diagnostics but unique per process; the code generates a host/pid/uuid value by default.
- Graceful stop: allow the current job to finish or release the lease; never kill mid-execution without a lease expiry plan.

### 15.4 Network and security

- Outbound 443/5432 (or the pooler port) only; no inbound RDP from the internet.
- Windows firewall restricted; keep the host patched; use a dedicated user.
- Broker credentials only on this host; never in the web tier.
- If Supabase network restrictions are available on the plan, allowlist the worker egress IP.

### 15.5 Verification

- Lease row exists and heartbeats.
- A dry-run/test job is claimed once; a second worker cannot claim it.
- Killing the worker lets the lease expire; another worker can claim after expiry, with fencing rejecting the old token.
- No duplicate execution after restart.

---

## 16. Security model

| Area | Control |
|---|---|
| User identity | Existing app sessions, scrypt passwords, HttpOnly cookie, CSRF HMAC; Supabase Auth disabled |
| Tenant isolation | `beacon_app` `NOBYPASSRLS`; `SET LOCAL app.tenant_id` per transaction; `ENABLE` + `FORCE` RLS; guard manifest |
| Worker isolation | One process per tenant/profile; tenant-bound session; lease + fencing; no account switching |
| Transport | TLS everywhere: Netlify HTTPS, HF HTTPS, Supabase `sslmode=require`, worker outbound TLS |
| Secrets | Platform secret stores; least privilege; rotation; no secrets in Git/frontend/artifacts |
| Public surface | No signup; no legacy control API in production; Data API/Auth disabled; admin bootstrap explicit |
| Cookies/CSRF | First-party via Netlify proxy; `Secure`, `HttpOnly`, `SameSite=Lax`; CSRF HMAC with a stable 32+ char key |
| Backups | Encrypted at rest and in transit; private bucket; restore drills |
| Audit | Tenant audit events; deployment/secret/restore records; CI deploy logs |
| Incident response | Rotate, revoke sessions, redeploy tagged commit, restore from backup, record in `AUDIT_MEMORY.md` |

**If the Netlify proxy is bypassed** (direct API calls from another origin), the cookie model changes: `SameSite=None; Secure`, explicit CORS allowlist, and CSRF still required. Do not mix both models without tests.

---

## 17. Observability and SLOs

- **Health:** `GET /health` on the Space, checked every minute by an external monitor; alert after 3 consecutive failures.
- **Web:** Sentry (or equivalent) for exceptions; structured request logs; alert on 5xx rate and auth-failure spikes.
- **Database:** Supabase metrics for connections, CPU, disk, slow queries; alert on connection saturation and disk > 80%.
- **Worker:** heartbeat age, claim age, job backlog, lease expiry count, MT5 terminal state; alert if heartbeat is stale or the backlog grows.
- **Backups:** alert on failed/missing nightly dump.
- **SLO (staging):** best-effort availability; cold starts acceptable. Production targets are set only after the production host decision (P5).

---

## 18. Backup and disaster recovery

- **Supabase backups:** enable the plan's daily backups/PITR; verify retention.
- **Independent logical backup:** nightly `pg_dump` (custom format), encrypt with age/GPG, upload to a private Supabase Storage bucket or external S3. Retention: 30 daily, 12 monthly (adjust to policy).
- **Restore drill:** quarterly restore into a separate Supabase project, run migrations/guard checks, record in `restore_drill_records`; do not restore over production.
- **Targets:** RPO 24h on free/basic, ≤15m with PITR; RTO 4h for staging, tighter for production once defined.
- **Worker recovery:** standby Windows host; leases prevent double execution; document manual failover.
- **Secret recovery:** break-glass procedure for the Fernet key and CSRF key; rotating either has data/session consequences—document them.

---

## 19. Cost sketch (verify current pricing)

| Item | Staging | Production |
|---|---|---|
| GitHub | Free | Free/Team as needed |
| Supabase | Free (pauses on inactivity) | Pro or higher (backups/PITR, no pause) |
| Netlify | Free | Pro if traffic/team requires |
| HF Spaces | Free CPU (sleeps) | Paid/private or move to a container host |
| Windows host | Existing desktop | Windows VPS (~$20–60/mo) + MT5/broker requirements |
| Monitoring | Free tier | Paid uptime/Sentry optional |

Treat this as a planning range, not a quote. Verify limits, ToS, and overage pricing before launch.

---

## 20. Risks and open decisions

| Risk | Impact | Mitigation |
|---|---|---|
| `old env.txt` in public history | Old values are reported dead; residual risk if any value was reused | Keep values retired; remove file; optional history purge; secret scanning |
| HF Space cannot reach Supabase 5432/6543 | Web tier cannot start | Spike first; if blocked, use a container host or an HTTPS data proxy |
| HF Spaces sleeps / ToS | UI outages; commercial-use uncertainty | Staging only; production host decision at P5 |
| Supabase pooler/GUC mismatch | RLS silently ineffective or refresh errors | Session pooler; integration tests as `beacon_app`; guard manifest |
| Concurrent startup migrations | Schema races, failed deploys | `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`; CI migration job |
| Netlify proxy timeout | Long requests fail | Async jobs; direct-to-Space only for non-cookie operations if needed |
| Private Space + proxy auth | 401s or token leakage | Edge Function with server-side token, or public staging with auth only |
| Public repo + artifacts | Secret/data leakage | No dumps in artifacts; masking; secret scanning |
| Windows worker single point of failure | Execution outage | Standby host; lease expiry; alerting |
| Migration 19–23 defects | Bad backfill/rollback | Repaired at `ff607a4`; keep up/down tests on Supabase before production |

### Decisions needed from the project owner

1. **HF production role:** staging/demo only (recommended) or production web tier? If production, confirm ToS/SLA and private Space budget.
2. **Private Space now?** If yes, approve the Netlify Edge Function proxy with an HF token; if no, accept a public staging Space with app auth and no signup.
3. **Supabase region and plan:** choose the region closest to the worker/users; Free for staging, paid for production.
4. **Custom domains:** `app.<domain>` for Netlify; optional `api.<domain>` for direct Space access (not required for workers).
5. **History purge:** approve the `old env.txt` history rewrite/force-push (optional now that the owner reports the values dead), or accept that the file remains in history with dead values.
6. **Windows host:** existing desktop or a dedicated Windows VPS; who operates it and how it is patched.
7. **Scheduler:** Supabase `pg_cron` command enqueue (recommended) or an external HTTP scheduler.
8. **Supabase Auth:** confirm it stays disabled for P1–P2; revisit at P3 only with a migration plan.
9. **ML artifacts:** disable cloud ML in staging or approve a private Supabase Storage bucket.

---

## 21. Immediate next actions

1. Keep the `old env.txt` values retired (owner reports them dead as of 2026-12-10); do not reuse or print them.
2. Approve or defer the history purge; remove the file from the current tree either way.
3. Create the Supabase staging project; run the bootstrap script; store `beacon_app`/`beacon_migrator` URLs as secrets.
4. Run `alembic upgrade head` as `beacon_migrator` against Supabase; confirm the head is `20261202_000023` and migration 20 succeeds.
5. Add the Dockerfile and the Linux MetaTrader5 marker; build the Space; confirm `/health` without MT5.
6. Spike outbound Supabase connectivity from the Space before building Netlify around it.
7. P1 code fixes are complete (`06ad5fc`–`274457c`; CI run `48765508488`); the P2 repair is complete at `ff607a4` (CI run `48770689333`). Reproduce them on staging rather than re-implementing.
8. CI already runs on `production-readiness` with role bootstrap and asserts `beacon_app`; keep the required checks green before merge.
9. Stand up Netlify in front of the staging Space; verify login, CSRF, and cookies through the proxy.
10. Connect one Windows worker in queue mode with a test tenant/profile; verify lease/fencing with a forced restart.
11. Add the nightly encrypted backup and run a restore drill into a separate project.
12. Update `PRODUCTION_READINESS_PLAN.md`, `AUDIT_MEMORY.md`, and `MEMORY.md` with links to the staging runs; do not mark the managed environment green until that evidence is attached (P1/P2 CI-local evidence is already recorded at `ff607a4`).

---

## 22. Definition of done for this plan

- Owner-confirmed dead values stay retired; `old env.txt` out of the current tree; purge decision recorded.
- Supabase staging runs migration head with `beacon_migrator`; app/worker connect as `beacon_app`; guard passes.
- P1 exit gate green in CI and on staging: non-superuser PG suite, worker fencing, no post-commit refresh, no double claim.
- HF Space runs the FastAPI app on Linux without MT5, no startup migrations, no in-process trading loop, `/health` green.
- Netlify serves the app same-origin; login, CSRF writes, cookies, and logout verified; no secrets in the build.
- One Windows worker processes queued jobs with lease/fencing; live trading remains off.
- Backups encrypted; restore drill recorded; monitoring alerts on Space/worker/DB failure.
- P3–P5 remain open and the managed Supabase/HF/Netlify environment is not yet verified; nothing in this plan is described as production-ready before its gate passes.

---

**Related documents:** [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md), [`AUDIT_MEMORY.md`](AUDIT_MEMORY.md), [`SAAS_SECURITY.md`](SAAS_SECURITY.md), [`DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md), [`ARCHITECTURE.md`](ARCHITECTURE.md).
