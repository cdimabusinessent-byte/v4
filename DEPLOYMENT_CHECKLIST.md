# Beacon Deployment Checklist

Use this checklist with [`LIVE_DEPLOYMENT.md`](LIVE_DEPLOYMENT.md), which has
the exact commands and verified values. Checked against the code on
2026-12-29; migration head `20261229_000062_mt5_profile_algo_trading`.

## Before Go-Live

1. [ ] PostgreSQL database created (Supabase target).
2. [ ] `deploy/supabase/bootstrap.sql` run: `beacon_app` (`NOBYPASSRLS`, DML)
       and `beacon_migrator` (DDL) exist; `anon`/`authenticated` revoked.
3. [ ] `MIGRATION_DATABASE_URL` set and `alembic upgrade head` run as
       `beacon_migrator` (or the project owner if `BYPASSRLS` was refused).
       Confirm `alembic heads` shows `20261229_000062_mt5_profile_algo_trading`.
4. [ ] Web tier secrets set in the host secret store: `DATABASE_URL`
       (`beacon_app`, session pooler port 5432), `SAAS_CSRF_SIGNING_KEY`
       (32+ random characters, not the development key),
       `MT5_PROFILE_ENCRYPTION_KEY` (Fernet), `CONTROL_API_KEY`.
5. [ ] `TRUSTED_HOSTS` includes every host the proxy forwards
       (`beacon.go4wealth.org,beacon-go4wealth.fly.dev` in `fly.toml`).
6. [ ] `CORS_ALLOWED_ORIGINS` is the public origin.
7. [ ] Production posture: `ENVIRONMENT=production`,
       `SAAS_AUTH_REQUIRED=true`, `SAAS_COOKIE_SECURE=true`,
       `SAAS_REGISTRATION_ENABLED=false`,
       `LEGACY_CONTROL_API_ENABLED=false`,
       `DATABASE_RUN_MIGRATIONS_ON_STARTUP=false`,
       `MT5_EXECUTION_MODE=queue`, `EXECUTION_PROVIDER=mt5`.
8. [ ] `LIVE_TRADING_ARMED=false` and `SAAS_REGISTRATION_ENABLED=false`
       until the P5 gates pass.
9. [ ] Web tier deployed (`fly deploy --ha=false`) and **one** Machine is
       running (`fly machines list -a beacon-go4wealth`).
10. [ ] Netlify site built with `python3 tools/netlify_build.py`, publish
        directory `dist`, and `WEB_TIER_ORIGIN=https://beacon-go4wealth.fly.dev`.
11. [ ] Public origin serves `/health`, `/manifest.webmanifest`, `/sw.js`, and
        `/offline`.
12. [ ] First user created with `scripts/seed_staging_trader.py`; password
        stored in a secret manager. Platform admin granted only on demand with
        `python -m app.platform_admin grant --email ...` while
        `SAAS_PLATFORM_ADMIN_ENABLED=true`.
13. [ ] Windows worker host ready: MetaTrader 5 installed and logged in, Auto
        Trading on, `MT5_TERMINAL_PATH` set, `MT5_EXECUTION_MODE=queue`,
        `DATABASE_URL` uses `beacon_app`, same Fernet key. One worker per
        active tenant/profile (`python -m app.mt5_worker --tenant-id ... --profile-id ...`
        or `python -m app.mt5_supervisor`).
14. [ ] Operations "Server view" shows the live worker lease; Administration
        shows Algo trading as On (not Off/Unknown).
15. [ ] Emergency entry halt tested in staging: BUY entries stop, managed
        exits remain available.
16. [ ] Verified backup and restore drill recorded in `restore_drill_records`.
17. [ ] `risk_control_state` and `risk_control_events` included in backup and
        retention policy.
18. [ ] Previously exposed secrets rotated. Do not reuse old values.

## Do Not

- Do not run the MT5 worker in a Linux container. It needs Windows and a
  desktop session.
- Do not use the transaction pooler (6543) for the app or worker; use session
  pooler 5432.
- Do not start two Fly Machines with plain `fly deploy`; always add `--ha=false`.
- Do not enable public registration or live trading before the P5 release
  gates pass.
- Do not run `alembic downgrade` on live data without a tested downgrade plan
  and a verified backup.
