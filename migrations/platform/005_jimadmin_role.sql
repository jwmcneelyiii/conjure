-- ============================================================
-- Platform migration 005 — assign jimadmin to Administrator role
--
-- The superadmin flag (004) gates the SuperAdmin panel, but the
-- admin console itself requires the Administrator role. Without
-- this assignment jimadmin can't reach the admin UI at all.
-- ============================================================

INSERT INTO public.user_roles (user_id, role_id)
SELECT u.id, r.id
FROM public.users u, public.roles r
WHERE u.username = 'jimadmin' AND r.name = 'Administrator'
ON CONFLICT (user_id, role_id) DO NOTHING;
