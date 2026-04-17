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

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from src.admin.router import require_superadmin
from src.db import _get_ssm_parameter, _build_connect_kwargs, load_tenants, _tenants_by_id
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
    username: Optional[str] = None
    password_ssm: Optional[str] = None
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
    host: str = "conjure.db.internal"
    port: int = 5432
    database: str
    username: str = "conjure_app"
    password_ssm: str
    dns_control: str = ""
    status: str = "active"


@router.post("/tenants")
async def create_tenant(body: TenantCreate):
    """Add a new tenant entry to S3 config."""
    data = read_tenants()
    if body.id in data:
        raise HTTPException(status_code=400, detail=f"Tenant '{body.id}' already exists")
    data[body.id] = {
        "display_name": body.display_name,
        "hostname": body.hostname,
        "host": body.host,
        "port": body.port,
        "database": body.database,
        "username": body.username,
        "password_ssm": body.password_ssm,
        "dns_control": body.dns_control,
        "status": body.status,
    }
    write_tenants(data)
    load_tenants()
    return {"status": "ok", "tenant_id": body.id}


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
    """Install a module on a database."""
    from src.scripts.databases import create_module
    try:
        return create_module({"database": database, "module": body.module})
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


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
    """Run pending platform migrations on a database."""
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
        _get_applied_migrations, _run_platform_migrations
    )

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")

    try:
        _run_platform_migrations(host_args, env, database, psql)
        return {"status": "ok"}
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
