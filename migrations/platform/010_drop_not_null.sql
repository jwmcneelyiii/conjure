-- Drop unnecessary NOT NULL constraints on pages table.
-- These columns all have sensible defaults; NULL is a valid state
-- and the constraints add no safety value.

ALTER TABLE pages ALTER COLUMN shared_annotations DROP NOT NULL;
ALTER TABLE pages ALTER COLUMN group_annotations DROP NOT NULL;
ALTER TABLE pages ALTER COLUMN target_type DROP NOT NULL;
ALTER TABLE pages ALTER COLUMN purpose DROP NOT NULL;
ALTER TABLE pages ALTER COLUMN available_media DROP NOT NULL;
ALTER TABLE pages ALTER COLUMN build_options DROP NOT NULL;
