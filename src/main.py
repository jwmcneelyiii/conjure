from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse
from contextlib import asynccontextmanager
from pathlib import Path
import json
from src.conjure import grid_spec
from src.db import close_pools, load_tenants, set_current_tenant, set_current_request_base_url
from src.conjure.router import router as conjure_router
from src.admin.router import router as admin_router
from src.admin.superadmin import router as superadmin_router
from src.admin.apps_admin import router as apps_admin_router
from src.data.router import router as data_router
from src.sso import router as sso_router
from src.uploads.router import router as uploads_router
from src.email.router import router as email_router

STATIC_DIR = Path(__file__).parent / "static"


async def ensure_uploads_system():
    """Ensure the uploads schema and hidden system connection exist for every tenant.

    The Uploads connection stores no credentials — it uses the tenant pool
    at query time (any config without a 'host' key uses the tenant pool).
    """
    import json
    from src.db import _tenants_by_host, set_current_tenant, get_conjure_pool

    seen = set()
    for hostname, tenant_config in _tenants_by_host.items():
        db_name = tenant_config["database"]
        if db_name in seen:
            continue
        seen.add(db_name)

        set_current_tenant(hostname)
        try:
            pool = await get_conjure_pool()
            await pool.execute("CREATE SCHEMA IF NOT EXISTS uploads")
            existing = await pool.fetchrow(
                "SELECT id FROM connections WHERE is_builtin = true AND name = 'Uploads'"
            )
            if not existing:
                await pool.execute(
                    """INSERT INTO connections (name, conn_type, config, is_builtin)
                       VALUES ('Uploads', 'postgres', $1::jsonb, true)""",
                    json.dumps({"schema": "uploads"})
                )
        except Exception as e:
            import logging
            logging.warning(f"Skipping uploads setup for {hostname} ({db_name}): {e}")

    set_current_tenant("")


async def migrate_connection_secrets():
    """Migrate any plain-text passwords in connection configs to SSM. Idempotent."""
    import json, logging
    from src.db import (
        _tenants_by_host, set_current_tenant, get_conjure_pool,
        get_secret_keys, store_connection_secrets,
    )

    seen = set()
    for hostname, tenant_config in _tenants_by_host.items():
        db_name = tenant_config["database"]
        if db_name in seen:
            continue
        seen.add(db_name)

        set_current_tenant(hostname)
        try:
            pool = await get_conjure_pool()
            conns = await pool.fetch("SELECT * FROM connections ORDER BY name")
            for c in conns:
                cfg = c["config"] or {}
                if isinstance(cfg, str):
                    cfg = json.loads(cfg)
                secret_keys = get_secret_keys(c["conn_type"])
                needs_migration = any(
                    k in cfg and not cfg.get(f"{k}_ssm")
                    for k in secret_keys
                )
                if not needs_migration:
                    continue
                sanitized = store_connection_secrets(str(c["id"]), c["conn_type"], cfg)
                await pool.execute(
                    "UPDATE connections SET config = $1::jsonb WHERE id = $2",
                    json.dumps(sanitized), c["id"]
                )
                logging.info(f"Migrated secrets for connection '{c['name']}' in {db_name}")
        except Exception as e:
            logging.warning(f"Skipping secret migration for {hostname} ({db_name}): {e}")

    set_current_tenant("")


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio
    from src.secret_rotation import run_scheduler
    from src.email.health import run_scheduler as run_email_health_scheduler
    from src.audit import run_prune_scheduler as run_audit_prune_scheduler
    load_tenants()
    await ensure_uploads_system()
    await migrate_connection_secrets()
    # Background tasks tied to lifespan so they shut down cleanly on
    # SIGTERM. Each takes its own stop_event.
    #
    #   secret_rotation: rotates JWT signing keys + DB passwords on a
    #     cadence read from platform_settings. Multi-process safe via
    #     Postgres advisory locks per tenant.
    #   email_health:    re-checks custom-domain SES verification so we
    #     notice silently-dropped DKIM CNAMEs and flip status to 'failed'
    #     for the send-time fallback in src/email/sender.py.
    #   audit prune:     enforces usage_events retention windows; public
    #     page views are dropped after 30d, everything else after 365d.
    rotation_stop = asyncio.Event()
    rotation_task = asyncio.create_task(run_scheduler(rotation_stop))
    email_health_stop = asyncio.Event()
    email_health_task = asyncio.create_task(run_email_health_scheduler(email_health_stop))
    from src.tenants_poller import run_scheduler as run_tenants_poller
    tenants_poll_stop = asyncio.Event()
    tenants_poll_task = asyncio.create_task(run_tenants_poller(tenants_poll_stop))
    audit_prune_stop = asyncio.Event()
    audit_prune_task = asyncio.create_task(run_audit_prune_scheduler(audit_prune_stop))
    try:
        yield
    finally:
        rotation_stop.set()
        email_health_stop.set()
        tenants_poll_stop.set()
        audit_prune_stop.set()
        try:
            await asyncio.wait_for(rotation_task, timeout=5)
        except asyncio.TimeoutError:
            rotation_task.cancel()
        try:
            await asyncio.wait_for(email_health_task, timeout=5)
        except asyncio.TimeoutError:
            email_health_task.cancel()
        try:
            await asyncio.wait_for(tenants_poll_task, timeout=5)
        except asyncio.TimeoutError:
            tenants_poll_task.cancel()
        try:
            await asyncio.wait_for(audit_prune_task, timeout=5)
        except asyncio.TimeoutError:
            audit_prune_task.cancel()
        await close_pools()


