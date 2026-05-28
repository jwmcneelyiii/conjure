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


class InstallError(Exception):
    """Raised when a destination install fails. Caller handles."""


# ── Module migrations + DDL preflight ───────────────────────────────────────

def _migrations_dir_for(module_schema: str) -> Path:
    short = module_schema.removeprefix("module_")
    return Path(__file__).resolve().parent.parent.parent / "migrations" / short


def _run_module_migrations(tenant_cfg: dict, module_schema: str,
                           min_migration: int) -> None:
    """Apply any unapplied migrations for this module on `tenant_cfg`'s
    database, up through `min_migration`. Same machinery as the
    superadmin upgrade-platform endpoint — but with host/port targeted
    at the tenant's actual RDS, not the first-tenant-in-dict default.

    The actual schema presence in `pg_namespace` is consulted as ground
    truth: if the schema doesn't exist, every migration file for the
    module is run regardless of what `_migrations` claims. This recovers
    from stale `_migrations` entries — common when a module file was
    applied with one schema name, then later edited to use a canonical
    name (e.g. `module_projects` → `module_cj_projects`). Without this
    override, the runner would trust the stale record, skip everything,
    and leave the destination silently missing the schema.

    Re-grants USAGE/CRUD on every schema to the tenant's app role
    afterwards (when it's not `conjure_app`) — mirroring what
    /admin/superadmin/databases/{db}/modules does so the new schema is
    visible to the tenant role both at runtime and to introspection."""
    from src.scripts.databases import (
        _subprocess_env, _find_pg_tool,
        _get_applied_migrations, _ensure_migrations_table, _record_migration,
        _grant_app_role,
    )
    database = tenant_cfg["database"]
    per_tenant_role = tenant_cfg.get("username")
    short = module_schema.removeprefix("module_")
    migrations_dir = _migrations_dir_for(module_schema)
    if not migrations_dir.is_dir():
        raise InstallError(
            f"Module '{module_schema}' has no migrations directory."
        )
    creds = _admin_creds_for(tenant_cfg)
    env = _subprocess_env(creds["password"])
    host_args = ["-h", creds["host"], "-p", str(creds["port"]), "-U", creds["user"]]
    psql = _find_pg_tool("psql")
    _ensure_migrations_table(host_args, env, database, psql)

    # Ground truth: does the schema actually exist in pg_namespace right now?
    # If not, we force-re-apply every migration file even when `_migrations`
    # says they're done — recovers from stale migration records.
    schema_check = subprocess.run(
        [psql] + host_args + ["-d", database, "-t", "-A", "-c",
         f"SELECT 1 FROM pg_namespace WHERE nspname = '{module_schema}'"],
        capture_output=True, text=True, env=env,
    )
    schema_present = schema_check.returncode == 0 and schema_check.stdout.strip() == "1"

    applied = _get_applied_migrations(host_args, env, database)
    applied_files = applied.get(short, set()) if schema_present else set()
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


def _admin_creds_for(tenant_cfg: dict) -> dict:
    """Admin-role credentials targeted at THIS specific tenant's host/port.

    `_get_connection_info()` would take host/port from whichever tenant
    happens to be first in tenants.json — wrong for cross-tenant ops
    when tenants live on different RDS instances (e.g. localhost dev +
    RDS production). We always derive the host/port from the actual
    tenant we're operating on; the admin user/password are platform-wide.
    """
    from src.scripts.databases import _DB_USER, _DB_PASSWORD_SSM
    from src.db import _get_ssm_parameter
    return {
        "host":     tenant_cfg["host"],
        "port":     tenant_cfg.get("port", 5432),
        "database": tenant_cfg["database"],
        "user":     _DB_USER,
        "password": _get_ssm_parameter(_DB_PASSWORD_SSM),
    }


def _admin_connect_config(tenant_cfg: dict) -> dict:
    """introspect_postgres-shaped config (admin creds, this tenant's host)."""
    c = _admin_creds_for(tenant_cfg)
    return {
        "host":     c["host"],
        "port":     c["port"],
        "database": c["database"],
        "username": c["user"],
        "password": c["password"],
    }


