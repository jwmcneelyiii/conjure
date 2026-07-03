-- Repair vibe-coded pages that were accidentally flipped to design mode.
--
-- Root cause: the /wireframe-doc PUT commits mode='design' via
-- COALESCE(mode,'design'). A stale-state page switch could briefly mount
-- DesignSurface on a code page and autosave an EMPTY wireframe shell,
-- converting the page. In that state the builder shows the pre-commit
-- blank canvas and ignores pages.code entirely (the public site keeps
-- rendering, because it reads code directly) — the "embed parent shows
-- blank in /internal" bug, found 2026-07-02.
--
-- Repair criteria (deliberately conservative — all three must hold):
--   1. mode = 'design'
--   2. real built code exists (> 100 chars)
--   3. the wireframe is a componentless shell: no components in any
--      layout section and none in any modal
-- Such pages revert to mode='code' with the junk shell cleared. Genuine
-- design pages always have components, so they are untouched. Idempotent.

UPDATE public.pages
SET mode = 'code',
    wireframe_doc = NULL,
    updated_at = now()
WHERE mode = 'design'
  AND code IS NOT NULL
  AND length(code) > 100
  AND NOT EXISTS (
    SELECT 1
    FROM jsonb_array_elements(COALESCE(wireframe_doc->'layout', '[]'::jsonb)) AS sec
    WHERE jsonb_array_length(COALESCE(sec->'components', '[]'::jsonb)) > 0
  )
  AND NOT EXISTS (
    SELECT 1
    FROM jsonb_array_elements(COALESCE(wireframe_doc->'modals', '[]'::jsonb)) AS m
    WHERE jsonb_array_length(COALESCE(m->'components', '[]'::jsonb)) > 0
  );
