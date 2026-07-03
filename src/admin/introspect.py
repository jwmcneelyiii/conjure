import asyncpg
import httpx
import importlib
import json
import xml.etree.ElementTree as ET


async def introspect_script(config: dict) -> dict:
    """Introspect a script connection by calling its list function and inferring schema.

    If the module declares a _tables dict, uses that for multi-table introspection
    with explicit field definitions, CRUD capabilities, and AI hints.

    Otherwise falls back to auto-discovery: calls list_all(), infers fields from
    the first row, and discovers CRUD functions by naming convention.
    """
    module_path = config["module"]
    mod = importlib.import_module(module_path)

    # Pick up optional _meta from the module for AI frontend hints
    meta = getattr(mod, "_meta", None)

    # ── Multi-table introspection via _tables ──
    tables_def = getattr(mod, "_tables", None)
    if tables_def:
        tables = []
        for table_name, tdef in tables_def.items():
            fields = []
            for f in tdef.get("fields", []):
                fields.append({
                    "name": f["name"],
                    "data_type": f.get("data_type", "text"),
                    "nullable": f.get("nullable", True),
                    "default": f.get("default"),
                    "description": f.get("description", ""),
                    "visibility": f.get("visibility", {}),
                })

            field_names = [f["name"] for f in fields]
            row_key = "id" if "id" in field_names else None

            table = {
                "name": table_name,
                "description": tdef.get("description", ""),
                "permissions": {},
                "row_key": row_key,
                "can_create": tdef.get("can_create", False),
                "can_update": tdef.get("can_update", False),
                "can_delete": tdef.get("can_delete", False),
                "fields": fields,
            }
            if tdef.get("ai_hints"):
                table["ai_hints"] = tdef["ai_hints"]
            tables.append(table)

        schema_name = module_path.rsplit(".", 1)[-1]
        result = {"schemas": [{"name": schema_name, "tables": tables}]}
        if meta:
            result["description"] = meta.get("description", "")
            if meta.get("hints"):
                result["ai_hints"] = list(meta["hints"])

        # Allow modules to contribute dynamic hints (e.g. config from DB)
        get_dynamic = getattr(mod, "_get_dynamic_hints", None)
        if get_dynamic:
            import asyncio, inspect
            dynamic = await get_dynamic() if inspect.iscoroutinefunction(get_dynamic) else get_dynamic()
            if dynamic:
                result.setdefault("ai_hints", []).extend(dynamic)

        return result

    # ── Single-table fallback (auto-discovery) ──
    func_name = config.get("function", "list_all")
    func = getattr(mod, func_name)
    rows = func()

    if not rows:
        return {"schemas": []}

    # Auto-discover CRUD functions from the module
    import inspect
    members = {name: obj for name, obj in inspect.getmembers(mod) if callable(obj)}
    can_create = any(name.startswith("create_") for name in members)
    can_update = any(name.startswith("update_") for name in members)
    can_delete = any(name.startswith("delete_") for name in members)

    # Infer field types from the first row
    type_map = {str: "text", int: "integer", float: "numeric", bool: "boolean"}
    fields = []
    for key, value in rows[0].items():
        fields.append({
            "name": key,
            "data_type": type_map.get(type(value), "text"),
            "nullable": True,
            "default": None,
            "description": "",
            "visibility": {},
        })

    # Derive table name from module name (e.g. src.scripts.tenants -> tenants)
    table_name = module_path.rsplit(".", 1)[-1]

    # Auto-detect row key from common ID field names
    field_names = [f["name"] for f in fields]
    row_key = None
    for candidate in ["id", "Id", "ID"]:
        if candidate in field_names:
            row_key = candidate
            break

    table_def = {
        "name": table_name,
        "description": meta.get("description", "") if meta else "",
        "permissions": {},
        "row_key": row_key,
        "can_create": can_create,
        "can_update": can_update,
        "can_delete": can_delete,
        "fields": fields,
    }
    if meta and meta.get("hints"):
        table_def["ai_hints"] = meta["hints"]

    result = {
        "schemas": [{
            "name": "default",
            "tables": [table_def],
        }]
    }
    if meta:
        result["description"] = meta.get("description", "")
    return result