from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from urllib.parse import urlparse


def _resolve_host(request: Request) -> str:
    """Resolve the request host the same way TenantMiddleware does, so the
    CORS layer agrees with tenant routing on which tenant is in play."""
    host = request.headers.get("host", "localhost").split(":")[0]
    if host == "127.0.0.1":
        host = "localhost"
    return host


def _allowed_origin_hosts_for_request(request: Request) -> set[str]:
    """Return the set of hostnames that share a tenant config with the
    requesting host. Per-tenant CORS: a tenant's response only ever
    references that tenant's own domains, never any other tenant's."""
    from src.db import _tenants_by_host
    config = _tenants_by_host.get(_resolve_host(request))
    if not config:
        return set()
    hostnames = config["hostname"]
    if isinstance(hostnames, str):
        hostnames = [hostnames]
    return {h.lower() for h in hostnames}


def _origin_host_allowed(origin: str, allowed_hosts: set[str]) -> bool:
    """Parse the Origin header and check it against the tenant's host set."""
    if not origin:
        return False
    try:
        parsed = urlparse(origin)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    return (parsed.hostname or "").lower() in allowed_hosts


class TenantMiddleware(BaseHTTPMiddleware):
    """Set the current tenant based on the incoming Host header.

    Also captures the request's scheme + host (with port) so background
    work like email-link generation can build URLs that actually resolve
    in the user's browser — the tenant hostname alone loses dev ports
    and ALB-terminated TLS makes scheme inference unreliable otherwise.
    """

    async def dispatch(self, request: Request, call_next):
        set_current_tenant(_resolve_host(request))
        # Prefer X-Forwarded-* when behind the ALB, fall back to direct
        # request attributes for local dev.
        fwd_proto = request.headers.get("x-forwarded-proto")
        fwd_host = request.headers.get("x-forwarded-host")
        scheme = fwd_proto or request.url.scheme or "http"
        host = fwd_host or request.headers.get("host") or ""
        if host:
            set_current_request_base_url(f"{scheme}://{host}")
        return await call_next(request)


