-- ============================================================
-- Platform migration 003
-- Team Directory: a read-only data connection exposing a curated
-- view of users for FK joins on assignee/owner/created_by fields.
--
-- Marked is_substrate so it auto-attaches to every internal /
-- widget page without the user having to add it. Public-target
-- pages never see it.
--
-- The connection points back at the platform DB (config._system
-- = true) so the postgres handler reuses the existing pool.
--
-- Read-only is enforced two ways:
--   1. The catalog grants only "read" perms (via the "*" wildcard
--      meaning "all non-Public roles").
--   2. No INSERT/UPDATE/DELETE possible against a SQL view backed
--      by a different table without explicit triggers — and we
--      don't add any.
-- ============================================================

ALTER TABLE connections ADD COLUMN is_substrate boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN connections.is_substrate IS
  'When true, this connection auto-attaches to every non-Public-targeted page in capability_context, regardless of the page''s explicit connection_ids selection.';

-- Schema + view: exposes only the curated columns, derived from
-- public.users live (no denormalization, always fresh).
CREATE SCHEMA IF NOT EXISTS team_directory;

CREATE OR REPLACE VIEW team_directory.users AS
SELECT
  id,
  username AS display_name,
  email,
  (deactivated_at IS NULL) AS active
FROM public.users;

COMMENT ON VIEW team_directory.users IS
  'Read-only projection of public.users for widget FK resolution. NEVER add password, role, or session columns here.';

-- Register as a system connection. Idempotent: if you re-run the
-- migration after manual edits, drop the row first or wrap in a
-- DELETE WHERE name='Team Directory' AND is_system clause.
INSERT INTO connections (name, conn_type, config, is_system, is_substrate, catalog)
VALUES (
  'Team Directory',
  'postgres',
  '{"_system": true}'::jsonb,
  true,
  true,
  $catalog$
  {
    "schemas": [{
      "name": "team_directory",
      "tables": [{
        "name": "users",
        "row_key": "id",
        "description": "Internal user directory. Read-only. Use for resolving assignee/owner/created_by fields to a display_name. Public pages cannot see this table.",
        "fields": [
          {"name": "id",           "type": "uuid"},
          {"name": "display_name", "type": "text"},
          {"name": "email",        "type": "text"},
          {"name": "active",       "type": "boolean", "description": "false when the user has been deactivated"}
        ],
        "permissions": {
          "*": {"read": true}
        }
      }]
    }]
  }
  $catalog$::jsonb
);
