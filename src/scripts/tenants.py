"""
Tenants management script — CRUD operations on tenants.json.
Used as a Conjure script data connection in the EnvisionData admin instance.
"""

import json
from pathlib import Path

TENANTS_PATH = Path(__file__).parent.parent.parent / "tenants.json"


def _read_file() -> dict:
    if TENANTS_PATH.exists():
        with open(TENANTS_PATH) as f:
            return json.load(f)
    return {}


def _write_file(data: dict):
    with open(TENANTS_PATH, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def list_all():
    """Return all tenants as a flat list for the data grid."""
    tenants = _read_file()
    rows = []
    for tenant_id, config in tenants.items():
        hostnames = config.get("hostname", "")
        if isinstance(hostnames, list):
            hostnames = ", ".join(hostnames)
        rows.append({
            "id": tenant_id,
            "hostname": hostnames,
            "host": config.get("host", ""),
            "port": config.get("port", 5432),
            "database": config.get("database", ""),
            "username": config.get("username", ""),
            "password_ssm": config.get("password_ssm", ""),
            "display_name": config.get("display_name", ""),
            "dns_control": config.get("dns_control", "envisiondata"),
        })
    return rows


def create_tenant(data: dict):
    """Create a new tenant entry in tenants.json."""
    tenants = _read_file()
    tenant_id = data.get("id", "").strip().lower()
    if not tenant_id:
        raise ValueError("Tenant ID is required")
    if tenant_id in tenants:
        raise ValueError(f"Tenant '{tenant_id}' already exists")

    hostname = data.get("hostname", "").strip()
    if ", " in hostname:
        hostname = [h.strip() for h in hostname.split(",")]

    tenants[tenant_id] = {
        "hostname": hostname,
        "host": data.get("host", "conjure.db.internal"),
        "port": int(data.get("port", 5432)),
        "database": data.get("database", f"conjure_{tenant_id}"),
        "username": data.get("username", "postgres"),
        "password_ssm": data.get("password_ssm", f"/conjure/db/{tenant_id}/password"),
        "display_name": data.get("display_name", tenant_id),
        "dns_control": data.get("dns_control", "envisiondata"),
    }
    _write_file(tenants)

    # Reload tenant config in the running process
    from src.db import load_tenants
    load_tenants()

    return {"id": tenant_id, **tenants[tenant_id]}


def update_tenant(row_id: str, data: dict):
    """Update an existing tenant entry."""
    tenants = _read_file()
    if row_id not in tenants:
        raise ValueError(f"Tenant '{row_id}' not found")

    hostname = data.get("hostname", "").strip()
    if ", " in hostname:
        hostname = [h.strip() for h in hostname.split(",")]

    existing = tenants[row_id]
    existing["hostname"] = hostname or existing["hostname"]
    existing["host"] = data.get("host") or existing["host"]
    existing["port"] = int(data.get("port") or existing["port"])
    existing["database"] = data.get("database") or existing["database"]
    existing["username"] = data.get("username") or existing["username"]
    existing["password_ssm"] = data.get("password_ssm") or existing["password_ssm"]
    existing["display_name"] = data.get("display_name") or existing["display_name"]
    existing["dns_control"] = data.get("dns_control") or existing["dns_control"]
    _write_file(tenants)

    from src.db import load_tenants
    load_tenants()

    return {"id": row_id, **existing}


def delete_tenant(row_id: str):
    """Remove a tenant from tenants.json."""
    tenants = _read_file()
    if row_id not in tenants:
        raise ValueError(f"Tenant '{row_id}' not found")
    del tenants[row_id]
    _write_file(tenants)

    from src.db import load_tenants
    load_tenants()

    return True
