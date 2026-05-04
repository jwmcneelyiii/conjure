-- ============================================================
-- module_cj_crm (idempotent)
-- CRM: companies, contacts, deals (pipeline), activities
-- Owned by EnvisionData. Super-admin only for DDL.
-- ============================================================

CREATE SCHEMA IF NOT EXISTS module_cj_crm;
GRANT USAGE ON SCHEMA module_cj_crm TO conjure_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA module_cj_crm GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO conjure_app;

-- ------------------------------------------------------------
-- updated_at trigger function
-- ------------------------------------------------------------
CREATE OR REPLACE FUNCTION module_cj_crm.set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ------------------------------------------------------------
-- companies
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.companies (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text,
    industry    text,
    website     text,
    size        text,
    address     text,
    phone       text,
    notes       text,
    created_at  timestamptz DEFAULT now(),
    updated_at  timestamptz DEFAULT now()
);

-- ------------------------------------------------------------
-- contacts
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.contacts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid REFERENCES module_cj_crm.companies(id) ON DELETE SET NULL,
    first_name  text,
    last_name   text,
    email       text,
    phone       text,
    title       text,
    source      text,
    status      text DEFAULT 'active',
    notes       text,
    created_at  timestamptz DEFAULT now(),
    updated_at  timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_cj_crm_contacts_company
    ON module_cj_crm.contacts (company_id);

-- ------------------------------------------------------------
-- deal_stages (pipeline definition)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.deal_stages (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name         text,
    sort_order   integer DEFAULT 0,
    color        text,
    is_terminal  boolean DEFAULT false,
    created_at   timestamptz DEFAULT now(),
    updated_at   timestamptz DEFAULT now()
);

-- ------------------------------------------------------------
-- deals
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.deals (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title           text,
    company_id      uuid REFERENCES module_cj_crm.companies(id) ON DELETE SET NULL,
    stage_id        uuid REFERENCES module_cj_crm.deal_stages(id),
    value           numeric(12,2),
    probability     integer DEFAULT 50,
    expected_close  date,
    owner           text,
    source          text,
    lost_reason     text,
    notes           text,
    created_at      timestamptz DEFAULT now(),
    updated_at      timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_cj_crm_deals_company
    ON module_cj_crm.deals (company_id);

CREATE INDEX IF NOT EXISTS idx_cj_crm_deals_stage
    ON module_cj_crm.deals (stage_id);

-- ------------------------------------------------------------
-- deal_contacts (many-to-many)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.deal_contacts (
    deal_id     uuid REFERENCES module_cj_crm.deals(id) ON DELETE CASCADE,
    contact_id  uuid REFERENCES module_cj_crm.contacts(id) ON DELETE CASCADE,
    role        text,
    PRIMARY KEY (deal_id, contact_id)
);

-- ------------------------------------------------------------
-- activities (calls, emails, meetings, notes)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS module_cj_crm.activities (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    type         text,
    contact_id   uuid REFERENCES module_cj_crm.contacts(id) ON DELETE SET NULL,
    deal_id      uuid REFERENCES module_cj_crm.deals(id) ON DELETE SET NULL,
    company_id   uuid REFERENCES module_cj_crm.companies(id) ON DELETE SET NULL,
    subject      text,
    description  text,
    date         timestamptz DEFAULT now(),
    duration     integer,
    completed    boolean DEFAULT true,
    created_at   timestamptz DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_cj_crm_activities_contact
    ON module_cj_crm.activities (contact_id);

CREATE INDEX IF NOT EXISTS idx_cj_crm_activities_deal
    ON module_cj_crm.activities (deal_id);

CREATE INDEX IF NOT EXISTS idx_cj_crm_activities_date
    ON module_cj_crm.activities (date DESC);

-- ------------------------------------------------------------
-- triggers
-- ------------------------------------------------------------
DROP TRIGGER IF EXISTS trg_cj_crm_companies_updated_at ON module_cj_crm.companies;
CREATE TRIGGER trg_cj_crm_companies_updated_at
    BEFORE UPDATE ON module_cj_crm.companies
    FOR EACH ROW EXECUTE FUNCTION module_cj_crm.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_crm_contacts_updated_at ON module_cj_crm.contacts;
CREATE TRIGGER trg_cj_crm_contacts_updated_at
    BEFORE UPDATE ON module_cj_crm.contacts
    FOR EACH ROW EXECUTE FUNCTION module_cj_crm.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_crm_deal_stages_updated_at ON module_cj_crm.deal_stages;
CREATE TRIGGER trg_cj_crm_deal_stages_updated_at
    BEFORE UPDATE ON module_cj_crm.deal_stages
    FOR EACH ROW EXECUTE FUNCTION module_cj_crm.set_updated_at();

DROP TRIGGER IF EXISTS trg_cj_crm_deals_updated_at ON module_cj_crm.deals;
CREATE TRIGGER trg_cj_crm_deals_updated_at
    BEFORE UPDATE ON module_cj_crm.deals
    FOR EACH ROW EXECUTE FUNCTION module_cj_crm.set_updated_at();
