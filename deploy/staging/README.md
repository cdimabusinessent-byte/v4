# Beacon staging setup

Verified against the code on 2026-12-30 (`production-readiness` @ `a374e29`). For the full live deployment and
publishing procedure, use [`../../LIVE_DEPLOYMENT.md`](../../LIVE_DEPLOYMENT.md).
This file is only the short staging recipe.

1. Create a managed PostgreSQL database. Use
   `deploy/supabase/bootstrap.sql` (Supabase) or `deploy/postgres/roles.sql`
   to create `beacon_migrator` and `beacon_app`.
2. Copy `deploy/staging/staging.env.example` to `.env.staging`. Fill in the
   secrets. Keep the file out of git.
3. Run migrations as the migrator before the web tier starts:
   `MIGRATION_DATABASE_URL=... alembic upgrade head`. Check the head with
   `alembic heads` (currently `20261230_000068_billing_webhook_rls`).
4. Build and run the container from `Dockerfile`, for example:
   `docker compose up -d --build`.
5. Seed the first TRADER user:
   `DATABASE_URL=... python scripts/seed_staging_trader.py`.
   The password prints once; store it in a secret manager.
6. Verify `/health` returns `{"status":"ok"}` and one login works.
7. Sign in as the seeded TRADER user and run the live stream, voice, and
   managed staging checks.

Notes:

- Keep `DRY_RUN=true`, `LIVE_TRADING_ARMED=false`, and
  `SAAS_REGISTRATION_ENABLED=false` in staging.
- Use `MT5_EXECUTION_MODE=queue` in staging and production; run the MT5 worker
  only on Windows.
- Do not use production data or production keys in staging.
- Store secrets in your host's secret manager, not in git.
- A real provider check for the AI companion stream/voice and a managed
  Supabase P1/P2 re-run are still open items.
