"""S3 helpers for app bundles.

Apps live in the same bucket as tenants config and platform settings
(TENANTS_S3_BUCKET) — that bucket already holds platform-wide state and
the app server already has IAM perms on it. Apps just claim the `apps/`
prefix.

Layout (see docs/apps-bundle-format.md):

    {TENANTS_S3_BUCKET}/
      tenants.json
      platform_settings.json
      apps/
        catalog.json
        {slug}/
          {version}/
            bundle.json
            media/{media_uuid}.{ext}
"""

import json
import os
from typing import Optional

import boto3
from botocore.exceptions import ClientError


def _bucket() -> str:
    # Reuses the existing tenants-config bucket. No separate env var for apps.
    bucket = os.environ.get("TENANTS_S3_BUCKET")
    if not bucket:
        raise RuntimeError("TENANTS_S3_BUCKET environment variable is not set")
    return bucket


def _s3():
    return boto3.client("s3")


_CATALOG_KEY = "apps/catalog.json"


# ── Catalog ──────────────────────────────────────────────────────────────────

def read_catalog() -> dict:
    """Read apps/catalog.json. Returns an empty catalog if the file doesn't exist yet."""
    try:
        resp = _s3().get_object(Bucket=_bucket(), Key=_CATALOG_KEY)
        return json.loads(resp["Body"].read())
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return {"generated_at": None, "apps": []}
        raise


def write_catalog(catalog: dict) -> None:
    _s3().put_object(
        Bucket=_bucket(),
        Key=_CATALOG_KEY,
        Body=json.dumps(catalog, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


# ── Bundles ──────────────────────────────────────────────────────────────────

def bundle_key(slug: str, version: str) -> str:
    return f"apps/{slug}/{version}/bundle.json"


def read_bundle(slug: str, version: str) -> dict:
    resp = _s3().get_object(Bucket=_bucket(), Key=bundle_key(slug, version))
    return json.loads(resp["Body"].read())


def write_bundle(slug: str, version: str, bundle: dict) -> str:
    """Write bundle.json. Returns the S3 key."""
    key = bundle_key(slug, version)
    _s3().put_object(
        Bucket=_bucket(),
        Key=key,
        Body=json.dumps(bundle, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return key


# ── Media ────────────────────────────────────────────────────────────────────

def media_key(slug: str, version: str, media_uuid: str, ext: str) -> str:
    ext = ext if ext.startswith(".") else f".{ext}"
    return f"apps/{slug}/{version}/media/{media_uuid}{ext}"


def read_media(slug: str, version: str, media_uuid: str, ext: str) -> bytes:
    resp = _s3().get_object(Bucket=_bucket(), Key=media_key(slug, version, media_uuid, ext))
    return resp["Body"].read()


def write_media(slug: str, version: str, media_uuid: str, ext: str,
                content: bytes, mime_type: str) -> str:
    """Write a media item's bytes. Returns the S3 key."""
    key = media_key(slug, version, media_uuid, ext)
    _s3().put_object(
        Bucket=_bucket(),
        Key=key,
        Body=content,
        ContentType=mime_type,
    )
    return key
