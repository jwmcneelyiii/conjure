import httpx

# Persistent async client
_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=30.0)
    return _client


def _build_url(config: dict, schema: str, table: str, row_id: str = None,
               table_meta: dict | None = None) -> str:
    """Build the target URL from the config and path components.

    Config can include:
      base_url: required, e.g. "https://jsonplaceholder.typicode.com"
      path_template: optional, e.g. "/{table}" or "/{schema}/{table}"
                     defaults to "/{table}"

    If `table_meta["path"]` is set (populated by the OpenAPI introspector for
    multi-segment resources like `/v1/metrics/summary`), it overrides the
    template — those paths can't be expressed by the single-segment
    template+table name pattern.
    """
    base = config["base_url"].rstrip("/")
    if table_meta and table_meta.get("path"):
        path = table_meta["path"]
    else:
        template = config.get("path_template", "/{table}")
        path = template.replace("{schema}", schema).replace("{table}", table)
    url = base + path
    if row_id:
        url += f"/{row_id}"
    return url


def _build_headers(config: dict) -> dict:
    """Build request headers from config (API keys, auth tokens, etc.)."""
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if config.get("api_key_header") and config.get("api_key"):
        headers[config["api_key_header"]] = config["api_key"]
    if config.get("bearer_token"):
        headers["Authorization"] = f"Bearer {config['bearer_token']}"
    return headers


def _filter_fields(row: dict, visible_fields: list[str]) -> dict:
    """Filter a response object to only include visible fields."""
    return {k: v for k, v in row.items() if k in visible_fields}


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc",
                    where_filters=None, table_meta: dict | None = None) -> list[dict]:
    # Server-side where= filter not implemented on API connections — each
    # upstream API has its own query language, so the AI should filter
    # the returned rows client-side.
    if where_filters:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=400,
            detail="where= is not supported on API connections; filter client-side.",
        )
    client = _get_client()
    url = _build_url(config, schema, table, table_meta=table_meta)

    # Pass pagination as query params — many APIs support these
    params = {}
    if limit:
        params["_limit"] = limit
    if offset:
        params["_start"] = offset
    if order_by:
        params["_sort"] = order_by
        params["_order"] = order_dir or "asc"

    resp = await client.get(url, headers=_build_headers(config), params=params)
    resp.raise_for_status()
    data = resp.json()

    # Three response shapes to handle:
    #   1. A plain JSON array               → use as-is
    #   2. A paginated envelope             → unwrap data/results/items
    #      e.g. {"data": [...], "total": 9999}
    #   3. A single-object endpoint         → wrap as a one-row list
    #      e.g. /metrics/summary returning {"facilities_count": 203, ...}
    # The previous version always tried to unwrap dicts, which silently
    # turned a single-object response into [] when none of the envelope
    # keys were present.
    if isinstance(data, dict):
        for key in ("data", "results", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        data = [data]

    return [_filter_fields(row, visible_fields) for row in data]


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str,
                   table_meta: dict | None = None) -> dict | None:
    client = _get_client()
    url = _build_url(config, schema, table, row_id, table_meta=table_meta)
    resp = await client.get(url, headers=_build_headers(config))
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    data = resp.json()
    return _filter_fields(data, visible_fields)


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict,
                     table_meta: dict | None = None) -> dict | None:
    client = _get_client()
    url = _build_url(config, schema, table, table_meta=table_meta)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    resp = await client.post(url, headers=_build_headers(config), json=allowed)
    resp.raise_for_status()
    result = resp.json()
    return _filter_fields(result, visible_fields)


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict,
                     table_meta: dict | None = None) -> dict | None:
    client = _get_client()
    url = _build_url(config, schema, table, row_id, table_meta=table_meta)
    allowed = {k: v for k, v in data.items() if k in visible_fields}
    if not allowed:
        return None
    resp = await client.put(url, headers=_build_headers(config), json=allowed)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    result = resp.json()
    return _filter_fields(result, visible_fields)


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str, table_meta: dict | None = None) -> str | None:
    client = _get_client()
    url = _build_url(config, schema, table, row_id, table_meta=table_meta)
    resp = await client.delete(url, headers=_build_headers(config))
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return row_id
