"""Per-tenant usage audit log.

Event-log table (`usage_events`) populated by a handful of call sites in
the auth + page-serving paths. Writes are best-effort: a failure to
record an audit row must never break the user-facing operation that
triggered it.

Two retention windows, enforced by a nightly prune sweep:
  - public `page_view` rows (user_id IS NULL):       30 days
  - everything else:                                 365 days

The prune scheduler walks every tenant DB the same way `secret_rotation`
does, so per-tenant DB isolation stays intact.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Optional

import asyncpg

logger = logging.getLogger(__name__)


# Retention windows. Public page views dominate volume, so they get the
# tighter window — WAF logs and external analytics cover the longer view.
PUBLIC_PAGE_VIEW_RETENTION_DAYS = int(
    os.environ.get("USAGE_PUBLIC_PAGE_VIEW_RETENTION_DAYS", "30")
)
DEFAULT_RETENTION_DAYS = int(
    os.environ.get("USAGE_DEFAULT_RETENTION_DAYS", "365")
)

# Sweep cadence. Once a day is plenty — partial-day overshoot doesn't
# matter and we want to amortize the DELETE cost.
PRUNE_SWEEP_SECONDS = int(os.environ.get("USAGE_PRUNE_SWEEP_SECONDS", str(24 * 3600)))

# Cap the User-Agent we store; the long ones are noise and bloat the row.
USER_AGENT_MAX_LEN = 512


def _request_ip(request) -> Optional[str]:
    """Pull the client IP from the request.

    Behind ALB/CloudFront the direct peer is the proxy; the real client
    is the first entry in X-Forwarded-For. Fall back to request.client.
    """
    if request is None:
        return None
    xff = request.headers.get("x-forwarded-for") if hasattr(request, "headers") else None
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first
    client = getattr(request, "client", None)
    return getattr(client, "host", None) if client else None


def _request_ua(request) -> Optional[str]:
    if request is None:
        return None
    ua = request.headers.get("user-agent") if hasattr(request, "headers") else None
    if not ua:
        return None
    return ua[:USER_AGENT_MAX_LEN]


async def log_event(
    pool,
    event_type: str,
    *,
    user_id=None,
    page_id=None,
    request=None,
    metadata: Optional[dict] = None,
) -> None:
    """Insert one usage_events row. Never raises.

    Missing table (pre-migration tenant) is treated as no-op — same
    fallback shape as `token_usage.record`.
    """
    ip = _request_ip(request)
    ua = _request_ua(request)
    meta_json = json.dumps(metadata) if metadata else None
    try:
        await pool.execute(
            "INSERT INTO usage_events "
            "(event_type, user_id, page_id, ip, user_agent, metadata) "
            "VALUES ($1, $2, $3, $4::inet, $5, $6::jsonb)",
            event_type, user_id, page_id, ip, ua, meta_json,
        )
    except asyncpg.exceptions.UndefinedTableError:
        # Migration 035 not yet applied on this tenant — silent skip.
        return
    except Exception as e:
        # Never let an audit-log failure surface to the caller.
        logger.warning(f"[audit] log_event({event_type}) failed: {e!r}")


# ── Retention prune ────────────────────────────────────────────────────


async def prune_expired(pool) -> dict:
    """Delete rows past their retention window in the given tenant pool.

    Returns a small dict for logging. Idempotent — safe to run any number
    of times per day.
    """
    try:
        public_deleted = await pool.execute(
            "DELETE FROM usage_events "
            "WHERE event_type = 'page_view' AND user_id IS NULL "
            "  AND occurred_at < now() - ($1 || ' days')::interval",
            str(PUBLIC_PAGE_VIEW_RETENTION_DAYS),
        )
        other_deleted = await pool.execute(
            "DELETE FROM usage_events "
            "WHERE occurred_at < now() - ($1 || ' days')::interval",
            str(DEFAULT_RETENTION_DAYS),
        )
    except asyncpg.exceptions.UndefinedTableError:
        return {"public_page_views": 0, "other": 0, "skipped": "no-table"}
    return {"public_page_views": public_deleted, "other": other_deleted}


async def _prune_sweep_once() -> None:
    """Walk every tenant DB once, pruning expired rows."""
    from src.db import _tenants_by_id, get_conjure_pool, set_current_tenant

    seen_dbs = set()
    for tenant_id, config in _tenants_by_id.items():
        db = config.get("database")
        if db in seen_dbs:
            continue
        seen_dbs.add(db)

        hostnames = config.get("hostname")
        if isinstance(hostnames, list):
            hostname = hostnames[0] if hostnames else None
        else:
            hostname = hostnames
        if not hostname:
            continue

        set_current_tenant(hostname)
        try:
            pool = await get_conjure_pool()
            result = await prune_expired(pool)
            if result.get("public_page_views") or result.get("other"):
                logger.info(f"[usage-prune] tenant '{tenant_id}': {result}")
        except Exception as e:
            logger.warning(f"[usage-prune] tenant '{tenant_id}' failed: {e!r}")
        finally:
            set_current_tenant("")


async def run_prune_scheduler(stop_event: asyncio.Event) -> None:
    """Background coroutine spawned at app startup. Mirrors the
    `secret_rotation` scheduler shape: small initial delay so requests
    can serve cleanly, then a sweep every PRUNE_SWEEP_SECONDS.
    """
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=60)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        try:
            await _prune_sweep_once()
        except Exception as e:
            logger.warning(f"[usage-prune] sweep failed: {e!r}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=PRUNE_SWEEP_SECONDS)
        except asyncio.TimeoutError:
            continue
