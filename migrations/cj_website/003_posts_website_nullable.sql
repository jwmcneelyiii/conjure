-- ============================================================
-- Make posts.website_id nullable.
-- A post is content – it gets its website association through
-- the page/widget that displays it, not at row-creation time.
-- ============================================================

ALTER TABLE module_cj_website.posts ALTER COLUMN website_id DROP NOT NULL;
