import asyncpg
import json
import os
from contextvars import ContextVar
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ── Tenant context ──────────────────────────────────────────────────────────
_current_tenant: ContextVar[str] = ContextVar("tenant", default="_default")
_pools: dict[str, asyncpg.Pool] = {}
_tenants: dict | None = None

# Load tenants.json if it exists
_tenants_path = Path(__file__).resolve().parent.parent / "tenants.json"
if _tenants_path.exists():
    with open(_tenants_path) as f:
        _tenants = json.load(f)


def set_current_tenant(hostname: str):
    _current_tenant.set(hostname)


def get_current_tenant() -> str:
    return _current_tenant.get()


def get_tenants() -> dict | None:
    return _tenants


def reload_tenants():
    """Reload tenants.json from disk (e.g. after provisioning a new tenant)."""
    global _tenants
    if _tenants_path.exists():
        with open(_tenants_path) as f:
            _tenants = json.load(f)
    else:
        _tenants = None


async def get_conjure_pool() -> asyncpg.Pool:
    """Return the asyncpg pool for the current tenant.

    If tenants.json is loaded, uses the contextvar to pick the right pool.
    If tenants.json is absent, falls back to DATABASE_URL (backward compatible).
    """
    tenant = _current_tenant.get()

    if tenant not in _pools:
        if _tenants and tenant in _tenants:
            db_url = _tenants[tenant]["database_url"]
        elif _tenants and tenant == "_default":
            # Startup context (no request yet) — use first tenant or DATABASE_URL
            db_url = os.getenv("DATABASE_URL")
        else:
            # No tenants.json — single-tenant mode
            db_url = os.getenv("DATABASE_URL")
        _pools[tenant] = await asyncpg.create_pool(db_url)

    return _pools[tenant]


async def get_pool_for_tenant(hostname: str) -> asyncpg.Pool:
    """Get a pool for a specific tenant by hostname (for startup loops)."""
    if hostname not in _pools:
        if _tenants and hostname in _tenants:
            db_url = _tenants[hostname]["database_url"]
        else:
            db_url = os.getenv("DATABASE_URL")
        _pools[hostname] = await asyncpg.create_pool(db_url)
    return _pools[hostname]


async def close_pools():
    for pool in _pools.values():
        await pool.close()
    _pools.clear()
