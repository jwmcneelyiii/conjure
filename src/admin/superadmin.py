"""
SuperAdmin API — cross-tenant management endpoints.

Gated by require_superadmin (Administrator role + is_superadmin flag).
Operates on:
  - S3 tenant config (list, get, update, create tenants)
  - RDS databases (list, clone via databases.py)
  - Module management (list, install via databases.py)
  - Per-tenant AI model (reads/writes the target tenant's settings table)
  - DNS records (check, create via dns.py)
"""

import os
import re
import secrets
import subprocess

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from src.admin.router import require_superadmin
from src.db import (
    _get_ssm_parameter, _put_ssm_parameter, _ssm_cache,
    _build_connect_kwargs, load_tenants, _tenants_by_id, _pools,
)
from src.tenants_store import read_tenants, write_tenants

router = APIRouter(
    prefix="/admin/superadmin",
    tags=["superadmin"],
    dependencies=[Depends(require_superadmin)],
)


# ── Tenants ──────────────────────────────────────────────────────────────────


@router.get("/tenants")
async def list_tenants():
    """Return all tenants from S3 config."""
    data = read_tenants()
    tenants = []
    for tid, config in data.items():
        hostnames = config.get("hostname", [])
        if isinstance(hostnames, str):
            hostnames = [hostnames]
        tenants.append({
            "id": tid,
            "display_name": config.get("display_name", tid),
            "hostname": hostnames[0] if hostnames else "",
            "host": config.get("host", ""),
            "port": config.get("port", 5432),
            "database": config.get("database", ""),
            "username": config.get("username", ""),
            "password_ssm": config.get("password_ssm", ""),
            "dns_control": config.get("dns_control", ""),
            "status": config.get("status", "active"),
        })
    return tenants


class TenantUpdate(BaseModel):
    display_name: Optional[str] = None
    hostname: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    database: Optional[str] = None
    dns_control: Optional[str] = None
    status: Optional[str] = None


@router.put("/tenants/{tenant_id}")
async def update_tenant(tenant_id: str, body: TenantUpdate):
    """Update a tenant entry in S3 config."""
    data = read_tenants()
    if tenant_id not in data:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")
    config = data[tenant_id]
    updates = body.dict(exclude_none=True)
    for key, value in updates.items():
        config[key] = value
    write_tenants(data)
    load_tenants()
    return {"status": "ok", "tenant_id": tenant_id}


class TenantCreate(BaseModel):
    id: str
    display_name: str
    hostname: str
    database: str
    dns_control: str = "envisiondata"
    status: str = "active"


def _tenant_username(tenant_id: str) -> str:
    """Derive the per-tenant Postgres role name from the tenant ID."""
    return f"cj_{tenant_id}"


def _tenant_ssm_path(tenant_id: str) -> str:
    """Derive the SSM parameter path for a tenant's DB password."""
    return f"/conjure/db/{tenant_id}/password"


def _get_admin_conn():
    """Get connection info and psql args for the conjure_admin role."""
    from src.scripts.databases import _get_connection_info, _subprocess_env, _find_pg_tool
    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")
    return conn, env, host_args, psql


def _create_pg_role(host_args, env, psql, database: str, role: str, password: str):
    """Create a Postgres LOGIN role and grant it access to the target database."""
    from src.scripts.databases import _grant_app_role

    # Create the role (IF NOT EXISTS avoids errors on retry)
    create_sql = f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN CREATE ROLE \"{role}\" WITH LOGIN PASSWORD '{password}'; END IF; END $$;"
    result = subprocess.run(
        [psql] + host_args + ["-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", create_sql],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"CREATE ROLE failed: {result.stderr.strip()}")

    # Grant connect + schema permissions on the target database
    _grant_app_role(host_args, env, database, role)


def _generate_password() -> str:
    """Generate a strong random password for a Postgres role."""
    return secrets.token_urlsafe(32)


@router.post("/tenants")
async def create_tenant(body: TenantCreate):
    """Create a new tenant: Postgres role, SSM secret, and S3 config entry."""
    # Validate tenant ID format
    if not re.match(r'^[a-z][a-z0-9_]{1,58}$', body.id):
        raise HTTPException(
            status_code=400,
            detail="Tenant ID must be lowercase alphanumeric/underscores, start with a letter, 2-59 chars",
        )

    data = read_tenants()
    if body.id in data:
        raise HTTPException(status_code=400, detail=f"Tenant '{body.id}' already exists")

    username = _tenant_username(body.id)
    password = _generate_password()
    ssm_path = _tenant_ssm_path(body.id)

    # Create the Postgres role and grant permissions
    conn, env, host_args, psql = _get_admin_conn()
    try:
        _create_pg_role(host_args, env, psql, body.database, username, password)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Store the password in SSM
    _put_ssm_parameter(ssm_path, password)

    # Derive host/port from the admin connection (same RDS instance)
    data[body.id] = {
        "display_name": body.display_name,
        "hostname": body.hostname,
        "host": conn["host"],
        "port": conn["port"],
        "database": body.database,
        "username": username,
        "password_ssm": ssm_path,
        "dns_control": body.dns_control,
        "status": body.status,
    }
    write_tenants(data)
    load_tenants()
    return {"status": "ok", "tenant_id": body.id, "username": username}


