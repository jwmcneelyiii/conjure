-- Wireframe IR shifted from Section/Row/Column flow to 2D grid placement
-- (Section now holds Components directly with gridLayout: col/row/colSpan/rowSpan).
-- Old-shape drafts in pages.wireframe_doc and page_versions.wireframe_doc are
-- unreadable in the new code path; nuke them. All wireframes to date are
-- pre-Build drafts — no production output is affected.

UPDATE pages         SET wireframe_doc = NULL WHERE wireframe_doc IS NOT NULL;
UPDATE page_versions SET wireframe_doc = NULL WHERE wireframe_doc IS NOT NULL;