async def introspect_postgres(config: dict) -> dict:
    """Connect to a Postgres database and return the full schema hierarchy as a dict.

    The returned catalog also includes a top-level `joins` list — one-hop
    relationships discovered between tables. Each join binds a column on a
    LEFT table to a column on a RIGHT table, with a `label` used as the
    relation name in dotted field references (e.g. `customer.name` looks up
    the join with label='customer' on the parent table).

    Discovery sources (in priority order):
      1. Real Postgres foreign-key constraints (information_schema).
      2. Name-pattern matches: `<x>_id` or `id_<x>` columns paired with a
         table named `<x>` (or `<x>s`) that has an `id` column.

    Pattern matches are skipped if a real FK already covers the same column.
    """
    use_tenant_pool = config.get("_system", False)
    if use_tenant_pool:
        from src.db import get_conjure_pool
        pool = await get_conjure_pool()
        conn = await pool.acquire()
    else:
        conn = await asyncpg.connect(
            host=config["host"],
            port=config.get("port", 5432),
            database=config["database"],
            user=config["username"],
            password=config["password"],
            ssl="require",
        )

    try:
        schema_filter = config.get("schema", "").strip()
        if schema_filter:
            rows = await conn.fetch("""
                SELECT
                    c.table_schema,
                    c.table_name,
                    c.column_name,
                    c.data_type,
                    c.is_nullable,
                    c.column_default
                FROM information_schema.columns c
                JOIN information_schema.tables t
                    ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                WHERE t.table_type IN ('BASE TABLE', 'VIEW')
                  AND c.table_schema = $1
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
            """, schema_filter)
            fk_rows = await conn.fetch("""
                SELECT
                    tc.table_schema  AS left_schema,
                    tc.table_name    AS left_table,
                    kcu.column_name  AS left_column,
                    ccu.table_schema AS right_schema,
                    ccu.table_name   AS right_table,
                    ccu.column_name  AS right_column
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON kcu.constraint_name = tc.constraint_name
                   AND kcu.table_schema = tc.table_schema
                JOIN information_schema.constraint_column_usage ccu
                    ON ccu.constraint_name = tc.constraint_name
                   AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema = $1
            """, schema_filter)
        else:
            rows = await conn.fetch("""
                SELECT
                    c.table_schema,
                    c.table_name,
                    c.column_name,
                    c.data_type,
                    c.is_nullable,
                    c.column_default
                FROM information_schema.columns c
                JOIN information_schema.tables t
                    ON t.table_schema = c.table_schema AND t.table_name = c.table_name
                WHERE t.table_type IN ('BASE TABLE', 'VIEW')
                  AND c.table_schema NOT IN ('pg_catalog', 'information_schema')
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
            """)
            fk_rows = await conn.fetch("""
                SELECT
                    tc.table_schema  AS left_schema,
                    tc.table_name    AS left_table,
                    kcu.column_name  AS left_column,
                    ccu.table_schema AS right_schema,
                    ccu.table_name   AS right_table,
                    ccu.column_name  AS right_column
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON kcu.constraint_name = tc.constraint_name
                   AND kcu.table_schema = tc.table_schema
                JOIN information_schema.constraint_column_usage ccu
                    ON ccu.constraint_name = tc.constraint_name
                   AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY'
                  AND tc.table_schema NOT IN ('pg_catalog', 'information_schema')
            """)

        schemas = {}
        for row in rows:
            schema_name = row["table_schema"]
            table_name = row["table_name"]

            if schema_name not in schemas:
                schemas[schema_name] = {"name": schema_name, "tables": {}}

            tables = schemas[schema_name]["tables"]
            if table_name not in tables:
                tables[table_name] = {
                    "name": table_name,
                    "description": "",
                    "permissions": {},
                    "fields": [],
                }

            tables[table_name]["fields"].append({
                "name": row["column_name"],
                "data_type": row["data_type"],
                "nullable": row["is_nullable"] == "YES",
                "default": row["column_default"],
                "description": "",
                "visibility": {},
            })

        # Auto-detect row_key from common ID column names
        for s in schemas.values():
            for t in s["tables"].values():
                field_names = [f["name"] for f in t["fields"]]
                for candidate in ("id", "Id", "ID"):
                    if candidate in field_names:
                        t["row_key"] = candidate
                        break

        joins = _discover_joins(schemas, fk_rows)

        # Convert to list structure
        catalog = {
            "schemas": [
                {
                    "name": s["name"],
                    "tables": list(s["tables"].values()),
                }
                for s in schemas.values()
            ],
            "joins": joins,
        }

        return catalog

    finally:
        if use_tenant_pool:
            await pool.release(conn)
        else:
            await conn.close()


def _singularize(name: str) -> str:
    """Tiny English plural -> singular heuristic. Sufficient for column-name
    pattern matches: `customers` -> `customer`, `categories` -> `category`,
    `addresses` -> `address`. We only need this to *propose* a label; the
    user can rename in the admin UI."""
    if name.endswith("ies") and len(name) > 3:
        return name[:-3] + "y"
    if name.endswith("ses") or name.endswith("xes") or name.endswith("zes") \
       or name.endswith("ches") or name.endswith("shes"):
        return name[:-2]
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


def _pluralize(name: str) -> str:
    """Mirror of _singularize for label generation on the reverse (to_many)
    side. Already-plural names are returned unchanged."""
    if name.endswith("ies") or name.endswith("ses") or name.endswith("xes") \
       or name.endswith("zes") or name.endswith("ches") or name.endswith("shes"):
        return name
    if name.endswith("s") and not name.endswith("ss"):
        return name
    if name.endswith("y") and len(name) > 1 and name[-2] not in "aeiou":
        return name[:-1] + "ies"
    if name.endswith(("s", "x", "z")) or name.endswith(("ch", "sh")):
        return name + "es"
    return name + "s"


