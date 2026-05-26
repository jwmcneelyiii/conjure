"""Apply an app snapshot to a destination tenant.

The snapshot is the in-memory dict from `publisher.build_snapshot` — no
bundle file artifact. The destination's module schemas are checked for
DDL compatibility against the source's schemas BEFORE any writes: any
mismatch cancels the install and reports the differing tables to the
caller, untouched. Human-admin intervention is the only path forward
in that case.

Sequence:

  1. For each required module: run pending migrations up to `min_migration`,
     then introspect destination AND source schemas and compare structural
     signatures. Mismatch → cancel.
  2. Look up the destination's Sandbox role id (migration 028 installs it).
  3. For each required module: find an existing destination connection
     exposing that schema, or auto-create one with Sandbox-full-CRUD.
     Returns module → connection_uuid map for code substitution.
  4. UPSERT media rows by UUID; bytes come from apps/media/<uuid>.<ext>
     in S3.
  5. UPSERT pages by UUID, with `app_uuid` + `app_slug` + `source_page_version_id`
     stamped. Connection placeholders in code get rewritten to the
     destination's UUIDs.
  6. Prune any `app_uuid = X` pages whose UUIDs aren't in the snapshot
     (the source removed them since the last sync).
  7. Graft the folder subtree into the destination's Sandbox role's
     nav_tree (or move it if already present, by app_uuid).
"""

import json
import subprocess
from pathlib import Path

import asyncpg

from src import media_store
from src.apps import connection_refs, store


_SANDBOX_ROLE_NAME = "Sandbox"


class InstallError(Exception):
    """Raised when a destination install fails. Caller handles."""


# ── Module migrations + DDL preflight ───────────────────────────────────────

def _migrations_dir_for(module_schema: str) -> Path:
    short = module_schema.removeprefix("module_")
    return Path(__file__).resolve().parent.parent.parent / "migrations" / short


def _run_module_migrations(database: str, module_schema: str,
                           min_migration: int,
                           per_tenant_role: str | None = None) -> None:
    """Apply any unapplied migrations for this module on `database` up
    through `min_migration`. Same machinery as the superadmin
    upgrade-platform endpoint.

    If `per_tenant_role` is provided, re-grants USAGE/CRUD on every
    schema in the database to that role afterwards — mirroring what
    /admin/superadmin/databases/{db}/modules does, so the new module
    schema is actually visible to the tenant app role and to direct
    introspection via that role."""
    from src.scripts.databases import (
        _get_connection_info, _subprocess_env, _find_pg_tool,
        _get_applied_migrations, _ensure_migrations_table, _record_migration,
        _grant_app_role,
    )
    short = module_schema.removeprefix("module_")
    migrations_dir = _migrations_dir_for(module_schema)
    if not migrations_dir.is_dir():
        raise InstallError(
            f"Module '{module_schema}' has no migrations directory."
        )
    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    psql = _find_pg_tool("psql")
    _ensure_migrations_table(host_args, env, database, psql)
    applied = _get_applied_migrations(host_args, env, database)
    applied_files = applied.get(short, set())
    pending = []
    for f in sorted(migrations_dir.glob("*.sql")):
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

    # After any migration ran, re-grant the per-tenant role so the new
    # schema is accessible. Safe to call even when no migrations applied
    # (idempotent grants) — and necessary for tenants provisioned BEFORE
    # the module was installed, whose grants might have missed the schema.
    if per_tenant_role and per_tenant_role != "conjure_app":
        try:
            _grant_app_role(host_args, env, database, per_tenant_role)
        except Exception:
            # Non-fatal: the migration succeeded; grant failures get
            # surfaced when introspection later can't see the schema.
            pass


def _admin_connect_config(tenant_cfg: dict) -> dict:
    """Config for introspect_postgres that connects as the RDS admin role.
    Used because per-tenant roles can lack USAGE on module schemas added
    after the tenant was provisioned (the introspection would silently
    return zero rows). The install path is superadmin-only, so connecting
    as admin is appropriate here."""
    from src.scripts.databases import _get_connection_info
    info = _get_connection_info()
    return {
        "host":     info["host"],
        "port":     info["port"],
        "database": tenant_cfg["database"],
        "username": info["user"],
        "password": info["password"],
    }


