"""
Simple numbered-file migration system.

Reads sql/migrations/*.sql, checks schema_version table,
applies any migrations with version > current, records each.
"""

import asyncpg
from pathlib import Path
import re

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "sql" / "migrations"


async def get_current_version(pool: asyncpg.Pool) -> int:
    """Return the highest applied migration version, or 0 if none."""
    try:
        row = await pool.fetchval("SELECT MAX(version) FROM schema_version")
        return row or 0
    except asyncpg.UndefinedTableError:
        return 0


async def apply_migrations(pool: asyncpg.Pool) -> list[str]:
    """Apply all pending migrations. Returns list of descriptions applied."""
    if not MIGRATIONS_DIR.exists():
        return []

    current = await get_current_version(pool)

    # Find all migration files: NNN_description.sql
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    applied = []

    for f in files:
        match = re.match(r"^(\d+)", f.stem)
        if not match:
            continue
        version = int(match.group(1))
        if version <= current:
            continue

        sql = f.read_text()
        description = f.stem[len(match.group(1)):].strip("_- ").replace("_", " ")

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_version (version, description) VALUES ($1, $2)",
                    version, description
                )

        applied.append(f"v{version}: {description}")

    return applied
