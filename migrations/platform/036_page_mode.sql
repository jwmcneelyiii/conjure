-- Page mode: explicit 'code' vs 'design' identity, chosen at page creation.
--
-- Until now, mode was implicit: presence of wireframe_doc meant "design page",
-- absence meant "code page". The page editor UI now forces an explicit choice
-- at the new-page screen and surfaces the mode in the metadata bar, so the
-- value must be persisted on the row.
--
-- Backfill rules:
--   wireframe_doc present  -> 'design'
--   code present, no wf    -> 'code'
--   neither                -> NULL (still on the pre-commit new-page screen;
--                            user has clicked + New but hasn't picked a mode)

ALTER TABLE pages ADD COLUMN mode text;

UPDATE pages SET mode = 'design' WHERE wireframe_doc IS NOT NULL;
UPDATE pages SET mode = 'code'   WHERE wireframe_doc IS NULL AND code IS NOT NULL;
