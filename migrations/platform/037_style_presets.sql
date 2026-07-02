-- Style presets: tenant-wide default preset name.
--
-- Presets themselves are a PLATFORM catalog (src/static/style_presets.js)
-- — the database only ever stores a preset NAME. A page's own preset
-- lives in pages.wireframe_doc->>'stylePreset' (no column needed); this
-- column is the tenant default a page inherits when its wireframe value
-- is null.
--
-- NULL = no default: pages render plain (pre-preset look) unless
-- individually given a preset. This is the rollout-safe default.

ALTER TABLE public.branding ADD COLUMN IF NOT EXISTS default_style_preset text;