async def _module_schema_probe(tenant_cfg: dict, module_schema: str) -> dict:
    """Probe a tenant's DB for one module schema. Returns a dict with:
        present: bool             - schema row exists in pg_namespace
        table_count: int          - tables under that schema
        schema:    dict | None    - introspect_postgres shape for the schema
                                    (if present and has tables); None otherwise
        host/port/database/user:  - what we connected with (for diagnostics)
        schemas_visible:          - list of all schema names visible to this
                                    connection (for diagnostics)
    Connects as the RDS admin role over SSL — this is superadmin-only
    code, and the admin role bypasses per-tenant USAGE grants which can
    otherwise hide schemas in information_schema."""
    import asyncpg
    c = _admin_creds_for(tenant_cfg)
    out = {
        "host":     c["host"],
        "port":     c["port"],
        "database": c["database"],
        "user":     c["user"],
        "present":     False,
        "table_count": 0,
        "schema":      None,
        "schemas_visible": [],
    }
    try:
        conn = await asyncpg.connect(
            host=c["host"], port=c["port"], database=c["database"],
            user=c["user"], password=c["password"], ssl="require",
        )
    except Exception as e:
        out["connect_error"] = f"{type(e).__name__}: {e}"
        return out
    try:
        # pg_namespace is the authoritative schema list (bypasses
        # information_schema's privilege filtering entirely).
        present = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = $1)",
            module_schema,
        )
        out["present"] = bool(present)
        table_count = await conn.fetchval(
            """SELECT count(*) FROM pg_class c
                 JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = $1 AND c.relkind = 'r'""",
            module_schema,
        )
        out["table_count"] = int(table_count or 0)
        out["schemas_visible"] = [
            r["nspname"] for r in await conn.fetch(
                """SELECT nspname FROM pg_namespace
                    WHERE nspname NOT IN ('pg_catalog','information_schema','pg_toast')
                      AND nspname NOT LIKE 'pg_temp_%'
                      AND nspname NOT LIKE 'pg_toast_temp_%'
                    ORDER BY nspname"""
            )
        ]
        if not out["present"] or out["table_count"] == 0:
            return out
        # Schema is present with tables — use introspect_postgres for the
        # full structural shape (used by the drift comparison).
        from src.admin.introspect import introspect_postgres
        config = _admin_connect_config(tenant_cfg)
        config["schema"] = module_schema
        raw = await introspect_postgres(config)
        for s in raw.get("schemas", []) or []:
            if s.get("name") == module_schema:
                out["schema"] = s
                break
        return out
    finally:
        await conn.close()


def _diagnostic(probe: dict) -> str:
    """Render a probe dict as a human-readable diagnostic suffix for errors."""
    bits = [
        f"connected to {probe.get('host')}:{probe.get('port')}/"
        f"{probe.get('database')} as {probe.get('user')}",
    ]
    if "connect_error" in probe:
        bits.append(f"connect_error: {probe['connect_error']}")
    else:
        bits.append(f"pg_namespace.present={probe.get('present')}")
        bits.append(f"table_count={probe.get('table_count')}")
        visible = probe.get("schemas_visible") or []
        mods = [s for s in visible if s.startswith("module_")]
        bits.append(f"module_schemas_visible={mods}")
    return " | ".join(bits)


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
    """Ensure destination is at min_migration with the schema present.
    If source also has the schema, compare DDL signatures and cancel on
    drift. If source doesn't have the schema, that's fine — required
    modules describe what the DESTINATION needs.

    A required module not installed on source just means no pages
    reference its connections (or the source tenant chose not to host
    that module). The bundle works either way."""
    _run_module_migrations(dest_tenant_cfg, module_schema, min_migration)

    dest_probe = await _module_schema_probe(dest_tenant_cfg, module_schema)
    if not dest_probe["present"]:
        raise InstallError(
            f"Destination has no '{module_schema}' after migrations ran. "
            f"Diagnostic: {_diagnostic(dest_probe)}"
        )
    if dest_probe["schema"] is None:
        # Schema present but tableless — migrations didn't finish.
        raise InstallError(
            f"Destination has '{module_schema}' but with no tables. "
            f"Diagnostic: {_diagnostic(dest_probe)}"
        )

    source_probe = await _module_schema_probe(source_tenant_cfg, module_schema)
    if not source_probe["present"] or source_probe["schema"] is None:
        # Source doesn't host this module (or has an empty schema) —
        # nothing to drift-check against. Install proceeds.
        return

    if _table_signature(source_probe["schema"]) != _table_signature(dest_probe["schema"]):
        src_sig = _table_signature(source_probe["schema"])
        dst_sig = _table_signature(dest_probe["schema"])
        only_src = {t for (t, _) in src_sig - dst_sig}
        only_dst = {t for (t, _) in dst_sig - src_sig}
        raise InstallError(
            f"Module '{module_schema}' DDL differs between source and "
            f"destination. Tables only in source: "
            f"{sorted(only_src) or '(none)'}; tables only in destination: "
            f"{sorted(only_dst) or '(none)'}. Likely manual ALTERs on one "
            f"side. Human admin intervention required."
        )


