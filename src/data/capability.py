import json
from src.db import get_conjure_pool
from src.data.permissions import get_user_roles


def _role_can(perms: dict, role_names: list[str]) -> dict:
    """Collect CRUD capabilities for a set of role names against a table's permissions."""
    can = {"read": False, "create": False, "update": False, "delete": False}
    for rn in role_names:
        rp = perms.get(rn, {})
        for op in can:
            if rp.get(op, False):
                can[op] = True
    return can


def _field_visible_for(field: dict, role_names: list[str]) -> bool:
    """Check if a field is visible to any of the given role names."""
    vis = field.get("visibility", {})
    if not vis:
        return True  # no restrictions = visible to all
    for rn in role_names:
        if vis.get(rn, True):
            return True
    return False


async def build_capability_context(user_id: str, target_type: str = "self",
                                    target_role_id: str = None) -> str:
    """Build the AI context string for a user based on their roles and all connection catalogs.

    When target_type is 'role' or 'everyone', the context reflects the INTERSECTION of what the
    creator can see and what the target audience can see. Operations (CRUD) use the TARGET's
    permissions so the AI builds pages that match the audience's interaction model.

    Returns a prompt-ready string describing what data the page can access and what it can do.
    """
    pool = await get_conjure_pool()

    roles = await get_user_roles(user_id)
    if not roles:
        return "This user has no roles assigned and cannot access any data."

    creator_role_names = [r["name"] for r in roles]

    # Determine target role names for intersection
    target_role_names = None
    target_label = None
    target_description = None

    if target_type == "role" and target_role_id:
        target_role = await pool.fetchrow("SELECT name, description FROM roles WHERE id = $1", target_role_id)
        if target_role:
            target_role_names = [target_role["name"]]
            target_label = target_role["name"]
            target_description = target_role["description"]

    connections = await pool.fetch("SELECT id, name, conn_type, catalog FROM connections")

    sections = []
    sections.append("You are the AI engine inside Conjure, an enterprise platform that lets business users build "
                     "their own frontend interfaces using natural language prompts.")

    if target_role_names:
        # When building for a target audience, frame everything around the audience — not the creator
        sections.append(f"\nTARGET AUDIENCE: This page is being built for the '{target_label}' role.")
        if target_description:
            sections.append(f"Role description: {target_description}")
        sections.append("The data sources and operations below reflect ONLY what the target audience can access. "
                         "Build the page so it works correctly for this audience's permissions. "
                         "If an operation is listed as READ only, render that data as read-only (no edit controls). "
                         "Do NOT reference or assume any data beyond what is explicitly listed below.")
    else:
        # Self mode — show creator's own roles
        creator_descriptions = [
            f"- {r['name']}: {r['description']}" for r in roles if r.get("description")
        ]
        sections.append(f"\nThe current user has the following role(s): {', '.join(creator_role_names)}")
        if creator_descriptions:
            sections.append("Role descriptions:\n" + "\n".join(creator_descriptions))

    for conn in connections:
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = json.loads(catalog)

        if not catalog or not catalog.get("schemas"):
            continue

        conn_section = [f"\n--- Data Source: {conn['name']} ({conn['conn_type']}) ---"]
        conn_section.append(f"Connection ID: {conn['id']}")
        conn_section.append(f"Data proxy base URL: http://127.0.0.1:8000/data/{conn['id']}")

        has_any_access = False

        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                perms = table.get("permissions", {})

                # Creator must have at least read access to design with this table
                creator_can = _role_can(perms, creator_role_names)
                if not creator_can["read"]:
                    continue

                if target_role_names:
                    # Target must also have read access — intersection requirement
                    target_can = _role_can(perms, target_role_names)
                    if not target_can["read"]:
                        continue

                    # Use the target's ops intersected with creator's visibility
                    # The target's permissions determine what's interactive
                    # But only include ops the creator can also see (they need to design it)
                    effective_can = {op: creator_can[op] and target_can[op] for op in creator_can}
                    effective_can["read"] = True  # both can read (checked above)
                else:
                    # Self mode — use creator's own capabilities
                    effective_can = creator_can

                if not any(effective_can.values()):
                    continue

                has_any_access = True
                ops = [op.upper() for op, v in effective_can.items() if v]

                table_line = f"\n  Table: {schema['name']}.{table['name']} — Allowed: {', '.join(ops)}"
                if table.get("description"):
                    table_line += f"\n    Description: {table['description']}"

                conn_section.append(table_line)

                # API endpoints for this table
                base = f"http://127.0.0.1:8000/data/{conn['id']}/{schema['name']}/{table['name']}"
                endpoint_lines = []
                if effective_can["read"]:
                    endpoint_lines.append(f"    GET {base}  (list, supports ?limit=&offset=&order_by=&order_dir=)")
                    endpoint_lines.append(f"    GET {base}/{{id}}  (single row)")
                if effective_can["create"]:
                    endpoint_lines.append(f"    POST {base}  (create, JSON body)")
                if effective_can["update"]:
                    endpoint_lines.append(f"    PUT {base}/{{id}}  (update, JSON body)")
                if effective_can["delete"]:
                    endpoint_lines.append(f"    DELETE {base}/{{id}}")
                conn_section.append("\n".join(endpoint_lines))

                # Visible fields — intersection: must be visible to BOTH creator and target
                fields = table.get("fields", [])
                visible = []
                for field in fields:
                    if not _field_visible_for(field, creator_role_names):
                        continue
                    if target_role_names and not _field_visible_for(field, target_role_names):
                        continue
                    visible.append(field)

                row_key = table.get("row_key")
                if row_key:
                    conn_section.append(f"    Row key: {row_key}")

                field_lines = []
                for f in visible:
                    desc = f" — {f['description']}" if f.get("description") else ""
                    ann = " [ANNOTATION - writable]" if f.get("source") == "annotation" else ""
                    field_lines.append(f"      {f['name']} ({f['data_type']}){desc}{ann}")
                if field_lines:
                    conn_section.append("    Visible fields:\n" + "\n".join(field_lines))

                ann_fields = [f for f in visible if f.get("source") == "annotation"]
                if ann_fields:
                    conn_section.append(f"    NOTE: Annotation fields are always writable for any user who can read the table. "
                                        f"Send a PUT with annotation fields to update them — no update permission required.")

        if has_any_access:
            sections.append("\n".join(conn_section))

    sections.append("\nIMPORTANT: All data API requests MUST include the header: x-user-id: <user_id>")
    sections.append("The server enforces permissions — only request operations the user's role allows.")

    return "\n\n".join(sections)
