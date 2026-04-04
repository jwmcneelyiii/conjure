-- Baseline migration: adds tables and columns that exist in code
-- but were missing from the original schema.sql.
-- Safe to run on both new (bootstrapped) and existing databases.

-- schema_version table (needed for migration tracking itself)
CREATE TABLE IF NOT EXISTS schema_version (
  version     integer PRIMARY KEY,
  description text,
  applied_at  timestamptz DEFAULT now()
);

-- page_errors table
CREATE TABLE IF NOT EXISTS page_errors (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id     uuid NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  user_id     uuid REFERENCES users(id) ON DELETE CASCADE,
  error_type  text NOT NULL,
  message     text NOT NULL,
  detail      jsonb NOT NULL DEFAULT '{}',
  resolved    boolean NOT NULL DEFAULT false,
  created_at  timestamptz DEFAULT now()
);

-- page_versions extra columns
ALTER TABLE page_versions ADD COLUMN IF NOT EXISTS system_prompt text;
ALTER TABLE page_versions ADD COLUMN IF NOT EXISTS build_time_ms integer;

-- uploads schema
CREATE SCHEMA IF NOT EXISTS uploads;
