import asyncpg
import json


async def introspect_postgres(config: dict) -> dict:
    """Connect to a Postgres database and return the full schema hierarchy as a dict."""
    conn = await asyncpg.connect(
        host=config["host"],
        port=config.get("port", 5432),
        database=config["database"],
        user=config["username"],
        password=config["password"],
    )

    try:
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
        await conn.close()


INTROSPECTORS = {
    "postgres": introspect_postgres,
}


async def introspect_connection(conn_type: str, config: dict) -> dict:
    handler = INTROSPECTORS.get(conn_type)
    if not handler:
        raise ValueError(f"Introspection not supported for connection type: {conn_type}")
    return await handler(config)
