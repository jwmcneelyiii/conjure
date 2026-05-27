"""Build a snapshot of an app's source folder for installing on a
destination tenant.

The snapshot is an in-memory dict — no bundle.json artifact in S3.
Pages source from the source tenant's `page_versions` table (the pinned
copy, never the in-progress `pages.code` draft). Pages whose source
folder contains them but which have no pinned version are silently
skipped (callers can ask whether any unpinned pages exist via
`unpinned_pages_in_folder` before calling).

Connection UUIDs in page code get replaced with module-name placeholders
so the installer can substitute the destination's UUIDs.
"""

from pathlib import Path
from typing import Optional

import asyncpg

from src.apps import connection_refs, registry, store


# Page columns carried into the snapshot.
_PAGE_FIELDS = (
    "title", "nav_path", "description",
    "is_home", "purpose", "embeds", "available_media",
    "widget_settings", "build_options",
)


# ── Required-modules snapshot ───────────────────────────────────────────────

def list_available_modules() -> list[str]:
    """Every `module_cj_*` schema name with a migrations directory on this
    platform deployment. The picker source for an app's required-modules."""
    migrations_dir = Path(__file__).resolve().parent.parent.parent / "migrations"
    out: list[str] = []
    for d in sorted(migrations_dir.iterdir()):
        if not d.is_dir() or not d.name.startswith("cj_"):
            continue
        if not any(d.glob("*.sql")):
            continue
        out.append("module_" + d.name)
    return out


def _migrations_dir_for(module_schema: str) -> Path:
    short = module_schema.removeprefix("module_")
    return Path(__file__).resolve().parent.parent.parent / "migrations" / short


def _max_available_migration(module_schema: str) -> int:
    """Highest migration FILE number on disk for `module_schema` — the
    platform's latest intended state for that module. Used as the bar
    both source and destination must reach during install."""
    d = _migrations_dir_for(module_schema)
    max_n = 0
    if not d.is_dir():
        return 0
    for f in d.glob("*.sql"):
        try:
            n = int(f.name.split("_", 1)[0])
            if n > max_n:
                max_n = n
        except (ValueError, IndexError):
            continue
    return max_n


async def _build_required_modules(source_database: str,
                                  declared: list[str]) -> list[dict]:
    """For each declared module, snapshot the highest available migration
    file on this platform. The installer brings BOTH source and destination
    up to this level before syncing — so a module declared as required is
    bootstrapped on whichever side is missing it.

    Fails if a declared module has no migrations on this platform."""
    if not declared:
        return []
    missing = [
        m for m in declared
        if not _migrations_dir_for(m).is_dir()
        or not any(_migrations_dir_for(m).glob("*.sql"))
    ]
    if missing:
        raise ValueError(
            f"App declares required modules not available on this platform: "
            f"{missing}. Remove them from required_modules or deploy the "
            f"missing migrations."
        )
    return [
        {"name": m, "min_migration": _max_available_migration(m)}
        for m in sorted(declared)
    ]


# ── Source folder walk ──────────────────────────────────────────────────────

async def _get_source_folder_node(source_pool: asyncpg.Pool,
                                  source_owner_type: str,
                                  source_owner_id: str,
                                  source_folder_id: str) -> Optional[dict]:
    """Load the owner's nav_tree from source DB, find the folder node by
    folder_id, return it as a dict (decoded from JSONB)."""
    if source_owner_type == "user":
        row = await source_pool.fetchrow(
            "SELECT nav_tree FROM users WHERE id = $1", source_owner_id
        )
    elif source_owner_type == "role":
        row = await source_pool.fetchrow(
            "SELECT nav_tree FROM roles WHERE id = $1", source_owner_id
        )
    else:
        raise ValueError(f"unknown source_owner_type: {source_owner_type}")
    if not row:
        return None
    import json as _json
    tree = row["nav_tree"]
    if isinstance(tree, str):
        tree = _json.loads(tree)
    return registry.find_folder_by_id(tree or [], source_folder_id)


async def _connection_uuid_to_module(pool: asyncpg.Pool) -> dict[str, str]:
    """Map every connection UUID in this pool's tenant to its module schema."""
    rows = await pool.fetch("SELECT id, catalog FROM public.connections")
    out: dict[str, str] = {}
    for r in rows:
        module = connection_refs.module_for_connection(r["catalog"])
        if module:
            out[str(r["id"]).lower()] = module
    return out