def _build_label(right_table: str, left_column: str, used_labels: set[str]) -> str:
    """Pick a relation label that's unique on the LEFT table.

    Prefers the singular of the right table name. If the column itself encodes
    the relation (e.g. `created_by_user_id` → `created_by`, `manager_id` on
    users → `manager`), preserve the column-derived prefix so two different
    FKs to the same table don't collide.
    """
    base = _singularize(right_table)
    # Column-derived candidate: strip the `_id` suffix or `id_` prefix.
    col_base = None
    if left_column.endswith("_id"):
        col_base = left_column[:-3]
    elif left_column.startswith("id_"):
        col_base = left_column[3:]

    # If the column's prefix differs from the table-derived label, use the
    # column prefix — it's more specific (e.g. created_by_user_id → created_by).
    if col_base and col_base != base and col_base not in used_labels:
        return col_base
    if base not in used_labels:
        return base
    # Fall back to column-derived even if it duplicates a base; numeric-suffix
    # if everything's taken.
    if col_base and col_base not in used_labels:
        return col_base
    candidate = base
    n = 2
    while candidate in used_labels:
        candidate = f"{base}{n}"
        n += 1
    return candidate


def _build_reverse_label(left_table: str, left_column: str, used_labels: set[str]) -> str:
    """Pick a unique label for the reverse (to_many) side of a relationship.

    From `projects` looking back at `tasks.id_project`, the relation reads
    most naturally as plural of the source table — `tasks`. When two FKs
    from the same left table collide (e.g. tasks.id_project + tasks.id_parent_project
    both look back at projects), disambiguate with `_via_<left_column>` so
    the catalog stays unambiguous."""
    base = _pluralize(left_table)
    if base not in used_labels:
        return base
    candidate = f"{base}_via_{left_column}"
    if candidate not in used_labels:
        return candidate
    n = 2
    final = candidate
    while final in used_labels:
        final = f"{candidate}_{n}"
        n += 1
    return final


def _make_join(left_schema: str, left_table: str, left_columns: list[str],
               right_schema: str, right_table: str, right_columns: list[str],
               label: str, discovery: str, cardinality: str) -> dict:
    """Build a canonical join dict. Single-column joins get the legacy scalar
    `left_column` / `right_column` keys populated alongside the arrays so
    older consumers keep working unchanged."""
    return {
        "left_schema":   left_schema,
        "left_table":    left_table,
        "left_column":   left_columns[0] if left_columns else None,
        "left_columns":  list(left_columns),
        "right_schema":  right_schema,
        "right_table":   right_table,
        "right_column":  right_columns[0] if right_columns else None,
        "right_columns": list(right_columns),
        "label":         label,
        "discovery":     discovery,
        "cardinality":   cardinality,
        "enabled":       True,
    }


def _discover_joins(schemas: dict, fk_rows: list) -> list[dict]:
    """Build the catalog `joins` list from real FK constraints + name patterns.

    Each discovered relationship is recorded in BOTH directions:
      - `to_one`  on the FK-bearing side (label = singular of right table)
      - `to_many` on the referenced side (label = plural of left table)

    Only to_one joins resolve in dotted-ref bindings today. The to_many
    entries surface in the relationships UI and capability catalog for
    drill-down / related-list pickers. `discovery` is 'fk' or 'pattern'.
    `enabled` defaults True; the user can disable a noisy pattern-match
    in admin without losing it.
    """
    joins: list[dict] = []
    # (left_schema, left_table, left_column) → True for FK-covered columns,
    # so we don't double-add a pattern join over a real FK.
    fk_covered: set[tuple[str, str, str]] = set()
    # Per-left-table, set of labels already assigned, to keep dotted refs unique.
    labels_per_table: dict[tuple[str, str], set[str]] = {}

    def _record(left_s, left_t, left_c, right_s, right_t, right_c, discovery):
        fwd_used = labels_per_table.setdefault((left_s, left_t), set())
        fwd_label = _build_label(right_t, left_c, fwd_used)
        fwd_used.add(fwd_label)
        joins.append(_make_join(
            left_s, left_t, [left_c], right_s, right_t, [right_c],
            fwd_label, discovery, "to_one",
        ))

        rev_used = labels_per_table.setdefault((right_s, right_t), set())
        rev_label = _build_reverse_label(left_t, left_c, rev_used)
        rev_used.add(rev_label)
        joins.append(_make_join(
            right_s, right_t, [right_c], left_s, left_t, [left_c],
            rev_label, discovery, "to_many",
        ))

    for fk in fk_rows:
        key = (fk["left_schema"], fk["left_table"], fk["left_column"])
        fk_covered.add(key)
        _record(fk["left_schema"],  fk["left_table"],  fk["left_column"],
                fk["right_schema"], fk["right_table"], fk["right_column"],
                "fk")

    # Build a fast lookup: (schema, table_name) and (table_name,) for cross-schema
    # pattern matching. Pattern matches prefer same-schema; cross-schema is allowed
    # when there's exactly one match.
    table_index: dict[str, list[tuple[str, dict]]] = {}
    for s_name, s in schemas.items():
        for t_name, t in s["tables"].items():
            table_index.setdefault(t_name, []).append((s_name, t))

    for s_name, s in schemas.items():
        for t_name, t in s["tables"].items():
            field_names = [f["name"] for f in t["fields"]]
            for col in field_names:
                # Skip if a real FK already covers this column.
                if (s_name, t_name, col) in fk_covered:
                    continue

                base = None
                if col.endswith("_id") and col != "_id":
                    base = col[:-3]
                elif col.startswith("id_") and col != "id_":
                    base = col[3:]
                else:
                    continue
                if not base or base == t_name:
                    # Self-referential `id_id` or odd shapes — skip.
                    continue

                # Try `base`, then plural (`base + 's'`), then `-y` → `-ies`
                # plural (facility → facilities, category → categories).
                # Prefer same-schema.
                candidates: list[tuple[str, dict]] = []
                candidate_names = [base, base + "s"]
                if base.endswith("y") and len(base) > 1:
                    candidate_names.append(base[:-1] + "ies")
                # -es plural: status → statuses, box → boxes, batch → batches.
                if base.endswith(("s", "x", "z", "ch", "sh")):
                    candidate_names.append(base + "es")
                for cand_name in candidate_names:
                    for sch, tbl in table_index.get(cand_name, []):
                        candidates.append((sch, tbl))

                if not candidates:
                    # Compound-name fallback: `status_id` should find
                    # `project_statuses` even though no bare `statuses`
                    # table exists. Accept a table whose name ENDS WITH
                    # `_<candidate>` — but only when the suffix resolves to
                    # exactly ONE table name, so a schema with both
                    # `project_statuses` and `order_statuses` stays quiet
                    # rather than guessing.
                    suffix_names = {
                        name for name in table_index
                        if any(name.endswith("_" + cn) for cn in candidate_names)
                    }
                    if len(suffix_names) == 1:
                        only = next(iter(suffix_names))
                        for sch, tbl in table_index.get(only, []):
                            candidates.append((sch, tbl))

                if not candidates:
                    continue

                # Prefer same-schema matches; if multiple, take the first.
                same_schema = [c for c in candidates if c[0] == s_name]
                pick = same_schema[0] if same_schema else candidates[0]
                target_schema, target_table = pick

                target_field_names = [f["name"] for f in target_table["fields"]]
                if "id" not in target_field_names:
                    continue

                _record(s_name, t_name, col,
                        target_schema, target_table["name"], "id",
                        "pattern")

    return joins


