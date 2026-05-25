"""Apply a bundle to a destination tenant.

Per-tenant install runs as one transaction (within reason — module
migrations run via psql subprocess, can't be wrapped in the app DB
transaction; the DB upserts are transactional).

Sequence:

  1. Validate required modules are installed; run any missing migrations
     (from migrations/cj_*/) up to each module's min_migration.
  2. Find each required module's connection UUID on the destination —
     this is the substitution map for connection placeholders.
  3. UPSERT media rows by UUID; upload bytes to destination's media
     S3 prefix.
  4. UPSERT pages by UUID, substituting connection placeholders. Mark
     each page with app_uuid + app_slug + app_version. The page's
     nav_path stays as published; the destination admin can later move
     the enclosing folder if desired.
  5. Delete pages with this app_uuid that are NOT in the new bundle —
     they were removed in this version.
"""

import base64
import json
import subprocess
from pathlib import Path
from typing import Optional

import asyncpg

from src import media_store
from src.apps import connection_refs, store


# All app installs route through this role. Created on every tenant by
# platform migration 028; the install path expects it to exist and fails
# loudly if not. Both page-visibility (pages.role_id) and connection
# permissions (catalog → permissions matrix) get gated by Sandbox.
# Admin's single switch is assigning users to Sandbox.
_SANDBOX_ROLE_NAME = "Sandbox"


class InstallError(Exception):
    """Raised when a per-tenant install fails. Caller logs the message
    against app_subscriptions.last_error."""


# ── Module verification + migrations ─────────────────────────────────────────

def _migrations_dir_for(module_schema: str) -> Path:
    """`module_cj_crm` → `<repo>/migrations/cj_crm/`"""
    short = module_schema.removeprefix("module_")
    return Path(__file__).resolve().parent.parent.parent / "migrations" / short


def _run_module_migrations(database: str, module_schema: str, min_migration: int) -> None:
    """Apply any unapplied migrations for this module on this database,
    up through min_migration. Uses the same machinery as the superadmin
    upgrade-platform endpoint (psql subprocess + _migrations bookkeeping)."""
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
        _get_applied_migrations, _ensure_migrations_table, _record_migration,
    )

    short = module_schema.removeprefix("module_")
    migrations_dir = _migrations_dir_for(module_schema)
    if not migrations_dir.is_dir():
        raise InstallError(
            f"Module '{module_schema}' has no migrations directory at {migrations_dir}"
        )

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")

    _ensure_migrations_table(host_args, env, database, psql)
    applied = _get_applied_migrations(host_args, env, database)
    applied_files = applied.get(short, set())

    sql_files = sorted(migrations_dir.glob("*.sql"))
    # Filter to migrations <= min_migration that haven't been applied
    pending = []
    for f in sql_files:
        try:
            n = int(f.name.split("_", 1)[0])
        except (ValueError, IndexError):
            continue
        if n <= min_migration and f.name not in applied_files:
            pending.append(f)

    for sql_file in pending:
        result = subprocess.run(
            [psql] + host_args + ["-d", database, "-f", str(sql_file),
             "--set", "ON_ERROR_STOP=1"],
            capture_output=True, text=True, env=env,
        )
        if result.returncode != 0:
            raise InstallError(
                f"Module migration {short}/{sql_file.name} failed: "
                f"{result.stderr.strip()}"
            )
        _record_migration(host_args, env, database, psql, short, sql_file.name)


# ── Sandbox role lookup ──────────────────────────────────────────────────────

async def _get_sandbox_role_id(pool: asyncpg.Pool) -> str:
    """Look up the Sandbox role. Installed on every tenant by migration
    028; if it's missing the tenant hasn't been brought up to that
    platform version yet — fail loudly so the operator notices."""
    row = await pool.fetchrow(
        "SELECT id FROM public.roles WHERE name = $1", _SANDBOX_ROLE_NAME
    )
    if not row:
        raise InstallError(
            f"Destination tenant is missing the '{_SANDBOX_ROLE_NAME}' role. "
            f"Apply platform migration 028_sandbox_role.sql via the superadmin "
            f"migration tool, then retry."
        )
    return str(row["id"])


# ── Module connection: auto-create or verify-match ──────────────────────────

def _explicit_connect_config(tenant_cfg: dict) -> dict:
    """Build a non-`_system` config dict for introspect_postgres, with
    explicit credentials resolved from SSM. This lets us introspect a
    destination tenant's DB without messing with the request-scoped
    tenant context variable."""
    from src.db import _get_ssm_parameter
    return {
        "host":     tenant_cfg["host"],
        "port":     tenant_cfg.get("port", 5432),
        "database": tenant_cfg["database"],
        "username": tenant_cfg["username"],
        "password": _get_ssm_parameter(tenant_cfg["password_ssm"]),
    }


