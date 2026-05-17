-- Per-tenant destination for SYSTEM emails to the tenant administrator.
--
-- Distinct from email_reply_to (where end-users' replies go). This is
-- where the platform writes when something needs admin attention: page
-- error entries, threshold alerts, custom-email-domain DKIM failures,
-- etc. Single address by design; expand to a list later if needed.

ALTER TABLE tenant_settings
  ADD COLUMN IF NOT EXISTS admin_notification_email TEXT;