# ── Module connection: auto-create or verify-match ──────────────────────────

def _initialize_table_permissions(schema_dict: dict) -> dict:
    """Stamp every table with an empty permissions map and a sensible
    row_key default. Roles get added later by publish-to-role — the
    install on its own leaves the connection with zero CRUD perms, so
    no users gain access until an admin explicitly publishes the app to
    a role."""
    for t in schema_dict.get("tables", []) or []:
        t["permissions"] = {}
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

    live_probe = await _module_schema_probe(dest_tenant_cfg, module_schema)
    if not live_probe["present"] or live_probe["schema"] is None:
        raise InstallError(
            f"Module '{module_schema}' is not present on destination. "
            f"Diagnostic: {_diagnostic(live_probe)}"
        )
    live_schema = live_probe["schema"]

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
    _initialize_table_permissions(live_schema)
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
                        module_to_conn_uuid: dict[str, str],
                        snapshot_pages: list[dict]) -> set[str]:
    """UPSERT canonical app pages on the destination. Canonical pages have
    role_id = NULL and user_id = NULL — they're the platform-side master
    that fan-out keeps in sync with the source. Consumers see *published
    copies* of these pages, created by the publish-to-role action; that
    action carries app_uuid + app_slug forward so the sidebar can group
    them into a virtual folder per app."""
    kept: set[str] = set()
    for p in snapshot_pages:
        page_uuid = p["id"]
        kept.add(page_uuid)
        rewritten = connection_refs.substitute_placeholders(
            p["code"], module_to_conn_uuid,
        )
        existing = await dest_pool.fetchrow(
            "SELECT id FROM public.pages WHERE id = $1", page_uuid,
        )
        if existing:
            await dest_pool.execute(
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
                          source_page_version_id = $14,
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
                app_uuid, app_slug, p.get("source_page_version_id"),
            )
        else:
            await dest_pool.execute(
                """INSERT INTO public.pages
                       (id, user_id, title, nav_path, code, description,
                        is_home, purpose, embeds, available_media,
                        widget_settings, build_options,
                        app_uuid, app_slug, source_page_version_id, role_id)
                   VALUES ($1, NULL, $2, $3, $4, $5, $6, $7, $8::jsonb,
                           $9::jsonb, $10::jsonb, $11::jsonb,
                           $12, $13, $14, NULL)""",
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
                app_uuid, app_slug, p.get("source_page_version_id"),
            )
    return kept


async def _push_to_published_copies(dest_pool: asyncpg.Pool,
                                    canonical_ids: set[str]) -> None:
    """After re-syncing canonical pages, propagate code/title/nav_path
    to every role-published copy (rows with source_page_id pointing at
    a canonical). Mirrors what set_published_version does for the
    normal in-tenant publish flow."""
    if not canonical_ids:
        return
    await dest_pool.execute(
        """UPDATE public.pages AS copies
              SET code       = canonical.code,
                  title      = canonical.title,
                  nav_path   = canonical.nav_path,
                  updated_at = now()
             FROM public.pages AS canonical
            WHERE copies.source_page_id = canonical.id
              AND canonical.id::text = ANY($1::text[])""",
        list(canonical_ids),
    )


async def _prune_removed_pages(dest_pool: asyncpg.Pool, app_uuid: str,
                               kept: set[str]) -> int:
    """Delete app pages on this tenant that aren't in the latest snapshot.
    Both the canonical (role_id NULL) and its role-published copies
    (role_id NOT NULL, source_page_id → canonical) carry app_uuid, so
    one DELETE filtered by `app_uuid AND id NOT IN kept AND
    source_page_id NOT IN kept` catches both:
      - canonical with id not in kept → goes
      - copy whose source canonical is no longer in kept → goes
    """
    if not kept:
        result = await dest_pool.execute(
            "DELETE FROM public.pages WHERE app_uuid = $1", app_uuid,
        )
    else:
        kept_list = list(kept)
        result = await dest_pool.execute(
            """DELETE FROM public.pages
                WHERE app_uuid = $1
                  AND id::text          != ALL($2::text[])
                  AND (source_page_id IS NULL
                       OR source_page_id::text != ALL($2::text[]))""",
            app_uuid, kept_list,
        )
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


