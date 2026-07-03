import json
from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from typing import Optional
from src.auth import require_user_or_public
from pydantic import BaseModel
from src.data.permissions import (
    get_user_roles, get_connection_catalog,
    check_table_permission, get_visible_fields,
    check_mcp_permission, find_mcp_item,
)
from src.data.annotations import get_annotations, get_annotation, upsert_annotation
from src.data.handlers import postgres as pg_handler
from src.data.handlers import api as api_handler
from src.data.handlers import aws as aws_handler
from src.data.handlers import script as script_handler
from src.data.handlers import mcp as mcp_handler
from src.data.handlers import odata as odata_handler

router = APIRouter(prefix="/data", tags=["data"])

# Handler dispatch by connection type
HANDLERS = {
    "postgres": pg_handler,
    "api": api_handler,
    "aws": aws_handler,
    "script": script_handler,
    "odata": odata_handler,
}

# Connection types whose handlers take a `table_meta` kwarg (for URL building,
# key formatting, field types, etc.).
_TABLE_META_TYPES = {"api", "odata"}


# ── where= filter parsing ──────────────────────────────────────────────────
# Syntax: ?where=col:op:value,col:op:value (comma-separated AND, no OR for v1)
# Allowed ops are validated; column names are whitelisted against the
# table's visible (source-readable) fields. Values are passed to asyncpg
# as bound parameters — never inlined — so SQL injection is structurally
# blocked.
ALLOWED_WHERE_OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "ilike", "is_null", "is_not_null"}
NULLARY_OPS = {"is_null", "is_not_null"}

# ops where the value is always-string (pattern matching) regardless of column
# type — coercing 'true' to bool when the user wants ILIKE 'true' would be wrong.
STRING_VALUED_OPS = {"ilike"}


def _coerce_where_value(val: str, data_type: str | None) -> object:
    """Coerce a where-clause value (always a string from the URL) to the
    Python type asyncpg expects for the column's data_type. Mishandled
    coercion raises HTTPException(400) so the client gets a clear error
    instead of a stack trace from the driver.

    Coerces only the common scalar types where asyncpg is strict. Strings,
    dates, timestamps, uuids, and JSON pass through — asyncpg / Postgres
    accept string literals for those.
    """
    if val is None or data_type is None:
        return val
    dt = data_type.lower()
    try:
        if dt == "boolean":
            v = val.strip().lower()
            if v in ("true", "t", "1", "yes"): return True
            if v in ("false", "f", "0", "no"): return False
            raise ValueError(f"not a boolean: {val!r}")
        if dt in ("smallint", "integer", "bigint"):
            return int(val)
        if dt in ("real", "double precision", "numeric", "decimal"):
            return float(val)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400,
            detail=f"Invalid value for {dt} column: {val!r} ({e})")
    return val


def _parse_where_clause(where: str | None, allowed_columns: set[str],
                         column_types: dict[str, str] | None = None
                         ) -> list[tuple[str, str, object | None]]:
    """Parse ?where= into a list of (col, op, value) tuples.

    Validates column names against `allowed_columns` (rejects unknown columns
    so a malicious caller can't probe other columns). Validates op against
    ALLOWED_WHERE_OPS (rejects unknown ops). Returns [] when `where` is None
    or empty. Raises HTTPException(400) on any malformed entry.
    """
    if not where:
        return []
    out: list[tuple[str, str, object | None]] = []
    for chunk in where.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(":", 2)
        if len(parts) < 2:
            raise HTTPException(status_code=400, detail=f"Malformed where clause: {chunk!r}")
        col, op = parts[0].strip(), parts[1].strip()
        val = parts[2] if len(parts) == 3 else None
        if op not in ALLOWED_WHERE_OPS:
            raise HTTPException(status_code=400, detail=f"Unknown where op: {op!r}")
        if op not in NULLARY_OPS and val is None:
            raise HTTPException(status_code=400, detail=f"Op {op!r} requires a value")
        if col not in allowed_columns:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown or non-readable column in where clause: {col!r}",
            )
        # Coerce string value to column's expected type (asyncpg is strict
        # about booleans/integers — passing 'true' to a bool column raises
        # DataError on bind). Pattern-match ops like ILIKE always stay strings.
        if op not in NULLARY_OPS and op not in STRING_VALUED_OPS and column_types:
            val = _coerce_where_value(val, column_types.get(col))
        out.append((col, op, val))
    return out


