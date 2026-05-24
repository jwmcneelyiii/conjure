import asyncpg
import boto3
import json
import os
from contextvars import ContextVar
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Contextvar set by middleware on each request — holds the tenant hostname
_current_tenant: ContextVar[str] = ContextVar("current_tenant", default="")

# Set by TenantMiddleware on each request. Holds the absolute URL prefix
# the request came in on — e.g. "http://localhost:8000" in dev or
# "https://app.acmecorp.com" in prod. Used when generating links inside
# emails so the URL is something the user can actually click (the bare
# tenant hostname loses the dev port and the scheme is unknown without
# the request).
_current_request_base_url: ContextVar[str] = ContextVar("current_request_base_url", default="")

# Pool cache: hostname -> asyncpg.Pool
_pools: dict[str, asyncpg.Pool] = {}

# Per-hostname tenant_settings cache: hostname -> resolved settings dict
_tenant_settings_cache: dict[str, dict] = {}

# Loaded tenant config: id -> {hostname, host, port, database, ...}
_tenants_by_id: dict = {}

# Reverse lookup: hostname -> tenant config (built at load time)
_tenants_by_host: dict = {}

# Last-seen S3 ETag for tenants.json. The background poller compares
# against this to decide whether to reload.
_tenants_etag: str | None = None

# SSM parameter cache: parameter_path -> value
_ssm_cache: dict[str, str] = {}


def _get_ssm_parameter(path: str) -> str:
    """Fetch a parameter from AWS SSM Parameter Store, with caching."""
    if path in _ssm_cache:
        return _ssm_cache[path]
    ssm = boto3.client("ssm")
    resp = ssm.get_parameter(Name=path, WithDecryption=True)
    value = resp["Parameter"]["Value"]
    _ssm_cache[path] = value
    return value


def _put_ssm_parameter(path: str, value: str):
    """Store a SecureString parameter in SSM and update the cache."""
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name=path, Value=value, Type="SecureString", Overwrite=True)
    _ssm_cache[path] = value


def _delete_ssm_parameter(path: str):
    """Delete a parameter from SSM and clear it from cache."""
    ssm = boto3.client("ssm")
    try:
        ssm.delete_parameter(Name=path)
    except ssm.exceptions.ParameterNotFound:
        pass
    _ssm_cache.pop(path, None)


def _connection_ssm_path(connection_id: str, field_key: str) -> str:
    """Build the SSM path for a connection secret field."""
    return f"/conjure/connections/{connection_id}/{field_key}"


def get_secret_keys(conn_type: str) -> list[str]:
    """Return the config field keys that are secrets for a given connection type."""
    from src.admin.conn_templates import TEMPLATES
    template = TEMPLATES.get(conn_type, {})
    return [f["key"] for f in template.get("fields", []) if f.get("secret")]


def store_connection_secrets(connection_id: str, conn_type: str, config: dict) -> dict:
    """Extract secret fields from config, store in SSM, replace with SSM paths.
    Returns the sanitized config (secrets replaced with ssm_path references)."""
    secret_keys = get_secret_keys(conn_type)
    sanitized = dict(config)
    for key in secret_keys:
        value = sanitized.pop(key, None)
        if value and not value.startswith("/conjure/"):
            # It's a real secret value, store it
            ssm_path = _connection_ssm_path(connection_id, key)
            _put_ssm_parameter(ssm_path, value)
            sanitized[f"{key}_ssm"] = ssm_path
        elif value and value.startswith("/conjure/"):
            # Already an SSM path, keep as-is
            sanitized[f"{key}_ssm"] = value
    return sanitized


_TENANT_DB_FIELDS = ("host", "port", "database", "username", "password", "password_ssm")


def auto_system_connection(conn_type: str, config: dict) -> dict:
    """Normalize a connection config around its `_system` flag.

    The UI's "Use System Credentials" checkbox is authoritative — if the
    request explicitly sets `_system`, that decision wins:
      * `_system: True`  → strip credential/host fields so the connection
        rides the tenant pool (rotation handled invisibly).
      * `_system: False` → drop the falsey flag and keep what the user typed.

    When no explicit `_system` is set (external API callers, legacy data),
    fall back to auto-detection: if the postgres config's host+database
    match the current tenant's DB, treat it as a system connection.
    """
    if conn_type != "postgres":
        return config
    if "_system" in config:
        if config["_system"]:
            return {k: v for k, v in config.items() if k not in _TENANT_DB_FIELDS}
        sanitized = dict(config)
        sanitized.pop("_system", None)
        return sanitized
    hostname = _current_tenant.get()
    if not hostname:
        return config
    tenant_config = _tenants_by_host.get(hostname)
    if not tenant_config:
        return config
    matches = (
        config.get("host") == tenant_config.get("host")
        and config.get("database") == tenant_config.get("database")
    )
    if matches:
        sanitized = {k: v for k, v in config.items() if k not in _TENANT_DB_FIELDS}
        sanitized["_system"] = True
        return sanitized
    return config