async def reset_db_credentials_for_tenant(tenant_id: str, evict_pool: bool = True) -> dict:
    """Idempotent: create-or-rotate the per-tenant Postgres role for one tenant.

    Converges every tenant onto the canonical `cj_<tenant_id>` role with a
    fresh password in `/conjure/db/<tenant_id>/password`, regardless of
    whether the tenant currently uses the shared `conjure_app` role, has
    its own role, or has no DB credentials configured at all.

    Steps:
      1. Generate a strong password.
      2. CREATE ROLE if missing, ALTER ROLE if present (single DO block).
      3. _grant_app_role — idempotent privilege grants.
      4. Write password to SSM at the canonical path.
      5. Update tenants.json (username, password_ssm, db_password_rotated_at).
      6. (optional) Evict the tenant's pools so the next acquire rebuilds
         with the new password.

    Pass `evict_pool=False` if the caller already holds an acquired
    connection from the tenant's pool (e.g. the scheduler holding an
    advisory lock). `pool.close()` waits for checked-out connections to
    return, so calling it while still holding one would deadlock. The
    caller is then responsible for eviction once it releases.

    Returns a status dict including `was_migrated=True` if the tenant
    was previously on a different (or no) role, useful for the UI's
    confirmation toast.
    """
    from datetime import datetime, timezone

    data = read_tenants()
    config = data.get(tenant_id)
    if not config:
        raise RuntimeError(f"Tenant '{tenant_id}' not found")

    database = config.get("database", "")
    if not database:
        raise RuntimeError(f"Tenant '{tenant_id}' has no database configured")

    target_username = _tenant_username(tenant_id)
    target_ssm_path = _tenant_ssm_path(tenant_id)
    was_migrated = config.get("username") != target_username

    password = _generate_password()

    # Create-or-alter the Postgres role in a single statement. The DO
    # block is idempotent: missing → CREATE, present → ALTER. Either
    # way the role ends up with the new password.
    conn, env, host_args, psql = _get_admin_conn()
    upsert_sql = (
        "DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{target_username}') THEN "
        f"CREATE ROLE \"{target_username}\" WITH LOGIN PASSWORD '{password}'; "
        "ELSE "
        f"ALTER ROLE \"{target_username}\" WITH LOGIN PASSWORD '{password}'; "
        "END IF; END $$;"
    )
    result = subprocess.run(
        [psql] + host_args + ["-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", upsert_sql],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"CREATE/ALTER ROLE failed: {result.stderr.strip()}")

    # Grants are idempotent — re-running is safe and ensures coverage of
    # any schemas added since this role was last touched.
    from src.scripts.databases import _grant_app_role
    _grant_app_role(host_args, env, database, target_username)

    # Write the new password to SSM (also updates the in-process cache).
    # Doing this AFTER the ALTER ensures we never publish a password the
    # database doesn't accept. If this fails, the next sweep retries from
    # a fresh state (the rotated_at timestamp wasn't updated).
    _put_ssm_parameter(target_ssm_path, password)

    # Update tenants.json with canonical username + ssm path + timestamp.
    # Always set these, so a manual rotation also resets the auto-rotation
    # clock and so a partial state (no username) gets fixed up.
    config["username"] = target_username
    config["password_ssm"] = target_ssm_path
    config["db_password_rotated_at"] = datetime.now(timezone.utc).isoformat()
    write_tenants(data)
    load_tenants()

    # Evict pools for this tenant so the next acquire rebuilds with the
    # new credentials. Other boxes self-heal via the InvalidPasswordError
    # handler in main.py.
    if evict_pool:
        pools_to_close = []
        for key, pool in list(_pools.items()):
            if key == tenant_id:
                pools_to_close.append((key, pool))
        for key, pool in pools_to_close:
            await pool.close()
            del _pools[key]
        hostnames = config.get("hostname", "")
        if isinstance(hostnames, str):
            hostnames = [hostnames]
        for h in hostnames:
            if h in _pools:
                del _pools[h]

    return {
        "status": "ok",
        "tenant_id": tenant_id,
        "username": target_username,
        "was_migrated": was_migrated,
        "rotated_at": config["db_password_rotated_at"],
    }


