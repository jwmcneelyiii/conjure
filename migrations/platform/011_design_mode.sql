-- Design Mode v1 — WireframeDoc storage.
-- Adds the structured wireframe IR alongside existing code on pages and page_versions.
-- All columns nullable: existing prose-only pages keep working untouched.

ALTER TABLE pages         ADD COLUMN wireframe_doc jsonb;
ALTER TABLE page_versions ADD COLUMN wireframe_doc jsonb;
ALTER TABLE page_versions ADD COLUMN thumbnail_svg text;
