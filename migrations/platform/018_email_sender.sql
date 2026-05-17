-- Email sender configuration per tenant.
--
-- Free tier: sends from noreply@envisiondata.com with a tenant-controlled
-- display name and reply-to.
--
-- Enterprise tier: superadmin flips `custom_email_enabled`. Tenant admin
-- then enters a domain we provision as an SES identity. The 3 DKIM tokens
-- get stored so the UI can re-display the CNAMEs the customer must add to
-- DNS. Status is polled and cached.
--
-- All columns nullable per the Conjure convention (avoid NOT NULL/CHECK
-- unless there's a strong reason; rely on application logic).

ALTER TABLE tenant_settings
  ADD COLUMN IF NOT EXISTS email_display_name        TEXT,
  ADD COLUMN IF NOT EXISTS email_reply_to            TEXT,
  ADD COLUMN IF NOT EXISTS email_subject_prefix      TEXT,
  ADD COLUMN IF NOT EXISTS custom_email_enabled      BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS custom_email_domain       TEXT,
  ADD COLUMN IF NOT EXISTS custom_email_local_part   TEXT,
  ADD COLUMN IF NOT EXISTS custom_email_status       TEXT,
  ADD COLUMN IF NOT EXISTS custom_email_dkim_tokens  TEXT[],
  ADD COLUMN IF NOT EXISTS custom_email_verified_at  TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS custom_email_last_checked_at TIMESTAMPTZ;
