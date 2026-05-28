"""Superadmin endpoints for the cross-tenant app registry.

All routes live under /admin/superadmin/apps and are superadmin-gated.
Superadmin is an EnvisionData-internal role — any superadmin in any
tenant can manage the registry (the registry itself is global, stored
in S3 catalog.json).

Source-tenant identity is tracked on the catalog entry:
  source_tenant_id + source_folder_id + source_owner_type + source_owner_id

The folder node in that tenant's nav_tree carries `{folder_id, app_uuid}`
as the local marker.
"""

import asyncio
import datetime
import json
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.admin.router import require_superadmin
from src.db import get_conjure_pool, get_current_tenant_id, load_tenants
# Import the db module by reference so we read the LIVE _tenants_by_id —
# load_tenants() rebinds it, so a `from src.db import _tenants_by_id` would
# capture the original empty dict and never see the loaded contents.
from src import db as _db
from src.apps import installer, publisher, registry, store


router = APIRouter(
    prefix="/admin/superadmin/apps",
    tags=["superadmin-apps"],
    dependencies=[Depends(require_superadmin)],
)


# ── In-memory per-(app_uuid, tenant_id) sync status ─────────────────────────
#
# Lost on uvicorn restart by design — we don't keep an audit log. The Apps
# detail UI shows the most recent outcome; "no known status" means either
# nothing has happened or the process restarted, and the superadmin can
# hit Resync to refresh.

_sync_status: dict[tuple[str, str], dict] = {}
_sync_status_lock = threading.Lock()


def _record_status(app_uuid: str, tenant_id: str, *, ok: bool,
                   error: Optional[str] = None) -> None:
    with _sync_status_lock:
        _sync_status[(app_uuid, tenant_id)] = {
            "ok": ok,
            "error": error,
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }


def _get_status(app_uuid: str, tenant_id: str) -> Optional[dict]:
    with _sync_status_lock:
        return _sync_status.get((app_uuid, tenant_id))


# ── Helpers ─────────────────────────────────────────────────────────────────

def _tenant_cfg(tenant_id: str) -> dict:
    if not _db._tenants_by_id:
        load_tenants()
    cfg = _db._tenants_by_id.get(tenant_id)
    if not cfg:
        raise HTTPException(status_code=404, detail=f"Unknown tenant '{tenant_id}'")
    return {**cfg, "id": tenant_id}


def _validate_required_modules(declared: list[str]) -> None:
    available = set(publisher.list_available_modules())
    bad = [m for m in declared if m not in available]
    if bad:
        raise HTTPException(
            status_code=400,
            detail=f"Required modules not on this platform: {bad}. "
                   f"Available: {sorted(available)}",
        )


async def _build_snapshot_for(app_entry: dict) -> dict:
    """Open source pool, build the snapshot, close the pool."""
    from src.admin.superadmin import _get_tenant_pool
    source_pool = await _get_tenant_pool(app_entry["source_tenant_id"])
    try:
        source_cfg = _tenant_cfg(app_entry["source_tenant_id"])
        return await publisher.build_snapshot(
            source_pool,
            app_entry=app_entry,
            source_database=source_cfg["database"],
        )
    finally:
        await source_pool.close()


async def _sync_app_to_tenant(app_entry: dict, dest_tenant_id: str) -> dict:
    """Build snapshot + install on dest_tenant. Returns the installer result.
    Records sync status (ok/error) regardless of outcome — re-raises on failure."""
    try:
        snapshot = await _build_snapshot_for(app_entry)
        source_cfg = _tenant_cfg(app_entry["source_tenant_id"])
        result = await installer.install(
            dest_tenant_id=dest_tenant_id,
            source_tenant_cfg=source_cfg,
            snapshot=snapshot,
        )
        _record_status(app_entry["app_uuid"], dest_tenant_id, ok=True)
        return result
    except Exception as e:
        _record_status(
            app_entry["app_uuid"], dest_tenant_id,
            ok=False, error=str(e),
        )
        raise


# ── List / get ──────────────────────────────────────────────────────────────

@router.get("/_modules")
async def list_modules():
    return {"modules": publisher.list_available_modules()}


