"""Catalog-backed registry CRUD + nav_tree walker helpers.

The registry IS apps/catalog.json in S3 (see [src/apps/store.py]).
Everything here is plain dict/list manipulation over that catalog
plus nav_tree walking utilities that turn a folder_id into a list of
page UUIDs.

A catalog entry looks like:

    {
        "app_uuid": "uuid",
        "slug": "crm",
        "name": "CRM",
        "description": "...",
        "source_tenant_id": "envisiondata",
        "source_folder_id": "uuid in that tenant's nav_tree",
        "source_owner_type": "user",
        "source_owner_id": "uuid",
        "required_modules": ["module_cj_crm"],
        "allow_transfer": false,
        "publishing_lock_at": null,
        "created_at": "...",
        "updated_at": "..."
    }

There is no per-app `allow_fork` toggle — cloning of any page with
app_uuid set is globally forbidden.
"""

import datetime
import re
import uuid as _uuid
from typing import Optional

from src.apps import store


# ── Catalog lookups ─────────────────────────────────────────────────────────

def list_apps() -> list[dict]:
    return list(store.read_catalog().get("apps", []))


def get_app_by_slug(slug: str) -> Optional[dict]:
    for a in store.read_catalog().get("apps", []):
        if a.get("slug") == slug:
            return a
    return None


def get_app_by_uuid(app_uuid: str) -> Optional[dict]:
    for a in store.read_catalog().get("apps", []):
        if a.get("app_uuid") == app_uuid:
            return a
    return None


def get_app_by_source_folder(tenant_id: str, folder_id: str) -> Optional[dict]:
    for a in store.read_catalog().get("apps", []):
        if (a.get("source_tenant_id") == tenant_id
                and a.get("source_folder_id") == folder_id):
            return a
    return None


# ── Slug validation ─────────────────────────────────────────────────────────

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def validate_slug(slug: str) -> None:
    if not slug or not _SLUG_RE.match(slug):
        raise ValueError(
            "slug must be lowercase letters/digits/hyphens, starting with a letter or digit"
        )


# ── Catalog mutations ───────────────────────────────────────────────────────

def create_app(*, slug: str, name: str, description: Optional[str],
               source_tenant_id: str, source_folder_id: str,
               source_owner_type: str, source_owner_id: str,
               required_modules: list[str],
               app_uuid: Optional[str] = None) -> dict:
    """Insert a new app entry. Refuses on slug collision or folder reuse.
    Returns the persisted entry. `app_uuid` may be supplied by the caller
    when it needs to stamp the same UUID into nav_tree before persisting
    the catalog row (see apps_admin.from_folder)."""
    validate_slug(slug)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    new_entry = {
        "app_uuid": app_uuid or str(_uuid.uuid4()),
        "slug": slug,
        "name": name,
        "description": description,
        "source_tenant_id": source_tenant_id,
        "source_folder_id": source_folder_id,
        "source_owner_type": source_owner_type,
        "source_owner_id": source_owner_id,
        "required_modules": list(required_modules or []),
        "allow_transfer": False,
        "publishing_lock_at": None,
        "created_at": now,
        "updated_at": now,
    }

    def _mut(catalog: dict) -> None:
        apps = catalog.setdefault("apps", [])
        if any(a.get("slug") == slug for a in apps):
            raise ValueError(f"slug '{slug}' is already in use")
        if any(a.get("source_tenant_id") == source_tenant_id
               and a.get("source_folder_id") == source_folder_id for a in apps):
            raise ValueError(
                f"folder {source_folder_id} in tenant '{source_tenant_id}' "
                f"is already the source for another app"
            )
        apps.append(new_entry)

    store.update_catalog(_mut)
    return new_entry


