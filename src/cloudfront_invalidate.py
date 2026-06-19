"""CloudFront cache invalidation helper.

Used by routes that mutate publicly-cacheable resources (currently:
branding) so the change is visible to viewers immediately rather than
waiting for the CloudFront edge TTL to expire.

No-op if CLOUDFRONT_DISTRIBUTION_ID is unset, so local dev and any
deployment that doesn't sit behind CloudFront just skip silently.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

logger = logging.getLogger(__name__)


async def invalidate_paths(paths: list[str]) -> None:
    """Submit a CloudFront invalidation for the given paths. Logs and
    swallows errors — a failed invalidation must never break the
    underlying mutation that already committed."""
    dist_id = os.environ.get("CLOUDFRONT_DISTRIBUTION_ID")
    if not dist_id:
        return
    try:
        await asyncio.to_thread(_invalidate_sync, dist_id, paths)
    except Exception as e:
        logger.warning("CloudFront invalidation failed for %s: %s", paths, e)


def _invalidate_sync(dist_id: str, paths: list[str]) -> None:
    import boto3
    client = boto3.client("cloudfront")
    client.create_invalidation(
        DistributionId=dist_id,
        InvalidationBatch={
            "Paths": {"Quantity": len(paths), "Items": paths},
            "CallerReference": f"conjure-{int(time.time() * 1000)}",
        },
    )
