import json
import base64
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel
from typing import Optional
from src.db import get_conjure_pool
import src.admin.queries as q
import bcrypt
from src.auth import require_user
from src.cloudfront_invalidate import invalidate_paths


async def require_admin(user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    roles = await q.get_roles_for_user(pool, user_id)
    if not any(r["name"] == "Administrator" for r in roles):
        raise HTTPException(status_code=403, detail="Administrator role required")
    return user_id


async def require_superadmin(user_id: str = Depends(require_admin)):
    """Require both Administrator role AND is_superadmin flag on the user."""
    pool = await get_conjure_pool()
    is_sa = await pool.fetchval(
        "SELECT is_superadmin FROM users WHERE id = $1", user_id
    )
    if not is_sa:
        raise HTTPException(status_code=403, detail="Superadmin access required")
    return user_id


from src.admin.introspect import introspect_connection
from src.admin.conn_templates import TEMPLATES
from src.upload_limits import (
    get_upload_limits, get_current_storage_bytes,
    enforce_bytes, enforce_storage_quota,
)

SYSTEM_ROLES = [
    {"name": "Administrator", "description": "Full system access"},
    {"name": "Public", "description": "Unauthenticated public visitors"},
    {"name": "All Users", "description": "All authenticated internal users"},
]

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.post("/ensure-system-roles")
async def ensure_system_roles():
    """Create any missing system roles. Idempotent — safe to call on every admin load."""
    pool = await get_conjure_pool()
    created = []
    for sr in SYSTEM_ROLES:
        existing = await pool.fetchrow("SELECT id, is_system FROM roles WHERE name = $1", sr["name"])
        if not existing:
            await pool.fetchrow(
                "INSERT INTO roles (name, description, is_system) VALUES ($1, $2, true) RETURNING id",
                sr["name"], sr["description"]
            )
            created.append(sr["name"])
        elif not existing["is_system"]:
            await pool.execute(
                "UPDATE roles SET is_system = true WHERE id = $1", existing["id"]
            )
    return {"created": created}


@router.get("/connection-templates")
async def get_connection_templates():
    return TEMPLATES


@router.get("/tenant-db-info")
async def get_tenant_db_info():
    """Host + database of the current tenant's DB. Used by the connections UI
    to live-detect when a connection points at the tenant pool."""
    from src.db import _current_tenant, _tenants_by_host
    hostname = _current_tenant.get()
    tenant_config = _tenants_by_host.get(hostname or "", {})
    return {
        "host": tenant_config.get("host"),
        "database": tenant_config.get("database"),
    }


# ── Request Models ───────────────────────────────────────────────────────────

class CreateRoleRequest(BaseModel):
    name: str
    description: Optional[str] = None
    can_build: bool = False
    can_publish_to: list[str] = []


class UpdateRoleRequest(BaseModel):
    name: str
    description: Optional[str] = None
    can_build: bool = False
    can_publish_to: list[str] = []


class CreateUserRequest(BaseModel):
    username: str
    password: str
    email: Optional[str] = None


class UpdateUserRequest(BaseModel):
    email: Optional[str] = None
    password: Optional[str] = None


class AssignRoleRequest(BaseModel):
    user_id: str
    role_id: str


class CreateConnectionRequest(BaseModel):
    name: str
    conn_type: str
    config: dict


class UpdateConnectionRequest(BaseModel):
    name: str
    conn_type: str
    config: dict


class UpdateCatalogRequest(BaseModel):
    catalog: dict


class UpsertBrandingRequest(BaseModel):
    app_name: Optional[str] = None
    logo_url: Optional[str] = None
    icon_url: Optional[str] = None
    color_primary: Optional[str] = None
    color_secondary: Optional[str] = None
    color_neutral: Optional[str] = None
    color_mood: Optional[str] = None
    color_background: Optional[str] = None
    color_surface: Optional[str] = None
    color_text: Optional[str] = None
    color_text_secondary: Optional[str] = None
    font_heading: Optional[str] = None
    font_body: Optional[str] = None
    border_radius: Optional[str] = "medium"
    density: Optional[str] = "normal"
    shadow_style: Optional[str] = "subtle"
    scraped_from: Optional[str] = None
    derived_palette: Optional[str] = None
    # Tenant-wide default style preset (catalog name in
    # static/style_presets.js). None = plain pages unless a page opts in.
    default_style_preset: Optional[str] = None


# ── Roles ────────────────────────────────────────────────────────────────────

@router.get("/roles")
async def get_roles():
    pool = await get_conjure_pool()
    roles = await q.get_roles(pool)
    return [dict(r) for r in roles]


@router.post("/roles")
async def create_role(body: CreateRoleRequest):
    pool = await get_conjure_pool()
    role = await q.create_role(pool, body.name, body.description,
                               body.can_build, json.dumps(body.can_publish_to))
    return dict(role)


@router.put("/roles/{role_id}")
async def update_role(role_id: str, body: UpdateRoleRequest):
    pool = await get_conjure_pool()
    role = await q.update_role(pool, role_id, body.name, body.description,
                               body.can_build, json.dumps(body.can_publish_to))
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    return dict(role)


@router.delete("/roles/{role_id}")
async def delete_role(role_id: str):
    pool = await get_conjure_pool()
    deleted = await q.delete_role(pool, role_id)
    if not deleted:
        raise HTTPException(status_code=400, detail="Role not found or is a system role")
    return {"deleted": str(deleted)}


# ── Users & Roles ────────────────────────────────────────────────────────────

@router.get("/users")
async def get_users():
    pool = await get_conjure_pool()
    users = await q.get_users(pool)
    return [dict(u) for u in users]


@router.post("/users")
async def create_user(body: CreateUserRequest):
    pool = await get_conjure_pool()
    hashed = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()
    user = await q.create_user(pool, body.username, hashed, body.email)
    # Auto-assign Public and All Users roles
    await pool.execute(
        """
        INSERT INTO user_roles (user_id, role_id)
        SELECT $1, id FROM roles WHERE name IN ('Public', 'All Users')
        ON CONFLICT (user_id, role_id) DO NOTHING
        """,
        user["id"],
    )
    out = dict(user)
    out.pop("password", None)
    return out


@router.put("/users/{user_id}")
async def update_user(user_id: str, body: UpdateUserRequest):
    pool = await get_conjure_pool()
    hashed = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode() if body.password else None
    user = await q.update_user(pool, user_id, body.email, hashed)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    out = dict(user)
    out.pop("password", None)
    return out


@router.delete("/users/{user_id}")
async def delete_user(user_id: str):
    pool = await get_conjure_pool()
    deleted = await q.delete_user(pool, user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="User not found")
    return {"deleted": str(deleted)}


@router.get("/users/{user_id}/roles")
async def get_user_roles(user_id: str):
    pool = await get_conjure_pool()
    roles = await q.get_roles_for_user(pool, user_id)
    return [dict(r) for r in roles]


@router.post("/users/{user_id}/roles")
async def assign_role(user_id: str, body: AssignRoleRequest):
    pool = await get_conjure_pool()
    result = await q.assign_role(pool, body.user_id, body.role_id)
    if not result:
        return {"status": "already_assigned"}
    return {"status": "assigned"}


@router.delete("/users/{user_id}/roles/{role_id}")
async def remove_role(user_id: str, role_id: str):
    pool = await get_conjure_pool()
    removed = await q.remove_role(pool, user_id, role_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Role assignment not found")
    return {"status": "removed"}


# ── Annotation Field Creation ─────────────────────────────────────────────────

class CreateAnnotationFieldRequest(BaseModel):
    connection_id: str
    schema: str
    table: str
    name: str
    data_type: str
    description: Optional[str] = ""


@router.post("/annotation-fields")
async def create_annotation_field(body: CreateAnnotationFieldRequest):
    """Add an annotation field to a connection's catalog. Idempotent — skips if field already exists."""
    pool = await get_conjure_pool()
    conn = await q.get_connection_by_id(pool, body.connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")

    catalog = conn["catalog"]
    if isinstance(catalog, str):
        catalog = json.loads(catalog)

    for s in catalog.get("schemas", []):
        if s["name"] != body.schema:
            continue
        for t in s.get("tables", []):
            if t["name"] != body.table:
                continue
            # Check if field already exists
            existing = [f["name"] for f in t.get("fields", [])]
            if body.name in existing:
                return {"status": "already_exists"}
            t.setdefault("fields", []).append({
                "name": body.name,
                "data_type": body.data_type,
                "description": body.description or "",
                "visibility": {},
                "source": "annotation",
            })
            # Auto-set row_key if not set
            if not t.get("row_key"):
                existing_names = [f["name"] for f in t.get("fields", [])]
                for candidate in ["id", "Id", "ID", "modelId", "arn"]:
                    if candidate in existing_names:
                        t["row_key"] = candidate
                        break
            await q.update_catalog(pool, body.connection_id, json.dumps(catalog))
            return {"status": "created", "field": body.name}

    raise HTTPException(status_code=404, detail=f"Table {body.schema}.{body.table} not found in catalog")


# ── Connections ──────────────────────────────────────────────────────────────

@router.get("/connections")
async def get_connections():
    from src.db import mask_connection_secrets
    pool = await get_conjure_pool()
    conns = await q.get_connections(pool)
    result = []
    for c in conns:
        d = dict(c)
        cfg = d.get("config") or {}
        if isinstance(cfg, str):
            cfg = json.loads(cfg)
        d["config"] = mask_connection_secrets(d["conn_type"], cfg)
        result.append(d)
    return result


@router.get("/connections/{connection_id}")
async def get_connection(connection_id: str):
    from src.db import mask_connection_secrets
    pool = await get_conjure_pool()
    conn = await q.get_connection_by_id(pool, connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    d = dict(conn)
    cfg = d.get("config") or {}
    if isinstance(cfg, str):
        cfg = json.loads(cfg)
    d["config"] = mask_connection_secrets(d["conn_type"], cfg)
    return d


@router.post("/connections")
async def create_connection(body: CreateConnectionRequest):
    from src.db import store_connection_secrets, auto_system_connection
    pool = await get_conjure_pool()
    body.config = auto_system_connection(body.conn_type, body.config)
    # First create the row to get the ID
    conn = await q.create_connection(pool, body.name, body.conn_type, json.dumps(body.config))
    # Now store secrets in SSM and update config with SSM paths
    sanitized = store_connection_secrets(str(conn["id"]), body.conn_type, body.config)
    conn = await q.update_connection(pool, str(conn["id"]), body.name, body.conn_type, json.dumps(sanitized))
    return dict(conn)


@router.put("/connections/{connection_id}")
async def update_connection(connection_id: str, body: UpdateConnectionRequest):
    from src.db import store_connection_secrets, auto_system_connection, _delete_ssm_parameter
    pool = await get_conjure_pool()
    # If the user didn't change a secret field, it'll come back as "••••••••" — preserve existing SSM path
    existing = await q.get_connection_by_id(pool, connection_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Connection not found")
    old_cfg = existing["config"] or {}
    if isinstance(old_cfg, str):
        old_cfg = json.loads(old_cfg)
    # Restore SSM paths for masked fields the user didn't change
    from src.db import get_secret_keys
    for key in get_secret_keys(body.conn_type):
        if body.config.get(key) == "••••••••":
            # User didn't change it — carry over the existing SSM path
            body.config.pop(key)
            ssm_key = f"{key}_ssm"
            if ssm_key in old_cfg:
                body.config[ssm_key] = old_cfg[ssm_key]
    body.config = auto_system_connection(body.conn_type, body.config)
    # Flipped to tenant-pool — orphan SSM entries from the prior credentialed config.
    if body.config.get("_system"):
        for key in get_secret_keys(body.conn_type):
            old_ssm = old_cfg.get(f"{key}_ssm")
            if old_ssm:
                _delete_ssm_parameter(old_ssm)
    sanitized = store_connection_secrets(connection_id, body.conn_type, body.config)
    conn = await q.update_connection(pool, connection_id, body.name, body.conn_type, json.dumps(sanitized))
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    if body.conn_type == "postgres":
        from src.data.handlers.postgres import invalidate_pool
        invalidate_pool(connection_id)
    return dict(conn)


@router.put("/connections/{connection_id}/catalog")
async def update_catalog(connection_id: str, body: UpdateCatalogRequest):
    pool = await get_conjure_pool()
    conn = await q.update_catalog(pool, connection_id, json.dumps(body.catalog))
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    return dict(conn)


@router.post("/connections/{connection_id}/test")
async def test_connection(connection_id: str):
    """Test whether the connection credentials are valid without introspecting."""
    pool = await get_conjure_pool()
    conn = await q.get_connection_by_id(pool, connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    from src.db import resolve_connection_secrets
    config = conn["config"]
    if isinstance(config, str):
        config = json.loads(config)
    # `is_builtin` is the DB-row flag (set only on platform-shipped built-ins
    # like Uploads); `config._system` is the per-config flag set by the
    # "Use System Credentials" UI toggle and `auto_system_connection`. Either
    # means the connection rides the tenant pool and has no own host/credentials
    # to test against.
    if conn["is_builtin"] or config.get("_system"):
        return {"ok": True, "message": "System connection is healthy"}
    config = resolve_connection_secrets(conn["conn_type"], config)
    conn_type = conn["conn_type"]
    if conn_type == "postgres":
        import asyncpg
        try:
            test_conn = await asyncpg.connect(
                host=config["host"],
                port=config.get("port", 5432),
                database=config["database"],
                user=config["username"],
                password=config["password"],
                ssl="require",
                timeout=10,
            )
            version = await test_conn.fetchval("SELECT version()")
            await test_conn.close()
            return {"ok": True, "message": f"Connected successfully"}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))
    elif conn_type == "odata":
        import httpx, base64
        service_url = config["service_url"].rstrip("/")
        headers = {"Accept": "application/json"}
        if config.get("bearer_token"):
            headers["Authorization"] = f"Bearer {config['bearer_token']}"
        elif config.get("username"):
            raw = f"{config['username']}:{config.get('password', '')}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        verify_ssl = str(config.get("verify_ssl", "true")).lower() != "false"
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=verify_ssl,
                                         follow_redirects=True) as client:
                # The service document at the root is the cheapest authenticated GET.
                resp = await client.get(service_url, headers=headers)
            if resp.status_code in (401, 403):
                raise HTTPException(status_code=400,
                                    detail=f"Authentication failed ({resp.status_code}). "
                                           "Check credentials and the OData extended privilege.")
            resp.raise_for_status()
            return {"ok": True, "message": "Connected successfully"}
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))
    else:
        return {"ok": True, "message": "Connection saved (live test not available for this type)"}


@router.post("/connections/{connection_id}/introspect")
async def introspect(connection_id: str):
    """Connect to the target database, read its schema, and save as the catalog."""
    pool = await get_conjure_pool()
    conn = await q.get_connection_by_id(pool, connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    from src.db import resolve_connection_secrets
    config = conn["config"]
    if isinstance(config, str):
        config = json.loads(config)
    if conn["is_builtin"]:
        config["_system"] = True
    else:
        config = resolve_connection_secrets(conn["conn_type"], config)
    try:
        new_catalog = await introspect_connection(conn["conn_type"], config)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        import logging, traceback
        logging.error(f"Introspect failed for {connection_id}: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=502, detail=f"Failed to connect: {e}")

    # Merge: preserve existing permissions and visibility from the old catalog
    old_catalog = conn["catalog"] if conn["catalog"] else {}
    if isinstance(old_catalog, str):
        old_catalog = json.loads(old_catalog)

    # Build lookup of old tables: (schema_name, table_name) -> table dict
    old_tables = {}
    for s in old_catalog.get("schemas", []):
        for t in s.get("tables", []):
            old_tables[(s["name"], t["name"])] = t

    # For built-in connections (Uploads), auto-grant new tables to all roles
    full_crud = None
    if conn["is_builtin"]:
        all_roles = await pool.fetch("SELECT name FROM roles")
        all_role_names = [r["name"] for r in all_roles]
        full_crud = {rn: {"read": True, "create": True, "update": True, "delete": True} for rn in all_role_names}

    def _default_perms() -> dict:
        # Fresh dict per table so later per-table permission edits don't alias.
        # Built-in/system connections grant every role; regular connections
        # grant just the Administrator role full CRUD, so a freshly introspected
        # connection is immediately usable/testable. Other roles stay unset
        # until explicitly granted in the catalog editor.
        if full_crud:
            return dict(full_crud)
        return {"Administrator": {"read": True, "create": True, "update": True, "delete": True}}

    for s in new_catalog.get("schemas", []):
        for t in s.get("tables", []):
            old_t = old_tables.get((s["name"], t["name"]))
            if old_t:
                # Preserve permissions, description, and row_key. If the table
                # was never granted (empty permissions), heal it with the
                # default grant so re-introspect makes it usable too.
                if old_t.get("permissions"):
                    t["permissions"] = old_t["permissions"]
                else:
                    t["permissions"] = _default_perms()
                if old_t.get("description"):
                    t["description"] = old_t["description"]
                if old_t.get("row_key"):
                    t["row_key"] = old_t["row_key"]
                # Preserve field-level visibility
                old_fields = {f["name"]: f for f in old_t.get("fields", [])}
                for f in t.get("fields", []):
                    old_f = old_fields.get(f["name"])
                    if old_f and old_f.get("visibility"):
                        f["visibility"] = old_f["visibility"]
            elif full_crud:
                # New table on system connection — auto-grant full CRUD to all roles
                t["permissions"] = full_crud
                t["row_key"] = "id"
            else:
                t["permissions"] = _default_perms()

    # Preserve user edits on joins (label rename, enabled toggle). Match by
    # the immutable shape of the relationship: side tables + ordered column
    # tuples + cardinality. Re-introspect could re-derive a different default
    # label or re-discover via FK after a pattern match was added; we always
    # trust the user's stored edits. Manual joins (discovery='manual') aren't
    # in the re-introspected output — they're carried over verbatim as long
    # as both their endpoint tables still exist in the new catalog.
    def _join_key(j: dict) -> tuple:
        left_cols = tuple(j.get("left_columns")  or ([j["left_column"]]  if j.get("left_column")  else []))
        right_cols = tuple(j.get("right_columns") or ([j["right_column"]] if j.get("right_column") else []))
        return (
            j.get("left_schema"),  j.get("left_table"),  left_cols,
            j.get("right_schema"), j.get("right_table"), right_cols,
            j.get("cardinality", "to_one"),
        )

    old_joins = old_catalog.get("joins", []) if isinstance(old_catalog, dict) else []
    old_join_index = {_join_key(j): j for j in old_joins}
    new_join_keys: set[tuple] = set()
    for j in new_catalog.get("joins", []):
        key = _join_key(j)
        new_join_keys.add(key)
        old_j = old_join_index.get(key)
        if old_j:
            if "label" in old_j:
                j["label"] = old_j["label"]
            if "enabled" in old_j:
                j["enabled"] = old_j["enabled"]

    # Carry forward manual joins. They aren't re-discovered, but they're
    # first-class entries and must survive a re-introspect as long as the
    # tables they reference still exist.
    new_tables_qualified = {
        (s["name"], t["name"])
        for s in new_catalog.get("schemas", [])
        for t in s.get("tables", [])
    }
    for old_j in old_joins:
        if old_j.get("discovery") != "manual":
            continue
        if _join_key(old_j) in new_join_keys:
            continue
        left_exists  = (old_j.get("left_schema"),  old_j.get("left_table"))  in new_tables_qualified
        right_exists = (old_j.get("right_schema"), old_j.get("right_table")) in new_tables_qualified
        if left_exists and right_exists:
            new_catalog.setdefault("joins", []).append(old_j)

    # Preserve user-edited permissions and descriptions on MCP catalog items
    # across re-introspection. Items removed from the upstream server are
    # dropped; items still present keep their user edits.
    _MCP_KEYS = (
        ("tools", "name"),
        ("resources", "uri"),
        ("resource_templates", "uri_template"),
        ("prompts", "name"),
    )
    for collection_key, id_key in _MCP_KEYS:
        old_items = {it.get(id_key): it for it in old_catalog.get(collection_key, []) if it.get(id_key)}
        for new_item in new_catalog.get(collection_key, []):
            old_item = old_items.get(new_item.get(id_key))
            if not old_item:
                continue
            if old_item.get("permissions"):
                new_item["permissions"] = old_item["permissions"]
            if old_item.get("description"):
                new_item["description"] = old_item["description"]

    updated = await q.update_catalog(pool, connection_id, json.dumps(new_catalog))
    return dict(updated)


@router.delete("/connections/{connection_id}")
async def delete_connection(connection_id: str):
    pool = await get_conjure_pool()
    is_builtin = await pool.fetchval("SELECT is_builtin FROM connections WHERE id = $1", connection_id)
    if is_builtin:
        raise HTTPException(status_code=400, detail="Built-in connections cannot be deleted.")
    deleted = await q.delete_connection(pool, connection_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Connection not found")
    return {"deleted": str(deleted)}


@router.get("/page-errors")
async def list_page_errors():
    pool = await get_conjure_pool()
    rows = await pool.fetch("""
        SELECT pe.*, p.title AS page_title, p.nav_path, u.username
        FROM page_errors pe
        LEFT JOIN pages p ON pe.page_id = p.id
        LEFT JOIN users u ON pe.user_id = u.id
        ORDER BY pe.created_at DESC
        LIMIT 200
    """)
    return [dict(r) for r in rows]


@router.put("/page-errors/{error_id}/resolve")
async def resolve_page_error(error_id: str):
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "UPDATE page_errors SET resolved = true WHERE id = $1 RETURNING *",
        error_id
    )
    if not row:
        raise HTTPException(status_code=404, detail="Error not found")
    return dict(row)


@router.get("/all-pages")
async def get_all_pages():
    """List all pages (id, title, nav_path, target_type) for admin pickers."""
    pool = await get_conjure_pool()
    rows = await pool.fetch("SELECT id, title, nav_path, target_type, target_role_id, purpose FROM pages ORDER BY title")
    return [dict(r) for r in rows]


@router.get("/page-errors/count")
async def page_error_count():
    pool = await get_conjure_pool()
    count = await pool.fetchval("SELECT COUNT(*) FROM page_errors WHERE resolved = false")
    return {"count": count}


# ── Branding ─────────────────────────────────────────────────────────────────

@router.get("/branding")
async def get_branding():
    pool = await get_conjure_pool()
    row = await q.get_branding(pool)
    return dict(row) if row else {}


@router.put("/branding")
async def upsert_branding(body: UpsertBrandingRequest):
    pool = await get_conjure_pool()
    row = await q.upsert_branding(pool, body.model_dump())
    await invalidate_paths(["/branding*"])
    return dict(row)


@router.delete("/branding/{branding_id}")
async def delete_branding(branding_id: str):
    pool = await get_conjure_pool()
    deleted = await q.delete_branding(pool, branding_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Branding not found")
    await invalidate_paths(["/branding*"])
    return {"deleted": str(deleted)}


@router.post("/branding/upload/{field}")
async def upload_branding_image(field: str, file: UploadFile = File(...)):
    """Upload a logo or icon image, store as base64 data URL in the branding row."""
    from src import media_validate
    if field not in ("logo_url", "icon_url"):
        raise HTTPException(status_code=400, detail="Field must be logo_url or icon_url")
    raw = await file.read()
    if len(raw) > 500_000:
        raise HTTPException(status_code=400, detail="File too large (max 500KB)")
    content, mime, _name = media_validate.validate_and_sanitize(
        raw, file.content_type, file.filename or field
    )
    data_url = f"data:{mime};base64,{base64.b64encode(content).decode()}"
    pool = await get_conjure_pool()
    existing = await q.get_branding(pool)
    if existing:
        await pool.execute(
            f"UPDATE branding SET {field} = $1, updated_at = now() WHERE id = $2",
            data_url, existing["id"]
        )
    else:
        await pool.execute(
            f"INSERT INTO branding ({field}) VALUES ($1)",
            data_url
        )
    await invalidate_paths(["/branding*"])
    return {"url": data_url}


# ── Settings ───────────────────────────────────────────────────────────────

class UpdateSettingsRequest(BaseModel):
    settings: dict[str, str]


@router.get("/settings")
async def get_settings():
    pool = await get_conjure_pool()
    return await q.get_all_settings(pool)


@router.put("/settings")
async def update_settings(body: UpdateSettingsRequest):
    pool = await get_conjure_pool()
    for key, value in body.settings.items():
        await q.upsert_setting(pool, key, value)
    return await q.get_all_settings(pool)


# ── SSO settings (per-tenant SAML config) ──────────────────────────────────

class UpdateSSOSettingsRequest(BaseModel):
    saml_sp_entity_id: Optional[str] = None
    saml_idp_entity_id: Optional[str] = None
    saml_idp_sso_url: Optional[str] = None
    saml_idp_cert: Optional[str] = None


@router.get("/sso-settings")
async def get_sso_settings():
    """Return the per-tenant SAML config and the read-only ACS URL for the IdP."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT saml_sp_entity_id, saml_idp_entity_id, saml_idp_sso_url, saml_idp_cert
           FROM tenant_settings WHERE id = 1"""
    )
    return dict(row) if row else {
        "saml_sp_entity_id": None,
        "saml_idp_entity_id": None,
        "saml_idp_sso_url": None,
        "saml_idp_cert": None,
    }


@router.put("/sso-settings")
async def update_sso_settings(body: UpdateSSOSettingsRequest):
    pool = await get_conjure_pool()
    # Strip BEGIN/END markers and whitespace from cert if present — common admin mistake
    cert = body.saml_idp_cert
    if cert:
        cert = cert.strip()
        if "BEGIN CERTIFICATE" in cert:
            lines = [l.strip() for l in cert.splitlines() if l.strip() and "CERTIFICATE" not in l]
            cert = "".join(lines)
    await pool.execute(
        """UPDATE tenant_settings
           SET saml_sp_entity_id  = $1,
               saml_idp_entity_id = $2,
               saml_idp_sso_url   = $3,
               saml_idp_cert      = $4
           WHERE id = 1""",
        body.saml_sp_entity_id or None,
        body.saml_idp_entity_id or None,
        body.saml_idp_sso_url or None,
        cert or None,
    )
    # Bust the in-process cache so the next /sso/login picks up the new values
    from src.db import _tenant_settings_cache
    _tenant_settings_cache.clear()
    row = await pool.fetchrow(
        """SELECT saml_sp_entity_id, saml_idp_entity_id, saml_idp_sso_url, saml_idp_cert
           FROM tenant_settings WHERE id = 1"""
    )
    return dict(row)


# ── Store settings (Stripe keys, store email, schema activation) ─────────

class UpdateStoreSettingsRequest(BaseModel):
    stripe_publishable_key: Optional[str] = None
    stripe_secret_key: Optional[str] = None
    stripe_webhook_secret: Optional[str] = None
    store_from_email: Optional[str] = None


@router.get("/store-settings")
async def get_store_settings():
    """Return store/Stripe config for the settings UI. Secrets are masked."""
    pool = await get_conjure_pool()

    # Check if the store schema exists (use pg_namespace — information_schema filters by USAGE privilege)
    activated = await pool.fetchval(
        "SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname = 'module_cj_store')"
    )

    if not activated:
        return {"stripe_publishable_key": "", "stripe_secret_key": "",
                "stripe_webhook_secret": "", "store_from_email": "", "store_activated": False}

    row = await pool.fetchrow(
        """SELECT stripe_publishable_key, stripe_secret_key_ssm,
                  stripe_webhook_secret_ssm, store_from_email
           FROM module_cj_store.store_settings WHERE id = 1"""
    )
    if not row:
        return {"stripe_publishable_key": "", "stripe_secret_key": "",
                "stripe_webhook_secret": "", "store_from_email": "", "store_activated": True}

    return {
        "stripe_publishable_key": row["stripe_publishable_key"] or "",
        "stripe_secret_key": "••••••••" if row["stripe_secret_key_ssm"] else "",
        "stripe_webhook_secret": "••••••••" if row["stripe_webhook_secret_ssm"] else "",
        "store_from_email": row["store_from_email"] or "",
        "store_activated": True,
    }


@router.put("/store-settings")
async def update_store_settings(body: UpdateStoreSettingsRequest):
    """Save store/Stripe settings. Secrets go to SSM, keys to store_settings."""
    from src.db import _put_ssm_parameter, get_current_tenant_id
    pool = await get_conjure_pool()
    tenant_id = get_current_tenant_id()

    # Ensure the store is activated
    activated = await pool.fetchval(
        "SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname = 'module_cj_store')"
    )
    if not activated:
        raise HTTPException(status_code=400, detail="Store is not activated. Activate it first.")

    updates = []
    params = []
    idx = 1

    # Publishable key — stored directly (it's public)
    if body.stripe_publishable_key is not None:
        updates.append(f"stripe_publishable_key = ${idx}")
        params.append(body.stripe_publishable_key or None)
        idx += 1

    # Secret key — store in SSM
    if body.stripe_secret_key and body.stripe_secret_key != "••••••••":
        ssm_path = f"/conjure/stripe/{tenant_id}/secret_key"
        _put_ssm_parameter(ssm_path, body.stripe_secret_key)
        updates.append(f"stripe_secret_key_ssm = ${idx}")
        params.append(ssm_path)
        idx += 1

    # Webhook secret — store in SSM
    if body.stripe_webhook_secret and body.stripe_webhook_secret != "••••••••":
        ssm_path = f"/conjure/stripe/{tenant_id}/webhook_secret"
        _put_ssm_parameter(ssm_path, body.stripe_webhook_secret)
        updates.append(f"stripe_webhook_secret_ssm = ${idx}")
        params.append(ssm_path)
        idx += 1

    # From email — stored directly
    if body.store_from_email is not None:
        updates.append(f"store_from_email = ${idx}")
        params.append(body.store_from_email or None)
        idx += 1

    if updates:
        await pool.execute(
            f"UPDATE module_cj_store.store_settings SET {', '.join(updates)} WHERE id = 1",
            *params,
        )

    return await get_store_settings()


class ActivateStoreRequest(BaseModel):
    stripe_publishable_key: Optional[str] = None
    stripe_secret_key: Optional[str] = None
    stripe_webhook_secret: Optional[str] = None
    store_from_email: Optional[str] = None


@router.post("/store-activate")
async def activate_store(body: ActivateStoreRequest):
    """Create the module_cj_store schema, tables, and initial settings row."""
    from pathlib import Path
    from src.db import _put_ssm_parameter, get_current_tenant_id
    pool = await get_conjure_pool()
    tenant_id = get_current_tenant_id()

    # Check if already activated
    exists = await pool.fetchval(
        "SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname = 'module_cj_store')"
    )
    if exists:
        return {"status": "already_active"}

    # Run the store migrations in order
    migrations_dir = Path(__file__).parent.parent.parent / "migrations" / "cj_store"
    for sql_file in sorted(migrations_dir.glob("*.sql")):
        sql = sql_file.read_text()
        await pool.execute(sql)

    # Store secrets in SSM and build the settings row
    secret_key_ssm = None
    if body.stripe_secret_key:
        ssm_path = f"/conjure/stripe/{tenant_id}/secret_key"
        _put_ssm_parameter(ssm_path, body.stripe_secret_key)
        secret_key_ssm = ssm_path

    webhook_secret_ssm = None
    if body.stripe_webhook_secret:
        ssm_path = f"/conjure/stripe/{tenant_id}/webhook_secret"
        _put_ssm_parameter(ssm_path, body.stripe_webhook_secret)
        webhook_secret_ssm = ssm_path

    # Insert the initial settings row
    await pool.execute(
        """
        INSERT INTO module_cj_store.store_settings
            (stripe_publishable_key, stripe_secret_key_ssm, stripe_webhook_secret_ssm, store_from_email)
        VALUES ($1, $2, $3, $4)
        """,
        body.stripe_publishable_key or None,
        secret_key_ssm,
        webhook_secret_ssm,
        body.store_from_email or None,
    )

    return {"status": "activated"}


class ScrapeRequest(BaseModel):
    url: str


@router.post("/branding/scrape")
async def scrape_branding_from_url(body: ScrapeRequest, user_id: str = Depends(require_admin)):
    """Fetch a website and use Claude to extract its branding/design system."""
    from src.admin.scrape import scrape_branding
    pool = await get_conjure_pool()
    try:
        result = await scrape_branding(body.url, pool=pool, user_id=user_id)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Websites ──────────────────────────────────────────────────────────────────

class CreateWebsiteRequest(BaseModel):
    domain: str
    name: str
    branding_id: Optional[str] = None
    default_embeds: list[dict] = []


class UpdateWebsiteRequest(BaseModel):
    domain: Optional[str] = None
    name: Optional[str] = None
    nav_tree: Optional[list] = None
    default_embeds: Optional[list] = None
    branding_id: Optional[str] = None


async def _resync_tenant_hostnames(pool):
    """Sync current tenant's hostname list in tenants.json from the websites table."""
    from src.db import sync_tenant_hostnames, get_current_tenant_id
    rows = await pool.fetch("SELECT domain FROM websites")
    sync_tenant_hostnames(get_current_tenant_id(), [r["domain"] for r in rows])


@router.get("/websites")
async def get_websites():
    pool = await get_conjure_pool()
    rows = await pool.fetch("SELECT * FROM websites ORDER BY name")
    return [dict(r) for r in rows]


@router.post("/websites")
async def create_website(body: CreateWebsiteRequest):
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "INSERT INTO websites (domain, name, branding_id, default_embeds) VALUES ($1, $2, $3, $4::jsonb) RETURNING *",
        body.domain, body.name, body.branding_id, json.dumps(body.default_embeds)
    )
    await _resync_tenant_hostnames(pool)
    return dict(row)


@router.put("/websites/{website_id}")
async def update_website(website_id: str, body: UpdateWebsiteRequest):
    pool = await get_conjure_pool()
    existing = await pool.fetchrow("SELECT * FROM websites WHERE id = $1", website_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Website not found")
    row = await pool.fetchrow(
        """UPDATE websites SET
            domain = COALESCE($1, domain),
            name = COALESCE($2, name),
            nav_tree = COALESCE($3::jsonb, nav_tree),
            default_embeds = COALESCE($4::jsonb, default_embeds),
            branding_id = COALESCE($5, branding_id),
            updated_at = now()
        WHERE id = $6 RETURNING *""",
        body.domain, body.name,
        json.dumps(body.nav_tree) if body.nav_tree is not None else None,
        json.dumps(body.default_embeds) if body.default_embeds is not None else None,
        body.branding_id, website_id
    )
    if body.domain is not None and body.domain != existing["domain"]:
        await _resync_tenant_hostnames(pool)
    return dict(row)


@router.delete("/websites/{website_id}")
async def delete_website(website_id: str):
    pool = await get_conjure_pool()
    deleted = await pool.fetchval("DELETE FROM websites WHERE id = $1 RETURNING id", website_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Website not found")
    await _resync_tenant_hostnames(pool)
    return {"deleted": str(deleted)}


# ── Portals ───────────────────────────────────────────────────────────────────
# A portal is a name + a front-door login page + the pages that reference it
# (pages.portal_id). It deliberately carries NO role — member pages keep their
# own target_role_id; the serving gate in /conjure/public-page enforces it.

class CreatePortalRequest(BaseModel):
    name: str


class UpdatePortalRequest(BaseModel):
    name: Optional[str] = None
    # Tri-state: None = leave unchanged, '' = clear, uuid = set (validated).
    login_page_id: Optional[str] = None
    # Where sign-in lands when there's no ?next= return path. Tri-state as
    # above; '' / NULL means the site home. Usually a member page of this
    # portal — gated is fine (the visitor just signed in).
    home_page_id: Optional[str] = None
    # Inactivity timeout in minutes (patient-portal style). None = leave
    # unchanged, 0 = no timeout, else minutes; enforced by public.html's
    # idle timer on this portal's pages.
    idle_minutes: Optional[int] = None


def _slugify(name: str) -> str:
    """Lowercase, non-alphanumeric → '-', collapse/trim '-'."""
    import re
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')
    return s or 'portal'


# Portal row enriched with page_count and front-door info. LEFT JOIN — the
# front door may have been deleted; title/path come back NULL then.
_PORTAL_SELECT = """
    SELECT po.*,
           (SELECT COUNT(*) FROM pages p WHERE p.portal_id = po.id) AS page_count,
           lp.title AS login_page_title,
           lp.public_path AS login_page_path,
           hp.title AS home_page_title,
           hp.public_path AS home_page_path
    FROM portals po
    LEFT JOIN pages lp ON lp.id = po.login_page_id
    LEFT JOIN pages hp ON hp.id = po.home_page_id
"""


@router.get("/portals")
async def get_portals():
    import asyncpg
    pool = await get_conjure_pool()
    try:
        rows = await pool.fetch(_PORTAL_SELECT + " ORDER BY po.name")
    except asyncpg.exceptions.UndefinedTableError:
        return []  # migration 040 not applied yet (same guard as /conjure/portals)
    return [dict(r) for r in rows]


@router.post("/portals")
async def create_portal(body: CreatePortalRequest, user_id: str = Depends(require_admin)):
    """Create a portal AND its front-door login page in one go. The front door
    is an ordinary web page (portal_id NULL — it must stay publicly viewable)
    owned by the calling admin, holding a single built-in Login component. Its
    code is emitted with the same deterministic machinery design-canvas builds
    use, and it opens in design mode so the admin can restyle it."""
    from uuid import uuid4
    from src.conjure.wireframe import WireframeDoc, Section, LoginComponent, GridLayout
    from src.conjure import wireframe_render
    from src.conjure.queries import _unique_nav_path

    name = (body.name or '').strip()
    if not name:
        raise HTTPException(status_code=400, detail="Portal name is required")

    pool = await get_conjure_pool()
    public_role_id = await pool.fetchval(
        "SELECT id FROM roles WHERE name = 'Public' AND is_system = true"
    )
    if not public_role_id:
        raise HTTPException(status_code=400, detail="Public system role not configured")

    # Front-door wireframe: one section, one login component, roughly centered
    # on the 24×24 desktop grid. Built through the pydantic schema so it is
    # valid by construction (same models save-design validates against).
    wf = WireframeDoc(layout=[Section(
        id=str(uuid4()),
        components=[LoginComponent(
            id=str(uuid4()),
            gridLayout=GridLayout(col=9, row=7, colSpan=8, rowSpan=10),
        )],
    )])
    wf_doc = wf.model_dump()
    # Same call shape as the deterministic build path in /conjure/generate.
    # The login component is bindingless, so an empty schema catalog is right.
    code = wireframe_render.render_page(wf_doc, wireframe_render.RenderContext(schema_catalog={}))
    wf_payload = json.dumps(wf_doc)

    slug = _slugify(name)
    async with pool.acquire() as conn:
        async with conn.transaction():
            portal = await conn.fetchrow(
                "INSERT INTO portals (name) VALUES ($1) RETURNING id", name
            )
            # Unique public_path: <slug>-login, then -2, -3, ...
            public_path = f"{slug}-login"
            suffix = 2
            while await conn.fetchval("SELECT 1 FROM pages WHERE public_path = $1", public_path):
                public_path = f"{slug}-login-{suffix}"
                suffix += 1
            nav_path = await _unique_nav_path(conn, user_id, f"{slug}-login")
            page = await conn.fetchrow(
                """
                INSERT INTO pages (user_id, title, nav_path, code, target_type, target_role_id,
                                   purpose, public_path, website_id, portal_id, wireframe_doc, mode)
                VALUES ($1, $2, $3, $4, 'role', $5, 'web_page', $6, NULL, NULL, $7::jsonb, 'design')
                RETURNING id
                """,
                user_id, f"{name} Sign-in", nav_path, code, public_role_id,
                public_path, wf_payload,
            )
            # Initial version snapshot — same shape design-mode saves persist
            # (code + wireframe together, created_by recorded).
            await conn.execute(
                """
                INSERT INTO page_versions (page_id, version_num, code, label, wireframe_doc, created_by)
                VALUES ($1, 1, $2, 'Portal front door created', $3::jsonb, $4)
                """,
                page["id"], code, wf_payload, user_id,
            )
            await conn.execute(
                "UPDATE portals SET login_page_id = $1 WHERE id = $2",
                page["id"], portal["id"],
            )
    row = await pool.fetchrow(_PORTAL_SELECT + " WHERE po.id = $1", portal["id"])
    return dict(row)


@router.put("/portals/{portal_id}")
async def update_portal(portal_id: str, body: UpdatePortalRequest):
    from uuid import UUID
    pool = await get_conjure_pool()
    existing = await pool.fetchrow("SELECT * FROM portals WHERE id = $1", portal_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Portal not found")
    new_login_page_id = existing["login_page_id"]
    if body.login_page_id is not None:
        if body.login_page_id == "":
            new_login_page_id = None  # explicit clear
        else:
            try:
                UUID(body.login_page_id)
            except ValueError:
                raise HTTPException(status_code=400, detail="login_page_id is not a valid page id")
            page = await pool.fetchrow(
                "SELECT id, portal_id, wireframe_doc FROM pages WHERE id = $1 AND purpose = 'web_page'",
                body.login_page_id,
            )
            if not page:
                raise HTTPException(status_code=400, detail="login_page_id must reference an existing web page")
            if not _wireframe_has_login(page["wireframe_doc"]):
                raise HTTPException(
                    status_code=400,
                    detail="That page has no Login component — add one in the builder first",
                )
            # A front door must be publicly reachable: if the page was placed
            # INSIDE a portal (a natural authoring gesture — "this login page
            # belongs to the portal"), honor the intent by lifting it out and
            # restoring the public invariant, rather than leaving a sign-in
            # page nobody signed-out can reach.
            if page["portal_id"] is not None:
                public_role_id = await pool.fetchval(
                    "SELECT id FROM roles WHERE name = 'Public' AND is_system = true"
                )
                await pool.execute(
                    "UPDATE pages SET portal_id = NULL, target_type = 'role', target_role_id = $1 WHERE id = $2",
                    public_role_id, page["id"],
                )
            new_login_page_id = body.login_page_id
    new_home_page_id = dict(existing).get("home_page_id")  # tolerant pre-041
    if body.home_page_id is not None:
        if body.home_page_id == "":
            new_home_page_id = None  # explicit clear → site home
        else:
            try:
                UUID(body.home_page_id)
            except ValueError:
                raise HTTPException(status_code=400, detail="home_page_id is not a valid page id")
            ok = await pool.fetchval(
                "SELECT 1 FROM pages WHERE id = $1 AND purpose = 'web_page'",
                body.home_page_id,
            )
            if not ok:
                raise HTTPException(status_code=400, detail="home_page_id must reference an existing web page")
            new_home_page_id = body.home_page_id
    new_idle_minutes = dict(existing).get("idle_minutes")  # tolerant pre-042
    if body.idle_minutes is not None:
        if body.idle_minutes < 0 or body.idle_minutes > 1440:
            raise HTTPException(status_code=400, detail="idle_minutes must be 0–1440")
        new_idle_minutes = body.idle_minutes or None  # 0 = no timeout
    await pool.execute(
        "UPDATE portals SET name = COALESCE($1, name), login_page_id = $2, home_page_id = $3, idle_minutes = $4 WHERE id = $5",
        body.name, new_login_page_id, new_home_page_id, new_idle_minutes, portal_id,
    )
    row = await pool.fetchrow(_PORTAL_SELECT + " WHERE po.id = $1", existing["id"])
    return dict(row)


@router.delete("/portals/{portal_id}")
async def delete_portal(portal_id: str):
    """Delete the portal row only. Member pages keep their portal_id and fail
    closed at serve time (by design); the front-door page is an ordinary page
    the admin may keep or delete themselves."""
    pool = await get_conjure_pool()
    deleted = await pool.fetchval("DELETE FROM portals WHERE id = $1 RETURNING id", portal_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Portal not found")
    orphaned = await pool.fetchval(
        "SELECT COUNT(*) FROM pages WHERE portal_id = $1", portal_id
    )
    return {"status": "ok", "orphaned_pages": orphaned}


@router.get("/portals/{portal_id}/pages")
async def get_portal_member_pages(portal_id: str):
    """Member pages of a portal (for the 'after sign-in, land on' dropdown)."""
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        "SELECT id, title, public_path FROM pages WHERE portal_id = $1 ORDER BY title",
        portal_id,
    )
    return [dict(r) for r in rows]


def _wireframe_has_login(doc) -> bool:
    """True if a wireframe_doc contains a `login` component anywhere —
    sections, tabs, modals — by walking the whole JSON tree. What makes a
    page a valid portal front door is that it demonstrably has a sign-in
    form on it right now, not a label someone set once."""
    if isinstance(doc, str):
        try:
            doc = json.loads(doc)
        except (ValueError, TypeError):
            return False

    def walk(node):
        if isinstance(node, dict):
            if node.get("kind") == "login":
                return True
            return any(walk(v) for v in node.values())
        if isinstance(node, list):
            return any(walk(v) for v in node)
        return False

    return walk(doc)


@router.get("/portals/options/login-pages")
async def get_portal_login_page_options():
    """Web pages eligible to serve as a portal front door (for the admin UI
    dropdown): drafts only (role_id IS NULL — publish-flow role copies
    aren't visible in any builder's page list, so offering them reads as
    pages that don't exist) that contain a Login component. Pages currently
    inside a portal ARE listed (building a login page and assigning it to
    the portal is a natural gesture) — assigning one as the front door
    lifts it out of the portal and makes it public, see update_portal."""
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        """
        SELECT p.id, p.title, p.public_path, p.portal_id, p.wireframe_doc,
               u.username AS owner_name
        FROM pages p
        LEFT JOIN users u ON u.id = p.user_id
        WHERE p.purpose = 'web_page' AND p.role_id IS NULL
        ORDER BY p.title
        """
    )
    return [
        {"id": r["id"], "title": r["title"], "public_path": r["public_path"],
         "owner_name": r["owner_name"], "in_portal": r["portal_id"] is not None}
        for r in rows if _wireframe_has_login(r["wireframe_doc"])
    ]


# ── SSO providers (multi-IdP SAML config, Admin → SSO) ─────────────────────
#
# Named IdPs in the sso_providers table (migration 043). Each provider gets
# its own ACS endpoint (/sso/acs/<id>) and its own "Log in with <name>"
# button; the legacy tenant_settings.saml_* single-IdP config keeps working
# through the un-parameterized /sso/login and /sso/acs paths.

class CreateSSOProviderRequest(BaseModel):
    name: str


class UpdateSSOProviderRequest(BaseModel):
    # Tri-state strings: None = leave unchanged, '' = clear to NULL.
    name: Optional[str] = None
    idp_entity_id: Optional[str] = None
    idp_sso_url: Optional[str] = None
    idp_cert: Optional[str] = None
    sp_entity_id: Optional[str] = None
    default_role_id: Optional[str] = None
    # Tri-state bools: None = leave unchanged.
    enabled: Optional[bool] = None
    show_on_internal: Optional[bool] = None
    show_on_admin: Optional[bool] = None
    auto_provision: Optional[bool] = None


@router.get("/sso-providers")
async def get_sso_providers():
    import asyncpg
    pool = await get_conjure_pool()
    try:
        rows = await pool.fetch("SELECT * FROM sso_providers ORDER BY name")
    except asyncpg.exceptions.UndefinedTableError:
        return []  # migration 043 not applied yet (same guard as /admin/portals)
    return [dict(r) for r in rows]


@router.post("/sso-providers")
async def create_sso_provider(body: CreateSSOProviderRequest):
    name = (body.name or '').strip()
    if not name:
        raise HTTPException(status_code=400, detail="Provider name is required")
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "INSERT INTO sso_providers (name) VALUES ($1) RETURNING *", name
    )
    return dict(row)


@router.put("/sso-providers/{provider_id}")
async def update_sso_provider(provider_id: str, body: UpdateSSOProviderRequest):
    pool = await get_conjure_pool()
    existing = await pool.fetchrow(
        "SELECT * FROM sso_providers WHERE id = $1", provider_id
    )
    if not existing:
        raise HTTPException(status_code=404, detail="Provider not found")

    def _text(field: str):
        """Tri-state text: None = keep, '' = clear, else new value."""
        val = getattr(body, field)
        if val is None:
            return existing[field]
        return val.strip() or None

    # Strip BEGIN/END markers and whitespace from cert if present — common admin mistake
    cert = body.idp_cert
    if cert:
        cert = cert.strip()
        if "BEGIN CERTIFICATE" in cert:
            lines = [l.strip() for l in cert.splitlines() if l.strip() and "CERTIFICATE" not in l]
            cert = "".join(lines)
    new_cert = existing["idp_cert"] if body.idp_cert is None else (cert or None)

    new_role_id = existing["default_role_id"]
    if body.default_role_id is not None:
        if body.default_role_id == "":
            new_role_id = None  # explicit clear
        else:
            ok = await pool.fetchval(
                "SELECT 1 FROM roles WHERE id = $1", body.default_role_id
            )
            if not ok:
                raise HTTPException(
                    status_code=400,
                    detail="default_role_id must reference an existing role",
                )
            new_role_id = body.default_role_id

    def _flag(field: str):
        """Tri-state bool: None = keep."""
        val = getattr(body, field)
        return existing[field] if val is None else val

    row = await pool.fetchrow(
        """UPDATE sso_providers
           SET name             = $1,
               idp_entity_id    = $2,
               idp_sso_url      = $3,
               idp_cert         = $4,
               sp_entity_id     = $5,
               enabled          = $6,
               show_on_internal = $7,
               show_on_admin    = $8,
               auto_provision   = $9,
               default_role_id  = $10
           WHERE id = $11
           RETURNING *""",
        _text("name"),
        _text("idp_entity_id"),
        _text("idp_sso_url"),
        new_cert,
        _text("sp_entity_id"),
        _flag("enabled"),
        _flag("show_on_internal"),
        _flag("show_on_admin"),
        _flag("auto_provision"),
        new_role_id,
        existing["id"],
    )
    return dict(row)


@router.delete("/sso-providers/{provider_id}")
async def delete_sso_provider(provider_id: str):
    pool = await get_conjure_pool()
    deleted = await pool.fetchval(
        "DELETE FROM sso_providers WHERE id = $1 RETURNING id", provider_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Provider not found")
    return {"status": "ok"}


# ── Media Library ─────────────────────────────────────────────────────────────

@router.get("/media")
async def list_media():
    from src import media_store
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        "SELECT id, name, mime_type, size_bytes, s3_key, created_at "
        "FROM media WHERE deleted_at IS NULL ORDER BY created_at DESC"
    )
    result = []
    for r in rows:
        item = dict(r)
        if item.get("s3_key"):
            item["url"] = media_store.presigned_get_url(item["s3_key"])
        else:
            item["url"] = f"/media/{item['id']}"
        item.pop("s3_key", None)
        result.append(item)
    return result


@router.get("/media/{media_id}")
async def get_media(media_id: str):
    """Get a single media item."""
    from src import media_store
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT id, name, mime_type, size_bytes, s3_key, created_at FROM media WHERE id = $1",
        media_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")
    item = dict(row)
    if item.get("s3_key"):
        item["url"] = media_store.presigned_get_url(item["s3_key"])
    else:
        item["url"] = f"/media/{item['id']}"
    item.pop("s3_key", None)
    return item


@router.post("/media")
async def upload_media(file: UploadFile = File(...)):
    from src.db import get_current_tenant_id
    from src import media_store, media_validate

    pool = await get_conjure_pool()
    limits = await get_upload_limits(pool)

    raw = await file.read()
    enforce_bytes(len(raw), limits["max_upload_bytes"])

    content, mime, name = media_validate.validate_and_sanitize(
        raw, file.content_type, file.filename or "upload"
    )

    current_storage = await get_current_storage_bytes(pool)
    enforce_storage_quota(current_storage, len(content), limits["max_storage_bytes"])

    tenant_id = get_current_tenant_id()
    s3_key = media_store.make_s3_key(tenant_id, name)
    media_store.upload_object(s3_key, content, mime)
    row = await pool.fetchrow(
        "INSERT INTO media (name, mime_type, s3_key, size_bytes) "
        "VALUES ($1, $2, $3, $4) "
        "RETURNING id, name, mime_type, size_bytes, created_at",
        name, mime, s3_key, len(content),
    )
    item = dict(row)
    item["url"] = media_store.presigned_get_url(s3_key)
    return item


@router.delete("/media/{media_id}")
async def delete_media(media_id: str):
    from src import media_store
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "UPDATE media SET deleted_at = now() WHERE id = $1 AND deleted_at IS NULL RETURNING id, s3_key",
        media_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")
    if row["s3_key"]:
        media_store.delete_object(row["s3_key"])
    return {"deleted": str(row["id"])}


@router.post("/migrate-secrets", dependencies=[Depends(require_admin)])
async def migrate_secrets_to_ssm():
    """One-time migration: move plain-text passwords from connection configs into SSM."""
    from src.db import get_secret_keys, store_connection_secrets
    pool = await get_conjure_pool()
    conns = await q.get_connections(pool)
    migrated = []
    for c in conns:
        cfg = c["config"] or {}
        if isinstance(cfg, str):
            cfg = json.loads(cfg)
        conn_type = c["conn_type"]
        secret_keys = get_secret_keys(conn_type)
        # Check if any secret is still stored as a plain value (not yet migrated)
        needs_migration = any(
            k in cfg and not cfg.get(f"{k}_ssm")
            for k in secret_keys
        )
        if not needs_migration:
            continue
        sanitized = store_connection_secrets(str(c["id"]), conn_type, cfg)
        await pool.execute(
            "UPDATE connections SET config = $1::jsonb WHERE id = $2",
            json.dumps(sanitized), c["id"]
        )
        migrated.append({"id": str(c["id"]), "name": c["name"]})
    return {"migrated": migrated, "count": len(migrated)}


# ── Email sender settings (per-tenant) ─────────────────────────────────────
#
# Two-layer model:
#   - Always-editable by a tenant admin: display_name, reply_to, subject_prefix
#   - Gated by `custom_email_enabled` (set by superadmin per enterprise tier):
#       domain, local_part, DKIM verification flow
#
# Custom-domain endpoints are still under /admin (require_admin), not
# /admin/superadmin, because the customer's own admin self-services DNS.
# The superadmin's role is purely flipping the feature flag.


class UpdateEmailSettingsRequest(BaseModel):
    email_display_name: Optional[str] = None
    email_reply_to: Optional[str] = None
    email_subject_prefix: Optional[str] = None
    admin_notification_email: Optional[str] = None


@router.get("/email-settings")
async def get_email_settings():
    """Return the tenant's email sender config plus the resolved effective
    sender (helpful so the UI can show 'Currently sending as: ...')."""
    from src.email.sender import resolve_sender, _platform_from_address
    from src.email.identity import cname_records_for

    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT email_display_name, email_reply_to, email_subject_prefix,
                  admin_notification_email,
                  custom_email_enabled, custom_email_domain,
                  custom_email_local_part, custom_email_status,
                  custom_email_dkim_tokens, custom_email_verified_at,
                  custom_email_last_checked_at
             FROM tenant_settings WHERE id = 1"""
    )
    settings = dict(row) if row else {}
    sender = await resolve_sender()

    cnames = []
    if settings.get("custom_email_domain") and settings.get("custom_email_dkim_tokens"):
        cnames = cname_records_for(
            settings["custom_email_domain"],
            list(settings["custom_email_dkim_tokens"]),
        )

    return {
        "email_display_name":         settings.get("email_display_name") or "",
        "email_reply_to":             settings.get("email_reply_to") or "",
        "email_subject_prefix":       settings.get("email_subject_prefix") or "",
        "admin_notification_email":   settings.get("admin_notification_email") or "",
        "custom_email_enabled":       bool(settings.get("custom_email_enabled")),
        "custom_email_domain":        settings.get("custom_email_domain") or "",
        "custom_email_local_part":    settings.get("custom_email_local_part") or "",
        "custom_email_status":        settings.get("custom_email_status") or None,
        "custom_email_dkim_tokens":   list(settings.get("custom_email_dkim_tokens") or []),
        "custom_email_cname_records": cnames,
        "custom_email_verified_at":   settings["custom_email_verified_at"].isoformat() if settings.get("custom_email_verified_at") else None,
        "custom_email_last_checked_at": settings["custom_email_last_checked_at"].isoformat() if settings.get("custom_email_last_checked_at") else None,
        "effective_from_address":     sender["from_address"],
        "effective_using_custom":     sender["using_custom"],
        "platform_fallback_address":  _platform_from_address(),
    }


@router.put("/email-settings")
async def update_email_settings(
    body: UpdateEmailSettingsRequest,
    user_id: str = Depends(require_admin),
):
    """Save display name, reply-to, and subject prefix. Custom-domain
    fields are handled by the dedicated endpoints below."""
    pool = await get_conjure_pool()

    updates: list[str] = []
    params: list = []
    idx = 1
    for col, val in (
        ("email_display_name",       body.email_display_name),
        ("email_reply_to",           body.email_reply_to),
        ("email_subject_prefix",     body.email_subject_prefix),
        ("admin_notification_email", body.admin_notification_email),
    ):
        if val is not None:
            updates.append(f"{col} = ${idx}")
            # Empty strings normalize to NULL so the UI's empty inputs
            # mean "use the platform default" rather than "literal empty".
            params.append(val or None)
            idx += 1

    if updates:
        await pool.execute(
            f"UPDATE tenant_settings SET {', '.join(updates)} WHERE id = 1",
            *params,
        )
    return await get_email_settings()


class SendTestEmailRequest(BaseModel):
    to: str


@router.post("/email-settings/test")
async def send_test_email(
    body: SendTestEmailRequest,
    user_id: str = Depends(require_admin),
):
    """Send a real email through the current effective sender. Lets the
    tenant admin confirm end-to-end deliverability — DKIM verification
    alone doesn't prove anything actually reaches an inbox."""
    from src.email.sender import send_tenant_email

    to = (body.to or "").strip()
    if not to or "@" not in to:
        raise HTTPException(status_code=400, detail="A valid recipient address is required.")

    html = (
        "<p>This is a test email from Conjure.</p>"
        "<p>If you can read this, the sender configuration is working.</p>"
    )
    text = "This is a test email from Conjure.\nIf you can read this, the sender configuration is working."

    try:
        result = await send_tenant_email(
            to=to,
            subject="Conjure test email",
            html_body=html,
            text_body=text,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SES error: {e!r}")

    return {
        "ok": True,
        "message_id": result["message_id"],
        "from_address": result["from_address"],
        "used_fallback": result["used_fallback"],
    }


class SetCustomDomainRequest(BaseModel):
    domain: str
    local_part: Optional[str] = "noreply"


@router.post("/email-settings/custom-domain")
async def set_custom_email_domain(
    body: SetCustomDomainRequest,
    user_id: str = Depends(require_admin),
):
    """Provision an SES email identity for the tenant's domain and store
    the resulting DKIM tokens. Gated by `custom_email_enabled`. If the
    tenant previously had a different domain configured, the old SES
    identity is deleted to avoid orphans piling up in our AWS account.
    """
    from src.email import identity as identity_module
    import re

    pool = await get_conjure_pool()
    settings = await pool.fetchrow(
        """SELECT custom_email_enabled, custom_email_domain
             FROM tenant_settings WHERE id = 1"""
    )
    if not settings or not settings["custom_email_enabled"]:
        raise HTTPException(
            status_code=403,
            detail="Custom email domain is not enabled for this tenant. Contact support to upgrade.",
        )

    domain = (body.domain or "").strip().lower()
    local_part = (body.local_part or "noreply").strip().lower()

    if not re.match(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$", domain):
        raise HTTPException(status_code=400, detail="Domain doesn't look like a valid hostname.")
    if not re.match(r"^[a-z0-9._-]+$", local_part):
        raise HTTPException(status_code=400, detail="Local part may only contain a–z, 0–9, dot, underscore, hyphen.")

    # If the tenant is switching domains, tear down the old SES identity
    # so we don't accumulate unused identities under the platform AWS
    # account (each one costs nothing but counts toward SES's per-account
    # identity quota and clutters CloudWatch).
    old_domain = settings["custom_email_domain"]
    if old_domain and old_domain != domain:
        try:
            identity_module.delete_email_identity(old_domain)
        except Exception:
            pass

    try:
        state = identity_module.create_email_identity(domain)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SES create failed: {e!r}")

    from src.email.health import _ses_status_to_app_status
    app_status = _ses_status_to_app_status(state["dkim_status"], state["verified_for_sending"])

    await pool.execute(
        """UPDATE tenant_settings
             SET custom_email_domain         = $1,
                 custom_email_local_part     = $2,
                 custom_email_dkim_tokens    = $3,
                 custom_email_status         = $4,
                 custom_email_verified_at    = CASE WHEN $4 = 'verified' THEN NOW() ELSE custom_email_verified_at END,
                 custom_email_last_checked_at= NOW()
           WHERE id = 1""",
        domain, local_part, state["dkim_tokens"], app_status,
    )
    return await get_email_settings()


@router.post("/email-settings/custom-domain/refresh")
async def refresh_custom_email_status(user_id: str = Depends(require_admin)):
    """Force-refresh the verification status from SES. Used by the UI's
    'Check now' button when the customer says they've finished adding the
    CNAME records and doesn't want to wait for the hourly sweep."""
    from src.email import identity as identity_module
    from src.email.health import _ses_status_to_app_status

    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT custom_email_enabled, custom_email_domain, custom_email_status
             FROM tenant_settings WHERE id = 1"""
    )
    if not row or not row["custom_email_enabled"]:
        raise HTTPException(status_code=403, detail="Custom email domain is not enabled.")
    if not row["custom_email_domain"]:
        raise HTTPException(status_code=400, detail="No custom domain configured.")

    try:
        state = identity_module.get_identity_status(row["custom_email_domain"])
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"SES check failed: {e!r}")

    new_status = _ses_status_to_app_status(state["dkim_status"], state["verified_for_sending"])
    previous = row["custom_email_status"]

    if new_status == "verified" and previous != "verified":
        await pool.execute(
            """UPDATE tenant_settings
                 SET custom_email_status          = $1,
                     custom_email_verified_at     = NOW(),
                     custom_email_last_checked_at = NOW(),
                     custom_email_dkim_tokens     = $2
               WHERE id = 1""",
            new_status, state["dkim_tokens"],
        )
    else:
        await pool.execute(
            """UPDATE tenant_settings
                 SET custom_email_status          = $1,
                     custom_email_last_checked_at = NOW(),
                     custom_email_dkim_tokens     = $2
               WHERE id = 1""",
            new_status, state["dkim_tokens"],
        )
    return await get_email_settings()


@router.delete("/email-settings/custom-domain")
async def remove_custom_email_domain(user_id: str = Depends(require_admin)):
    """Tear down the custom domain: delete the SES identity and clear
    the tenant_settings fields. Tenant falls back to the platform sender
    on the next call to send_tenant_email."""
    from src.email import identity as identity_module

    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT custom_email_domain FROM tenant_settings WHERE id = 1"""
    )
    if row and row["custom_email_domain"]:
        try:
            identity_module.delete_email_identity(row["custom_email_domain"])
        except Exception:
            pass

    await pool.execute(
        """UPDATE tenant_settings
             SET custom_email_domain          = NULL,
                 custom_email_local_part      = NULL,
                 custom_email_dkim_tokens     = NULL,
                 custom_email_status          = NULL,
                 custom_email_verified_at     = NULL,
                 custom_email_last_checked_at = NULL
           WHERE id = 1"""
    )
    return await get_email_settings()


# ── Password & MFA policy (tenant-wide) ────────────────────────────────────


@router.get("/password-policy")
async def get_password_policy():
    """Return the tenant-wide password & MFA policy. Used by the
    Settings UI."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT password_min_length, password_require_uppercase,
                  password_require_lowercase, password_require_digit,
                  password_require_special, password_check_breach,
                  password_history_count, password_rotation_days,
                  inactive_user_days, lockout_threshold, lockout_minutes,
                  mfa_required, mfa_grace_period_days
             FROM tenant_settings WHERE id = 1"""
    )
    s = dict(row) if row else {}
    return {
        "password_min_length":         int(s.get("password_min_length") or 12),
        "password_require_uppercase":  bool(s.get("password_require_uppercase")),
        "password_require_lowercase":  bool(s.get("password_require_lowercase")),
        "password_require_digit":      bool(s.get("password_require_digit")),
        "password_require_special":    bool(s.get("password_require_special")),
        "password_check_breach":       bool(s.get("password_check_breach", True)),
        "password_history_count":      int(s.get("password_history_count") or 0),
        "password_rotation_days":      int(s.get("password_rotation_days") or 0),
        "inactive_user_days":          int(s.get("inactive_user_days") or 0),
        "lockout_threshold":           int(s.get("lockout_threshold") or 5),
        "lockout_minutes":             int(s.get("lockout_minutes") or 15),
        "mfa_required":                bool(s.get("mfa_required")),
        "mfa_grace_period_days":       int(s.get("mfa_grace_period_days") or 7),
    }


class UpdatePasswordPolicyRequest(BaseModel):
    password_min_length:        Optional[int]  = None
    password_require_uppercase: Optional[bool] = None
    password_require_lowercase: Optional[bool] = None
    password_require_digit:     Optional[bool] = None
    password_require_special:   Optional[bool] = None
    password_check_breach:      Optional[bool] = None
    password_history_count:     Optional[int]  = None
    password_rotation_days:     Optional[int]  = None
    inactive_user_days:         Optional[int]  = None
    lockout_threshold:          Optional[int]  = None
    lockout_minutes:            Optional[int]  = None
    mfa_required:               Optional[bool] = None
    mfa_grace_period_days:      Optional[int]  = None


@router.put("/password-policy")
async def update_password_policy(body: UpdatePasswordPolicyRequest):
    pool = await get_conjure_pool()
    updates: list[str] = []
    params: list = []
    idx = 1
    for col, val in (
        ("password_min_length",         body.password_min_length),
        ("password_require_uppercase",  body.password_require_uppercase),
        ("password_require_lowercase",  body.password_require_lowercase),
        ("password_require_digit",      body.password_require_digit),
        ("password_require_special",    body.password_require_special),
        ("password_check_breach",       body.password_check_breach),
        ("password_history_count",      body.password_history_count),
        ("password_rotation_days",      body.password_rotation_days),
        ("inactive_user_days",          body.inactive_user_days),
        ("lockout_threshold",           body.lockout_threshold),
        ("lockout_minutes",             body.lockout_minutes),
        ("mfa_required",                body.mfa_required),
        ("mfa_grace_period_days",       body.mfa_grace_period_days),
    ):
        if val is not None:
            updates.append(f"{col} = ${idx}")
            params.append(val)
            idx += 1
    if updates:
        await pool.execute(
            f"UPDATE tenant_settings SET {', '.join(updates)} WHERE id = 1",
            *params,
        )
    return await get_password_policy()


# ── Per-user admin actions ─────────────────────────────────────────────────


@router.post("/users/{user_id}/send-password-reset")
async def admin_send_password_reset(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Email the user a single-use link to set/reset their password.
    Replaces the old "admin generates temp password" flow — admin never
    sees the password and there's no temp password to leak.
    Idempotent: invalidates prior outstanding tokens for this user."""
    from src.email.sender import send_password_reset_email
    from src.password_reset import create_reset_token

    pool = await get_conjure_pool()
    user = await pool.fetchrow("SELECT id, email FROM users WHERE id = $1", user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if not user["email"]:
        raise HTTPException(status_code=400, detail="User has no email address on file.")

    token = await create_reset_token(str(user["id"]), purpose="admin")
    try:
        await send_password_reset_email(
            to=user["email"], reset_token=token, purpose="admin",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to send email: {e!r}")
    return {"ok": True, "sent_to": user["email"]}


@router.post("/users/{user_id}/send-welcome-email")
async def admin_send_welcome_email(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Send a new user a single-use link to set their initial password.
    Same mechanism as admin reset but with welcome-flow copy."""
    from src.email.sender import send_password_reset_email
    from src.password_reset import create_reset_token

    pool = await get_conjure_pool()
    user = await pool.fetchrow("SELECT id, email FROM users WHERE id = $1", user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if not user["email"]:
        raise HTTPException(status_code=400, detail="User has no email address on file.")
    token = await create_reset_token(str(user["id"]), purpose="welcome")
    try:
        await send_password_reset_email(
            to=user["email"], reset_token=token, purpose="welcome",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to send email: {e!r}")
    return {"ok": True, "sent_to": user["email"]}


@router.post("/users/{user_id}/unlock")
async def admin_unlock_user(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Clear a locked-out user's failure counter + locked_until."""
    from src.login_security import clear_lockout
    pool = await get_conjure_pool()
    exists = await pool.fetchval("SELECT 1 FROM users WHERE id = $1", user_id)
    if not exists:
        raise HTTPException(status_code=404, detail="User not found.")
    await clear_lockout(user_id)
    return {"ok": True}


class ForcePasswordChangeRequest(BaseModel):
    force: bool = True


@router.post("/users/{user_id}/force-password-change")
async def admin_force_password_change(
    user_id: str,
    body: ForcePasswordChangeRequest = ForcePasswordChangeRequest(),
    admin_user_id: str = Depends(require_admin),
):
    """Toggle the force-change flag. `force=true` makes the user pivot
    to the change-password screen on next login; `force=false` cancels
    a pending forced change. Idempotent in both directions."""
    pool = await get_conjure_pool()
    res = await pool.execute(
        "UPDATE users SET force_password_change = $1 WHERE id = $2",
        bool(body.force), user_id,
    )
    if res.endswith(" 0"):
        raise HTTPException(status_code=404, detail="User not found.")
    return {"ok": True, "force_password_change": bool(body.force)}


@router.post("/users/{user_id}/disable-mfa")
async def admin_disable_mfa(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Admin override for MFA removal — used when a user has lost their
    device and can't provide a code. Bumps token_version so any sessions
    that previously cleared the MFA gate get kicked."""
    from src.auth import bump_token_version
    from src.mfa import delete_secret
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT mfa_secret_ssm FROM users WHERE id = $1", user_id
    )
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    if row["mfa_secret_ssm"]:
        delete_secret(row["mfa_secret_ssm"])
    await pool.execute(
        """UPDATE users
             SET mfa_enabled             = FALSE,
                 mfa_secret_ssm          = NULL,
                 mfa_backup_codes_hashes = NULL,
                 mfa_enrolled_at         = NULL
           WHERE id = $1""",
        user_id,
    )
    await bump_token_version(user_id)
    return {"ok": True}


@router.post("/users/{user_id}/revoke-sessions")
async def admin_revoke_sessions(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Force-logout every session for one user by bumping token_version.
    Existing JWTs immediately stop being accepted."""
    from src.auth import bump_token_version
    pool = await get_conjure_pool()
    exists = await pool.fetchval("SELECT 1 FROM users WHERE id = $1", user_id)
    if not exists:
        raise HTTPException(status_code=404, detail="User not found.")
    await bump_token_version(user_id)
    return {"ok": True}


@router.get("/users/{user_id}/security-state")
async def admin_get_user_security_state(
    user_id: str,
    admin_user_id: str = Depends(require_admin),
):
    """Read a user's current security-state for the admin UI: locked?
    MFA enabled? Last login? force_password_change flag? etc."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """SELECT password_changed_at, last_login_at, failed_login_attempts,
                  locked_until, force_password_change, mfa_enabled,
                  mfa_enrolled_at,
                  COALESCE(array_length(mfa_backup_codes_hashes, 1), 0) AS backup_codes_remaining,
                  deactivated_at
             FROM users WHERE id = $1""",
        user_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    from datetime import datetime, timezone
    locked = bool(row["locked_until"] and row["locked_until"] > datetime.now(timezone.utc))
    return {
        "password_changed_at":     row["password_changed_at"].isoformat() if row["password_changed_at"] else None,
        "last_login_at":           row["last_login_at"].isoformat() if row["last_login_at"] else None,
        "failed_login_attempts":   row["failed_login_attempts"] or 0,
        "locked":                  locked,
        "locked_until":            row["locked_until"].isoformat() if row["locked_until"] else None,
        "force_password_change":   bool(row["force_password_change"]),
        "mfa_enabled":             bool(row["mfa_enabled"]),
        "mfa_enrolled_at":         row["mfa_enrolled_at"].isoformat() if row["mfa_enrolled_at"] else None,
        "backup_codes_remaining":  int(row["backup_codes_remaining"] or 0),
        "deactivated":             bool(row["deactivated_at"]),
    }


# ── Usage events (audit log) ─────────────────────────────────────────────────

_USAGE_EVENT_TYPES = (
    "login", "login_failed", "login_locked", "logout", "sso_login",
    "password_reset_requested", "password_reset_consumed", "page_view",
)

_USAGE_RANGE_INTERVAL = {
    "24h": "1 day",
    "7d":  "7 days",
    "30d": "30 days",
    "90d": "90 days",
}


def _usage_range_interval(range_key: str) -> str:
    return _USAGE_RANGE_INTERVAL.get(range_key, "7 days")


@router.get("/usage/events")
async def admin_list_usage_events(
    range: str = "7d",
    event_type: Optional[str] = None,
    user_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """Paginated browse of the usage_events table for the current tenant.

    Filters: time range (24h/7d/30d/90d), event_type, user_id. Joins
    `users` for a display name on each row (LEFT JOIN — deleted users
    still show their event with username NULL)."""
    pool = await get_conjure_pool()
    interval = _usage_range_interval(range)
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))

    where = ["e.occurred_at >= now() - ($1 || '')::interval"]
    args: list = [interval]
    if event_type and event_type in _USAGE_EVENT_TYPES:
        args.append(event_type)
        where.append(f"e.event_type = ${len(args)}")
    if user_id:
        args.append(user_id)
        where.append(f"e.user_id = ${len(args)}::uuid")
    where_sql = " AND ".join(where)

    try:
        args_with_paging = args + [limit, offset]
        rows = await pool.fetch(
            f"""SELECT e.id, e.occurred_at, e.event_type, e.user_id, e.page_id,
                       e.ip, e.user_agent, e.metadata,
                       u.username, p.title AS page_title
                  FROM usage_events e
                  LEFT JOIN users u ON u.id = e.user_id
                  LEFT JOIN pages p ON p.id = e.page_id
                 WHERE {where_sql}
                 ORDER BY e.occurred_at DESC
                 LIMIT ${len(args)+1} OFFSET ${len(args)+2}""",
            *args_with_paging,
        )
        total = await pool.fetchval(
            f"SELECT COUNT(*) FROM usage_events e WHERE {where_sql}",
            *args,
        )
    except Exception as e:
        # Pre-migration tenant or other shape mismatch — return empty
        # so the admin UI still renders.
        return {"events": [], "total": 0, "note": f"unavailable: {e!r}"}

    events = []
    import json as _json
    for r in rows:
        md = r["metadata"]
        if isinstance(md, str):
            try:
                md = _json.loads(md)
            except Exception:
                md = None
        events.append({
            "id":          str(r["id"]),
            "occurred_at": r["occurred_at"].isoformat() if r["occurred_at"] else None,
            "event_type":  r["event_type"],
            "user_id":     str(r["user_id"]) if r["user_id"] else None,
            "username":    r["username"],
            "page_id":     str(r["page_id"]) if r["page_id"] else None,
            "page_title":  r["page_title"],
            "ip":          str(r["ip"]) if r["ip"] else None,
            "user_agent":  r["user_agent"],
            "metadata":    md,
        })
    return {"events": events, "total": int(total or 0)}


@router.get("/usage/summary")
async def admin_usage_summary(range: str = "7d"):
    """Top counts strip for the Logs tab.

    Returns aggregate counts for the current range: logins, failed
    logins, unique active users, page views (public + authed)."""
    pool = await get_conjure_pool()
    interval = _usage_range_interval(range)
    try:
        row = await pool.fetchrow(
            """SELECT
                 SUM(CASE WHEN event_type IN ('login','sso_login') THEN 1 ELSE 0 END) AS logins,
                 SUM(CASE WHEN event_type IN ('login_failed','login_locked') THEN 1 ELSE 0 END) AS failed,
                 SUM(CASE WHEN event_type = 'page_view' THEN 1 ELSE 0 END) AS page_views,
                 SUM(CASE WHEN event_type = 'page_view' AND user_id IS NULL THEN 1 ELSE 0 END) AS public_page_views,
                 COUNT(DISTINCT user_id) FILTER (WHERE user_id IS NOT NULL) AS active_users
               FROM usage_events
              WHERE occurred_at >= now() - ($1 || '')::interval""",
            interval,
        )
    except Exception as e:
        return {
            "logins": 0, "failed": 0, "page_views": 0,
            "public_page_views": 0, "active_users": 0,
            "note": f"unavailable: {e!r}",
        }
    return {
        "logins":            int(row["logins"] or 0),
        "failed":            int(row["failed"] or 0),
        "page_views":        int(row["page_views"] or 0),
        "public_page_views": int(row["public_page_views"] or 0),
        "active_users":      int(row["active_users"] or 0),
    }


@router.get("/usage/users")
async def admin_usage_user_filter():
    """List of users seen in the audit log (for the filter dropdown).

    Limited to users that actually appear in usage_events to keep the
    list short and meaningful — a tenant with 500 users will only show
    the ones who've been active."""
    pool = await get_conjure_pool()
    try:
        rows = await pool.fetch(
            """SELECT DISTINCT u.id, u.username
                 FROM usage_events e
                 JOIN users u ON u.id = e.user_id
                ORDER BY u.username"""
        )
    except Exception:
        return {"users": []}
    return {"users": [{"id": str(r["id"]), "username": r["username"]} for r in rows]}
