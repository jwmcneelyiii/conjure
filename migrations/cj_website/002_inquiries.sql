-- ============================================================
-- module_cj_website migration 002 (idempotent)
-- Inquiries: public-website contact-form submissions.
--
-- Review-gated flow:
--   1. Form submits -> inquiry row created, raw fields + ip/ua.
--      contact_id and organization_id stay NULL.
--   2. Admin reviews in a buffer UI.
--   3. On Approve: app layer upserts contact (by email) and
--      organization (by domain/name) and populates the FKs here.
--   4. On Spam:    status='spam', spam_reason captured, no
--      contact/org created. Row retained as evidence and for
--      future ML classifier training.
--
-- Depends on:
--   - public.websites
--   - public.users
--   - module_cj_core.contacts
--   - module_cj_core.organizations
--   - module_cj_website.set_updated_at() (from 001_blog.sql)
-- ============================================================

CREATE TABLE IF NOT EXISTS module_cj_website.inquiries (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    website_id          uuid NOT NULL REFERENCES public.websites(id) ON DELETE CASCADE,

    -- Populated on Approve, NULL until then
    contact_id          uuid REFERENCES module_cj_core.contacts(id),
    organization_id     uuid REFERENCES module_cj_core.organizations(id),

    -- Raw submission snapshot (never edited after insert)
    full_name           text,
    email               text,
    phone               text,
    company             text,
    company_size        integer,
    title               text,
    interest            text,
    message             text,

    -- Workflow
    status              text NOT NULL DEFAULT 'new'
                            CHECK (status IN ('new','reviewed','responded','spam','closed')),
    spam_reason         text,
    handled_by_user_id  uuid REFERENCES public.users(id),
    handled_at          timestamptz,

    -- Spam / audit
    ip_address          inet,
    user_agent          text,

    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    deleted_at          timestamptz
);

CREATE INDEX IF NOT EXISTS idx_cj_website_inquiries_site_new
    ON module_cj_website.inquiries (website_id, created_at DESC)
    WHERE deleted_at IS NULL AND status = 'new';

CREATE INDEX IF NOT EXISTS idx_cj_website_inquiries_contact
    ON module_cj_website.inquiries (contact_id)
    WHERE contact_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_cj_website_inquiries_email
    ON module_cj_website.inquiries (lower(email))
    WHERE deleted_at IS NULL AND email IS NOT NULL;

DROP TRIGGER IF EXISTS trg_cj_website_inquiries_updated_at ON module_cj_website.inquiries;
CREATE TRIGGER trg_cj_website_inquiries_updated_at
    BEFORE UPDATE ON module_cj_website.inquiries
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.set_updated_at();