@router.get("/_tenant-roles")
async def list_tenant_roles(tenant_id: str):
    """Return the roles defined on `tenant_id`. Powers the role-picker in
    the publish-to-role dialog. Lives above /{slug} so FastAPI matches
    the literal path before the dynamic one."""
    from src.admin.superadmin import _get_tenant_pool
    pool = await _get_tenant_pool(tenant_id)
    try:
        rows = await pool.fetch(
            "SELECT id, name, description FROM public.roles ORDER BY name"
        )
        return [
            {"id": str(r["id"]), "name": r["name"], "description": r["description"]}
            for r in rows
        ]
    finally:
        await pool.close()


@router.get("/_tenant-users")
async def list_tenant_users(tenant_id: str):
    """Return the users defined on `tenant_id` with their is_superadmin
    flag. Powers the user-picker in the transfer modal (filtered to
    superadmins, since only superadmins can manage app sources)."""
    from src.admin.superadmin import _get_tenant_pool
    pool = await _get_tenant_pool(tenant_id)
    try:
        rows = await pool.fetch(
            """SELECT id, username, email,
                      COALESCE(is_superadmin, false) AS is_superadmin
                 FROM public.users
                WHERE deactivated_at IS NULL
                ORDER BY username"""
        )
        return [
            {"id": str(r["id"]), "username": r["username"], "email": r["email"],
             "is_superadmin": bool(r["is_superadmin"])}
            for r in rows
        ]
    finally:
        await pool.close()


@router.get("")
async def list_apps():
    return registry.list_apps()


@router.get("/{slug}")
async def get_app(slug: str):
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")

    # Subscriber tenants + when they were last synced. "Last synced" is
    # derived from max(pages.updated_at) on the destination — persistent
    # across server restarts and visible from any process in the cluster.
    # The in-memory _sync_status dict holds transient error info; we only
    # surface a recorded error if it's NEWER than the derived sync time
    # (otherwise a successful sync after the error makes the error stale).
    rows = await installer.list_subscribers_with_sync_time(app["app_uuid"])
    subs = []
    for tid, derived_at in rows:
        st = _get_status(app["app_uuid"], tid) or {}
        # The in-memory status's "at" is an ISO string; the derived one is a
        # datetime — normalize for comparison.
        in_mem_at_str = st.get("at")
        in_mem_at = None
        if in_mem_at_str:
            try:
                in_mem_at = datetime.datetime.fromisoformat(in_mem_at_str)
            except Exception:
                in_mem_at = None
        error_is_current = (
            st.get("ok") is False
            and in_mem_at is not None
            and (derived_at is None or in_mem_at > derived_at)
        )
        subs.append({
            "tenant_id":  tid,
            "last_ok":    False if error_is_current else True,
            "last_error": st.get("error") if error_is_current else None,
            "last_at":    derived_at.isoformat() if derived_at else None,
        })

    # Unpinned source-folder pages (drift visibility) + owner display name.
    # Owner name comes from the source tenant's users/roles table so the
    # UI can show "owner: jimadmin" instead of "owner: user 6edeeeaf…".
    unpinned: list[dict] = []
    owner_name = None
    try:
        from src.admin.superadmin import _get_tenant_pool
        source_pool = await _get_tenant_pool(app["source_tenant_id"])
        try:
            unpinned = await publisher.unpinned_pages_in_folder(
                source_pool,
                app["source_owner_type"],
                app["source_owner_id"],
                app["source_folder_id"],
            )
            if app["source_owner_type"] == "user":
                r = await source_pool.fetchrow(
                    "SELECT username FROM public.users WHERE id = $1",
                    app["source_owner_id"],
                )
                if r:
                    owner_name = r["username"]
            elif app["source_owner_type"] == "role":
                r = await source_pool.fetchrow(
                    "SELECT name FROM public.roles WHERE id = $1",
                    app["source_owner_id"],
                )
                if r:
                    owner_name = r["name"]
        finally:
            await source_pool.close()
    except Exception:
        # Source tenant unreachable — surface in detail but don't 500.
        pass

    app_with_owner = {**app, "source_owner_name": owner_name}
    return {
        "app":               app_with_owner,
        "subscribers":       subs,
        "unpinned_pages":    unpinned,
    }


# ── from-folder: right-click "Save as App" target ──────────────────────────

class FromFolderRequest(BaseModel):
    folder_path: list[int]   # positional path in the caller's nav_tree
    name: str
    slug: str
    description: Optional[str] = None
    required_modules: list[str] = []