def _get_table_meta(catalog: dict, schema: str, table: str) -> dict:
    """Get table metadata from catalog (row_key, fields with source info)."""
    for s in catalog.get("schemas", []):
        if s["name"] != schema:
            continue
        for t in s.get("tables", []):
            if t["name"] == table:
                return t
    return {}


def _joins_for_table(catalog: dict, schema: str, table: str) -> dict[str, dict]:
    """Return enabled to_one joins on (schema, table), keyed by relation label.

    Joins live at catalog['joins']; each is bound to a left (schema, table)
    plus one or more columns on that table. The label is the dotted-ref
    prefix the frontend uses (e.g. `customer.name` looks up label='customer').
    Only `to_one` joins are surfaced to dotted-ref resolution — `to_many`
    is reserved for the future related-collection picker. If a stale or
    hand-typed `to_many` token ever does make it through, the postgres
    handler's LATERAL LIMIT 1 fallback keeps it from exploding parent rows."""
    out: dict[str, dict] = {}
    for j in catalog.get("joins", []) or []:
        if j.get("left_schema") != schema or j.get("left_table") != table:
            continue
        if not j.get("enabled", True):
            continue
        if j.get("cardinality", "to_one") != "to_one":
            continue
        label = j.get("label")
        if label and label not in out:
            out[label] = j
    return out


def _resolve_dotted_fields(catalog: dict, schema: str, table: str,
                           requested: list[str], role_names: list[str],
                           visible_direct: list[str]) -> tuple[list[str], dict[str, dict]]:
    """Filter `requested` to fields the user is allowed to read.

    Bare names must appear in `visible_direct` (caller already computed
    parent-table visibility). Dotted names must (a) resolve to an enabled
    join on this table by label, (b) tail must be a real field on the right
    table, and (c) the user must have read permission on the right table
    plus visibility on the tail field. Returns (allowed_fields, joins_by_label)."""
    joins = _joins_for_table(catalog, schema, table)
    direct_set = set(visible_direct)

    allowed: list[str] = []
    used_joins: dict[str, dict] = {}

    for f in requested:
        if "." not in f:
            if f in direct_set:
                allowed.append(f)
            continue

        # Reject deeper-than-one-hop traversals — see project_design_mode_bindings.
        if f.count(".") > 1:
            continue

        label, _, tail = f.partition(".")
        join = joins.get(label)
        if not join:
            continue
        right_schema = join["right_schema"]
        right_table  = join["right_table"]

        if not check_table_permission(catalog, right_schema, right_table, role_names, "read"):
            continue
        right_visible = get_visible_fields(catalog, right_schema, right_table, role_names) or []
        if tail not in set(right_visible):
            continue

        allowed.append(f)
        used_joins[label] = join

    return allowed, used_joins


def _split_fields(table_meta: dict) -> tuple[list[str], list[str]]:
    """Split field names into (source_fields, annotation_fields)."""
    source = []
    annotation = []
    for f in table_meta.get("fields", []):
        if f.get("source") == "annotation":
            annotation.append(f["name"])
        else:
            source.append(f["name"])
    return source, annotation


