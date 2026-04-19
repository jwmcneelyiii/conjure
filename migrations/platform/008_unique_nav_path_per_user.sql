-- Enforce unique nav_path per user for personal pages (drafts).
-- Published copies (role_id IS NOT NULL) are excluded since they mirror
-- the source page's nav_path and are managed via source_page_id.

CREATE UNIQUE INDEX pages_user_nav_unique ON pages (user_id, nav_path) WHERE role_id IS NULL;