# ── Top-level install / uninstall ───────────────────────────────────────────

async def install(*, dest_tenant_id: str, source_tenant_cfg: dict,
                  snapshot: dict) -> dict:
    """Apply `snapshot` to `dest_tenant_id`. Raises InstallError on failure.

    Lands canonical app pages (role_id IS NULL, invisible to consumers).
    To surface the app to users on the destination, a superadmin invokes
    the publish-to-role action separately — see queries.publish_app_to_role
    and the apps_admin endpoint.

    On re-install (fan-out from source pin), any existing role-published
    copies stay in place and receive the new code via _push_to_published_copies."""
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
        module_to_conn: dict[str, str] = {}
        for req in snapshot.get("required_modules") or []:
            module_to_conn[req["name"]] = await _install_or_verify_connection(
                dest_pool, dest_tenant_cfg, req["name"],
            )

        await _upsert_media(dest_pool, dest_tenant_id, snapshot.get("media") or [])

        kept = await _upsert_pages(
            dest_pool, snapshot["app_uuid"], snapshot["app_slug"],
            module_to_conn, snapshot.get("pages") or [],
        )
        await _push_to_published_copies(dest_pool, kept)
        removed = await _prune_removed_pages(dest_pool, snapshot["app_uuid"], kept)

        # Auto-republish: any role that already has copies of this app on
        # this destination gets copies of the newly-arrived canonicals
        # too. Without this, a new page added on source after a one-time
        # publish-to-role would land invisibly until the operator clicked
        # Publish-to-role again manually.
        from src.apps import registry as _reg
        app_entry = _reg.get_app_by_uuid(snapshot["app_uuid"])
        republished: list[dict] = []
        if app_entry:
            republished = await _auto_republish_to_existing_roles(
                dest_pool, app_entry,
            )

        return {
            "tenant_id":      dest_tenant_id,
            "app_uuid":       snapshot["app_uuid"],
            "app_slug":       snapshot["app_slug"],
            "pages_synced":   len(kept),
            "pages_removed":  removed,
            "media_synced":   len(snapshot.get("media") or []),
            "republished_to": republished,
        }
    finally:
        await dest_pool.close()


async def uninstall(*, dest_tenant_id: str, app_uuid: str) -> dict:
    """Remove every page with this app_uuid on dest_tenant_id. This is
    one DELETE because both canonical pages and their role-published
    copies carry app_uuid."""
    from src.admin.superadmin import _get_tenant_pool
    from src.db import load_tenants
    from src import db as _db
    if not _db._tenants_by_id:
        load_tenants()
    if dest_tenant_id not in _db._tenants_by_id:
        raise InstallError(f"Unknown tenant id: {dest_tenant_id}")

    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        result = await dest_pool.execute(
            "DELETE FROM public.pages WHERE app_uuid = $1", app_uuid,
        )
        try:
            removed = int(result.split()[-1])
        except (ValueError, IndexError):
            removed = 0
        return {"tenant_id": dest_tenant_id, "pages_removed": removed}
    finally:
        await dest_pool.close()


# ── Publish-to-role / unpublish-from-role ───────────────────────────────────

async def _add_role_crud_to_module_connections(dest_pool: asyncpg.Pool,
                                               role_name: str,
                                               module_schemas: list[str]) -> list[str]:
    """For each module's connection on this destination, add `role_name`
    with full CRUD on every table in the connection's catalog. Returns
    the list of module schemas whose connections were touched (for the
    response payload). Connections not present are skipped silently —
    the install step is responsible for creating them."""
    if not module_schemas:
        return []
    touched: list[str] = []
    rows = await dest_pool.fetch("SELECT id, catalog FROM public.connections")
    full = {"read": True, "create": True, "update": True, "delete": True}
    for r in rows:
        cat = r["catalog"]
        if isinstance(cat, str):
            cat = json.loads(cat)
        if not isinstance(cat, dict):
            continue
        mutated = False
        for s in cat.get("schemas", []) or []:
            if s.get("name") not in module_schemas:
                continue
            for t in s.get("tables", []) or []:
                perms = t.setdefault("permissions", {})
                # Only set if missing or not already full — idempotent.
                if perms.get(role_name) != full:
                    perms[role_name] = dict(full)
                    mutated = True
            if s.get("name") not in touched:
                touched.append(s.get("name"))
        if mutated:
            await dest_pool.execute(
                "UPDATE public.connections SET catalog = $1::jsonb WHERE id = $2",
                json.dumps(cat), r["id"],
            )
    return touched


