"""Password reset tokens: mint, lookup, consume.

A reset token is a 32-byte cryptographically random string, URL-safe
encoded. The DB only ever stores its SHA-256 hash — so even a full DB
read by an attacker doesn't yield live reset links. The raw token only
exists in:
  - The single email we send to the user
  - The URL the user clicks to land on /reset-password?token=...

Tokens are single-use (marked consumed on use) and short-lived (1 hour
TTL). Issuing a new reset for the same user invalidates the previous
token. A successful login or password change also invalidates any
outstanding tokens for that user.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)


# How long a reset link stays valid. 1 hour is the modern norm —
# short enough to limit exposure, long enough that "I'll click it when
# I get to my laptop" works.
TOKEN_TTL_MINUTES = 60


def _hash_token(raw: str) -> str:
    """SHA-256 hex of the raw token. We store this; we never store the
    raw token. Lookup is by hash, not by raw."""
    return hashlib.sha256(raw.encode()).hexdigest()


async def create_reset_token(user_id: str, purpose: str = "forgot") -> str:
    """Mint a fresh single-use token, invalidating any previous unused
    tokens for the same user. Returns the RAW token — the caller is
    responsible for sending it to the user and never logging it.

    `purpose` is recorded so the consume page can show the right copy:
      - "forgot"  : user requested via forgot-password
      - "admin"   : admin-initiated reset
      - "welcome" : initial password setup for a new user
    """
    raw = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=TOKEN_TTL_MINUTES)

    pool = await get_conjure_pool()
    # Invalidate any prior unconsumed tokens for this user. Cleans up
    # the "user clicked Forgot twice, oldest link wins" footgun by
    # making the newest link the only valid one.
    await pool.execute(
        """UPDATE password_resets
             SET consumed_at = NOW()
           WHERE user_id = $1 AND consumed_at IS NULL""",
        user_id,
    )
    await pool.execute(
        """INSERT INTO password_resets (user_id, token_hash, expires_at, purpose)
           VALUES ($1, $2, $3, $4)""",
        user_id, token_hash, expires_at, purpose,
    )
    logger.info(f"[reset] minted token for user={user_id} purpose={purpose}")
    return raw


async def lookup_reset_token(raw: str) -> dict | None:
    """Look up a token by its hash. Returns a dict with user_id +
    purpose if the token is valid (not consumed, not expired). Returns
    None otherwise — never reveals WHY the token failed (consumed vs
    expired vs not-found all look the same to the caller).
    """
    if not raw:
        return None
    token_hash = _hash_token(raw)
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT user_id, purpose, expires_at, consumed_at
             FROM password_resets WHERE token_hash = $1""",
        token_hash,
    )
    if not row:
        return None
    if row["consumed_at"] is not None:
        return None
    if row["expires_at"] is None or row["expires_at"] <= datetime.now(timezone.utc):
        return None
    return {
        "user_id":   str(row["user_id"]) if row["user_id"] else None,
        "purpose":   row["purpose"] or "forgot",
    }


async def consume_reset_token(raw: str) -> str | None:
    """Look up and atomically consume a token in one statement so two
    concurrent requests can't both succeed. Returns the user_id on
    success, None otherwise."""
    token_hash = _hash_token(raw)
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """UPDATE password_resets
             SET consumed_at = NOW()
           WHERE token_hash = $1
             AND consumed_at IS NULL
             AND expires_at > NOW()
        RETURNING user_id""",
        token_hash,
    )
    if not row:
        return None
    return str(row["user_id"]) if row["user_id"] else None


async def invalidate_all_for_user(user_id: str) -> None:
    """Mark every outstanding token for this user as consumed. Called
    on successful password change so existing reset links die."""
    pool = await get_conjure_pool()
    await pool.execute(
        """UPDATE password_resets
             SET consumed_at = NOW()
           WHERE user_id = $1 AND consumed_at IS NULL""",
        user_id,
    )
