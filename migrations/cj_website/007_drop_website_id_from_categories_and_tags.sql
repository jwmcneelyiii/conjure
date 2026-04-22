-- ============================================================
-- Remove website_id from categories and tags entirely.
-- Same rationale as posts/inquiries: website association comes
-- from the page, not the row.
-- ============================================================

-- ── categories ──────────────────────────────────────────────
ALTER TABLE module_cj_website.categories DROP CONSTRAINT IF EXISTS categories_website_slug_unique;
ALTER TABLE module_cj_website.categories DROP CONSTRAINT IF EXISTS categories_website_id_fkey;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_categories_site;
ALTER TABLE module_cj_website.categories DROP COLUMN IF EXISTS website_id;

-- Re-create slug uniqueness without website_id
DO $$ BEGIN
  ALTER TABLE module_cj_website.categories ADD CONSTRAINT categories_slug_unique UNIQUE (slug);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Re-create sort index without website_id
CREATE INDEX IF NOT EXISTS idx_cj_website_categories_sort
    ON module_cj_website.categories (sort_order)
    WHERE deleted_at IS NULL;

-- ── tags ────────────────────────────────────────────────────
ALTER TABLE module_cj_website.tags DROP CONSTRAINT IF EXISTS tags_website_slug_unique;
ALTER TABLE module_cj_website.tags DROP CONSTRAINT IF EXISTS tags_website_id_fkey;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_tags_site;
ALTER TABLE module_cj_website.tags DROP COLUMN IF EXISTS website_id;

-- Re-create slug uniqueness without website_id
DO $$ BEGIN
  ALTER TABLE module_cj_website.tags ADD CONSTRAINT tags_slug_unique UNIQUE (slug);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
