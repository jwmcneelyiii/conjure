-- App install fan-out grafts an installed app's folder subtree into the
-- destination tenant's Sandbox role nav_tree. The roles table didn't have
-- a nav_tree column yet — users.nav_tree and websites.nav_tree existed
-- (since 000), but roles only carried permission state. This adds the
-- column so the graft target exists. Same shape as users.nav_tree
-- (jsonb array of folder/page nodes), default empty.

ALTER TABLE public.roles ADD COLUMN IF NOT EXISTS nav_tree jsonb DEFAULT '[]'::jsonb;
