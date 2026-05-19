"""Per-tenant upload caps.

One ceiling for per-file bytes (any upload surface), one ceiling for
per-file rows (data-ingest path only). Stored on the singleton
`tenant_settings` row inside each tenant's own DB; superadmin sets them
per plan via the Tenants tab.

Pre-migration safety: if a tenant database hasn't run migration 022 yet,
the columns are missing — fall back to defaults so uploads keep working
until the schema catches up.
"""

import asyncpg
from fastapi import HTTPException


DEFAULT_MAX_UPLOAD_BYTES  = 10_000_000      # 10 MB per file
DEFAULT_MAX_UPLOAD_ROWS   = 100_000         # rows per CSV/XLSX
DEFAULT_MAX_STORAGE_BYTES = 10_000_000_000  # 10 GB total S3 footprint


async def get_upload_limits(pool) -> dict:
    """Return the tenant's upload caps as a dict.

    Always returns all keys. Falls back to defaults if the row or columns
    are missing.
    """
    try:
        row = await pool.fetchrow(
            "SELECT max_upload_bytes, max_upload_rows, max_storage_bytes "
            "FROM tenant_settings WHERE id = 1"
        )
    except asyncpg.exceptions.UndefinedColumnError:
        # Older schema: try with only the columns that exist.
        try:
            row = await pool.fetchrow(
                "SELECT max_upload_bytes, max_upload_rows FROM tenant_settings WHERE id = 1"
            )
            return {
                "max_upload_bytes":  int(row["max_upload_bytes"]) if row and row["max_upload_bytes"] is not None else DEFAULT_MAX_UPLOAD_BYTES,
                "max_upload_rows":   int(row["max_upload_rows"])  if row and row["max_upload_rows"]  is not None else DEFAULT_MAX_UPLOAD_ROWS,
                "max_storage_bytes": DEFAULT_MAX_STORAGE_BYTES,
            }
        except asyncpg.exceptions.UndefinedColumnError:
            return {
                "max_upload_bytes":  DEFAULT_MAX_UPLOAD_BYTES,
                "max_upload_rows":   DEFAULT_MAX_UPLOAD_ROWS,
                "max_storage_bytes": DEFAULT_MAX_STORAGE_BYTES,
            }
    if not row:
        return {
            "max_upload_bytes":  DEFAULT_MAX_UPLOAD_BYTES,
            "max_upload_rows":   DEFAULT_MAX_UPLOAD_ROWS,
            "max_storage_bytes": DEFAULT_MAX_STORAGE_BYTES,
        }
    return {
        "max_upload_bytes":  int(row["max_upload_bytes"])  if row["max_upload_bytes"]  is not None else DEFAULT_MAX_UPLOAD_BYTES,
        "max_upload_rows":   int(row["max_upload_rows"])   if row["max_upload_rows"]   is not None else DEFAULT_MAX_UPLOAD_ROWS,
        "max_storage_bytes": int(row["max_storage_bytes"]) if row["max_storage_bytes"] is not None else DEFAULT_MAX_STORAGE_BYTES,
    }


async def get_current_storage_bytes(pool) -> int:
    """Sum of non-deleted media in this tenant's S3 footprint.

    Only counts media managed by Conjure — branding images live as data
    URLs in the DB, not in S3.
    """
    val = await pool.fetchval(
        "SELECT COALESCE(SUM(size_bytes), 0) FROM media WHERE deleted_at IS NULL"
    )
    return int(val or 0)


def enforce_bytes(actual_bytes: int, max_bytes: int) -> None:
    """Raise 413 with a structured detail if a file exceeds the byte cap."""
    if actual_bytes > max_bytes:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "upload_too_large",
                "max_bytes": max_bytes,
                "actual_bytes": actual_bytes,
            },
        )


def enforce_rows(actual_rows: int, max_rows: int) -> None:
    """Raise 413 with a structured detail if a row count exceeds the cap."""
    if actual_rows > max_rows:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "upload_too_many_rows",
                "max_rows": max_rows,
                "actual_rows": actual_rows,
            },
        )


def enforce_storage_quota(current_bytes: int, incoming_bytes: int, max_bytes: int) -> None:
    """Raise 413 if accepting this upload would push the tenant past its cap."""
    if current_bytes + incoming_bytes > max_bytes:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "storage_quota_exceeded",
                "max_bytes": max_bytes,
                "current_bytes": current_bytes,
                "incoming_bytes": incoming_bytes,
            },
        )
