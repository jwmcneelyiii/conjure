import asyncio
import importlib
import inspect
from functools import partial


def _filter_fields(row: dict, visible_fields: list[str]) -> dict:
    return {k: v for k, v in row.items() if k in visible_fields}


def _resolve_table_config(config: dict, table: str) -> dict:
    """Resolve the effective config for a given table.

    Checks table_map in config first, then _tables on the module for
    multi-table scripts that declare their own table definitions.
    """
    table_map = config.get("table_map", {})
    if table_map and table in table_map:
        return {**config, **table_map[table]}

    # Auto-resolve from _tables on the module
    mod = importlib.import_module(config["module"])
    tables_def = getattr(mod, "_tables", None)
    if tables_def and table in tables_def:
        tdef = tables_def[table]
        return {**config, "function": tdef.get("function", "list_all")}

    return config


def _load_function(config: dict):
    """Import the module and return the function specified in config."""
    module_path = config["module"]
    func_name = config.get("function", "list_all")
    mod = importlib.import_module(module_path)
    func = getattr(mod, func_name)
    return func


async def _call_function(func, **kwargs):
    """Call a function — handles both sync and async."""
    if inspect.iscoroutinefunction(func):
        return await func(**kwargs)
    else:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, partial(func, **kwargs))


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc",
                    where_filters=None) -> list[dict]:
    if where_filters:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=400,
            detail="where= is not supported on script connections; filter client-side.",
        )
    func_config = _resolve_table_config(config, table)
    func = _load_function(func_config)
    rows = await _call_function(func)

    if not isinstance(rows, list):
        rows = list(rows)

    # Sort if requested
    if order_by and order_by in visible_fields:
        reverse = order_dir and order_dir.lower() == "desc"
        rows.sort(key=lambda r: r.get(order_by, ""), reverse=reverse)

    # Apply offset/limit
    rows = rows[offset:offset + limit]

    # Filter to visible fields
    return [_filter_fields(r, visible_fields) for r in rows]


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str) -> dict | None:
    # Check for a custom read function (e.g. read_order_lookup)
    func_config = _resolve_table_config(config, table)
    mod = importlib.import_module(func_config["module"])
    singular = table.rstrip("s") if table.endswith("s") else table
    for candidate in [f"read_{table}", f"read_{singular}"]:
        if hasattr(mod, candidate):
            func = getattr(mod, candidate)
            return await _call_function(func, row_id=row_id)

    # Fallback: read all and find by id
    all_rows = await read_rows(connection_id, config, schema, table, visible_fields, 10000, 0)
    for row in all_rows:
        if str(row.get("id", "")) == row_id:
            return row
    return None


def _find_crud_func(config: dict, table: str, prefix: str):
    """Find a CRUD function by convention: look for '{prefix}_{table}' or '{prefix}_row' in the module."""
    func_config = _resolve_table_config(config, table)

    # Check explicit config first (backwards compat)
    explicit_name = func_config.get(f"{prefix}_function")
    if explicit_name:
        mod = importlib.import_module(func_config["module"])
        return getattr(mod, explicit_name)

    # Auto-discover by convention
    mod = importlib.import_module(func_config["module"])
    # Try: prefix_table, prefix_table_singular, prefix_row
    singular = table.rstrip("s") if table.endswith("s") else table
    for candidate in [f"{prefix}_{table}", f"{prefix}_{singular}", f"{prefix}_row"]:
        if hasattr(mod, candidate):
            return getattr(mod, candidate)

    raise ValueError(f"{prefix.capitalize()} not supported for this script connection")


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict) -> dict | None:
    func = _find_crud_func(config, table, "create")
    # Script functions receive all submitted data — the function decides what's valid
    return await _call_function(func, data=data)


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict) -> dict | None:
    func = _find_crud_func(config, table, "update")
    return await _call_function(func, row_id=row_id, data=data)


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str) -> str | None:
    func = _find_crud_func(config, table, "delete")
    result = await _call_function(func, row_id=row_id)
    return str(row_id) if result else None