async def introspect_api(config: dict) -> dict:
    """Introspect a REST API by fetching its OpenAPI 3.x spec.

    Looks for the spec at `<base_url>/openapi.json` (FastAPI's default
    location). Walks the paths object, groups them into resources, and
    produces a catalog with one schema named "api" containing one table
    per resource.

    Resource = either:
      * a bare path like `/v1/facilities` (list endpoint), or
      * a bare path + a sibling `<path>/{param}` (list + detail pair).
    Paths with multiple `{param}` segments or `{param}` in the middle
    (sub-resources like `/v1/facilities/{id}/history`) are skipped for now.

    Table names use the full path minus leading slash so the existing
    api.py URL builder with `path_template="/{table}"` produces correct
    URLs without changes — `/v1/facilities` becomes a table named
    `v1/facilities`; detail fetches hit `/v1/facilities/<row_id>`.

    Fields come from the GET 200 response schema with $ref resolution
    into `components.schemas`. Nullable types written as
    `anyOf: [{...}, {type: "null"}]` (FastAPI's idiom) are unwrapped to
    the non-null member.
    """
    base = config["base_url"].rstrip("/")
    spec_url = base + "/openapi.json"

    headers = {"Accept": "application/json"}
    if config.get("api_key_header") and config.get("api_key"):
        headers[config["api_key_header"]] = config["api_key"]
    if config.get("bearer_token"):
        headers["Authorization"] = f"Bearer {config['bearer_token']}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(spec_url, headers=headers)
        if resp.status_code == 404:
            raise ValueError(
                f"No OpenAPI spec found at {spec_url}. API connections "
                "without a spec must be configured manually."
            )
        resp.raise_for_status()
        spec = resp.json()

    if not str(spec.get("openapi", "")).startswith("3."):
        raise ValueError(
            f"OpenAPI 3.x required; got openapi={spec.get('openapi')!r}"
        )

    paths = spec.get("paths", {})
    components_schemas = spec.get("components", {}).get("schemas", {})

    resources: dict[str, dict] = {}
    for path, ops in paths.items():
        if "get" not in ops:
            continue
        segments = [s for s in path.split("/") if s]
        param_idxs = [
            i for i, s in enumerate(segments)
            if s.startswith("{") and s.endswith("}")
        ]

        if not param_idxs:
            # List/index endpoint
            key = "/".join(segments)
            r = resources.setdefault(key, {})
            r["list_op"] = ops["get"]
        elif len(param_idxs) == 1 and param_idxs[0] == len(segments) - 1:
            # Detail endpoint: single {param} at the very end
            key = "/".join(segments[:-1])
            r = resources.setdefault(key, {})
            r["detail_op"] = ops["get"]
            r["row_key"] = segments[-1].strip("{}")
        # else: sub-resource path or unusual shape — skip in this pass

    tables = []
    for key, r in resources.items():
        op = r.get("list_op") or r.get("detail_op")
        if not op:
            continue

        raw_schema = _openapi_extract_response_schema(op)
        if r.get("list_op") and raw_schema.get("type") == "array":
            obj_schema = _openapi_resolve_ref(
                raw_schema.get("items", {}), components_schemas
            )
        else:
            obj_schema = _openapi_resolve_ref(raw_schema, components_schemas)

        fields = _openapi_schema_to_fields(obj_schema, components_schemas)
        if not fields:
            continue

        row_key = r.get("row_key")
        if not row_key and any(f["name"] == "id" for f in fields):
            row_key = "id"

        tables.append({
            # Conjure data router uses "/" as the schema/table separator and
            # FastAPI's {table} param matches a single segment. Replace "/" in
            # the resource key with "_" so the table name is one segment.
            # The original path (used to build upstream API URLs) lives in
            # `path`; the API handler reads it before falling back to the
            # connection-level path_template.
            "name": key.replace("/", "_"),
            "path": "/" + key,
            "description": (op.get("summary") or op.get("description", "")),
            "permissions": {},
            "row_key": row_key or "id",
            "fields": fields,
        })

    return {
        "schemas": [{"name": "api", "tables": tables}],
        "joins": [],
    }