@router.post("/tenants/{tenant_id}/reset-db-credentials")
async def reset_db_credentials(tenant_id: str):
    """Create-or-rotate the per-tenant Postgres role.

    Idempotent. Safe to call regardless of whether the tenant currently
    uses the shared `conjure_app` role, its own per-tenant role, or has
    no working credentials at all. Always converges to `cj_<tenant_id>`
    with a fresh password.
    """
    try:
        return await reset_db_credentials_for_tenant(tenant_id)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/tenants/{tenant_id}/db-credentials-status")
async def get_tenant_db_credentials_status(tenant_id: str):
    """Return the DB-credential state for one tenant, mirroring the JWT
    status endpoint. Used by the superadmin UI to render the credentials
    pane (last rotated, age, migration hint)."""
    data = read_tenants()
    config = data.get(tenant_id)
    if not config:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")
    canonical_username = _tenant_username(tenant_id)
    return {
        "username":               config.get("username", ""),
        "canonical_username":      canonical_username,
        "on_canonical_role":       config.get("username") == canonical_username,
        "rotated_at":              config.get("db_password_rotated_at"),
    }


# ── JWT signing-key rotation ────────────────────────────────────────────────


@router.get("/tenants/{tenant_id}/jwt-status")
async def get_tenant_jwt_status(tenant_id: str):
    """Return the JWT signing-key rotation state for one tenant — last
    rotation timestamp and (if a rotation is in flight) when the previous
    key stops being accepted. Used by the superadmin UI to render the
    'JWT Token' pane.

    Returns `needs_migration=True` if migration 017 hasn't been applied to
    this tenant's database yet — the UI surfaces that as a one-click hint
    instead of a 500.
    """
    pool = await _get_tenant_pool(tenant_id)
    try:
        try:
            row = await pool.fetchrow(
                "SELECT jwt_secret_rotated_at, jwt_secret_previous_expires_at "
                "FROM tenant_settings WHERE id = 1"
            )
        except asyncpg.exceptions.UndefinedColumnError:
            return {
                "rotated_at": None,
                "previous_expires_at": None,
                "needs_migration": True,
            }
    finally:
        await pool.close()
    if not row:
        raise HTTPException(status_code=404, detail="No tenant_settings row")
    return {
        "rotated_at": row["jwt_secret_rotated_at"].isoformat() if row["jwt_secret_rotated_at"] else None,
        "previous_expires_at": row["jwt_secret_previous_expires_at"].isoformat() if row["jwt_secret_previous_expires_at"] else None,
        "needs_migration": False,
    }


@router.post("/tenants/{tenant_id}/rotate-jwt-secret")
async def rotate_tenant_jwt_secret(tenant_id: str, force_invalidate: bool = False):
    """Rotate the JWT signing key for a tenant.

    Normal rotation (the default) installs a new signing key while keeping
    the previous key valid for verification during an overlap window of
    JWT_ROTATION_OVERLAP_HOURS hours (default 25). No active sessions are
    interrupted; existing tokens continue to validate until they expire
    naturally on their own 24h TTL.

    Pass ?force_invalidate=true when you suspect the current key has
    leaked. The previous key's expiry is set to NOW, which kicks every
    active session for that tenant immediately. Use sparingly — it
    triggers a sign-in storm.
    """
    from src.db import set_current_tenant
    from src.secret_rotation import rotate_jwt_secret_for_current_tenant

    data = read_tenants()
    config = data.get(tenant_id)
    if not config:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")

    hostnames = config.get("hostname")
    if isinstance(hostnames, list):
        hostname = hostnames[0] if hostnames else None
    else:
        hostname = hostnames
    if not hostname:
        raise HTTPException(status_code=400, detail="Tenant has no hostname")

    set_current_tenant(hostname)
    try:
        result = await rotate_jwt_secret_for_current_tenant(force_invalidate=force_invalidate)
    finally:
        set_current_tenant("")

    return {
        "status": "ok",
        "tenant_id": tenant_id,
        **result,
    }


# ── Per-tenant AI model ─────────────────────────────────────────────────────


async def _get_tenant_pool(tenant_id: str) -> asyncpg.Pool:
    """Get a temporary connection pool for a specific tenant by ID."""
    data = read_tenants()
    config = data.get(tenant_id)
    if not config:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")
    config = {**config, "id": tenant_id}
    kwargs = _build_connect_kwargs(config)
    return await asyncpg.create_pool(**kwargs)


@router.get("/tenants/{tenant_id}/ai-model")
async def get_tenant_model(tenant_id: str):
    """Get the AI model configured for a specific tenant."""
    pool = await _get_tenant_pool(tenant_id)
    try:
        val = await pool.fetchval("SELECT value FROM settings WHERE key = 'ai_model'")
        return {"ai_model": val or "us.anthropic.claude-sonnet-4-6"}
    finally:
        await pool.close()


class ModelUpdate(BaseModel):
    ai_model: str


