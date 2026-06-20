-- Per-tenant usage audit log.
--
-- One row per noteworthy auth or navigation event. The platform view in
-- /superadmin/usage fans out across tenants and unions in app code; the
-- tenant view in /admin/usage queries this table directly in the current
-- tenant's DB. No cross-tenant table.
--
-- event_type strings (informal — application code is the source of truth):
--   login                  successful password login (MFA-final if MFA on)
--   login_failed           bad password / unknown user / MFA wrong
--   login_locked           login attempt rejected because of lockout window
--   logout                 user clicked Sign Out
--   sso_login              successful SAML SSO exchange
--   password_reset_requested   user hit Forgot Password (account may not exist)
--   password_reset_consumed    user finalized a reset with a valid token
--   page_view              page rendered (authed) or public page served
--
-- user_id is nullable: failed logins on unknown emails + public page views
-- have no user. page_id is nullable: only present on page_view rows.
-- metadata is the catch-all for type-specific detail (attempted_username,
-- mfa_stage, failure_reason, public_path, ip-classification, etc.) so we
-- don't keep adding columns.

CREATE TABLE IF NOT EXISTS public.usage_events (
    id           uuid        DEFAULT gen_random_uuid() PRIMARY KEY,
    occurred_at  timestamptz DEFAULT now(),
    event_type   text,
    user_id      uuid,
    page_id      uuid,
    ip           inet,
    user_agent   text,
    metadata     jsonb
);

CREATE INDEX IF NOT EXISTS usage_events_occurred_idx
    ON public.usage_events (occurred_at DESC);

CREATE INDEX IF NOT EXISTS usage_events_user_occurred_idx
    ON public.usage_events (user_id, occurred_at DESC)
    WHERE user_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS usage_events_type_occurred_idx
    ON public.usage_events (event_type, occurred_at DESC);

CREATE INDEX IF NOT EXISTS usage_events_page_occurred_idx
    ON public.usage_events (page_id, occurred_at DESC)
    WHERE page_id IS NOT NULL;
