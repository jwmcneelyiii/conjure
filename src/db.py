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

# Pool cache: hostname -> asyncpg.Pool
_pools: dict[str, asyncpg.Pool] = {}

# Loaded tenant config: id -> {hostname, host, port, database, ...}
_tenants_by_id: dict = {}

# Reverse lookup: hostname -> tenant config (built at load time)
_tenants_by_host: dict = {}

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


def load_tenants():
    """Load tenants.json from project root and build hostname lookup."""
    global _tenants_by_id, _tenants_by_host
    tenants_path = Path(__file__).parent.parent / "tenants.json"
    if tenants_path.exists():
        with open(tenants_path) as f:
            _tenants_by_id = json.load(f)
    else:
        _tenants_by_id = {}
    _tenants_by_host = {}
    for tenant_id, config in _tenants_by_id.items():
        config["id"] = tenant_id
        hostnames = config["hostname"]
        if isinstance(hostnames, str):
            hostnames = [hostnames]
        for h in hostnames:
            _tenants_by_host[h] = config


def _build_connect_kwargs(tenant_config: dict) -> dict:
    """Build asyncpg connection kwargs from tenant config, fetching password from SSM."""
    return {
        "host": tenant_config["host"],
        "port": tenant_config.get("port", 5432),
        "database": tenant_config["database"],
        "user": tenant_config["username"],
        "password": _get_ssm_parameter(tenant_config["password_ssm"]),
    }


def set_current_tenant(hostname: str):
    """Set the current tenant for this request context."""
    _current_tenant.set(hostname)


def get_current_tenant() -> str:
    """Get the current tenant hostname."""
    return _current_tenant.get()


async def get_conjure_pool() -> asyncpg.Pool:
    """Return the connection pool for the current tenant."""
    hostname = _current_tenant.get()
    if not hostname:
        # No tenant context (startup, background tasks) — use DATABASE_URL
        hostname = "__default__"
        if hostname not in _pools:
            url = os.getenv("DATABASE_URL", "")
            if not url:
                raise RuntimeError("No tenant context and no DATABASE_URL set")
            _pools[hostname] = await asyncpg.create_pool(url)
        return _pools[hostname]

    if hostname not in _pools:
        if not _tenants_by_host:
            load_tenants()
        tenant_config = _tenants_by_host.get(hostname)
        if not tenant_config:
            raise RuntimeError(f"Unknown tenant: {hostname}")
        kwargs = _build_connect_kwargs(tenant_config)
        _pools[hostname] = await asyncpg.create_pool(**kwargs)
    return _pools[hostname]


async def close_pools():
    """Close all tenant connection pools."""
    for pool in _pools.values():
        await pool.close()
    _pools.clear()
