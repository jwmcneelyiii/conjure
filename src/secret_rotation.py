"""JWT signing-key rotation.

Replaces a tenant's `jwt_secret_ssm` value with a fresh random secret,
moving the prior value into `jwt_secret_previous_ssm` so existing
sessions don't break for the overlap window. After the window expires
the previous key stops being accepted, so a leaked key has a bounded
lifetime even if rotation happens silently.

Two ways this gets called:

1. Manually via the superadmin endpoint when an operator believes a key
   has leaked (use `force_invalidate=True` to set the previous-expires
   timestamp to now, kicking every active session and requiring re-login).

2. Automatically by the in-app scheduler (`run_scheduler`), which sweeps
   every tenant on a cadence and rotates any whose current key is older
   than `ROTATE_AFTER_DAYS`.
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets as _pysecrets
from datetime import datetime, timedelta, timezone

from src.db import (
    _put_ssm_parameter,
    _tenant_settings_cache,
    _tenants_by_host,
    _tenants_by_id,
    _ssm_cache,
    get_conjure_pool,
    set_current_tenant,
)

logger = logging.getLogger(__name__)

# How old a current key has to be before the scheduler will rotate it.
ROTATE_AFTER_DAYS = int(os.environ.get("JWT_ROTATE_AFTER_DAYS", "90"))

# How long the previous key remains accepted after a rotation. Must be
# longer than the JWT TTL (24h) so no one gets booted by a routine
# rotation. Override for testing.
OVERLAP_HOURS = int(os.environ.get("JWT_ROTATION_OVERLAP_HOURS", "25"))

# How often the scheduler sweeps. Doesn't need to be precise; it just
# needs to catch a 90-day cycle within a day.
SWEEP_INTERVAL_SECONDS = int(os.environ.get("JWT_ROTATION_SWEEP_SECONDS", str(6 * 3600)))


def _previous_ssm_path(current_path: str) -> str:
    """Derive the SSM path for the previous-key slot from the current path.

    We keep the pattern stable across rotations: if current is at
    /conjure/<tenant>/jwt_secret then previous lives at
    /conjure/<tenant>/jwt_secret_previous. Each rotation overwrites the
    previous slot with the value that was just retired.
    """
    return current_path.rstrip("/") + "_previous"


async def rotate_jwt_secret_for_current_tenant(*, force_invalidate: bool = False) -> dict:
    """Rotate the JWT signing key for whatever tenant is in the current
    request context. Caller is responsible for setting `set_current_tenant`
    before invoking. Returns a small status dict.

    With force_invalidate=True the previous key's expiry is set to *now*,
    which means the previous secret is never accepted — every active
    session is invalidated immediately. Use only when a key is known or
    suspected to be leaked.
    """
    pool = await get_conjure_pool()

    row = await pool.fetchrow(
        "SELECT jwt_secret_ssm, jwt_secret_previous_ssm FROM tenant_settings WHERE id = 1"
    )
    if not row or not row["jwt_secret_ssm"]:
        raise RuntimeError("Tenant has no jwt_secret_ssm configured")

    current_path = row["jwt_secret_ssm"]
    previous_path = row["jwt_secret_previous_ssm"] or _previous_ssm_path(current_path)

    # Fetch the current value (will become the previous after rotation).
    # Bypass _ssm_cache for the read because if the cache is stale we'd be
    # archiving the wrong value as "previous".
    import boto3
    ssm = boto3.client("ssm")
    resp = ssm.get_parameter(Name=current_path, WithDecryption=True)
    retiring_value = resp["Parameter"]["Value"]

    # Generate the new key. 64 bytes urlsafe → ~86 char token. Plenty of
    # entropy for HS256.
    new_value = _pysecrets.token_urlsafe(64)

    # Write the new current first, then archive the retiring value. If the
    # second write fails, the worst case is "new key is live but previous
    # slot is stale" — sessions on the old key fail open to re-login,
    # which is recoverable. The reverse order (archive then replace) could
    # leave the current slot still holding the old value if the second
    # write failed.
    _put_ssm_parameter(current_path, new_value)
    _put_ssm_parameter(previous_path, retiring_value)

    now = datetime.now(timezone.utc)
    expires_at = now if force_invalidate else now + timedelta(hours=OVERLAP_HOURS)

    await pool.execute(
        """
        UPDATE tenant_settings
           SET jwt_secret_previous_ssm        = $1,
               jwt_secret_previous_expires_at = $2,
               jwt_secret_rotated_at          = $3
         WHERE id = 1
        """,
        previous_path, expires_at, now,
    )

    # Invalidate the per-hostname tenant_settings cache for every alias
    # that points at this tenant DB, so the next request reads the new
    # values instead of the cached pre-rotation snapshot.
    for h in list(_tenant_settings_cache.keys()):
        _tenant_settings_cache.pop(h, None)

    return {
        "rotated_at": now.isoformat(),
        "previous_expires_at": expires_at.isoformat(),
        "force_invalidate": force_invalidate,
    }


async def _rotate_if_due_for_tenant(tenant_id: str, hostname: str) -> str:
    """Run a rotation for one tenant if its current key is older than the
    cadence. Returns a one-word status for logging."""
    set_current_tenant(hostname)
    try:
        pool = await get_conjure_pool()

        # Take a tenant-scoped advisory lock so we don't rotate the same
        # tenant from two processes at once. Released when the connection
        # returns to the pool. tenant_id is hashed to fit a bigint.
        async with pool.acquire() as conn:
            got_lock = await conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                f"jwt-rotate-{tenant_id}",
            )
            if not got_lock:
                return "lock-busy"
            try:
                row = await conn.fetchrow(
                    "SELECT jwt_secret_rotated_at FROM tenant_settings WHERE id = 1"
                )
                if not row:
                    return "no-settings"
                rotated_at = row["jwt_secret_rotated_at"]
                cutoff = datetime.now(timezone.utc) - timedelta(days=ROTATE_AFTER_DAYS)
                if rotated_at and rotated_at > cutoff:
                    return "not-due"
                await rotate_jwt_secret_for_current_tenant()
                logger.info(f"[jwt-rotation] rotated tenant '{tenant_id}'")
                return "rotated"
            finally:
                await conn.execute(
                    "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                    f"jwt-rotate-{tenant_id}",
                )
    finally:
        set_current_tenant("")


async def _sweep_once() -> None:
    """Walk every tenant and rotate any due. One hostname per tenant DB
    is enough — multiple hostnames may alias to the same DB."""
    seen_dbs = set()
    for tenant_id, config in _tenants_by_id.items():
        db = config.get("database")
        if db in seen_dbs:
            continue
        seen_dbs.add(db)

        hostnames = config.get("hostname")
        if isinstance(hostnames, list):
            hostname = hostnames[0] if hostnames else None
        else:
            hostname = hostnames
        if not hostname:
            continue

        try:
            status = await _rotate_if_due_for_tenant(tenant_id, hostname)
            if status not in ("not-due", "lock-busy"):
                logger.info(f"[jwt-rotation] tenant '{tenant_id}': {status}")
        except Exception as e:
            logger.warning(f"[jwt-rotation] tenant '{tenant_id}' failed: {e}")


async def run_scheduler(stop_event: asyncio.Event) -> None:
    """Background coroutine spawned at app startup. Loops forever (until
    the stop_event is set during shutdown), sweeping all tenants on the
    configured interval. A single sweep is cheap — one query per tenant
    DB — so we don't worry about overlap with request handling.
    """
    # Small initial delay so we don't run on the very first tick after a
    # crash-loop redeploy. Lets requests start serving cleanly before
    # touching SSM.
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=60)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        try:
            await _sweep_once()
        except Exception as e:
            logger.warning(f"[jwt-rotation] sweep failed: {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=SWEEP_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
