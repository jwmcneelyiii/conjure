import json
from src.db import get_conjure_pool
from src.data.permissions import get_user_roles


async def build_capability_context(user_id: str) -> str:
    """Build the AI context string for a user based on their roles and all connection catalogs.
    Returns a prompt-ready string describing what data the user can access and what they can do with it.
    """
    pool = await get_conjure_pool()

    roles = await get_user_roles(user_id)
    if not roles:
        return "This user has no roles assigned and cannot access any data."

    role_names = [r["name"] for r in roles]
    role_descriptions = [
        f"- {r['name']}: {r['description']}" for r in roles if r.get("description")
    ]

    connections = await pool.fetch("SELECT id, name, conn_type, catalog FROM connections")

    sections = []
    sections.append("You are the AI engine inside Conjure, an enterprise platform that lets business users build "
                     "their own frontend interfaces using natural language prompts.")
    sections.append(f"\nThe current user has the following role(s): {', '.join(role_names)}")
    if role_descriptions:
        sections.append("Role descriptions:\n" + "\n".join(role_descriptions))

    data_proxy_info = []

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

                # Collect what this user's roles can do
                can = {"read": False, "create": False, "update": False, "delete": False}
                for rn in role_names:
                    rp = perms.get(rn, {})
                    for op in can:
                        if rp.get(op, False):
                            can[op] = True

                if not any(can.values()):
                    continue  # user has no access to this table at all

                has_any_access = True
                ops = [op.upper() for op, v in can.items() if v]

                table_line = f"\n  Table: {schema['name']}.{table['name']} — Allowed: {', '.join(ops)}"
                if table.get("description"):
                    table_line += f"\n    Description: {table['description']}"

                conn_section.append(table_line)

                # API endpoints for this table
                base = f"http://127.0.0.1:8000/data/{conn['id']}/{schema['name']}/{table['name']}"
                endpoint_lines = []
                if can["read"]:
                    endpoint_lines.append(f"    GET {base}  (list, supports ?limit=&offset=&order_by=&order_dir=)")
                    endpoint_lines.append(f"    GET {base}/{{id}}  (single row)")
                if can["create"]:
                    endpoint_lines.append(f"    POST {base}  (create, JSON body)")
                if can["update"]:
                    endpoint_lines.append(f"    PUT {base}/{{id}}  (update, JSON body)")
                if can["delete"]:
                    endpoint_lines.append(f"    DELETE {base}/{{id}}")
                conn_section.append("\n".join(endpoint_lines))

                # Visible fields
                fields = table.get("fields", [])
                visible = []
                for field in fields:
                    vis = field.get("visibility", {})
                    if not vis:
                        visible.append(field)
                        continue
                    for rn in role_names:
                        if vis.get(rn, True):
                            visible.append(field)
                            break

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
