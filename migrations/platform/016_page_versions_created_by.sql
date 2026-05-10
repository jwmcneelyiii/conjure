-- Track who created each page version. Nullable so existing rows stay valid
-- and so the column can be omitted when the editor is unknown (e.g. system
-- restores). No FK — keeps with the project's minimal-constraints stance.
ALTER TABLE page_versions ADD COLUMN IF NOT EXISTS created_by uuid;
