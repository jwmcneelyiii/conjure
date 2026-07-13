import jwt
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import Cookie, Depends, Header, HTTPException, Request, Response
from src.db import get_tenant_settings, get_tenant_secret

ALGORITHM = "HS256"
EXPIRE_HOURS = 24

# Session cookie carrying the JWT. HttpOnly so JS can't read it (no
# localStorage exfiltration via XSS or compromised iframe), SameSite=Lax so
# SSO redirects from the IdP carry it back but third-party form POSTs
# don't, Secure on HTTPS. See set_auth_cookie / clear_auth_cookie.
COOKIE_NAME = "conjure_token"
COOKIE_MAX_AGE_SECONDS = EXPIRE_HOURS * 3600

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


async def _current_token_version(user_id: str) -> int:
    """Read the user's current token_version. Tokens carry this as a
    claim; decode rejects mismatches. Bumping the value on password
    change / MFA disable / admin force-logout effectively revokes every
    outstanding session for that user.

    Graceful: if migration 020 hasn't been applied yet (no `token_version`
    column), return 0. Tokens minted before the migration also default
    to `tv=0` via the `payload.get("tv", 0)` read in decode_token, so
    the comparison still validates and the feature is effectively off
    until the migration lands.
    """
    import asyncpg
    from src.db import get_conjure_pool
    pool = await get_conjure_pool()
    try:
        v = await pool.fetchval("SELECT token_version FROM users WHERE id = $1", user_id)
    except asyncpg.exceptions.UndefinedColumnError:
        return 0
    return int(v or 0)