class PerTenantCORSMiddleware(BaseHTTPMiddleware):
    """Per-tenant CORS + Origin-header CSRF defense.

    CORS: replaces a wildcard `Access-Control-Allow-Origin: *` with a
    per-request decision: the Origin is allowed only if its hostname is
    one of the hostnames mapped to the requesting tenant in tenants.json.
    Each response echoes back exactly the one Origin that asked, never a
    list, never `*` — so tenant A is never told about tenant B's domains,
    and credentialed CORS (cookies) works.

    CSRF: state-changing requests (POST/PUT/PATCH/DELETE) carrying an
    Origin header from a host that isn't one of this tenant's hosts are
    rejected outright. Without this, neither SameSite=Lax cookies nor the
    missing CORS headers would actually stop the side effect — only the
    JS read of the response. Requests with no Origin pass through
    (server-to-server, webhooks). A short allowlist exempts paths that
    legitimately receive cross-origin POSTs (SAML ACS form post from the
    IdP, webhook handlers that verify their own caller signatures).
    """

    ALLOW_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    # `x-user-id` is the legacy header AI-generated pages still send; the
    # server ignores it but the browser preflights on it. Drop it from this
    # list once all old pages have been rebuilt.
    ALLOW_HEADERS = "Authorization, Content-Type, x-group-annotations, x-user-id"
    MAX_AGE = "600"
    CSRF_EXEMPT_PATHS = ("/sso/acs", "/webhooks/", "/email/webhooks/", "/deploy")

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin", "")
        allowed_hosts = _allowed_origin_hosts_for_request(request) if origin else set()
        origin_ok = _origin_host_allowed(origin, allowed_hosts)

        # Preflight: short-circuit before any route logic runs.
        if request.method == "OPTIONS" and origin:
            if not origin_ok:
                return Response(status_code=403)
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Allow-Methods": self.ALLOW_METHODS,
                    "Access-Control-Allow-Headers": self.ALLOW_HEADERS,
                    "Access-Control-Max-Age": self.MAX_AGE,
                    "Vary": "Origin",
                },
            )

        if (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and origin
            and not origin_ok
            and not any(request.url.path.startswith(p) for p in self.CSRF_EXEMPT_PATHS)
        ):
            return Response(status_code=403, content="Cross-origin request blocked")

        response = await call_next(request)

        if origin and origin_ok:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            # Tell caches/CDNs the response varies by Origin so a response
            # for tenant A's domain is never served back to tenant B.
            response.headers["Vary"] = "Origin"

        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add standard security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["Permissions-Policy"] = "identity-credentials-get=(), publickey-credentials-get=()"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        # HSTS: tell browsers to upgrade all future visits to HTTPS for a year,
        # including subdomains. Emitted unconditionally — the spec requires
        # browsers to ignore HSTS over plain HTTP, so there's no harm in
        # always sending it, and it sidesteps any oddities in
        # X-Forwarded-Proto detection behind the ALB. Companion config: the
        # ALB's port-80 listener must 301 redirect to HTTPS, otherwise a
        # user's first HTTP visit never reaches HTTPS to see the header.
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response


app = FastAPI(title="Conjure", lifespan=lifespan)

# Rate limiting — see src/rate_limit.py. Per-route decorators only fire
# on requests that pass pydantic validation (the decorator wraps the
# handler, which FastAPI invokes after parsing the body). That's the
# right behavior for the actual threat model: a real attacker spamming
# valid requests gets rate-limited; a malformed-body flood is cheap to
# 422 and never touches Anthropic anyway.
from src.rate_limit import limiter
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# Self-heal handler for Postgres auth failures. When another box rotates
# a tenant's DB password, this box's cached pool still holds the old
# password. Existing pooled connections survive (PG doesn't kick them),
# but a new acquire raises InvalidPasswordError. Catch that here, evict
# the stale pool + SSM cache for this tenant, and return 503 with a
# Retry-After hint. The next request rebuilds the pool with the rotated
# password freshly fetched from SSM.
import asyncpg as _asyncpg_module
from starlette.responses import JSONResponse as _JSONResponse


@app.exception_handler(_asyncpg_module.InvalidPasswordError)
@app.exception_handler(_asyncpg_module.InvalidAuthorizationSpecificationError)
async def _pg_auth_failure_self_heal(request: Request, exc: Exception):
    import logging
    from src.db import invalidate_tenant_pool_for_hostname
    hostname = _resolve_host(request)
    try:
        await invalidate_tenant_pool_for_hostname(hostname)
        logging.warning(
            f"[pool-self-heal] evicted pool for '{hostname}' after auth failure "
            f"(likely DB password rotation on another box): {exc}"
        )
    except Exception as inner:
        logging.warning(f"[pool-self-heal] eviction failed for '{hostname}': {inner}")
    return _JSONResponse(
        status_code=503,
        content={"detail": "Credential rotation in progress; please retry."},
        headers={"Retry-After": "1"},
    )