@router.put("/tenants/{tenant_id}/ai-model")
async def set_tenant_model(tenant_id: str, body: ModelUpdate):
    """Set the AI model for a specific tenant."""
    pool = await _get_tenant_pool(tenant_id)
    try:
        existing = await pool.fetchval("SELECT value FROM settings WHERE key = 'ai_model'")
        if existing is not None:
            await pool.execute(
                "UPDATE settings SET value = $1 WHERE key = 'ai_model'",
                body.ai_model,
            )
        else:
            await pool.execute(
                "INSERT INTO settings (key, value) VALUES ('ai_model', $1)",
                body.ai_model,
            )
        return {"status": "ok", "ai_model": body.ai_model}
    finally:
        await pool.close()


# ── Per-tenant custom email domain (enterprise feature gate) ────────────────


@router.get("/tenants/{tenant_id}/custom-email-enabled")
async def get_tenant_custom_email_enabled(tenant_id: str):
    """Return whether the custom-email-domain feature is enabled for this
    tenant. Read from tenant_settings inside the tenant's own DB."""
    pool = await _get_tenant_pool(tenant_id)
    try:
        row = await pool.fetchrow(
            "SELECT custom_email_enabled, custom_email_domain FROM tenant_settings WHERE id = 1"
        )
        return {
            "enabled": bool(row["custom_email_enabled"]) if row else False,
            "current_domain": (row["custom_email_domain"] if row else None) or "",
        }
    finally:
        await pool.close()


class CustomEmailEnabledUpdate(BaseModel):
    enabled: bool


@router.put("/tenants/{tenant_id}/custom-email-enabled")
async def set_tenant_custom_email_enabled(tenant_id: str, body: CustomEmailEnabledUpdate):
    """Flip the per-tenant custom-email feature flag. When turning OFF an
    active configuration we leave the tenant_settings fields alone — the
    tenant can re-enable without re-doing DNS work — but until the flag
    is back on, send_tenant_email falls back to the platform sender.
    """
    pool = await _get_tenant_pool(tenant_id)
    try:
        await pool.execute(
            "UPDATE tenant_settings SET custom_email_enabled = $1 WHERE id = 1",
            body.enabled,
        )
        return {"status": "ok", "enabled": body.enabled}
    finally:
        await pool.close()


# ── Per-tenant upload caps ──────────────────────────────────────────────────


@router.get("/tenants/{tenant_id}/upload-limits")
async def get_tenant_upload_limits(tenant_id: str):
    """Read this tenant's plan limits: upload caps, storage cap, token caps,
    plus current S3 footprint and current-period token usage.

    Endpoint URL kept as `upload-limits` for backwards compatibility with the
    earlier scope; the UI labels this card "Plan Limits".

    Returns `needs_migration: True` when expected columns are missing so the
    UI can point the operator at Upgrade Platform.
    """
    pool = await _get_tenant_pool(tenant_id)
    try:
        try:
            row = await pool.fetchrow(
                "SELECT max_upload_bytes, max_upload_rows, max_storage_bytes, "
                "       max_tokens_per_period, max_tokens_per_user_per_period "
                "FROM tenant_settings WHERE id = 1"
            )
        except asyncpg.exceptions.UndefinedColumnError:
            return {
                "max_upload_bytes":     None,
                "max_upload_rows":      None,
                "max_storage_bytes":    None,
                "current_storage_bytes": None,
                "max_tokens_per_period":          None,
                "max_tokens_per_user_per_period": None,
                "current_period_tokens":         None,
                "needs_migration":      True,
            }
        current = await pool.fetchval(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM media WHERE deleted_at IS NULL"
        )
        try:
            current_tokens = await pool.fetchval(
                "SELECT COALESCE(SUM(input_tokens + output_tokens "
                "                  + cache_read_tokens + cache_write_tokens), 0) "
                "FROM token_usage WHERE created_at >= date_trunc('month', now())"
            )
        except asyncpg.exceptions.UndefinedTableError:
            current_tokens = None
    finally:
        await pool.close()
    if not row:
        raise HTTPException(status_code=404, detail="No tenant_settings row")
    return {
        "max_upload_bytes":     int(row["max_upload_bytes"])  if row["max_upload_bytes"]  is not None else None,
        "max_upload_rows":      int(row["max_upload_rows"])   if row["max_upload_rows"]   is not None else None,
        "max_storage_bytes":    int(row["max_storage_bytes"]) if row["max_storage_bytes"] is not None else None,
        "current_storage_bytes": int(current or 0),
        "max_tokens_per_period":          int(row["max_tokens_per_period"])          if row["max_tokens_per_period"]          is not None else None,
        "max_tokens_per_user_per_period": int(row["max_tokens_per_user_per_period"]) if row["max_tokens_per_user_per_period"] is not None else None,
        "current_period_tokens":          int(current_tokens) if current_tokens is not None else None,
        "needs_migration":      False,
    }


