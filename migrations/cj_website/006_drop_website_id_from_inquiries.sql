-- ============================================================
-- Remove website_id from inquiries entirely.
-- Same rationale as 005 for posts: the website association
-- comes from the page that displays the form, not the row.
-- Drop FK, NOT NULL, index, and the column itself.
-- ============================================================

ALTER TABLE module_cj_website.inquiries DROP CONSTRAINT IF EXISTS inquiries_website_id_fkey;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_inquiries_site_new;
ALTER TABLE module_cj_website.inquiries DROP COLUMN IF EXISTS website_id;

-- Re-create the "new inquiries" index without website_id
CREATE INDEX IF NOT EXISTS idx_cj_website_inquiries_new
    ON module_cj_website.inquiries (created_at DESC)
    WHERE deleted_at IS NULL AND status = 'new';
