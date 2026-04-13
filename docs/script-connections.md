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

## Multi-table scripts

For modules with multiple virtual tables (e.g. a store with products, orders, coupons), declare a `_tables` dict in the module. This gives the introspector explicit field definitions, CRUD capabilities, and AI hints per table — no need to call list functions or infer types.

```python
_tables = {
    "products": {
        "function": "list_all",            # which function lists rows for this table
        "description": "Product catalog.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "name", "data_type": "text"},
            {"name": "price", "data_type": "numeric"},
        ],
        "ai_hints": ["Use a dropdown for status"],
    },
    "orders": {
        "function": "list_orders",
        "description": "Order history. Read-only.",
        "can_create": False, "can_update": False, "can_delete": False,
        "fields": [
            {"name": "id", "data_type": "uuid"},
            {"name": "total", "data_type": "numeric"},
        ],
    },
}
```

### Naming conventions for multi-table CRUD

For a table called `products`, the handler looks for:

| Operation | Looks for (in order)                              |
|-----------|---------------------------------------------------|
| Create    | `create_products`, `create_product`, `create_row` |
| Update    | `update_products`, `update_product`, `update_row` |
| Delete    | `delete_products`, `delete_product`, `delete_row` |
| Read one  | `read_products`, `read_product` (then falls back to list + filter by id) |

### Connection config

Multi-table scripts need only a minimal connection config:

```json
{"module": "src.scripts.store"}
```

The `_tables` dict on the module tells the handler which function to call for each table — no `table_map` needed in the config.

## Webhooks

Modules can receive inbound webhooks (from Stripe, payment processors, external services, etc.) by exporting a function named `webhook_{name}`.

Webhooks are dispatched by a generic route: `POST /webhooks/{module}/{name}`.

For example, `POST /webhooks/store/stripe` calls `src.scripts.store.webhook_stripe()`.

### Webhook function signature

```python
async def webhook_stripe(body: bytes, headers: dict) -> dict:
    """Handle inbound Stripe webhook."""
    sig = headers.get("stripe-signature", "")
    # Verify signature, process event...
    return {"status": "ok"}
```

- `body` — raw request body (bytes), needed for signature verification
- `headers` — dict of all request headers
- Return a dict (sent as JSON response) or `None` (returns `{"status": "ok"}`)
- Can be sync or async — the dispatcher handles both

### Security

Webhook endpoints are **public** — no Conjure auth. The handler is responsible for its own verification (e.g. Stripe signature validation, HMAC checks). Never trust webhook payloads without verification.

### Setting up the external service

Point the external service's webhook URL at:

```
https://yourdomain.com/webhooks/{module}/{name}
```

For example, in the Stripe dashboard, set the webhook endpoint to `https://jmacfigures.com/webhooks/store/stripe`.

## AI hints, metadata, and descriptions

Script connections have a three-level documentation system that flows through to both the admin UI and the AI page builder (frontend Claude). **Every script should have a `_meta` dict** — it dramatically improves AI page generation quality.

### How it flows

```
Script module (_meta, _tables)
  → Introspector stores in catalog
    → Admin UI displays in connection editor
    → Capability context sends to frontend Claude when building pages
```

### Connection-level: `_meta`

Add a `_meta` dict for the overall module description and hints. The description appears above the table tree in the admin UI and is sent to frontend Claude as context before any table details.

```python
_meta = {
    "description": (
        "What this module does, how the tables relate to each other, "
        "and any important context about the overall data model. "
        "This is the first thing the AI reads about your data source."
    ),
    "hints": [
        "Module-level guidance that applies across all tables",
        "e.g. 'Orders are read-only — created by the checkout process'",
        "e.g. 'The checkout table is write-only, used by the public storefront'",
    ],
}
```

### Table-level: `_tables[name]["ai_hints"]` and `"description"`

For multi-table scripts, each table entry in `_tables` can have its own description and hints. These appear in the admin catalog under each table and are sent to frontend Claude per-table.

```python
_tables = {
    "products": {
        "function": "list_all",
        "description": "Product catalog with pricing and status.",
        "can_create": True, "can_update": True, "can_delete": True,
        "fields": [...],
        "ai_hints": [
            "Use a dropdown for status (active, inactive)",
            "slug should be auto-generated from name",
        ],
    },
}
```

### Field-level: `"description"` on fields

Individual fields can have descriptions that explain valid values, relationships, or special behavior.

```python
"fields": [
    {"name": "id", "data_type": "uuid"},
    {"name": "tag", "data_type": "text", "description": "NEW, HOT, or SALE"},
    {"name": "discount_type", "data_type": "text", "description": "percent or fixed"},
    {"name": "contact_id", "data_type": "uuid", "description": "FK to module_cj_core.contacts"},
]
```

### What to put in hints

Good hints tell the AI things it can't infer from field names and types alone:

- **UI patterns**: "Use a dropdown for status (active, inactive)"
- **Relationships**: "Filter by product_id to show options for a specific product"
- **Read-only fields**: "times_used is read-only — incremented automatically at checkout"
- **Special behavior**: "Creating a record also requests an ACM certificate"
- **What NOT to do**: "Do NOT build admin pages for this table — it is only used by the storefront"
- **Visualization**: "Consider a chart — cost data is ideal for bar/line charts by month"
- **Composite IDs**: "The 'id' field is a composite of name|type — do not display directly"
- **Post-action steps**: "After creating a tenant, remind the admin to create the SSM password"

### Single-table scripts

Single-table scripts don't need `_tables` — just add `_meta` and the introspector handles the rest. Hints from `_meta["hints"]` are attached to the auto-discovered table.

```python
_meta = {
    "description": "DNS record manager for Route 53.",
    "hints": [
        "When creating, only 'name' is required",
        "There is no update operation — delete and re-create",
    ],
}

def list_all():
    ...
```

## Examples

- `src/scripts/tenants.py` — single-table CRUD with `_meta` (tenants.json)
- `src/scripts/ssm_params.py` — single-table CRUD with detailed `_meta` hints (AWS SSM)
- `src/scripts/aws_costs.py` — read-only with visualization hints
- `src/scripts/dns.py` — create/delete only with operational hints
- `src/scripts/databases.py` — clone-only with post-action reminders
- `src/scripts/store.py` — multi-table module with `_tables`, webhooks, checkout flow, and per-table hints
