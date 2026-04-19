-- Add source_page_id to link published copies back to their draft by UUID
-- instead of the fragile nav_path-based matching.

ALTER TABLE pages ADD COLUMN source_page_id uuid REFERENCES pages(id);

-- Backfill existing published copies by matching on user_id + nav_path
UPDATE pages pub
SET source_page_id = draft.id
FROM pages draft
WHERE pub.role_id IS NOT NULL
  AND draft.role_id IS NULL
  AND pub.user_id = draft.user_id
  AND pub.nav_path = draft.nav_path;

-- Replace the old unique index
DROP INDEX pages_role_nav_unique;
CREATE UNIQUE INDEX pages_role_source_unique ON pages (role_id, source_page_id) WHERE role_id IS NOT NULL;
