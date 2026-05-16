"""Secret rotation — JWT signing keys and per-tenant DB passwords.

Two independent rotation tracks, both swept by the same scheduler:

  JWT signing keys
    Replaces a tenant's `jwt_secret_ssm` value with a fresh random secret,
    moving the prior value into `jwt_secret_previous_ssm` so existing
    sessions don't break for the overlap window. After the window expires
    the previous key stops being accepted, so a leaked key has a bounded
    lifetime even if rotation happens silently.

  Per-tenant Postgres role passwords
    Converges every tenant onto `cj_<tenant_id>` with a fresh password in
    SSM. Idempotent: works whether the tenant currently uses the shared
    `conjure_app` role, has its own role, or has no working credentials.
    Postgres can't dual-validate passwords (unlike JWT) so other boxes
    self-heal via the InvalidPasswordError handler in main.py.

Both tracks run on the same cadence (every 6 hours by default), use the
same per-tenant advisory-lock pattern, and read their rotation thresholds
from `platform_settings.json` (editable in Superadmin → Settings).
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

# Default rotation cadence (in days). Read from platform_settings.json
# at sweep time, with env-var fallback for first run before anyone clicks
# Save, and a hardcoded default for first-run before S3 even exists.
_DEFAULT_JWT_ROTATE_AFTER_DAYS = int(os.environ.get("JWT_ROTATE_AFTER_DAYS", "90"))
_DEFAULT_DB_PASSWORD_ROTATE_AFTER_DAYS = int(os.environ.get("DB_PASSWORD_ROTATE_AFTER_DAYS", "90"))

# How long the previous JWT key remains accepted after a rotation. Must
# be longer than the JWT TTL (24h) so no one gets booted by a routine
# rotation. Postgres has no equivalent — a role has one password.
OVERLAP_HOURS = int(os.environ.get("JWT_ROTATION_OVERLAP_HOURS", "25"))

# How often the scheduler sweeps. Doesn't need to be precise; it just
# needs to catch a 90-day cycle within a day.
SWEEP_INTERVAL_SECONDS = int(os.environ.get("JWT_ROTATION_SWEEP_SECONDS", str(6 * 3600)))


def _rotation_thresholds() -> tuple[int, int]:
    """Read current rotation cadence from platform settings, falling back
    to env vars then hardcoded defaults. Returns (jwt_days, db_pw_days).
    """
    try:
        from src.admin_settings_store import read_settings
        cfg = read_settings().get("secret_rotation", {}) or {}
        jwt_days = int(cfg.get("jwt_rotate_after_days", _DEFAULT_JWT_ROTATE_AFTER_DAYS))
        db_days = int(cfg.get("db_password_rotate_after_days", _DEFAULT_DB_PASSWORD_ROTATE_AFTER_DAYS))
        return jwt_days, db_days
    except Exception:
        return _DEFAULT_JWT_ROTATE_AFTER_DAYS, _DEFAULT_DB_PASSWORD_ROTATE_AFTER_DAYS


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


async def _rotate_jwt_if_due_for_tenant(tenant_id: str, hostname: str, threshold_days: int) -> str:
    """Run a JWT rotation for one tenant if its current key is older than
    the cadence. Returns a one-word status for logging."""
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
                cutoff = datetime.now(timezone.utc) - timedelta(days=threshold_days)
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


async def _rotate_db_password_if_due_for_tenant(
    tenant_id: str, hostname: str, threshold_days: int
) -> str:
    """Run a DB-password rotation for one tenant if its current password is
    older than the cadence. The 'due' check reads from tenants.json
    (`db_password_rotated_at`) rather than the tenant DB so it works even
    for tenants currently on the shared `conjure_app` role (no canonical
    role yet → never rotated → always due, which is the right behavior:
    the first sweep migrates them).

    Uses the same advisory-lock pattern as JWT rotation (against the
    tenant DB) for multi-process safety. Returns a one-word status.
    """
    from src.tenants_store import read_tenants

    data = read_tenants()
    config = data.get(tenant_id)
    if not config:
        return "no-config"

    rotated_at_str = config.get("db_password_rotated_at")
    if rotated_at_str:
        try:
            rotated_at = datetime.fromisoformat(rotated_at_str)
            cutoff = datetime.now(timezone.utc) - timedelta(days=threshold_days)
            if rotated_at > cutoff:
                return "not-due"
        except ValueError:
            pass  # malformed timestamp → treat as due

    set_current_tenant(hostname)
    try:
        pool = await get_conjure_pool()
        rotated_ok = False
        async with pool.acquire() as conn:
            got_lock = await conn.fetchval(
                "SELECT pg_try_advisory_lock(hashtextextended($1, 0))",
                f"db-pw-rotate-{tenant_id}",
            )
            if not got_lock:
                return "lock-busy"
            try:
                # Deferred import — superadmin imports from db.py which
                # imports from secret_rotation indirectly. Function-scope
                # keeps the import graph acyclic at module load.
                from src.admin.superadmin import reset_db_credentials_for_tenant
                # Skip pool eviction inside the function: pool.close()
                # waits for checked-out connections to return, and we're
                # still holding `conn` from this very pool. Eviction
                # happens below, after the connection is released.
                await reset_db_credentials_for_tenant(tenant_id, evict_pool=False)
                rotated_ok = True
                logger.info(f"[db-pw-rotation] rotated tenant '{tenant_id}'")
            finally:
                await conn.execute(
                    "SELECT pg_advisory_unlock(hashtextextended($1, 0))",
                    f"db-pw-rotate-{tenant_id}",
                )

        # Connection is back in the pool now. Safe to evict so the next
        # acquire on this process rebuilds with the freshly-written SSM
        # password. Other boxes self-heal via main.py's exception handler.
        if rotated_ok:
            from src.db import invalidate_tenant_pool_for_hostname
            await invalidate_tenant_pool_for_hostname(hostname)
        return "rotated" if rotated_ok else "lock-busy"
    finally:
        set_current_tenant("")


async def _sweep_once() -> None:
    """Walk every tenant and rotate any due. One hostname per tenant DB
    is enough — multiple hostnames may alias to the same DB. Two
    independent checks per tenant (JWT, DB password) so the cadences can
    diverge without coupling.
    """
    jwt_days, db_days = _rotation_thresholds()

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
            status = await _rotate_jwt_if_due_for_tenant(tenant_id, hostname, jwt_days)
            if status not in ("not-due", "lock-busy"):
                logger.info(f"[jwt-rotation] tenant '{tenant_id}': {status}")
        except Exception as e:
            logger.warning(f"[jwt-rotation] tenant '{tenant_id}' failed: {e}")

        try:
            status = await _rotate_db_password_if_due_for_tenant(tenant_id, hostname, db_days)
            if status not in ("not-due", "lock-busy"):
                logger.info(f"[db-pw-rotation] tenant '{tenant_id}': {status}")
        except Exception as e:
            logger.warning(f"[db-pw-rotation] tenant '{tenant_id}' failed: {e}")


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
