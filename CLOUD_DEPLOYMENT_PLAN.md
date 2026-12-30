# Beacon V4 — Cloud Deployment and Delivery Plan

> **OBSOLETE PLAN (reconciled 2026-12-30 against `production-readiness` @ `a374e29`).** This document is a historical design record and no longer matches the current code and configuration. **For live deployment and publishing, use [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md).**
>
> **Progressed state:** the stack it describes is now partly built. `Dockerfile`, `compose.yaml`, and `docker/entrypoint.py` exist (portable web image). `fly.toml` defines the live web tier (Fly.io `beacon-go4wealth`, region `fra`, one Machine, `--ha=false`, `/health`). `netlify.toml` and `tools/netlify_build.py` publish the Netlify front door (`beacon.go4wealth.org`). `deploy/supabase/bootstrap.sql` and `deploy/postgres/roles.sql` create `beacon_migrator`/`beacon_app`. CI runs SQLite, PostgreSQL RLS/worker, and Docker build jobs, but **there is no automatic deploy job**. Migration head is `20261230_000068_billing_webhook_rls` (71 migrations). Hugging Face Spaces is removed. The managed Supabase validation of the P1/P2 gates is still pending per the project records. Live trading and public signup remain off. See `LIVE_DEPLOYMENT.md` for verified commands and env values.