class UploadLimitsUpdate(BaseModel):
    max_upload_bytes: int
    max_upload_rows: int
    max_storage_bytes: int
    # NULL on either token field means "no cap" for that scope. Cleared by
    # passing null explicitly; superadmin uses 0 in the input box → null here.
    max_tokens_per_period: Optional[int] = None
    max_tokens_per_user_per_period: Optional[int] = None


@router.put("/tenants/{tenant_id}/upload-limits")
async def set_tenant_upload_limits(tenant_id: str, body: UploadLimitsUpdate):
    """Set all plan-limit columns on this tenant's tenant_settings row.

    Treats `0` or negative on token fields as "clear the cap" (NULL = uncapped).
    Upload/storage caps must remain positive.
    """
    if body.max_upload_bytes < 1 or body.max_upload_rows < 1 or body.max_storage_bytes < 1:
        raise HTTPException(status_code=400, detail="Upload/storage caps must be positive integers")

    tenant_tokens = body.max_tokens_per_period if (body.max_tokens_per_period and body.max_tokens_per_period > 0) else None
    user_tokens   = body.max_tokens_per_user_per_period if (body.max_tokens_per_user_per_period and body.max_tokens_per_user_per_period > 0) else None

    pool = await _get_tenant_pool(tenant_id)
    try:
        await pool.execute(
            "UPDATE tenant_settings SET "
            "max_upload_bytes = $1, max_upload_rows = $2, max_storage_bytes = $3, "
            "max_tokens_per_period = $4, max_tokens_per_user_per_period = $5 "
            "WHERE id = 1",
            body.max_upload_bytes, body.max_upload_rows, body.max_storage_bytes,
            tenant_tokens, user_tokens,
        )
        return {
            "status": "ok",
            "max_upload_bytes":  body.max_upload_bytes,
            "max_upload_rows":   body.max_upload_rows,
            "max_storage_bytes": body.max_storage_bytes,
            "max_tokens_per_period":          tenant_tokens,
            "max_tokens_per_user_per_period": user_tokens,
        }
    finally:
        await pool.close()


# ── Databases ────────────────────────────────────────────────────────────────


@router.get("/databases")
async def list_databases():
    """List all conjure_* databases with sizes."""
    from src.scripts.databases import list_all
    return list_all()


class DatabaseCreate(BaseModel):
    name: str
    template: str = ""


@router.post("/databases")
async def create_database(body: DatabaseCreate):
    """Create a new database (fresh or cloned from template)."""
    from src.scripts.databases import create_database as db_create
    try:
        return db_create({"name": body.name, "template": body.template})
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Snapshots ───────────────────────────────────────────────────────────────


def _snapshots_bucket() -> str:
    bucket = os.environ.get("TENANTS_S3_BUCKET")
    if not bucket:
        raise RuntimeError("TENANTS_S3_BUCKET environment variable is not set")
    return bucket


def _snapshot_key(database: str) -> str:
    return f"snapshots/{database}.dump"


@router.get("/databases/{database}/snapshot")
async def check_snapshot(database: str):
    """Check whether a snapshot exists for this database."""
    import boto3
    s3 = boto3.client("s3")
    try:
        resp = s3.head_object(Bucket=_snapshots_bucket(), Key=_snapshot_key(database))
        size = resp["ContentLength"]
        last_modified = resp["LastModified"].isoformat()
        return {"exists": True, "size": size, "last_modified": last_modified}
    except s3.exceptions.ClientError:
        return {"exists": False}


@router.post("/databases/{database}/snapshot")
async def store_snapshot(database: str):
    """Dump a database with pg_dump -Fc and upload to S3."""
    import boto3
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
    )
    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    pg_dump = _find_pg_tool("pg_dump")

    result = subprocess.run(
        [pg_dump, "-Fc"] + host_args + [database],
        capture_output=True, env=env,
    )
    if result.returncode != 0:
        raise HTTPException(status_code=400, detail=f"pg_dump failed: {result.stderr.decode().strip()}")

    s3 = boto3.client("s3")
    key = _snapshot_key(database)
    s3.put_object(Bucket=_snapshots_bucket(), Key=key, Body=result.stdout)

    return {"status": "ok", "database": database, "key": key, "size": len(result.stdout)}


