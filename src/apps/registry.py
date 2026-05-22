"""Database operations on the module_cj_apps schema.

These functions run against the publisher tenant's database (the one
where module_cj_apps is installed). They're plain CRUD over the apps,
app_versions, and app_subscriptions tables. The pool passed in must
be the publisher tenant's pool — see get_publisher_pool() in publisher.py.
"""

import json
from typing import Optional

import asyncpg


# ── Apps ─────────────────────────────────────────────────────────────────────

async def create_app(pool: asyncpg.Pool, slug: str, name: str,
                     description: Optional[str] = None) -> dict:
    row = await pool.fetchrow(
        """INSERT INTO module_cj_apps.apps (slug, name, description)
           VALUES ($1, $2, $3)
           RETURNING uuid, slug, name, description, current_version,
                     publishing_lock_at, created_at, updated_at""",
        slug, name, description,
    )
    return dict(row)


async def list_apps(pool: asyncpg.Pool) -> list[dict]:
    rows = await pool.fetch(
        """SELECT uuid, slug, name, description, current_version,
                  publishing_lock_at, created_at, updated_at
             FROM module_cj_apps.apps
             ORDER BY slug"""
    )
    return [dict(r) for r in rows]


async def get_app_by_slug(pool: asyncpg.Pool, slug: str) -> Optional[dict]:
    row = await pool.fetchrow(
        """SELECT uuid, slug, name, description, current_version,
                  publishing_lock_at, created_at, updated_at
             FROM module_cj_apps.apps WHERE slug = $1""",
        slug,
    )
    return dict(row) if row else None


async def get_app_by_uuid(pool: asyncpg.Pool, uuid: str) -> Optional[dict]:
    row = await pool.fetchrow(
        """SELECT uuid, slug, name, description, current_version,
                  publishing_lock_at, created_at, updated_at
             FROM module_cj_apps.apps WHERE uuid = $1""",
        uuid,
    )
    return dict(row) if row else None


async def set_current_version(pool: asyncpg.Pool, app_uuid: str, version: str) -> None:
    await pool.execute(
        """UPDATE module_cj_apps.apps
              SET current_version = $2, updated_at = now()
            WHERE uuid = $1""",
        app_uuid, version,
    )


# ── Publish lock ─────────────────────────────────────────────────────────────

async def try_acquire_publish_lock(pool: asyncpg.Pool, app_uuid: str) -> bool:
    """Mark this app as publishing-in-progress. Returns False if already
    locked (a publish is already running for this app)."""
    row = await pool.fetchrow(
        """UPDATE module_cj_apps.apps
              SET publishing_lock_at = now()
            WHERE uuid = $1 AND publishing_lock_at IS NULL
            RETURNING uuid""",
        app_uuid,
    )
    return row is not None


async def release_publish_lock(pool: asyncpg.Pool, app_uuid: str) -> None:
    await pool.execute(
        """UPDATE module_cj_apps.apps
              SET publishing_lock_at = NULL
            WHERE uuid = $1""",
        app_uuid,
    )


# ── Versions ─────────────────────────────────────────────────────────────────

async def record_version(pool: asyncpg.Pool, app_uuid: str, version: str,
                         bundle_s3_key: str, required_modules: list[dict],
                         notes: Optional[str] = None) -> None:
    """Insert (or update if already present) a version row."""
    await pool.execute(
        """INSERT INTO module_cj_apps.app_versions
               (app_uuid, version, bundle_s3_key, required_modules, notes)
           VALUES ($1, $2, $3, $4::jsonb, $5)
           ON CONFLICT (app_uuid, version) DO UPDATE
              SET bundle_s3_key    = EXCLUDED.bundle_s3_key,
                  required_modules = EXCLUDED.required_modules,
                  notes            = EXCLUDED.notes""",
        app_uuid, version, bundle_s3_key,
        json.dumps(required_modules), notes,
    )


async def list_versions(pool: asyncpg.Pool, app_uuid: str) -> list[dict]:
    rows = await pool.fetch(
        """SELECT app_uuid, version, bundle_s3_key, required_modules,
                  notes, published_at
             FROM module_cj_apps.app_versions
            WHERE app_uuid = $1
            ORDER BY published_at DESC""",
        app_uuid,
    )
    out = []
    for r in rows:
        d = dict(r)
        if isinstance(d.get("required_modules"), str):
            d["required_modules"] = json.loads(d["required_modules"])
        out.append(d)
    return out


# ── Subscriptions ────────────────────────────────────────────────────────────

async def add_subscription(pool: asyncpg.Pool, app_uuid: str, tenant_id: str) -> None:
    await pool.execute(
        """INSERT INTO module_cj_apps.app_subscriptions (app_uuid, tenant_id)
           VALUES ($1, $2)
           ON CONFLICT (app_uuid, tenant_id) DO NOTHING""",
        app_uuid, tenant_id,
    )


async def remove_subscription(pool: asyncpg.Pool, app_uuid: str, tenant_id: str) -> None:
    await pool.execute(
        """DELETE FROM module_cj_apps.app_subscriptions
            WHERE app_uuid = $1 AND tenant_id = $2""",
        app_uuid, tenant_id,
    )


async def list_subscriptions(pool: asyncpg.Pool, app_uuid: str) -> list[dict]:
    rows = await pool.fetch(
        """SELECT app_uuid, tenant_id, subscribed_at, last_installed_version,
                  last_install_attempted_at, last_install_succeeded_at, last_error
             FROM module_cj_apps.app_subscriptions
            WHERE app_uuid = $1
            ORDER BY tenant_id""",
        app_uuid,
    )
    return [dict(r) for r in rows]


async def list_subscribed_tenant_ids(pool: asyncpg.Pool, app_uuid: str) -> list[str]:
    rows = await pool.fetch(
        """SELECT tenant_id FROM module_cj_apps.app_subscriptions
            WHERE app_uuid = $1""",
        app_uuid,
    )
    return [r["tenant_id"] for r in rows]


async def update_subscription_status(pool: asyncpg.Pool, app_uuid: str,
                                     tenant_id: str, version: str,
                                     succeeded: bool, error: Optional[str] = None) -> None:
    """Record the outcome of a per-tenant install attempt."""
    if succeeded:
        await pool.execute(
            """UPDATE module_cj_apps.app_subscriptions
                  SET last_installed_version    = $3,
                      last_install_attempted_at = now(),
                      last_install_succeeded_at = now(),
                      last_error                = NULL
                WHERE app_uuid = $1 AND tenant_id = $2""",
            app_uuid, tenant_id, version,
        )
    else:
        await pool.execute(
            """UPDATE module_cj_apps.app_subscriptions
                  SET last_install_attempted_at = now(),
                      last_error                = $3
                WHERE app_uuid = $1 AND tenant_id = $2""",
            app_uuid, tenant_id, error or "(unknown error)",
        )
