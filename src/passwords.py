"""Password policy, hashing, breach check, and history helpers.

The policy itself lives in `tenant_settings`. This module:
  - Reads the active policy
  - Validates a candidate password against it
  - Hashes/verifies via bcrypt
  - Checks the candidate against Have I Been Pwned via k-anonymity
  - Tracks password history for no-reuse-last-N enforcement

Defaults follow NIST SP 800-63B (2017): length minimum + breach screen,
no required composition rules. Compliance presets in the admin UI turn on
the older rules for SOC 2 / PCI / HIPAA box-checking.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Optional

import asyncpg
import bcrypt
import httpx

from src.db import get_conjure_pool

logger = logging.getLogger(__name__)


# Minimum floor we enforce regardless of tenant setting. Stops a tenant
# admin from configuring something absurd like min_length=1.
_HARD_MIN_LENGTH = 8


async def get_active_policy() -> dict:
    """Read the tenant's password policy from tenant_settings, with sane
    defaults for any missing fields. If migration 020 hasn't been
    applied yet, returns the all-default policy."""
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            """SELECT password_min_length, password_require_uppercase,
                      password_require_lowercase, password_require_digit,
                      password_require_special, password_check_breach,
                      password_history_count, password_rotation_days
                 FROM tenant_settings WHERE id = 1"""
        )
    except asyncpg.exceptions.UndefinedColumnError:
        row = None
    s = dict(row) if row else {}
    return {
        "min_length":         max(_HARD_MIN_LENGTH, int(s.get("password_min_length") or 12)),
        "require_uppercase":  bool(s.get("password_require_uppercase")),
        "require_lowercase":  bool(s.get("password_require_lowercase")),
        "require_digit":      bool(s.get("password_require_digit")),
        "require_special":    bool(s.get("password_require_special")),
        "check_breach":       bool(s.get("password_check_breach", True)),
        "history_count":      int(s.get("password_history_count") or 0),
        "rotation_days":      int(s.get("password_rotation_days") or 0),
    }


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except (ValueError, TypeError):
        return False


_SPECIALS = set("!@#$%^&*()-_=+[]{};:'\",.<>/?\\|`~ ")


async def check_breach(password: str) -> bool:
    """Return True if the password appears in HIBP's breach corpus.

    Uses the k-anonymity API: SHA-1 the password, send the first 5 hex
    chars to api.pwnedpasswords.com/range/<prefix>, look for our suffix
    in the response. The full hash never leaves this process.

    Network failures degrade open — we treat unreachable HIBP as "not
    breached" rather than blocking password changes during an outage.
    """
    sha1 = hashlib.sha1(password.encode()).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"https://api.pwnedpasswords.com/range/{prefix}",
                headers={"Add-Padding": "true"},
            )
        if resp.status_code != 200:
            logger.warning(f"[hibp] non-200 from HIBP: {resp.status_code}")
            return False
        for line in resp.text.splitlines():
            hash_suffix, _, _count = line.partition(":")
            if hash_suffix.strip().upper() == suffix:
                return True
        return False
    except Exception as e:
        logger.warning(f"[hibp] check failed: {e!r}")
        return False


async def validate_password(password: str, username: str = "", email: str = "") -> list[str]:
    """Run every active policy rule against the candidate password.
    Returns a list of human-readable error strings. Empty list = pass.
    """
    policy = await get_active_policy()
    errors: list[str] = []

    if len(password) < policy["min_length"]:
        errors.append(f"Password must be at least {policy['min_length']} characters.")
    if policy["require_uppercase"] and not any(c.isupper() for c in password):
        errors.append("Password must contain an uppercase letter.")
    if policy["require_lowercase"] and not any(c.islower() for c in password):
        errors.append("Password must contain a lowercase letter.")
    if policy["require_digit"] and not any(c.isdigit() for c in password):
        errors.append("Password must contain a digit.")
    if policy["require_special"] and not any(c in _SPECIALS for c in password):
        errors.append("Password must contain a special character.")

    # Common-sense check: refuse passwords that are just the username/email.
    # Cheap, catches the most embarrassing patterns.
    lower = password.lower()
    if username and lower == username.lower():
        errors.append("Password must not be your username.")
    if email and lower == email.lower():
        errors.append("Password must not be your email address.")

    # HIBP last because it's a network call — short-circuit if other
    # checks already failed.
    if not errors and policy["check_breach"]:
        if await check_breach(password):
            errors.append(
                "This password has appeared in known data breaches. Choose a different one."
            )

    return errors


async def is_in_recent_history(user_id: str, password: str) -> bool:
    """Return True if the candidate matches any of the user's last N
    passwords (N from `password_history_count`). Compares via bcrypt
    against stored hashes, not plaintext."""
    policy = await get_active_policy()
    n = policy["history_count"]
    if n <= 0:
        return False
    pool = await get_conjure_pool()
    try:
        rows = await pool.fetch(
            """SELECT password_hash FROM password_history
                WHERE user_id = $1
             ORDER BY created_at DESC
                LIMIT $2""",
            user_id, n,
        )
    except asyncpg.exceptions.UndefinedTableError:
        return False
    for row in rows:
        if verify_password(password, row["password_hash"]):
            return True
    return False


async def record_in_history(user_id: str, password_hash: str) -> None:
    """Append the new hash to the user's history. Caller is responsible
    for adhering to history_count cap — we just store; cleanup can be a
    periodic job if the table grows. For now no cleanup is needed since
    `is_in_recent_history` only looks at the most recent N anyway.
    No-op if migration 020 hasn't been applied yet."""
    pool = await get_conjure_pool()
    try:
        await pool.execute(
            "INSERT INTO password_history (user_id, password_hash) VALUES ($1, $2)",
            user_id, password_hash,
        )
    except asyncpg.exceptions.UndefinedTableError:
        return


async def is_password_expired(user_id: str) -> bool:
    """Check the tenant's rotation policy against the user's
    `password_changed_at`. Returns False (not expired) if rotation is
    disabled (rotation_days = 0) or the user has never had a recorded
    change time."""
    policy = await get_active_policy()
    days = policy["rotation_days"]
    if days <= 0:
        return False
    pool = await get_conjure_pool()
    try:
        changed = await pool.fetchval(
            "SELECT password_changed_at FROM users WHERE id = $1", user_id
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False
    if not changed:
        return False
    from datetime import datetime, timedelta, timezone
    return changed < datetime.now(timezone.utc) - timedelta(days=days)
