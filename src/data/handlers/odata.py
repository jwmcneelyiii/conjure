"""OData (v4) data handler.

Translates the data router's uniform table contract into OData query options
so EntitySets behave like SQL tables on /internal pages:

    read_rows  -> GET  {set}?$select=&$top=&$skip=&$orderby=&$filter=
    read_row   -> GET  {set}(<key>)?$select=
    create_row -> POST {set}
    update_row -> PATCH {set}(<key>)        (merge semantics)
    delete_row -> DELETE {set}(<key>)

Row addressing is type-aware: string keys are quoted (`('ALFKI')`), numeric /
boolean / guid keys are bare (`(10248)`). Composite-key single-row operations
require the caller to pass the full key predicate as the row_id (e.g.
`OrderID=10248,ProductID=11`); single-key tables — the common case — work with
a plain id.

Not yet supported (v1): dotted-ref `$expand` joins. Dotted field names in the
requested `$select` are dropped, so joined columns come back empty until
expand lands; direct columns are unaffected.
"""
import base64
import httpx

# httpx clients are cached per TLS-verify setting (at most two): on-prem OData
# servers with self-signed certs need verify=False, public services verify=True.
_clients: dict[bool, httpx.AsyncClient] = {}

# data_types (as mapped by introspect_odata) that are written as bare literals
# in OData keys/filters; everything else is single-quoted.
_BARE_TYPES = {"integer", "number", "boolean", "uuid",
               "smallint", "bigint", "real", "double precision", "numeric", "decimal"}


def _get_client(config: dict) -> httpx.AsyncClient:
    verify = str(config.get("verify_ssl", "true")).lower() != "false"
    client = _clients.get(verify)
    if client is None:
        client = httpx.AsyncClient(timeout=30.0, verify=verify, follow_redirects=True)
        _clients[verify] = client
    return client


def _base(config: dict) -> str:
    return config["service_url"].rstrip("/")


def _headers(config: dict, write: bool = False) -> dict:
    headers = {"Accept": "application/json"}
    if write:
        headers["Content-Type"] = "application/json"
        # Ask the service to echo the affected entity back so create/update can
        # return a fresh row instead of an empty 204.
        headers["Prefer"] = "return=representation"
    if config.get("bearer_token"):
        headers["Authorization"] = f"Bearer {config['bearer_token']}"
    elif config.get("username"):
        raw = f"{config['username']}:{config.get('password', '')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
    return headers


def _field_types(table_meta: dict | None) -> dict[str, str]:
    if not table_meta:
        return {}
    return {f["name"]: (f.get("data_type") or "") for f in table_meta.get("fields", [])}


def _literal(value, data_type: str | None) -> str:
    """Format a Python value as an OData literal for a key or $filter."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if (data_type or "").lower() in _BARE_TYPES and not isinstance(value, str):
        return str(value)
    if (data_type or "").lower() in _BARE_TYPES:
        # Numeric/guid arriving as a string from the URL — emit bare if it looks
        # the part, else fall through to quoting so we never produce `(abc)`.
        s = str(value)
        if (data_type or "").lower() == "uuid" or s.replace(".", "", 1).lstrip("-").isdigit():
            return s
    return "'" + str(value).replace("'", "''") + "'"


def _key_segment(table_meta: dict | None, row_id: str) -> str:
    """Build the `(<key>)` URL segment for a single row.

    Single-key tables format the lone key value by its declared type. For
    composite keys the caller passes `col1=v1,col2=v2` with RAW values (the
    renderers' serialized row identity); each value is formatted here by its
    column's declared type so string keys get quoted correctly. Values
    containing ',' or '=' aren't representable in this predicate encoding —
    a predicate that doesn't parse cleanly passes through verbatim (the
    caller may have pre-formatted it).
    """
    key_cols = (table_meta or {}).get("key_columns")
    if key_cols and len(key_cols) > 1:
        types = _field_types(table_meta)
        pairs = []
        for part in row_id.split(","):
            col, eq, val = part.partition("=")
            if not eq:
                return f"({row_id})"
            pairs.append(f"{col}={_literal(val, types.get(col))}")
        return f"({','.join(pairs)})"
    types = _field_types(table_meta)
    row_key = (table_meta or {}).get("row_key")
    return f"({_literal(row_id, types.get(row_key))})"


# OData comparison operators keyed by the router's where-op vocabulary.
_FILTER_OPS = {"eq": "eq", "neq": "ne", "gt": "gt", "gte": "ge", "lt": "lt", "lte": "le"}


def _build_filter(where_filters, types: dict[str, str]) -> str | None:
    """Translate the router's (col, op, value) tuples into an OData $filter."""
    if not where_filters:
        return None
    clauses = []
    for col, op, val in where_filters:
        if op == "is_null":
            clauses.append(f"{col} eq null")
        elif op == "is_not_null":
            clauses.append(f"{col} ne null")
        elif op == "ilike":
            # Closest OData analogue to ILIKE '%x%'. Values are strings here.
            needle = str(val).replace("'", "''")
            clauses.append(f"contains({col},'{needle}')")
        elif op in _FILTER_OPS:
            clauses.append(f"{col} {_FILTER_OPS[op]} {_literal(val, types.get(col))}")
        else:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail=f"Unsupported where op for OData: {op!r}")
    return " and ".join(clauses)


