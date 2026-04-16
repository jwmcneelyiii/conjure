-- ============================================================
-- Platform migration 001 — seed records & supporting schemas
--
-- Creates:
--   1. uploads schema (empty — app populates via ensure_uploads_system)
--   2. tenant_settings table + placeholder row (id=1)
--   3. System roles: Administrator, Public, All Users
--   4. Default admin user (username: admin, password: admin)
--   5. Team Directory system connection (substrate)
--
-- After running, update tenant_settings.jwt_secret_ssm to the
-- correct SSM path for this tenant and change the admin password.
-- ============================================================

-- 1. Tenant settings — seed the singleton row
INSERT INTO public.tenant_settings (id, jwt_secret_ssm)
VALUES (1, '/conjure/tenant/CHANGEME/jwt_secret');

-- 3. System roles
INSERT INTO public.roles (name, description, is_system, can_build)
VALUES
  ('Administrator', 'Full system access', true, true),
  ('Public', 'Unauthenticated public visitors', true, false),
  ('All Users', 'All authenticated internal users', true, false);

-- 4. Default admin user (password: "admin" — change immediately)
INSERT INTO public.users (username, password, email)
VALUES (
  'admin',
  '$2b$12$jBSin3lVcK8T6blGamMC4uT.sipPx.QT0kvBYO1POLlWnlXtoo1dC',
  'admin@localhost'
);

INSERT INTO public.user_roles (user_id, role_id)
SELECT u.id, r.id
FROM public.users u, public.roles r
WHERE u.username = 'admin' AND r.name = 'Administrator';

-- 5. Team Directory — substrate connection (auto-attaches to all internal pages)
INSERT INTO public.connections (name, conn_type, config, is_system, is_substrate, catalog)
VALUES (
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
);
