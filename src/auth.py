import jwt
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import Header, HTTPException
from src.db import get_tenant_settings, get_tenant_secret

ALGORITHM = "HS256"
EXPIRE_HOURS = 24

# Sentinel returned when a route is reached without an Authorization header.
# Used by routes that serve both authenticated users and unauthenticated
# public visitors (the data API for /data/* on web pages).
PUBLIC_USER = "__public__"

# Single-use auth codes for the SSO landing flow. Replaces the previous
# ?sso_token=<JWT> URL parameter, which leaked the JWT to ALB logs, browser
# history, and Referer headers. The code is opaque, short-lived, and consumed
# on first exchange.
#
# In-memory map: code → (user_id, expiry datetime). Single process is fine
# for now — when we go multi-replica this should move to Redis or a DB
# table. Crash-loss is acceptable because the user just clicks SSO again.
AUTH_CODE_TTL_SECONDS = 30
_auth_codes: dict[str, tuple[str, datetime]] = {}


def create_auth_code(user_id: str) -> str:
    """Mint a single-use code that exchanges for a JWT within 30 seconds."""
    code = secrets.token_urlsafe(32)
    expiry = datetime.now(timezone.utc) + timedelta(seconds=AUTH_CODE_TTL_SECONDS)
    _auth_codes[code] = (user_id, expiry)
    _gc_expired_auth_codes()
    return code


def consume_auth_code(code: str) -> str:
    """Exchange a code for the user_id it was minted with. Raises 401 if
    the code is unknown, already used, or expired."""
    record = _auth_codes.pop(code, None)
    if not record:
        raise HTTPException(status_code=401, detail="Invalid or expired auth code")
    user_id, expiry = record
    if datetime.now(timezone.utc) > expiry:
        raise HTTPException(status_code=401, detail="Invalid or expired auth code")
    return user_id


def _gc_expired_auth_codes() -> None:
    """Drop any expired entries. Cheap because the dict is small."""
    now = datetime.now(timezone.utc)
    stale = [c for c, (_, exp) in _auth_codes.items() if exp < now]
    for c in stale:
        _auth_codes.pop(c, None)


async def create_token(user_id: str) -> str:
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(hours=EXPIRE_HOURS),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


async def decode_token(token: str) -> str:
    """Returns user_id or raises HTTPException.

    During a key-rotation overlap window the tenant has two valid signing
    keys: the current one (used for new signatures) and the previous one
    (still accepted so in-flight sessions don't break the moment we rotate).
    We try current first; if the signature fails AND the previous key's
    expiry hasn't passed, we try previous. Any other JWT error is fatal.
    """
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
        return payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidSignatureError:
        # Maybe it was signed under the previous key during a rotation window.
        previous_path = settings.get("jwt_secret_previous_ssm")
        expires_at = settings.get("jwt_secret_previous_expires_at")
        if previous_path and expires_at and expires_at > datetime.now(timezone.utc):
            try:
                previous_secret = get_tenant_secret(settings, "jwt_secret_previous_ssm")
                payload = jwt.decode(token, previous_secret, algorithms=[ALGORITHM])
                return payload["sub"]
            except jwt.ExpiredSignatureError:
                raise HTTPException(status_code=401, detail="Token expired")
            except jwt.InvalidTokenError:
                pass
        raise HTTPException(status_code=401, detail="Invalid token")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


async def require_user(authorization: str = Header(...)) -> str:
    """FastAPI dependency — extracts user_id from Bearer token."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return await decode_token(authorization[7:])


async def require_user_or_public(
    authorization: Optional[str] = Header(default=None),
) -> str:
    """FastAPI dependency — returns the JWT user_id, or PUBLIC_USER when no
    Authorization header is present. Use only on routes intentionally
    reachable by unauthenticated visitors (data API for public web pages).
    A malformed or expired token raises 401 — the route doesn't silently
    downgrade to public, because that would let an attacker forge a bad
    token and still get public-role access (which they could get anyway
    without the header)."""
    if not authorization:
        return PUBLIC_USER
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return await decode_token(authorization[7:])