@router.post("/databases/{database}/restore")
async def restore_snapshot(database: str):
    """Restore a database from its S3 snapshot using pg_restore --clean."""
    import boto3
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
    )

    # Download the dump from S3
    s3 = boto3.client("s3")
    key = _snapshot_key(database)
    try:
        resp = s3.get_object(Bucket=_snapshots_bucket(), Key=key)
        dump_data = resp["Body"].read()
    except s3.exceptions.ClientError:
        raise HTTPException(status_code=404, detail=f"No snapshot found for '{database}'")

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    pg_restore = _find_pg_tool("pg_restore")
    psql = _find_pg_tool("psql")

    # Close any cached connection pools for this database so restore isn't blocked
    for key_name, pool in list(_pools.items()):
        try:
            await pool.close()
        except Exception:
            pass
    _pools.clear()

    # Drop all user schemas (CASCADE handles dependent objects like upload tables)
    # then pg_restore into the clean database without --clean
    drop_sql = """
    DO $$
    DECLARE s text;
    BEGIN
        FOR s IN
            SELECT nspname FROM pg_namespace
            WHERE nspname NOT IN ('pg_catalog','information_schema','pg_toast')
              AND nspname NOT LIKE 'pg_temp_%'
              AND nspname NOT LIKE 'pg_toast_temp_%'
        LOOP
            EXECUTE format('DROP SCHEMA %I CASCADE', s);
        END LOOP;
    END $$;
    CREATE SCHEMA public;
    """
    drop_result = subprocess.run(
        [psql] + host_args + ["-d", database, "-v", "ON_ERROR_STOP=1", "-c", drop_sql],
        capture_output=True, text=True, env=env,
    )
    if drop_result.returncode != 0:
        raise HTTPException(status_code=400, detail=f"Schema cleanup failed: {drop_result.stderr.strip()}")

    # Restore from the dump into the now-empty database
    result = subprocess.run(
        [pg_restore, "-d", database] + host_args,
        input=dump_data, capture_output=True, env=env,
    )
    if result.returncode != 0 and b"ERROR" in result.stderr:
        errors = [
            line for line in result.stderr.decode().split("\n")
            if "ERROR" in line and "does not exist" not in line
              and "already exists" not in line
        ]
        if errors:
            raise HTTPException(status_code=400, detail=f"pg_restore errors: {chr(10).join(errors)}")

    # Re-grant permissions for all tenant users that use this database
    from src.scripts.databases import _grant_app_role
    data = read_tenants()
    granted_roles = set()
    for tid, tconfig in data.items():
        if tconfig.get("database") == database:
            username = tconfig.get("username", "")
            if username and username not in granted_roles:
                try:
                    _grant_app_role(host_args, env, database, username)
                    granted_roles.add(username)
                except Exception:
                    pass
    # Always grant conjure_app as well (shared role)
    if "conjure_app" not in granted_roles:
        try:
            _grant_app_role(host_args, env, database, "conjure_app")
        except Exception:
            pass

    return {"status": "ok", "database": database}


# ── Modules ──────────────────────────────────────────────────────────────────


@router.get("/databases/{database}/modules")
async def list_database_modules(database: str):
    """List modules and their status for a specific database."""
    from src.scripts.databases import list_modules
    all_mods = list_modules()
    return [m for m in all_mods if m["database"] == database]


class ModuleInstall(BaseModel):
    module: str


@router.post("/databases/{database}/modules")
async def install_module(database: str, body: ModuleInstall):
    """Install a module on a database, then re-grant for per-tenant users."""
    from src.scripts.databases import create_module, _grant_app_role
    try:
        result = create_module({"database": database, "module": body.module})
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Re-grant permissions for any per-tenant users on this database
    # so the new module schema is accessible
    data = read_tenants()
    conn, env, host_args, psql = _get_admin_conn()
    for tid, config in data.items():
        username = config.get("username", "")
        if config.get("database") == database and username and username != "conjure_app":
            try:
                _grant_app_role(host_args, env, database, username)
            except Exception:
                pass  # non-fatal — grants can be re-run later
    return result


@router.delete("/databases/{database}/modules/{module}")
async def remove_module(database: str, module: str):
    """Remove a module's schema from a database."""
    from src.scripts.databases import _get_connection_info, _subprocess_env, _find_pg_tool
    import subprocess
    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")

    # Module schemas are named module_<name> (e.g. module_cj_store)
    schema_name = f"module_{module}"

    # Drop the schema and remove migration records
    sql = f"DROP SCHEMA IF EXISTS {schema_name} CASCADE; DELETE FROM _migrations WHERE module = '{module}';"
    result = subprocess.run(
        [psql] + host_args + ["-d", database, "-c", sql],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        raise HTTPException(status_code=400, detail=f"Remove failed: {result.stderr.strip()}")

    return {"status": "ok", "database": database, "module": module}


# ── Platform version ─────────────────────────────────────────────────────────


@router.get("/databases/{database}/platform-version")
async def get_platform_version(database: str):
    """Get the current and latest platform migration version for a database."""
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool, _get_applied_migrations
    )
    from pathlib import Path

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]

    applied = _get_applied_migrations(host_args, env, database)
    platform_applied = applied.get("platform", set())

    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations" / "platform"
    total = len(list(migrations_dir.glob("*.sql")))

    return {"applied": len(platform_applied), "total": total}