def update_app(slug: str, *, name: Optional[str] = None,
               description: Optional[str] = None,
               required_modules: Optional[list[str]] = None,
               allow_transfer: Optional[bool] = None) -> dict:
    """Update mutable fields. slug + app_uuid + source_* are immutable
    via this entry point — transfer is its own action."""
    updated: dict = {}

    def _mut(catalog: dict) -> None:
        for a in catalog.get("apps", []):
            if a.get("slug") != slug:
                continue
            if name is not None:
                a["name"] = name
            if description is not None:
                a["description"] = description
            if required_modules is not None:
                a["required_modules"] = list(required_modules)
            if allow_transfer is not None:
                a["allow_transfer"] = bool(allow_transfer)
            a["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            updated.update(a)
            return
        raise ValueError(f"no app with slug '{slug}'")

    store.update_catalog(_mut)
    return updated


def delete_app(slug: str) -> dict:
    """Remove the catalog entry. Returns the removed entry. Caller is
    responsible for cleaning up the source-tenant nav_tree tag and any
    destination-tenant installed pages — see apps_admin endpoints."""
    removed: dict = {}

    def _mut(catalog: dict) -> None:
        apps = catalog.get("apps", []) or []
        for i, a in enumerate(apps):
            if a.get("slug") == slug:
                removed.update(a)
                apps.pop(i)
                catalog["apps"] = apps
                return
        raise ValueError(f"no app with slug '{slug}'")

    store.update_catalog(_mut)
    return removed


def transfer_source(slug: str, *, new_source_tenant_id: str,
                    new_source_folder_id: str,
                    new_source_owner_type: str,
                    new_source_owner_id: str) -> dict:
    """Flip the source pointer of an app to a new tenant+folder. Refuses
    if allow_transfer is false."""
    updated: dict = {}

    def _mut(catalog: dict) -> None:
        for a in catalog.get("apps", []):
            if a.get("slug") != slug:
                continue
            if not a.get("allow_transfer"):
                raise ValueError(
                    f"app '{slug}' has allow_transfer=false; toggle it on first"
                )
            a["source_tenant_id"] = new_source_tenant_id
            a["source_folder_id"] = new_source_folder_id
            a["source_owner_type"] = new_source_owner_type
            a["source_owner_id"] = new_source_owner_id
            a["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            updated.update(a)
            return
        raise ValueError(f"no app with slug '{slug}'")

    store.update_catalog(_mut)
    return updated


def try_acquire_publish_lock(slug: str) -> bool:
    """Mark this app as publishing. Returns False if already locked
    (another publish/sync is in flight)."""
    acquired = {"v": False}

    def _mut(catalog: dict) -> None:
        for a in catalog.get("apps", []):
            if a.get("slug") != slug:
                continue
            if a.get("publishing_lock_at"):
                return
            a["publishing_lock_at"] = datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()
            acquired["v"] = True
            return
        raise ValueError(f"no app with slug '{slug}'")

    store.update_catalog(_mut)
    return acquired["v"]


def release_publish_lock(slug: str) -> None:
    def _mut(catalog: dict) -> None:
        for a in catalog.get("apps", []):
            if a.get("slug") == slug:
                a["publishing_lock_at"] = None
                return

    store.update_catalog(_mut)


# ── nav_tree walking ────────────────────────────────────────────────────────

# Folder/page nodes in nav_tree JSON look like:
#   page leaf: {"page_id": "<page_uuid>"}      (no "children" key)
#   folder:    {"label": "Folder Name",
#               "children": [ ...nodes... ],
#               "folder_id": "<uuid>"?,         ← present when this folder
#               "app_uuid": "<uuid>"?}          ← is the source of an app

def is_folder(node: dict) -> bool:
    return isinstance(node, dict) and "children" in node


def find_folder_by_id(tree: list, folder_id: str) -> Optional[dict]:
    """Depth-first search for a folder node with the given folder_id.
    Returns the node dict (a reference into the tree) or None."""
    for node in tree:
        if not is_folder(node):
            continue
        if node.get("folder_id") == folder_id:
            return node
        nested = find_folder_by_id(node.get("children") or [], folder_id)
        if nested:
            return nested
    return None


def find_folder_by_app_uuid(tree: list, app_uuid: str) -> Optional[dict]:
    """Depth-first search for a folder node tagged with the given app_uuid.
    Returns the first matching node (a reference into the tree) or None.

    Used by transfer to locate the candidate folder on the new owner's
    nav_tree by tag rather than by positional path — the tag is unique
    per app so this is a 1:1 lookup."""
    for node in tree:
        if not is_folder(node):
            continue
        if node.get("app_uuid") == app_uuid:
            return node
        nested = find_folder_by_app_uuid(node.get("children") or [], app_uuid)
        if nested:
            return nested
    return None


def find_folder_by_path(tree: list, folder_path: list[int]) -> Optional[dict]:
    """Resolve a positional path like [0, 2] into the folder node it points to.
    Path entries are indices into the children array at each level. The root
    level uses the tree itself."""
    if not folder_path:
        return None
    current_level = tree
    node = None
    for idx in folder_path:
        if not isinstance(idx, int) or idx < 0 or idx >= len(current_level):
            return None
        node = current_level[idx]
        if not is_folder(node):
            return None
        current_level = node.get("children") or []
    return node


def collect_page_ids(folder_node: dict) -> list[str]:
    """All page-leaf ids under `folder_node`, recursively. Page leaves
    look like {"page_id": "..."} in the existing nav_tree JSON."""
    out: list[str] = []
    for child in folder_node.get("children") or []:
        if is_folder(child):
            out.extend(collect_page_ids(child))
        elif isinstance(child, dict) and child.get("page_id"):
            out.append(str(child["page_id"]))
    return out


def folder_subtree_for_bundle(folder_node: dict) -> dict:
    """Return a copy of the folder subtree suitable for syncing to a
    destination tenant. Strips any source-only metadata (folder_id stays
    so destinations can identify it; app_uuid stays so destination admin
    UI can show the lock badge)."""
    def _copy(node: dict) -> dict:
        out = {"label": node.get("label", "")}
        if "folder_id" in node:
            out["folder_id"] = node["folder_id"]
        if "app_uuid" in node:
            out["app_uuid"] = node["app_uuid"]
        out["children"] = [
            _copy(c) if is_folder(c) else {"page_id": c.get("page_id")}
            for c in (node.get("children") or [])
        ]
        return out
    return _copy(folder_node)


def folder_contains_app_descendant(folder_node: dict) -> bool:
    """True if any nested folder (not the node itself) carries app_uuid.
    Used to refuse marking a folder whose children already include an app."""
    for child in folder_node.get("children") or []:
        if not is_folder(child):
            continue
        if child.get("app_uuid"):
            return True
        if folder_contains_app_descendant(child):
            return True
    return False
