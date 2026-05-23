-- Sandbox role: the safe-by-default landing zone for app installs.
--
-- When an app is installed on a tenant, its pages and (auto-created)
-- data connections are granted only to this role. The role starts
-- empty — no users assigned — so the install never exposes data to
-- anyone the admin hasn't reviewed. The admin's one switch is
-- assigning users to Sandbox; that grants both page visibility and
-- data access on the newly-installed app.
--
-- Idempotent: only inserts if a role named 'Sandbox' isn't already
-- present, so the migration is safe to re-run on tenants that may
-- already have a hand-created Sandbox.

INSERT INTO public.roles (name, description, is_system, can_build)
SELECT 'Sandbox',
       'Default role for newly-installed apps. Page visibility and data access on auto-created connections are granted only to this role. Users start unassigned; admin opts users in to enable access.',
       true,
       false
WHERE NOT EXISTS (
    SELECT 1 FROM public.roles WHERE name = 'Sandbox'
);
