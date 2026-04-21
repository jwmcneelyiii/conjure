#!/usr/bin/env python3
"""One-time migration: move base64 media rows to S3.

For each tenant, finds media rows that have data_url but no s3_key,
decodes the base64, uploads to S3, and updates the row.

Usage:
    python -m scripts.migrate_media_to_s3

Requires MEDIA_S3_BUCKET and TENANTS_S3_BUCKET env vars.
"""

import asyncio
import base64
import os
import sys

# Ensure project root is on the path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

import asyncpg
from src.tenants_store import read_tenants
from src.db import _get_ssm_parameter, _build_connect_kwargs
from src import media_store


async def migrate_tenant(tenant_id: str, config: dict):
    """Migrate all base64 media for a single tenant to S3."""
    config = {**config, "id": tenant_id}
    kwargs = _build_connect_kwargs(config)
    pool = await asyncpg.create_pool(**kwargs)
    try:
        rows = await pool.fetch(
            "SELECT id, name, mime_type, data_url FROM media "
            "WHERE s3_key IS NULL AND data_url IS NOT NULL AND deleted_at IS NULL"
        )
        if not rows:
            print(f"  {tenant_id}: no media to migrate")
            return

        print(f"  {tenant_id}: migrating {len(rows)} items...")
        for row in rows:
            data_url = row["data_url"]
            parts = data_url.split(",", 1)
            if len(parts) != 2:
                print(f"    skipping {row['id']} — malformed data_url")
                continue
            raw = base64.b64decode(parts[1])
            s3_key = media_store.make_s3_key(tenant_id, row["name"])
            media_store.upload_object(s3_key, raw, row["mime_type"])
            await pool.execute(
                "UPDATE media SET s3_key = $1, data_url = NULL WHERE id = $2",
                s3_key, row["id"],
            )
            print(f"    migrated {row['id']} -> {s3_key}")
        print(f"  {tenant_id}: done")
    finally:
        await pool.close()


async def main():
    tenants = read_tenants()
    print(f"Migrating media for {len(tenants)} tenant(s)...")
    for tenant_id, config in tenants.items():
        await migrate_tenant(tenant_id, config)
    print("Migration complete.")


if __name__ == "__main__":
    asyncio.run(main())
