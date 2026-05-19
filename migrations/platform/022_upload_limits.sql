-- Per-tenant upload caps.
--
-- One per-file byte ceiling applies to every upload surface (media in S3 and
-- CSV/XLSX data ingest into Postgres). A separate row ceiling applies only
-- to the spreadsheet ingest path, which would otherwise let a small-byte CSV
-- with millions of rows hammer the DB on insert.
--
-- Defaults (10 MB / 100k rows) match the previously hardcoded media cap and
-- a sensible ceiling for spreadsheet imports. Superadmin raises these per
-- tenant as part of a plan upgrade.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS max_upload_bytes bigint  DEFAULT 10000000,
    ADD COLUMN IF NOT EXISTS max_upload_rows  integer DEFAULT 100000;