def _openapi_extract_response_schema(op: dict) -> dict:
    """Return the JSON Schema for an operation's 2xx JSON response, or {}."""
    responses = op.get("responses", {})
    for code in ("200", "201", "2XX", "default"):
        if code in responses:
            content = responses[code].get("content", {})
            schema = content.get("application/json", {}).get("schema")
            if schema:
                return schema
    return {}


def _openapi_resolve_ref(schema: dict, components_schemas: dict) -> dict:
    """Resolve `$ref` one level. Returns the original if no ref present,
    or {} if the ref can't be resolved against components.schemas."""
    if not isinstance(schema, dict):
        return {}
    ref = schema.get("$ref")
    if not ref:
        return schema
    if ref.startswith("#/components/schemas/"):
        return components_schemas.get(ref[len("#/components/schemas/"):], {})
    return {}


def _openapi_schema_to_fields(
    schema: dict, components_schemas: dict
) -> list[dict]:
    """Convert an object schema into Conjure field dicts."""
    schema = _openapi_resolve_ref(schema, components_schemas)
    props = schema.get("properties", {})
    if not props:
        return []
    required = set(schema.get("required", []))
    fields = []
    for name, prop in props.items():
        # FastAPI emits nullable types as anyOf:[{...}, {type: "null"}].
        # Unwrap to the non-null member so data_type isn't "text" by default.
        choices = prop.get("anyOf") or prop.get("oneOf")
        if choices:
            non_null = [c for c in choices if c.get("type") != "null"]
            if non_null:
                prop = non_null[0]
        prop = _openapi_resolve_ref(prop, components_schemas)
        fields.append({
            "name": name,
            "data_type": _openapi_type_to_conjure(prop),
            "nullable": name not in required,
            "default": prop.get("default"),
            "description": prop.get("description", ""),
            "visibility": {},
        })
    return fields


def _openapi_type_to_conjure(schema: dict) -> str:
    """Map OpenAPI / JSON-Schema types to the Postgres-flavoured names
    Conjure uses elsewhere in the catalog."""
    t = schema.get("type")
    fmt = schema.get("format", "")
    if t == "integer":
        return "integer"
    if t == "number":
        return "numeric"
    if t == "boolean":
        return "boolean"
    if t == "string":
        if fmt == "date":
            return "date"
        if fmt == "date-time":
            return "timestamp with time zone"
        if fmt == "uuid":
            return "uuid"
        return "text"
    if t in ("array", "object") or "properties" in schema or "$ref" in schema:
        return "jsonb"
    return "text"