async def _introspect_module_schema(tenant_cfg: dict, module_schema: str) -> dict:
    """Introspect the destination tenant's DB, filter to just the
    requested module schema. Returns a catalog dict with a `schemas`
    list containing one schema (or zero if the schema doesn't exist —
    indicates the migration failed silently, caller should treat as
    an error)."""
    from src.admin.introspect import introspect_postgres
    config = _explicit_connect_config(tenant_cfg)
    config["schema"] = module_schema  # introspect_postgres filters when set
    raw = await introspect_postgres(config)
    raw["schemas"] = [
        s for s in raw.get("schemas", []) if s.get("name") == module_schema
    ]
    return raw


def _table_signature(schema: dict) -> set[tuple]:
    """Reduce a schema dict to a comparable set of (table_name, frozenset(column_name)) tuples.
    Used for catalog-vs-actual structural comparison. Permissions,
    descriptions, row_key, ai_hints, etc. are deliberately ignored —
    we only compare the schema shape."""
    sig = set()
    for t in schema.get("tables", []) or []:
        cols = frozenset(
            f.get("name") for f in (t.get("fields") or []) if f.get("source") != "annotation"
        )
        sig.add((t.get("name"), cols))
    return sig


def _grant_sandbox_only(catalog: dict, sandbox_role_name: str) -> dict:
    """Stamp the catalog's tables with permissions = {Sandbox: full CRUD},
    and leave every other role (and the Public column) empty. Mutates
    and returns the catalog."""
    full = {sandbox_role_name: {"read": True, "create": True, "update": True, "delete": True}}
    for s in catalog.get("schemas", []) or []:
        for t in s.get("tables", []) or []:
            t["permissions"] = dict(full)  # fresh dict per table
            if not t.get("row_key"):
                # row_key default — most module tables have `id` as PK
                for f in t.get("fields", []) or []:
                    if f.get("name") == "id":
                        t["row_key"] = "id"
                        break
    return catalog


async def _install_or_verify_connection(pool: asyncpg.Pool, tenant_cfg: dict,
                                        module_schema: str) -> str:
    """For one required module:
      - If a connection already exposes this module on destination,
        verify its catalog structurally matches the real schema; if it
        does, return its UUID untouched. If it doesn't, raise InstallError
        with a clear message.
      - If no connection exposes this module, introspect the schema,
        create a new connection row with Sandbox-only permissions, and
        return its UUID.
    """
    rows = await pool.fetch("SELECT id, name, catalog FROM public.connections")
    existing_id = None
    existing_catalog = None
    for r in rows:
        m = connection_refs.module_for_connection(r["catalog"])
        if m == module_schema:
            existing_id = str(r["id"])
            cat = r["catalog"]
            if isinstance(cat, str):
                cat = json.loads(cat)
            existing_catalog = cat
            break

    fresh = await _introspect_module_schema(tenant_cfg, module_schema)
    fresh_schemas = fresh.get("schemas", [])
    if not fresh_schemas:
        raise InstallError(
            f"Module '{module_schema}' is not present on destination tenant "
            f"after migrations ran. Check the migration files in "
            f"migrations/{module_schema.removeprefix('module_')}/ for errors."
        )
    fresh_schema = fresh_schemas[0]

    if existing_id is not None:
        # Verify the existing catalog matches the real schema.
        existing_schemas = (existing_catalog or {}).get("schemas", [])
        existing_match = next(
            (s for s in existing_schemas if s.get("name") == module_schema), None
        )
        if existing_match is None:
            raise InstallError(
                f"Connection for '{module_schema}' exists but its catalog has "
                f"no entry for that schema. Re-introspect the connection in the "
                f"admin UI, then retry."
            )
        if _table_signature(existing_match) != _table_signature(fresh_schema):
            raise InstallError(
                f"Connection for '{module_schema}' exists but its catalog is "
                f"out of sync with the underlying schema. Re-introspect the "
                f"connection in the admin UI, then retry."
            )
        # Match — leave it alone (do not touch permissions or any other field).
        return existing_id

    # No existing connection — create one with Sandbox-only permissions.
    _grant_sandbox_only(fresh, _SANDBOX_ROLE_NAME)
    name = _human_name_for_module(module_schema)
    row = await pool.fetchrow(
        """INSERT INTO public.connections (name, conn_type, config, catalog, is_builtin)
           VALUES ($1, 'postgres', '{"_system": true}'::jsonb, $2::jsonb, false)
           RETURNING id""",
        name, json.dumps(fresh),
    )
    return str(row["id"])


