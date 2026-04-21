-- Add S3 key column to media table.
-- New uploads populate s3_key; legacy rows keep data_url until migrated.
ALTER TABLE public.media ADD COLUMN IF NOT EXISTS s3_key text;

-- Relax NOT NULL on data_url so S3-backed rows don't need it.
ALTER TABLE public.media ALTER COLUMN data_url DROP NOT NULL;
