-- ============================================================
-- Platform migration 001
-- Widget protocol v1.
--
-- Adds widget_settings JSONB per widget page (self-describing
-- contract: placement + contexts of {entity_type, data_source,
-- emits[], consumes[]}).
--
-- Simplifies parent pages' embeds column from [{page_id, placement}]
-- to [widget_page_id, ...] — placement now lives on the widget
-- itself, not the embedding.
--
-- Hard cutover: existing embeds arrays are cleared. Rebuild parent
-- pages and their widgets after running this.
-- ============================================================

ALTER TABLE pages ADD COLUMN widget_settings jsonb DEFAULT NULL;

COMMENT ON COLUMN pages.widget_settings IS
  'Widget protocol contract (purpose=widget only). Shape: {placement: ''header''|''footer''|''content''|''left''|''right'', contexts: [{entity_type, data_source, emits: [''select''|''filter''|''upsert''], consumes: [{event, entity_type}]}]}. NULL for non-widget pages.';

-- Hard cutover: clear existing embed arrays on parent pages.
-- New shape is [widget_page_id, ...] (bare uuids, order preserved).
UPDATE pages SET embeds = '[]'::jsonb WHERE embeds IS NOT NULL AND embeds::text <> '[]';

COMMENT ON COLUMN pages.embeds IS
  'Ordered list of widget page ids embedded on this page: [uuid, ...]. Placement and protocol contract live on each widget''s widget_settings.';

-- Same cutover for site-wide default embeds.
UPDATE websites SET default_embeds = '[]'::jsonb WHERE default_embeds IS NOT NULL AND default_embeds::text <> '[]';

COMMENT ON COLUMN websites.default_embeds IS
  'Ordered list of widget page ids applied to all pages on this site: [uuid, ...].';