def _human_name_for_module(module_schema: str) -> str:
    """`module_cj_crm` → `CRM`; `module_cj_project_manager` → `Project Manager`."""
    short = module_schema.removeprefix("module_cj_")
    parts = short.split("_")
    # Heuristic: if a part is short (≤3 chars), uppercase it as an acronym.
    return " ".join(p.upper() if len(p) <= 3 else p.capitalize() for p in parts)


# ── Media upsert ─────────────────────────────────────────────────────────────

async def _upsert_media(pool: asyncpg.Pool, tenant_id: str,
                        slug: str, version: str, bundle_media: list[dict]) -> None:
    """For each media in the bundle: insert (or no-op if exists) the
    media row by UUID, and upload bytes to destination's S3 prefix."""

    for m in bundle_media:
        existing = await pool.fetchrow(
            "SELECT id FROM public.media WHERE id = $1", m["uuid"]
        )

        ext = Path(m["file"]).suffix
        content = store.read_media(slug, version, m["uuid"], ext)
        s3_key = media_store.make_s3_key(tenant_id, m["name"])
        media_store.upload_object(s3_key, content, m["mime_type"])

        if existing:
            # Same UUID already present — update bytes pointer + metadata.
            await pool.execute(
                """UPDATE public.media
                      SET name = $2, mime_type = $3, s3_key = $4,
                          size_bytes = $5, deleted_at = NULL
                    WHERE id = $1""",
                m["uuid"], m["name"], m["mime_type"], s3_key, m.get("size_bytes"),
            )
        else:
            # data_url is the legacy base64 storage; for S3-backed media
            # it must be present-but-empty due to a NOT NULL constraint.
            await pool.execute(
                """INSERT INTO public.media (id, name, mime_type, data_url,
                                              s3_key, size_bytes)
                   VALUES ($1, $2, $3, '', $4, $5)""",
                m["uuid"], m["name"], m["mime_type"], s3_key, m.get("size_bytes"),
            )


# ── Page upsert ──────────────────────────────────────────────────────────────

# Fields we carry from bundle into the page row.
_BUNDLE_PAGE_FIELDS = (
    "title", "nav_path", "code", "description",
    "is_home", "purpose", "embeds", "available_media",
    "widget_settings", "build_options",
)


async def _upsert_pages(pool: asyncpg.Pool, app_uuid: str, app_slug: str,
                        version: str, role_id: str,
                        module_to_conn_uuid: dict[str, str],
                        bundle_pages: list[dict]) -> set[str]:
    """UPSERT all pages from the bundle. Returns the set of page UUIDs
    that ended up in the destination — caller uses this to prune
    removed-in-this-version pages."""

    kept_uuids: set[str] = set()
    for p in bundle_pages:
        page_uuid = p["uuid"]
        kept_uuids.add(page_uuid)
        rewritten_code = connection_refs.substitute_placeholders(
            p["code"], module_to_conn_uuid
        )

        existing = await pool.fetchrow(
            "SELECT id FROM public.pages WHERE id = $1", page_uuid
        )

        if existing:
            await pool.execute(
                """UPDATE public.pages
                      SET title           = $2,
                          nav_path        = $3,
                          code            = $4,
                          description     = $5,
                          is_home         = $6,
                          purpose         = $7,
                          embeds          = $8::jsonb,
                          available_media = $9::jsonb,
                          widget_settings = $10::jsonb,
                          build_options   = $11::jsonb,
                          app_uuid        = $12,
                          app_slug        = $13,
                          app_version     = $14,
                          role_id         = COALESCE(role_id, $15),
                          updated_at      = now()
                    WHERE id = $1""",
                page_uuid,
                p.get("title") or "Untitled",
                p.get("nav_path") or "",
                rewritten_code,
                p.get("description"),
                p.get("is_home"),
                p.get("purpose") or "internal",
                json.dumps(p.get("embeds") or []),
                json.dumps(p.get("available_media") or []),
                json.dumps(p.get("widget_settings")) if p.get("widget_settings") is not None else None,
                json.dumps(p.get("build_options") or {}),
                app_uuid, app_slug, version, role_id,
            )
        else:
            await pool.execute(
                """INSERT INTO public.pages
                       (id, user_id, title, nav_path, code, description,
                        is_home, purpose, embeds, available_media,
                        widget_settings, build_options,
                        app_uuid, app_slug, app_version, role_id)
                   VALUES ($1, NULL, $2, $3, $4, $5, $6, $7, $8::jsonb,
                           $9::jsonb, $10::jsonb, $11::jsonb,
                           $12, $13, $14, $15)""",
                page_uuid,
                p.get("title") or "Untitled",
                p.get("nav_path") or "",
                rewritten_code,
                p.get("description"),
                p.get("is_home"),
                p.get("purpose") or "internal",
                json.dumps(p.get("embeds") or []),
                json.dumps(p.get("available_media") or []),
                json.dumps(p.get("widget_settings")) if p.get("widget_settings") is not None else None,
                json.dumps(p.get("build_options") or {}),
                app_uuid, app_slug, version, role_id,
            )
    return kept_uuids


