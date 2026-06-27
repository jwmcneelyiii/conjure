import json
import os
from src.db import get_conjure_pool
from src.data.permissions import get_user_roles


def _data_base_url():
    """Return the base URL for data proxy endpoints. Empty string means relative URLs (same origin)."""
    return os.getenv("DATA_BASE_URL", "")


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
                                    target_role_id: str = None,
                                    connection_ids: list[str] = None,
                                    selected_tables: dict = None,
                                    page_id: str = None) -> str:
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
    if connection_ids is not None:
        # Also include connections referenced by selected_tables so upload
        # connections aren't silently excluded when the frontend hasn't added
        # them to connection_ids yet.
        allowed_ids = set(connection_ids)
        if selected_tables:
            allowed_ids.update(selected_tables.keys())
        connections = [c for c in connections if str(c["id"]) in allowed_ids]

    sections = []
    sections.append("You are the AI engine inside Conjure, an enterprise platform that lets business users build "
                     "their own frontend interfaces using natural language prompts.")

    # Hard contract for the data API — every page that fetches data needs to
    # use the correct response shape and auth model. Without this, the model
    # has historically generated `d.rows || []` envelope guesses and bogus
    # `x-user-id` / `Authorization` headers, both of which silently produce
    # empty pages. Stated up front so it's anchored before any per-table
    # endpoint listing below.
    sections.append(
        "\n=== DATA API CONTRACT — READ CAREFULLY ===\n"
        "GET /data/{connection_id}/{schema}/{table} returns a BARE JSON ARRAY of row "
        "objects: [{...}, {...}, ...]\n"
        "There is NO wrapper object. There is no `rows`, `data`, `items`, or `results` "
        "key. If you write `d.rows`, `d.data`, `d.items`, or `d.results` you will get "
        "`undefined` and your page will silently show zero records.\n"
        "\n"
        "Correct pattern:\n"
        "  fetch(url).then(r => r.json()).then(rows => setRows(rows))\n"
        "Wrong pattern (DO NOT WRITE THIS):\n"
        "  fetch(url).then(r => r.json()).then(d => setRows(d.rows || []))\n"
        "\n"
        "GET /data/{connection_id}/{schema}/{table}/{id} returns a single row object "
        "(or 404).\n"
        "POST returns the created row. PUT returns the updated row. DELETE returns "
        "{ok: true}.\n"
        "\n"
        "List endpoints accept query params: ?limit=&offset=&order_by=&order_dir=&fields=. "
        "Each table below lists the verbs allowed on it under `Allowed:` — only request "
        "operations that appear there.\n"
        "\n"
        "AUTHENTICATION: The host shell already handles auth via an HttpOnly session "
        "cookie that JavaScript cannot see. Do NOT add `Authorization` headers and do "
        "NOT add `x-user-id` headers — they are either stripped or ignored, and "
        "trying to attach them often references variables that aren't defined, which "
        "silently breaks the request."
    )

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

        if not catalog:
            continue

        # ── MCP catalogs ─────────────────────────────────────────────────
        # MCP connections expose tools/resources/prompts instead of SQL
        # schemas, with a single-bit per-role grant model (no CRUD). Emit
        # a dedicated --- Data Source: section so the build-time AI knows
        # the tools exist and how to invoke them.
        if conn["conn_type"] == "mcp":
            def _mcp_allowed(item: dict) -> bool:
                perms = item.get("permissions", {})
                if not any(perms.get(rn, False) for rn in creator_role_names):
                    return False
                if target_role_names is not None:
                    if not any(perms.get(rn, False) for rn in target_role_names):
                        return False
                return True

            mcp_tools     = [t for t in catalog.get("tools", [])              if _mcp_allowed(t)]
            mcp_resources = [r for r in catalog.get("resources", [])          if _mcp_allowed(r)]
            mcp_templates = [t for t in catalog.get("resource_templates", []) if _mcp_allowed(t)]
            mcp_prompts   = [p for p in catalog.get("prompts", [])            if _mcp_allowed(p)]

            if not (mcp_tools or mcp_resources or mcp_templates or mcp_prompts):
                continue

            conn_section = [f"\n--- Data Source: {conn['name']} (mcp) ---"]
            conn_section.append(f"Connection ID: {conn['id']}")
            if catalog.get("description"):
                conn_section.append(f"Description: {catalog['description']}")

            conn_section.append(
                "This is an MCP (Model Context Protocol) data source. Invoke "
                "its tools by POSTing to:\n"
                f"  {_data_base_url()}/data/mcp/{conn['id']}/invoke\n"
                "  Body: {\"name\": \"<tool_name>\", \"inputs\": { ...arguments matching the tool's input_schema... }}\n"
                "  Response: raw JSON result from the tool (shape varies per tool).\n"
                "The same auth model as SQL data sources applies — the host shell "
                "passes the session cookie automatically; do NOT add Authorization "
                "or x-user-id headers."
            )

            if mcp_tools:
                tool_lines = ["\nTools:"]
                for t in mcp_tools:
                    line = f"  - {t['name']}"
                    if t.get("description"):
                        line += f" — {t['description']}"
                    tool_lines.append(line)
                    schema = t.get("input_schema") or {}
                    if schema:
                        tool_lines.append(f"    input_schema: {json.dumps(schema)}")
                conn_section.append("\n".join(tool_lines))

            if mcp_resources:
                res_lines = ["\nResources:"]
                for r in mcp_resources:
                    line = f"  - {r['uri']}"
                    if r.get("name"):
                        line += f" ({r['name']})"
                    if r.get("description"):
                        line += f" — {r['description']}"
                    res_lines.append(line)
                conn_section.append("\n".join(res_lines))

            if mcp_templates:
                tpl_lines = ["\nResource templates:"]
                for t in mcp_templates:
                    line = f"  - {t['uri_template']}"
                    if t.get("name"):
                        line += f" ({t['name']})"
                    if t.get("description"):
                        line += f" — {t['description']}"
                    tpl_lines.append(line)
                conn_section.append("\n".join(tpl_lines))

            if mcp_prompts:
                prompt_lines = ["\nPrompts:"]
                for p in mcp_prompts:
                    line = f"  - {p['name']}"
                    if p.get("description"):
                        line += f" — {p['description']}"
                    prompt_lines.append(line)
                    args = p.get("arguments") or []
                    if args:
                        arg_names = ", ".join(a.get("name", "") for a in args if a.get("name"))
                        if arg_names:
                            prompt_lines.append(f"    args: {arg_names}")
                conn_section.append("\n".join(prompt_lines))

            sections.append("\n".join(conn_section))
            continue

        # ── SQL catalogs ─────────────────────────────────────────────────
        if not catalog.get("schemas"):
            continue

        conn_section = [f"\n--- Data Source: {conn['name']} ({conn['conn_type']}) ---"]
        conn_section.append(f"Connection ID: {conn['id']}")
        conn_section.append(f"Data proxy base URL: {_data_base_url()}/data/{conn['id']}")

        # Connection-level description and hints from the script module
        if catalog.get("description"):
            conn_section.append(f"Description: {catalog['description']}")
        if catalog.get("ai_hints"):
            hint_lines = ["Connection-level hints:"]
            for hint in catalog["ai_hints"]:
                hint_lines.append(f"  - {hint}")
            conn_section.append("\n".join(hint_lines))

        has_any_access = False

        # If selected_tables specifies specific tables for this connection, filter to those
        allowed_tables = None
        if selected_tables and str(conn["id"]) in selected_tables:
            allowed_tables = selected_tables[str(conn["id"])]

        # Index joins by (left_schema, left_table) so we can attach a
        # "Joined fields" block to each table's section below.
        joins_by_left: dict[tuple[str, str], list[dict]] = {}
        for j in catalog.get("joins", []) or []:
            if not j.get("enabled", True):
                continue
            # AI consumes joins as dotted refs (`?fields=relation.col`); only
            # to_one relationships collapse to a single value. to_many lives
            # in the catalog for the future related-collection picker.
            if j.get("cardinality", "to_one") != "to_one":
                continue
            joins_by_left.setdefault(
                (j["left_schema"], j["left_table"]), []
            ).append(j)

        # Index right-side tables by (schema, table) for permission/visibility
        # lookups when emitting joined-field metadata.
        tables_by_qualified: dict[tuple[str, str], dict] = {}
        for s in catalog.get("schemas", []):
            for t in s.get("tables", []):
                tables_by_qualified[(s["name"], t["name"])] = t

        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                # Skip tables not in the selected list for this connection
                if allowed_tables is not None and table["name"] not in allowed_tables:
                    continue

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

                # Per-table base URL — used below for the join-usage example.
                # No longer emitted per-table; endpoint shape is documented
                # once in the DATA API CONTRACT block at the top.
                base = f"{_data_base_url()}/data/{conn['id']}/{schema['name']}/{table['name']}"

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

                # ── Joined fields (one hop) ──────────────────────────────
                # Surface relations the AI can request via ?fields= without
                # writing client-side joins. Right table must also be readable
                # under the effective permission set (creator ∩ target).
                applicable_joins = joins_by_left.get((schema["name"], table["name"]), [])
                joined_blocks: list[str] = []
                for j in applicable_joins:
                    right = tables_by_qualified.get((j["right_schema"], j["right_table"]))
                    if not right:
                        continue
                    right_perms = right.get("permissions", {})
                    if not _role_can(right_perms, creator_role_names)["read"]:
                        continue
                    if target_role_names and not _role_can(right_perms, target_role_names)["read"]:
                        continue
                    right_visible = []
                    for rf in right.get("fields", []):
                        if not _field_visible_for(rf, creator_role_names):
                            continue
                        if target_role_names and not _field_visible_for(rf, target_role_names):
                            continue
                        right_visible.append(rf)
                    if not right_visible:
                        continue
                    line = (f"      {j['label']}.* → {j['right_schema']}.{j['right_table']} "
                            f"(via {j['left_column']} → {j['right_column']})")
                    field_blob = ", ".join(f"{rf['name']}" for rf in right_visible)
                    joined_blocks.append(line + f"\n        Visible: {field_blob}")
                if joined_blocks:
                    conn_section.append(
                        "    Joined fields (one hop, server resolves automatically):\n"
                        + "\n".join(joined_blocks)
                        + "\n      Usage: include dotted refs in ?fields= — e.g. "
                          f"GET {base}?fields=" + ",".join(
                            [f["name"] for f in visible[:2] if f.get("source") != "annotation"]
                            + [f"{applicable_joins[0]['label']}.<field>"]
                          )
                    )

                ann_fields = [f for f in visible if f.get("source") == "annotation"]
                if ann_fields:
                    conn_section.append(f"    NOTE: Annotation fields are always writable for any user who can read the table. "
                                        f"Send a PUT with annotation fields to update them — no update permission required.")

                # Surface AI hints from the script module to guide page generation
                if table.get("ai_hints"):
                    hint_lines = ["    AI Hints:"]
                    for hint in table["ai_hints"]:
                        hint_lines.append(f"      - {hint}")
                    conn_section.append("\n".join(hint_lines))

        if has_any_access:
            sections.append("\n".join(conn_section))

    sections.append("\nThe server enforces permissions — only request operations the user's role allows.")

    # ── Person-reference resolution ─────────────────────────────────────────
    # Only emit this guidance when a Team Directory connection is actually
    # attached to the page. For tenants without it, this block is dead
    # weight on every prompt.
    has_team_directory = any(
        (c["name"] or "").strip().lower() == "team directory"
        for c in connections
    )
    if has_team_directory:
        sections.append(
            "\n--- Resolving person references ---\n"
            "The Team Directory connection exposes a curated, read-only view of "
            "internal users (team_directory.users with columns id, display_name, "
            "email, active). Use it to resolve any field that references a person — "
            "assignee_id, owner_id, created_by, modified_by, user_id, etc. — by "
            "LEFT JOINing against team_directory.users.id and displaying "
            "display_name instead of the raw uuid.\n"
            "\n"
            "  SELECT i.*, u.display_name AS assignee_name\n"
            "  FROM module_cj_projects.items i\n"
            "  LEFT JOIN team_directory.users u ON u.id = i.assignee_id\n"
            "\n"
            "LEFT JOIN (not INNER): person-reference fields are usually nullable. "
            "Render \"Unassigned\" when display_name is null."
        )

    # ── Branding context ────────────────────────────────────────────────────
    branding = await pool.fetchrow("SELECT * FROM branding ORDER BY created_at LIMIT 1")
    if branding:
        brand_lines = ["\n--- Branding & Theming ---"]
        brand_lines.append("The page runs inside an iframe that has CSS custom properties (variables) pre-injected.")
        brand_lines.append("You MUST use these variables for all colors and styling instead of hardcoded values:")
        brand_lines.append(f"  --brand-primary: {branding['color_primary'] or '#2563eb'}  (buttons, links, active states, accents)")
        brand_lines.append(f"  --brand-secondary: {branding['color_secondary'] or '#7c3aed'}  (secondary accents, badges, tags)")
        brand_lines.append(f"  --brand-bg: {branding['color_background'] or '#0f172a'}  (page background)")
        brand_lines.append(f"  --brand-surface: {branding['color_surface'] or '#1e293b'}  (cards, panels, inputs, elevated areas)")
        brand_lines.append(f"  --brand-border: derived  (borders, dividers — slightly lighter than surface)")
        brand_lines.append(f"  --brand-text: {branding['color_text'] or '#f1f5f9'}  (primary text color)")
        brand_lines.append(f"  --brand-text-secondary: {branding['color_text_secondary'] or '#94a3b8'}  (muted/caption text)")
        brand_lines.append(f"  --brand-text-on-primary: auto-derived  (text on primary-colored buttons — white or black based on luminance)")
        brand_lines.append(f"  --brand-radius: {dict(sharp='2px', medium='6px', rounded='12px', pill='9999px').get(branding['border_radius'] or 'medium', '6px')}  (border-radius for buttons, cards, inputs)")
        if branding['font_heading']:
            brand_lines.append(f"  --brand-font-heading: \"{branding['font_heading']}\", system-ui, sans-serif")
        if branding['font_body']:
            brand_lines.append(f"  --brand-font-body: \"{branding['font_body']}\", system-ui, sans-serif")
        brand_lines.append("\nUSAGE RULES:")
        brand_lines.append("- Use the var(--brand-*) tokens above for all color, radius, and font choices — never hardcode.")
        brand_lines.append("- var(--brand-primary) for primaries; var(--brand-text-on-primary) for text on primary-colored surfaces.")
        brand_lines.append("- Tailwind utilities are fine for layout/spacing; only colors/radius/fonts need the brand vars.")
        brand_lines.append("- Hover states: color-mix(in srgb, var(--brand-primary) 80%, white 20%).")
        if branding['app_name']:
            brand_lines.append(f"- The application is branded as \"{branding['app_name']}\"")
        if branding['logo_url']:
            brand_lines.append("- The tenant logo is available at: /branding/logo")
            brand_lines.append("  Use <img src=\"/branding/logo\"> when a logo is appropriate (headers, nav bars, login screens)")
        if branding['icon_url']:
            brand_lines.append("- The tenant icon/favicon is available at: /branding/icon")
            brand_lines.append("  Use <img src=\"/branding/icon\"> for small branding touches (tab headers, compact nav)")
        sections.append("\n".join(brand_lines))

    # ── Website context ─────────────────────────────────────────────────────
    # If this page belongs to a website, surface its id so forms and queries
    # can scope writes/reads to that site when the target table has a
    # website_id column.
    page_code = ""
    available_media_ids = set()
    if page_id:
        page_row = await pool.fetchrow(
            "SELECT website_id, code, available_media FROM pages WHERE id = $1", page_id
        )
        if page_row and page_row["code"]:
            page_code = page_row["code"]
        if page_row and page_row["available_media"]:
            import json as _json
            raw = page_row["available_media"]
            ids = _json.loads(raw) if isinstance(raw, str) else raw
            available_media_ids = set(ids) if isinstance(ids, list) else set()
        if page_row and page_row["website_id"]:
            wid = str(page_row["website_id"])
            site_lines = [
                "\n--- Website Context ---",
                f"This page belongs to website_id: {wid}",
                "USAGE RULES:",
                f"- When POSTing to any data table that has a website_id column, include \"website_id\": \"{wid}\" in the request body.",
                f"- When reading/filtering data from tables that have a website_id column, filter by website_id = '{wid}' so records from other sites on the same tenant don't leak in.",
                "- The server will also auto-inject website_id on writes as a safety net, but you should still send it explicitly so the generated code is readable and correct.",
            ]
            sections.append("\n".join(site_lines))

    # ── Media context ─────────────────────────────────────────────────────
    # Two scopes only — never the full library:
    #   1. Images already placed in the page code (keep them intact).
    #   2. Images attached to this page via `available_media` but NOT yet placed
    #      — these are available for use ONLY when the user explicitly asks.
    # Surfacing the full library causes the model to invent <img> tags the user
    # never asked for.
    media_rows = await pool.fetch(
        "SELECT id, name, mime_type FROM media WHERE deleted_at IS NULL ORDER BY name"
    )
    placed = []
    available_not_placed = []
    for m in media_rows or []:
        mid = str(m["id"])
        in_code = bool(page_code) and mid in page_code
        attached = mid in available_media_ids
        if in_code:
            placed.append(m)
        elif attached:
            available_not_placed.append(m)

    media_section_lines = ["\n--- Media ---"]
    if placed:
        media_section_lines.append("\nImages CURRENTLY PLACED on this page (leave these alone unless the user asks to change or remove them):")
        for m in placed:
            media_section_lines.append(f"  /media/{m['id']}  — \"{m['name']}\" ({m['mime_type']})")
    if available_not_placed:
        media_section_lines.append(
            "\nImages ATTACHED to this page but NOT yet placed. Use these ONLY if the user's current request explicitly asks for an image, a specific filename, or obviously refers to one of these assets. Never insert them on your own initiative:"
        )
        for m in available_not_placed:
            media_section_lines.append(f"  /media/{m['id']}  — \"{m['name']}\" ({m['mime_type']})")
    if not placed and not available_not_placed:
        media_section_lines.append(
            "\nThis page has no images placed and none attached. Do NOT invent or reference any /media/... URLs. "
            "If the user wants imagery, they must first upload it and attach it via the Media panel."
        )
    media_section_lines.append(
        "\nHARD RULES:\n"
        "- NEVER fabricate a /media/<uuid> URL. Only use IDs listed above.\n"
        "- NEVER insert an attached-but-not-placed image unless the user's request clearly asks for it.\n"
        "- If the user wants an image you don't see listed, tell them to upload it via the Media panel."
    )
    sections.append("\n".join(media_section_lines))

    return "\n\n".join(sections)
