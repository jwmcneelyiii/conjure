import asyncio
import importlib
import inspect
from functools import partial


def _filter_fields(row: dict, visible_fields: list[str]) -> dict:
    return {k: v for k, v in row.items() if k in visible_fields}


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
                    order_by: str = None, order_dir: str = "asc") -> list[dict]:
    # Schema is the module group, table maps to a function via config
    # Config can have a single function or a table_map for multiple "tables"
    table_map = config.get("table_map", {})
    if table_map and table in table_map:
        func_config = {**config, **table_map[table]}
    else:
        func_config = config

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
    # Read all and find by id
    all_rows = await read_rows(connection_id, config, schema, table, visible_fields, 10000, 0)
    for row in all_rows:
        if str(row.get("id", "")) == row_id:
            return row
    return None


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict) -> dict | None:
    # Check if the script provides a create function
    table_map = config.get("table_map", {})
    if table_map and table in table_map:
        func_config = {**config, **table_map[table]}
    else:
        func_config = config

    create_func_name = func_config.get("create_function")
    if not create_func_name:
        raise ValueError("Create not supported for this script connection")

    mod = importlib.import_module(func_config["module"])
    func = getattr(mod, create_func_name)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    return await _call_function(func, data=allowed)


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict) -> dict | None:
    table_map = config.get("table_map", {})
    if table_map and table in table_map:
        func_config = {**config, **table_map[table]}
    else:
        func_config = config

    update_func_name = func_config.get("update_function")
    if not update_func_name:
        raise ValueError("Update not supported for this script connection")

    mod = importlib.import_module(func_config["module"])
    func = getattr(mod, update_func_name)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    return await _call_function(func, row_id=row_id, data=allowed)


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str) -> str | None:
    table_map = config.get("table_map", {})
    if table_map and table in table_map:
        func_config = {**config, **table_map[table]}
    else:
        func_config = config

    delete_func_name = func_config.get("delete_function")
    if not delete_func_name:
        raise ValueError("Delete not supported for this script connection")

    mod = importlib.import_module(func_config["module"])
    func = getattr(mod, delete_func_name)
    result = await _call_function(func, row_id=row_id)
    return str(row_id) if result else None
