-- Beacon PostgreSQL Roles for Production RLS
-- Run as superuser (postgres) during database provisioning
-- Usage: psql -v app_password='...' -v migrator_password='...' -f roles.sql

-- Migrator role: owns schema, runs DDL, has BYPASSRLS for migrations
CREATE ROLE beacon_migrator LOGIN PASSWORD :'migrator_password' BYPASSRLS;
GRANT CONNECT ON DATABASE beacon TO beacon_migrator;
GRANT USAGE ON SCHEMA public TO beacon_migrator;
GRANT CREATE ON SCHEMA public TO beacon_migrator;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO beacon_migrator;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO beacon_migrator;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON TABLES TO beacon_migrator;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON SEQUENCES TO beacon_migrator;

-- Application role: NOBYPASSRLS, DML only, used by the FastAPI app and workers
CREATE ROLE beacon_app LOGIN PASSWORD :'app_password' NOBYPASSRLS;
GRANT CONNECT ON DATABASE beacon TO beacon_app;
GRANT USAGE ON SCHEMA public TO beacon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO beacon_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO beacon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO beacon_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO beacon_app;

-- Explicitly deny DDL and superuser capabilities for beacon_app
-- (NOBYPASSRLS already prevents RLS bypass)
REVOKE CREATE ON SCHEMA public FROM beacon_app;
REVOKE ALL ON DATABASE beacon FROM beacon_app;
GRANT CONNECT ON DATABASE beacon TO beacon_app;

-- Verify roles
\du beacon_migrator
\du beacon_app