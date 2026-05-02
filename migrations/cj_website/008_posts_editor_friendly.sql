-- ============================================================
-- Loosen posts so the editor can create empty drafts, and finish
-- the migration away from the status enum that 004 started by
-- adding a `published` boolean. Idempotent so it converges from
-- any partial state — including the draft of this migration that
-- introduced now-unused `is_published` / `is_scheduled` columns.
-- ============================================================

ALTER TABLE module_cj_website.posts ALTER COLUMN slug DROP NOT NULL;
ALTER TABLE module_cj_website.posts ALTER COLUMN title DROP NOT NULL;
ALTER TABLE module_cj_website.posts ALTER COLUMN author_user_id DROP NOT NULL;

-- Backfill the existing `published` boolean from any leftover status values.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'module_cj_website'
                 AND table_name   = 'posts'
                 AND column_name  = 'status') THEN
        UPDATE module_cj_website.posts SET published = true WHERE status = 'published';
    END IF;
END $$;

-- The published index from 005 referenced `status` in its predicate; drop it
-- before dropping the column. Both possible names are listed for safety.
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_posts_site_published;
DROP INDEX IF EXISTS module_cj_website.idx_cj_website_posts_published;
ALTER TABLE module_cj_website.posts DROP COLUMN IF EXISTS status;

-- Earlier drafts of this migration introduced parallel boolean columns; remove them.
ALTER TABLE module_cj_website.posts DROP COLUMN IF EXISTS is_published;
ALTER TABLE module_cj_website.posts DROP COLUMN IF EXISTS is_scheduled;

-- Recreate the published index using the boolean from 004.
CREATE INDEX IF NOT EXISTS idx_cj_website_posts_published
    ON module_cj_website.posts (published_at DESC)
    WHERE deleted_at IS NULL AND published = true;