async def _publish_to_role_inner(*, dest_pool: asyncpg.Pool, app: dict,
                                 role_id: str, role_name: str) -> dict:
    """Insert role-published copies for any canonical not yet copied to
    `role_id`, and grant the role full CRUD on every required module's
    connection. Idempotent; pool-agnostic so install() can reuse its
    own pool without paying for a second connect."""
    canonicals = await dest_pool.fetch(
        """SELECT id, title, nav_path, code, description, is_home, purpose,
                  embeds, available_media, widget_settings, build_options,
                  app_uuid, app_slug
             FROM public.pages
            WHERE app_uuid = $1 AND source_page_id IS NULL""",
        app["app_uuid"],
    )
    copies_added = 0
    for c in canonicals:
        already = await dest_pool.fetchval(
            """SELECT 1 FROM public.pages
                WHERE source_page_id = $1 AND role_id = $2 LIMIT 1""",
            c["id"], role_id,
        )
        if already:
            continue
        try:
            await dest_pool.execute(
                """INSERT INTO public.pages
                       (user_id, title, nav_path, code, description,
                        is_home, purpose, embeds, available_media,
                        widget_settings, build_options,
                        app_uuid, app_slug, source_page_id, role_id)
                   VALUES (NULL, $1, $2, $3, $4, $5, $6, $7::jsonb,
                           $8::jsonb, $9::jsonb, $10::jsonb,
                           $11, $12, $13, $14)""",
                c["title"], c["nav_path"], c["code"], c["description"],
                c["is_home"], c["purpose"],
                json.dumps(c["embeds"]) if not isinstance(c["embeds"], str) else c["embeds"],
                json.dumps(c["available_media"]) if not isinstance(c["available_media"], str) else c["available_media"],
                (json.dumps(c["widget_settings"]) if c["widget_settings"] is not None and not isinstance(c["widget_settings"], str) else c["widget_settings"]),
                json.dumps(c["build_options"]) if not isinstance(c["build_options"], str) else c["build_options"],
                c["app_uuid"], c["app_slug"], c["id"], role_id,
            )
            copies_added += 1
        except Exception as e:
            raise InstallError(
                f"Failed to publish page '{c['title']}' (nav_path '{c['nav_path']}') "
                f"to role '{role_name}': {e}. Likely a nav_path collision with "
                f"another page already published to this role."
            )

    modules_touched = await _add_role_crud_to_module_connections(
        dest_pool, role_name, list(app.get("required_modules") or []),
    )

    return {
        "role_id": role_id,
        "role_name": role_name,
        "copies_added": copies_added,
        "canonical_pages": len(canonicals),
        "module_connections_updated": modules_touched,
    }


async def _auto_republish_to_existing_roles(dest_pool: asyncpg.Pool,
                                            app: dict) -> list[dict]:
    """After install lands any new canonicals, ensure every role that
    already has copies of this app on this tenant gets copies of the new
    canonicals too. Uses the existing role-published copies as the signal
    of "this role gets the app" — no separate state table.

    No-op when an app has zero published-to roles on this tenant; ideal
    for the post-fan-out automatic refresh."""
    rows = await dest_pool.fetch(
        """SELECT DISTINCT p.role_id, r.name AS role_name
             FROM public.pages p
             JOIN public.roles r ON r.id = p.role_id
            WHERE p.app_uuid = $1 AND p.source_page_id IS NOT NULL""",
        app["app_uuid"],
    )
    out: list[dict] = []
    for r in rows:
        result = await _publish_to_role_inner(
            dest_pool=dest_pool, app=app,
            role_id=str(r["role_id"]), role_name=r["role_name"],
        )
        out.append(result)
    return out


