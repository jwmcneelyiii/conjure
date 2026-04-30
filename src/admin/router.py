import json
import base64
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel
from typing import Optional
from src.db import get_conjure_pool
import src.admin.queries as q
import bcrypt
from src.auth import require_user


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
    return dict(user)


@router.put("/users/{user_id}")
async def update_user(user_id: str, body: UpdateUserRequest):
    pool = await get_conjure_pool()
    hashed = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode() if body.password else None
    user = await q.update_user(pool, user_id, body.email, hashed)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(user)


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
    from src.db import store_connection_secrets
    pool = await get_conjure_pool()
    # First create the row to get the ID
    conn = await q.create_connection(pool, body.name, body.conn_type, json.dumps(body.config))
    # Now store secrets in SSM and update config with SSM paths
    sanitized = store_connection_secrets(str(conn["id"]), body.conn_type, body.config)
    conn = await q.update_connection(pool, str(conn["id"]), body.name, body.conn_type, json.dumps(sanitized))
    return dict(conn)


@router.put("/connections/{connection_id}")
async def update_connection(connection_id: str, body: UpdateConnectionRequest):
    from src.db import store_connection_secrets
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
    sanitized = store_connection_secrets(connection_id, body.conn_type, body.config)
    conn = await q.update_connection(pool, connection_id, body.name, body.conn_type, json.dumps(sanitized))
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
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
    if conn["is_system"]:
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
    if conn["is_system"]:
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

    # For system connections (Uploads), auto-grant new tables to all roles
    full_crud = None
    if conn["is_system"]:
        all_roles = await pool.fetch("SELECT name FROM roles")
        all_role_names = [r["name"] for r in all_roles]
        full_crud = {rn: {"read": True, "create": True, "update": True, "delete": True} for rn in all_role_names}

    for s in new_catalog.get("schemas", []):
        for t in s.get("tables", []):
            old_t = old_tables.get((s["name"], t["name"]))
            if old_t:
                # Preserve permissions, description, and row_key
                if old_t.get("permissions"):
                    t["permissions"] = old_t["permissions"]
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

    # Preserve user edits on joins (label rename, enabled toggle). Match by
    # (left_schema, left_table, left_column, right_schema, right_table,
    # right_column) — the immutable shape of the relationship. Re-introspect
    # could re-derive a different default label or re-discover via FK after
    # a pattern match was added; we always trust the user's stored edits.
    old_joins = old_catalog.get("joins", []) if isinstance(old_catalog, dict) else []
    old_join_index = {
        (j["left_schema"], j["left_table"], j["left_column"],
         j["right_schema"], j["right_table"], j["right_column"]): j
        for j in old_joins
    }
    for j in new_catalog.get("joins", []):
        key = (j["left_schema"], j["left_table"], j["left_column"],
               j["right_schema"], j["right_table"], j["right_column"])
        old_j = old_join_index.get(key)
        if old_j:
            # User edits win over re-discovered defaults.
            if "label" in old_j:
                j["label"] = old_j["label"]
            if "enabled" in old_j:
                j["enabled"] = old_j["enabled"]

    updated = await q.update_catalog(pool, connection_id, json.dumps(new_catalog))
    return dict(updated)


@router.delete("/connections/{connection_id}")
async def delete_connection(connection_id: str):
    pool = await get_conjure_pool()
    is_sys = await pool.fetchval("SELECT is_system FROM connections WHERE id = $1", connection_id)
    if is_sys:
        raise HTTPException(status_code=400, detail="System connections cannot be deleted.")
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
    return dict(row)


@router.delete("/branding/{branding_id}")
async def delete_branding(branding_id: str):
    pool = await get_conjure_pool()
    deleted = await q.delete_branding(pool, branding_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Branding not found")
    return {"deleted": str(deleted)}


@router.post("/branding/upload/{field}")
async def upload_branding_image(field: str, file: UploadFile = File(...)):
    """Upload a logo or icon image, store as base64 data URL in the branding row."""
    if field not in ("logo_url", "icon_url"):
        raise HTTPException(status_code=400, detail="Field must be logo_url or icon_url")
    content = await file.read()
    if len(content) > 500_000:
        raise HTTPException(status_code=400, detail="File too large (max 500KB)")
    mime = file.content_type or "image/png"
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
async def scrape_branding_from_url(body: ScrapeRequest):
    """Fetch a website and use Claude to extract its branding/design system."""
    from src.admin.scrape import scrape_branding
    try:
        result = await scrape_branding(body.url)
        return result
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
    from src import media_store

    content = await file.read()
    if len(content) > media_store._MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")
    mime = file.content_type or "image/png"
    name = file.filename or "upload"

    tenant_id = get_current_tenant_id()
    s3_key = media_store.make_s3_key(tenant_id, name)
    media_store.upload_object(s3_key, content, mime)

    pool = await get_conjure_pool()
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