async def _introspect_module_schema(tenant_cfg: dict, module_schema: str) -> dict:
    """Introspect a tenant's DB, filter to one module schema, return the
    schema dict (or None if absent)."""
    from src.admin.introspect import introspect_postgres
    config = _admin_connect_config(tenant_cfg)
    config["schema"] = module_schema
    raw = await introspect_postgres(config)
    for s in raw.get("schemas", []) or []:
        if s.get("name") == module_schema:
            return s
    return None


def _table_signature(schema: dict) -> set[tuple]:
    """Reduce a schema dict to {(table_name, frozenset(column_names))}.
    Only structural columns; annotations and other source metadata are
    ignored."""
    sig = set()
    for t in schema.get("tables", []) or []:
        cols = frozenset(
            f.get("name") for f in (t.get("fields") or [])
            if f.get("source") != "annotation"
        )
        sig.add((t.get("name"), cols))
    return sig


async def _preflight_module(source_tenant_cfg: dict, dest_tenant_cfg: dict,
                            module_schema: str, min_migration: int) -> None:
    """Bring BOTH source and destination up to min_migration for this
    module, then compare DDL signatures. Mismatch → InstallError.

    Auto-bootstrapping the source matches the operator's mental model:
    declaring a module as required on an app should install it wherever
    needed, without making them navigate to SuperAdmin → Databases →
    Modules first."""
    _run_module_migrations(
        source_tenant_cfg["database"], module_schema, min_migration,
        per_tenant_role=source_tenant_cfg.get("username"),
    )
    _run_module_migrations(
        dest_tenant_cfg["database"], module_schema, min_migration,
        per_tenant_role=dest_tenant_cfg.get("username"),
    )
    source_schema = await _introspect_module_schema(
        source_tenant_cfg, module_schema,
    )
    if source_schema is None:
        raise InstallError(
            f"Source tenant has no '{module_schema}' after migrations ran. "
            f"Check migrations/{module_schema.removeprefix('module_')}/ "
            f"for missing or empty .sql files."
        )
    dest_schema = await _introspect_module_schema(
        dest_tenant_cfg, module_schema,
    )
    if dest_schema is None:
        raise InstallError(
            f"Destination has no '{module_schema}' after migrations ran. "
            f"Check migrations/{module_schema.removeprefix('module_')}/."
        )
    if _table_signature(source_schema) != _table_signature(dest_schema):
        src_sig = _table_signature(source_schema)
        dst_sig = _table_signature(dest_schema)
        only_src = {t for (t, _) in src_sig - dst_sig}
        only_dst = {t for (t, _) in dst_sig - src_sig}
        raise InstallError(
            f"Module '{module_schema}' DDL differs between source and "
            f"destination after migrations ran. Tables only in source: "
            f"{sorted(only_src) or '(none)'}; tables only in destination: "
            f"{sorted(only_dst) or '(none)'}. Likely manual ALTERs on one "
            f"side. Human admin intervention required."
        )


# ── Sandbox role lookup ─────────────────────────────────────────────────────

async def _get_sandbox_role_id(dest_pool: asyncpg.Pool) -> str:
    row = await dest_pool.fetchrow(
        "SELECT id FROM public.roles WHERE name = $1", _SANDBOX_ROLE_NAME,
    )
    if not row:
        raise InstallError(
            f"Destination is missing the '{_SANDBOX_ROLE_NAME}' role "
            f"(platform migration 028). Apply migrations and retry."
        )
    return str(row["id"])


# ── Module connection: auto-create or verify-match ──────────────────────────

def _grant_sandbox_only(schema_dict: dict) -> dict:
    """Stamp the schema's tables with Sandbox full-CRUD, leave other roles
    empty. Mutates and returns the schema."""
    full = {_SANDBOX_ROLE_NAME: {"read": True, "create": True,
                                  "update": True, "delete": True}}
    for t in schema_dict.get("tables", []) or []:
        t["permissions"] = dict(full)
        if not t.get("row_key"):
            for f in t.get("fields", []) or []:
                if f.get("name") == "id":
                    t["row_key"] = "id"
                    break
    return schema_dict


def _human_name_for_module(module_schema: str) -> str:
    short = module_schema.removeprefix("module_cj_")
    parts = short.split("_")
    return " ".join(p.upper() if len(p) <= 3 else p.capitalize() for p in parts)


