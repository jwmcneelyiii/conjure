-- Drop public.roles.nav_tree. Migration 031 added it on the assumption
-- that the app installer would graft a folder subtree into the
-- destination tenant's Sandbox role nav_tree. That design was wrong:
-- (a) no other code path mutates a role's nav_tree, so there was no
-- consumer; (b) the actual visibility model is publish-app-to-role,
-- which uses the existing per-page publish mechanism — published copies
-- are grouped by `pages.app_slug` at render time in the sidebar, no
-- role-level nav_tree needed.
--
-- The column was harmless (empty array default) but kept around it
-- invites later confusion. IF EXISTS so this also runs cleanly on
-- tenants that didn't apply 031.

ALTER TABLE public.roles DROP COLUMN IF EXISTS nav_tree;
