-- ============================================================
-- Platform migration 004
-- Page-level build options.
--
-- Stores user-toggled composition / layout presets that get
-- injected into the AI's system prompt at generate time. Lets
-- users express "always do X" for this page without having to
-- type the same instruction into every prompt.
--
-- Shape:
--   { "nav_buttons_for_content": true, "sticky_header": true, ... }
--
-- Keys are stable identifiers known to both frontend (renders
-- checkboxes) and backend (injects prompt fragments).
-- ============================================================

ALTER TABLE pages ADD COLUMN build_options jsonb NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN pages.build_options IS
  'Stable-keyed map of build modifier flags (e.g. {"sticky_header": true}). Frontend renders these as checkboxes on the Options tab; backend appends prompt fragments to the system prompt at generate time.';