async def create_token(user_id: str, *, extra_claims: dict | None = None) -> str:
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    payload = {
        "sub": user_id,
        "tv":  await _current_token_version(user_id),
        "exp": datetime.now(timezone.utc) + timedelta(hours=EXPIRE_HOURS),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


async def decode_token(token: str) -> str:
    """Returns user_id or raises HTTPException.

    During a key-rotation overlap window the tenant has two valid signing
    keys: the current one (used for new signatures) and the previous one
    (still accepted so in-flight sessions don't break the moment we rotate).
    We try current first; if the signature fails AND the previous key's
    expiry hasn't passed, we try previous. Any other JWT error is fatal.

    On valid-signature decode we also enforce token_version equality with
    the user row — gives us effective session revocation despite JWTs
    being stateless. Tokens that predate a password change / MFA change /
    admin force-logout return 401.
    """
    settings = await get_tenant_settings()
    secret = get_tenant_secret(settings, "jwt_secret_ssm")
    payload = None
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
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
            except jwt.ExpiredSignatureError:
                raise HTTPException(status_code=401, detail="Token expired")
            except jwt.InvalidTokenError:
                raise HTTPException(status_code=401, detail="Invalid token")
        else:
            raise HTTPException(status_code=401, detail="Invalid token")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token")
    # Token-version revocation check. Treat missing `tv` claim (old
    # tokens issued before this code shipped) as version 0 — matches
    # the default for users who haven't had their version bumped.
    token_tv = int(payload.get("tv", 0))
    current_tv = await _current_token_version(user_id)
    if token_tv != current_tv:
        raise HTTPException(status_code=401, detail="Session revoked; please sign in again")
    return user_id


async def bump_token_version(user_id: str) -> None:
    """Increment the user's token_version. Use after password change,
    MFA toggle, or admin force-logout to invalidate all outstanding
    tokens for the user. No-op if migration 020 hasn't been applied."""
    import asyncpg
    from src.db import get_conjure_pool
    pool = await get_conjure_pool()
    try:
        await pool.execute(
            "UPDATE users SET token_version = COALESCE(token_version, 0) + 1 WHERE id = $1",
            user_id,
        )
    except asyncpg.exceptions.UndefinedColumnError:
        return


async def enrich_user_dict(user: dict) -> dict:
    """Take a raw users row and attach every derived field the frontend's
    `user` object expects: roles, can_build, role_ids, is_superadmin,
    force_password_change, password_expired, and the MFA-enrollment gate.
    Strips the password hash. Does NOT add a token — only login-flow
    responses do that.

    Any endpoint that returns a user payload the frontend may pipe into
    setUser MUST route through this — otherwise derived fields get
    clobbered and gated UI (prompt bar, can_build features, etc.)
    silently disappears.
    """
    # Lazy imports — these modules import from src.auth, so importing
    # them at module load would cycle.
    from src.data.permissions import get_user_roles
    from src.mfa import compute_mfa_enrollment_gate
    from src.passwords import is_password_expired

    user_id = str(user["id"])
    roles = await get_user_roles(user_id)
    user_dict = dict(user)
    user_dict["roles"] = roles
    user_dict["can_build"] = any(r.get("can_build", False) for r in roles)
    user_dict["role_ids"] = [r.get("id") for r in roles if r.get("id")]
    user_dict["is_superadmin"] = bool(user.get("is_superadmin"))
    user_dict["force_password_change"] = bool(user.get("force_password_change"))
    user_dict["password_expired"] = await is_password_expired(user_id)
    gate = await compute_mfa_enrollment_gate(user_id)
    user_dict.update(gate)
    user_dict.pop("password", None)
    return user_dict


def _is_https_request(request: Request) -> bool:
    """True for HTTPS requests. Honors X-Forwarded-Proto so we detect TLS
    even though the ALB terminates it."""
    if request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    return request.url.scheme == "https"


def set_auth_cookie(response: Response, request: Request, token: str) -> None:
    """Attach the HttpOnly session cookie. Use on every endpoint that mints
    or refreshes a token (login, sso/exchange, password change, MFA enroll/
    disable). `secure` is conditional so local-dev HTTP still works."""
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        secure=_is_https_request(request),
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    """Drop the session cookie. Use on logout."""
    response.delete_cookie(COOKIE_NAME, path="/")


async def require_user(
    authorization: Optional[str] = Header(default=None),
    conjure_token: Optional[str] = Cookie(default=None),
) -> str:
    """FastAPI dependency — resolves user_id from the session cookie or a
    Bearer header. Cookie wins when both are present (the SPA uses cookies
    after the cutover; the header path stays so any future API client and
    inflight tabs from before the cutover continue to work)."""
    if conjure_token:
        return await decode_token(conjure_token)
    if authorization and authorization.startswith("Bearer "):
        return await decode_token(authorization[7:])
    raise HTTPException(status_code=401, detail="Missing credentials")


async def require_builder(user_id: str = Depends(require_user)) -> str:
    """FastAPI dependency — authenticated user whose roles grant can_build
    (superadmins pass too). Use on every builder-authoring route: page
    CRUD, wireframe/design saves, AI generation, builder media. Routes any
    signed-in viewer legitimately hits at runtime (change-password, MFA,
    logout, nav prefs, page-view/page-errors beacons) stay on require_user.

    Exists because portal users (see migration 040) are ordinary users
    whose valid session must NOT let them author pages or spend AI tokens.
    require_user proves who you are; this proves you're allowed to build.
    """
    from src.data.permissions import get_user_roles
    from src.db import get_conjure_pool
    roles = await get_user_roles(user_id)
    if any(r.get("can_build") for r in roles):
        return user_id
    pool = await get_conjure_pool()
    if await pool.fetchval("SELECT is_superadmin FROM users WHERE id = $1", user_id):
        return user_id
    raise HTTPException(status_code=403, detail="Builder permission required")


async def require_user_or_public(
    authorization: Optional[str] = Header(default=None),
    conjure_token: Optional[str] = Cookie(default=None),
) -> str:
    """FastAPI dependency — returns the JWT user_id, or PUBLIC_USER when no
    credential is present. Use only on routes intentionally reachable by
    unauthenticated visitors (data API for public web pages). A malformed
    or expired token raises 401 — the route doesn't silently downgrade to
    public, because that would let an attacker forge a bad token and still
    get public-role access (which they could get anyway without the
    header)."""
    if conjure_token:
        return await decode_token(conjure_token)
    if not authorization:
        return PUBLIC_USER
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    return await decode_token(authorization[7:])


async def resolve_user_or_public(
    authorization: Optional[str] = Header(default=None),
    conjure_token: Optional[str] = Cookie(default=None),
) -> str:
    """Lax variant of require_user_or_public for PAGE-SERVING routes only
    (/conjure/public-page, /public-pages): an invalid or expired credential
    silently downgrades to PUBLIC_USER instead of 401. A visitor with a
    stale cookie must still get the public page — and on a portal page the
    downgrade yields exactly the right UX (401 login_required → front-door
    redirect → fresh session). Data routes keep the strict variant: a 401
    there is a signal the SPA handles, not a page a human is stuck on."""
    token = None
    if conjure_token:
        token = conjure_token
    elif authorization and authorization.startswith("Bearer "):
        token = authorization[7:]
    if not token:
        return PUBLIC_USER
    try:
        return await decode_token(token)
    except HTTPException:
        return PUBLIC_USER
