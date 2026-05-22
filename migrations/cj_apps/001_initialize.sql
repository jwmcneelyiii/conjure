--
-- Module cj_apps — app registry and publishing infrastructure.
--
-- This module is installed only on the publisher tenant (EnvisionData).
-- Other tenants don't have these tables — they only carry per-tenant
-- app columns on pages (see platform migration 026_app_pages.sql).
--
-- Three tables:
--
--   apps             — the catalog of apps the publisher publishes.
--                      slug is human-readable, uuid is the stable identity
--                      that travels into installed tenants' page rows.
--
--   app_versions     — every published version. Immutable once published.
--                      bundle_s3_key points at bundle.json in the apps
--                      S3 bucket. required_modules lists the module
--                      schemas this version depends on (install fails on
--                      a tenant missing any of them).
--
--   app_subscriptions — which tenants are subscribed to which apps.
--                       last_installed_version lags current_version
--                       briefly during a publish fan-out. last_error
--                       holds the most recent failure detail per
--                       (app, tenant) for the rollout view.
--

CREATE SCHEMA IF NOT EXISTS module_cj_apps;
GRANT USAGE ON SCHEMA module_cj_apps TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_apps GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_apps GRANT USAGE, SELECT ON SEQUENCES TO conjure_app;

--
-- Tables
--

CREATE TABLE IF NOT EXISTS module_cj_apps.apps (
    uuid               uuid        DEFAULT gen_random_uuid() NOT NULL,
    slug               text        NOT NULL,
    name               text,
    description        text,
    current_version    text,
    publishing_lock_at timestamptz,
    created_at         timestamptz DEFAULT now() NOT NULL,
    updated_at         timestamptz DEFAULT now() NOT NULL
);

CREATE TABLE IF NOT EXISTS module_cj_apps.app_versions (
    app_uuid         uuid        NOT NULL,
    version          text        NOT NULL,
    bundle_s3_key    text        NOT NULL,
    required_modules jsonb       DEFAULT '[]'::jsonb,
    notes            text,
    published_at     timestamptz DEFAULT now() NOT NULL
);

CREATE TABLE IF NOT EXISTS module_cj_apps.app_subscriptions (
    app_uuid                  uuid        NOT NULL,
    tenant_id                 text        NOT NULL,
    subscribed_at             timestamptz DEFAULT now() NOT NULL,
    last_installed_version    text,
    last_install_attempted_at timestamptz,
    last_install_succeeded_at timestamptz,
    last_error                text
);

--
-- Constraints
--

DO $$ BEGIN ALTER TABLE module_cj_apps.apps              ADD CONSTRAINT apps_pkey               PRIMARY KEY (uuid);              EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE module_cj_apps.apps              ADD CONSTRAINT apps_slug_unique        UNIQUE      (slug);              EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE module_cj_apps.app_versions      ADD CONSTRAINT app_versions_pkey       PRIMARY KEY (app_uuid, version); EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN ALTER TABLE module_cj_apps.app_subscriptions ADD CONSTRAINT app_subscriptions_pkey  PRIMARY KEY (app_uuid, tenant_id); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

--
-- Indexes
--

CREATE INDEX IF NOT EXISTS idx_app_versions_published  ON module_cj_apps.app_versions      (app_uuid, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_app_subscriptions_tenant ON module_cj_apps.app_subscriptions (tenant_id);