async def publish_app_to_role(*, dest_tenant_id: str, app_uuid: str,
                              role_id: str) -> dict:
    """For every canonical app page on this tenant, create a role-published
    copy (mirrors the existing per-page publish_page mechanism but applied
    folder-wide). Also adds the chosen role with full CRUD on every
    required module's connection so role users can interact with data.

    Idempotent: if a copy already exists for (source canonical, role), it's
    left alone."""
    from src.admin.superadmin import _get_tenant_pool
    from src.apps import registry as _reg

    app = _reg.get_app_by_uuid(app_uuid)
    if not app:
        raise InstallError(f"No app with uuid '{app_uuid}' in the registry.")

    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        role_row = await dest_pool.fetchrow(
            "SELECT id, name FROM public.roles WHERE id = $1", role_id,
        )
        if not role_row:
            raise InstallError(
                f"Role '{role_id}' not found on tenant '{dest_tenant_id}'."
            )
        result = await _publish_to_role_inner(
            dest_pool=dest_pool, app=app,
            role_id=role_id, role_name=role_row["name"],
        )
        result["tenant_id"] = dest_tenant_id
        result["app_uuid"] = app_uuid
        return result
    finally:
        await dest_pool.close()


async def unpublish_app_from_role(*, dest_tenant_id: str, app_uuid: str,
                                  role_id: str) -> dict:
    """Delete every role-published copy for this app and role on the
    tenant. Leaves the canonical pages and the connection permissions
    alone (other apps may share the role+connection combo)."""
    from src.admin.superadmin import _get_tenant_pool

    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        result = await dest_pool.execute(
            """DELETE FROM public.pages
                WHERE app_uuid = $1 AND role_id = $2
                  AND source_page_id IS NOT NULL""",
            app_uuid, role_id,
        )
        try:
            removed = int(result.split()[-1])
        except (ValueError, IndexError):
            removed = 0
        return {
            "tenant_id": dest_tenant_id,
            "app_uuid": app_uuid,
            "role_id": role_id,
            "copies_removed": removed,
        }
    finally:
        await dest_pool.close()


async def list_published_roles_for_app(dest_tenant_id: str,
                                       app_uuid: str) -> list[dict]:
    """Distinct roles this app is currently published to on the tenant —
    [{role_id, role_name, page_count}]."""
    from src.admin.superadmin import _get_tenant_pool
    dest_pool = await _get_tenant_pool(dest_tenant_id)
    try:
        rows = await dest_pool.fetch(
            """SELECT r.id AS role_id, r.name AS role_name, count(*) AS page_count
                 FROM public.pages p
                 JOIN public.roles r ON r.id = p.role_id
                WHERE p.app_uuid = $1 AND p.role_id IS NOT NULL
                  AND p.source_page_id IS NOT NULL
                GROUP BY r.id, r.name
                ORDER BY r.name""",
            app_uuid,
        )
        return [
            {"role_id": str(r["role_id"]), "role_name": r["role_name"],
             "page_count": int(r["page_count"])}
            for r in rows
        ]
    finally:
        await dest_pool.close()


# ── Subscriber discovery ────────────────────────────────────────────────────

async def list_subscriber_tenants(app_uuid: str) -> list[str]:
    """Tenant ids that have this app installed. Source tenant excluded."""
    return [tid for tid, _last in await list_subscribers_with_sync_time(app_uuid)]


async def list_subscribers_with_sync_time(app_uuid: str) -> list[tuple]:
    """Scan tenants.json + query each tenant's pages for this app_uuid.
    Returns [(tenant_id, last_synced_at)] where last_synced_at is the
    max(updated_at) across all canonical+published rows carrying this
    app_uuid — the persistent, cluster-visible "when did the last sync
    happen" signal that the in-memory status dict can't provide.
    The source tenant is excluded."""
    from src.admin.superadmin import _get_tenant_pool
    from src.db import load_tenants
    from src import db as _db
    if not _db._tenants_by_id:
        load_tenants()

    from src.apps import registry as _reg
    app = _reg.get_app_by_uuid(app_uuid)
    source_id = app.get("source_tenant_id") if app else None

    out: list[tuple] = []
    for tid in _db._tenants_by_id:
        if tid == source_id:
            continue
        try:
            pool = await _get_tenant_pool(tid)
        except Exception:
            continue
        try:
            row = await pool.fetchrow(
                """SELECT MAX(updated_at) AS last_synced_at
                     FROM public.pages WHERE app_uuid = $1""",
                app_uuid,
            )
            if row and row["last_synced_at"] is not None:
                out.append((tid, row["last_synced_at"]))
        except Exception:
            # Tenant unreachable or schema not migrated — skip silently.
            pass
        finally:
            await pool.close()
    return out
