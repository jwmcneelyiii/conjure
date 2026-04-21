-- ============================================================
-- Add a simple boolean published flag to posts.
-- The AI just sets published = true; a trigger stamps the date.
-- ============================================================

-- Add the boolean flag (defaults to false)
ALTER TABLE module_cj_website.posts ADD COLUMN IF NOT EXISTS published boolean NOT NULL DEFAULT false;

-- Trigger: when published flips to true, stamp published_at automatically
CREATE OR REPLACE FUNCTION module_cj_website.stamp_published_at()
RETURNS trigger AS $$
BEGIN
    IF NEW.published = true AND (OLD.published IS DISTINCT FROM true) THEN
        NEW.published_at = now();
    END IF;
    IF NEW.published = false THEN
        NEW.published_at = NULL;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_cj_website_posts_stamp_published ON module_cj_website.posts;
CREATE TRIGGER trg_cj_website_posts_stamp_published
    BEFORE INSERT OR UPDATE ON module_cj_website.posts
    FOR EACH ROW EXECUTE FUNCTION module_cj_website.stamp_published_at();

-- Backfill: any row that already has a published_at gets the flag
UPDATE module_cj_website.posts SET published = true WHERE published_at IS NOT NULL;