async def _install_or_verify_connection(dest_pool: asyncpg.Pool,
                                        dest_tenant_cfg: dict,
                                        module_schema: str) -> str:
    """Return the destination's connection UUID for this module schema.
    Creates a Sandbox-full-CRUD connection if none exists. Verifies an
    existing connection's catalog matches the live schema; if not,
    refuses (catalog drift requires admin re-introspection)."""
    rows = await dest_pool.fetch("SELECT id, name, catalog FROM public.connections")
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

    live_schema = await _introspect_module_schema(dest_tenant_cfg, module_schema)
    if live_schema is None:
        raise InstallError(
            f"Module '{module_schema}' is not present on destination."
        )

    if existing_id is not None:
        existing_match = next(
            (s for s in (existing_catalog or {}).get("schemas", [])
             if s.get("name") == module_schema), None,
        )
        if existing_match is None:
            raise InstallError(
                f"Connection for '{module_schema}' exists but catalog has "
                f"no entry for that schema. Re-introspect in admin UI."
            )
        if _table_signature(existing_match) != _table_signature(live_schema):
            raise InstallError(
                f"Connection for '{module_schema}' has a stale catalog "
                f"(catalog ≠ live DDL). Re-introspect the connection in "
                f"the admin UI and retry."
            )
        return existing_id

    catalog = {"schemas": [live_schema]}
    _grant_sandbox_only(live_schema)
    name = _human_name_for_module(module_schema)
    row = await dest_pool.fetchrow(
        """INSERT INTO public.connections (name, conn_type, config, catalog, is_builtin)
           VALUES ($1, 'postgres', '{"_system": true}'::jsonb, $2::jsonb, false)
           RETURNING id""",
        name, json.dumps(catalog),
    )
    return str(row["id"])


# ── Media UPSERT ────────────────────────────────────────────────────────────

async def _upsert_media(dest_pool: asyncpg.Pool, dest_tenant_id: str,
                        snapshot_media: list[dict]) -> None:
    for m in snapshot_media:
        existing = await dest_pool.fetchrow(
            "SELECT id FROM public.media WHERE id = $1", m["uuid"],
        )
        content = store.read_media(m["uuid"], m["ext"])
        s3_key = media_store.make_s3_key(dest_tenant_id, m["name"])
        media_store.upload_object(s3_key, content, m["mime_type"])
        if existing:
            await dest_pool.execute(
                """UPDATE public.media
                      SET name = $2, mime_type = $3, s3_key = $4,
                          size_bytes = $5, deleted_at = NULL
                    WHERE id = $1""",
                m["uuid"], m["name"], m["mime_type"], s3_key, m.get("size_bytes"),
            )
        else:
            await dest_pool.execute(
                """INSERT INTO public.media (id, name, mime_type, data_url,
                                              s3_key, size_bytes)
                   VALUES ($1, $2, $3, '', $4, $5)""",
                m["uuid"], m["name"], m["mime_type"], s3_key, m.get("size_bytes"),
            )


# ── Pages UPSERT + prune ────────────────────────────────────────────────────

_PAGE_FIELDS = (
    "title", "nav_path", "description",
    "is_home", "purpose", "embeds", "available_media",
    "widget_settings", "build_options",
)