@router.post("/from-folder")
async def from_folder(body: FromFolderRequest, user_id: str = Depends(require_superadmin)):
    try:
        registry.validate_slug(body.slug)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _validate_required_modules(body.required_modules)
    if registry.get_app_by_slug(body.slug):
        raise HTTPException(status_code=409, detail=f"slug '{body.slug}' already in use")

    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT nav_tree FROM users WHERE id = $1", user_id)
    if not row:
        raise HTTPException(status_code=404, detail="caller user not found")
    tree = row["nav_tree"]
    if isinstance(tree, str):
        tree = json.loads(tree)
    if not isinstance(tree, list):
        tree = []

    folder = registry.find_folder_by_path(tree, body.folder_path)
    if not folder:
        raise HTTPException(status_code=404, detail="folder_path does not resolve to a folder")
    # If the folder is already tagged, verify the tag corresponds to a real
    # catalog entry. If it doesn't — orphan state from a previously-failed
    # from-folder attempt — silently strip the tag and proceed. The matching
    # tree write happens below alongside the new minting.
    existing_app_uuid = folder.get("app_uuid")
    if existing_app_uuid:
        if registry.get_app_by_uuid(existing_app_uuid):
            raise HTTPException(status_code=409, detail="folder is already an app source")
        # Orphan tag — clear it and let the rest of the flow re-tag with a fresh uuid.
        folder.pop("app_uuid", None)
        folder.pop("folder_id", None)
    if registry.folder_contains_app_descendant(folder):
        raise HTTPException(status_code=409, detail="folder contains a nested app folder; nested apps are not supported")

    # At least one pinned page must exist somewhere under the folder.
    tenant_id = get_current_tenant_id()
    page_ids = registry.collect_page_ids(folder)
    if not page_ids:
        raise HTTPException(status_code=400, detail="folder has no pages — add and pin at least one before marking as an App")
    pinned_count = await pool.fetchval(
        """SELECT count(*) FROM public.pages
            WHERE id::text = ANY($1::text[])
              AND published_version_id IS NOT NULL""",
        page_ids,
    )
    if not pinned_count:
        raise HTTPException(status_code=400, detail="no pages in the folder are pinned — pin a version before marking as an App")

    # Mint both UUIDs locally so we can write nav_tree first; if catalog
    # registration fails afterward (slug collision), we strip the tags so
    # the two don't drift apart.
    import uuid as _uuid
    folder_id = str(_uuid.uuid4())
    new_app_uuid = str(_uuid.uuid4())
    folder["folder_id"] = folder_id
    folder["app_uuid"] = new_app_uuid
    await pool.execute(
        "UPDATE users SET nav_tree = $1::jsonb WHERE id = $2",
        json.dumps(tree), user_id,
    )

    try:
        entry = registry.create_app(
            slug=body.slug,
            name=body.name,
            description=body.description,
            source_tenant_id=tenant_id,
            source_folder_id=folder_id,
            source_owner_type="user",
            source_owner_id=user_id,
            required_modules=body.required_modules,
            app_uuid=new_app_uuid,
        )
    except Exception as e:
        # Roll back the nav_tree tagging on any failure — without this,
        # a partial failure leaves the folder tagged in nav_tree but with
        # no matching catalog entry, blocking the user from retrying.
        # Catches anything (not just ValueError) because catalog writes
        # can fail with S3 / network / json / asyncpg errors too.
        folder.pop("folder_id", None)
        folder.pop("app_uuid", None)
        try:
            await pool.execute(
                "UPDATE users SET nav_tree = $1::jsonb WHERE id = $2",
                json.dumps(tree), user_id,
            )
        except Exception:
            # Rollback itself failed; don't shadow the original error.
            pass
        if isinstance(e, ValueError):
            raise HTTPException(status_code=409, detail=str(e))
        raise HTTPException(
            status_code=500,
            detail=f"Failed to register app in catalog: {type(e).__name__}: {e}",
        )

    return entry


# ── Update (name/description/required_modules/allow_transfer) ─────────────

class UpdateAppRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    required_modules: Optional[list[str]] = None
    allow_transfer: Optional[bool] = None


