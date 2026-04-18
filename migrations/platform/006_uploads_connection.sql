-- ============================================================
-- Platform migration 006 — seed the Uploads system connection
--
-- The uploads feature requires a system connection named "Uploads"
-- to track uploaded spreadsheet tables. Without it, uploaded
-- tables don't appear in the connection list until a second
-- upload triggers auto-creation.
-- ============================================================

INSERT INTO public.connections (name, conn_type, config, is_system, catalog)
SELECT
  'Uploads',
  'postgres',
  '{"_system": true}'::jsonb,
  true,
  '{"schemas": []}'::jsonb
WHERE NOT EXISTS (
  SELECT 1 FROM public.connections WHERE name = 'Uploads' AND is_system = true
);
