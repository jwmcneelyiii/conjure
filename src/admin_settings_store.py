"""Platform-wide settings stored as JSON in the tenants S3 bucket.

Same bucket and pattern as tenants_store, but holds settings that apply
to the whole platform (rate-limit thresholds, etc.) — anything that's a
single dial across every tenant rather than per-tenant config.

Cached in-process for 30 seconds so the rate limiter doesn't hit S3 on
every request, with explicit invalidation on save so a Settings-tab
update is reflected immediately on the box that handled the save.
Other boxes pick up the new values within the TTL.
"""
from __future__ import annotations

import json
import os
import time
from copy import deepcopy

import boto3

_SETTINGS_KEY = "platform_settings.json"
_CACHE_TTL_SECONDS = 30

# Shipping defaults. Any field missing from the S3 doc inherits from here,
# so adding a new setting later doesn't require pre-writing the file.
DEFAULTS: dict = {
    "rate_limits": {
        # Per-user limits (key = JWT sub).
        "ai_generate": {"per_minute": 20, "per_hour": 200},
        "ai_chat":     {"per_minute": 60, "per_hour": 600},
        "ai_panel":    {"per_minute": 30, "per_hour": 300},
        "ai_debug":    {"per_minute": 30, "per_hour": 300},
        # Per-IP — pre-auth, no JWT available yet.
        "login":       {"per_minute": 5,  "per_hour": 20},
    },
    "secret_rotation": {
        # How old a secret must be before the scheduler auto-rotates it.
        # Manual rotation via the UI is always available regardless.
        "jwt_rotate_after_days":         90,
        "db_password_rotate_after_days": 90,
    },
}

_cache: dict | None = None
_cache_at: float = 0.0


def _bucket() -> str:
    bucket = os.environ.get("TENANTS_S3_BUCKET")
    if not bucket:
        raise RuntimeError("TENANTS_S3_BUCKET environment variable is not set")
    return bucket


def _merge_defaults(loaded: dict) -> dict:
    """Deep-merge loaded values over DEFAULTS so new defaults appear without
    forcing a write to the S3 doc, and so partial config is fine."""
    out = deepcopy(DEFAULTS)
    for k, v in (loaded or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            for inner_k, inner_v in v.items():
                if isinstance(inner_v, dict) and isinstance(out[k].get(inner_k), dict):
                    out[k][inner_k] = {**out[k][inner_k], **inner_v}
                else:
                    out[k][inner_k] = inner_v
        else:
            out[k] = v
    return out


def read_settings(force_refresh: bool = False) -> dict:
    """Return the current platform settings, defaults-merged. Cached in
    process for 30 seconds. Falls back silently to DEFAULTS if the S3
    object is missing — required for first-run before anyone clicks Save.
    """
    global _cache, _cache_at
    now = time.time()
    if not force_refresh and _cache is not None and (now - _cache_at) < _CACHE_TTL_SECONDS:
        return _cache

    s3 = boto3.client("s3")
    try:
        resp = s3.get_object(Bucket=_bucket(), Key=_SETTINGS_KEY)
        loaded = json.loads(resp["Body"].read())
    except s3.exceptions.NoSuchKey:
        loaded = {}
    except Exception:
        # On any S3 hiccup we'd rather serve cached defaults than 500 the
        # request that triggered the read. Re-read on next call.
        if _cache is not None:
            return _cache
        loaded = {}

    _cache = _merge_defaults(loaded)
    _cache_at = now
    return _cache


def write_settings(data: dict) -> dict:
    """Write the (defaults-merged) settings to S3 and refresh the cache.
    Returns the value as it was saved (so the UI sees the same shape the
    server reads back)."""
    global _cache, _cache_at
    merged = _merge_defaults(data)
    s3 = boto3.client("s3")
    body = (json.dumps(merged, indent=2) + "\n").encode("utf-8")
    s3.put_object(
        Bucket=_bucket(),
        Key=_SETTINGS_KEY,
        Body=body,
        ContentType="application/json",
    )
    _cache = merged
    _cache_at = time.time()
    return merged


def invalidate_cache() -> None:
    """Force the next read to hit S3. Useful after an out-of-band edit."""
    global _cache, _cache_at
    _cache = None
    _cache_at = 0.0
