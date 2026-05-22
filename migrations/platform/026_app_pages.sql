-- App-managed pages.
--
-- Pages that came from an installed app carry app_uuid + app_version + app_slug.
-- These columns are NULL for normal user-authored pages.
--
-- Editability rule (enforced in the API layer, not here): any mutation that
-- changes content/structure of a page with app_uuid IS NOT NULL must be a
-- no-op for tenant users — only the app-install path may update those rows.
-- The exception is moving the enclosing folder (bulk-rename of nav_path
-- prefix), which is allowed because the app declares its folder structure
-- but the tenant chooses where to mount it in their nav.
--
-- app_slug is denormalized from module_cj_apps.apps.slug because that
-- table lives in the publisher tenant's DB (EnvisionData) — there's no
-- cross-DB FK we could use to join. Carrying the slug locally makes
-- "show all pages from app X" queries trivial in the tenant DB.

ALTER TABLE pages
    ADD COLUMN IF NOT EXISTS app_uuid    uuid,
    ADD COLUMN IF NOT EXISTS app_slug    text,
    ADD COLUMN IF NOT EXISTS app_version text;

CREATE INDEX IF NOT EXISTS pages_app_uuid_idx
    ON pages (app_uuid)
    WHERE app_uuid IS NOT NULL;
