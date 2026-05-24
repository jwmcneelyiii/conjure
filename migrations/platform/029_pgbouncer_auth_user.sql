-- 029_pgbouncer_auth_user.sql
--
-- Sets up the pgbouncer `auth_query` mechanism so pgbouncer can validate
-- per-tenant role credentials by querying PostgreSQL dynamically. Without
-- this, pgbouncer's only option is a static userlist.txt — which can't
-- keep up with rotating per-tenant roles.
--
-- WARNING: must be run by the RDS master user (rds_superuser). The
-- SECURITY DEFINER function inherits its creator's privileges and needs
-- superuser to read pg_catalog.pg_shadow.
--
-- Per-host post-step (NOT automated, do once per RDS host):
--   1. Generate a strong password
--   2. Put it at /conjure/pgbouncer/auth_user_password in SSM
--   3. ALTER ROLE pgbouncer_auth_user WITH LOGIN PASSWORD '<that value>';

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgbouncer_auth_user') THEN
    CREATE ROLE pgbouncer_auth_user;
  END IF;
END
$$;

CREATE OR REPLACE FUNCTION public.pgbouncer_get_auth(p_usename TEXT)
  RETURNS TABLE(usename TEXT, passwd TEXT)
  LANGUAGE sql
  SECURITY DEFINER
  SET search_path = pg_catalog
AS $$
  SELECT usename::TEXT, passwd::TEXT
  FROM pg_catalog.pg_shadow
  WHERE usename = p_usename;
$$;

REVOKE EXECUTE ON FUNCTION public.pgbouncer_get_auth(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.pgbouncer_get_auth(TEXT) TO pgbouncer_auth_user;
