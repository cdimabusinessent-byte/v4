-- Beacon Supabase bootstrap: roles, grants, and Data API lock-down.
--
-- Run in the Supabase SQL editor, in ONE session, in this order:
--
--   SET beacon.app_password = 'a-long-random-password';
--   SET beacon.migrator_password = 'another-long-random-password';
--   -- then run this whole file
--
-- The passwords come from the session, so this file is safe to commit.
-- After this script: run `alembic upgrade head` as beacon_migrator, then
-- re-run only the "existing objects" grant block at the bottom if new
-- tables were created by another role.
--
-- Idempotent: safe to run more than once. No psql meta-commands, because the
-- Supabase SQL editor does not support them.

DO $$
DECLARE
    app_pw      text := nullif(current_setting('beacon.app_password', true), '');
    migrator_pw text := nullif(current_setting('beacon.migrator_password', true), '');
BEGIN
    IF app_pw IS NULL OR migrator_pw IS NULL THEN
        RAISE EXCEPTION
            'Set the passwords first: SET beacon.app_password = ''...''; SET beacon.migrator_password = ''...'';';
    END IF;

    -- beacon_app: runtime role for the web tier and workers. Never bypasses RLS.
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_app') THEN
        EXECUTE format('CREATE ROLE beacon_app LOGIN NOBYPASSRLS PASSWORD %L', app_pw);
    END IF;
    EXECUTE format('ALTER ROLE beacon_app WITH LOGIN NOBYPASSRLS PASSWORD %L', app_pw);
    -- row_security=on makes an accidental owner-style read still enforce policies.
    EXECUTE 'ALTER ROLE beacon_app SET row_security = on';

    -- beacon_migrator: owns DDL. It wants BYPASSRLS so FORCE RLS tables accept
    -- its writes. Some plans do not let the project owner grant that; in that
    -- case the notice below tells you to migrate as the project owner instead.
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_migrator') THEN
        EXECUTE format('CREATE ROLE beacon_migrator LOGIN PASSWORD %L', migrator_pw);
    END IF;
    EXECUTE format('ALTER ROLE beacon_migrator WITH LOGIN PASSWORD %L', migrator_pw);

    BEGIN
        EXECUTE 'ALTER ROLE beacon_migrator BYPASSRLS';
        RAISE NOTICE 'beacon_migrator has BYPASSRLS.';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE
            'Could not grant BYPASSRLS to beacon_migrator. Run migrations as the project owner instead, and keep beacon_app as the runtime role.';
    END;
END
$$;

-- Connect rights on whatever database this session is using (Supabase uses
-- "postgres"; other environments may differ).
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM beacon_app', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO beacon_app', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO beacon_migrator', current_database());
END
$$;

-- Schema rights: migrator creates objects, app only uses them.
GRANT USAGE, CREATE ON SCHEMA public TO beacon_migrator;
GRANT USAGE ON SCHEMA public TO beacon_app;
REVOKE CREATE ON SCHEMA public FROM beacon_app;

-- Existing objects.
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO beacon_migrator;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO beacon_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beacon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beacon_app;

-- Future objects created by the migrator must be usable by both roles.
-- ALTER DEFAULT PRIVILEGES FOR ROLE needs membership in that role, and the
-- Supabase postgres role is not a superuser, so it fails with 42501 without
-- this grant. The executor created beacon_migrator, so it can join it.
DO $$
BEGIN
    EXECUTE format('GRANT beacon_migrator TO %I', current_user);
EXCEPTION WHEN others THEN
    RAISE NOTICE 'Could not grant beacon_migrator to %: %', current_user, SQLERRM;
END
$$;

ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT ALL PRIVILEGES ON TABLES TO beacon_migrator;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT ALL PRIVILEGES ON SEQUENCES TO beacon_migrator;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beacon_app;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO beacon_app;

-- Lock down the unused Data API surface. The app talks SQLAlchemy, not
-- PostgREST, so anon/authenticated need nothing on application tables.
-- Skip this block on a plain PostgreSQL server that has no such roles.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated';
        EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated';
        EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated';
        RAISE NOTICE 'Revoked anon/authenticated access on schema public.';
    ELSE
        RAISE NOTICE 'anon/authenticated roles not found; skipped the Data API lock-down.';
    END IF;
END
$$;

-- Verify (prints one row per role; no passwords).
SELECT rolname, rolsuper, rolbypassrls, rolcanlogin
FROM pg_roles
WHERE rolname IN ('beacon_app', 'beacon_migrator')
ORDER BY rolname;