async def _resolve_request(connection_id: str, schema: str, table: str,
                           user_id: str, operation: str):
    """Common setup: load roles, catalog, check permission, return handler + config + visible fields + table meta + catalog + role names + conn type."""
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")

    # Anonymous public visitors use a sentinel value instead of a real user ID
    if user_id == "__public__":
        roles = [{"id": None, "name": "Public", "description": "Unauthenticated public visitors",
                  "can_build": False, "can_publish_to": None}]
    else:
        roles = await get_user_roles(user_id)
    if not roles:
        raise HTTPException(status_code=403, detail="User has no roles assigned")

    role_names = [r["name"] for r in roles]

    config, catalog, conn_type = await get_connection_catalog(connection_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Connection not found")

    handler = HANDLERS.get(conn_type)
    if not handler:
        raise HTTPException(status_code=400, detail=f"Unsupported connection type: {conn_type}")

    if not check_table_permission(catalog, schema, table, role_names, operation):
        raise HTTPException(
            status_code=403,
            detail=f"Role(s) {role_names} cannot {operation} on {schema}.{table}"
        )

    visible = get_visible_fields(catalog, schema, table, role_names)
    if visible is None:
        raise HTTPException(status_code=404, detail=f"Table {schema}.{table} not found in catalog")

    table_meta = _get_table_meta(catalog, schema, table)

    return handler, config, visible, table_meta, catalog, role_names, conn_type


async def _merge_annotations(rows: list[dict], connection_id: str, schema: str,
                             table: str, table_meta: dict, annotation_fields: list[str],
                             user_id: str = None, shared: bool = False) -> list[dict]:
    """Merge annotation data into source rows."""
    row_key = table_meta.get("row_key")
    if not row_key or not annotation_fields:
        return rows

    row_ids = [str(r.get(row_key, "")) for r in rows if r.get(row_key) is not None]
    if not row_ids:
        return rows

    annots = await get_annotations(connection_id, schema, table, row_ids,
                                   user_id=user_id, shared=shared)

    for row in rows:
        rid = str(row.get(row_key, ""))
        ann = annots.get(rid, {})
        for field in annotation_fields:
            row[field] = ann.get(field, None)

    return rows


# ── READ ─────────────────────────────────────────────────────────────────────
@router.get("/{connection_id}/{schema}/{table}")
async def read_rows(
    connection_id: str, schema: str, table: str,
    user_id: str = Depends(require_user_or_public),
    x_group_annotations: Optional[str] = Header(None, alias="x-group-annotations"),
    limit: int = Query(100, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    order_by: Optional[str] = Query(None),
    order_dir: Optional[str] = Query("asc"),
    fields: Optional[str] = Query(None),
    where: Optional[str] = Query(None),
):
    handler, config, visible, table_meta, catalog, role_names, conn_type = \
        await _resolve_request(connection_id, schema, table, user_id, "read")
    source_fields, annotation_fields = _split_fields(table_meta)
    shared = x_group_annotations == 'true'

    visible_source = [f for f in visible if f not in annotation_fields]

    # Parse the where clause (if any) — validates columns against the
    # source-readable set and the op against the allowlist. Annotation
    # fields are handled out-of-band, so excluded from filterable columns.
    # Column types come from the catalog so 'true'/'1' get coerced to the
    # right Python type before hitting asyncpg's strict bind layer.
    column_types = {f["name"]: f.get("data_type") for f in table_meta.get("fields", [])}
    where_filters = _parse_where_clause(where, set(visible_source), column_types)

    # If the client supplied an explicit ?fields=... list, restrict the
    # SELECT to those fields and resolve any one-hop dotted refs against the
    # catalog's joins. Otherwise return all visible direct fields.
    selected_dotted: list[str] = []
    if fields:
        requested = [f.strip() for f in fields.split(",") if f.strip()]
        # '*' expands to every visible direct field — lets a client ask for
        # "the whole row plus these joined fields" (?fields=*,assignee.name)
        # without knowing the column list up front. Renderer widgets use
        # this when a bound field is a dotted one-hop ref.
        wildcard = "*" in requested
        if wildcard:
            requested = visible_source + [f for f in requested if f != "*"]
        allowed, joins_by_label = _resolve_dotted_fields(
            catalog, schema, table, requested, role_names, visible_source
        )
        # Annotation fields are read elsewhere; keep them out of the SQL pass.
        sql_fields = [f for f in allowed if "." in f or f in visible_source]
        selected_dotted = [f for f in allowed if "." in f]
        kw = {}
        if conn_type == "postgres":
            kw["joins_by_label"] = joins_by_label
        elif conn_type in _TABLE_META_TYPES:
            kw["table_meta"] = table_meta
        rows = await handler.read_rows(connection_id, config, schema, table,
                                       sql_fields, limit, offset, order_by, order_dir,
                                       where_filters=where_filters, **kw)
    else:
        kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
        rows = await handler.read_rows(connection_id, config, schema, table,
                                       visible_source, limit, offset, order_by, order_dir,
                                       where_filters=where_filters, **kw)

    visible_annotations = [f for f in annotation_fields if f in visible]
    # If an explicit field list was given and didn't include any annotations,
    # skip the annotation merge (saves a query when the AI only wants direct/joined
    # fields). A '*' wildcard means "full row" — annotations included.
    if fields and not ("*" in {f.strip() for f in fields.split(",")}):
        requested_set = set(f.strip() for f in fields.split(",") if f.strip())
        visible_annotations = [a for a in visible_annotations if a in requested_set]
    rows = await _merge_annotations(rows, connection_id, schema, table, table_meta, visible_annotations,
                                    user_id=user_id, shared=shared)

    return rows


# ── READ SINGLE ──────────────────────────────────────────────────────────────
@router.get("/{connection_id}/{schema}/{table}/{row_id}")
async def read_row(
    connection_id: str, schema: str, table: str, row_id: str,
    user_id: str = Depends(require_user_or_public),
    x_group_annotations: Optional[str] = Header(None, alias="x-group-annotations"),
    fields: Optional[str] = Query(None),
):
    handler, config, visible, table_meta, catalog, role_names, conn_type = \
        await _resolve_request(connection_id, schema, table, user_id, "read")
    source_fields, annotation_fields = _split_fields(table_meta)
    shared = x_group_annotations == 'true'

    visible_source = [f for f in visible if f not in annotation_fields]

    if fields:
        requested = [f.strip() for f in fields.split(",") if f.strip()]
        allowed, joins_by_label = _resolve_dotted_fields(
            catalog, schema, table, requested, role_names, visible_source
        )
        sql_fields = [f for f in allowed if "." in f or f in visible_source]
        kw = {}
        if conn_type == "postgres":
            kw["joins_by_label"] = joins_by_label
        elif conn_type in _TABLE_META_TYPES:
            kw["table_meta"] = table_meta
        row = await handler.read_row(connection_id, config, schema, table,
                                     sql_fields, row_id, **kw)
    else:
        kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
        row = await handler.read_row(connection_id, config, schema, table, visible_source, row_id, **kw)
    if not row:
        raise HTTPException(status_code=404, detail="Row not found")

    visible_annotations = [f for f in annotation_fields if f in visible]
    if fields:
        requested_set = set(f.strip() for f in fields.split(",") if f.strip())
        visible_annotations = [a for a in visible_annotations if a in requested_set]
    row_key = table_meta.get("row_key")
    if row_key and visible_annotations:
        ann = await get_annotation(connection_id, schema, table, str(row.get(row_key, row_id)),
                                   user_id=user_id, shared=shared)
        for field in visible_annotations:
            row[field] = ann.get(field, None)

    return row


# ── MCP invocation ────────────────────────────────────────────────────────────
# REGISTERED BEFORE the SQL POST route so its literal-prefix path
# (`/mcp/{conn_id}/invoke`) wins matching over `/{conn_id}/{schema}/{table}` —
# Starlette is first-match-wins on registration order, so both POST routes
# would otherwise collide on three-segment URLs like /data/mcp/<id>/invoke.
class MCPInvokeRequest(BaseModel):
    kind: str  # "tool" or "resource"
    name: str | None = None
    uri: str | None = None
    inputs: dict | None = None


async def _resolve_mcp(connection_id: str, user_id: str) -> tuple[dict, dict, list[str]]:
    """Load roles + catalog for an MCP connection. 401/403/404 on failure."""
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    if user_id == "__public__":
        roles = [{"id": None, "name": "Public", "description": "Unauthenticated public visitors",
                  "can_build": False, "can_publish_to": None}]
    else:
        roles = await get_user_roles(user_id)
    if not roles:
        raise HTTPException(status_code=403, detail="User has no roles assigned")
    role_names = [r["name"] for r in roles]

    config, catalog, conn_type = await get_connection_catalog(connection_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Connection not found")
    if conn_type != "mcp":
        raise HTTPException(status_code=400, detail=f"Not an MCP connection: {conn_type}")
    return config, catalog, role_names


@router.post("/mcp/{connection_id}/invoke")
async def mcp_invoke(
    connection_id: str,
    body: MCPInvokeRequest,
    user_id: str = Depends(require_user_or_public),
):
    """Invoke a tool or read a resource on an MCP connection. The catalog's
    per-role permissions are checked first; default-deny."""
    config, catalog, role_names = await _resolve_mcp(connection_id, user_id)

    if body.kind == "tool":
        if not body.name:
            raise HTTPException(status_code=400, detail="kind=tool requires 'name'")
        if not find_mcp_item(catalog, "tools", body.name):
            raise HTTPException(status_code=404, detail=f"Tool '{body.name}' not in catalog")
        if not check_mcp_permission(catalog, "tools", body.name, role_names):
            raise HTTPException(
                status_code=403,
                detail=f"Role(s) {role_names} cannot invoke tool '{body.name}'",
            )
        try:
            return await mcp_handler.call_tool(config, body.name, body.inputs or {})
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"MCP tool call failed: {e}")

    if body.kind == "resource":
        if not body.uri:
            raise HTTPException(status_code=400, detail="kind=resource requires 'uri'")
        concrete = find_mcp_item(catalog, "resources", body.uri)
        if concrete:
            if not check_mcp_permission(catalog, "resources", body.uri, role_names):
                raise HTTPException(
                    status_code=403,
                    detail=f"Role(s) {role_names} cannot read resource '{body.uri}'",
                )
        else:
            import re
            matched_template = None
            for tmpl in catalog.get("resource_templates", []):
                pattern = "^" + re.sub(r"\{[^}]+\}", r"[^/]+", tmpl.get("uri_template", "")) + "$"
                if re.match(pattern, body.uri):
                    matched_template = tmpl
                    break
            if not matched_template:
                raise HTTPException(status_code=404, detail=f"Resource '{body.uri}' not in catalog")
            if not check_mcp_permission(
                catalog, "resource_templates", matched_template["uri_template"], role_names
            ):
                raise HTTPException(
                    status_code=403,
                    detail=f"Role(s) {role_names} cannot read templated resource '{body.uri}'",
                )
        try:
            return await mcp_handler.read_resource(config, body.uri)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"MCP resource read failed: {e}")

    raise HTTPException(status_code=400, detail=f"Unknown kind: {body.kind}")


# ── CREATE ───────────────────────────────────────────────────────────────────
@router.post("/{connection_id}/{schema}/{table}")
async def create_row(
    connection_id: str, schema: str, table: str,
    request: Request,
    user_id: str = Depends(require_user_or_public),
):
    handler, config, visible, table_meta, _catalog, _roles, conn_type = \
        await _resolve_request(connection_id, schema, table, user_id, "create")
    source_fields, annotation_fields = _split_fields(table_meta)
    body = await request.json()

    # Split body into source and annotation data
    source_data = {k: v for k, v in body.items() if k not in annotation_fields}
    ann_data = {k: v for k, v in body.items() if k in annotation_fields}

    # Safety net: auto-inject website_id on writes to tables that have that
    # column, so AI-generated forms don't have to remember to send it. Resolved
    # from the incoming Host header against the websites.domain column.
    if "website_id" in source_fields and not source_data.get("website_id"):
        from src.db import get_conjure_pool
        host = request.headers.get("host", "").split(":")[0]
        if host:
            pool = await get_conjure_pool()
            website_row = await pool.fetchrow(
                "SELECT id FROM websites WHERE domain = $1", host
            )
            if website_row:
                source_data["website_id"] = str(website_row["id"])

    visible_source = [f for f in visible if f not in annotation_fields]
    kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
    row = await handler.create_row(connection_id, config, schema, table, visible_source, source_data, **kw)
    if not row:
        raise HTTPException(status_code=400, detail="No valid fields provided")

    # Save annotations if we have any and a row key
    row_key = table_meta.get("row_key")
    if row_key and ann_data:
        rid = str(row.get(row_key, ""))
        if rid:
            merged = await upsert_annotation(connection_id, schema, table, rid, ann_data)
            for field in annotation_fields:
                if field in visible:
                    row[field] = merged.get(field, None)

    return row


# ── UPDATE ───────────────────────────────────────────────────────────────────
# PATCH is aliased to the same handler: the body-handling below is already
# partial-update (only provided fields are written), which is PATCH
# semantics — and the deterministic renderers (plus a lot of already-built
# page code in the wild) emit PATCH for inline row edits, rowToggle, RTE
# saves, image-field writes, and detail submits. Without the alias every
# one of those silently 405'd. Found by the 2026-07-02 component sweep.
@router.put("/{connection_id}/{schema}/{table}/{row_id}")
@router.patch("/{connection_id}/{schema}/{table}/{row_id}")
async def update_row(
    connection_id: str, schema: str, table: str, row_id: str,
    request: Request,
    user_id: str = Depends(require_user_or_public),
    x_group_annotations: Optional[str] = Header(None, alias="x-group-annotations"),
):
    body = await request.json()

    # Determine if this request touches source fields, annotation fields, or both
    # Annotations only require "read" permission — they're the user's own notes
    # Source field updates require "update" permission

    # First resolve with "read" — minimum needed for annotations
    handler, config, visible, table_meta, _, _, conn_type = await _resolve_request(connection_id, schema, table, user_id, "read")
    source_fields, annotation_fields = _split_fields(table_meta)

    source_data = {k: v for k, v in body.items() if k not in annotation_fields and k in source_fields}
    ann_data = {k: v for k, v in body.items() if k in annotation_fields}

    # Unknown fields (not in source or annotation) — treat as annotations if table has a row_key
    unknown_data = {k: v for k, v in body.items() if k not in source_fields and k not in annotation_fields}
    if unknown_data and table_meta.get("row_key"):
        ann_data.update(unknown_data)
        # Auto-create annotation fields in the catalog
        import json as _json
        config_raw, catalog_raw, conn_type = await get_connection_catalog(connection_id)
        for s in catalog_raw.get("schemas", []):
            if s["name"] != schema:
                continue
            for t in s.get("tables", []):
                if t["name"] != table:
                    continue
                existing = [f["name"] for f in t.get("fields", [])]
                for fname in unknown_data:
                    if fname not in existing:
                        val = unknown_data[fname]
                        dtype = "boolean" if isinstance(val, bool) else "integer" if isinstance(val, int) else "text"
                        t["fields"].append({"name": fname, "data_type": dtype, "description": "", "visibility": {}, "source": "annotation"})
                # Auto-set row_key if not set — guess from common ID field names
                if not t.get("row_key"):
                    for candidate in ["id", "Id", "ID", "modelId", "arn"]:
                        if candidate in existing:
                            t["row_key"] = candidate
                            break
                from src.db import get_conjure_pool as _get_pool
                _pool = await _get_pool()
                await _pool.execute(
                    "UPDATE connections SET catalog = $1::jsonb, updated_at = now() WHERE id = $2",
                    _json.dumps(catalog_raw), connection_id
                )
                break

    # If touching source fields, check update permission — but don't fail if we also have annotations
    row = None
    if source_data:
        try:
            handler2, config2, visible2, table_meta2, _, _, conn_type2 = await _resolve_request(connection_id, schema, table, user_id, "update")
            visible_source = [f for f in visible2 if f not in annotation_fields]
            kw = {"table_meta": table_meta2} if conn_type2 in _TABLE_META_TYPES else {}
            try:
                row = await handler2.update_row(connection_id, config2, schema, table, visible_source, row_id, source_data, **kw)
            except (ValueError, NotImplementedError):
                pass  # Read-only source, fall through to annotations
        except HTTPException:
            # No update permission — silently ignore source fields, proceed with annotations
            pass

    # Annotations — anyone who can read can write these
    shared = x_group_annotations == 'true'
    row_key = table_meta.get("row_key")
    if row_key and ann_data:
        merged = await upsert_annotation(connection_id, schema, table, row_id, ann_data,
                                         user_id=user_id, shared=shared)
        if row is None:
            visible_source = [f for f in visible if f not in annotation_fields]
            kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
            row = await handler.read_row(connection_id, config, schema, table, visible_source, row_id, **kw)
            if not row:
                row = {}
        for field in annotation_fields:
            if field in visible:
                row[field] = merged.get(field, None)

    if not row and not ann_data:
        raise HTTPException(status_code=404, detail="Row not found or no valid fields")
    if not row:
        visible_source = [f for f in visible if f not in annotation_fields]
        kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
        row = await handler.read_row(connection_id, config, schema, table, visible_source, row_id, **kw)
        if not row:
            row = {}
        visible_annotations = [f for f in annotation_fields if f in visible]
        row_key = table_meta.get("row_key")
        if row_key and visible_annotations:
            ann = await get_annotation(connection_id, schema, table, row_id,
                                       user_id=user_id, shared=shared)
            for field in visible_annotations:
                row[field] = ann.get(field, None)
    return row


# ── DELETE ───────────────────────────────────────────────────────────────────
@router.delete("/{connection_id}/{schema}/{table}/{row_id}")
async def delete_row(
    connection_id: str, schema: str, table: str, row_id: str,
    user_id: str = Depends(require_user_or_public),
):
    handler, config, visible, table_meta, _, _, conn_type = await _resolve_request(connection_id, schema, table, user_id, "delete")
    kw = {"table_meta": table_meta} if conn_type in _TABLE_META_TYPES else {}
    result = await handler.delete_row(connection_id, config, schema, table, row_id, **kw)
    if not result:
        raise HTTPException(status_code=404, detail="Row not found")
    return {"deleted": result}


