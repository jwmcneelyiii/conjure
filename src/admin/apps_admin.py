"""Superadmin endpoints for app publishing and subscription management.

All routes live under /admin/superadmin/apps and are gated by
require_superadmin. The endpoints operate against the *current tenant's*
DB — the superadmin must be logged into the publisher tenant
(EnvisionData) for any of this to do anything meaningful, because that's
where module_cj_apps is installed.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from src.admin.router import require_superadmin
from src.db import get_conjure_pool
from src.apps import installer, publisher, registry, store


router = APIRouter(
    prefix="/admin/superadmin/apps",
    tags=["superadmin-apps"],
    dependencies=[Depends(require_superadmin)],
)


# ── Apps CRUD ────────────────────────────────────────────────────────────────


class AppCreate(BaseModel):
    slug: str
    name: str
    description: Optional[str] = None


@router.post("")
async def create_app(body: AppCreate):
    """Create a new app entry. UUID is system-generated."""
    if not body.slug or "/" in body.slug or " " in body.slug:
        raise HTTPException(status_code=400, detail="slug must be a URL-safe identifier (no spaces or slashes)")
    pool = await get_conjure_pool()
    existing = await registry.get_app_by_slug(pool, body.slug)
    if existing:
        raise HTTPException(status_code=409, detail=f"App with slug '{body.slug}' already exists")
    app = await registry.create_app(pool, body.slug, body.name, body.description)
    # Convert UUID/datetime fields to strings for JSON
    return _serialize_app(app)


@router.get("")
async def list_apps():
    pool = await get_conjure_pool()
    apps = await registry.list_apps(pool)
    return [_serialize_app(a) for a in apps]


@router.get("/{slug}")
async def get_app_detail(slug: str):
    pool = await get_conjure_pool()
    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    versions = await registry.list_versions(pool, str(app["uuid"]))
    subs = await registry.list_subscriptions(pool, str(app["uuid"]))
    master_pages = await _list_master_pages(pool, slug)
    return {
        "app": _serialize_app(app),
        "versions": [_serialize(v) for v in versions],
        "subscriptions": [_serialize(s) for s in subs],
        "master_pages": [_serialize(m) for m in master_pages],
    }


async def _list_master_pages(pool, slug: str) -> list[dict]:
    """Return pages in this (publisher) tenant whose nav_path is under
    the app's folder root. These are the pages that will be bundled on
    the next publish — surfaced in the UI so the link between the app
    entity and the actual master pages is visible."""
    rows = await pool.fetch(
        """SELECT id, title, nav_path, updated_at, app_uuid
             FROM public.pages
            WHERE nav_path = $1 OR nav_path LIKE $2
            ORDER BY nav_path""",
        slug, f"{slug}/%",
    )
    return [dict(r) for r in rows]


# ── Publish ──────────────────────────────────────────────────────────────────


class PublishRequest(BaseModel):
    version: str
    folder_root: str
    notes: Optional[str] = None
    fan_out: bool = True


@router.post("/{slug}/publish")
async def publish_version(slug: str, body: PublishRequest):
    """Publish a new version of an app: build bundle from publisher's
    pages under folder_root, upload to S3, record + flip current_version,
    then fan out to subscribers."""
    pool = await get_conjure_pool()
    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")

    try:
        bundle = await publisher.publish(
            pool, slug=slug, version=body.version,
            folder_root=body.folder_root, notes=body.notes,
        )
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    result: dict = {
        "published": {
            "app_slug": slug,
            "version": body.version,
            "pages": len(bundle.get("pages") or []),
            "media": len(bundle.get("media") or []),
            "required_modules": bundle.get("required_modules") or [],
        }
    }
    if body.fan_out:
        result["fan_out"] = await installer.fan_out(pool, str(app["uuid"]), bundle)
    return result


class RepublishRequest(BaseModel):
    """Re-flip current_version to a previously-published version and
    fan out. This is the rollback path: publish v1.1 as if it were a
    new publish; subscribers converge to v1.1."""
    version: str
    fan_out: bool = True


@router.post("/{slug}/republish")
async def republish_version(slug: str, body: RepublishRequest):
    pool = await get_conjure_pool()
    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")

    versions = await registry.list_versions(pool, str(app["uuid"]))
    match = next((v for v in versions if v["version"] == body.version), None)
    if not match:
        raise HTTPException(status_code=404, detail=f"App '{slug}' has no version '{body.version}'")

    if not await registry.try_acquire_publish_lock(pool, str(app["uuid"])):
        raise HTTPException(status_code=409, detail="Publish already in progress")

    try:
        bundle = store.read_bundle(slug, body.version)
        await registry.set_current_version(pool, str(app["uuid"]), body.version)
    finally:
        await registry.release_publish_lock(pool, str(app["uuid"]))

    result: dict = {
        "republished": {"app_slug": slug, "version": body.version}
    }
    if body.fan_out:
        result["fan_out"] = await installer.fan_out(pool, str(app["uuid"]), bundle)
    return result


# ── Subscriptions ────────────────────────────────────────────────────────────


class SubscribeRequest(BaseModel):
    tenant_id: str
    install_immediately: bool = True


@router.post("/{slug}/subscribers")
async def add_subscriber(slug: str, body: SubscribeRequest):
    """Subscribe a tenant to an app. By default, immediately installs
    the current published version on that tenant."""
    pool = await get_conjure_pool()
    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")

    await registry.add_subscription(pool, str(app["uuid"]), body.tenant_id)

    install_result = None
    if body.install_immediately and app.get("current_version"):
        bundle = store.read_bundle(slug, app["current_version"])
        try:
            install_result = await installer.install(body.tenant_id, bundle)
            await registry.update_subscription_status(
                pool, str(app["uuid"]), body.tenant_id, app["current_version"],
                succeeded=True,
            )
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            await registry.update_subscription_status(
                pool, str(app["uuid"]), body.tenant_id, app["current_version"],
                succeeded=False, error=msg,
            )
            raise HTTPException(status_code=500, detail=f"Install failed: {msg}")

    return {
        "subscribed": {"app_slug": slug, "tenant_id": body.tenant_id},
        "install": install_result,
    }


@router.delete("/{slug}/subscribers/{tenant_id}")
async def remove_subscriber(slug: str, tenant_id: str):
    """Remove a subscription. Does NOT delete the app's pages from the
    tenant DB — that requires a separate uninstall action (TODO)."""
    pool = await get_conjure_pool()
    app = await registry.get_app_by_slug(pool, slug)
    if not app:
        raise HTTPException(status_code=404, detail=f"No app with slug '{slug}'")
    await registry.remove_subscription(pool, str(app["uuid"]), tenant_id)
    return {"unsubscribed": {"app_slug": slug, "tenant_id": tenant_id}}


# ── Serialization helpers ────────────────────────────────────────────────────


def _serialize(d):
    """Convert UUIDs and datetimes to strings for JSON."""
    if isinstance(d, dict):
        return {k: _serialize(v) for k, v in d.items()}
    if isinstance(d, list):
        return [_serialize(x) for x in d]
    try:
        import uuid as _uuid
        import datetime as _dt
        if isinstance(d, _uuid.UUID):
            return str(d)
        if isinstance(d, (_dt.datetime, _dt.date)):
            return d.isoformat()
    except Exception:  # noqa: BLE001
        pass
    return d


def _serialize_app(app: dict) -> dict:
    return _serialize(app)
