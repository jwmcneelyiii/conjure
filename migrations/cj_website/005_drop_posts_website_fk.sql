-- ============================================================
-- Remove website_id from posts entirely.
-- Posts are standalone content — website association comes from
-- the page/widget that displays them. The column was added in
-- 001, made nullable in 003, but has no business existing.
-- Drop the FK constraint, the unique constraint, the indexes
-- that reference it, and finally the column itself.
-- ============================================================

ALTER TABLE module_cj_website.posts DROP CONSTRAINT IF EXISTS posts_website_id_fkey;
ALTER TABLE module_cj_website.posts DROP CONSTRAINT IF EXISTS posts_website_slug_unique;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_posts_site_published;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_posts_site_priority;
ALTER TABLE module_cj_website.posts DROP COLUMN IF EXISTS website_id;

-- Re-create slug uniqueness without website_id
DO $$ BEGIN
  ALTER TABLE module_cj_website.posts ADD CONSTRAINT posts_slug_unique UNIQUE (slug);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Re-create the published index without website_id
CREATE INDEX IF NOT EXISTS idx_cj_website_posts_published
    ON module_cj_website.posts (published_at DESC)
    WHERE deleted_at IS NULL AND status = 'published';

-- Re-create the priority index without website_id
CREATE INDEX IF NOT EXISTS idx_cj_website_posts_priority
    ON module_cj_website.posts (priority)
    WHERE deleted_at IS NULL AND priority IS NOT NULL;