@router.post("/databases/{database}/upgrade-platform")
async def upgrade_platform(database: str):
    """Run only pending platform migrations on a database."""
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
        _get_applied_migrations, _ensure_migrations_table, _record_migration,
    )
    from pathlib import Path
    import subprocess as _sp

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")

    _ensure_migrations_table(host_args, env, database, psql)
    applied = _get_applied_migrations(host_args, env, database)
    applied_files = applied.get("platform", set())

    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations" / "platform"
    sql_files = sorted(migrations_dir.glob("*.sql"))
    pending = [f for f in sql_files if f.name not in applied_files]

    if not pending:
        return {"status": "ok", "message": "Already up to date"}

    try:
        for sql_file in pending:
            result = _sp.run(
                [psql] + host_args + ["-d", database, "-f", str(sql_file),
                 "--set", "ON_ERROR_STOP=1"],
                capture_output=True, text=True, env=env,
            )
            if result.returncode != 0:
                raise RuntimeError(f"Migration {sql_file.name} failed: {result.stderr.strip()}")
            _record_migration(host_args, env, database, psql, "platform", sql_file.name)
        return {"status": "ok", "applied": len(pending)}
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── DNS ──────────────────────────────────────────────────────────────────────


@router.get("/dns/{hostname}")
async def check_dns(hostname: str):
    """Check if a DNS record exists for the given hostname."""
    from src.scripts.dns import list_all
    records = list_all()
    match = next((r for r in records if r["name"] == hostname), None)
    return {"found": match is not None, "record": match}


class DnsCreate(BaseModel):
    name: str


@router.post("/dns")
async def create_dns_record(body: DnsCreate):
    """Create a DNS record + ACM cert pointing at the ALB."""
    from src.scripts.dns import create_dns
    try:
        return create_dns({"name": body.name})
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))



# ── Platform settings ────────────────────────────────────────────────────────


@router.get("/platform-settings")
async def get_platform_settings():
    """Return the current platform-wide settings (rate-limit thresholds,
    etc.). Defaults are applied to any unset fields, so the response is
    always fully populated. Edited via PUT below."""
    from src.admin_settings_store import read_settings, DEFAULTS
    return {
        "current": read_settings(force_refresh=True),
        "defaults": DEFAULTS,
    }


class PlatformSettingsUpdate(BaseModel):
    rate_limits: Optional[dict] = None
    secret_rotation: Optional[dict] = None


@router.put("/platform-settings")
async def put_platform_settings(body: PlatformSettingsUpdate):
    """Write platform settings to S3 and refresh the in-memory cache.
    Other boxes pick up the new values within the cache TTL (30s).

    Partial update: only sections present in the payload are overwritten;
    unmentioned sections fall through to their current values so an older
    client doesn't accidentally clobber sections it doesn't know about.
    """
    from src.admin_settings_store import write_settings, read_settings
    payload: dict = dict(read_settings(force_refresh=True))
    if body.rate_limits is not None:
        payload["rate_limits"] = body.rate_limits
    if body.secret_rotation is not None:
        payload["secret_rotation"] = body.secret_rotation
    saved = write_settings(payload)
    return {"current": saved}


# ── Cross-tenant usage (Logs across all tenants) ─────────────────────────────
#
# Fans out across every tenant DB the same way the prune scheduler does:
# dedupe by `database`, iterate `_tenants_by_id`, set_current_tenant +
# get_conjure_pool per tenant. No central audit DB — keeps PG-role-is-
# the-boundary intact.

_SA_USAGE_EVENT_TYPES = (
    "login", "login_failed", "login_locked", "logout", "sso_login",
    "password_reset_requested", "password_reset_consumed", "page_view",
)

_SA_USAGE_INTERVAL = {
    "24h": "1 day", "7d": "7 days", "30d": "30 days", "90d": "90 days",
}


def _sa_interval(range_key: str) -> str:
    return _SA_USAGE_INTERVAL.get(range_key, "7 days")


def _sa_iter_tenants():
    """Yield (tenant_id, display_name, hostname) for each unique tenant DB.

    Tenants in `_tenants_by_id` can share a database (multi-hostname
    aliasing); we dedupe by `database` so a per-DB query runs once.
    """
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
        display_name = config.get("display_name") or tenant_id
        yield tenant_id, display_name, hostname


