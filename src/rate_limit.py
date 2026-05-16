"""Rate limiting for AI and auth endpoints.

Two key functions:

- `user_or_ip`: for authenticated endpoints. Pulls the JWT subject out
  of the Authorization header so the limit is per-user (one bad actor
  with a stolen token can't burn the bill from a single account).
  Falls back to client IP if no token is present, so pre-auth misuse
  still gets capped.

- `client_ip`: for endpoints where there's no JWT yet (login). Per-IP
  via X-Forwarded-For so the ALB doesn't collapse the whole internet
  into one bucket.

Thresholds live in `platform_settings.json` on S3 and are editable from
the superadmin Settings tab. The decorators here look up the current
threshold per-request via the `_limit_*` helpers, so a Save in the UI
reflects within 30s on every box (the in-memory cache TTL in
admin_settings_store).
"""
from __future__ import annotations

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from src.admin_settings_store import read_settings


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


def _user_or_ip(request: Request) -> str:
    """Key by JWT subject if a Bearer token is present, else client IP.

    We don't fully verify the token here — slowapi runs *before* FastAPI's
    dependency injection, and a partial verify would duplicate work. We
    just pull the `sub` claim. If the token is forged the request still
    has to clear `Depends(require_user)` downstream, which does the real
    verification. The only consequence of a forged token at this layer
    is the attacker chooses their own bucket — and the IP fallback would
    have done that anyway. So this is safe.
    """
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:]
        # JWT format is header.payload.signature — middle segment is the
        # base64url-encoded JSON claims. Decode without verifying.
        parts = token.split(".")
        if len(parts) == 3:
            import base64
            import json
            try:
                pad = parts[1] + "=" * (-len(parts[1]) % 4)
                claims = json.loads(base64.urlsafe_b64decode(pad))
                sub = claims.get("sub")
                if sub:
                    return f"user:{sub}"
            except Exception:
                pass
    return f"ip:{_client_ip(request)}"


def _limit_for(key: str) -> str:
    """Return a 'N/minute;M/hour' string for the named limit, read from
    platform_settings.json. Called per-request by slowapi when the route
    decorator wraps the handler — slowapi accepts a callable so this can
    track live config changes without restart."""
    cfg = read_settings()["rate_limits"].get(key, {})
    per_minute = int(cfg.get("per_minute", 60))
    per_hour = int(cfg.get("per_hour", 600))
    return f"{per_minute}/minute;{per_hour}/hour"


# Limit-string callables for the decorator sites. Each returns a string
# of the form "N/minute;M/hour" derived from the current settings. slowapi
# invokes the limit provider with no arguments at request time, so these
# take no parameters (do not add `request: Request` — slowapi 0.1.9
# raises TypeError if the callable has required args).
def rl_ai_generate() -> str:  return _limit_for("ai_generate")
def rl_ai_chat() -> str:      return _limit_for("ai_chat")
def rl_ai_panel() -> str:     return _limit_for("ai_panel")
def rl_ai_debug() -> str:     return _limit_for("ai_debug")
def rl_login() -> str:        return _limit_for("login")


# Most AI endpoints want per-user keying.
limiter = Limiter(key_func=_user_or_ip)

# The login endpoint has no JWT yet so it must be per-IP.
login_limiter = Limiter(key_func=_client_ip)
