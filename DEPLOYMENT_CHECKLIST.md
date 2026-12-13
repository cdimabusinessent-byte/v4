# Beacon Deployment Checklist

## Before Go-Live

1. Replace `DATABASE_URL` with PostgreSQL and run `alembic upgrade head` against that database.
2. Set `CONTROL_API_KEY`, `TRUSTED_HOSTS`, and `CORS_ALLOWED_ORIGINS` for the real deployed domains.
3. Keep `LIVE_TRADING_ARMED=false` until staging validation is complete.
4. Rotate any previously exposed secrets before adding them back to environment configuration.
5. Set `MT5_PROFILE_ENCRYPTION_KEY` and keep MT5 account credentials only on the dedicated Windows execution host.
6. Exercise `POST /api/risk/emergency-stop` in staging and confirm BUY entries stop while managed exits remain available.
7. Verify `risk_control_state` and `risk_control_events` are included in database backup and incident-retention policies.

## Web And Mobile Topology

1. Run the FastAPI API tier behind TLS termination and a reverse proxy.
2. Point browser and mobile clients only at the public API routes.
3. Do not ship `CONTROL_API_KEY` to browser or mobile clients.
4. Share one PostgreSQL database across all API instances.

## Container (web tier)

1. Set `PORT` from the host's rule. Do not rebuild the image to change the port.
2. Keep `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`. Run `alembic upgrade head` as `beacon_migrator` before you start the container.
3. Expect the health check on `/health` to pass. Docker needs 3 good probes to report `healthy`.
4. The container runs as uid 10001 (`beacon`). Do not add `--user root` to fix a permission error; fix the ownership instead.
5. Set `TRUSTED_HOSTS` and `CORS_ALLOWED_ORIGINS` for the real domain. A wrong value returns 400 on proxied requests.
6. Keep the MT5 worker off the container host. It runs as a Windows process.

## MT5 Execution Constraint

1. The current code is safe for owner-scoped profile storage.
2. For personal testing, keep `MT5_EXECUTION_MODE=direct` on one Windows host.
3. For multi-user development, switch to `MT5_EXECUTION_MODE=queue` and run `python -m app.mt5_worker` on the Windows execution host.
4. Queue mode avoids rewriting the trading service later, but true multi-account live execution still needs one or more dedicated Windows workers per isolated execution context.
