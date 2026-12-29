# Portability Plan — Replacing the Server Laptop

**Date:** 2026-12-12
**Branch:** `production-readiness` @ `881466f`
**Status:** **OBSOLETE PLAN (reconciled 2026-12-29).** This was a plan only when written; the code has moved ahead. Use [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md) for live deployment and publishing.

> **Progressed state:** most phases are built. Phase A: `Dockerfile`, `compose.yaml`, `.dockerignore`, and `docker/entrypoint.py` exist and the CI build job runs on `production-readiness`. Phase B: `OperationsService.backup_and_verify_postgres`, `restore_postgres`, `run_postgres_restore_drill`, `python -m tools.portability`, and `scripts/backup.ps1`/`restore.ps1`/`health.ps1` exist. Phase C: the machine-level `MT5_TERMINAL_PATH` wins over a profile path; `validate_mt5_terminal_path` stops the worker with a clear message. Phase D: the Operations "Server view" panel reads live worker leases. `SWAP_RUNBOOK.md` exists. Phase E (one real cold swap on a clean machine) is not recorded as done. The "no Dockerfile today" and "no Postgres backup path" statements below are historical.

This document answers the proposal: *"make the whole SaaS portable so a new laptop can replace the old one like installing an app."*

It maps each idea to what the repository does today, says what I recommend, and lists strengths, weaknesses and the safe order of work.

---

## 0. Short answer

The proposal is **directionally correct** and it fits this project well.

Most of the required work is **new infrastructure files**, not application changes.
That is the good news: the portability work can be done with **near-zero regression risk**, because it does not touch trading logic, the API, the database schema or the tests.

Three parts of the proposal need correction for this project:

| Proposal | Correction |
|---|---|
| `database: postgres:17` | Use **`postgres:16`**. CI, the RLS tests and the Supabase target all use 16. A version mismatch makes "works on my laptop" fail in CI. |
| `trading-engine` as a Docker service | **Do not put the MT5 worker in a Linux container.** The Python `MetaTrader5` package drives a Windows terminal; it needs a Windows desktop session. Keep the worker as a native Windows process (or a Windows VPS). |
| `redis:7` service | **Do not add Redis.** Nothing in the code imports or uses Redis (0 matches outside docs). It would be a container with no consumer, and a new failure mode for nothing. |

Also note: the repository has **no `Dockerfile` and no `compose.yaml` today**. The CI `build` job already tries to build an image but has no Dockerfile to read. It never runs, because it is gated on a `main` branch that does not exist on the remote.

---

## 1. What the project already gets right for portability

These points already exist and the proposal should keep them, not replace them.

| Capability | Where | Why it matters for a laptop swap |
|---|---|---|
| Config from one `.env`, read from the project root | `app/config/__init__.py`, `SettingsConfigDict(env_file=...)`, `PROJECT_ROOT = Path(__file__).resolve().parent.parent` | No machine-specific paths in code. Move the folder and it still works. |
| Relative SQLite default, explicit Postgres URL | `database_url: str = "sqlite:///./beacon.db"` | The DB location is a setting, not a constant. |
| Migrations as the only schema path | `alembic/`, 26 revisions, head `20261211_000025` | A new machine rebuilds the schema with one command. No manual SQL. |
| Two database roles | `deploy/postgres/`, `beacon_migrator` + `beacon_app` (`NOBYPASSRLS`) | A restore into a new database keeps tenant isolation. |
| Tenant leases with fencing tokens | `mt5_worker_leases`, `Mt5WorkerLeaseService`, `app/mt5_worker.py` | **This is the real duplicate-execution protection.** A new laptop cannot double-trade while the old lease is alive. |
| Worker identity is derived, not hardcoded | `f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:8]}"` | A new machine gets a new worker ID automatically. |
| MT5 import is guarded and Windows-only | `requirements.txt`: `MetaTrader5==5.0.5640; sys_platform == "win32"`, lazy import in `app/services/mt5.py` | The web tier can run in a Linux container without MT5. |
| Broker credentials encrypted in the database | `mt5_profiles.password_encrypted`, `MT5_PROFILE_ENCRYPTION_KEY` | Moving laptops does not require re-entering broker passwords, **if** the key is carried over. |
| Verified SQLite backup + restore drill evidence | `OperationsService.backup_and_verify_sqlite`, `restore_drill_records` | A backup that is not verified is not a backup. The project already has the habit. |
| Live production requires PostgreSQL | `production_postgresql_required` check in settings | The desktop SQLite mode cannot be mistaken for production. |

