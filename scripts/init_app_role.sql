-- RBAC Phase C runtime-role bootstrap (fresh PostgreSQL volumes only).
--
-- docker-entrypoint-initdb.d scripts run ONCE, when the data directory is
-- empty.  On an existing volume this file does not rerun: roll the split
-- forward on a live database by creating the role as the migrator and
-- letting the API boot grant DML (main._ensure_rls does that whenever
-- MSOE_PG_APP_USER is set and names an existing role).
--
-- The role is deliberately boring: LOGIN only, no superuser, no BYPASSRLS,
-- no CREATEDB/CREATEROLE, and no TRUNCATE/REFERENCES/TRIGGER grants — just
-- DML on public tables/sequences, current and future (default privileges
-- for tables the migrator creates at boot).
--
-- The password below is the compose development default and MUST be rotated
-- (ALTER ROLE msoe_app PASSWORD ...) anywhere real data lives; the API only
-- uses this role when MSOE_PG_APP_USER/MSOE_PG_APP_PASSWORD are set.
--
-- CREATE on schema public is granted because several modules still run lazy
-- CREATE TABLE IF NOT EXISTS convergence (audit_log, clinic, trace, ...).
-- Residual risk: the app role could create shadow tables.  Remove CREATE
-- once boot owns every DDL statement.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'msoe_app') THEN
        CREATE ROLE msoe_app LOGIN PASSWORD 'msoe_app_2026'
            NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    ELSE
        ALTER ROLE msoe_app WITH LOGIN PASSWORD 'msoe_app_2026'
            NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END $$;

GRANT USAGE, CREATE ON SCHEMA public TO msoe_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO msoe_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO msoe_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO msoe_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO msoe_app;