@router.put("/{slug}")
async def update_app(slug: str, body: UpdateAppRequest):
    if body.required_modules is not None:
        _validate_required_modules(body.required_modules)
    try:
        return registry.update_app(
            slug, name=body.name, description=body.description,
            required_modules=body.required_modules,
            allow_transfer=body.allow_transfer,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ── Delete (unmark + remove catalog entry) ──────────────────────────────────

@router.delete("/{slug}")
async def delete_app(slug: str, force: bool = False):
    """Delete the app from the registry. If subscribers exist, refuses
    unless ?force=true; with force, also CASCADES uninstall to every
    subscriber tenant so orphan canonical/published pages don't linger
    after the catalog entry is gone."""
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")

    subscribers = await installer.list_subscriber_tenants(app["app_uuid"])
    if subscribers and not force:
        raise HTTPException(
            status_code=409,
            detail=f"App is installed on tenants {subscribers}. "
                   f"Uninstall first or pass ?force=true.",
        )

    # Cascade uninstall before we drop the catalog entry. Without this,
    # destination tenants keep orphan rows (canonicals + published copies
    # carrying the now-gone app_uuid), the frontend renders them as a
    # ghost folder, and re-creating an app with the same slug produces a
    # confusing "two of everything" state. Best-effort per tenant so one
    # bad uninstall doesn't block deleting the registry entry.
    for tid in subscribers:
        try:
            await installer.uninstall(dest_tenant_id=tid, app_uuid=app["app_uuid"])
        except Exception:
            pass

    # Strip tag from source nav_tree (best-effort; don't block delete on this).
    try:
        from src.admin.superadmin import _get_tenant_pool
        source_pool = await _get_tenant_pool(app["source_tenant_id"])
        try:
            owner_table = "users" if app["source_owner_type"] == "user" else "roles"
            row = await source_pool.fetchrow(
                f"SELECT nav_tree FROM {owner_table} WHERE id = $1",
                app["source_owner_id"],
            )
            if row:
                tree = row["nav_tree"]
                if isinstance(tree, str):
                    tree = json.loads(tree)
                node = registry.find_folder_by_id(tree or [], app["source_folder_id"])
                if node:
                    node.pop("folder_id", None)
                    node.pop("app_uuid", None)
                    await source_pool.execute(
                        f"UPDATE {owner_table} SET nav_tree = $1::jsonb WHERE id = $2",
                        json.dumps(tree), app["source_owner_id"],
                    )
        finally:
            await source_pool.close()
    except Exception:
        pass

    try:
        registry.delete_app(slug)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"deleted": slug}


# ── Install / uninstall / resync ────────────────────────────────────────────

class TenantTargetRequest(BaseModel):
    tenant_id: str


@router.post("/{slug}/install")
async def install_app(slug: str, body: TenantTargetRequest):
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    if body.tenant_id == app["source_tenant_id"]:
        raise HTTPException(
            status_code=400,
            detail="Cannot install an app on its own source tenant.",
        )
    try:
        result = await _sync_app_to_tenant(app, body.tenant_id)
    except installer.InstallError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Install failed: {e}")
    return {"installed": result}


@router.post("/{slug}/uninstall")
async def uninstall_app(slug: str, body: TenantTargetRequest):
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    try:
        result = await installer.uninstall(
            dest_tenant_id=body.tenant_id, app_uuid=app["app_uuid"],
        )
        _record_status(app["app_uuid"], body.tenant_id, ok=True)
    except installer.InstallError as e:
        _record_status(app["app_uuid"], body.tenant_id, ok=False, error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    return {"uninstalled": result}


@router.post("/{slug}/resync")
async def resync_app(slug: str, body: TenantTargetRequest):
    """Manual retry of a sync to one tenant. Same as install but allowed
    even if there's currently no status row for the pairing."""
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    try:
        result = await _sync_app_to_tenant(app, body.tenant_id)
    except installer.InstallError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"resynced": result}


# ── Publish-to-role / Unpublish-from-role ──────────────────────────────────

class PublishToRoleRequest(BaseModel):
    tenant_id: str
    role_id: str


@router.post("/{slug}/publish-to-role")
async def publish_app_to_role(slug: str, body: PublishToRoleRequest):
    """Publish this app's installed canonical pages on a tenant to the
    chosen role. Creates a role-published copy per page and adds the
    role with full CRUD on every required module's connection so role
    users can interact with the data."""
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    try:
        result = await installer.publish_app_to_role(
            dest_tenant_id=body.tenant_id,
            app_uuid=app["app_uuid"],
            role_id=body.role_id,
        )
    except installer.InstallError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"published": result}


@router.post("/{slug}/unpublish-from-role")
async def unpublish_app_from_role(slug: str, body: PublishToRoleRequest):
    """Remove role-published copies of this app for the chosen role on a
    tenant. Connection permissions are left alone — other apps may
    share the same role+module combo."""
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    try:
        result = await installer.unpublish_app_from_role(
            dest_tenant_id=body.tenant_id,
            app_uuid=app["app_uuid"],
            role_id=body.role_id,
        )
    except installer.InstallError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"unpublished": result}


