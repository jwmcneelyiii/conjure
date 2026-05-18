"""TOTP MFA + backup codes.

RFC 6238 implemented inline so we don't take a `pyotp` dependency for
~30 lines of code. Secrets are stored in SSM (per the Conjure
convention for credentials), backup codes are bcrypt-hashed in the
users row.

Verification accepts a ±1 step window (30s either side) for clock drift,
which is the conventional default.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets as _pysecrets
import struct
import time
from urllib.parse import quote

import bcrypt

from src.db import (
    _delete_ssm_parameter, _get_ssm_parameter, _put_ssm_parameter,
    get_conjure_pool, get_current_tenant_id,
)

logger = logging.getLogger(__name__)


# How many ±30-second steps from "now" we accept. 1 = current code plus
# the immediately previous and next, covering ~90s of clock drift in
# either direction.
TOTP_DRIFT_WINDOW = 1

# Backup codes minted per enrollment. 10 is the de-facto standard.
BACKUP_CODE_COUNT = 10


# ── Inline RFC 6238 TOTP ──────────────────────────────────────────────


def _totp_at(secret_b32: str, t: int) -> str:
    """Compute the 6-digit TOTP value for the given Unix timestamp."""
    counter = t // 30
    key = base64.b32decode(_pad_b32(secret_b32), casefold=True)
    msg = struct.pack(">Q", counter)
    h = hmac.new(key, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code = (struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return str(code).zfill(6)


def _pad_b32(s: str) -> str:
    """Restore padding the secret may have been stored without."""
    pad = (-len(s)) % 8
    return s + ("=" * pad)


def verify_totp(secret_b32: str, code: str) -> bool:
    if not code or not code.strip().isdigit() or len(code.strip()) != 6:
        return False
    now = int(time.time())
    code = code.strip()
    for offset in range(-TOTP_DRIFT_WINDOW, TOTP_DRIFT_WINDOW + 1):
        if _totp_at(secret_b32, now + offset * 30) == code:
            return True
    return False


def generate_secret(length_bytes: int = 20) -> str:
    """Generate a base32-encoded TOTP secret. 20 bytes (160 bits) is the
    RFC 6238 recommendation."""
    raw = _pysecrets.token_bytes(length_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def otpauth_uri(secret_b32: str, account: str, issuer: str) -> str:
    """Build the `otpauth://totp/...` URI the user scans/imports into
    their authenticator app. Both issuer fields are required for
    correct app display (some apps use the path, some use the param)."""
    issuer_q  = quote(issuer)
    account_q = quote(account)
    return (
        f"otpauth://totp/{issuer_q}:{account_q}"
        f"?secret={secret_b32}&issuer={issuer_q}&algorithm=SHA1&digits=6&period=30"
    )


# ── SSM-backed secret storage ─────────────────────────────────────────


def _mfa_ssm_path(user_id: str) -> str:
    tenant_id = get_current_tenant_id()
    return f"/conjure/mfa/{tenant_id}/{user_id}/secret"


def store_secret(user_id: str, secret_b32: str) -> str:
    """Put the TOTP secret in SSM and return the path. Idempotent
    overwrite — re-enrollment replaces the prior secret."""
    path = _mfa_ssm_path(user_id)
    _put_ssm_parameter(path, secret_b32)
    return path


def load_secret(ssm_path: str) -> str:
    return _get_ssm_parameter(ssm_path)


def delete_secret(ssm_path: str) -> None:
    """Best-effort SSM delete. Tolerant of missing parameters."""
    try:
        _delete_ssm_parameter(ssm_path)
    except Exception as e:
        logger.warning(f"[mfa] failed to delete SSM secret {ssm_path}: {e!r}")


# ── Backup codes ──────────────────────────────────────────────────────


def generate_backup_codes(count: int = BACKUP_CODE_COUNT) -> list[str]:
    """Generate one-time recovery codes. Format is XXXX-XXXX where each
    block is uppercase alphanumeric (no ambiguous chars). Returns the
    plaintext list — caller MUST show these to the user once and then
    only store the hashes."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
    def one() -> str:
        s = "".join(_pysecrets.choice(alphabet) for _ in range(8))
        return f"{s[:4]}-{s[4:]}"
    return [one() for _ in range(count)]


def hash_backup_codes(codes: list[str]) -> list[str]:
    """bcrypt the plaintext codes. Stored on the users row."""
    return [bcrypt.hashpw(c.encode(), bcrypt.gensalt()).decode() for c in codes]


def consume_backup_code(stored_hashes: list[str], candidate: str) -> tuple[bool, list[str]]:
    """Check candidate against stored hashes. Returns (matched, new_hashes).
    new_hashes has the matched entry removed (single-use).
    """
    candidate = (candidate or "").strip().upper().replace(" ", "")
    if not candidate:
        return False, list(stored_hashes or [])
    # Some user input forms add the hyphen back themselves; tolerate both
    # 8-char and 4-4-char forms.
    if len(candidate) == 8:
        candidate = f"{candidate[:4]}-{candidate[4:]}"
    if not stored_hashes:
        return False, []
    remaining: list[str] = []
    matched = False
    for h in stored_hashes:
        if not matched:
            try:
                if bcrypt.checkpw(candidate.encode(), h.encode()):
                    matched = True
                    continue  # don't keep — single-use
            except (ValueError, TypeError):
                pass
        remaining.append(h)
    return matched, remaining