async def _prune_removed_pages(pool: asyncpg.Pool, app_uuid: str,
                               kept_uuids: set[str]) -> int:
    """Delete pages with this app_uuid whose UUIDs aren't in the new
    bundle — they were removed in this version."""
    if not kept_uuids:
        result = await pool.execute(
            "DELETE FROM public.pages WHERE app_uuid = $1", app_uuid
        )
    else:
        result = await pool.execute(
            """DELETE FROM public.pages
                WHERE app_uuid = $1 AND id::text != ALL($2::text[])""",
            app_uuid, list(kept_uuids),
        )
    # asyncpg returns "DELETE N"
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


# ── Top-level install function ───────────────────────────────────────────────

async def install(tenant_id: str, bundle: dict) -> dict:
    """Apply `bundle` to the tenant identified by tenant_id. Returns a
    summary dict. Raises InstallError on failure."""

    from src.admin.superadmin import _get_tenant_pool
    from src.db import _tenants_by_id, load_tenants

    if not _tenants_by_id:
        load_tenants()
    tenant_cfg = _tenants_by_id.get(tenant_id)
    if not tenant_cfg:
        raise InstallError(f"Unknown tenant id: {tenant_id}")

    # 1. Run required-module migrations (psql subprocess; outside the app DB pool)
    for req in bundle.get("required_modules") or []:
        _run_module_migrations(
            tenant_cfg["database"], req["name"], int(req.get("min_migration") or 0)
        )

    pool = await _get_tenant_pool(tenant_id)
    try:
        # 2. Sandbox role must already exist (migration 028).
        role_id = await _get_sandbox_role_id(pool)

        # 3. For each required module: either verify an existing connection
        # matches the real schema, or create a new connection with Sandbox-
        # only permissions. Returns module → connection_uuid map for
        # placeholder substitution in page code.
        module_to_conn: dict[str, str] = {}
        for req in bundle.get("required_modules") or []:
            module_to_conn[req["name"]] = await _install_or_verify_connection(
                pool, tenant_cfg, req["name"]
            )

        # 4. Media upsert.
        await _upsert_media(
            pool, tenant_id, bundle["app_slug"], bundle["version"],
            bundle.get("media") or [],
        )

        # 5. Page upsert (with connection-placeholder substitution).
        kept = await _upsert_pages(
            pool, bundle["app_uuid"], bundle["app_slug"], bundle["version"],
            role_id, module_to_conn, bundle.get("pages") or [],
        )

        # 6. Prune pages removed in this version.
        removed = await _prune_removed_pages(pool, bundle["app_uuid"], kept)

        return {
            "tenant_id": tenant_id,
            "app_uuid": bundle["app_uuid"],
            "app_slug": bundle["app_slug"],
            "version": bundle["version"],
            "pages_upserted": len(kept),
            "pages_removed": removed,
            "media_upserted": len(bundle.get("media") or []),
        }
    finally:
        await pool.close()


# ── Fan-out across all subscribers ──────────────────────────────────────────

async def fan_out(publisher_pool: asyncpg.Pool, app_uuid: str,
                  bundle: dict) -> list[dict]:
    """Install `bundle` on every tenant subscribed to this app. Logs
    per-tenant outcome to app_subscriptions and returns a list of
    {tenant_id, status, error?} dicts.

    Tenants that fail don't stop the rest of the fan-out; failure is
    recorded and the loop continues.
    """
    from src.apps import registry

    tenant_ids = await registry.list_subscribed_tenant_ids(publisher_pool, app_uuid)
    results: list[dict] = []
    for tid in tenant_ids:
        try:
            await install(tid, bundle)
            await registry.update_subscription_status(
                publisher_pool, app_uuid, tid, bundle["version"], succeeded=True
            )
            results.append({"tenant_id": tid, "status": "ok"})
        except Exception as e:  # noqa: BLE001 — we record and continue
            msg = str(e)
            await registry.update_subscription_status(
                publisher_pool, app_uuid, tid, bundle["version"],
                succeeded=False, error=msg,
            )
            results.append({"tenant_id": tid, "status": "error", "error": msg})
    return results
