-- Password management + MFA + lockout.
--
-- All additions nullable / with defaults per the Conjure convention
-- (minimal DB constraints; rules enforced at the application layer).

-- ── Users: per-user account-security state ────────────────────────────────

ALTER TABLE public.users
  ADD COLUMN IF NOT EXISTS password_changed_at      TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS last_login_at            TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS failed_login_attempts    INTEGER DEFAULT 0,
  ADD COLUMN IF NOT EXISTS locked_until             TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS force_password_change    BOOLEAN DEFAULT FALSE,
  -- Bumped on password change / MFA disable / admin "log out everywhere".
  -- Tokens carry this as a claim; decode rejects mismatches → effective
  -- session revocation despite JWTs being stateless.
  ADD COLUMN IF NOT EXISTS token_version            INTEGER DEFAULT 0,
  -- MFA / TOTP.
  ADD COLUMN IF NOT EXISTS mfa_enabled              BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS mfa_secret_ssm           TEXT,
  ADD COLUMN IF NOT EXISTS mfa_backup_codes_hashes  TEXT[],
  ADD COLUMN IF NOT EXISTS mfa_enrolled_at          TIMESTAMPTZ;

-- ── Tenant_settings: per-tenant password & MFA policy ─────────────────────
--
-- Defaults follow modern NIST guidance: length minimum, breach check,
-- no composition rules, no forced rotation. Compliance presets in the
-- admin UI flip these on for SOC 2 / PCI / HIPAA boxes.

ALTER TABLE tenant_settings
  ADD COLUMN IF NOT EXISTS password_min_length          INTEGER DEFAULT 12,
  ADD COLUMN IF NOT EXISTS password_require_uppercase   BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS password_require_lowercase   BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS password_require_digit       BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS password_require_special     BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS password_check_breach        BOOLEAN DEFAULT TRUE,
  ADD COLUMN IF NOT EXISTS password_history_count       INTEGER DEFAULT 0,
  -- 0 disables forced rotation entirely.
  ADD COLUMN IF NOT EXISTS password_rotation_days       INTEGER DEFAULT 0,
  -- 0 disables inactive-account auto-disable.
  ADD COLUMN IF NOT EXISTS inactive_user_days           INTEGER DEFAULT 0,
  ADD COLUMN IF NOT EXISTS lockout_threshold            INTEGER DEFAULT 5,
  ADD COLUMN IF NOT EXISTS lockout_minutes              INTEGER DEFAULT 15,
  ADD COLUMN IF NOT EXISTS mfa_required                 BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS mfa_grace_period_days        INTEGER DEFAULT 7;

-- ── New tables: reset tokens + password history ───────────────────────────

CREATE TABLE IF NOT EXISTS public.password_resets (
    id          UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id     UUID,
    -- SHA-256 hex of the random token. We never store the raw token, so
    -- a DB read can't yield a live reset link. Indexed for O(1) lookup.
    token_hash  TEXT UNIQUE,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    expires_at  TIMESTAMPTZ,
    consumed_at TIMESTAMPTZ,
    -- Distinguishes "forgot password" vs "admin reset" vs "welcome" so
    -- the consume page can pick the right copy ("set your password" vs
    -- "choose a new password").
    purpose     TEXT
);

CREATE INDEX IF NOT EXISTS password_resets_user_id_idx ON public.password_resets(user_id);

CREATE TABLE IF NOT EXISTS public.password_history (
    id            UUID DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id       UUID,
    password_hash TEXT,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS password_history_user_id_idx ON public.password_history(user_id, created_at DESC);