def _select_value(visible_fields: list[str]) -> str | None:
    """$select of the direct (non-dotted) visible fields, or None for all."""
    direct = [f for f in visible_fields if "." not in f]
    return ",".join(direct) if direct else None


def _filter_visible(row: dict, visible_fields: list[str]) -> dict:
    direct = {f for f in visible_fields if "." not in f}
    return {k: v for k, v in row.items() if k in direct}


def _extract_collection(data) -> list[dict]:
    """Pull the row list out of an OData response (v4 `value`, v2 `d.results`)."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("value"), list):
            return data["value"]
        d = data.get("d")
        if isinstance(d, dict) and isinstance(d.get("results"), list):
            return d["results"]
        if isinstance(d, list):
            return d
    return []


def _extract_entity(data) -> dict | None:
    """Pull a single entity out of an OData response (v4 root, v2 `d`)."""
    if not isinstance(data, dict):
        return None
    if "d" in data and isinstance(data["d"], dict):
        return data["d"]
    # v4 returns the entity at the root alongside @odata.* annotations.
    return {k: v for k, v in data.items() if not k.startswith("@odata.")}


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc",
                    where_filters=None, table_meta: dict | None = None) -> list[dict]:
    client = _get_client(config)
    url = f"{_base(config)}/{table}"

    params: dict[str, str] = {}
    sel = _select_value(visible_fields)
    if sel:
        params["$select"] = sel
    if limit:
        params["$top"] = str(limit)
    if offset:
        params["$skip"] = str(offset)
    if order_by:
        params["$orderby"] = f"{order_by} {(order_dir or 'asc').lower()}"
    flt = _build_filter(where_filters, _field_types(table_meta))
    if flt:
        params["$filter"] = flt

    resp = await client.get(url, headers=_headers(config), params=params)
    resp.raise_for_status()
    rows = _extract_collection(resp.json())
    return [_filter_visible(r, visible_fields) for r in rows]


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str,
                   table_meta: dict | None = None) -> dict | None:
    client = _get_client(config)
    url = f"{_base(config)}/{table}{_key_segment(table_meta, row_id)}"
    params = {}
    sel = _select_value(visible_fields)
    if sel:
        params["$select"] = sel
    resp = await client.get(url, headers=_headers(config), params=params)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    entity = _extract_entity(resp.json())
    return _filter_visible(entity, visible_fields) if entity is not None else None


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict,
                     table_meta: dict | None = None) -> dict | None:
    client = _get_client(config)
    url = f"{_base(config)}/{table}"
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    resp = await client.post(url, headers=_headers(config, write=True), json=allowed)
    resp.raise_for_status()
    entity = _extract_entity(resp.json()) if resp.content else None
    # If the service returned 204 with no body, echo back what we sent.
    return _filter_visible(entity, visible_fields) if entity else dict(allowed)


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict,
                     table_meta: dict | None = None) -> dict | None:
    client = _get_client(config)
    url = f"{_base(config)}/{table}{_key_segment(table_meta, row_id)}"
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    # PATCH = merge (only the supplied fields change); PUT would replace the
    # whole entity and blank out everything we didn't send.
    resp = await client.patch(url, headers=_headers(config, write=True), json=allowed)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    entity = _extract_entity(resp.json()) if resp.content else None
    return _filter_visible(entity, visible_fields) if entity else dict(allowed)


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str, table_meta: dict | None = None) -> str | None:
    client = _get_client(config)
    url = f"{_base(config)}/{table}{_key_segment(table_meta, row_id)}"
    resp = await client.delete(url, headers=_headers(config))
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return row_id