async def introspect_mcp(config: dict) -> dict:
    """Introspect an MCP server by opening a Streamable HTTP session and
    calling list_tools / list_resources / list_resource_templates / list_prompts.

    Returns a catalog dict shaped:
      {
        "server_info": {"name": str, "version": str, "protocol": str},
        "tools": [{"name", "description", "input_schema"}],
        "resources": [{"uri", "name", "description", "mime_type"}],
        "resource_templates": [{"uri_template", "name", "description"}],
        "prompts": [{"name", "description", "arguments": [{"name", "required"}]}],
      }
    Each list call is wrapped so a server that does not implement one
    primitive type still produces a usable catalog for the others.
    """
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    url = config["url"]
    headers = {}
    if config.get("auth_token"):
        headers["Authorization"] = f"Bearer {config['auth_token']}"

    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()

            async def _safe(coro, fallback):
                try:
                    return await coro
                except Exception:
                    return fallback

            tools_resp = await _safe(session.list_tools(), None)
            resources_resp = await _safe(session.list_resources(), None)
            templates_resp = await _safe(session.list_resource_templates(), None)
            prompts_resp = await _safe(session.list_prompts(), None)

    # `permissions` on every item starts empty (default-deny). Runtime
    # enforcement at tool-invoke / resource-read time consults this map and
    # refuses if the caller's role isn't explicitly allowed. The introspect
    # endpoint's merge logic preserves user-edited permissions across
    # re-introspects (see admin/router.py).
    tools = [
        {
            "name": t.name,
            "description": t.description or "",
            "input_schema": t.inputSchema or {},
            "permissions": {},
        }
        for t in (tools_resp.tools if tools_resp else [])
    ]
    resources = [
        {
            "uri": str(r.uri),
            "name": r.name,
            "description": r.description or "",
            "mime_type": r.mimeType or "",
            "permissions": {},
        }
        for r in (resources_resp.resources if resources_resp else [])
    ]
    resource_templates = [
        {
            "uri_template": t.uriTemplate,
            "name": t.name,
            "description": t.description or "",
            "permissions": {},
        }
        for t in (templates_resp.resourceTemplates if templates_resp else [])
    ]
    prompts = [
        {
            "name": p.name,
            "description": p.description or "",
            "arguments": [
                {"name": a.name, "description": a.description or "", "required": bool(a.required)}
                for a in (p.arguments or [])
            ],
            "permissions": {},
        }
        for p in (prompts_resp.prompts if prompts_resp else [])
    ]

    return {
        "server_info": {
            "name": init.serverInfo.name,
            "version": init.serverInfo.version,
            "protocol": init.protocolVersion,
        },
        "tools": tools,
        "resources": resources,
        "resource_templates": resource_templates,
        "prompts": prompts,
    }


# ---------------------------------------------------------------------------
# OData (EDMX $metadata) introspection
# ---------------------------------------------------------------------------

# EDM primitive type -> Conjure friendly data_type. Anything unmapped falls
# back to the lowercased last segment of the EDM name (so `Edm.Geography`
# becomes "geography" rather than vanishing).
_EDM_TYPE_MAP = {
    "Edm.String": "text",
    "Edm.Boolean": "boolean",
    "Edm.Byte": "integer",
    "Edm.SByte": "integer",
    "Edm.Int16": "integer",
    "Edm.Int32": "integer",
    "Edm.Int64": "integer",
    "Edm.Decimal": "number",
    "Edm.Double": "number",
    "Edm.Single": "number",
    "Edm.Date": "date",
    "Edm.DateTime": "timestamp",
    "Edm.DateTimeOffset": "timestamp",
    "Edm.TimeOfDay": "time",
    "Edm.Duration": "text",
    "Edm.Guid": "uuid",
    "Edm.Binary": "binary",
}


def _odata_local(tag: str) -> str:
    """Strip the XML namespace from an ElementTree tag. EDMX namespace URIs
    differ across OData v2/v3/v4, but local element names (EntityType,
    Property, NavigationProperty, EntitySet, ...) are stable, so we match on
    those and stay version-tolerant."""
    return tag.rsplit("}", 1)[-1]


def _odata_findall(elem, local_name: str):
    """Direct children of `elem` whose local tag == local_name."""
    return [c for c in elem if _odata_local(c.tag) == local_name]


def _odata_map_type(edm_type: str) -> str:
    if edm_type in _EDM_TYPE_MAP:
        return _EDM_TYPE_MAP[edm_type]
    # e.g. "Edm.GeographyPoint" -> "geographypoint"; a collection-valued
    # structural property "Collection(Edm.String)" -> "text".
    inner = _odata_unwrap_collection(edm_type)[0]
    return _EDM_TYPE_MAP.get(inner, inner.rsplit(".", 1)[-1].lower())


def _odata_unwrap_collection(type_attr: str) -> tuple[str, bool]:
    """`Collection(NS.Order)` -> ("NS.Order", True); `NS.Order` -> ("NS.Order", False)."""
    t = (type_attr or "").strip()
    if t.startswith("Collection(") and t.endswith(")"):
        return t[len("Collection("):-1], True
    return t, False


