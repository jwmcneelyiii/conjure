import asyncio
import boto3
from functools import partial


def _get_client(config: dict):
    """Create a boto3 client from config."""
    session = boto3.Session(
        profile_name=config.get("profile"),
        region_name=config.get("region", "us-west-2"),
    )
    return session.client(config["service"])


def _filter_fields(row: dict, visible_fields: list[str]) -> dict:
    return {k: v for k, v in row.items() if k in visible_fields}


# ── Service-specific fetchers ────────────────────────────────────────────────
# Each returns a list of dicts. Add more as needed.

def _fetch_bedrock_models(client, **kwargs) -> list[dict]:
    resp = client.list_foundation_models()
    models = resp.get("modelSummaries", [])
    # Flatten to simple dicts
    return [
        {
            "modelId": m.get("modelId", ""),
            "modelName": m.get("modelName", ""),
            "providerName": m.get("providerName", ""),
            "inputModalities": ", ".join(m.get("inputModalities", [])),
            "outputModalities": ", ".join(m.get("outputModalities", [])),
            "responseStreamingSupported": m.get("responseStreamingSupported", False),
            "modelLifecycle": m.get("modelLifecycle", {}).get("status", ""),
            "inferenceTypesSupported": ", ".join(m.get("inferenceTypesSupported", [])),
        }
        for m in models
    ]


def _fetch_bedrock_single(client, row_id: str) -> dict | None:
    try:
        m = client.get_foundation_model(modelIdentifier=row_id)
        d = m.get("modelDetails", {})
        return {
            "modelId": d.get("modelId", ""),
            "modelName": d.get("modelName", ""),
            "providerName": d.get("providerName", ""),
            "inputModalities": ", ".join(d.get("inputModalities", [])),
            "outputModalities": ", ".join(d.get("outputModalities", [])),
            "responseStreamingSupported": d.get("responseStreamingSupported", False),
            "modelLifecycle": d.get("modelLifecycle", {}).get("status", ""),
            "inferenceTypesSupported": ", ".join(d.get("inferenceTypesSupported", [])),
            "customizationsSupported": ", ".join(d.get("customizationsSupported", [])),
        }
    except Exception:
        return None


# Map of service.table -> fetcher function
FETCHERS = {
    "bedrock.models": _fetch_bedrock_models,
}

SINGLE_FETCHERS = {
    "bedrock.models": _fetch_bedrock_single,
}


async def _run_sync(func, *args, **kwargs):
    """Run a synchronous boto3 call in a thread."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, partial(func, *args, **kwargs))


async def read_rows(connection_id: str, config: dict, schema: str, table: str,
                    visible_fields: list[str], limit: int, offset: int,
                    order_by: str = None, order_dir: str = "asc",
                    where_filters=None) -> list[dict]:
    if where_filters:
        from fastapi import HTTPException
        raise HTTPException(
            status_code=400,
            detail="where= is not supported on AWS connections; filter client-side.",
        )
    key = f"{schema}.{table}"
    fetcher = FETCHERS.get(key)
    if not fetcher:
        raise ValueError(f"No AWS fetcher for {key}")

    client = _get_client(config)
    rows = await _run_sync(fetcher, client)

    # Apply field filtering
    rows = [_filter_fields(r, visible_fields) for r in rows]

    # Apply offset/limit
    rows = rows[offset:offset + limit]

    return rows


async def read_row(connection_id: str, config: dict, schema: str, table: str,
                   visible_fields: list[str], row_id: str) -> dict | None:
    key = f"{schema}.{table}"
    fetcher = SINGLE_FETCHERS.get(key)
    if not fetcher:
        # Fallback: read all and find by modelId or id
        all_rows = await read_rows(connection_id, config, schema, table, visible_fields, 1000, 0)
        for row in all_rows:
            if row.get("modelId") == row_id or row.get("id") == row_id:
                return row
        return None

    client = _get_client(config)
    row = await _run_sync(fetcher, client, row_id)
    if row:
        return _filter_fields(row, visible_fields)
    return None


async def create_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], data: dict) -> dict | None:
    raise ValueError("Create not supported for AWS resources")


async def update_row(connection_id: str, config: dict, schema: str, table: str,
                     visible_fields: list[str], row_id: str, data: dict) -> dict | None:
    raise ValueError("Update not supported for AWS resources")


async def delete_row(connection_id: str, config: dict, schema: str, table: str,
                     row_id: str) -> str | None:
    raise ValueError("Delete not supported for AWS resources")
