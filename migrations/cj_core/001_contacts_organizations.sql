-- ============================================================
-- module_cj_core
-- Foundational contacts & organizations substrate
-- Owned by EnvisionData. Super-admin only for DDL.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS module_cj_core;
GRANT USAGE ON SCHEMA module_cj_core TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_core GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;

-- ------------------------------------------------------------
-- organizations
-- ------------------------------------------------------------
CREATE TABLE module_cj_core.organizations (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name             text NOT NULL,
    website          text,
    phone            text,
    address          text,
    notes            text,
    source           text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    deleted_at       timestamptz
);

CREATE INDEX idx_cj_core_orgs_name
    ON module_cj_core.organizations (lower(name))
    WHERE deleted_at IS NULL;

-- ------------------------------------------------------------
-- contacts
-- ------------------------------------------------------------
CREATE TABLE module_cj_core.contacts (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id  uuid REFERENCES module_cj_core.organizations(id) ON DELETE SET NULL,
    first_name       text,
    last_name        text,
    email            text,
    phone            text,
    title            text,
    notes            text,
    source           text,
    marketing_opt_in boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    deleted_at       timestamptz
);

CREATE INDEX idx_cj_core_contacts_email
    ON module_cj_core.contacts (lower(email))
    WHERE deleted_at IS NULL;

CREATE INDEX idx_cj_core_contacts_org
    ON module_cj_core.contacts (organization_id)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_cj_core_contacts_lname
    ON module_cj_core.contacts (lower(last_name))
    WHERE deleted_at IS NULL;

-- ------------------------------------------------------------
-- updated_at trigger
-- ------------------------------------------------------------
CREATE OR REPLACE FUNCTION module_cj_core.set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_cj_core_orgs_updated_at
    BEFORE UPDATE ON module_cj_core.organizations
    FOR EACH ROW EXECUTE FUNCTION module_cj_core.set_updated_at();

CREATE TRIGGER trg_cj_core_contacts_updated_at
    BEFORE UPDATE ON module_cj_core.contacts
    FOR EACH ROW EXECUTE FUNCTION module_cj_core.set_updated_at();