app.add_middleware(TenantMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(PerTenantCORSMiddleware)
# GZipMiddleware was here for /static/* cold-load wins, but its streaming-gzip
# mode buffers ~32KB internally before emitting a deflate block — kills the
# /conjure/generate (and chat/suggest/ai-panel/debug-prompt) token streams
# because the browser sees zero bytes until ALB/CloudFront timeouts close the
# connection. CloudFront's per-behavior Compress=True covers prod compression
# for /static/* and other cacheable routes; localhost dev doesn't need it.

# Serve vendored frontend libraries (and any future static files) under
# /static/. Without this the iframe shells 404 on /static/vendor/react... etc.
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(conjure_router)
app.include_router(admin_router)
app.include_router(superadmin_router)
app.include_router(apps_admin_router)
app.include_router(data_router)
app.include_router(sso_router)
app.include_router(uploads_router)
app.include_router(email_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/deploy")
async def deploy_webhook(request: Request):
    """GitHub webhook endpoint — verifies signature and triggers deploy.

    The endpoint refuses to operate without DEPLOY_SECRET. The previous
    behavior — skip verification when the env var is unset — meant that
    any deployment without the secret was a publicly callable deploy
    button on the box."""
    import hashlib, hmac, os, subprocess
    secret = os.environ.get("DEPLOY_SECRET", "")
    if not secret:
        # Looks like "no such endpoint" externally; internally a clear log line.
        import logging as _logging
        _logging.error("/deploy called but DEPLOY_SECRET is unset — refusing")
        raise HTTPException(status_code=404, detail="Not Found")

    branch = os.environ.get("DEPLOY_BRANCH", "production")
    deploy_script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy_dev", "deploy.sh")

    body = await request.body()

    # Verify GitHub HMAC signature
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=403, detail="Invalid signature")

    import json as _json
    try:
        payload = _json.loads(body)
    except _json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    ref = payload.get("ref", "")
    if ref != f"refs/heads/{branch}":
        return {"status": "ignored", "ref": ref}

    # Run deploy in background so we can respond before the restart kills us
    subprocess.Popen(["bash", deploy_script])
    return {"status": "deploying"}


@app.post("/webhooks/{module}/{name}")
async def module_webhook(module: str, name: str, request: Request):
    """Webhook dispatcher — routes inbound webhooks to module scripts.

    A module must export a `WEBHOOKS` dict mapping name -> handler. Handlers
    are responsible for verifying their own provider signature (Stripe HMAC,
    GitHub HMAC, SES SNS signature, etc.) — the dispatcher does not
    authenticate the caller. The registry exists so an unrelated function in
    a module can't be reached just by naming it `webhook_*`.
    """
    # Reject anything that could traverse out of the scripts package.
    if not module.replace("_", "").isalnum():
        raise HTTPException(status_code=404, detail="Module not found")

    import importlib
    try:
        mod = importlib.import_module(f"src.scripts.{module}")
    except ModuleNotFoundError:
        raise HTTPException(status_code=404, detail=f"Module '{module}' not found")

    registry = getattr(mod, "WEBHOOKS", None)
    if not isinstance(registry, dict):
        raise HTTPException(status_code=404, detail=f"Module '{module}' exposes no webhooks")
    handler = registry.get(name)
    if not handler:
        raise HTTPException(status_code=404, detail=f"Webhook '{name}' not found in module '{module}'")

    import inspect
    body = await request.body()
    headers = dict(request.headers)

    if inspect.iscoroutinefunction(handler):
        result = await handler(body=body, headers=headers)
    else:
        from functools import partial
        import asyncio
        result = await asyncio.get_event_loop().run_in_executor(
            None, partial(handler, body=body, headers=headers))

    return result or {"status": "ok"}


@app.get("/branding")
async def public_branding():
    """Public endpoint — no auth required so login screen and shell can fetch branding."""
    from src.db import get_conjure_pool
    from fastapi.responses import JSONResponse
    from fastapi.encoders import jsonable_encoder
    import src.admin.queries as admin_q
    pool = await get_conjure_pool()
    row = await admin_q.get_branding(pool)
    return JSONResponse(
        content=jsonable_encoder(dict(row) if row else {}),
        headers={"Cache-Control": "public, max-age=60, s-maxage=300"},
    )


@app.get("/branding/logo")
async def branding_logo():
    """Serve the tenant logo image. No auth required."""
    from src.db import get_conjure_pool
    from fastapi.responses import Response
    import src.admin.queries as admin_q
    import base64 as b64
    pool = await get_conjure_pool()
    row = await admin_q.get_branding(pool)
    if not row or not row.get("logo_url"):
        raise HTTPException(status_code=404, detail="No logo configured")
    data_url = row["logo_url"]
    parts = data_url.split(",", 1)
    if len(parts) == 2 and parts[0].startswith("data:"):
        mime = parts[0].split(";")[0].replace("data:", "")
        raw = b64.b64decode(parts[1])
        return Response(content=raw, media_type=mime,
                        headers={"Cache-Control": "public, max-age=3600"})
    # External URL — redirect
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=data_url)


