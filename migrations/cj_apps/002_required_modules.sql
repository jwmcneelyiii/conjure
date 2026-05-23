-- Add explicit required-modules declaration to apps.
--
-- An app declares which module schemas it depends on (e.g.
-- ["module_cj_crm", "module_cj_whiteboard"]). The publish path uses
-- this list (NOT empirical code scanning) to decide what migrations
-- and connections need to exist on destination tenants. Empty array
-- = the app is purely UI / has no data backend, which is allowed but
-- unusual.

ALTER TABLE module_cj_apps.apps
    ADD COLUMN IF NOT EXISTS required_modules jsonb NOT NULL DEFAULT '[]'::jsonb;
