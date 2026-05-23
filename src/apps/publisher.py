"""Build an app bundle from the publisher tenant's pages.

The publisher tenant (typically EnvisionData) is where apps are
developed. Pages under a folder prefix (nav_path) make up an app.
publish() snapshots the current state of those pages, rewrites the
embedded connection UUIDs into module-keyed placeholders, gathers any
referenced media bytes, writes everything to the apps S3 bucket, and
records the new version in module_cj_apps.

Connection UUIDs get replaced because they're tenant-specific.
Media UUIDs are preserved — the destination tenant inserts media rows
under the same UUID.
"""

import datetime
import json
from typing import Optional

import asyncpg

from src import media_store
from src.apps import connection_refs, registry, store


# Page columns that travel into a bundle. Tenant-specific columns
# (user_id, role_id, public_path, website_id, etc.) are deliberately
# excluded — they're chosen per-tenant at install time, not by the app.
_PAGE_BUNDLE_FIELDS = (
    "title", "nav_path", "code", "description",
    "is_home", "purpose", "embeds", "available_media",
    "widget_settings", "build_options",
)


async def _connection_uuid_to_module(pool: asyncpg.Pool) -> dict[str, str]:
    """Map every connection UUID in this tenant to its module schema name."""
    rows = await pool.fetch("SELECT id, catalog FROM public.connections")
    out: dict[str, str] = {}
    for r in rows:
        module = connection_refs.module_for_connection(r["catalog"])
        if module:
            out[str(r["id"]).lower()] = module
    return out


def list_available_modules() -> list[str]:
    """Return every `module_cj_*` schema name that has a migrations
    directory on the platform deployment. This is the catalog the
    publisher admin picks from when declaring app dependencies."""
    from pathlib import Path
    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations"
    out: list[str] = []
    for d in sorted(migrations_dir.iterdir()):
        if not d.is_dir():
            continue
        if not d.name.startswith("cj_"):
            continue
        if not any(d.glob("*.sql")):
            continue
        out.append("module_" + d.name)
    return out


def _migrations_dir_for(module_schema: str):
    from pathlib import Path
    short = module_schema.removeprefix("module_")
    return Path(__file__).resolve().parent.parent.parent / "migrations" / short


async def _build_required_modules(pool: asyncpg.Pool,
                                  declared: list[str]) -> list[dict]:
    """Turn the app's declared module list into the bundle's
    required_modules entries: {name, min_migration}.

    min_migration = highest-numbered applied migration for that module
    on the publisher right now. Destinations must be at least that level
    before pages installed from this bundle will function.

    Fails loudly if a declared module has no migrations directory on
    the platform — the bundle would be broken on every destination."""
    if not declared:
        return []

    missing: list[str] = []
    for m in declared:
        d = _migrations_dir_for(m)
        if not d.is_dir() or not any(d.glob("*.sql")):
            missing.append(m)
    if missing:
        raise ValueError(
            f"App declares required module(s) that don't exist on this "
            f"platform deployment: {missing}. Either remove from the app's "
            f"required_modules or deploy the missing module migrations first."
        )

    mins = await _max_applied_migration_per_module(declared)
    return [
        {"name": m, "min_migration": mins.get(m, 0)}
        for m in sorted(declared)
    ]


async def _max_applied_migration_per_module(modules: list[str]) -> dict[str, int]:
    """Look at the _migrations table; for each module, return the highest
    numeric migration filename prefix applied. Filenames look like
    `017_deal_stages.sql` — we parse the leading integer."""
    if not modules:
        return {}
    # Run through the same machinery the superadmin migration tool uses
    from src.scripts.databases import (
        _get_applied_migrations, _get_connection_info, _subprocess_env, _find_pg_tool,
    )
    from src.db import get_current_tenant_id, _tenants_by_id, load_tenants

    if not _tenants_by_id:
        load_tenants()
    tenant_id = get_current_tenant_id()
    tenant_cfg = _tenants_by_id.get(tenant_id)
    if not tenant_cfg:
        return {m: 0 for m in modules}

    conn = _get_connection_info()
    env = _subprocess_env(conn["password"])
    host_args = ["-h", conn["host"], "-p", str(conn["port"]), "-U", conn["user"]]
    applied = _get_applied_migrations(host_args, env, tenant_cfg["database"])

    out: dict[str, int] = {}
    for m in modules:
        # In the migrations table the "module" column carries the short
        # name (e.g. "cj_crm"), not the full schema name "module_cj_crm".
        short = m.removeprefix("module_")
        files = applied.get(short, set())
        max_n = 0
        for fn in files:
            try:
                n = int(fn.split("_", 1)[0])
            except (ValueError, IndexError):
                continue
            if n > max_n:
                max_n = n
        out[m] = max_n
    return out


