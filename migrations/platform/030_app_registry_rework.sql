-- Rework cross-tenant app registry.
--
-- The previous design lived in module_cj_apps (apps + app_versions +
-- app_subscriptions tables, publisher-tenant-only). It required pages to
-- share a nav_path prefix and was never used in production (no rows
-- anywhere). This migration tears it out and replaces it with a registry
-- backed entirely by apps/catalog.json in S3, plus a stable folder_id
-- + app_uuid pair tagged into the source tenant's nav_tree JSON.
--
-- Source identity now lives on the folder node itself in the source
-- tenant's users.nav_tree (a node gains {folder_id, app_uuid} when
-- marked as an App). Membership = "descendant page leaves under that
-- node," not a nav_path LIKE prefix. Pages installed from an app keep
-- their pages.app_uuid stamp from migration 026 — unchanged.
--
-- pages.app_version (text, was the bundle version string in the old
-- design) becomes source_page_version_id (uuid) — points at the source
-- tenant's page_versions row that was synced. Lets a destination
-- detect drift against the current source pin. No rows exist anywhere,
-- so we drop + add rather than cast.

DROP SCHEMA IF EXISTS module_cj_apps CASCADE;

ALTER TABLE public.pages DROP COLUMN IF EXISTS app_version;
ALTER TABLE public.pages ADD COLUMN IF NOT EXISTS source_page_version_id uuid;