async def introspect_odata(config: dict) -> dict:
    """Introspect an OData service from its `$metadata` (EDMX) document.

    Produces the same catalog shape as `introspect_postgres`: one schema
    whose tables are the service's EntitySets, plus a bidirectional `joins`
    list (the relational matrix) derived from EntityType NavigationProperties.

    Relationship discovery is authoritative, not heuristic: cardinality comes
    straight off the navigation `Type` (`Collection(...)` => to_many) and the
    column mapping from its `<ReferentialConstraint>` children, so joins are
    tagged `discovery="navigation"`. A navigation property with no referential
    constraint (no surfaced scalar FK — traversable only via `$expand`) is
    still recorded so it shows in the matrix, but `enabled=False` and
    `expand_only=True`, with empty column lists, because it can't back a
    scalar dotted-ref binding.
    """
    service_url = config["service_url"].rstrip("/")
    metadata_url = service_url + "/$metadata"

    headers = {"Accept": "application/xml"}
    if config.get("bearer_token"):
        headers["Authorization"] = f"Bearer {config['bearer_token']}"
    elif config.get("username"):
        # httpx handles the base64 encoding when we pass auth=, but building it
        # explicitly keeps the single-request path simple and avoids a second
        # client kwarg branch.
        import base64
        raw = f"{config['username']}:{config.get('password', '')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()

    verify_ssl = str(config.get("verify_ssl", "true")).lower() != "false"

    async with httpx.AsyncClient(timeout=30.0, verify=verify_ssl,
                                 follow_redirects=True) as client:
        resp = await client.get(metadata_url, headers=headers)
        if resp.status_code in (401, 403):
            raise ValueError(
                f"Authentication failed ({resp.status_code}) fetching {metadata_url}. "
                "Check the username/password or bearer token. For FileMaker, the "
                "account also needs the 'Access via OData' (fmodata) extended privilege."
            )
        if resp.status_code == 404:
            raise ValueError(
                f"No metadata found at {metadata_url}. Confirm the Service URL "
                "points at the OData service root."
            )
        resp.raise_for_status()
        body = resp.text

    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ValueError(f"OData $metadata was not valid XML: {e}")

    # Walk into <edmx:DataServices> and collect every <Schema>. We match on
    # local names so this works regardless of the EDMX namespace version.
    schemas_xml = []
    for ds in root.iter():
        if _odata_local(ds.tag) == "Schema":
            schemas_xml.append(ds)
    if not schemas_xml:
        raise ValueError("OData $metadata contained no <Schema> elements.")

    # Pass 1: index every EntityType (by fully-qualified name) and every
    # EntitySet (table) across all schemas.
    entity_types: dict[str, dict] = {}
    # set name -> {"type": qualified entity-type name, "bindings": {nav path: target set}}
    entity_sets: dict[str, dict] = {}
    for schema in schemas_xml:
        ns = schema.get("Namespace", "")
        for et in _odata_findall(schema, "EntityType"):
            name = et.get("Name")
            qualified = f"{ns}.{name}" if ns else name
            key_cols = [
                pr.get("Name")
                for kf in _odata_findall(et, "Key")
                for pr in _odata_findall(kf, "PropertyRef")
            ]
            props = []
            for p in _odata_findall(et, "Property"):
                props.append({
                    "name": p.get("Name"),
                    "data_type": _odata_map_type(p.get("Type", "")),
                    "nullable": (p.get("Nullable", "true").lower() != "false"),
                    "default": p.get("DefaultValue"),
                    "description": "",
                    "visibility": {},
                })
            navs = []
            for n in _odata_findall(et, "NavigationProperty"):
                target_q, is_collection = _odata_unwrap_collection(n.get("Type", ""))
                constraints = [
                    (rc.get("Property"), rc.get("ReferencedProperty"))
                    for rc in _odata_findall(n, "ReferentialConstraint")
                ]
                navs.append({
                    "name": n.get("Name"),
                    "target": target_q,
                    "is_collection": is_collection,
                    "partner": n.get("Partner"),
                    "constraints": constraints,
                })
            entity_types[qualified] = {
                "key_cols": key_cols,
                "props": props,
                "navs": navs,
            }
        for container in _odata_findall(schema, "EntityContainer"):
            for es in _odata_findall(container, "EntitySet"):
                bindings = {
                    npb.get("Path"): npb.get("Target")
                    for npb in _odata_findall(es, "NavigationPropertyBinding")
                }
                entity_sets[es.get("Name")] = {
                    "type": es.get("EntityType"),
                    "bindings": bindings,
                }

    if not entity_sets:
        raise ValueError(
            "OData service exposes no EntitySets — nothing to surface as tables."
        )

    # Map an entity-type's qualified name to the EntitySet that exposes it, so
    # navigation targets (typed by EntityType) resolve to table (EntitySet)
    # names. First set wins if a type is exposed more than once. This is the
    # fallback; a NavigationPropertyBinding on the set is preferred when present.
    type_to_set: dict[str, str] = {}
    for set_name, sinfo in entity_sets.items():
        type_to_set.setdefault(sinfo["type"], set_name)

    # Pass 2: build tables (one per EntitySet).
    tables = []
    for set_name, sinfo in entity_sets.items():
        et = entity_types.get(sinfo["type"])
        if not et:
            continue
        key_cols = et["key_cols"]
        table = {
            "name": set_name,
            "description": "",
            "permissions": {},
            "row_key": key_cols[0] if key_cols else "id",
            "fields": [dict(f) for f in et["props"]],
        }
        if len(key_cols) > 1:
            # Composite key: keep the full list so the data handler can build
            # `Set(key1=...,key2=...)` URLs. row_key stays single for legacy
            # consumers that assume one.
            table["key_columns"] = key_cols
        tables.append(table)

    # Pass 3: relational matrix. For each *to_one* navigation property (the
    # dependent → principal side, which is where a scalar FK lives) resolve the
    # column mapping in three tiers and emit the relationship in BOTH directions
    # (to_one + to_many), reusing the bidirectional convention from
    # _discover_joins. We track the reverse (target-type, partner-name) pairs we
    # cover so the matching collection nav on the other entity isn't re-emitted.
    #
    #   Tier 1 (discovery="navigation"):          <ReferentialConstraint> present
    #                                             → authoritative column mapping.
    #   Tier 2 (discovery="navigation_inferred"): no constraint, but the
    #                                             principal's key column name(s)
    #                                             also exist as scalar properties
    #                                             on the dependent entity → infer.
    #   Tier 3 (expand_only, enabled=False):      no constraint and not inferable
    #                                             → real relationship, no scalar
    #                                             binding; shown but disabled.
    joins: list[dict] = []
    labels_per_table: dict[str, set[str]] = {}
    covered_reverse: set[tuple[str, str]] = set()

    def _uniq_label(set_name: str, preferred: str, fallback) -> str:
        used = labels_per_table.setdefault(set_name, set())
        label = preferred if preferred and preferred not in used else fallback()
        n, base = 2, label
        while label in used:
            label = f"{base}{n}"
            n += 1
        used.add(label)
        return label

    def _resolve_to_set(set_name: str, nav: dict) -> str | None:
        """Bind a navigation property to its target EntitySet — prefer the
        set's NavigationPropertyBinding, fall back to type→set."""
        binding = entity_sets[set_name]["bindings"].get(nav["name"])
        return binding or type_to_set.get(nav["target"])

    for set_name, sinfo in entity_sets.items():
        et = entity_types.get(sinfo["type"])
        if not et:
            continue
        dep_fields = {f["name"] for f in et["props"]}
        for nav in et["navs"]:
            if nav["is_collection"]:
                continue  # handle the relationship from its to_one side
            target_set = _resolve_to_set(set_name, nav)
            if not target_set or target_set not in entity_sets:
                continue

            # Tier 1: authoritative referential constraint.
            left_cols = [c[0] for c in nav["constraints"] if c[0]]
            right_cols = [c[1] for c in nav["constraints"] if c[1]]
            discovery = "navigation"
            if not (left_cols and len(left_cols) == len(right_cols)):
                # Tier 2: infer from the principal's key columns appearing as
                # scalar properties on the dependent entity.
                principal_keys = entity_types.get(
                    entity_sets[target_set]["type"], {}).get("key_cols", [])
                if principal_keys and all(k in dep_fields for k in principal_keys):
                    is_self_identity = (
                        target_set == set_name and principal_keys == et["key_cols"]
                    )
                    if not is_self_identity:
                        left_cols = list(principal_keys)
                        right_cols = list(principal_keys)
                        discovery = "navigation_inferred"

            if not left_cols:
                # Tier 3: real relationship, no derivable scalar binding.
                label = _uniq_label(set_name, nav["name"], lambda: nav["name"])
                j = _make_join(
                    "odata", set_name, [], "odata", target_set, [],
                    label, "navigation",
                    "to_one",
                )
                j["enabled"] = False
                j["expand_only"] = True
                joins.append(j)
                continue

            # Forward (to_one): dependent set → principal set.
            fwd_label = _uniq_label(
                set_name, nav["name"],
                lambda: _build_label(target_set, left_cols[0], labels_per_table[set_name]),
            )
            joins.append(_make_join(
                "odata", set_name, left_cols,
                "odata", target_set, right_cols,
                fwd_label, discovery, "to_one",
            ))
            # Reverse (to_many): principal set → dependent set. Label from the
            # partner nav name when the metadata supplies one.
            rev_label = _uniq_label(
                target_set, nav["partner"],
                lambda: _build_reverse_label(set_name, left_cols[0], labels_per_table[target_set]),
            )
            joins.append(_make_join(
                "odata", target_set, right_cols,
                "odata", set_name, left_cols,
                rev_label, discovery, "to_many",
            ))
            if nav["partner"]:
                covered_reverse.add((nav["target"], nav["partner"]))

    # Pass 4: collection navigations whose to_one partner we did NOT emit above
    # (true many-to-many links, or one-sided collections). Record them
    # expand_only so the matrix is complete without claiming a scalar binding.
    for set_name, sinfo in entity_sets.items():
        et = entity_types.get(sinfo["type"])
        if not et:
            continue
        type_q = sinfo["type"]
        for nav in et["navs"]:
            if not nav["is_collection"]:
                continue
            if (type_q, nav["name"]) in covered_reverse:
                continue
            target_set = _resolve_to_set(set_name, nav)
            if not target_set or target_set not in entity_sets:
                continue
            label = _uniq_label(set_name, nav["name"], lambda: nav["name"])
            j = _make_join(
                "odata", set_name, [], "odata", target_set, [],
                label, "navigation", "to_many",
            )
            j["enabled"] = False
            j["expand_only"] = True
            joins.append(j)

    return {
        "schemas": [{"name": "odata", "tables": tables}],
        "joins": joins,
    }


INTROSPECTORS = {
    "postgres": introspect_postgres,
    "script": introspect_script,
    "api": introspect_api,
    "mcp": introspect_mcp,
    "odata": introspect_odata,
}


async def introspect_connection(conn_type: str, config: dict) -> dict:
    handler = INTROSPECTORS.get(conn_type)
    if not handler:
        raise ValueError(f"Introspection not supported for connection type: {conn_type}")
    return await handler(config)
