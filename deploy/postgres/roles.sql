-- Beacon PostgreSQL roles for production RLS.
-- Run as a superuser during database provisioning:
--   psql -v app_password='...' -v migrator_password='...' -f roles.sql
--
-- beacon_migrator owns DDL and has BYPASSRLS; use it only for Alembic.
-- beacon_app is the runtime role for FastAPI and workers; it has NOBYPASSRLS.

\set ON_ERROR_STOP on

-- Create the roles when missing, then always refresh their passwords/attributes.
SELECT format('CREATE ROLE beacon_migrator LOGIN PASSWORD %L BYPASSRLS', :'migrator_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_migrator') \gexec
ALTER ROLE beacon_migrator WITH LOGIN PASSWORD :'migrator_password' BYPASSRLS;

SELECT format('CREATE ROLE beacon_app LOGIN PASSWORD %L NOBYPASSRLS', :'app_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'beacon_app') \gexec
ALTER ROLE beacon_app WITH LOGIN PASSWORD :'app_password' NOBYPASSRLS;

-- Connect privileges are database-name agnostic (Supabase uses postgres, not beacon).
DO $$
BEGIN
    EXECUTE format('REVOKE ALL ON DATABASE %I FROM beacon_app', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO beacon_app', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO beacon_migrator', current_database());
END
$$;

-- Schema privileges: migrator can create objects, app can use them but not create.
GRANT USAGE, CREATE ON SCHEMA public TO beacon_migrator;
GRANT USAGE ON SCHEMA public TO beacon_app;
REVOKE CREATE ON SCHEMA public FROM beacon_app;

-- Existing objects.
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO beacon_migrator;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO beacon_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beacon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beacon_app;

-- Future objects created by beacon_migrator must be usable by both roles.
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT ALL PRIVILEGES ON TABLES TO beacon_migrator;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT ALL PRIVILEGES ON SEQUENCES TO beacon_migrator;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beacon_app;
ALTER DEFAULT PRIVILEGES FOR ROLE beacon_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO beacon_app;

-- Keep RLS enforcement explicit for the runtime role.
ALTER ROLE beacon_app SET row_security = on;

-- Verify roles (no passwords are printed).
\du beacon_migrator
\du beacon_app
