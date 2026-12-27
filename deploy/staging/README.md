# Beacon v4 staging setup

1. Create a managed Postgres database. Use `deploy/postgres/roles.sql` to set up roles.
2. Copy `deploy/staging/staging.env.example` to `.env.staging`. Fill in the secrets.
3. Build and run the container from `Dockerfile`.
4. Run `alembic upgrade head` against the staging database.
5. Seed a TRADER user: `DATABASE_URL=... python scripts/seed_staging_trader.py`.
6. Verify `/health` returns 200.
7. Sign in as the seeded TRADER user and run the live stream, voice, and managed staging checks.

Notes:
- Keep `DRY_RUN=true` and `LIVE_TRADING_ENABLED=false` in staging.
- Do not use production data or production keys.
- Store secrets in your host's secret manager, not in git.
