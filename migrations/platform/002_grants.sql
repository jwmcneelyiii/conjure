-- ============================================================
-- Platform migration 002 — grant conjure_app access
--
-- The DDL runs as conjure_admin. Without explicit GRANTs the
-- application user (conjure_app) cannot read or write any tables.
-- ============================================================

-- public schema
GRANT USAGE ON SCHEMA public TO conjure_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO conjure_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO conjure_app;

-- team_directory schema (read-only view)
GRANT USAGE ON SCHEMA team_directory TO conjure_app;
GRANT SELECT ON ALL TABLES IN SCHEMA team_directory TO conjure_app;

-- uploads schema (app creates tables dynamically)
GRANT USAGE, CREATE ON SCHEMA uploads TO conjure_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA uploads TO conjure_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA uploads TO conjure_app;

-- module_cj_core schema
GRANT USAGE ON SCHEMA module_cj_core TO conjure_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA module_cj_core TO conjure_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA module_cj_core TO conjure_app;

-- Ensure future tables created by conjure_admin are also accessible
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA uploads GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA uploads GRANT USAGE, SELECT ON SEQUENCES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_core GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_core GRANT USAGE, SELECT ON SEQUENCES TO conjure_app;
