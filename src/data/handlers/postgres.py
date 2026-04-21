import asyncpg
from datetime import datetime, date

# Connection pool cache — keyed by connection_id
_pools: dict[str, asyncpg.Pool] = {}


async def get_pool(connection_id: str, config: dict) -> asyncpg.Pool:
    if connection_id not in _pools:
        if config.get("_system"):
            # System connection — use the tenant's existing pool
            from src.db import get_conjure_pool
            return await get_conjure_pool()
        _pools[connection_id] = await asyncpg.create_pool(
            host=config["host"],
            port=config.get("port", 5432),
            database=config["database"],
            user=config["username"],
            password=config["password"],
            min_size=1,
            max_size=5,
            ssl="require",
        )
    return _pools[connection_id]


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc") -> list[dict]:
    pool = await get_pool(connection_id, config)
    columns = ", ".join(f'"{c}"' for c in visible_fields)
    sql = f'SELECT {columns} FROM "{schema}"."{table}"'
    if order_by and order_by in visible_fields:
        direction = "DESC" if order_dir and order_dir.lower() == "desc" else "ASC"
        sql += f' ORDER BY "{order_by}" {direction}'
    sql += f" LIMIT {limit} OFFSET {offset}"
    rows = await pool.fetch(sql)
    return [dict(r) for r in rows]


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str) -> dict | None:
    pool = await get_pool(connection_id, config)
    columns = ", ".join(f'"{c}"' for c in visible_fields)
    sql = f'SELECT {columns} FROM "{schema}"."{table}" WHERE id = $1'
    row = await pool.fetchrow(sql, row_id)
    return dict(row) if row else None


def _coerce_values(values: list) -> list:
    """Parse ISO timestamp strings into datetime objects for asyncpg."""
    out = []
    for v in values:
        if isinstance(v, str) and len(v) >= 19:
            for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                        "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
                try:
                    v = datetime.strptime(v, fmt)
                    break
                except ValueError:
                    continue
        out.append(v)
    return out


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict) -> dict | None:
    pool = await get_pool(connection_id, config)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    columns = ", ".join(f'"{c}"' for c in allowed.keys())
    placeholders = ", ".join(f"${i+1}" for i in range(len(allowed)))
    values = _coerce_values(list(allowed.values()))
    ret_columns = ", ".join(f'"{c}"' for c in visible_fields)
    sql = f'INSERT INTO "{schema}"."{table}" ({columns}) VALUES ({placeholders}) RETURNING {ret_columns}'
    row = await pool.fetchrow(sql, *values)
    return dict(row) if row else None


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict) -> dict | None:
    pool = await get_pool(connection_id, config)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    set_clause = ", ".join(f'"{k}" = ${i+1}' for i, k in enumerate(allowed.keys()))
    values = _coerce_values(list(allowed.values()))
    values.append(row_id)
    ret_columns = ", ".join(f'"{c}"' for c in visible_fields)
    sql = f'UPDATE "{schema}"."{table}" SET {set_clause} WHERE id = ${len(values)} RETURNING {ret_columns}'
    row = await pool.fetchrow(sql, *values)
    return dict(row) if row else None


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str) -> str | None:
    pool = await get_pool(connection_id, config)
    result = await pool.fetchval(
        f'DELETE FROM "{schema}"."{table}" WHERE id = $1 RETURNING id',
        row_id
    )
    return str(result) if result else None
