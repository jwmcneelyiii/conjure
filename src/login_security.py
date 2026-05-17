"""Failed-login tracking + per-user lockout.

Per-username (not per-IP) — per-IP locks out shared offices and proxies,
which is a real-world UX disaster. The cost is that an attacker who knows
a username can lock it out, but that's annoyance, not compromise, and is
acceptable for the security/UX tradeoff.

Threshold + cooldown are tenant-configurable via `lockout_threshold` and
`lockout_minutes` on tenant_settings.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import asyncpg

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)


# Every function in this module gracefully degrades when the migration
# that introduced its columns/tables hasn't been applied to the tenant
# DB yet. Pattern: catch UndefinedColumn/UndefinedTable, return the
# "feature disabled" answer. Lets the rest of the app keep working
# during the gap between code deploy and migration apply.


async def _get_policy() -> dict:
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            """SELECT lockout_threshold, lockout_minutes
                 FROM tenant_settings WHERE id = 1"""
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {"threshold": 5, "minutes": 15}
    s = dict(row) if row else {}
    return {
        "threshold": int(s.get("lockout_threshold") or 5),
        "minutes":   int(s.get("lockout_minutes") or 15),
    }


async def is_locked(user_id: str) -> tuple[bool, datetime | None]:
    """Returns (locked, locked_until). locked=False also when locked_until
    has passed, in which case the lock has effectively expired."""
    pool = await get_conjure_pool()
    try:
        locked_until = await pool.fetchval(
            "SELECT locked_until FROM users WHERE id = $1", user_id
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False, None
    if not locked_until:
        return False, None
    if locked_until <= datetime.now(timezone.utc):
        return False, locked_until
    return True, locked_until


async def record_failed_login(user_id: str) -> dict:
    """Increment failed_login_attempts. If we hit the threshold, set
    locked_until = now + lockout_minutes. Returns status dict."""
    policy = await _get_policy()
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            "SELECT failed_login_attempts FROM users WHERE id = $1", user_id
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {"attempts": 0, "locked": False, "locked_until": None}

    attempts = (row["failed_login_attempts"] if row else 0) or 0
    attempts += 1

    locked = False
    locked_until = None
    if attempts >= policy["threshold"]:
        locked_until = datetime.now(timezone.utc) + timedelta(minutes=policy["minutes"])
        locked = True

    try:
        await pool.execute(
            """UPDATE users
                 SET failed_login_attempts = $1,
                     locked_until          = $2
               WHERE id = $3""",
            attempts, locked_until, user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {"attempts": 0, "locked": False, "locked_until": None}

    if locked:
        logger.warning(
            f"[login-security] user '{user_id}' locked until {locked_until.isoformat()} "
            f"({attempts} failed attempts)"
        )
    return {"attempts": attempts, "locked": locked, "locked_until": locked_until}


async def record_successful_login(user_id: str) -> None:
    """Clear failed attempts + lockout, update last_login_at."""
    pool = await get_conjure_pool()
    try:
        await pool.execute(
            """UPDATE users
                 SET failed_login_attempts = 0,
                     locked_until          = NULL,
                     last_login_at         = NOW()
               WHERE id = $1""",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return


async def clear_lockout(user_id: str) -> None:
    """Admin action — manually unlock a user. Resets the failed counter
    and locked_until. Idempotent."""
    pool = await get_conjure_pool()
    try:
        await pool.execute(
            """UPDATE users
                 SET failed_login_attempts = 0,
                     locked_until          = NULL
               WHERE id = $1""",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return


async def is_inactive(user_id: str) -> bool:
    """Check the tenant's `inactive_user_days` policy. Returns True if a
    user hasn't logged in within that window. 0 = disabled."""
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            """SELECT inactive_user_days FROM tenant_settings WHERE id = 1"""
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False
    days = int((row["inactive_user_days"] if row else None) or 0)
    if days <= 0:
        return False
    try:
        last_login = await pool.fetchval(
            "SELECT last_login_at FROM users WHERE id = $1", user_id
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False
    if not last_login:
        return False
    return last_login < datetime.now(timezone.utc) - timedelta(days=days)
