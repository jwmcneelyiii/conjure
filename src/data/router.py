from fastapi import APIRouter, HTTPException, Header, Query, Request
from typing import Optional
from src.data.permissions import (
    get_user_roles, get_connection_catalog,
    check_table_permission, get_visible_fields,
)
from src.data.handlers import postgres as pg_handler
from src.data.handlers import api as api_handler
from src.data.handlers import aws as aws_handler
from src.data.handlers import script as script_handler

router = APIRouter(prefix="/data", tags=["data"])

# Handler dispatch by connection type
HANDLERS = {
    "postgres": pg_handler,
    "api": api_handler,
    "aws": aws_handler,
    "script": script_handler,
}


async def _resolve_request(connection_id: str, schema: str, table: str,
                           user_id: str, operation: str):
    """Common setup: load roles, catalog, check permission, return handler + config + visible fields."""
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing x-user-id header")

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

    return handler, config, visible


# ── READ ─────────────────────────────────────────────────────────────────────
@router.get("/{connection_id}/{schema}/{table}")
async def read_rows(
    connection_id: str, schema: str, table: str,
    x_user_id: str = Header(..., alias="x-user-id"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    order_by: Optional[str] = Query(None),
    order_dir: Optional[str] = Query("asc"),
):
    handler, config, visible = await _resolve_request(connection_id, schema, table, x_user_id, "read")
    return await handler.read_rows(connection_id, config, schema, table, visible, limit, offset, order_by, order_dir)


# ── READ SINGLE ──────────────────────────────────────────────────────────────
@router.get("/{connection_id}/{schema}/{table}/{row_id}")
async def read_row(
    connection_id: str, schema: str, table: str, row_id: str,
    x_user_id: str = Header(..., alias="x-user-id"),
):
    handler, config, visible = await _resolve_request(connection_id, schema, table, x_user_id, "read")
    row = await handler.read_row(connection_id, config, schema, table, visible, row_id)
    if not row:
        raise HTTPException(status_code=404, detail="Row not found")
    return row


# ── CREATE ───────────────────────────────────────────────────────────────────
@router.post("/{connection_id}/{schema}/{table}")
async def create_row(
    connection_id: str, schema: str, table: str,
    request: Request,
    x_user_id: str = Header(..., alias="x-user-id"),
):
    handler, config, visible = await _resolve_request(connection_id, schema, table, x_user_id, "create")
    body = await request.json()
    row = await handler.create_row(connection_id, config, schema, table, visible, body)
    if not row:
        raise HTTPException(status_code=400, detail="No valid fields provided")
    return row


# ── UPDATE ───────────────────────────────────────────────────────────────────
@router.put("/{connection_id}/{schema}/{table}/{row_id}")
async def update_row(
    connection_id: str, schema: str, table: str, row_id: str,
    request: Request,
    x_user_id: str = Header(..., alias="x-user-id"),
):
    handler, config, visible = await _resolve_request(connection_id, schema, table, x_user_id, "update")
    body = await request.json()
    row = await handler.update_row(connection_id, config, schema, table, visible, row_id, body)
    if not row:
        raise HTTPException(status_code=404, detail="Row not found or no valid fields")
    return row


# ── DELETE ───────────────────────────────────────────────────────────────────
@router.delete("/{connection_id}/{schema}/{table}/{row_id}")
async def delete_row(
    connection_id: str, schema: str, table: str, row_id: str,
    x_user_id: str = Header(..., alias="x-user-id"),
):
    handler, config, visible = await _resolve_request(connection_id, schema, table, x_user_id, "delete")
    result = await handler.delete_row(connection_id, config, schema, table, row_id)
    if not result:
        raise HTTPException(status_code=404, detail="Row not found")
    return {"deleted": result}
