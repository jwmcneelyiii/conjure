-- ============================================================
-- module_cj_crm: reps + owner_id on existing entities
-- ============================================================

CREATE TABLE IF NOT EXISTS module_cj_crm.reps (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid REFERENCES public.users(id) ON DELETE SET NULL,
    name        text,
    email       text,
    phone       text,
    territory   text,
    role        text,           -- e.g. 'sdr', 'ae', 'manager'
    manager_id  uuid REFERENCES module_cj_crm.reps(id) ON DELETE SET NULL,
    quota       numeric(12,2),
    active      boolean DEFAULT true,
    created_at  timestamptz DEFAULT now(),
    updated_at  timestamptz DEFAULT now()
);

DROP TRIGGER IF EXISTS trg_cj_crm_reps_updated_at ON module_cj_crm.reps;
CREATE TRIGGER trg_cj_crm_reps_updated_at
    BEFORE UPDATE ON module_cj_crm.reps
    FOR EACH ROW EXECUTE FUNCTION module_cj_crm.set_updated_at();

-- Add owner_id (FK) alongside existing free-text owner on deals;
-- and add owner_id to companies, contacts, activities.
ALTER TABLE module_cj_crm.deals
    ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES module_cj_crm.reps(id) ON DELETE SET NULL;

ALTER TABLE module_cj_crm.companies
    ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES module_cj_crm.reps(id) ON DELETE SET NULL;

ALTER TABLE module_cj_crm.contacts
    ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES module_cj_crm.reps(id) ON DELETE SET NULL;

ALTER TABLE module_cj_crm.activities
    ADD COLUMN IF NOT EXISTS owner_id uuid REFERENCES module_cj_crm.reps(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_cj_crm_deals_owner      ON module_cj_crm.deals (owner_id);
CREATE INDEX IF NOT EXISTS idx_cj_crm_companies_owner  ON module_cj_crm.companies (owner_id);
CREATE INDEX IF NOT EXISTS idx_cj_crm_contacts_owner   ON module_cj_crm.contacts (owner_id);
CREATE INDEX IF NOT EXISTS idx_cj_crm_activities_owner ON module_cj_crm.activities (owner_id);