async def _gather_media_for_pages(pool: asyncpg.Pool,
                                  pages: list[dict]) -> list[dict]:
    """Collect every media row referenced by the given pages.

    Sources of references:
      - `available_media` JSONB array on each page row
      - any UUID in `code` that resolves to a media row
    """
    refs: set[str] = set()
    for p in pages:
        for m in (p.get("available_media") or []):
            mid = m.get("id") if isinstance(m, dict) else m
            if mid:
                refs.add(str(mid).lower())
        for match in connection_refs.UUID_RE.finditer(p.get("code") or ""):
            refs.add(match.group(0).lower())

    if not refs:
        return []

    rows = await pool.fetch(
        """SELECT id, name, mime_type, s3_key, data_url, size_bytes
             FROM public.media
            WHERE id::text = ANY($1::text[]) AND deleted_at IS NULL""",
        list(refs),
    )
    return [dict(r) for r in rows]


def _ext_for_mime(mime: str) -> str:
    return {
        "image/png":  ".png",
        "image/jpeg": ".jpg",
        "image/gif":  ".gif",
        "image/webp": ".webp",
        "application/pdf": ".pdf",
    }.get(mime, ".bin")


async def build_bundle(pool: asyncpg.Pool, *, app_uuid: str, app_slug: str,
                       app_name: str, version: str, folder_root: str,
                       declared_modules: list[str],
                       notes: Optional[str] = None) -> dict:
    """Build (but don't upload) a bundle dict for the given app folder."""

    # Pages under the folder root.
    folder_root = folder_root.strip("/")
    like_prefix = f"{folder_root}/%"
    cols = ", ".join(["id"] + list(_PAGE_BUNDLE_FIELDS))
    rows = await pool.fetch(
        f"""SELECT {cols}
              FROM public.pages
             WHERE nav_path = $1 OR nav_path LIKE $2
             ORDER BY nav_path""",
        folder_root, like_prefix,
    )
    raw_pages = [dict(r) for r in rows]

    if not raw_pages:
        raise ValueError(
            f"No pages found under folder root '{folder_root}' — nothing to publish"
        )

    # Rewrite connection UUIDs to placeholders.
    conn_uuid_to_module = await _connection_uuid_to_module(pool)
    bundled_pages: list[dict] = []
    for p in raw_pages:
        code = p.get("code") or ""
        rewritten, refs = connection_refs.replace_uuids_with_placeholders(
            code, conn_uuid_to_module
        )
        page_entry = {
            "uuid": str(p["id"]),
            "code": rewritten,
            "connection_refs": refs,
        }
        for f in _PAGE_BUNDLE_FIELDS:
            if f == "code":
                continue
            v = p.get(f)
            # asyncpg returns jsonb already-decoded; just pass through
            page_entry[f] = v
        bundled_pages.append(page_entry)

    # Required modules — from the app's declared list (authoritative).
    # This validates that each declared module has migrations on the
    # platform (else fails loudly) and snapshots the publisher's
    # current applied-migration level for each module.
    required_modules = await _build_required_modules(pool, declared_modules)

    # Media items referenced by any page.
    media_rows = await _gather_media_for_pages(pool, raw_pages)
    bundled_media: list[dict] = []
    for m in media_rows:
        ext = _ext_for_mime(m["mime_type"])
        bundled_media.append({
            "uuid": str(m["id"]),
            "name": m["name"],
            "mime_type": m["mime_type"],
            "size_bytes": m.get("size_bytes"),
            "file": f"media/{m['id']}{ext}",
            # Carry these so the installer can fetch bytes; not part of
            # the final bundle JSON written to S3 (stripped before write).
            "_s3_key": m.get("s3_key"),
            "_data_url": m.get("data_url"),
        })

    bundle = {
        "app_uuid": app_uuid,
        "app_slug": app_slug,
        "app_name": app_name,
        "version": version,
        "published_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "notes": notes,
        "required_modules": required_modules,
        "folder_root": folder_root,
        "pages": bundled_pages,
        "media": bundled_media,
    }
    return bundle


