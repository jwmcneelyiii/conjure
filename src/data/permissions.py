import json
from src.db import get_conjure_pool


async def get_user_roles(user_id: str) -> list[dict]:
    """Get all roles for a user."""
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        """
        SELECT r.id, r.name, r.description, r.can_build, r.can_publish_to FROM roles r
        JOIN user_roles ur ON ur.role_id = r.id
        WHERE ur.user_id = $1
        """,
        user_id
    )
    return [dict(r) for r in rows]


async def get_connection_catalog(connection_id: str) -> tuple[dict, dict, str]:
    """Return (config, catalog, conn_type) for a connection, both as dicts.
    Secret fields in config are resolved from SSM.
    Built-in connections get a '_system' flag in config so handlers can use the tenant pool."""
    from src.db import resolve_connection_secrets
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT config, catalog, conn_type, is_builtin FROM connections WHERE id = $1",
        connection_id
    )
    if not row:
        return None, None, None
    config = row["config"] if isinstance(row["config"], dict) else json.loads(row["config"])
    if row["is_builtin"]:
        config["_system"] = True
    else:
        config = resolve_connection_secrets(row["conn_type"], config)
    catalog = row["catalog"] if isinstance(row["catalog"], dict) else json.loads(row["catalog"])
    return config, catalog, row["conn_type"]


def check_table_permission(catalog: dict, schema_name: str, table_name: str,
                           role_names: list[str], operation: str) -> bool:
    """Check if any of the given roles has the specified operation on a table.
    operation is one of: read, create, update, delete

    Special role key "*" in permissions means "all non-Public roles". Used by
    substrate connections (e.g. Team Directory) where we want every internal
    role to see the table without enumerating them in the catalog.
    """
    for schema in catalog.get("schemas", []):
        if schema["name"] != schema_name:
            continue
        for table in schema.get("tables", []):
            if table["name"] != table_name:
                continue
            perms = table.get("permissions", {})
            wildcard = perms.get("*", {})
            for role_name in role_names:
                role_perms = perms.get(role_name, {})
                if role_perms.get(operation, False):
                    return True
                if role_name != "Public" and wildcard.get(operation, False):
                    return True
            return False
    return False


_MCP_ID_FIELDS = {
    "tools": "name",
    "resources": "uri",
    "resource_templates": "uri_template",
    "prompts": "name",
}


def find_mcp_item(catalog: dict, kind: str, identifier: str) -> dict | None:
    """Look up an MCP catalog item by its identifying field (name or uri).
    Returns the item dict or None if not found.
    """
    id_field = _MCP_ID_FIELDS.get(kind)
    if not id_field:
        return None
    for item in catalog.get(kind, []):
        if item.get(id_field) == identifier:
            return item
    return None


def check_mcp_permission(catalog: dict, kind: str, identifier: str,
                         role_names: list[str]) -> bool:
    """Check if any of the given roles has permission to use an MCP catalog
    item. Permissions are a single-bit grant per role (default-deny): the
    item is allowed if any role in role_names has been explicitly granted.
    """
    item = find_mcp_item(catalog, kind, identifier)
    if not item:
        return False
    perms = item.get("permissions", {})
    return any(perms.get(role_name, False) for role_name in role_names)


def get_visible_fields(catalog: dict, schema_name: str, table_name: str,
                       role_names: list[str]) -> list[str] | None:
    """Return list of field names visible to any of the given roles.
    Returns None if table not found. Returns all fields if no visibility restrictions are set.
    """
    for schema in catalog.get("schemas", []):
        if schema["name"] != schema_name:
            continue
        for table in schema.get("tables", []):
            if table["name"] != table_name:
                continue
            fields = table.get("fields", [])
            visible = []
            for field in fields:
                vis = field.get("visibility", {})
                # If no visibility rules set at all, field is visible by default
                if not vis:
                    visible.append(field["name"])
                    continue
                # Visible if any of the user's roles has visibility
                for role_name in role_names:
                    if vis.get(role_name, True):  # default visible if role not listed
                        visible.append(field["name"])
                        break
            return visible
    return None
