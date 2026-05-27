-- Rename connections.is_system → is_builtin to disambiguate from the
-- per-config `_system` flag (set by the "Use System Credentials" UI
-- toggle and `auto_system_connection` in src/db.py). The two flags
-- meant different things and code paths kept conflating them:
--
--   * `is_builtin` (this column)  — platform-shipped connection that
--     the user should not be able to edit/delete (Uploads,
--     Team Directory). Set only by seed migrations + the platform.
--   * `config._system`            — user-toggleable flag meaning
--     "ride the tenant pool instead of carrying own credentials".
--     Set via the admin UI on any postgres connection.
--
-- The previous shared name caused `/admin/connections/{id}/test` to
-- ignore config._system and try to dial a stripped host, returning a
-- bogus 400 right after a successful save.
--
-- Originally landed as 030_connections_is_builtin.sql; renumbered to
-- 033 to resolve a duplicate-030 collision with 030_app_registry_rework.sql.
-- The DO block makes the ALTER idempotent on tenants that ran the
-- old 030 filename; the DELETE cleans the phantom _migrations row
-- so those tenants converge on a single record after this runs.

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'public'
           AND table_name   = 'connections'
           AND column_name  = 'is_system'
    ) THEN
        ALTER TABLE public.connections RENAME COLUMN is_system TO is_builtin;
    END IF;
END $$;

DELETE FROM _migrations
 WHERE module   = 'platform'
   AND filename = '030_connections_is_builtin.sql';