def resolve_connection_secrets(conn_type: str, config: dict) -> dict:
    """Hydrate a config dict by resolving SSM paths back to real values."""
    secret_keys = get_secret_keys(conn_type)
    resolved = dict(config)
    for key in secret_keys:
        ssm_key = f"{key}_ssm"
        ssm_path = resolved.pop(ssm_key, None)
        if ssm_path:
            resolved[key] = _get_ssm_parameter(ssm_path)
        # If the key already exists with a plain value (legacy), leave it
    return resolved


def mask_connection_secrets(conn_type: str, config: dict) -> dict:
    """Return config with secret values masked for the admin UI."""
    secret_keys = get_secret_keys(conn_type)
    masked = dict(config)
    for key in secret_keys:
        ssm_key = f"{key}_ssm"
        if ssm_key in masked:
            masked.pop(ssm_key)
            masked[key] = "••••••••"
        elif key in masked and masked[key]:
            masked[key] = "••••••••"
    return masked


def load_tenants():
    """Load tenants doc from S3 and build hostname lookup. Also captures
    the S3 ETag so the background poller can detect future changes."""
    global _tenants_by_id, _tenants_by_host, _tenants_etag
    from src.tenants_store import read_tenants_with_etag
    _tenants_by_id, _tenants_etag = read_tenants_with_etag()
    _tenants_by_host = {}
    for tenant_id, config in _tenants_by_id.items():
        config["id"] = tenant_id
        hostnames = config["hostname"]
        if isinstance(hostnames, str):
            hostnames = [hostnames]
        for h in hostnames:
            _tenants_by_host[h] = config


def get_current_tenant_id() -> str:
    """Resolve the current request's tenant hostname to its tenant id."""
    hostname = _current_tenant.get()
    if not hostname:
        raise RuntimeError("get_current_tenant_id called with no tenant context")
    config = _tenants_by_host.get(hostname)
    if not config:
        raise RuntimeError(f"Unknown tenant for hostname: {hostname}")
    return config["id"]


def sync_tenant_hostnames(tenant_id: str, website_domains: list[str]):
    """Rewrite a tenant's hostname list in the tenants doc as [primary] + website_domains.

    The primary hostname (the first entry in the existing list) is preserved as the
    canonical admin domain and is never removed by sync. Website domains from the
    websites table become aliases on top of it. After writing, the in-memory tenant
    cache is reloaded so new routing takes effect immediately on this instance.

    Other instances will pick up the change on next restart (or via a future
    /admin/reload-tenants endpoint).
    """
    from src.tenants_store import read_tenants, write_tenants
    data = read_tenants()
    if tenant_id not in data:
        raise RuntimeError(f"sync_tenant_hostnames: unknown tenant id {tenant_id}")
    config = data[tenant_id]
    existing = config.get("hostname", [])
    if isinstance(existing, str):
        existing = [existing]
    if not existing:
        raise RuntimeError(f"sync_tenant_hostnames: tenant {tenant_id} has no primary hostname")
    primary = existing[0]
    extras = sorted(set(website_domains) - {primary})
    new_hostnames = [primary] + extras
    config["hostname"] = new_hostnames if len(new_hostnames) > 1 else primary
    write_tenants(data)
    load_tenants()


def _build_connect_kwargs(tenant_config: dict) -> dict:
    """Build asyncpg connection kwargs from tenant config, fetching password from SSM.

    If PGBOUNCER_HOST is set, route through a local pgBouncer (plain TCP, no SSL,
    statement cache disabled for transaction-pooling compatibility).
    """
    bouncer_host = os.getenv("PGBOUNCER_HOST")
    if bouncer_host:
        return {
            "host": bouncer_host,
            "port": int(os.getenv("PGBOUNCER_PORT", "6432")),
            "database": tenant_config["database"],
            "user": tenant_config["username"],
            "password": _get_ssm_parameter(tenant_config["password_ssm"]),
            "ssl": False,
            "statement_cache_size": 0,
            "min_size": 1,
            "max_size": 5,
            "max_inactive_connection_lifetime": 60,
        }
    return {
        "host": tenant_config["host"],
        "port": tenant_config.get("port", 5432),
        "database": tenant_config["database"],
        "user": tenant_config["username"],
        "password": _get_ssm_parameter(tenant_config["password_ssm"]),
        "ssl": "require",
        "min_size": 1,
        "max_size": 5,
        "max_inactive_connection_lifetime": 60,
    }


def set_current_tenant(hostname: str):
    """Set the current tenant for this request context."""
    _current_tenant.set(hostname)


def set_current_request_base_url(base: str):
    """Set the request's full scheme+host URL prefix (e.g. http://localhost:8000)."""
    _current_request_base_url.set(base)


