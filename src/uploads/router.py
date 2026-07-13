import csv
import io
import json
import re
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel
from src.db import get_conjure_pool
from src.auth import require_builder
from src.upload_limits import get_upload_limits, enforce_bytes, enforce_rows

router = APIRouter(prefix="/uploads", tags=["uploads"], dependencies=[Depends(require_builder)])


def _sanitize_name(name: str) -> str:
    """Lowercase, replace non-alphanumeric with underscores, collapse multiples."""
    name = re.sub(r'[^a-z0-9]', '_', name.lower().strip())
    name = re.sub(r'_+', '_', name).strip('_')
    return name or 'table'


def _infer_type(values: list[str]) -> str:
    """Infer a Postgres column type from sample values."""
    non_empty = [v.strip() for v in values if v and v.strip()]
    if not non_empty:
        return 'text'

    # Try integer
    try:
        for v in non_empty:
            int(v.replace(',', ''))
        return 'bigint'
    except ValueError:
        pass

    # Try float
    try:
        for v in non_empty:
            float(v.replace(',', ''))
        return 'numeric'
    except ValueError:
        pass

    # Try boolean
    bool_vals = {'true', 'false', 'yes', 'no', '1', '0', 't', 'f'}
    if all(v.lower() in bool_vals for v in non_empty):
        return 'boolean'

    # Try date/datetime
    date_formats = ['%Y-%m-%d', '%m/%d/%Y', '%m-%d-%Y', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S']
    for fmt in date_formats:
        try:
            for v in non_empty[:20]:
                datetime.strptime(v.strip(), fmt)
            return 'timestamptz' if ' ' in fmt else 'date'
        except ValueError:
            continue

    return 'text'


def _parse_csv(content: bytes) -> tuple[list[str], list[list[str]]]:
    """Parse CSV bytes into headers and rows."""
    text = content.decode('utf-8-sig')
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        raise ValueError("Empty file")
    return rows[0], rows[1:]


def _parse_xlsx(content: bytes) -> tuple[list[str], list[list[str]]]:
    """Parse XLSX bytes into headers and rows."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.active
    rows = []
    for row in ws.iter_rows(values_only=True):
        rows.append([str(c) if c is not None else '' for c in row])
    wb.close()
    if not rows:
        raise ValueError("Empty file")
    return rows[0], rows[1:]


def _cast_value(val: str, col_type: str):
    """Cast a string value to the appropriate Python type for asyncpg."""
    if not val or not val.strip():
        return None
    val = val.strip()
    if col_type == 'bigint':
        return int(val.replace(',', ''))
    elif col_type == 'numeric':
        return float(val.replace(',', ''))
    elif col_type == 'boolean':
        return val.lower() in ('true', 'yes', '1', 't')
    elif col_type in ('date', 'timestamptz'):
        date_formats = ['%Y-%m-%d', '%m/%d/%Y', '%m-%d-%Y', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S']
        for fmt in date_formats:
            try:
                return datetime.strptime(val, fmt)
            except ValueError:
                continue
        return val
    return val


@router.post("/preview")
async def preview_upload(file: UploadFile = File(...), user_id: str = Depends(require_builder)):
    """Parse a spreadsheet and return column names, inferred types, and sample rows."""
    pool = await get_conjure_pool()
    limits = await get_upload_limits(pool)

    content = await file.read()
    enforce_bytes(len(content), limits["max_upload_bytes"])

    filename = file.filename or "upload"
    if filename.lower().endswith('.xlsx'):
        headers, rows = _parse_xlsx(content)
    elif filename.lower().endswith('.csv'):
        headers, rows = _parse_csv(content)
    else:
        raise HTTPException(status_code=400, detail="Unsupported file type. Use .csv or .xlsx")

    enforce_rows(len(rows), limits["max_upload_rows"])

    # Get username for table name prefix
    user = await pool.fetchrow("SELECT username FROM users WHERE id = $1", user_id)
    prefix = _sanitize_name(user["username"]) if user else "unknown"

    # Sanitize column names
    columns = []
    for h in headers:
        col_name = _sanitize_name(h)
        if not col_name:
            col_name = 'col'
        # Deduplicate
        base = col_name
        i = 2
        while col_name in [c['name'] for c in columns]:
            col_name = f"{base}_{i}"
            i += 1
        # Infer type from column values
        col_idx = len(columns)
        sample_values = [r[col_idx] if col_idx < len(r) else '' for r in rows[:100]]
        col_type = _infer_type(sample_values)
        columns.append({"name": col_name, "original": h, "type": col_type})

    # Suggest table name from filename
    base_name = _sanitize_name(filename.rsplit('.', 1)[0])
    suggested_table = base_name

    return {
        "suggested_table": suggested_table,
        "prefix": prefix,
        "columns": columns,
        "sample_rows": rows[:10],
        "total_rows": len(rows),
    }


class ConfirmUploadRequest(BaseModel):
    table_name: str
    columns: list[dict]  # [{name, type}]


@router.post("/confirm")
async def confirm_upload(
    file: UploadFile = File(...),
    table_name: str = Form(...),
    columns_json: str = Form(...),
    user_id: str = Depends(require_builder)
):
    """Create the table and insert all rows."""
    pool = await get_conjure_pool()
    limits = await get_upload_limits(pool)

    content = await file.read()
    enforce_bytes(len(content), limits["max_upload_bytes"])

    filename = file.filename or "upload"
    if filename.lower().endswith('.xlsx'):
        headers, rows = _parse_xlsx(content)
    elif filename.lower().endswith('.csv'):
        headers, rows = _parse_csv(content)
    else:
        raise HTTPException(status_code=400, detail="Unsupported file type")

    enforce_rows(len(rows), limits["max_upload_rows"])

    columns = json.loads(columns_json)

    user = await pool.fetchrow("SELECT username FROM users WHERE id = $1", user_id)
    prefix = _sanitize_name(user["username"]) if user else "unknown"
    safe_table = _sanitize_name(table_name)
    full_table_name = f"{prefix}_{safe_table}"

    # Build CREATE TABLE
    col_defs = ['id uuid PRIMARY KEY DEFAULT gen_random_uuid()']
    for col in columns:
        col_name = _sanitize_name(col["name"])
        col_type = col.get("type", "text")
        if col_type not in ('text', 'bigint', 'numeric', 'boolean', 'date', 'timestamptz'):
            col_type = 'text'
        col_defs.append(f'"{col_name}" {col_type}')
    col_defs.append('uploaded_at timestamptz DEFAULT now()')

    create_sql = f'CREATE TABLE "uploads"."{full_table_name}" ({", ".join(col_defs)})'

    # Check if table already exists
    exists = await pool.fetchval(
        "SELECT EXISTS(SELECT 1 FROM information_schema.tables WHERE table_schema = 'uploads' AND table_name = $1)",
        full_table_name
    )
    if exists:
        raise HTTPException(status_code=409, detail=f"Table '{safe_table}' already exists. Choose a different name.")

    await pool.execute(create_sql)

    # Insert rows
    col_names = [_sanitize_name(c["name"]) for c in columns]
    col_types = [c.get("type", "text") for c in columns]
    if rows:
        placeholders = ", ".join(f"${i+1}" for i in range(len(col_names)))
        quoted_cols = ", ".join(f'"{c}"' for c in col_names)
        insert_sql = f'INSERT INTO "uploads"."{full_table_name}" ({quoted_cols}) VALUES ({placeholders})'
        for row in rows:
            values = []
            for i, col_type in enumerate(col_types):
                raw = row[i] if i < len(row) else ''
                values.append(_cast_value(raw, col_type))
            await pool.execute(insert_sql, *values)

    # Update the system connection's catalog (non-fatal — listing endpoint self-heals)
    connection_id = None
    try:
        await _refresh_uploads_catalog(pool)
    except Exception as e:
        print(f"[uploads] Warning: catalog refresh failed: {e}")
    # Return the Uploads connection ID so the frontend can select it immediately
    conn_row = await pool.fetchrow("SELECT id FROM connections WHERE is_builtin = true AND name = 'Uploads'")
    if conn_row:
        connection_id = str(conn_row["id"])

    return {
        "status": "created",
        "table": full_table_name,
        "display_name": safe_table,
        "rows_inserted": len(rows),
        "connection_id": connection_id,
    }


async def _refresh_uploads_catalog(pool):
    """Re-introspect the uploads schema and update the system connection's catalog."""
    from src.admin.introspect import introspect_connection

    conn_row = await pool.fetchrow("SELECT * FROM connections WHERE is_builtin = true AND name = 'Uploads'")
    if not conn_row:
        # Auto-create the Uploads system connection on first upload
        await pool.execute(
            """INSERT INTO connections (name, conn_type, config, is_builtin, catalog)
               VALUES ('Uploads', 'postgres', '{"_system": true}'::jsonb, true, '{"schemas":[]}'::jsonb)"""
        )
        conn_row = await pool.fetchrow("SELECT * FROM connections WHERE is_builtin = true AND name = 'Uploads'")

    config = conn_row["config"]
    if isinstance(config, str):
        config = json.loads(config)
    config["_system"] = True

    new_catalog = await introspect_connection("postgres", config)

    # Filter to only the uploads schema
    new_catalog["schemas"] = [s for s in new_catalog.get("schemas", []) if s["name"] == "uploads"]

    # Get all roles so we can auto-grant permissions on new upload tables
    all_roles = await pool.fetch("SELECT name FROM roles")
    all_role_names = [r["name"] for r in all_roles]
    full_crud = {rn: {"read": True, "create": True, "update": True, "delete": True} for rn in all_role_names}

    # Preserve existing catalog metadata (permissions, descriptions, visibility)
    old_catalog = conn_row["catalog"] or {}
    if isinstance(old_catalog, str):
        old_catalog = json.loads(old_catalog)

    old_tables = {}
    for s in old_catalog.get("schemas", []):
        for t in s.get("tables", []):
            old_tables[(s["name"], t["name"])] = t

    for s in new_catalog.get("schemas", []):
        for t in s.get("tables", []):
            old_t = old_tables.get((s["name"], t["name"]))
            if old_t:
                if old_t.get("permissions"):
                    t["permissions"] = old_t["permissions"]
                if old_t.get("description"):
                    t["description"] = old_t["description"]
                if old_t.get("row_key"):
                    t["row_key"] = old_t["row_key"]
                old_fields = {f["name"]: f for f in old_t.get("fields", [])}
                for f in t.get("fields", []):
                    old_f = old_fields.get(f["name"])
                    if old_f and old_f.get("visibility"):
                        f["visibility"] = old_f["visibility"]
            else:
                # New table — auto-grant full CRUD to all roles and set row_key
                t["permissions"] = full_crud
                t["row_key"] = "id"

    await pool.execute(
        "UPDATE connections SET catalog = $1::jsonb, updated_at = now() WHERE id = $2",
        json.dumps(new_catalog), str(conn_row["id"])
    )
