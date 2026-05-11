"""Rate limiting for AI endpoints.

Per-IP buckets — pre-auth this is the only key we have, and it's enough
to protect Anthropic spend from a single misbehaving caller (curious
script, runaway frontend retry loop, motivated bad actor with the tenant
URL). Once auth lands, swap the key func for the authenticated user uuid
so a shared NAT doesn't punish legitimate users.

Limits are intentionally loose enough to never bite a real interactive
session and tight enough to put a hard ceiling on token spend per IP.
Tune in conjure/router.py at the decorator sites — the values that ship
here are starting points, not policy.
"""
from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def _client_ip(request: Request) -> str:
    """Resolve the real client IP behind a proxy/ALB. Reads X-Forwarded-For
    (left-most entry = original client) when present, otherwise falls back
    to the immediate connection peer. Without this the limiter would key
    every request to the ALB's IP and treat the entire internet as one
    bucket."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return get_remote_address(request)


limiter = Limiter(key_func=_client_ip)
