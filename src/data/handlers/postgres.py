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


def invalidate_pool(connection_id: str) -> None:
    """Drop the cached pool for a connection_id. Next get_pool call rebuilds
    it with the current config. Called on connection edits so config changes
    (host, credentials, flip to/from _system) take effect immediately."""
    pool = _pools.pop(connection_id, None)
    if pool is not None:
        pool.terminate()


def _build_select(schema: str, table: str, visible_fields: list[str],
                  joins_by_label: dict | None,
                  order_by: str | None) -> tuple[str, str, str]:
    """Compose a SELECT list and JOIN clause for dotted field reads.

    `visible_fields` may contain bare names (`total`) and one-hop dotted refs
    (`customer.name`). `joins_by_label` maps label → join dict from the
    catalog. Bare names select from the parent table; dotted names join the
    referenced right-side table once per label and select with an aliased
    output column so the result dict comes back with the dotted key intact.

    Returns (select_clause, join_clause, order_clause).
    """
    select_parts = []
    join_clauses = []
    aliased_labels: dict[str, str] = {}  # label → SQL alias

    parent = f'"{schema}"."{table}"'

    for f in visible_fields:
        if "." not in f:
            select_parts.append(f'{parent}."{f}" AS "{f}"')
            continue

        label, _, tail = f.partition(".")
        if not joins_by_label or label not in joins_by_label:
            # Unknown label — skip silently. Caller (data router) is responsible
            # for surfacing this to the API client; reaching here means the
            # validation step missed it. Skipping prevents SQL errors.
            continue

        if label not in aliased_labels:
            j = joins_by_label[label]
            alias = f'_jl_{label}'
            aliased_labels[label] = alias
            # Composite-key joins are represented as parallel column lists; the
            # legacy single-col case falls back to the scalar left_column /
            # right_column shapes still in old catalogs.
            left_cols  = j.get("left_columns")  or [j["left_column"]]
            right_cols = j.get("right_columns") or [j["right_column"]]
            right_q = f'"{j["right_schema"]}"."{j["right_table"]}"'
            if j.get("cardinality", "to_one") == "to_many":
                # Dotted refs are single-value, so a to_many side has to collapse.
                # LATERAL ... LIMIT 1 picks one arbitrary related row without
                # duplicating the parent's row count the way a plain LEFT JOIN
                # would. Authors who need a specific row should switch to an
                # aggregation (planned) or filter the relationship at the DB.
                where_clause = " AND ".join(
                    f'"r"."{rc}" = {parent}."{lc}"'
                    for lc, rc in zip(left_cols, right_cols)
                )
                join_clauses.append(
                    f'LEFT JOIN LATERAL (SELECT * FROM {right_q} AS "r" '
                    f'WHERE {where_clause} LIMIT 1) AS "{alias}" ON true'
                )
            else:
                on_clause = " AND ".join(
                    f'{parent}."{lc}" = "{alias}"."{rc}"'
                    for lc, rc in zip(left_cols, right_cols)
                )
                join_clauses.append(
                    f'LEFT JOIN {right_q} AS "{alias}" ON {on_clause}'
                )
        alias = aliased_labels[label]
        select_parts.append(f'"{alias}"."{tail}" AS "{f}"')

    select_clause = ", ".join(select_parts) if select_parts else f'{parent}.*'
    join_clause = " " + " ".join(join_clauses) if join_clauses else ""

    order_clause = ""
    if order_by and order_by in visible_fields:
        if "." in order_by:
            label, _, tail = order_by.partition(".")
            alias = aliased_labels.get(label)
            if alias:
                order_clause = f' ORDER BY "{alias}"."{tail}"'
        else:
            order_clause = f' ORDER BY {parent}."{order_by}"'

    return select_clause, join_clause, order_clause


# Map where-clause op tokens to SQL operators. Keys must match
# ALLOWED_WHERE_OPS in src/data/router.py exactly.
_WHERE_OP_SQL = {
    "eq":    "=",
    "neq":   "<>",
    "gt":    ">",
    "gte":   ">=",
    "lt":    "<",
    "lte":   "<=",
    "ilike": "ILIKE",
}


def _build_where_clause(filters: list[tuple[str, str, str | None]] | None,
                        schema: str, table: str,
                        next_param_idx: int = 1) -> tuple[str, list, int]:
    """Compose a parameterized WHERE clause from validated filters.

    Returns (sql_fragment, values, next_param_idx). The sql_fragment is
    empty when filters is empty/None. Column names are quoted and
    qualified with schema.table; values are bound as $N parameters so
    asyncpg handles type coercion and SQL-injection is structurally
    impossible. Callers MUST pass filters that came from
    _parse_where_clause (which validates columns + ops).
    """
    if not filters:
        return "", [], next_param_idx
    parent = f'"{schema}"."{table}"'
    parts = []
    values: list = []
    idx = next_param_idx
    for col, op, val in filters:
        col_sql = f'{parent}."{col}"'
        if op == "is_null":
            parts.append(f"{col_sql} IS NULL")
        elif op == "is_not_null":
            parts.append(f"{col_sql} IS NOT NULL")
        else:
            sql_op = _WHERE_OP_SQL.get(op)
            if not sql_op:
                # Defense-in-depth: caller already validated, but guard anyway.
                continue
            parts.append(f"{col_sql} {sql_op} ${idx}")
            values.append(val)
            idx += 1
    return (" WHERE " + " AND ".join(parts)) if parts else "", values, idx


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc",
                    joins_by_label: dict | None = None,
                    where_filters: list[tuple[str, str, str | None]] | None = None) -> list[dict]:
    pool = await get_pool(connection_id, config)
    select_clause, join_clause, order_clause = _build_select(
        schema, table, visible_fields, joins_by_label, order_by
    )
    where_sql, where_vals, _ = _build_where_clause(where_filters, schema, table)
    sql = f'SELECT {select_clause} FROM "{schema}"."{table}"{join_clause}{where_sql}'
    if order_clause:
        direction = "DESC" if order_dir and order_dir.lower() == "desc" else "ASC"
        sql += f"{order_clause} {direction}"
    sql += f" LIMIT {limit} OFFSET {offset}"
    rows = await pool.fetch(sql, *where_vals)
    return [dict(r) for r in rows]


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str,
                   joins_by_label: dict | None = None) -> dict | None:
    pool = await get_pool(connection_id, config)
    select_clause, join_clause, _ = _build_select(
        schema, table, visible_fields, joins_by_label, None
    )
    sql = (f'SELECT {select_clause} FROM "{schema}"."{table}"{join_clause} '
           f'WHERE "{schema}"."{table}".id = $1')
    row = await pool.fetchrow(sql, row_id)
    return dict(row) if row else None


def _coerce_values(values: list) -> list:
    """Parse ISO date/timestamp strings into date/datetime objects for asyncpg."""
    out = []
    for v in values:
        if isinstance(v, str):
            # datetime-shaped: "YYYY-MM-DDTHH:MM..." — covers HTML5
            # datetime-local (16 chars, no seconds) through full ISO with
            # fractional seconds and timezone suffixes.
            if len(v) >= 16 and 'T' in v:
                for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                            "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z",
                            "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
                            "%Y-%m-%dT%H:%M"):
                    try:
                        v = datetime.strptime(v, fmt)
                        break
                    except ValueError:
                        continue
            elif len(v) == 10:
                try:
                    v = datetime.strptime(v, "%Y-%m-%d").date()
                except ValueError:
                    pass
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