**Status (historical):** Proposed — **not implemented** beyond the files listed in section 12. No production gate is marked complete by this document.
**Created:** 2026-12-10 · **Revised:** 2026-12-13 (Hugging Face removed)
**Target stack:** GitHub (source + CI/CD), Supabase (managed PostgreSQL), a container host you control (web/API tier, built from this repo's `Dockerfile`), Netlify (public front door + static assets), and a Windows execution host for MetaTrader 5.
**Baseline:** `production-readiness` @ `12f56c0`; migration head `20261212_000026`; SQLite suite `328 passed, 17 skipped`.
**Authoritative gates:** [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md) P0–P5 and the verifications in [`AUDIT_MEMORY.md`](AUDIT_MEMORY.md). This plan maps those gates onto the cloud stack. It does not replace them, relax them, or mark the managed environment as verified.

> **Read this first:** P0, P1, and P2 passed on CI/local evidence, and P3 is built locally. None of it has run against a managed Supabase project or a public host yet. This plan exists to reproduce P1/P2 on managed infrastructure, then carry P4–P5 forward. Live trading and public signup stay disabled throughout.

> **2026-12-13 scale note:** the long-run choice and the Netlify removal are recorded in [`SCALE_GROWTH_PLAN.md`](SCALE_GROWTH_PLAN.md). In short: keep Supabase, and replace Netlify with Cloudflare in front of the container host, because Netlify meters proxied API traffic as bandwidth and our cookies need one origin. Netlify stays in this plan as the **current** front door until removal step N4; the preferred end state is one hostname on the container.

> **2026-12-14 web host: Fly.io, not Render.** [`fly.toml`](fly.toml) is the container host config. It builds the repo `Dockerfile`, uses `$PORT`, checks `/health`, and sets the production values the app demands at startup (secure cookie, CSRF key of 32+ characters, queued MT5 execution, `LEGACY_CONTROL_API_ENABLED=false` — it defaults to **true**, so a production deploy fails at startup without it — and no migrations from the web role). The four secrets are set with `fly secrets set`.
>
> Why the change: cost and sleep. A 512 MB Machine costs **$4.26/month** in Frankfurt, and the Free plan includes **$5 of use a month**, so one Machine costs **$0**. Render charges **$7/month** (`starter`) for a service that never sleeps, and its free plan sleeps after 15 idle minutes, which breaks login latency and the background loops. Fly runs in **Frankfurt (`fra`)**, a short hop from the Supabase project in Ireland. Amsterdam (`ams`) is **deprecated**: `fly deploy` there fails with "Region ams is deprecated and cannot have new resources provisioned". Nothing in the app is Fly-specific: the same image runs on Render, Railway or a VPS.
>
> **One Machine only.** `fly deploy` starts **two** Machines by default, which costs about **$7.66/month** and breaks the $5 allowance. Always deploy with `fly deploy --ha=false`, and run `fly machines list` to confirm one. Fly bills **the whole month** as soon as use passes $5, so a few cents over is not a few cents.

> **2026-12-13 change:** Hugging Face Spaces is **removed** from the target stack. [`PORTABILITY_PLAN.md`](PORTABILITY_PLAN.md) now ships a `Dockerfile` and `compose.yaml`, so the web/API tier is a plain Linux container that runs on any host with a container runtime. That removes the reason for HF (a demo-tier, sleeping host) and lets you pick a host with a real SLA. Netlify stays as the public front door, and Supabase stays as the database.

---

## 0. Repository hygiene (non-blocking)

`old env.txt` was tracked in the public repository since `ee0e5cc` and is now removed from the tree with an exact ignore rule. **The project owner confirmed on 2026-12-10 that its values are dead.** Do not reuse them, and do not print or copy them.

Remaining hygiene work:

1. Keep the values retired; do not restore them later.
2. Decide whether to purge the file from Git history. A purge rewrites every commit, tag, and clone, and needs explicit approval plus a coordinated force-push. It is optional defense-in-depth now that the values are dead.
3. Enable GitHub secret scanning and push protection for the repository.
4. Check Actions logs/artifacts and forks for copies of the file.

This is workstream **W0**. It is **non-blocking**.

---

## 1. Decisions at a glance

| Workload | Platform | Decision | Hard constraint |
|---|---|---|---|
| Source, reviews, CI/CD | GitHub | `production-readiness` is the release branch; PR + required checks | Public repo: never store database dumps or secrets in artifacts |
| Relational database | Supabase | Managed PostgreSQL with two custom roles: `beacon_migrator` and `beacon_app` (`NOBYPASSRLS`) | Runtime connects over TLS through the session pooler; migrations run separately |
| Web/API tier | Container host you control (any provider: Fly.io, Railway, Render, a small VPS) | Run this repo's `Dockerfile` image, built in CI and pulled by tag. The image listens on `PORT` (default 7860), so any host port works | Linux container; MetaTrader5 is Windows-only and must not be imported there |
| Web front door + static assets | Netlify | Serve `/static/*` from the edge and proxy everything else to the web tier, so cookies stay first-party | Netlify is not a Python host; long requests need async endpoints |
| MT5 execution | Windows host (existing desktop or Windows VPS) | One `python -m app.mt5_worker` process per tenant/profile | Must remain Windows |
| Scheduling | Database + worker | Enqueue tenant commands with Supabase `pg_cron` (or an external scheduler); the worker consumes them | No trading-critical loop in the web tier |
| Object storage | Supabase Storage (later, optional) | Private bucket for ML artifacts if cloud ML is enabled | Never expose the service-role key to Netlify or the browser |
| Identity | Existing app auth | Keep the session + CSRF model; **do not enable Supabase Auth** | Avoid two identity systems |
| Observability | Host logs + Supabase metrics + Sentry + uptime checks | Web tier logs, Supabase metrics, worker heartbeat table, external uptime monitor | The plan must not assume a sleeping or scale-to-zero host for trading logic |

---

## 2. Non-negotiable constraints

1. **MetaTrader5 is Windows-only.** The Python package and terminal cannot run in a Linux container. The web/API tier runs in the container; the execution worker does not.
2. **The web tier must be a host with a real uptime story.** Do not use a scale-to-zero or sleep-on-idle plan for the API. Cold starts break login latency and proxy timeouts.
3. **Supabase is the database, not the identity provider.** Keep `CurrentPrincipal` + HttpOnly cookie + CSRF. Disable Supabase Auth and the Data API for this project.
4. **Netlify is a front door, not an app host.** It serves static files and proxies HTML/API to the web tier so cookies stay first-party. A full SPA rewrite is a P4/PWA workstream.
5. **One migration owner.** Cloud runtime sets `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`; CI runs Alembic as `beacon_migrator` before deploying. No app instance or worker migrates on boot.
6. **No live trading, no public signup, no PWA installability** until the P5 gates pass.
7. **Secrets live only in platform secret stores.** No secrets in Git, Netlify build output, container build layers, browser bundles, logs, or GitHub artifacts.
8. **P1 must be proven as `beacon_app`.** A passing run as `postgres`/owner is not RLS evidence. CI and staging must assert `current_user = beacon_app` and `rolbypassrls = false`.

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
                        │ Container host (Dockerfile)  │
                        │ FastAPI app.main:app $PORT   │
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

GitHub: source, PR checks, Alembic job, image build to GHCR, backups, tags
```

**Why this split:** the web tier is stateless and replaceable; the database enforces tenant isolation; the execution plane is the only place with MT5 and broker credentials; the edge keeps cookies first-party and caches static assets.

---

## 4. Environment matrix

| Concern | Local / desktop | CI | Staging | Production (target) |
|---|---|---|---|---|
| Database | SQLite (`beacon.db`) | PostgreSQL 16 container with both roles | Supabase project (staging) | Supabase project (production, paid plan) |
| Web/API | `uvicorn app.main:app` or `compose.yaml` | Tests + image build | Container host, image tag | Container host(s) with SLA, same image |
| Frontend | FastAPI-served templates/static | None | Netlify site + proxy | Netlify site + custom domain |
| MT5 worker | Direct mode or local worker | Not run | Windows host, queue mode | One or more Windows hosts, queue mode |
| Scheduler | In-process loop for dev | None | `pg_cron` enqueue; worker consumes | Same, with alerting |
| Migrations | `alembic upgrade head` | `beacon_migrator` | CI job before deploy | CI job with approval |
| Live trading | Off | Off | Off | Off until P5 |
| Public signup | Off | Off | Off | Off until P5 |
| Secrets | `.env` (ignored) | GitHub secrets | GitHub + host + Netlify + Supabase secret stores | Platform secret stores + rotation |

---

## 5. Platform contracts and limits

### 5.1 GitHub

- `production-readiness` is the release branch; `master` is stale. CI already triggers on `production-readiness`, `main`, `master`, and `develop`.
- Use PRs with required checks: lint, SQLite suite, PostgreSQL non-superuser suite, worker-fencing suite.
- Protect `production-readiness`: PR required, review required, required status checks, no force pushes, include administrators.
- Public repository: Actions artifacts and logs are public. **Never** upload database dumps, `.env` files, decrypted backups, or customer data. Use a private bucket.
- Use GitHub Environments (`staging`, `production`) with required reviewers. Keep `NETLIFY_AUTH_TOKEN`, `SUPABASE_ACCESS_TOKEN`, `MIGRATION_DATABASE_URL`, and the host deploy token in environment secrets.
- Milestone tags record commits, not accepted gates. `AUDIT_MEMORY.md` remains the acceptance record.

### 5.2 Supabase

- Managed PostgreSQL. Confirm the project's PostgreSQL version and extensions before relying on them.
- Create `beacon_migrator` (DDL, `BYPASSRLS` when permitted) and `beacon_app` (DML only, `NOBYPASSRLS`). Migration 20 creates policies `TO beacon_app`, so the role must exist **before** `alembic upgrade head`.
- Use [`deploy/supabase/bootstrap.sql`](deploy/supabase/bootstrap.sql). It is idempotent, works in the Supabase SQL editor (no psql meta-commands), takes passwords from session settings instead of the file, and does not hardcode a database name.
- If the project owner cannot grant `BYPASSRLS`, run migrations as the project owner and treat `beacon_migrator` as optional. The app role must still be `NOBYPASSRLS`, and the tests must still run as it.
- Default privileges must include `FOR ROLE beacon_migrator`, because migrations create tables as the migrator. The bootstrap script does this.
- Use the **session pooler** for the app and worker (`aws-<n>-<region>.pooler.supabase.com:5432`, user `beacon_app.<project-ref>`) so `SET LOCAL app.tenant_id` and prepared statements behave predictably. Do not use the transaction pooler (6543) for this app.
- Prefer the pooler over direct `db.<ref>.supabase.co` connections: direct connections may be IPv6-only without the IPv4 add-on.
- Disable the Data API (PostgREST) and Supabase Auth signups. Revoke `anon`/`authenticated` on application tables. The bootstrap script revokes them.
- Free projects pause after inactivity. Staging can accept that; production needs a plan with backups and no surprise pauses.
- Backups: confirm retention/PITR. A nightly logical dump is still required (section 17).
- Connection budget: keep the app pool small (5–10) and below the plan's limit. The web tier, each worker, and the migration job all count.

### 5.3 Web/API tier (container host)

The repo now has a production-shaped image:

- `Dockerfile`: Python 3.12 slim, installs `requirements.txt` (the MetaTrader5 marker skips it on Linux), and runs as the non-root user `beacon` (uid 10001).
- `docker/entrypoint.py`: reads `PORT` (default 7860) and starts `uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers`. Set `PORT` to whatever the host gives you. Nothing is fixed to 7860 except the default.
- The `HEALTHCHECK` calls `/health` on the same `PORT`, so it stays correct when the port changes.
- `compose.yaml`: local two-service run (`web` + `postgres:16`) for testing. `APP_PORT` is the container port, `WEB_PORT` is the port on your machine.
- CI builds the image on every push to `production-readiness` (`build` job, Buildx). The next step is to push it to GHCR so a host can pull a tag instead of building from source.

Host rules:

- One container, one process. No trading loop, no startup migration, no cron inside the web tier.
- Set `PORT` from the host's rule (Render and Railway set it for you; Fly.io and a VPS usually want a fixed port). Do not change the image to change the port.
- `ENVIRONMENT=production`, `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`.
- `TRUSTED_HOSTS` must include the Netlify domain and the host's own hostname. A wrong value returns 400 on every proxied request.
- The container must reach the Supabase session pooler on 5432 over TLS. **Prove this before wiring Netlify**: start the image with the staging `DATABASE_URL` and check `/health` plus one login.
- Health checks: use `GET /health`; alert after 3 consecutive failures. If the host supports rolling deploys, require health before traffic.
- ML artifacts currently write to local disk. On an ephemeral filesystem, either disable cloud ML in staging or move artifacts to a private Supabase Storage bucket in P4.
- Pick a region close to the Supabase project and the worker, so login and queue latency stay low.

### 5.4 Netlify

- Phase 1 serves `app/static/*` from the edge and proxies HTML/API to the web tier, so the browser only sees the Netlify origin. The `HttpOnly`, `Secure`, `SameSite=Lax` cookie and CSRF HMAC keep working with no CORS change.
- Config lives in [`netlify.toml`](netlify.toml) and is built by [`tools/netlify_build.py`](tools/netlify_build.py), which copies `app/static` into `dist/` and writes `_redirects`/`_headers` from the `WEB_TIER_ORIGIN` environment variable. Netlify's TOML cannot inject environment values into redirect rules, so the build script writes them.
- The proxy has a request timeout (historically ~26 seconds). Long backtests, ML training, and bulk exports must be asynchronous jobs.
- Cache: `no-store` for HTML and `/api/*`; short-lived caching for `/static/*` until filenames are content-hashed.
- Headers: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, and a report-only CSP first. A strict CSP needs nonces/hashes and belongs with the P4 template cleanup.
- Deploy previews must point at the staging web tier, never production. Use deploy contexts and per-context `WEB_TIER_ORIGIN`; the file default applies only while no staging host exists.
- No secrets in the Netlify build. The build script only reads the upstream URL, which is public information.
- Custom domain + automatic TLS. Enable HSTS only after the domain is stable.

### 5.5 Windows execution plane

- MT5 terminal installed and logged in; one worker process per tenant/profile; never switch broker accounts in-process.
- Worker connects outbound to Supabase over TLS. No inbound ports, no public worker URL.
- `python -m app.mt5_worker --tenant-id <tenant-id> --profile-id <profile-id>`; service wrapper (NSSM or Task Scheduler) with restart and log rotation.
- Worker uses the `beacon_app` role, not the migrator and not the project owner.
- Queue mode is mandatory in production (`MT5_EXECUTION_MODE=queue`); `validate_saas_configuration` enforces this.
- Lease heartbeat and fencing tokens prevent double execution. One process per tenant/profile keeps the tenant GUC honest.
- Updates: stop worker, deploy the tagged commit, restart; jobs stay queued.

### 5.6 Scheduling

- Do not use the web tier's in-process `asyncio` loop for trading cycles. It duplicates if the host scales and dies if the host restarts.
- Preferred: `pg_cron` inserts `tenant_commands` rows on a schedule; the Windows worker processes them.
- Fallback: an external scheduler calls a signed, idempotent endpoint with a dedicated secret and rate limits. Do not expose a public "run cycle" endpoint.

---

## 6. Workstreams

### W0 — Repository hygiene (non-blocking)

- Keep the retired values retired; the file is out of the tree.
- Decide on the history purge and record the decision.
- Enable secret scanning/push protection; review Actions logs and forks.
- **Acceptance:** values stay retired; file absent from the tree; purge decision recorded.

### W1 — Supabase foundation

- Create the staging project in the region closest to the worker/users.
- Run `deploy/supabase/bootstrap.sql` (section 11).
- Prove `alembic upgrade head` runs as `beacon_migrator` from a clean database.
- Store session-pooler URLs for `beacon_app` and `beacon_migrator` as secrets.
- Disable Data API/Auth surface; revoke `anon`/`authenticated`.
- **Acceptance:** `SELECT current_user` is `beacon_app`; `rolbypassrls=false`; tenant tables have `ENABLE` + `FORCE` RLS and a policy for `beacon_app`; head is `20261212_000026` or later.

### W2 — Application portability (done)

- `Dockerfile`, `compose.yaml`, `.dockerignore`, `docker/entrypoint.py`, Windows-only MetaTrader5 marker, `/health` without MT5, no startup migration in cloud config, queue mode in the production template.
- The image is host-neutral: it reads `PORT`, runs as a non-root user, needs no host path, and has no host config baked in. Proved on 2026-12-13 by running it on port 8080 and getting `{"status":"ok"}` from `/health`.
- **Status:** built and tested locally; CI `build` job verifies the image builds on `production-readiness`.
- **Remaining:** push the image to GHCR with a tag, and run one container against Supabase staging.

### W3 — P1 code correctness (the actual gate)

Detailed in section 7. Acceptance is the P1 exit gate in `PRODUCTION_READINESS_PLAN.md`, run against Supabase as `beacon_app`.

### W4 — CI/CD on GitHub

- Keep the real-branch triggers; they already include `production-readiness`.
- Keep role provisioning in the PostgreSQL test jobs; migrations as migrator, tests as `beacon_app`.
- Add a deploy workflow: tests → Alembic as migrator → build and push image to GHCR → tell the host to pull the tag → poll `/health` → smoke login/CSRF/tenant checks → trigger the Netlify deploy.
- Add an encrypted nightly backup workflow (section 17).
- Add branch protection and Environments with required reviewers.
- **Acceptance:** a PR to `production-readiness` runs lint + SQLite + non-superuser PostgreSQL + worker tests; a failing RLS test blocks merge; a staging deploy is reproducible from a tag.

### W5 — Netlify front door

- Create the Netlify site from this repo. Set `WEB_TIER_ORIGIN` per deploy context (staging vs production).
- Deploy with `netlify.toml`; confirm `dist/` contains `static/`, `_redirects`, and `_headers`.
- Verify login, CSRF writes, cookies, logout, and one long request through the proxy.
- **Acceptance:** the app is usable at the Netlify URL; the cookie is first-party; CSRF writes succeed; no mixed content or CORS errors.

### W6 — Windows execution plane

- Prepare the host, MT5 terminal, Python venv, and service wrapper.
- Configure `beacon_app` access, queue mode, worker env.
- Register one worker per tenant/profile; verify lease heartbeat and fencing.
- **Acceptance:** a queued test job is claimed once, runs in dry-run/safe mode, and no duplicate claim is possible after a forced restart.

### W7 — Operations, backup, and observability

- Uptime checks on `/health`; alerts to Telegram/email.
- Sentry (or equivalent) for the web tier and worker.
- Supabase connection/metrics dashboards; alert on connection saturation.
- Nightly encrypted logical backup; quarterly restore drill into staging; record in `restore_drill_records`.
- Secret rotation runbook and incident checklist.
- **Acceptance:** restore drill passes; alerts fire on a killed container/worker; backup failure alerts.

---

## 7. P1 implementation detail (status)

This was the first real gate and it is closed on CI/local evidence. Keep the acceptance list as the staging checklist:

- `pytest tests/test_postgres_rls.py tests/test_worker_leases.py` passes as `beacon_app`;
- migration 20 succeeds after role bootstrap;
- the startup guard passes in production mode;
- claim/lease tests show no post-commit refresh and no double claim;
- CI cannot pass these jobs as `postgres` or any `BYPASSRLS` role.

On staging, add: `SELECT current_user, rolbypassrls FROM pg_roles WHERE rolname = current_user;` returning `beacon_app | false`, and a two-tenant probe through the Netlify URL.

---

## 8. P2–P5 mapping to the cloud stack

| Gate | Current state | Cloud-specific work | Exit evidence |
|---|---|---|---|
| P2 | Code complete; re-run locally on PostgreSQL 16 (17 passed) on 2026-12-13 | Run up/down against Supabase staging as `beacon_migrator`; two-tenant checks as `beacon_app` | Two-tenant staging matrix; no platform records in tenant responses; up/down green on Supabase |
| P3 | Built locally (privacy export/delete, entitlements, password reset, invites, audit search); 8 tests pass | Decide whether Supabase Storage is used for export artifacts; set `SAAS_REGISTRATION_INVITE_REQUIRED` in staging; wire `password_reset_deliver` to a real mailer | Privacy export/delete on staging; entitlement denied/allowed; reset and invite flows through Netlify |
| P4 | Duplicate `app/config.py`/`app/models.py`; oversized `main.py`, `trading.py`, `pro_analysis.py`; advisory 564-finding Ruff baseline | Reduce facades; content-hash static assets for long cache; optional SPA/PWA | Size targets; no behavior change |
| P5 | Release gates unchecked | Branch protection, staging deploy, two-context browser smoke through Netlify, restore drill, secret rotation drill | All release-gate checkboxes with links to runs |

---

## 9. Delivery sequence

### Phase 0 — Accounts and secrets (blocking, 1–2 days)

1. W0 hygiene decision.
2. Create the Supabase staging project; run the bootstrap script; store the two pooler URLs.
3. Choose the container host; add its deploy token.
4. Create the Netlify site; set `WEB_TIER_ORIGIN` for staging.
5. Prove the container reaches the Supabase pooler.

**Exit:** Supabase reachable, container healthy, Netlify proxies to it, secrets stored.

### Phase 1 — Staging reproduction (the priority, ~3–5 days)

1. `alembic upgrade head` as `beacon_migrator` against Supabase staging.
2. Deploy the image; confirm `/health` and one login as `beacon_app`.
3. Reproduce the P1/P2 evidence; attach links to `AUDIT_MEMORY.md`.
4. Wire Netlify; verify login, CSRF, cookies, logout.
5. Connect one Windows worker in queue mode.

### Phase 2 — P4 cleanup, then P5 release gates

Config/model deduplication, facade reduction, static asset hardening; then branch protection, browser smoke, restore drill, rotation drill, go-live checklist.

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
| `SAAS_REGISTRATION_INVITE_REQUIRED` | `false` | `false` | `true` | `true` | Invite-only signups |
| `SAAS_COOKIE_SECURE` | `false` | `false` | `true` | `true` | Required in production |
| `SAAS_CSRF_SIGNING_KEY` | dev value | test value | 32+ chars | 32+ chars | Rotate with sessions |
| `MT5_PROFILE_ENCRYPTION_KEY` | dev value | test value | staging value | production value | Fernet; rotate deliberately |
| `MT5_EXECUTION_MODE` | `direct` | `direct` | `queue` | `queue` | Production requires queue |
| `LIVE_TRADING_ARMED` | `false` | `false` | `false` | `false` | Until P5 |
| `AUTO_TRADING_ENABLED` | `false` | `false` | `false` | `false` | Web tier never self-schedules |
| `LEGACY_CONTROL_API_ENABLED` | `true` | `false` | `false` | `false` | Fail closed |
| `TRUSTED_HOSTS` | local hosts | testserver | `beacon.go4wealth.org,beacon-go4wealth.fly.dev` | public domain + host hostname | Include both or every request 400s |
| `CORS_ALLOWED_ORIGINS` | empty | empty | empty (same-origin proxy) | empty | Only if bypassing the proxy |
| `CONTROL_API_KEY` | empty | test | staging secret | production secret | Not for tenant auth |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | optional | none | staging bot | production bot | Rotate the old token |
| `MT5_LOGIN` / `MT5_PASSWORD` / `MT5_SERVER` | local | none | worker only | worker only | Never in the container or Netlify |
| `WEB_TIER_ORIGIN` | n/a | n/a | `https://staging-host` | `https://api.your-domain` | Netlify build input; public URL only |
| `NETLIFY_AUTH_TOKEN` | n/a | deploy secret | n/a | n/a | Site-scoped |
| `SUPABASE_ACCESS_TOKEN` / project ref | n/a | migration/backup secret | n/a | n/a | Management API |
| `SENTRY_DSN` | optional | none | staging | production | Optional |

**Rule:** `MIGRATION_DATABASE_URL` is available only to the migration job. The web app and worker receive `DATABASE_URL` for `beacon_app`.

---

## 11. Supabase runbook

### 11.1 Bootstrap roles

Open the Supabase **SQL editor** and run this block first, in the same session as the script:

```sql
SET beacon.app_password = 'paste-a-long-random-password';
SET beacon.migrator_password = 'paste-another-long-random-password';
```

Then run [`deploy/supabase/bootstrap.sql`](deploy/supabase/bootstrap.sql) in the same editor session. The script:

- creates or updates `beacon_migrator` (DDL) and `beacon_app` (`NOBYPASSRLS`), using the session password settings;
- tries `BYPASSRLS` for the migrator and prints a notice if the project owner may not grant it;
- grants `CONNECT` on the current database, `USAGE`/`CREATE` on `public` for the migrator, `USAGE` only for the app;
- revokes `CREATE` on `public` from `beacon_app`;
- adds `ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator` for tables and sequences;
- revokes `anon`/`authenticated` access and their default privileges;
- verifies both roles and prints the result.

Because the passwords are read from session settings, the file stays safe to commit. If you close the editor, run the `SET` lines again.

**Order matters:** roles → migrations as `beacon_migrator` → verify. Migration 20 fails if `beacon_app` does not exist.

### 11.2 Connection rules

- App/worker: `postgresql+psycopg://beacon_app.<project-ref>:<password>@<pooler-host>:5432/postgres?sslmode=require`.
- Migrations: `beacon_migrator` through the same session pooler, or a direct connection if the environment has IPv6.
- Not the transaction pooler.
- `pool_pre_ping=True` is already set in `app/database.py`. Keep the pool at 5–10 for one small web tier; confirm the plan's connection limit.
- Long migrations may need a direct connection and a longer statement timeout.

### 11.2.1 Supabase specifics (seen on the first real deploy)

- Use the session pooler on port 5432. For the West EU Ireland project the host is
  `aws-1-eu-west-1.pooler.supabase.com`; `aws-0` resolves but answers
  "tenant/user not found".
- Supabase turns on row-level security for every new table in `public` through its
  `ensure_rls` event trigger. Tenant tables are fine, because their migrations add
  the forced policy. Global tables (tenants, app_users, plans, strategy_registry and
  the rest) get RLS with no policy, so `beacon_app` reads nothing and startup fails.
  Revision `20261214_000033_global_tables_rls` turns RLS off where no policy exists.
- `bootstrap.sql` grants `beacon_migrator` to the role that runs the script. The
  `ALTER DEFAULT PRIVILEGES FOR ROLE` block needs membership, and the Supabase
  `postgres` role is not a superuser.
- Run migrations with the migrator URL in `MIGRATION_DATABASE_URL`. `alembic.ini`
  must not pin a URL, or the run silently migrates the local SQLite file.

### 11.3 Verification and drift

```sql
SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;
SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
WHERE relname IN ('trades', 'mt5_execution_jobs', 'mt5_worker_leases') ORDER BY relname;
SELECT version_num FROM alembic_version;
```

- Compare the guard manifest to `pg_class`/`pg_policies`; the app test suite already fails on drift.
- Record the migration head and the bootstrap date in the deployment notes.

### 11.4 Backups

- Enable the plan's automated backups/PITR.
- Add an independent nightly `pg_dump` (section 17), encrypted before upload.
- Test a restore into a separate staging project; never restore over production.

---

## 12. Web tier and Netlify runbook

### 12.1 Build and run the image

```bash
docker build -t beacon-web:local .
# 7860 is only a default. Any port works, inside and outside the container.
docker run --rm -p 127.0.0.1:7860:8080 -e PORT=8080 --env-file .env.production beacon-web:local
curl -fsS http://127.0.0.1:7860/health
```

Expect `{"status":"ok", ...}` without MetaTrader5 installed. Then repeat with the staging `DATABASE_URL` to prove pooler connectivity.

CI already builds the image on `production-readiness`. To deploy by tag, add a GHCR push step and give the host a pull token.

### 12.1.1 Fly.io deploy

```bash
fly apps create beacon-go4wealth
fly secrets set DATABASE_URL='postgresql+psycopg://beacon_app.<project-ref>:<password>@aws-1-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require'
fly secrets set SAAS_CSRF_SIGNING_KEY='<32+ random characters>'
fly secrets set MT5_PROFILE_ENCRYPTION_KEY='<existing Fernet key>'
fly secrets set CONTROL_API_KEY='<random>'               # one call, or repeat
fly deploy --ha=false                                    # one Machine, not two
fly machines list                                        # expect exactly 1
fly logs                                                 # watch the first start
curl -fsS https://beacon-go4wealth.fly.dev/health
```

If a second Machine appears, run `fly scale count 1`. A second Machine doubles the bill to about $7.66/month and breaks the Free plan's $5.

- Copy `MT5_PROFILE_ENCRYPTION_KEY` from the old host. A new key cannot read saved broker passwords.
- `fly.toml` sets `auto_stop_machines = "off"`, so the Machine never sleeps. Do not change it: a cold start breaks login and stops the loops.
- One Machine is enough for this tier. Add a second region only after the database is closer to the users.
- Roll back with `fly releases` and `fly deploy --image <previous image>`.

### 12.2 Netlify site

1. Create the site from the GitHub repo. Build command and publish directory come from `netlify.toml`.
2. `netlify.toml` sets a default `WEB_TIER_ORIGIN` (`https://beacon-go4wealth.fly.dev`, the app in `fly.toml`) for every context, so the build works with no UI setup. Set the variable in **Site configuration → Environment variables** to override the file for one context.
3. Deploy previews must use the staging origin once a staging container exists; production uses the production origin. Never the reverse. Until then, previews inherit the default and the container's `TRUSTED_HOSTS` rejects them.
4. Custom domain + TLS. The Netlify site answers on **`beacon.go4wealth.org`**; add it in Netlify under Domain management and let Netlify issue the certificate. Add HSTS after the domain is stable.
5. The proxy forwards the browser `Host`, so set `TRUSTED_HOSTS` to `beacon.go4wealth.org,beacon-go4wealth.fly.dev` (both names) and `CORS_ALLOWED_ORIGINS` to `https://beacon.go4wealth.org`. One missing name means 400 on every page.

The build produces:

```text
dist/
  static/            copied from app/static
  _redirects         /api/* and /* proxied to WEB_TIER_ORIGIN, static served first
  _headers           no-store for HTML/API, cache for static, security headers
```

### 12.3 Smoke tests through Netlify

- `GET /health` → 200 through the proxy.
- `POST /api/auth/login` → `Set-Cookie` accepted on the Netlify origin.
- A CSRF-protected write succeeds with the token from the session response.
- `GET /` renders the shell; `/static/css/*` is served by Netlify (check the `server` and cache headers).
- Logout clears the cookie.
- One deliberately long request documents the proxy timeout; move it to an async job if it fails.
- No CORS errors in the console.

### 12.4 Deployment contexts

- Production: production Netlify site + production web tier + production Supabase.
- Previews: staging web tier + staging Supabase.
- Keep `TRUSTED_HOSTS` aligned per context; a wrong host yields 400s.

---

## 13. GitHub runbook

### 13.1 Branches and protection

- `production-readiness` is the release branch and default branch.
- `master` is historical; merge it forward or archive it. Do not let two branches diverge silently.
- Protect the release branch: PR, review, status checks, linear history, no force pushes, include administrators.
- Tag milestones only after the gate is accepted.

### 13.2 Workflows

1. **`ci.yml`** — lint/typecheck (advisory until P4), SQLite suite, PostgreSQL suite with role provisioning and `beacon_app` assertions, worker-fencing suite, image build on `production-readiness`.
2. **`deploy-staging.yml`** — tests → `alembic upgrade head` with `MIGRATION_DATABASE_URL` → build/push image tag → host pull and restart (or webhook) → poll `/health` → smoke login/CSRF.
3. **`backup.yml`** — nightly encrypted `pg_dump` to a private bucket; alert on failure.

### 13.3 Secrets and environments

- Environments `staging` and `production`; production requires a reviewer.
- Store `NETLIFY_AUTH_TOKEN`, `MIGRATION_DATABASE_URL`, `SUPABASE_ACCESS_TOKEN`, host deploy token, and backup credentials as environment secrets.
- Never print `DATABASE_URL`; rely on GitHub masking.
- No dumps in artifacts; the repo is public.

### 13.4 Versioning and rollback

- Push the image to GHCR with the commit SHA; the host pulls that tag. Rollback = redeploy the previous tag and the matching migration state.
- Use expand/contract migrations so the previous app version runs during rollback.
- Record the deployed commit/tag in the smoke output and `AUDIT_MEMORY.md`.

---

## 14. Windows execution host runbook

### 14.1 Host setup

- Windows 10/11 or Windows Server, stable network, UPS if possible.
- MT5 terminal installed and logged in; terminal path matches `MT5_TERMINAL_PATH`.
- Python 3.12 venv; `pip install -r requirements.txt` (the marker installs MetaTrader5 on Windows).
- Copy the repo at the deployed tag; do not run from a developer working tree.

### 14.2 Configuration

- `DATABASE_URL` = Supabase `beacon_app` session pooler URL, TLS required.
- `MT5_EXECUTION_MODE=queue`, `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`.
- `MT5_PROFILE_ENCRYPTION_KEY`, broker credentials, `TELEGRAM_*` as needed.
- `ENVIRONMENT=production`, `LIVE_TRADING_ARMED=false` until P5.

### 14.3 Process management

- One process per tenant/profile: `python -m app.mt5_worker --tenant-id <tenant-id> --profile-id <profile-id>`.
- NSSM or Task Scheduler with restart-on-failure, a dedicated account, and log rotation.
- Graceful stop: let the current job finish or release the lease; never kill mid-execution without a lease-expiry plan.

### 14.4 Network and security

- Outbound 443/5432 only; no inbound RDP from the internet.
- Restricted firewall, patched host, dedicated user.
- Broker credentials only on this host.
- Allowlist the worker egress IP if Supabase network restrictions are available.

### 14.5 Verification

- Lease row exists and heartbeats.
- A dry-run job is claimed once; a second worker cannot claim it.
- Killing the worker lets the lease expire; fencing rejects the old token; no duplicate execution.

---

## 15. Security model

| Area | Control |
|---|---|
| User identity | Existing app sessions, scrypt passwords, HttpOnly cookie, CSRF HMAC; Supabase Auth disabled |
| Tenant isolation | `beacon_app` `NOBYPASSRLS`; `SET LOCAL app.tenant_id` per transaction; `ENABLE` + `FORCE` RLS; guard manifest |
| Worker isolation | One process per tenant/profile; tenant-bound session; lease + fencing |
| Transport | TLS everywhere: Netlify HTTPS, container host HTTPS, Supabase `sslmode=require`, worker outbound TLS |
| Secrets | Platform secret stores; least privilege; rotation; no secrets in Git/frontend/artifacts |
| Public surface | No signup; no legacy control API in production; Data API/Auth disabled |
| Cookies/CSRF | First-party via the Netlify proxy; `Secure`, `HttpOnly`, `SameSite=Lax`; stable 32+ char CSRF key |
| Backups | Encrypted at rest and in transit; private bucket; restore drills |
| Audit | Tenant audit events; deployment/secret/restore records; CI deploy logs |
| Incident response | Rotate, revoke sessions, redeploy tagged image, restore from backup, record in `AUDIT_MEMORY.md` |

**If the Netlify proxy is bypassed** (direct API calls from another origin), the cookie model changes: `SameSite=None; Secure`, explicit CORS allowlist, CSRF still required. Do not mix both models without tests.

---

## 16. Observability and SLOs

- **Health:** `GET /health` on the web tier every minute; alert after 3 consecutive failures.
- **Web:** Sentry (or equivalent); structured request logs; alert on 5xx rate and auth-failure spikes.
- **Database:** Supabase metrics for connections, CPU, disk, slow queries; alert on saturation and disk > 80%.
- **Worker:** heartbeat age, claim age, job backlog, lease expiry count, MT5 terminal state.
- **Backups:** alert on failed/missing nightly dump.
- **SLO (staging):** best-effort availability. Production targets are set at P5 once the host is chosen.

---

## 17. Backup and disaster recovery

- **Supabase backups:** enable daily backups/PITR; verify retention.
- **Independent logical backup:** nightly `pg_dump` (custom format), encrypt with age/GPG, upload to a private bucket. Retention: 30 daily, 12 monthly.
- **Restore drill:** quarterly restore into a separate Supabase project, run migrations/guard checks, record in `restore_drill_records`. Never restore over production.
- **Targets:** RPO 24h on basic, ≤15m with PITR; RTO 4h for staging, tighter for production once defined.
- **Worker recovery:** standby Windows host; leases prevent double execution.
- **Secret recovery:** break-glass procedure for the Fernet and CSRF keys; rotating either has data/session consequences.

---

## 18. Cost sketch (verify current pricing)

| Item | Staging | Production |
|---|---|---|
| GitHub | Free | Free/Team as needed |
| Supabase | Free (pauses on inactivity) | Pro or higher (backups/PITR, no pause) |
| Netlify | Free | Pro if traffic/team requires |
| Container host | Small shared plan | Small dedicated instance with a real SLA |
| Windows host | Existing desktop | Windows VPS (~$20–60/mo) |
| Monitoring | Free tier | Paid uptime/Sentry optional |

Treat this as a planning range, not a quote.

---

## 19. Risks and open decisions

| Risk | Impact | Mitigation |
|---|---|---|
| `old env.txt` in public history | Dead values; small residual risk | Keep retired; optional history purge; secret scanning |
| Wrong `TRUSTED_HOSTS` | Every proxied request 400s | Set Netlify domain + host hostname per context |
| Supabase pooler/GUC mismatch | RLS ineffective or refresh errors | Session pooler; tests as `beacon_app`; guard manifest |
| Container host scale-to-zero | Cold starts, proxy timeouts | Pick an always-on plan for the API |
| Concurrent startup migrations | Schema races | `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`; CI migration job |
| Netlify proxy timeout | Long requests fail | Async jobs; no bulk work in a proxied request |
| Ephemeral container disk | ML artifacts lost | Disable cloud ML or move to Supabase Storage |
| Public repo + artifacts | Leakage | No dumps; masking; secret scanning |

### Decisions needed from the project owner

1. **Container host:** which provider, which plan, and who operates it.
2. **Supabase region and plan:** closest region; Free for staging, paid for production.
3. **Custom domains:** `app.<domain>` for Netlify; `api.<domain>` for the web tier.
4. **History purge:** approve or defer the `old env.txt` rewrite.
5. **Windows host:** existing desktop or a dedicated VPS; who patches it.
6. **Scheduler:** Supabase `pg_cron` (recommended) or an external scheduler.
7. **Supabase Auth:** stays disabled through P4.
8. **ML artifacts:** disable cloud ML in staging or approve a private Supabase Storage bucket.

---

## 20. Immediate next actions

1. Create the Supabase staging project; run the `SET` lines and `deploy/supabase/bootstrap.sql`; store both pooler URLs.
2. Run `alembic upgrade head` as `beacon_migrator`; confirm head `20261212_000026`.
3. Run `docker build` + `docker run` with the staging URL; confirm `/health` and one login as `beacon_app`.
4. Create the Netlify site from the repo; set `WEB_TIER_ORIGIN`; deploy and run the smoke list in 12.3.
5. Reproduce P1/P2 evidence on staging; attach run links to `AUDIT_MEMORY.md`.
6. Connect one Windows worker in queue mode; verify lease/fencing with a forced restart.
7. Add the nightly encrypted backup and run a restore drill into a separate project.
8. Start P4 cleanup; keep P5 gates for last.

---

## 21. Definition of done for this plan

- Dead values stay retired; `old env.txt` out of the tree; purge decision recorded.
- Supabase staging runs the migration head with `beacon_migrator`; app and worker connect as `beacon_app`; guard passes.
- P1/P2 evidence reproduced on staging and linked from `AUDIT_MEMORY.md`.
- The image runs on the chosen host without MT5, with no startup migrations and no trading loop; `/health` green.
- Netlify serves the app same-origin; login, CSRF writes, cookies, and logout verified; no secrets in the build.
- One Windows worker processes queued jobs with lease/fencing; live trading remains off.
- Backups encrypted; restore drill recorded; alerts fire on container/worker/DB failure.
- P4–P5 remain open; nothing is described as production-ready before its gate passes.

---

**Related documents:** [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md), [`PORTABILITY_PLAN.md`](PORTABILITY_PLAN.md), [`AUDIT_MEMORY.md`](AUDIT_MEMORY.md), [`SAAS_SECURITY.md`](SAAS_SECURITY.md), [`DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md), [`ARCHITECTURE.md`](ARCHITECTURE.md).
