# Beacon Live Deployment and Publishing Guide

**Verified against the code and config on 2026-12-29.** Code baseline: branch
`freebuff/908e03dbea1a0c380fd80bc1`, including TODO items 1, 3, and 5.
Migration head: `20261229_000062_mt5_profile_algo_trading`.
The release branch named in the older plans is `production-readiness`.

This guide is for an administrator who deploys or updates the live Beacon
service. It replaces the old plan documents for live operations:
[`CLOUD_DEPLOYMENT_PLAN.md`](CLOUD_DEPLOYMENT_PLAN.md) and
[`PORTABILITY_PLAN.md`](PORTABILITY_PLAN.md) are historical records. See
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the system design and
[`DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md) for the short pre-go-live
checklist.

> **Safety posture.** Live trading and public signup are OFF by default and
> stay OFF until the P5 release gates in
> [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md) pass. The
> managed Supabase re-run of the P1/P2 gates is still pending per the project
> records. Do not enable `LIVE_TRADING_ARMED` or
> `SAAS_REGISTRATION_ENABLED` as part of a normal deploy.

---

## 1. What the live stack is

| Tier | Current choice | Where it is defined |
|---|---|---|
| Source and CI | GitHub repo. CI runs SQLite tests, PostgreSQL RLS/worker tests, fatal Ruff lint, and a Docker build on `production-readiness`. **The repo has no automatic deploy job.** | `.github/workflows/ci.yml` |
| Web/API | Fly.io app `beacon-go4wealth`, region `fra`, one 512 MB shared-cpu-1x Machine, port 8080, built from the repo `Dockerfile` | `fly.toml` |
| Front door | Netlify site at `https://beacon.go4wealth.org`. Serves `/static/*` from the edge and proxies the rest to the Fly app so cookies stay first-party | `netlify.toml`, `tools/netlify_build.py` |
| Database | Managed PostgreSQL (Supabase target). Two roles: `beacon_migrator` for DDL, `beacon_app` for runtime with `NOBYPASSRLS` | `deploy/supabase/bootstrap.sql`, `deploy/postgres/roles.sql` |
| MT5 execution | Native Windows process, **never a Linux container**. One `app.mt5_worker` process per active tenant/profile in queue mode | `app/mt5_worker.py`, `app/mt5_supervisor.py` |
| Background loops | The web process runs the existing background loops (billing maintenance, macro refresh, intelligence refresh) only when their settings are on. No trading loop runs in a queue-mode web tier | `app/main.py` |

The container image is host-neutral (`PORT`, default 7860; non-root user uid
10001; health check on `/health`). The same image can run on another container
host or VPS; only `fly.toml` and `netlify.toml` are Fly/Netlify-specific.

### Live values already in `fly.toml`

- `ENVIRONMENT=production`
- `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false` (migrations run separately)
- `SAAS_AUTH_REQUIRED=true`
- `SAAS_COOKIE_SECURE=true`
- `SAAS_REGISTRATION_ENABLED=false`
- `LEGACY_CONTROL_API_ENABLED=false` (startup fails without this)
- `EXECUTION_PROVIDER=mt5`
- `MT5_EXECUTION_MODE=queue`
- `LIVE_TRADING_ARMED=false`
- `DRY_RUN=false`
- `HTTPS_REDIRECT_ENABLED=false` (Fly terminates TLS; the app must not redirect again)
- `TRUSTED_HOSTS=beacon.go4wealth.org,beacon-go4wealth.fly.dev`
- `CORS_ALLOWED_ORIGINS=https://beacon.go4wealth.org`

Production startup calls `validate_saas_configuration()` and then
`assert_rls_ready()` in `app/main.py`. It refuses to start if session auth is
off, cookies are not Secure, `SAAS_CSRF_SIGNING_KEY` is shorter than 32
characters or is the development key, the database URL is not PostgreSQL,
MT5 execution is not `queue`, `LEGACY_CONTROL_API_ENABLED` is true, billing is
on without `BILLING_PUBLIC_URL`, or the RLS guard fails on the database.

---

## 2. First-time setup

Do these steps once for a new live environment. Do not print secrets or put
them in a file in this repo.

### Step 1 — Database and roles

1. Create the PostgreSQL project (Supabase target).
2. Create the two roles and grants with [`deploy/supabase/bootstrap.sql`](deploy/supabase/bootstrap.sql).
   Run it in one SQL session, in this order:
   - `SET beacon.app_password = '...';`
   - `SET beacon.migrator_password = '...';`
   - Run the whole file.
   The script is idempotent. It also revokes `anon`/`authenticated` on
   application tables and sets `row_security = on` for `beacon_app`.
3. If the project owner cannot grant `BYPASSRLS` to `beacon_migrator`, run
   migrations as the project owner and keep `beacon_app` as the runtime role.
4. Build two connection URLs:
   - `DATABASE_URL`: the `beacon_app` session-pooler URL on port **5432**.
     Do not use the transaction pooler (6543).
   - `MIGRATION_DATABASE_URL`: the `beacon_migrator` URL (or project-owner
     URL if `BYPASSRLS` was refused). Used only for Alembic.

### Step 2 — Run migrations

`alembic/env.py` reads `MIGRATION_DATABASE_URL` first. Run migrations from a
machine with the repo and dependencies installed:

```bash
MIGRATION_DATABASE_URL='postgresql+psycopg://beacon_migrator:...@host:5432/postgres?sslmode=require' \
  .venv/bin/alembic upgrade head
```

Check the head is `20261229_000062_mt5_profile_algo_trading`:

```bash
.venv/bin/alembic heads
```

Keep `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false` on the web tier. Never let two
app instances migrate on boot.

### Step 3 — Create the Fly app and secrets

If the app does not exist yet:

```bash
fly apps create beacon-go4wealth
```

Set secrets with `fly secrets set` (never in `fly.toml`):

| Secret | What it is |
|---|---|
| `DATABASE_URL` | `beacon_app` session-pooler PostgreSQL URL, port 5432 |
| `SAAS_CSRF_SIGNING_KEY` | Random key, 32 characters or more. Not the development key |
| `MT5_PROFILE_ENCRYPTION_KEY` | Fernet key. **Copy the old key. Do not regenerate it**, or saved broker passwords cannot be read |
| `CONTROL_API_KEY` | Operator control key for development/CI compatibility paths. It is not a user login |

Optional secrets and variables (set only when the feature is used):

- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`,
  `SMTP_USE_TLS` — password-reset and MFA-recovery email delivery
  (`app/services/email.py`). Without `SMTP_HOST`, no mail sender is wired.
- `BILLING_ENABLED`, `BILLING_PROVIDER`, `BILLING_PUBLIC_URL`, and the
  provider keys (`STRIPE_*`, `PAYSTACK_*`, `COINBASE_COMMERCE_*`,
  `CUSTOM_GATEWAY_*`). Billing enabled requires `BILLING_PUBLIC_URL`.
- `AI_COMPANION_ENABLED`, `AI_COMPANION_MODEL`, `AI_COMPANION_API_URL`,
  `AI_COMPANION_API_KEY`, and the optional `AI_COMPANION_VOICE_*` settings.
- `PUSH_VAPID_PUBLIC_KEY`, `PUSH_VAPID_PRIVATE_KEY`,
  `PUSH_VAPID_SUBJECT` — web push. An in-process development key exists for
  non-production only; set real keys for live push.
- `MARKET_DATA_PROVIDER`, `EXNESS_*`, `MACRO_BIAS_ENABLED`, `FRED_API_KEY`,
  `INTELLIGENCE_ENABLED`, `INTELLIGENCE_*`.
- `SAAS_PLATFORM_ADMIN_ENABLED=true` — only while using the platform-admin
  CLI in Step 6. Keep it off otherwise.

### Step 4 — Deploy the web tier

```bash
fly deploy --ha=false
```

**`--ha=false` is required.** A plain `fly deploy` starts two Machines, about
$7.66/month, which breaks the Free plan's $5 allowance. Verify one Machine:

```bash
fly machines list -a beacon-go4wealth
```

If a second Machine exists:

```bash
fly scale count 1 -a beacon-go4wealth
```

Watch startup logs:

```bash
fly logs -a beacon-go4wealth
```

A missing or invalid production value stops the Machine at startup with a
plain error sentence. Fix the value and deploy again.

### Step 5 — Publish the front door (Netlify)

The site publishes the `dist/` directory built by `tools/netlify_build.py`.
The script copies `app/static` into `dist/static` and writes `_redirects` and
`_headers` from `WEB_TIER_ORIGIN`.

1. Connect the Netlify site to the repo (or run the Netlify CLI).
2. Use the build settings in `netlify.toml`:
   - Build command: `python3 tools/netlify_build.py`
   - Publish directory: `dist`
   - `WEB_TIER_ORIGIN=https://beacon-go4wealth.fly.dev` (origin only, no path)
   - Build environment Python: 3.12
3. Set the custom domain `beacon.go4wealth.org` on the Netlify site with TLS.
4. Deploy the site. With the CLI:

```bash
netlify deploy --build --prod
```

Rules:

- `WEB_TIER_ORIGIN` must be an `http(s)` origin with no path, query, or
  fragment, or the build stops.
- Netlify forwards the browser `Host` header. `beacon.go4wealth.org` must be in
  `fly.toml` `TRUSTED_HOSTS`, or every proxied page returns 400.
- Netlify serves `/static/*` itself. **Every static asset change needs a new
  Netlify deploy**, not only a Fly deploy.
- Deploy previews must point at a staging web tier, never production. Override
  `WEB_TIER_ORIGIN` in the Netlify deploy-preview context.
- Keep `CORS_ALLOWED_ORIGINS` at the same public origin. Do not split pages and
  API onto different hostnames: session cookies and CSRF tokens need one origin.

### Step 6 — Create the first user and platform admin

Public registration is off. Use the verified scripts from a machine with the
repo and the target database URL:

```bash
DATABASE_URL='postgresql+psycopg://beacon_app:...@host:5432/postgres?sslmode=require' \
STAGING_TRADER_EMAIL='owner@example.com' \
STAGING_TRADER_PASSWORD='a-long-random-password' \
python scripts/seed_staging_trader.py
```

Despite the filename, this script is the in-repo first-user path: it seeds the
plan catalog, creates one user/tenant, applies the `TRADER` plan, and prints
the tenant id. Store the password in a secret manager.

For platform-wide operator routes, grant `PLATFORM_ADMIN` only when needed:

```bash
# Set SAAS_PLATFORM_ADMIN_ENABLED=true in the environment first.
DATABASE_URL='...' python -m app.platform_admin grant --email owner@example.com
DATABASE_URL='...' python -m app.platform_admin revoke --email owner@example.com
```

The CLI refuses to run while `SAAS_PLATFORM_ADMIN_ENABLED` is false. Grant and
revoke writes a tenant audit event.

### Step 7 — Start the Windows MT5 worker

Do this on a Windows host or Windows VPS with MetaTrader 5 installed and
logged in.

1. Install Python 3.12 and `requirements.txt`.
2. Install MetaTrader 5, open it, log in to the broker account by hand, and
   turn **Auto Trading** on. The app reads this state through
   `terminal_info().trade_allowed` and shows it in Administration as On / Off /
   Unknown.
3. Set `MT5_TERMINAL_PATH` in the worker's `.env` (or `.env.worker`) to the
   full path of `terminal64.exe` on **this** machine. The machine-level path
   wins over a path stored in a profile; a profile path is used only when the
   machine path is not on disk. If the path is missing, the worker releases
   its lease and stops with one clear sentence.
4. Worker settings:
   - `DATABASE_URL` — the `beacon_app` session-pooler URL
   - `MT5_PROFILE_ENCRYPTION_KEY` — the same Fernet key as the web tier
   - `MT5_EXECUTION_MODE=queue`
   - `MT5_WORKER_POLL_SECONDS` (default 5)
   - `MT5_TERMINAL_PATH`
5. Start one worker per active tenant/profile:

```powershell
python -m app.mt5_worker --tenant-id <tenant_id> --profile-id <profile_id>
```

Or run the supervisor, which starts and restarts one worker per MT5 profile
in the database:

```powershell
python -m app.mt5_supervisor
```

To start at Windows logon, run `scripts/install_desktop_connector_task.ps1`.

Rules:

- One worker process per MT5 profile. Never switch broker accounts inside one
  process.
- Queue mode is mandatory in production. The web process never trades.
- A worker acquires a lease with a fencing token; a second worker cannot run
  the same tenant/profile. The Operations page "Server view" shows live
  workers and their leases.
- Per-profile terminal folders are not built yet (TODO item 2). Use one
  Windows host per terminal/account when you need more than one account.

### Step 8 — Verify the live deployment

Run these checks after the web tier, Netlify site, and worker start:

```bash
# Container and public health
curl -fsS https://beacon-go4wealth.fly.dev/health
curl -fsS https://beacon.go4wealth.org/health
python -m tools.portability health --url https://beacon.go4wealth.org

# One Machine only
fly machines list -a beacon-go4wealth

# PWA routes and static assets through the public origin
curl -fsS -I https://beacon.go4wealth.org/manifest.webmanifest
curl -fsS -I https://beacon.go4wealth.org/sw.js
curl -fsS https://beacon.go4wealth.org/offline

# Startup checks in logs
fly logs -a beacon-go4wealth
```

Then, in a browser:

1. Sign in as the seeded user at `https://beacon.go4wealth.org/login`.
2. Confirm static CSS/JS load and a CSRF-protected write returns 200.
3. Open Administration and confirm the MT5 profile's Algo trading status is
   not Off.
4. In Operations, confirm the worker lease is live and shows the expected
   worker id.
5. Exercise the emergency entry halt and release in staging only, and confirm
   BUY entries stop while exits stay available.
6. Confirm the session cookie is `Secure`, `HttpOnly`, and on the public host.

---

## 3. Publish an update (normal release)

The repo does not deploy on push. An admin runs these steps in order.

1. **Merge to the release branch** (`production-readiness`). Wait for CI:
   SQLite tests, PostgreSQL RLS tests, worker-lease tests, fatal Ruff lint,
   and the Docker build job (which runs only on a push to
   `production-readiness`).
2. **Back up the database** before any migration that changes schema:

   ```bash
   python -m tools.portability backup \
     --database-url 'postgresql+psycopg://beacon_migrator:...@host:5432/postgres' \
     --destination backups/beacon-YYYY-MM-DD.dump
   ```

   The backup is a verified custom-format dump. Keep it off the public repo.
3. **Run migrations as `beacon_migrator`** (Step 2 command) and confirm
   `alembic heads` matches. Migrations are additive-first; do not run
   `alembic downgrade` on live data without a tested plan and a fresh backup.
4. **Deploy the web tier:**

   ```bash
   fly deploy --ha=false
   ```

5. **Deploy the front door** if any template, CSS, JS, icon, or redirect
   changed (Netlify serves `dist/static`):

   ```bash
   netlify deploy --build --prod
   ```

6. **Roll over Windows workers:** stop the worker process, update the code to
   the same commit, and restart it. Queued jobs stay in the database and are
   claimed after restart. Do not run two workers for the same profile; the
   lease/fencing prevents double execution, but stop the old one first.
7. **Check health and logs** with Step 8.

### Deploying to another container host

The same image works on any Docker host:

```bash
docker build -t beacon-web:local .
docker run --rm -p 127.0.0.1:8080:8080 \
  -e PORT=8080 \
  -e ENVIRONMENT=production \
  -e DATABASE_URL='postgresql+psycopg://beacon_app:...@host:5432/postgres' \
  -e DATABASE_RUN_MIGRATIONS_ON_STARTUP=false \
  -e SAAS_AUTH_REQUIRED=true \
  -e SAAS_COOKIE_SECURE=true \
  -e SAAS_CSRF_SIGNING_KEY='...' \
  -e LEGACY_CONTROL_API_ENABLED=false \
  -e EXECUTION_PROVIDER=mt5 \
  -e MT5_EXECUTION_MODE=queue \
  -e LIVE_TRADING_ARMED=false \
  -e DRY_RUN=false \
  -e TRUSTED_HOSTS='your.domain' \
  -e CORS_ALLOWED_ORIGINS='https://your.domain' \
  beacon-web:local
```

`PORT`, `BIND_HOST`, `WEB_CONCURRENCY`, and `FORWARDED_ALLOW_IPS` control the
container (`docker/entrypoint.py`). A bad `PORT` stops it with one sentence.
Run migrations first; keep startup migrations off.

---

## 4. Publish the app (PWA) and static surface

- The PWA is always served by the app: `/manifest.webmanifest`, root `/sw.js`
  with `Service-Worker-Allowed: /`, `/offline`, and icons under
  `/static/icons/` (192, 512, maskable 512, Apple 180). There is **no**
  `PWA_ENABLED` flag.
- Installation needs the public HTTPS origin `https://beacon.go4wealth.org`
  and a successful Netlify deploy of the static assets.
- Private HTML/API responses are `no-store`; the service worker caches static
  assets only. Never enable caching of authenticated data.
- Web push needs real VAPID keys set in the Fly secrets
  (`PUSH_VAPID_PUBLIC_KEY`, `PUSH_VAPID_PRIVATE_KEY`, `PUSH_VAPID_SUBJECT`).
- Store wrappers were decided against (PWA-only, 2026-12-14). No Android TWA
  or iOS wrapper is built. Reopen only with a new decision.
- Real-device install and push delivery checks are still open items in
  `PWA_APP_INTERFACE_PLAN.md`. Do not promote an install link before P5.

---

## 5. Backups, restore, and secrets

- **Backup:** `python -m tools.portability backup --database-url ... --destination ...`
  writes and verifies a custom-format `pg_dump` (or a verified SQLite copy for
  local databases).
- **Restore:** `python -m tools.portability restore --backup ... --database-url ...`
  restores **only PostgreSQL** and **only into an empty database**. It refuses
  a non-empty target. Run a restore drill and check `restore_drill_records` on
  the Operations page.
- **Client tools:** `pg_dump`/`pg_restore` must be the same major version as
  the server. Set `BEACON_PG_DUMP_BIN` / `BEACON_PG_RESTORE_BIN` if they are
  not on `PATH`.
- **Secrets:** use [`SECRETS_ROTATION_RUNBOOK.md`](SECRETS_ROTATION_RUNBOOK.md).
  Copying the deployment to another host must carry `MT5_PROFILE_ENCRYPTION_KEY`
  over unchanged, or stored broker passwords cannot be read.
- **Move the service to a new machine:** use
  [`SWAP_RUNBOOK.md`](SWAP_RUNBOOK.md).

---

## 6. Rollback

- **Web code (Fly):** inspect releases with `fly releases -a beacon-go4wealth`,
  then redeploy the previous commit with `fly deploy --ha=false` (or the
  previous image, if you deploy images). Confirm one Machine and `/health`.
- **Front door (Netlify):** Netlify deploys are immutable. Roll back to the
  previous deploy from the Netlify dashboard, or redeploy the previous commit.
- **Database:** prefer a forward fix. Do not downgrade a live database unless
  the migration was tested for downgrade and you have a fresh verified backup.
  To recover data, restore into a new empty database, verify it, then repoint
  `DATABASE_URL`.
- **Workers:** stop the new worker, restore the previous code, and restart.
  Queued jobs remain and are processed after the worker returns.

---

## 7. Known limits (verified in code)

These are not fixed by deployment and must be handled by an operator decision:

- Public registration and live trading remain disabled until P5 passes.
  Managed Supabase validation of the P1/P2 gates is still pending.
- Multi-account live execution needs one Windows worker and one terminal per
  active profile. Per-profile terminal folders are TODO item 2, not built;
  the machine `MT5_TERMINAL_PATH` wins.
- Per-tenant scheduled cycles (TODO item 6), the MetaApi cloud bridge (item 8),
  and a broker/data licence gate (item 9) are not built.
- The signal model file is not in this workspace (`artifacts/` does not
  exist), and the zero-lag feature retrain/walk-forward is blocked. Live
  signal gating stays shadow-only by default.
- Paid user-owned live strategies (TODO item 21) are not built.
- CUDA/GPU is not used; the web tier is a small CPU container. Heavy backtests
  and training belong on a separate machine.

## 8. Related documents

- [`DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md) — short pre-go-live checklist
- [`WINDOWS_WORKER_RUNBOOK.md`](WINDOWS_WORKER_RUNBOOK.md) — worker steps
- [`SECRETS_ROTATION_RUNBOOK.md`](SECRETS_ROTATION_RUNBOOK.md) — key rotation
- [`SWAP_RUNBOOK.md`](SWAP_RUNBOOK.md) — move to a new machine
- [`SAAS_SECURITY.md`](SAAS_SECURITY.md) — tenant isolation rules
- [`ARCHITECTURE.md`](ARCHITECTURE.md) — architecture and current status
- [`PRODUCTION_READINESS_PLAN.md`](PRODUCTION_READINESS_PLAN.md) — open P4/P5 gates
- [`TODO_2026-12-15.md`](TODO_2026-12-15.md) — open and done work items
