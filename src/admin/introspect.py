import asyncpg
import importlib
import json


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
    """Connect to a Postgres database and return the full schema hierarchy as a dict."""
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
                WHERE t.table_type = 'BASE TABLE'
                  AND c.table_schema = $1
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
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
                WHERE t.table_type = 'BASE TABLE'
                  AND c.table_schema NOT IN ('pg_catalog', 'information_schema')
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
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

        # Convert to list structure
        catalog = {
            "schemas": [
                {
                    "name": s["name"],
                    "tables": list(s["tables"].values()),
                }
                for s in schemas.values()
            ]
        }

        return catalog

    finally:
        if use_tenant_pool:
            await pool.release(conn)
        else:
            await conn.close()


INTROSPECTORS = {
    "postgres": introspect_postgres,
    "script": introspect_script,
}


async def introspect_connection(conn_type: str, config: dict) -> dict:
    handler = INTROSPECTORS.get(conn_type)
    if not handler:
        raise ValueError(f"Introspection not supported for connection type: {conn_type}")
    return await handler(config)
