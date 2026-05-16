-- JWT signing-key rotation support.
--
-- Adds a "previous" key slot alongside the existing current key, plus an
-- expiry timestamp that controls how long the previous key remains valid
-- for verification (the overlap window so in-flight sessions don't break
-- on rotation). Also records when the current key was last rotated so the
-- scheduler can decide what's due.
--
-- Apply by pasting in Beekeeper against each tenant database. Existing
-- tenants pick up the new columns with NULL values, which the verification
-- path treats as "no previous key" — same behavior as before rotation
-- existed. The first rotation populates the previous slot.

ALTER TABLE tenant_settings
    ADD COLUMN IF NOT EXISTS jwt_secret_previous_ssm        text,
    ADD COLUMN IF NOT EXISTS jwt_secret_previous_expires_at timestamptz,
    ADD COLUMN IF NOT EXISTS jwt_secret_rotated_at          timestamptz;