async def unpinned_pages_in_folder(source_pool: asyncpg.Pool,
                                   source_owner_type: str,
                                   source_owner_id: str,
                                   source_folder_id: str) -> list[dict]:
    """Return [{id, title}] for pages inside the app folder that have no
    pinned version (`published_version_id IS NULL`). Used to block
    'Save as App' when the folder has nothing shareable yet, and to
    surface drift in the Apps tab."""
    folder = await _get_source_folder_node(
        source_pool, source_owner_type, source_owner_id, source_folder_id,
    )
    if not folder:
        return []
    ids = registry.collect_page_ids(folder)
    if not ids:
        return []
    rows = await source_pool.fetch(
        """SELECT id, title FROM pages
            WHERE id::text = ANY($1::text[])
              AND published_version_id IS NULL""",
        ids,
    )
    return [{"id": str(r["id"]), "title": r["title"]} for r in rows]


# ── Snapshot builder ────────────────────────────────────────────────────────

async def _gather_media_bytes(source_pool: asyncpg.Pool,
                              media_ids: list[str]) -> list[dict]:
    """For every referenced media UUID, fetch the source row and copy bytes
    to the shared apps/media S3 prefix. Returns snapshot media entries
    [{uuid, name, mime_type, ext, size_bytes}]."""
    if not media_ids:
        return []
    rows = await source_pool.fetch(
        """SELECT id, name, mime_type, s3_key, data_url, size_bytes
             FROM public.media
            WHERE id::text = ANY($1::text[]) AND deleted_at IS NULL""",
        media_ids,
    )
    out: list[dict] = []
    for r in rows:
        ext = _ext_for_mime(r["mime_type"])
        if r["s3_key"]:
            from src.media_store import _s3 as media_s3, _bucket as media_bucket
            resp = media_s3().get_object(Bucket=media_bucket(), Key=r["s3_key"])
            content = resp["Body"].read()
        elif r["data_url"]:
            import base64
            parts = r["data_url"].split(",", 1)
            content = base64.b64decode(parts[1]) if len(parts) == 2 else b""
        else:
            content = b""
        store.write_media(str(r["id"]), ext, content, r["mime_type"])
        out.append({
            "uuid": str(r["id"]),
            "name": r["name"],
            "mime_type": r["mime_type"],
            "ext": ext,
            "size_bytes": r["size_bytes"],
        })
    return out


def _ext_for_mime(mime: str) -> str:
    return {
        "image/png":  ".png",
        "image/jpeg": ".jpg",
        "image/gif":  ".gif",
        "image/webp": ".webp",
        "application/pdf": ".pdf",
    }.get(mime, ".bin")