# ── Transfer ────────────────────────────────────────────────────────────────

class TransferRequest(BaseModel):
    new_source_tenant_id: str
    new_owner_id: str  # must be a superadmin user on new_source_tenant_id


@router.post("/{slug}/transfer")
async def transfer_app(slug: str, body: TransferRequest):
    """Transfer source authorship of an app to a different tenant.

    The new owner is always a superadmin user — apps are only manageable
    by superadmins, so handing source to anyone else creates dead state.
    The destination folder is located by searching the new owner's
    nav_tree for the folder tagged with this app's uuid; the operator
    doesn't have to count positional paths."""
    app = registry.get_app_by_slug(slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    if not app.get("allow_transfer"):
        raise HTTPException(
            status_code=409,
            detail="allow_transfer is false for this app; toggle it on first.",
        )
    if body.new_source_tenant_id == app["source_tenant_id"]:
        raise HTTPException(status_code=400, detail="new source tenant is the current source")

    from src.admin.superadmin import _get_tenant_pool

    new_pool = await _get_tenant_pool(body.new_source_tenant_id)
    try:
        row = await new_pool.fetchrow(
            """SELECT nav_tree, COALESCE(is_superadmin, false) AS is_superadmin, username
                 FROM public.users WHERE id = $1""",
            body.new_owner_id,
        )
        if not row:
            raise HTTPException(
                status_code=404,
                detail=f"User {body.new_owner_id} not found on tenant '{body.new_source_tenant_id}'",
            )
        if not row["is_superadmin"]:
            raise HTTPException(
                status_code=400,
                detail=f"User '{row['username']}' is not a superadmin; "
                       f"transfer can only hand ownership to a superadmin.",
            )
        tree = row["nav_tree"]
        if isinstance(tree, str):
            tree = json.loads(tree)
        if not isinstance(tree, list):
            tree = []
        node = registry.find_folder_by_app_uuid(tree, app["app_uuid"])
        if not node:
            raise HTTPException(
                status_code=400,
                detail=f"User '{row['username']}' on tenant '{body.new_source_tenant_id}' "
                       f"has no folder for this app in their nav_tree. They need to install "
                       f"the app first so the folder structure is in place, OR pick a "
                       f"different superadmin who already has it.",
            )
        new_folder_id = node.get("folder_id")
        if not new_folder_id:
            import uuid as _uuid
            new_folder_id = str(_uuid.uuid4())
            node["folder_id"] = new_folder_id
            await new_pool.execute(
                "UPDATE public.users SET nav_tree = $1::jsonb WHERE id = $2",
                json.dumps(tree), body.new_owner_id,
            )
    finally:
        await new_pool.close()

    # Strip app_uuid+folder_id from the OLD source folder so it's no longer marked there.
    try:
        old_pool = await _get_tenant_pool(app["source_tenant_id"])
        try:
            old_owner_table = "users" if app["source_owner_type"] == "user" else "roles"
            row = await old_pool.fetchrow(
                f"SELECT nav_tree FROM {old_owner_table} WHERE id = $1",
                app["source_owner_id"],
            )
            if row:
                old_tree = row["nav_tree"]
                if isinstance(old_tree, str):
                    old_tree = json.loads(old_tree)
                old_node = registry.find_folder_by_id(old_tree or [], app["source_folder_id"])
                if old_node:
                    old_node.pop("folder_id", None)
                    old_node.pop("app_uuid", None)
                    await old_pool.execute(
                        f"UPDATE {old_owner_table} SET nav_tree = $1::jsonb WHERE id = $2",
                        json.dumps(old_tree), app["source_owner_id"],
                    )
        finally:
            await old_pool.close()
    except Exception:
        # Old source unreachable — log via status but don't block the transfer.
        pass

    updated = registry.transfer_source(
        slug,
        new_source_tenant_id=body.new_source_tenant_id,
        new_source_folder_id=new_folder_id,
        new_source_owner_type="user",
        new_source_owner_id=body.new_owner_id,
    )
    return {"transferred": updated}


# ── Background fan-out trigger (called from page-pin / nav_tree hooks) ─────

_background_tasks: set = set()


def fire_and_forget_fan_out(app_uuid: str) -> None:
    """Spawn a background task to re-sync every subscriber of this app.
    Safe to call from inside an asyncio context. No-op if no event loop.

    Holds the task in a module-level set so the GC doesn't sweep it
    before it executes — asyncio's event loop only weak-references
    tasks, and a fire-and-forget pattern without a strong reference
    will sometimes silently never run. The done-callback removes the
    task from the set once it completes (success or failure)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_fan_out_task(app_uuid))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _fan_out_task(app_uuid: str) -> None:
    app = registry.get_app_by_uuid(app_uuid)
    if not app:
        return
    subscribers = await installer.list_subscriber_tenants(app_uuid)
    for tid in subscribers:
        try:
            await _sync_app_to_tenant(app, tid)
        except Exception:
            # Status already recorded by _sync_app_to_tenant; keep going.
            pass


# ── Helpers used by page-pin / page-delete / nav_tree hooks ────────────────

async def find_apps_for_page(pool, tenant_id: str, page_id: str) -> list[str]:
    """Return app_uuids whose source folder (in this tenant) contains
    `page_id`. Walks each candidate app's source nav_tree."""
    candidates = [
        a for a in registry.list_apps()
        if a.get("source_tenant_id") == tenant_id
    ]
    if not candidates:
        return []
    out: list[str] = []
    for app in candidates:
        owner_table = "users" if app["source_owner_type"] == "user" else "roles"
        try:
            row = await pool.fetchrow(
                f"SELECT nav_tree FROM public.{owner_table} WHERE id = $1",
                app["source_owner_id"],
            )
        except Exception:
            continue
        if not row:
            continue
        tree = row["nav_tree"]
        if isinstance(tree, str):
            tree = json.loads(tree)
        folder = registry.find_folder_by_id(tree or [], app["source_folder_id"])
        if folder and str(page_id) in registry.collect_page_ids(folder):
            out.append(app["app_uuid"])
    return out


def find_apps_owned_by_user(tenant_id: str, user_id: str) -> list[dict]:
    """Catalog entries whose source is (tenant_id, owner_type=user, owner_id=user_id)."""
    return [
        a for a in registry.list_apps()
        if a.get("source_tenant_id") == tenant_id
        and a.get("source_owner_type") == "user"
        and a.get("source_owner_id") == user_id
    ]


def validate_user_nav_tree_app_tags(tenant_id: str, user_id: str,
                                    new_tree: list) -> None:
    """Walk the user's incoming nav_tree and verify every folder with an
    `app_uuid` tag matches an existing catalog entry whose source is
    (tenant_id, this user). Refuses any unknown / un-owned / un-minted tag.
    Raises HTTPException on violation."""
    expected = {
        a["app_uuid"]: a for a in find_apps_owned_by_user(tenant_id, user_id)
    }

    seen_app_uuids: set[str] = set()

    def _walk(level: list) -> None:
        for node in level:
            if not isinstance(node, dict) or "children" not in node:
                continue
            tag = node.get("app_uuid")
            if tag:
                app = expected.get(tag)
                if not app:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Folder tagged with app_uuid '{tag}' is not "
                               f"an app you own on this tenant. Mark folders "
                               f"as Apps via the right-click action only.",
                    )
                if node.get("folder_id") != app["source_folder_id"]:
                    raise HTTPException(
                        status_code=403,
                        detail=f"folder_id for app '{app['slug']}' has been "
                               f"altered; the tag is locked to its minted id.",
                    )
                seen_app_uuids.add(tag)
            _walk(node.get("children") or [])

    _walk(new_tree or [])

    missing = set(expected.keys()) - seen_app_uuids
    if missing:
        slugs = [expected[u]["slug"] for u in missing]
        raise HTTPException(
            status_code=403,
            detail=f"Your nav_tree no longer contains apps you own: {slugs}. "
                   f"Unmark them via the Apps admin first.",
        )


async def fire_and_forget_fan_out_for_page(pool, tenant_id: str,
                                            page_id: str) -> None:
    """Find every app whose source folder contains `page_id` on this
    tenant; fire a background fan-out for each."""
    for app_uuid in await find_apps_for_page(pool, tenant_id, page_id):
        fire_and_forget_fan_out(app_uuid)


def fire_and_forget_fan_out_for_user_apps(tenant_id: str, user_id: str) -> None:
    """After a nav_tree update by `user_id`, fan out every app sourced
    from that user — structural changes inside the folder need to mirror."""
    for app in find_apps_owned_by_user(tenant_id, user_id):
        fire_and_forget_fan_out(app["app_uuid"])
