-- ============================================================
-- module_cj_core migration 002
-- Add company_size and domain to organizations.
-- - company_size: universal org descriptor, feeds CRM integration
-- - domain: normalized root domain for email/org dedup on inbound leads
-- ============================================================

ALTER TABLE module_cj_core.organizations
    ADD COLUMN company_size integer,
    ADD COLUMN domain       text;

COMMENT ON COLUMN module_cj_core.organizations.company_size IS
    'Employee count. Freeform integer; app layer may bucket for display (1-10, 11-50, etc.)';

COMMENT ON COLUMN module_cj_core.organizations.domain IS
    'Normalized root domain (e.g. "acme.com"). Populated by app layer from website or email. Used for dedup on inbound lead flows.';

CREATE INDEX idx_cj_core_orgs_domain
    ON module_cj_core.organizations (lower(domain))
    WHERE deleted_at IS NULL AND domain IS NOT NULL;
