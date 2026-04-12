-- ============================================================
-- OBSOLETE: Stripe settings now live in module_cj_store.store_settings.
-- Drop the columns from tenant_settings if they were added previously.
-- Safe to run even if the columns don't exist.
-- ============================================================

ALTER TABLE tenant_settings DROP COLUMN IF EXISTS stripe_publishable_key;
ALTER TABLE tenant_settings DROP COLUMN IF EXISTS stripe_secret_key_ssm;
ALTER TABLE tenant_settings DROP COLUMN IF EXISTS stripe_webhook_secret_ssm;
ALTER TABLE tenant_settings DROP COLUMN IF EXISTS store_from_email;