async def _upload_bundle_media(slug: str, version: str, bundled_media: list[dict]) -> list[dict]:
    """Upload each media item's bytes to the apps bucket and strip the
    internal _s3_key/_data_url markers from the bundle entries."""
    import base64

    clean: list[dict] = []
    for m in bundled_media:
        ext = _ext_for_mime(m["mime_type"])
        # Fetch bytes from wherever the publisher stored them
        if m.get("_s3_key"):
            from src.media_store import _s3 as media_s3, _bucket as media_bucket
            resp = media_s3().get_object(Bucket=media_bucket(), Key=m["_s3_key"])
            content = resp["Body"].read()
        elif m.get("_data_url"):
            # Legacy base64 data URL fallback
            parts = m["_data_url"].split(",", 1)
            content = base64.b64decode(parts[1]) if len(parts) == 2 else b""
        else:
            content = b""

        store.write_media(slug, version, m["uuid"], ext, content, m["mime_type"])

        # Strip internal-only keys before the bundle goes to S3
        clean.append({k: v for k, v in m.items() if not k.startswith("_")})
    return clean


def _update_catalog(app_uuid: str, slug: str, name: str,
                    description: Optional[str], new_version: str,
                    all_versions: list[str]) -> None:
    """Refresh catalog.json with this app's current state."""
    cat = store.read_catalog()
    apps = [a for a in cat.get("apps", []) if a.get("uuid") != app_uuid]
    apps.append({
        "uuid": app_uuid,
        "slug": slug,
        "name": name,
        "description": description,
        "current_version": new_version,
        "versions": sorted(set(all_versions + [new_version])),
    })
    cat["apps"] = sorted(apps, key=lambda a: a["slug"])
    cat["generated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    store.write_catalog(cat)


async def publish(pool: asyncpg.Pool, *, slug: str, version: str,
                  folder_root: str, notes: Optional[str] = None) -> dict:
    """Publish a new version of an app: build the bundle, upload to S3,
    record in module_cj_apps, flip current_version. Does NOT fan out to
    subscribers — caller is responsible for that (see installer.fan_out)."""

    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise ValueError(f"No app with slug '{slug}'")

    if not await registry.try_acquire_publish_lock(pool, str(app["uuid"])):
        raise RuntimeError(f"Publish already in progress for app '{slug}'")

    try:
        bundle = await build_bundle(
            pool,
            app_uuid=str(app["uuid"]),
            app_slug=slug,
            app_name=app["name"],
            version=version,
            folder_root=folder_root,
            declared_modules=app.get("required_modules") or [],
            notes=notes,
        )

        # Upload media bytes to S3, strip internal markers from the
        # bundle entries before serializing.
        bundle["media"] = await _upload_bundle_media(slug, version, bundle["media"])

        bundle_key = store.write_bundle(slug, version, bundle)

        await registry.record_version(
            pool, str(app["uuid"]), version, bundle_key,
            bundle["required_modules"], notes,
        )
        await registry.set_current_version(pool, str(app["uuid"]), version)

        # Refresh catalog.json with this app's full version list
        versions = await registry.list_versions(pool, str(app["uuid"]))
        _update_catalog(
            str(app["uuid"]), slug, app["name"], app.get("description"),
            version, [v["version"] for v in versions],
        )

        return bundle
    finally:
        await registry.release_publish_lock(pool, str(app["uuid"]))