@router.get("/usage/summary")
async def superadmin_usage_summary(range: str = "7d"):
    """Per-tenant rollup for the chosen range.

    Returns one row per tenant DB with the same five counts as the
    per-tenant summary endpoint plus a `last_event_at` timestamp so the
    UI can sort by "active right now"."""
    from src.db import set_current_tenant, get_conjure_pool
    interval = _sa_interval(range)
    out = []
    for tenant_id, display_name, hostname in _sa_iter_tenants():
        set_current_tenant(hostname)
        try:
            pool = await get_conjure_pool()
            row = await pool.fetchrow(
                """SELECT
                     SUM(CASE WHEN event_type IN ('login','sso_login') THEN 1 ELSE 0 END) AS logins,
                     SUM(CASE WHEN event_type IN ('login_failed','login_locked') THEN 1 ELSE 0 END) AS failed,
                     SUM(CASE WHEN event_type = 'page_view' THEN 1 ELSE 0 END) AS page_views,
                     SUM(CASE WHEN event_type = 'page_view' AND user_id IS NULL THEN 1 ELSE 0 END) AS public_page_views,
                     COUNT(DISTINCT user_id) FILTER (WHERE user_id IS NOT NULL) AS active_users,
                     MAX(occurred_at) AS last_event_at
                   FROM usage_events
                  WHERE occurred_at >= now() - ($1 || '')::interval""",
                interval,
            )
            out.append({
                "tenant_id":         tenant_id,
                "display_name":      display_name,
                "hostname":          hostname,
                "logins":            int(row["logins"] or 0) if row else 0,
                "failed":            int(row["failed"] or 0) if row else 0,
                "page_views":        int(row["page_views"] or 0) if row else 0,
                "public_page_views": int(row["public_page_views"] or 0) if row else 0,
                "active_users":      int(row["active_users"] or 0) if row else 0,
                "last_event_at":     row["last_event_at"].isoformat() if row and row["last_event_at"] else None,
                "available":         True,
            })
        except Exception as e:
            out.append({
                "tenant_id":   tenant_id,
                "display_name": display_name,
                "hostname":    hostname,
                "logins":      0, "failed": 0, "page_views": 0,
                "public_page_views": 0, "active_users": 0,
                "last_event_at": None,
                "available":   False,
                "note":        f"unavailable: {e!r}",
            })
        finally:
            set_current_tenant("")
    # Sort by recent activity descending — newest-active tenant first.
    out.sort(key=lambda t: (t["last_event_at"] or ""), reverse=True)
    return {"tenants": out}


@router.get("/usage/events")
async def superadmin_usage_events(
    range: str = "7d",
    tenant_id: Optional[str] = None,
    event_type: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """Cross-tenant event feed.

    Each tenant DB is queried for its top (limit+offset) rows in range;
    the union is merge-sorted by `occurred_at` desc and sliced. This is
    correct for any (offset+limit) ≤ per-tenant cap (currently 1000).
    For deeper paging, narrow the filters."""
    from src.db import set_current_tenant, get_conjure_pool

    interval = _sa_interval(range)
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    per_tenant_cap = max(1000, limit + offset)
    et = event_type if event_type in _SA_USAGE_EVENT_TYPES else None

    merged: list = []
    notes: dict = {}
    for tid, display_name, hostname in _sa_iter_tenants():
        if tenant_id and tid != tenant_id:
            continue
        set_current_tenant(hostname)
        try:
            pool = await get_conjure_pool()
            args: list = [interval]
            where = ["e.occurred_at >= now() - ($1 || '')::interval"]
            if et:
                args.append(et)
                where.append(f"e.event_type = ${len(args)}")
            where_sql = " AND ".join(where)
            args.append(per_tenant_cap)
            rows = await pool.fetch(
                f"""SELECT e.id, e.occurred_at, e.event_type, e.user_id, e.page_id,
                            e.ip, e.user_agent, e.metadata,
                            u.username, p.title AS page_title
                       FROM usage_events e
                       LEFT JOIN users u ON u.id = e.user_id
                       LEFT JOIN pages p ON p.id = e.page_id
                      WHERE {where_sql}
                      ORDER BY e.occurred_at DESC
                      LIMIT ${len(args)}""",
                *args,
            )
            for r in rows:
                merged.append((r["occurred_at"], tid, display_name, r))
        except Exception as e:
            notes[tid] = f"unavailable: {e!r}"
        finally:
            set_current_tenant("")

    merged.sort(key=lambda x: x[0] or 0, reverse=True)
    sliced = merged[offset:offset + limit]
    total = len(merged)  # bounded by per_tenant_cap × tenant_count

    import json as _json
    events = []
    for occurred_at, tid, display_name, r in sliced:
        md = r["metadata"]
        if isinstance(md, str):
            try:
                md = _json.loads(md)
            except Exception:
                md = None
        events.append({
            "id":            str(r["id"]),
            "tenant_id":     tid,
            "tenant_label": display_name,
            "occurred_at":   r["occurred_at"].isoformat() if r["occurred_at"] else None,
            "event_type":    r["event_type"],
            "user_id":       str(r["user_id"]) if r["user_id"] else None,
            "username":      r["username"],
            "page_id":       str(r["page_id"]) if r["page_id"] else None,
            "page_title":    r["page_title"],
            "ip":            str(r["ip"]) if r["ip"] else None,
            "user_agent":    r["user_agent"],
            "metadata":      md,
        })
    return {
        "events": events,
        "total":  total,
        "per_tenant_cap": per_tenant_cap,
        "notes":  notes,
    }
