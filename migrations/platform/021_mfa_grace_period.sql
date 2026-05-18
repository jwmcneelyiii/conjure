-- Per-user MFA grace clock.
--
-- Set on login when the user first encounters "MFA required" policy
-- without being enrolled. Cleared when they enroll. Determines the
-- per-user countdown so users who existed before the policy was turned
-- on don't get instant-blocked.

ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS mfa_required_since TIMESTAMPTZ;
