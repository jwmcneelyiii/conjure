"""S3-backed app registry.

apps/catalog.json IS the registry — there is no DB-backed equivalent.
Each entry pins a source folder in some tenant's nav_tree as the
authoritative copy of the app.

Layout:

    {TENANTS_S3_BUCKET}/
      apps/
        catalog.json   ← the registry (this file)
        media/{media_uuid}.{ext}   ← media bytes shared across tenants

No bundles, no versioned subdirs — fan-out reads pages directly from
the source tenant's DB at sync time.

Writes go through `update_catalog(mutator)`, which reads with ETag,
applies the mutator, writes with If-Match, retries on 412 conflict.
Reads are cached in-process with a short TTL; any write invalidates
the cache.
"""

import json
import os
import threading
import time
from typing import Callable, Optional

import boto3
from botocore.exceptions import ClientError


_CATALOG_KEY = "apps/catalog.json"
_CACHE_TTL_SECONDS = 5
_MAX_WRITE_RETRIES = 6


def _bucket() -> str:
    bucket = os.environ.get("TENANTS_S3_BUCKET")
    if not bucket:
        raise RuntimeError("TENANTS_S3_BUCKET environment variable is not set")
    return bucket


def _s3():
    return boto3.client("s3")


_cache_lock = threading.Lock()
_cached_catalog: Optional[dict] = None
_cached_at: float = 0.0
_cached_etag: Optional[str] = None


def _empty_catalog() -> dict:
    return {"generated_at": None, "apps": []}


def _fetch_catalog_uncached() -> tuple[dict, Optional[str]]:
    """Fetch from S3, returning (catalog, etag). Empty catalog if missing."""
    try:
        resp = _s3().get_object(Bucket=_bucket(), Key=_CATALOG_KEY)
        body = json.loads(resp["Body"].read())
        return body, resp.get("ETag")
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return _empty_catalog(), None
        raise


def read_catalog() -> dict:
    """Cached read of the registry. Returns a deep-copy so callers can
    mutate without affecting the cache."""
    global _cached_catalog, _cached_at, _cached_etag
    with _cache_lock:
        now = time.time()
        if _cached_catalog is not None and (now - _cached_at) < _CACHE_TTL_SECONDS:
            return json.loads(json.dumps(_cached_catalog))
        catalog, etag = _fetch_catalog_uncached()
        _cached_catalog = catalog
        _cached_etag = etag
        _cached_at = now
        return json.loads(json.dumps(catalog))


def invalidate_catalog_cache() -> None:
    global _cached_catalog, _cached_at, _cached_etag
    with _cache_lock:
        _cached_catalog = None
        _cached_etag = None
        _cached_at = 0.0


def update_catalog(mutator: Callable[[dict], None]) -> dict:
    """Read-modify-write the registry with optimistic concurrency.

    `mutator` is called with the catalog dict and may modify it in place.
    On S3 PreconditionFailed (412), re-reads and retries. Raises after
    `_MAX_WRITE_RETRIES` consecutive conflicts. The mutator may raise
    to abort the write — the exception propagates to the caller.

    Returns the final written catalog dict.
    """
    last_exc: Optional[Exception] = None
    for _ in range(_MAX_WRITE_RETRIES):
        current, etag = _fetch_catalog_uncached()
        mutator(current)
        # Always refresh generated_at so a no-op write still bumps it.
        import datetime
        current["generated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        body = json.dumps(current, indent=2).encode("utf-8")
        put_args = {
            "Bucket": _bucket(),
            "Key": _CATALOG_KEY,
            "Body": body,
            "ContentType": "application/json",
        }
        if etag:
            put_args["IfMatch"] = etag
        else:
            put_args["IfNoneMatch"] = "*"
        try:
            _s3().put_object(**put_args)
            invalidate_catalog_cache()
            return current
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code in ("PreconditionFailed", "412"):
                last_exc = e
                time.sleep(0.05)
                continue
            raise
    raise RuntimeError(
        f"Failed to update apps/catalog.json after {_MAX_WRITE_RETRIES} conflicts: {last_exc}"
    )


# ── Media (shared across tenants, keyed by media UUID) ──────────────────────

def media_key(media_uuid: str, ext: str) -> str:
    ext = ext if ext.startswith(".") else f".{ext}"
    return f"apps/media/{media_uuid}{ext}"


def read_media(media_uuid: str, ext: str) -> bytes:
    resp = _s3().get_object(Bucket=_bucket(), Key=media_key(media_uuid, ext))
    return resp["Body"].read()


def write_media(media_uuid: str, ext: str, content: bytes, mime_type: str) -> str:
    key = media_key(media_uuid, ext)
    _s3().put_object(
        Bucket=_bucket(), Key=key, Body=content, ContentType=mime_type,
    )
    return key