async def build_snapshot(source_pool: asyncpg.Pool, *,
                         app_entry: dict,
                         source_database: str) -> dict:
    """Build an in-memory snapshot for syncing this app to a destination.

    Pages are sourced from `page_versions.code` at each page's pinned
    `published_version_id`. Pages with no pin are skipped. Raises
    ValueError if the source folder has no pages (or none are pinned)."""
    folder = await _get_source_folder_node(
        source_pool,
        app_entry["source_owner_type"],
        app_entry["source_owner_id"],
        app_entry["source_folder_id"],
    )
    if not folder:
        raise ValueError(
            f"Source folder {app_entry['source_folder_id']} not found in "
            f"tenant '{app_entry['source_tenant_id']}' "
            f"{app_entry['source_owner_type']} {app_entry['source_owner_id']}"
        )

    page_ids = registry.collect_page_ids(folder)
    if not page_ids:
        raise ValueError("Source folder has no pages — nothing to sync.")

    cols = ", ".join(["p.id", "p.published_version_id", "pv.code AS pinned_code"]
                     + [f"p.{f}" for f in _PAGE_FIELDS])
    rows = await source_pool.fetch(
        f"""SELECT {cols}
              FROM public.pages p
              LEFT JOIN public.page_versions pv
                     ON pv.id = p.published_version_id
             WHERE p.id::text = ANY($1::text[])""",
        page_ids,
    )
    raw = {str(r["id"]): dict(r) for r in rows}

    # Order pages by their position in the folder (depth-first) so the
    # destination receives them in a deterministic order.
    ordered_ids = [pid for pid in page_ids if pid in raw]

    conn_uuid_to_module = await _connection_uuid_to_module(source_pool)
    media_refs: set[str] = set()
    pages_out: list[dict] = []

    for pid in ordered_ids:
        p = raw[pid]
        if not p.get("published_version_id") or p.get("pinned_code") is None:
            # Page exists in the folder but isn't pinned yet — skip silently.
            # Callers can use unpinned_pages_in_folder() to surface this.
            continue
        code = p.get("pinned_code") or ""
        rewritten, refs = connection_refs.replace_uuids_with_placeholders(
            code, conn_uuid_to_module
        )
        entry = {
            "id": pid,
            "code": rewritten,
            "connection_refs": refs,
            "source_page_version_id": str(p["published_version_id"]),
        }
        for f in _PAGE_FIELDS:
            entry[f] = p.get(f)
        # Collect media references from available_media + UUIDs in code.
        for m in (entry.get("available_media") or []):
            mid = m.get("id") if isinstance(m, dict) else m
            if mid:
                media_refs.add(str(mid).lower())
        for match in connection_refs.UUID_RE.finditer(code):
            media_refs.add(match.group(0).lower())
        pages_out.append(entry)

    if not pages_out:
        raise ValueError(
            "Source folder contains pages but none are pinned. Pin at least "
            "one page version before syncing."
        )

    # ── Portability lint: catch hardcoded data-row UUIDs ────────────────────
    # The previous loop replaced every connection UUID with a placeholder,
    # so any UUID remaining in a page's `code` is one of:
    #   • A media id — installer copies the media row by UUID, so the same
    #     UUID exists on destination → SAFE.
    #   • A page id — installer upserts pages by UUID from the snapshot, so
    #     cross-page references inside the app survive the port → SAFE.
    #   • Anything else — almost certainly a data-row UUID (project_id,
    #     contact_id, status_id, etc.) that the generating model embedded
    #     directly in code. These are tenant-specific and do not exist on
    #     the destination; the page silently breaks after install. → LANDMINE.
    # Refuse to publish with a list of offenders so the author can rebuild
    # the affected pages.
    safe_media = await source_pool.fetch("SELECT id::text AS sid FROM public.media")
    safe_pages = await source_pool.fetch("SELECT id::text AS sid FROM public.pages")
    safe_uuids = {r["sid"].lower() for r in safe_media}
    safe_uuids.update(r["sid"].lower() for r in safe_pages)

    landmines: list[dict] = []
    for p in pages_out:
        suspect: set[str] = set()
        for match in connection_refs.UUID_RE.finditer(p["code"] or ""):
            u = match.group(0).lower()
            if u not in safe_uuids:
                suspect.add(u)
        if suspect:
            landmines.append({
                "title":   p.get("title") or "Untitled",
                "page_id": p["id"],
                "uuids":   sorted(suspect),
            })

    if landmines:
        lines = []
        for lm in landmines:
            sample = ", ".join(lm["uuids"][:3])
            more = f" (+{len(lm['uuids']) - 3} more)" if len(lm["uuids"]) > 3 else ""
            lines.append(f"  • '{lm['title']}' ({lm['page_id'][:8]}…): {sample}{more}")
        raise ValueError(
            "Page code contains hardcoded data-row UUIDs that will not exist "
            "on other tenants. These pages will silently break after install: "
            "queries return empty results, dropdowns appear to do nothing, "
            "filters show wrong data.\n\n"
            "Affected pages:\n" + "\n".join(lines) + "\n\n"
            "Rebuild each page so it uses dynamic state (e.g. selectedProject?.id) "
            "or a dynamic fallback (e.g. items[0]?.id) instead of hardcoded UUIDs. "
            "Only CONNECTION UUIDs in the `BASE = '/data/<uuid>/...'` line are "
            "safe to embed; everything else must come from runtime data."
        )

    # Union declared required_modules with modules actually referenced by
    # page code. Without this, an app whose pages use a module the author
    # forgot to tick in the required-modules picker would install fine but
    # then fail at substitute_placeholders ("No destination connection
    # found for module ..."). The page connection_refs were collected by
    # replace_uuids_with_placeholders above; we trust them as the source
    # of truth for "what modules does this app actually need."
    declared = set(app_entry.get("required_modules") or [])
    referenced: set[str] = set()
    for p in pages_out:
        for ref in (p.get("connection_refs") or []):
            m = ref.get("module") if isinstance(ref, dict) else None
            if m:
                referenced.add(m)
    final_modules = sorted(declared | referenced)

    required_modules = await _build_required_modules(
        source_database, final_modules
    )

    media = await _gather_media_bytes(source_pool, sorted(media_refs))

    return {
        "app_uuid": app_entry["app_uuid"],
        "app_slug": app_entry["slug"],
        "source_tenant_id": app_entry["source_tenant_id"],
        "source_folder_id": app_entry["source_folder_id"],
        "required_modules": required_modules,
        "pages": pages_out,
        "media": media,
    }
