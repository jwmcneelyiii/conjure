-- ============================================================
-- module_cj_crm: rename reps -> owners for naming consistency
-- with owner_id FK columns on deals/companies/contacts/activities.
-- ============================================================

ALTER TABLE module_cj_crm.reps RENAME TO owners;

-- Rename the updated_at trigger so introspection/grep stays sane.
ALTER TRIGGER trg_cj_crm_reps_updated_at ON module_cj_crm.owners
    RENAME TO trg_cj_crm_owners_updated_at;