# ── High-level user-MFA state ─────────────────────────────────────────


async def get_user_mfa_state(user_id: str) -> dict:
    import asyncpg
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            """SELECT mfa_enabled, mfa_secret_ssm, mfa_backup_codes_hashes, mfa_enrolled_at
                 FROM users WHERE id = $1""",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {"mfa_enabled": False, "backup_codes_remaining": 0, "mfa_enrolled_at": None}
    if not row:
        return {"mfa_enabled": False, "backup_codes_remaining": 0}
    return {
        "mfa_enabled":             bool(row["mfa_enabled"]),
        "mfa_secret_ssm":          row["mfa_secret_ssm"],
        "backup_codes_remaining":  len(row["mfa_backup_codes_hashes"] or []),
        "mfa_enrolled_at":         row["mfa_enrolled_at"].isoformat() if row["mfa_enrolled_at"] else None,
    }


async def is_mfa_required_for_tenant() -> bool:
    import asyncpg
    pool = await get_conjure_pool()
    try:
        val = await pool.fetchval(
            "SELECT mfa_required FROM tenant_settings WHERE id = 1"
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False
    return bool(val)


async def compute_mfa_enrollment_gate(user_id: str) -> dict:
    """Determine the MFA-enrollment gate state for this user under the
    current tenant policy. Returns one of:

      {}                                          → no gate; user is enrolled
                                                    or tenant doesn't require MFA.
      {"mfa_enrollment_required": True,
       "mfa_grace_days_remaining": N}             → in grace; nag the user.
      {"mfa_enrollment_blocked":  True}           → past grace; force enrollment.

    Side effect: starts the per-user grace clock the first time we see
    "tenant requires MFA + user unenrolled" by writing
    `users.mfa_required_since = NOW()`. Cleared when the user enrolls
    or the tenant turns the policy off.

    Graceful: if migration 021 hasn't been applied (`mfa_required_since`
    missing), behaves as if the gate doesn't exist — returns {}.
    """
    import asyncpg
    from datetime import datetime, timezone

    pool = await get_conjure_pool()
    try:
        settings = await pool.fetchrow(
            "SELECT mfa_required, mfa_grace_period_days FROM tenant_settings WHERE id = 1"
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {}
    if not settings or not settings["mfa_required"]:
        # Policy not requiring MFA. Clear any stale clock from a previous
        # policy-enabled period so the user doesn't get the bad
        # experience of "policy off but I still see the grace timer."
        try:
            await pool.execute(
                "UPDATE users SET mfa_required_since = NULL WHERE id = $1 AND mfa_required_since IS NOT NULL",
                user_id,
            )
        except asyncpg.exceptions.UndefinedColumnError:
            pass
        return {}

    try:
        user_row = await pool.fetchrow(
            "SELECT mfa_enabled, mfa_required_since FROM users WHERE id = $1",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return {}
    if not user_row:
        return {}

    # User is enrolled — no gate. Tidy up the clock so it can restart
    # fresh if they ever disable MFA and policy is still on.
    if user_row["mfa_enabled"]:
        if user_row["mfa_required_since"]:
            try:
                await pool.execute(
                    "UPDATE users SET mfa_required_since = NULL WHERE id = $1",
                    user_id,
                )
            except asyncpg.exceptions.UndefinedColumnError:
                pass
        return {}

    grace_days = int(settings["mfa_grace_period_days"] or 7)
    required_since = user_row["mfa_required_since"]
    if required_since is None:
        # First touch under this policy — start the clock now.
        required_since = datetime.now(timezone.utc)
        try:
            await pool.execute(
                "UPDATE users SET mfa_required_since = $1 WHERE id = $2",
                required_since, user_id,
            )
        except asyncpg.exceptions.UndefinedColumnError:
            # Column missing — degrade to no gate (don't accidentally
            # block users on a partially-migrated DB).
            return {}

    elapsed_seconds = (datetime.now(timezone.utc) - required_since).total_seconds()
    grace_seconds = grace_days * 86400
    if elapsed_seconds >= grace_seconds:
        return {"mfa_enrollment_blocked": True}
    remaining_days = max(0, int((grace_seconds - elapsed_seconds) / 86400))
    return {
        "mfa_enrollment_required": True,
        "mfa_grace_days_remaining": remaining_days,
    }


async def verify_user_code(user_id: str, code: str) -> tuple[bool, str]:
    """Verify a code against the user's TOTP secret OR a backup code.
    Returns (matched, kind) where kind is 'totp' or 'backup'. On a
    successful backup-code match, the code is consumed from the user
    row.
    """
    import asyncpg
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            """SELECT mfa_secret_ssm, mfa_backup_codes_hashes
                 FROM users WHERE id = $1""",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return False, ""
    if not row:
        return False, ""

    # Try TOTP first — it's the common path.
    if row["mfa_secret_ssm"]:
        try:
            secret = load_secret(row["mfa_secret_ssm"])
            if verify_totp(secret, code):
                return True, "totp"
        except Exception as e:
            logger.warning(f"[mfa] secret load failed for user {user_id}: {e!r}")

    # Fall back to backup code (single-use).
    matched, remaining = consume_backup_code(row["mfa_backup_codes_hashes"] or [], code)
    if matched:
        await pool.execute(
            "UPDATE users SET mfa_backup_codes_hashes = $1 WHERE id = $2",
            remaining, user_id,
        )
        return True, "backup"
    return False, ""
