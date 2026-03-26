import json
from src.db import get_conjure_pool


async def get_annotations(connection_id: str, schema_name: str, table_name: str,
                          row_ids: list[str]) -> dict[str, dict]:
    """Fetch annotations for a list of row IDs. Returns {row_id: {field: value, ...}}."""
    if not row_ids:
        return {}
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        """
        SELECT row_id, data FROM annotations
        WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3
          AND row_id = ANY($4)
        """,
        connection_id, schema_name, table_name, row_ids
    )
    result = {}
    for row in rows:
        data = row["data"]
        if isinstance(data, str):
            data = json.loads(data)
        result[row["row_id"]] = data
    return result


async def get_annotation(connection_id: str, schema_name: str, table_name: str,
                         row_id: str) -> dict:
    """Fetch annotation for a single row. Returns the data dict or empty dict."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """
        SELECT data FROM annotations
        WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3 AND row_id = $4
        """,
        connection_id, schema_name, table_name, row_id
    )
    if not row:
        return {}
    data = row["data"]
    return json.loads(data) if isinstance(data, str) else data


async def upsert_annotation(connection_id: str, schema_name: str, table_name: str,
                            row_id: str, data: dict):
    """Insert or update annotation data for a row. Merges with existing data."""
    pool = await get_conjure_pool()
    existing = await get_annotation(connection_id, schema_name, table_name, row_id)
    merged = {**existing, **data}
    await pool.execute(
        """
        INSERT INTO annotations (connection_id, schema_name, table_name, row_id, data, updated_at)
        VALUES ($1, $2, $3, $4, $5::jsonb, now())
        ON CONFLICT (connection_id, schema_name, table_name, row_id)
        DO UPDATE SET data = $5::jsonb, updated_at = now()
        """,
        connection_id, schema_name, table_name, row_id, json.dumps(merged)
    )
    return merged