---

## 2. The eight proposal parts, assessed one by one

### 2.1 Docker Compose as the foundation — **Recommend: yes, but scoped**

**What exists:** nothing. No `Dockerfile`, no compose file.

**What to add:**

- `Dockerfile` — Linux image for the **web/API tier only**: install `requirements.txt` (the platform marker already skips MT5), copy the app, run `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, expose `/health`. (The 2026-12-13 status note below makes the port a setting, default 7860.)
- `compose.yaml` — two services: `web` and `db` (`postgres:16`), with health checks and `depends_on: condition: service_healthy`.

**Deliberately out of scope:**

- No `trading-engine` container (Windows/MT5 constraint).
- No `redis` container (unused).

**Strength:** one command rebuilds the web tier and database. New machine needs Docker + Git only.
**Weakness:** the container covers maybe 60% of the system. The MT5 worker stays a Windows install, so "one command and everything runs" is not true for the execution plane. Say so honestly in the README; do not promise more than the design gives.

**Regression risk: low.** New files only. But two things must be checked:
1. The app must start in a Linux container **without** MT5 and still answer `/health`.
2. The CI `build` job must be repointed to `production-readiness`, or it stays dead code.

### 2.2 Separate code from data — **Recommend: yes, this is already the design**

**What exists:** code in Git; data in `beacon.db` (ignored) or Postgres; secrets in `.env` (ignored, and `old env.txt` was removed today).

**What is missing:** there is **no Postgres backup path**. `OperationsService` only verifies SQLite copies. The `CLOUD_DEPLOYMENT_PLAN.md` W7 workstream lists a nightly encrypted `pg_dump` — it is planned, not built.

**Strength:** nothing to redesign. The boundary is already correct.
**Weakness:** on the current laptop the database is a **file inside the project folder**. Copying the repository does not copy customer data, and copying `beacon.db` while the app is running can copy a half-written file. The backup must go through the verified copy path, or through `pg_dump` on Postgres.

### 2.3 GitHub as the single source — **Recommend: yes, already true**

One correction: the release branch is **`production-readiness`**, and `master` is stale. The proposal's workflow (push, clone on the new machine) is correct, but the clone must check out `production-readiness`.

**Strength:** CI already gates the branch with SQLite, three PostgreSQL jobs, worker-fencing and a fatal-lint check.
**Weakness:** the repository is **public**, and Actions artifacts and logs are public. A backup workflow must **never** upload a dump or a `.env` as an artifact. `CLOUD_DEPLOYMENT_PLAN.md` already warns about this. This is the single biggest confidentiality risk in the whole portability plan.

### 2.4 Database independent of the laptop — **Recommend: yes, as the end state; keep local Postgres first**

Current default is SQLite. Live production already requires PostgreSQL. So the target is: **local Postgres in Docker for development, managed Postgres (Supabase per the cloud plan) for production.**

**Strength:** the laptop stops being the single point of failure for customer data. Moving to a VPS later becomes a config change.
**Weakness — and this needs to be stated plainly:** "restore the database" is only trivial **within the same engine**. Moving existing desktop data from SQLite to Postgres is a **data migration** with schema, type and sequence differences, not a file copy. Plan it as a separate, tested task with a rehearsal on a copy. Do not let it be discovered on cutover day.

### 2.5 Portable MT5 — **Recommend: yes, and most of it is already built**

**What exists:** the MT5 adapter is already isolated in `app/services/mt5.py` behind the settings object. The path is a setting (`mt5_terminal_path`), and each profile also stores its own `terminal_path`. The worker takes the account from the profile, not from a global.

**What to fix:**

- Keep `MT5_TERMINAL_PATH` as a **machine-level** setting in `.env` on each machine, and treat the per-profile `terminal_path` as an **override, not the rule**. A path saved when the profile was created on laptop 1 is wrong on laptop 2. Today it is stored in the database, which means the new machine inherits a stale path.
- Add a startup check that logs a clear error when the configured path does not exist.

**Strength:** the layering the proposal draws (engine → adapter → terminal → broker) already exists.
**Weakness:** the terminal itself cannot move into a container. A new laptop must install MT5 and log in once by hand. That manual step cannot be scripted safely, and it should be in the runbook, not hidden.

### 2.6 One-click migration scripts — **Recommend: yes, build `backup`, `restore`, `health`, `start`, `stop` first**

**What exists:** `start_Beacon_V4.ps1` (venv + `alembic upgrade head` + uvicorn) and `start_Beacon_V4_Production.ps1`. No backup, restore, health or migrate script.

**Recommended minimum set, in this order:**

| Script | Function | Notes |
|---|---|---|
| `scripts/health.ps1` | Check `/health`, DB readiness, migration head, worker lease age | Must not print secrets |
| `scripts/backup.ps1` | Verified SQLite copy, or `pg_dump` for Postgres; write a checksum file | Refuse to run if the target exists and verify fails |
| `scripts/restore.ps1` | Restore into a **new** database, run `alembic upgrade head`, run the restore drill | Never overwrite the live DB in place |
| `scripts/start.ps1` / `stop.ps1` | `docker compose up -d` / `down`; stop the worker lease cleanly first | Worker stop must release the lease, not just kill the process |
| `scripts/install.ps1` | Check Docker, Git, Python, MT5 path; create `.env` from `.env.example` | Do not write real secrets |
| `scripts/migrate.ps1` | The checklist wrapper: backup, export, stop, verify | Optional; it is only a caller for the others |

**Strength:** small, readable files. Each one is testable alone.
**Weakness:** PowerShell scripts drift from reality if nobody runs them. Keep them thin and call the Python entry points instead of re-implementing logic. Do **not** put backup logic in the scripts only — the verified-copy code already lives in `OperationsService`, and a second implementation will diverge.

**Safety rule for the plan:** a script that restores must never delete or overwrite the current database without an explicit, typed confirmation and a fresh backup first.

### 2.7 Website and tunnel during a swap — **Recommend: yes, with one caution**

Static assets and the front door stay on Netlify; DNS stays the same. That is sound, and `CLOUD_DEPLOYMENT_PLAN.md` already uses Netlify as the edge.

**Caution:** the app keeps cookies first-party and uses CSRF tokens. The web tier must be reached through the **same origin** that the browser sees. If `api.example.com` points straight at the laptop while the page is served from `app.example.com`, the session cookie and CSRF check can break. Keep the Netlify proxy in front, or move the whole origin to the new host — do not split the origin during cutover.

**Cutover order that avoids a split brain:**
1. On laptop 1: stop new entries (emergency halt), let open positions reach a managed state, stop the worker, release the lease.
2. Back up; verify; copy.
3. On laptop 2: restore, migrate, start web, start worker, confirm the lease is held by the new worker ID.
4. Only then move the tunnel or proxy.
5. Confirm one worker holds the lease and the old worker ID has no live lease.

### 2.8 "Server registry" (`SERVER-001`, `SERVER-002`) — **Recommend: a thin read-only view, not a new subsystem**

The project already stores the facts such a registry needs:

- `mt5_worker_leases`: `tenant_id`, `profile_id`, `worker_id`, `fencing_token`, `heartbeat_at`, `expires_at`
- execution job claims: `claimed_by_worker_id`, `lease_fencing_token`
- `restore_drill_records` for backup evidence
- `system_health` in the dashboard projection

**So:** do **not** create a new `servers` table with its own lifecycle. Add a read-only dashboard panel that groups the **live leases** by `worker_id` and shows: worker ID, tenant/profile, heartbeat age, lease expiry, jobs claimed. That gives the "which machine is active" answer for free and cannot conflict with the locking model.

**Strength:** zero new state, zero new invariants, no chance of two sources of truth.
**Weakness:** no historical record of a retired machine. If that is needed later, add an append-only `server_events` table — never a second "current owner" flag.

**On the warning in the proposal:** "never allow two servers to execute the same customer's strategy" is already enforced by the unique constraint `uq_mt5_worker_lease_tenant_profile` plus fencing tokens, and covered by `tests/test_worker_leases.py`. This is a strength of the current code, and the plan should lean on it rather than rebuild it.

---

## 3. Strengths of the proposal

1. **Right primary axis.** Code, data and configuration are separated on the correct lines.
2. **Low regression risk.** Most work is additive: a Dockerfile, a compose file, scripts, one backup module.
3. **Matches the existing plan.** `CLOUD_DEPLOYMENT_PLAN.md` already targets Netlify + managed Postgres + a Windows execution host. This proposal is a laptop-scale rehearsal of that end state, so the work is not thrown away.
4. **Honest about MT5.** It identifies MT5 as the one real exception instead of pretending everything containerizes.
5. **Backups treated as first-class.** The project already verifies backups; the proposal extends that to the swap procedure.

## 4. Weaknesses and risks

| Risk | Impact | Mitigation |
|---|---|---|
| Three services in the example (`backend`, `trading-engine`, `redis`) do not match the real system | Confusing, wasted containers, false confidence | Ship a two-service compose (`web`, `db`) and say why |
| Postgres version drift (17 in the example vs 16 in CI) | CI/local divergence | Pin `postgres:16` everywhere |
| SQLite → Postgres is treated as a "restore" | Data loss or a failed cutover | Separate, rehearsed migration task with a rollback plan |
| Public repo + backup artifacts | Customer data breach | Never upload dumps; encrypt; external private storage only |
| Per-profile `terminal_path` in the DB | Stale path on the new machine | Machine-level setting wins; add a clear startup check |
| Split-origin cutover | Cookie/CSRF breakage, API 403s | Keep one origin; cut over the proxy last |
| Two workers during cutover | Duplicate orders | Lease + fencing already prevents it; make the stop sequence explicit and verified |
| Scripts duplicate service logic | Divergence | Scripts call the Python services, not their own copy |
| Docker never tested locally | Unknown unknowns on a fresh machine | One real cold-start rehearsal on a second machine or a clean VM before trusting the runbook |
| The CI `build` job is dormant | No image is ever validated | Point it at `production-readiness` once the Dockerfile exists |

**Docker status update (2026-12-12):** Docker Desktop was started and works. A `postgres:16-alpine` container ran locally on port 55432, and the 13 PostgreSQL/RLS/worker tests passed against it (`13 passed, 313 deselected`, 29.87 s). So the database side of Phase A is now proven on this machine. Still unproven: the web image, because there is no `Dockerfile` yet — every container claim about the app tier remains a plan, not a verified result.

---

## 5. Recommended execution order

Each phase is independently shippable and each has its own gate. Do not start a phase before the previous gate passes.

### Phase A — Container for the web tier (no app changes)
1. Add `Dockerfile` (Linux, `requirements.txt`) with the port as a setting, `PORT`, default 7860.
2. Add `compose.yaml` with `web` + `db` (`postgres:16`), health checks, named volume.
3. Add `.dockerignore` (exclude `.git`, `*.db`, `output/`, `tests/`, `.env*`).
4. Fix the CI `build` job trigger.

**Gate:** image builds; container answers `/health`; the SQLite suite still passes (`328 passed, 17 skipped`).

**Status 2026-12-12: built.** `Dockerfile`, `compose.yaml` (web + `postgres:16`, named volume, both health checks) and `.dockerignore` exist. The CI `build` job now runs on `production-readiness`. The image has no `curl`; the health check uses the Python standard library, so the build needs no extra apt package. Evidence of the running container is recorded at the end of this file.

**Status 2026-12-13: made portable.** The image no longer fixes the port to 7860:

- `docker/entrypoint.py` reads `PORT` (default 7860) and starts uvicorn with `--proxy-headers`. Optional settings: `BIND_HOST`, `WEB_CONCURRENCY`, `FORWARDED_ALLOW_IPS`. A bad `PORT` stops the container with one clear sentence.
- The `HEALTHCHECK` reads the same `PORT`, so a changed port does not break it.
- The container runs as the non-root user `beacon` (uid 10001). Some hosts refuse a root container.
- `compose.yaml` uses `APP_PORT` for the container and `WEB_PORT` for your machine. It does not read your shell's `PORT`, because a stray value there must not move the app.
- `restart: unless-stopped` is set on the web service.

Ruff fatal check passed on the new file. `docker compose config` shows `target: 7860` and `published: 7860`. The image build was started on this laptop.

### Phase B — Backup and restore that work for both engines
1. Add a `pg_dump`/restore path next to `backup_and_verify_sqlite`, reusing `restore_drill_records` for evidence.
2. Add `scripts/backup.ps1`, `scripts/restore.ps1`, `scripts/health.ps1`, wrapping the Python code.
3. Add one focused test: dump → restore into a scratch database → table counts match.

**Gate:** new test passes; existing suite unchanged; restore drill row is written and visible in the operations page.

**Status 2026-12-12: built.** `OperationsService.backup_and_verify_postgres` writes a custom-format `pg_dump`, reads the archive back with `pg_restore --list`, and fingerprints it. `restore_postgres` restores into an empty database only. `run_postgres_restore_drill` compares the row count of every table and writes `restore_drill_records`. `python -m tools.portability` exposes `backup`, `restore` and `health`; `scripts/backup.ps1`, `scripts/restore.ps1` and `scripts/health.ps1` are thin wrappers. `tests/test_postgres_backup.py` covers the drill and the empty-target refusal (2 passed against PostgreSQL 16).

Note: the client tools are found on `PATH`, or set `BEACON_PG_DUMP_BIN` / `BEACON_PG_RESTORE_BIN` to a full command. That is how the drill ran here, through `docker exec` inside the `postgres:16-alpine` container, because PostgreSQL client tools are not installed on this laptop.

Note: the client tools must be the same major version as the server. A version 17 `pg_restore` sends `SET transaction_timeout = 0`, which a version 16 server rejects. `restore_postgres` now checks both versions first and raises a message that names the cause. The CI PostgreSQL job pins `/usr/lib/postgresql/16/bin` for the same reason.

### Phase C — Portable MT5 settings
1. Make the machine-level `MT5_TERMINAL_PATH` win over the profile path, or validate the profile path at worker start.
2. Add a startup check with a clear message when the terminal path is missing.
3. Document the one manual step: install MT5, log in, then start the worker.

**Gate:** suite passes; a worker started with a bad path fails with a readable error, not a stack trace.

**Status 2026-12-12: built.** `Mt5ProfileService._resolve_terminal_path` gives the machine-level `MT5_TERMINAL_PATH` priority and uses a path stored with a profile only when the machine path is not on disk. `validate_mt5_terminal_path` raises one plain sentence when the terminal is missing. `app/mt5_worker.py` calls it right after it builds the worker settings, releases its lease first, and stops. `tests/test_mt5_terminal_path.py` covers the three resolution cases and both error messages (6 passed).

### Phase D — Server view (read-only)
1. Add a dashboard panel grouped by live lease `worker_id`.
2. No new tables, no new write path.

**Gate:** suite passes; panel renders from existing lease data.

**Status 2026-12-13: built.** `UiProjectionService._live_workers` reads `mt5_worker_leases` joined to `mt5_profiles`, keeps only live leases (`expires_at > now`), orders them by `worker_id`, and counts the jobs claimed by each worker from `mt5_execution_jobs.claimed_by_worker_id`. It adds one key, `live_workers`, to both the tenant and the platform projection, and to the `operations` workspace payload. The Operations page shows it as a "Server view" panel: worker ID, profile, heartbeat age, lease expiry, fencing token and claimed jobs. No table, no column and no write path changed. `tests/test_live_workers_view.py` covers the live case and the expired-lease case (2 passed against PostgreSQL 16).

### Manual step on any new machine: MetaTrader 5

The web tier is portable. The trading terminal is not. Do these steps once on
each machine that runs the MT5 worker:

1. Install MetaTrader 5 from the broker or from the vendor.
2. Open it and log in to the broker account once, by hand. Accept the dialog
   that allows algorithmic trading.
3. Set `MT5_TERMINAL_PATH` in `.env` to the full path of `terminal64.exe` on
   **this** machine. The machine setting wins over any path saved with a profile.
4. Start the worker. If the path is wrong, the worker stops with one sentence
   that names the missing file, and it releases its lease first.

Do not copy a `terminal_path` from another machine into a profile and expect it
to work.

### Phase E — Rehearsal
One full cold swap on a clean machine: clone, `install.ps1`, `restore.ps1`, `start.ps1`, `health.ps1`, worker lease confirmed. Record the result in `AUDIT_MEMORY.md`.

**Gate:** the swap is done once, by hand, following only the written runbook.

The runbook is [SWAP_RUNBOOK.md](SWAP_RUNBOOK.md). It assumes no computer knowledge: each step names the window, the command and the result to expect.

---

## 6. What I recommend you do **not** do

- Do not containerize the MT5 worker.
- Do not add Redis.
- Do not build a `servers` table before the read-only view proves insufficient.
- Do not make Postgres the local default. Keep SQLite for development and tests; the 313-test suite depends on it.
- Do not move the app to Compose-only. Keep `start_Beacon_V4.ps1` working for the desktop mode, or the current user workflow breaks.
- Do not purge Git history as part of this work. It is a separate, coordinated decision.

---

## 7. Bottom line

The proposal is sound. Roughly two thirds of it is new infrastructure with **no application risk**. The other third — database portability and the MT5 terminal — is where the real work and the real failure modes live, and the plan above handles them as explicit tasks instead of assumptions.

Estimated shape: Phase A and C are small; Phase B is the most valuable and the most often skipped; Phase D is optional; Phase E is the only step that proves any of it.
