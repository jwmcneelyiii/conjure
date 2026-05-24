"""Background poller that watches S3 tenants.json for changes and
reloads the in-memory tenant config when its ETag changes.

This is what makes new-tenant adds take effect across all instances
without bouncing the service. With this in place, the only step needed
to live-add a tenant is writing the new tenants.json to S3 — every
instance (current and future, including ephemeral autoscaling tasks)
picks it up on the next poll tick. The design intentionally avoids any
instance-to-instance coordination so it works identically on a 2-box
ALB pair today and an autoscaling Fargate fleet later.

Ticks are essentially free on S3 since they're HEAD requests; a full GET
only happens when the ETag actually changed.
"""

import asyncio
import logging
import os

from src import db
from src.tenants_store import read_tenants_etag

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = int(os.environ.get("TENANTS_POLL_INTERVAL_SECONDS", "10"))


async def run_scheduler(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            current_etag = await asyncio.to_thread(read_tenants_etag)
            if current_etag and current_etag != db._tenants_etag:
                logger.info(
                    f"[tenants-poller] ETag changed "
                    f"({db._tenants_etag} -> {current_etag}); reloading tenants"
                )
                await asyncio.to_thread(db.load_tenants)
        except Exception as e:
            logger.warning(f"[tenants-poller] poll failed: {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            continue