async def _upsert_pages(dest_pool: asyncpg.Pool, app_uuid: str, app_slug: str,
                        sandbox_role_id: str,
                        module_to_conn_uuid: dict[str, str],
                        snapshot_pages: list[dict]) -> set[str]:
    kept: set[str] = set()
    for p in snapshot_pages:
        page_uuid = p["id"]
        kept.add(page_uuid)
        rewritten = connection_refs.substitute_placeholders(
            p["code"], module_to_conn_uuid,
        )
        # Detect nav_path collisions against pages NOT belonging to this app.
        existing = await dest_pool.fetchrow(
            "SELECT id, app_uuid FROM public.pages WHERE id = $1", page_uuid,
        )
        if not existing:
            collision = await dest_pool.fetchrow(
                """SELECT id, title FROM public.pages
                    WHERE role_id = $1 AND nav_path = $2 AND app_uuid IS DISTINCT FROM $3""",
                sandbox_role_id, p.get("nav_path") or "", app_uuid,
            )
            if collision:
                raise InstallError(
                    f"Page '{p.get('title')}' would collide on nav_path "
                    f"'{p.get('nav_path')}' with existing page "
                    f"'{collision['title']}' on the Sandbox role. "
                    f"Rename the existing page or uninstall the colliding app."
                )

        if existing:
            await dest_pool.execute(
                f"""UPDATE public.pages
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
                          source_page_version_id = $14,
                          role_id         = COALESCE(role_id, $15),
                          updated_at      = now()
                    WHERE id = $1""",
                page_uuid,
                p.get("title") or "Untitled",
                p.get("nav_path") or "",
                rewritten,
                p.get("description"),
                p.get("is_home"),
                p.get("purpose") or "internal",
                json.dumps(p.get("embeds") or []),
                json.dumps(p.get("available_media") or []),
                json.dumps(p.get("widget_settings")) if p.get("widget_settings") is not None else None,
                json.dumps(p.get("build_options") or {}),
                app_uuid, app_slug, p.get("source_page_version_id"), sandbox_role_id,
            )
        else:
            await dest_pool.execute(
                f"""INSERT INTO public.pages
                       (id, user_id, title, nav_path, code, description,
                        is_home, purpose, embeds, available_media,
                        widget_settings, build_options,
                        app_uuid, app_slug, source_page_version_id, role_id)
                   VALUES ($1, NULL, $2, $3, $4, $5, $6, $7, $8::jsonb,
                           $9::jsonb, $10::jsonb, $11::jsonb,
                           $12, $13, $14, $15)""",
                page_uuid,
                p.get("title") or "Untitled",
                p.get("nav_path") or "",
                rewritten,
                p.get("description"),
                p.get("is_home"),
                p.get("purpose") or "internal",
                json.dumps(p.get("embeds") or []),
                json.dumps(p.get("available_media") or []),
                json.dumps(p.get("widget_settings")) if p.get("widget_settings") is not None else None,
                json.dumps(p.get("build_options") or {}),
                app_uuid, app_slug, p.get("source_page_version_id"), sandbox_role_id,
            )
    return kept


async def _prune_removed_pages(dest_pool: asyncpg.Pool, app_uuid: str,
                               kept: set[str]) -> int:
    if not kept:
        result = await dest_pool.execute(
            "DELETE FROM public.pages WHERE app_uuid = $1", app_uuid,
        )
    else:
        result = await dest_pool.execute(
            """DELETE FROM public.pages
                WHERE app_uuid = $1 AND id::text != ALL($2::text[])""",
            app_uuid, list(kept),
        )
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


# ── nav_tree graft ──────────────────────────────────────────────────────────

async def _graft_folder_subtree(dest_pool: asyncpg.Pool, sandbox_role_id: str,
                                app_uuid: str, folder_subtree: dict) -> None:
    """Insert (or replace) the app's folder subtree at the root of
    Sandbox's nav_tree. Matches existing graft by app_uuid so a re-sync
    updates in place without duplicating."""
    row = await dest_pool.fetchrow(
        "SELECT nav_tree FROM public.roles WHERE id = $1", sandbox_role_id,
    )
    tree = row["nav_tree"] if row else []
    if isinstance(tree, str):
        tree = json.loads(tree)
    if not isinstance(tree, list):
        tree = []

    # Drop any pre-existing graft for this app_uuid (anywhere in the tree).
    def _strip(level: list) -> list:
        out = []
        for node in level:
            if isinstance(node, dict) and "children" in node:
                if node.get("app_uuid") == app_uuid:
                    continue  # drop, will re-add at root
                node = {**node, "children": _strip(node.get("children") or [])}
            out.append(node)
        return out

    tree = _strip(tree)
    tree.append(folder_subtree)

    await dest_pool.execute(
        "UPDATE public.roles SET nav_tree = $1::jsonb WHERE id = $2",
        json.dumps(tree), sandbox_role_id,
    )


async def _remove_folder_subtree(dest_pool: asyncpg.Pool, sandbox_role_id: str,
                                 app_uuid: str) -> None:
    """Strip the app's grafted subtree from Sandbox nav_tree. Used by uninstall."""
    row = await dest_pool.fetchrow(
        "SELECT nav_tree FROM public.roles WHERE id = $1", sandbox_role_id,
    )
    tree = row["nav_tree"] if row else []
    if isinstance(tree, str):
        tree = json.loads(tree)
    if not isinstance(tree, list):
        tree = []

    def _strip(level: list) -> list:
        out = []
        for node in level:
            if isinstance(node, dict) and "children" in node:
                if node.get("app_uuid") == app_uuid:
                    continue
                node = {**node, "children": _strip(node.get("children") or [])}
            out.append(node)
        return out

    await dest_pool.execute(
        "UPDATE public.roles SET nav_tree = $1::jsonb WHERE id = $2",
        json.dumps(_strip(tree)), sandbox_role_id,
    )