def get_current_request_base_url() -> str:
    """Return the request's full scheme+host URL prefix, or empty string
    if not in a request context (background tasks, schedulers)."""
    return _current_request_base_url.get()


def get_current_tenant() -> str:
    """Get the current tenant hostname."""
    return _current_tenant.get()


async def get_conjure_pool() -> asyncpg.Pool:
    """Return the connection pool for the current tenant."""
    hostname = _current_tenant.get()
    if not hostname:
        # No tenant context (startup, background tasks) — resolve via DEFAULT_TENANT
        hostname = "__default__"
        if hostname not in _pools:
            if not _tenants_by_host:
                load_tenants()
            default_id = os.getenv("DEFAULT_TENANT", "dev")
            tenant_config = _tenants_by_id.get(default_id)
            if not tenant_config:
                raise RuntimeError(
                    f"DEFAULT_TENANT '{default_id}' not found in tenants doc"
                )
            kwargs = _build_connect_kwargs(tenant_config)
            _pools[hostname] = await asyncpg.create_pool(**kwargs)
        return _pools[hostname]

    if hostname not in _pools:
        if not _tenants_by_host:
            load_tenants()
        tenant_config = _tenants_by_host.get(hostname)
        if not tenant_config:
            raise RuntimeError(f"Unknown tenant: {hostname}")
        # Share pools across hostnames belonging to the same tenant
        tenant_id = tenant_config["id"]
        if tenant_id not in _pools:
            kwargs = _build_connect_kwargs(tenant_config)
            _pools[tenant_id] = await asyncpg.create_pool(**kwargs)
        _pools[hostname] = _pools[tenant_id]
    return _pools[hostname]


async def get_tenant_settings() -> dict:
    """Return the resolved tenant_settings row for the current tenant.

    Reads the single-row tenant_settings table from the tenant's own database,
    resolves any SSM-backed secret references to plain values, and caches the
    result per hostname for the life of the process.
    """
    hostname = _current_tenant.get()
    if not hostname:
        raise RuntimeError("get_tenant_settings called with no tenant context")
    if hostname in _tenant_settings_cache:
        return _tenant_settings_cache[hostname]
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT * FROM tenant_settings WHERE id = 1")
    if not row:
        raise RuntimeError(f"No tenant_settings row for tenant '{hostname}'")
    settings = dict(row)
    _tenant_settings_cache[hostname] = settings
    return settings


def get_tenant_secret(settings: dict, ssm_field: str) -> str:
    """Resolve an SSM-backed secret on demand from a tenant_settings dict.

    Pass the name of the *_ssm column (e.g. 'jwt_secret_ssm'). Returns the
    decrypted parameter value. Raises if the column is empty — callers that
    treat the secret as optional should check the column first.
    """
    path = settings.get(ssm_field)
    if not path:
        raise RuntimeError(f"tenant_settings.{ssm_field} is not set")
    return _get_ssm_parameter(path)


async def close_pools():
    """Close all tenant connection pools (deduped — one pool may be aliased under multiple keys)."""
    closed = set()
    for pool in _pools.values():
        if id(pool) in closed:
            continue
        await pool.close()
        closed.add(id(pool))
    _pools.clear()


async def invalidate_tenant_pool_for_hostname(hostname: str) -> bool:
    """Drop the cached pool and SSM-cached password for the tenant served
    by `hostname`. Used by the InvalidPasswordError self-heal path when
    another box rotated this tenant's DB credentials.

    The next call to `get_conjure_pool` will rebuild the pool with the
    new password freshly fetched from SSM. Returns True if anything was
    invalidated, False if the hostname is unknown.
    """
    config = _tenants_by_host.get(hostname)
    if not config:
        return False

    tenant_id = config.get("id", "")
    password_ssm = config.get("password_ssm", "")

    # Clear SSM cache so the rebuilt pool fetches the rotated password
    if password_ssm:
        _ssm_cache.pop(password_ssm, None)

    # Close every cached pool that points at this tenant (the same pool
    # may be aliased under both tenant_id and one or more hostnames).
    pools_to_close = []
    for key in list(_pools.keys()):
        if key == tenant_id or key == hostname or _tenants_by_host.get(key, {}).get("id") == tenant_id:
            pool = _pools.pop(key, None)
            if pool is not None and id(pool) not in [id(p) for _, p in pools_to_close]:
                pools_to_close.append((key, pool))
    for _, pool in pools_to_close:
        try:
            await pool.close()
        except Exception:
            pass

    # Also clear the cached tenant_settings for any hostname pointing here
    hostnames = config.get("hostname", "")
    if isinstance(hostnames, str):
        hostnames = [hostnames]
    for h in hostnames:
        _tenant_settings_cache.pop(h, None)

    return True
