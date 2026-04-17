-- ============================================================
-- Platform migration 001 — seed records & supporting schemas (idempotent)
--
-- Creates:
--   1. tenant_settings placeholder row (id=1)
--   2. System roles: Administrator, Public, All Users
--   3. Default admin user (username: admin, password: admin)
--   4. Team Directory system connection (substrate)
--
-- After running, update tenant_settings.jwt_secret_ssm to the
-- correct SSM path for this tenant and change the admin password.
-- ============================================================

-- 1. Tenant settings — seed the singleton row
INSERT INTO public.tenant_settings (id, jwt_secret_ssm)
VALUES (1, '/conjure/tenant/CHANGEME/jwt_secret')
ON CONFLICT (id) DO NOTHING;

-- 2. System roles
INSERT INTO public.roles (name, description, is_system, can_build)
VALUES
  ('Administrator', 'Full system access', true, true),
  ('Public', 'Unauthenticated public visitors', true, false),
  ('All Users', 'All authenticated internal users', true, false)
ON CONFLICT (name) DO NOTHING;

-- 3. Default admin user (password: "admin" — change immediately)
INSERT INTO public.users (username, password, email)
VALUES (
  'admin',
  '$2b$12$jBSin3lVcK8T6blGamMC4uT.sipPx.QT0kvBYO1POLlWnlXtoo1dC',
  'admin@localhost'
)
ON CONFLICT (username) DO NOTHING;

INSERT INTO public.user_roles (user_id, role_id)
SELECT u.id, r.id
FROM public.users u, public.roles r
WHERE u.username = 'admin' AND r.name = 'Administrator'
ON CONFLICT (user_id, role_id) DO NOTHING;

-- 4. Team Directory — substrate connection (auto-attaches to all internal pages)
-- Only insert if no Team Directory connection exists
INSERT INTO public.connections (name, conn_type, config, is_system, is_substrate, catalog)
SELECT
  'Team Directory',
  'postgres',
  '{"_system": true}'::jsonb,
  true,
  true,
  '{
    "schemas": [{
      "name": "team_directory",
      "tables": [{
        "name": "users",
        "row_key": "id",
        "description": "Internal user directory. Read-only. Use for resolving assignee/owner/created_by fields to a display_name.",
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
  }'::jsonb
WHERE NOT EXISTS (
  SELECT 1 FROM public.connections WHERE name = 'Team Directory' AND is_system = true
);