# ── Top-level install / uninstall ───────────────────────────────────────────

async def install(*, dest_tenant_id: str, source_tenant_cfg: dict,
                  snapshot: dict) -> dict:
    """Apply `snapshot` to `dest_tenant_id`. Raises InstallError on failure."""
    from src.admin.superadmin import _get_tenant_pool
    from src.db import load_tenants
    from src import db as _db

    if not _db._tenants_by_id:
        load_tenants()
    dest_tenant_cfg = _db._tenants_by_id.get(dest_tenant_id)
    if not dest_tenant_cfg:
        raise InstallError(f"Unknown tenant id: {dest_tenant_id}")

    # 1. Preflight every required module BEFORE touching destination state.
    for req in snapshot.get("required_modules") or []:
        await _preflight_module(
            source_tenant_cfg, dest_tenant_cfg,
            req["name"], int(req.get("min_migration") or 0),
        )

    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        sandbox_role_id = await _get_sandbox_role_id(dest_pool)

        module_to_conn: dict[str, str] = {}
        for req in snapshot.get("required_modules") or []:
            module_to_conn[req["name"]] = await _install_or_verify_connection(
                dest_pool, dest_tenant_cfg, req["name"],
            )

        await _upsert_media(dest_pool, dest_tenant_id, snapshot.get("media") or [])

        kept = await _upsert_pages(
            dest_pool, snapshot["app_uuid"], snapshot["app_slug"],
            sandbox_role_id, module_to_conn, snapshot.get("pages") or [],
        )
        removed = await _prune_removed_pages(dest_pool, snapshot["app_uuid"], kept)

        await _graft_folder_subtree(
            dest_pool, sandbox_role_id, snapshot["app_uuid"],
            snapshot["folder_subtree"],
        )

        return {
            "tenant_id":      dest_tenant_id,
            "app_uuid":       snapshot["app_uuid"],
            "app_slug":       snapshot["app_slug"],
            "pages_synced":   len(kept),
            "pages_removed":  removed,
            "media_synced":   len(snapshot.get("media") or []),
        }
    finally:
        await dest_pool.close()


async def uninstall(*, dest_tenant_id: str, app_uuid: str) -> dict:
    """Remove every page with this app_uuid on dest_tenant_id and strip the
    grafted folder from Sandbox nav_tree."""
    from src.admin.superadmin import _get_tenant_pool
    from src.db import load_tenants
    from src import db as _db
    if not _db._tenants_by_id:
        load_tenants()
    if dest_tenant_id not in _db._tenants_by_id:
        raise InstallError(f"Unknown tenant id: {dest_tenant_id}")

    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        sandbox_role_id = await _get_sandbox_role_id(dest_pool)
        result = await dest_pool.execute(
            "DELETE FROM public.pages WHERE app_uuid = $1", app_uuid,
        )
        try:
            removed = int(result.split()[-1])
        except (ValueError, IndexError):
            removed = 0
        await _remove_folder_subtree(dest_pool, sandbox_role_id, app_uuid)
        return {"tenant_id": dest_tenant_id, "pages_removed": removed}
    finally:
        await dest_pool.close()


# ── Subscriber discovery ────────────────────────────────────────────────────

async def list_subscriber_tenants(app_uuid: str) -> list[str]:
    """Scan tenants.json + query each tenant's pages.app_uuid to find which
    tenants currently have this app installed. The source tenant is excluded
    (it's the source, not a subscriber)."""
    from src.admin.superadmin import _get_tenant_pool
    from src.db import load_tenants
    from src import db as _db
    if not _db._tenants_by_id:
        load_tenants()

    from src.apps import registry as _reg
    app = _reg.get_app_by_uuid(app_uuid)
    source_id = app.get("source_tenant_id") if app else None

    out: list[str] = []
    for tid in _db._tenants_by_id:
        if tid == source_id:
            continue
        try:
            pool = await _get_tenant_pool(tid)
        except Exception:
            continue
        try:
            n = await pool.fetchval(
                "SELECT 1 FROM public.pages WHERE app_uuid = $1 LIMIT 1",
                app_uuid,
            )
            if n:
                out.append(tid)
        except Exception:
            # Tenant unreachable or schema not migrated — skip silently.
            pass
        finally:
            await pool.close()
    return out
