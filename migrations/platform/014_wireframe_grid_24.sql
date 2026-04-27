-- Grid resolution increased from 12×6 to 24×24 for finer placement (tab strips,
-- toolbars, headers all fit naturally at 1 row instead of 1/6 of viewport).
-- Old gridLayout values (col/row/colSpan/rowSpan in 12×6 coordinates) are not
-- meaningful in the new coordinate space, and per Jim's call the existing
-- wireframes are throwaway. Nuke them; fresh start on the new grid.

UPDATE pages         SET wireframe_doc = NULL WHERE wireframe_doc IS NOT NULL;
UPDATE page_versions SET wireframe_doc = NULL WHERE wireframe_doc IS NOT NULL;
