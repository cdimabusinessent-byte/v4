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
  - `MT5_TERMINAL_PATH` — full path to `terminal64.exe` on **this** machine
  - `MT5_WORKER_POLL_SECONDS` (default 5)
- Auto Trading turned on in the MetaTrader terminal. The app reads this through
  `terminal_info().trade_allowed`.

## Steps

1. Create or activate an MT5 profile in the web app for this account. Note the
   tenant id and profile id.
2. Confirm the terminal path rule: the machine-level `MT5_TERMINAL_PATH` wins
   over any path stored with the profile. A profile path is used only when the
   machine path is not on disk. If the path is wrong, the worker releases its
   lease and stops with one clear sentence that names the missing file.
3. Start one worker for that profile:

   ```powershell
   cd C:\path\to\v4
   $env:DATABASE_URL = "postgresql+psycopg://beacon_app:...@host:5432/postgres?sslmode=require"
   $env:MT5_PROFILE_ENCRYPTION_KEY = "your-fernet-key"
   $env:MT5_EXECUTION_MODE = "queue"
   $env:MT5_TERMINAL_PATH = "C:\Program Files\MetaTrader 5\terminal64.exe"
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
- Per-profile terminal folders for two accounts on one Windows host are not
  built yet (TODO item 2). Use one Windows host per account when needed.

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
