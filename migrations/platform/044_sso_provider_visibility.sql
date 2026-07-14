-- Per-surface visibility for SSO providers: which built-in sign-in screens
-- list this provider's "Log in with <name>" button. Portal front doors are
-- authored (the SSO canvas component, phase two) so they need no flag —
-- but /internal and /admin are platform-owned screens, and a client IdP
-- has no business on the admin sign-in (or vice versa).
--
-- Separate from 043 because 043 already ran on dev before these flags
-- were designed (migrations are append-only).

ALTER TABLE public.sso_providers ADD COLUMN IF NOT EXISTS show_on_internal boolean DEFAULT true;
ALTER TABLE public.sso_providers ADD COLUMN IF NOT EXISTS show_on_admin    boolean DEFAULT true;
