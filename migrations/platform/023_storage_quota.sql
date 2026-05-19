-- Per-tenant S3 storage ceiling.
--
-- Total bytes of (non-deleted) media this tenant is allowed to hold in S3.
-- Enforced at upload time: an upload that would push the running total
-- past this ceiling is rejected with the same chip pattern as the per-file
-- caps. Default 10 GB; superadmin raises per tenant as part of a plan
-- upgrade.
--
-- Scope: S3 media only. CSV/XLSX ingest that lands in Postgres tables
-- (the `uploads.*` schema) is a different cost shape and is not counted
-- against this cap.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS max_storage_bytes bigint DEFAULT 10000000000;
