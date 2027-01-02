# Windows MT5 Worker Runbook

Verified against the code on 2026-12-29. For the full live deployment, see
[`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md).

## Prerequisites

- Windows PC or Windows VPS with MetaTrader 5 installed and logged in to the
  broker account.
- Python 3.12 and project dependencies installed.
- A `.env` or `.env.worker` with:
  - `DATABASE_URL` — the `beacon_app` session-pooler PostgreSQL URL (port 5432)
  - `MT5_PROFILE_ENCRYPTION_KEY` — same Fernet key as the web tier
  - `MT5_EXECUTION_MODE=queue` — required in production
  - `MT5_TERMINAL_PATH` — full path to `terminal64.exe` on **this** machine (legacy single-user mode only)
  - `MT5_TERMINAL_ROOT` — root folder for per-profile MT5 terminals on this host (hosted mode)
  - `MT5_WORKER_HOST_ID` — optional host name for multi-host setups
  - `MT5_WORKER_POLL_SECONDS` (default 5)
- Auto Trading turned on in the MetaTrader terminal. The app reads this through
  `terminal_info().trade_allowed`.

## Steps

1. Create or activate an MT5 profile in the web app for this account. Note the
   tenant id and profile id.
2. Confirm the terminal path rule:
   - Hosted mode (`saas_multi_tenant=true`): the profile's own terminal path wins.
     If it is missing, build it from `MT5_TERMINAL_ROOT/<tenant_id>/profile-<profile_id>/terminal64.exe`.
     If the profile path is missing and cannot be built, the worker stops with a clear error.
     Do not fall back to the shared machine terminal.
   - Legacy single-user mode: the machine-level `MT5_TERMINAL_PATH` wins, as before.
   - A path outside `MT5_TERMINAL_ROOT` is refused.
   - Two active profiles cannot resolve to the same terminal path.
3. Start one worker for that profile:

   ```powershell
   cd C:\path\to\v4
   $env:DATABASE_URL = "postgresql+psycopg://beacon_app:...@host:5432/postgres?sslmode=require"
   $env:MT5_PROFILE_ENCRYPTION_KEY = "your-fernet-key"
   $env:MT5_EXECUTION_MODE = "queue"
   $env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe"
   $env:MT5_TERMINAL_ROOT = "C:\Beacon\MT5"
   python -m app.mt5_worker --tenant-id <tenant_id> --profile-id <profile_id>
   ```

4. Check the Operations "Server view" panel shows the worker lease as live.
5. In Administration, check the profile's Algo trading column shows On. Off
   means Auto Trading is off in the terminal; Unknown means the worker has not
   read it yet.
6. Run one queued dry-run job and confirm it completes.

## Notes

- One worker process per MT5 profile. Never share a process across profiles or
  switch broker accounts in-process.
- Keep the worker running. If it stops, queued jobs wait in the database and
  are processed after restart.
- The worker uses the `beacon_app` database role, never the migrator or owner.
- The web tier never places MT5 orders in queue mode.
- Logs go to stdout. Redirect to a file if needed.
## Per-profile terminal folders (TODO item 2)

Use one fixed root folder on this host, for example `C:\Beacon\MT5`. Give each
active profile its own folder:

`C:\Beacon\MT5\<tenant_id>\profile-<profile_id>\terminal64.exe`

Rules:
- One profile maps to one terminal folder.
- Two active profiles cannot use the same folder.
- Each folder has its own MT5 terminal, data, logs, and `config\common.ini`.
- Set `AllowLiveTrading=1` under `[Experts]` in that profile's `common.ini`.
- Provision folders from a clean template. Do not copy one logged-in terminal
  folder to another profile.

## Multi-host strict assignment

For more than one Windows host, set `MT5_WORKER_HOST_ID` on each host (for
example `host-a`, `host-b`). In Administration, set the profile's worker host id
to the host that owns it.

- A supervisor with a host id starts only profiles whose `worker_host_id` equals
  that host id.
- Unassigned profiles do not run on any configured host.
- If `MT5_WORKER_HOST_ID` is empty, the supervisor runs every active profile
  (single-host mode).
- The lease remains the final guard against two workers running the same profile.

## Automatic terminal provisioning

Set `MT5_TERMINAL_TEMPLATE` to a clean MetaTrader 5 install folder (never
logged in). When it is set, the supervisor and each worker auto-create the
per-profile folder from that template before the worker starts:

- Creates `MT5_TERMINAL_ROOT/<tenant_id>/profile-<profile_id>/`.
- Copies the template into it (never overwrites an existing `terminal64.exe`).
- Sets `AllowLiveTrading=1` under `[Experts]` in `config/common.ini`.
- Runs for active and inactive profiles assigned to this host, so a newly
  created profile gets its folder before it is activated.
- Runs in a background thread so a template copy cannot block worker starts.
  Failures are logged only.

You can also run it by hand:

```powershell
python scripts/provision_mt5_terminals.py
```

Login and the Auto Trading button remain one-time manual steps in each
terminal. The template must be a clean install; never point it at a logged-in
terminal folder.

## Automatic start (supervisor)

Instead of starting one worker by hand, run the supervisor on the Windows
host:

```powershell
python -m app.mt5_supervisor
```

It starts one worker for every MT5 profile in the database and restarts any
worker that stops.

## Start automatically on Windows logon

1. Open PowerShell as your user.
2. Run `scripts/install_desktop_connector_task.ps1`.
3. The task starts the connector at logon and restarts it if it stops. The
   connector also restarts any worker that stops unexpectedly.

## Related

- [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md) — full deployment and publishing
- [`DEPLOYMENT_CHECKLIST.md`](DEPLOYMENT_CHECKLIST.md) — pre-go-live checklist
- [`SECRETS_ROTATION_RUNBOOK.md`](SECRETS_ROTATION_RUNBOOK.md) — key rotation