@app.get("/branding/icon")
async def branding_icon():
    """Serve the tenant favicon/icon image. No auth required."""
    from src.db import get_conjure_pool
    from fastapi.responses import Response
    import src.admin.queries as admin_q
    import base64 as b64
    pool = await get_conjure_pool()
    row = await admin_q.get_branding(pool)
    if not row or not row.get("icon_url"):
        raise HTTPException(status_code=404, detail="No icon configured")
    data_url = row["icon_url"]
    parts = data_url.split(",", 1)
    if len(parts) == 2 and parts[0].startswith("data:"):
        mime = parts[0].split(";")[0].replace("data:", "")
        raw = b64.b64decode(parts[1])
        return Response(content=raw, media_type=mime,
                        headers={"Cache-Control": "public, max-age=3600"})
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=data_url)


@app.get("/media/{media_id}")
async def public_media(media_id: str):
    """Serve media. S3-backed items are PROXIED (not redirected) so the
    runtime iframe's strict img-src CSP ('self' data: blob:) doesn't block
    the cross-origin S3 hop. Legacy base64 served inline."""
    from src.db import get_conjure_pool
    from fastapi.responses import Response, StreamingResponse
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT s3_key, data_url, mime_type FROM media WHERE id = $1 AND deleted_at IS NULL",
        media_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")

    if row["s3_key"]:
        from src import media_store
        obj = media_store.get_object(row["s3_key"])
        body = obj["Body"]
        headers = {"Cache-Control": "public, max-age=86400"}
        content_length = obj.get("ContentLength")
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        def iter_chunks():
            try:
                for chunk in body.iter_chunks(chunk_size=64 * 1024):
                    yield chunk
            finally:
                body.close()
        return StreamingResponse(
            iter_chunks(),
            media_type=obj.get("ContentType") or row["mime_type"] or "application/octet-stream",
            headers=headers,
        )

    # Legacy base64 fallback
    import base64 as b64
    data_url = row["data_url"] or ""
    parts = data_url.split(",", 1)
    if len(parts) == 2:
        raw = b64.b64decode(parts[1])
        return Response(content=raw, media_type=row["mime_type"],
                        headers={"Cache-Control": "public, max-age=86400"})
    return Response(content=b"", media_type=row["mime_type"])


@app.get("/")
async def root(request: Request):
    from fastapi.responses import RedirectResponse
    from src.db import get_conjure_pool
    pool = await get_conjure_pool()
    # Check if this domain has a website configured
    host = request.headers.get("host", "").split(":")[0]
    website = await pool.fetchrow("SELECT id FROM websites WHERE domain = $1", host)
    if website:
        return FileResponse(STATIC_DIR / "public.html")
    # Fallback: check for a home page (web_page with empty nav_path)
    home = await pool.fetchrow("SELECT id FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL)")
    if home:
        return FileResponse(STATIC_DIR / "public.html")
    return RedirectResponse("/internal")


@app.get("/admin")
async def admin():
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/set-password")
async def set_password_page():
    """Standalone page for consuming a reset/welcome token. Decoupled
    from the main app so it works while the user has no session."""
    return FileResponse(STATIC_DIR / "set-password.html")


def _serve_index() -> HTMLResponse:
    """Serve the SPA shell with the canonical grid spec injected as
    `window.CONJURE_GRID`, so the design canvas reads the SAME grid dimensions
    as the schema, the layout-intent compiler, and the live renderer — one
    source of truth (grid_spec), no drift (feedback_ai_grid_is_human_grid)."""
    html = (STATIC_DIR / "index.html").read_text()
    inject = "<script>window.CONJURE_GRID = " + json.dumps(grid_spec.as_dict()) + ";</script>"
    html = html.replace("<head>", "<head>\n" + inject, 1)
    return HTMLResponse(html)


@app.get("/internal")
async def internal_root():
    return _serve_index()


@app.get("/internal/{_path:path}")
async def internal(_path: str = ""):
    """Serve index.html for any /internal path — enables client-side routing."""
    return _serve_index()


@app.get("/{_path:path}")
async def public_catchall(_path: str = "", request: Request = None):
    """Catch-all: serve public.html for any non-reserved path. Must be last route."""
    return FileResponse(STATIC_DIR / "public.html")
