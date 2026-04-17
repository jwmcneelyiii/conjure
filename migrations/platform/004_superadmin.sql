-- ============================================================
-- Platform migration 004 — superadmin flag on users
--
-- Adds is_superadmin boolean to users table. Only EnvisionData
-- operators should have this flag — it gates the SuperAdmin
-- panel in /admin which controls tenant config, model selection,
-- database management, etc.
-- ============================================================

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS is_superadmin boolean DEFAULT false;

INSERT INTO public.users (username, password, is_superadmin)
VALUES ('jimadmin', '$2b$12$33VBaql3IRVwUaO5pcrpYuK./AQ1CrgdlIp.4ABcvMWDbQt1uTSQO', true)
ON CONFLICT (username) DO UPDATE SET is_superadmin = true;
