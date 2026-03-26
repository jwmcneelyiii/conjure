import json
from src.db import get_conjure_pool


async def get_annotations(connection_id: str, schema_name: str, table_name: str,
                          row_ids: list[str], user_id: str = None, shared: bool = False) -> dict[str, dict]:
    """Fetch annotations for a list of row IDs.
    If shared=True, fetches group annotations (user_id IS NULL).
    If shared=False, fetches personal annotations for the given user_id.
    Returns {row_id: {field: value, ...}}.
    """
    if not row_ids:
        return {}
    pool = await get_conjure_pool()

    if shared:
        rows = await pool.fetch(
            """
            SELECT row_id, data FROM annotations
            WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3
              AND row_id = ANY($4) AND user_id IS NULL
            """,
            connection_id, schema_name, table_name, row_ids
        )
    else:
        if not user_id:
            return {}
        rows = await pool.fetch(
            """
            SELECT row_id, data FROM annotations
            WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3
              AND row_id = ANY($4) AND user_id = $5
            """,
            connection_id, schema_name, table_name, row_ids, user_id
        )

    result = {}
    for row in rows:
        data = row["data"]
        if isinstance(data, str):
            data = json.loads(data)
        result[row["row_id"]] = data
    return result


async def get_annotation(connection_id: str, schema_name: str, table_name: str,
                         row_id: str, user_id: str = None, shared: bool = False) -> dict:
    """Fetch annotation for a single row."""
    pool = await get_conjure_pool()

    if shared:
        row = await pool.fetchrow(
            """
            SELECT data FROM annotations
            WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3
              AND row_id = $4 AND user_id IS NULL
            """,
            connection_id, schema_name, table_name, row_id
        )
    else:
        if not user_id:
            return {}
        row = await pool.fetchrow(
            """
            SELECT data FROM annotations
            WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3
              AND row_id = $4 AND user_id = $5
            """,
            connection_id, schema_name, table_name, row_id, user_id
        )

    if not row:
        return {}
    data = row["data"]
    return json.loads(data) if isinstance(data, str) else data


async def upsert_annotation(connection_id: str, schema_name: str, table_name: str,
                            row_id: str, data: dict, user_id: str = None, shared: bool = False):
    """Insert or update annotation data for a row. Merges with existing data."""
    pool = await get_conjure_pool()
    existing = await get_annotation(connection_id, schema_name, table_name, row_id,
                                    user_id=user_id, shared=shared)
    merged = {**existing, **data}

    if shared:
        await pool.execute(
            """
            INSERT INTO annotations (connection_id, schema_name, table_name, row_id, user_id, data, updated_at)
            VALUES ($1, $2, $3, $4, NULL, $5::jsonb, now())
            ON CONFLICT (connection_id, schema_name, table_name, row_id) WHERE user_id IS NULL
            DO UPDATE SET data = $5::jsonb, updated_at = now()
            """,
            connection_id, schema_name, table_name, row_id, json.dumps(merged)
        )
    else:
        await pool.execute(
            """
            INSERT INTO annotations (connection_id, schema_name, table_name, row_id, user_id, data, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, now())
            ON CONFLICT (connection_id, schema_name, table_name, row_id, user_id) WHERE user_id IS NOT NULL
            DO UPDATE SET data = $6::jsonb, updated_at = now()
            """,
            connection_id, schema_name, table_name, row_id, user_id, json.dumps(merged)
        )

    return merged


async def promote_annotations_to_shared(connection_id: str, schema_name: str, table_name: str,
                                         user_id: str):
    """Copy a user's personal annotations to group (for publish with group annotations).
    Only copies if no shared annotation already exists for that row.
    """
    pool = await get_conjure_pool()
    await pool.execute(
        """
        INSERT INTO annotations (connection_id, schema_name, table_name, row_id, user_id, data, updated_at)
        SELECT connection_id, schema_name, table_name, row_id, NULL, data, now()
        FROM annotations
        WHERE connection_id = $1 AND schema_name = $2 AND table_name = $3 AND user_id = $4
        ON CONFLICT (connection_id, schema_name, table_name, row_id) WHERE user_id IS NULL
        DO NOTHING
        """,
        connection_id, schema_name, table_name, user_id
    )
