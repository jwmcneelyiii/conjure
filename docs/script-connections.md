# Python Script Data Connections

Script connections let you use any Python module as a data source in Conjure, with full CRUD support.

## Setup

1. Create a Python module in `src/scripts/` (e.g., `src/scripts/widgets.py`)
2. In the admin UI, add a new connection with type **Python Script**
3. Set **Module Path** to the dot-notation path (e.g., `src.scripts.widgets`)
4. Set **Function Name** to your list function (default: `list_all`)
5. Click **Introspect** to auto-discover the schema and capabilities

## Conventions

### List function (required)

Must return a list of dicts. Each dict is a row, keys are column names. The function name is configurable (default `list_all`).

```python
def list_all():
    return [
        {"id": "1", "name": "Widget A", "status": "active"},
        {"id": "2", "name": "Widget B", "status": "inactive"},
    ]
```

Every row should include an `id` field — introspection auto-detects it as the row key for updates and deletes.

### CRUD functions (optional)

CRUD functions are discovered automatically by naming convention. For a module that introspects as table name `widgets`:

| Operation | Looks for (in order)                       |
|-----------|--------------------------------------------|
| Create    | `create_widgets`, `create_widget`, `create_row` |
| Update    | `update_widgets`, `update_widget`, `update_row` |
| Delete    | `delete_widgets`, `delete_widget`, `delete_row` |

Both plural (matching the table name) and singular forms are checked.

**Create** receives `data` (dict of field values):

```python
def create_widgets(data: dict):
    # Save the record, return the created row as a dict
    return {"id": "3", **data}
```

**Update** receives `row_id` (str) and `data` (dict):

```python
def update_widgets(row_id: str, data: dict):
    # Update the record, return the updated row as a dict
    return {"id": row_id, **data}
```

**Delete** receives `row_id` (str):

```python
def delete_widgets(row_id: str):
    # Delete the record, return True on success
    return True
```

### Table name

The table name is derived from the module name. `src.scripts.tenants` becomes `tenants`, `src.scripts.my_widgets` becomes `my_widgets`.

## Introspection

When you click Introspect on a script connection, Conjure:

1. Calls your list function
2. Infers field names and types from the first row
3. Auto-detects `id` as the row key (also checks `Id`, `ID`)
4. Checks for `create_*`, `update_*`, `delete_*` functions in the module
5. Reports CRUD capabilities in the catalog

Field types are inferred from Python types: `str` → text, `int` → integer, `float` → numeric, `bool` → boolean.

## Example: tenants.py

See `src/scripts/tenants.py` for a complete working example that provides CRUD access to `tenants.json`.
