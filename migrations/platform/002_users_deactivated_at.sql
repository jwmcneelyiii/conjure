-- ============================================================
-- Platform migration 002
-- Add deactivated_at to users.
--
-- NULL means active. A timestamp means the user was deactivated
-- on that date. Preferred over a boolean flag because it doubles
-- as an audit trail (when was this account disabled?).
-- ============================================================

ALTER TABLE users ADD COLUMN deactivated_at timestamptz DEFAULT NULL;

COMMENT ON COLUMN users.deactivated_at IS
  'NULL = active. A timestamp = deactivated on that date. Use WHERE deactivated_at IS NULL to filter for active users in assignee pools, login checks, etc.';

-- Index to speed up the common "active users only" filter.
CREATE INDEX idx_users_active ON users (id) WHERE deactivated_at IS NULL;
