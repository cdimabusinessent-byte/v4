# Windows MT5 Worker Runbook

## Prerequisites
- Windows PC with MetaTrader 5 installed.
- Python 3.11+ and project dependencies installed.
- A valid `.env` or `.env.worker` with `DATABASE_URL`, `MT5_PROFILE_ENCRYPTION_KEY`, and `MT5_WORKER_POLL_SECONDS`.

## Steps
1. Create an MT5 profile in the web app for this machine. Note the profile id and tenant id.
2. Validate the terminal path:
   - The profile's `terminal_path` must point to `terminal64.exe`.
3. Start the worker for that profile:
   ```powershell
   cd C:\path\to\v4
   $env:DATABASE_URL = "postgresql+psycopg://beacon_app:...@.../postgres?sslmode=require"
   $env:MT5_PROFILE_ENCRYPTION_KEY = "your-fernet-key"
   python -m app.mt5_worker --tenant-id <tenant_id> --profile-id <profile_id>
   ```
4. Check the web app shows the worker lease as active.
5. Run one queued dry-run job and confirm it completes.

## Notes
- One worker process per MT5 profile. Do not share a process across profiles.
- Keep the worker running; if it stops, queued jobs wait.
- Logs are written to stdout. Redirect to a file if needed.

## Automatic start (supervisor)
Instead of starting one worker by hand, run the supervisor on the Windows host:
```powershell
python -m app.mt5_supervisor
```
It starts one worker for every MT5 profile in the database and restarts any that stop.

## Start automatically on Windows boot
1. Open PowerShell as your user.
2. Run `scripts/install_desktop_connector_task.ps1`.
3. The task starts the connector at logon and restarts it if it stops.

The connector also restarts any worker that stops unexpectedly.
