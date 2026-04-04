from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager
from pathlib import Path
from src.db import close_pools, get_tenants, get_pool_for_tenant, set_current_tenant
from src.conjure.router import router as conjure_router
from src.admin.router import router as admin_router
from src.data.router import router as data_router
from src.sso import router as sso_router
from src.uploads.router import router as uploads_router
from src.superadmin.router import router as superadmin_router

STATIC_DIR = Path(__file__).parent / "static"


async def ensure_uploads_system(db_url: str = None):
    """Ensure the uploads schema and hidden system connection exist.

    Uses the provided db_url for the connection config, or falls back to DATABASE_URL.
    """
    from src.db import get_conjure_pool
    import json, os
    from urllib.parse import urlparse, unquote

    pool = await get_conjure_pool()
    await pool.execute("CREATE SCHEMA IF NOT EXISTS uploads")

    existing = await pool.fetchrow("SELECT id FROM connections WHERE is_system = true AND name = 'Uploads'")
    if not existing:
        url = db_url or os.getenv("DATABASE_URL", "")
        parsed = urlparse(url)
        config = {
            "host": parsed.hostname or "localhost",
            "port": str(parsed.port or 5432),
            "database": parsed.path.lstrip("/") if parsed.path else "",
            "username": unquote(parsed.username or ""),
            "password": unquote(parsed.password or ""),
        }
        await pool.execute(
            """INSERT INTO connections (name, conn_type, config, is_system)
               VALUES ('Uploads', 'postgres', $1::jsonb, true)""",
            json.dumps(config)
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    from src.migrations import apply_migrations

    tenants = get_tenants()
    if tenants:
        for hostname, cfg in tenants.items():
            set_current_tenant(hostname)
            pool = await get_pool_for_tenant(hostname)
            applied = await apply_migrations(pool)
            if applied:
                print(f"[{hostname}] Applied migrations: {', '.join(applied)}")
            await ensure_uploads_system(cfg["database_url"])
    else:
        from src.db import get_conjure_pool
        pool = await get_conjure_pool()
        applied = await apply_migrations(pool)
        if applied:
            print(f"Applied migrations: {', '.join(applied)}")
        await ensure_uploads_system()
    yield
    await close_pools()


from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response as StarletteResponse


class TenantMiddleware(BaseHTTPMiddleware):
    """Route requests to the correct tenant database based on Host header."""

    async def dispatch(self, request: Request, call_next):
        # Super-admin panel is tenant-independent
        if request.url.path.startswith("/super-admin"):
            return await call_next(request)

        tenants = get_tenants()
        if tenants:
            host = request.headers.get("host", "").split(":")[0]
            # Try exact match, then with port
            host_with_port = request.headers.get("host", "")
            tenant_key = None
            if host in tenants:
                tenant_key = host
            elif host_with_port in tenants:
                tenant_key = host_with_port
            else:
                # Allow localhost variants to match
                for key in tenants:
                    if key.startswith("localhost") and host in ("localhost", "127.0.0.1"):
                        tenant_key = key
                        break

            if tenant_key is None:
                return StarletteResponse("Unknown tenant", status_code=404)

            set_current_tenant(tenant_key)
        return await call_next(request)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add standard security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["Permissions-Policy"] = "identity-credentials-get=(), publickey-credentials-get=()"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        return response


app = FastAPI(title="Conjure", lifespan=lifespan)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(TenantMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(conjure_router)
app.include_router(admin_router)
app.include_router(data_router)
app.include_router(sso_router)
app.include_router(uploads_router)
app.include_router(superadmin_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/deploy")
async def deploy_webhook(request: Request):
    """GitHub webhook endpoint — verifies signature and triggers deploy."""
    import hashlib, hmac, os, subprocess
    secret = os.environ.get("DEPLOY_SECRET", "")
    branch = os.environ.get("DEPLOY_BRANCH", "production")
    deploy_script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy_dev", "deploy.sh")

    body = await request.body()

    # Verify GitHub HMAC signature
    if secret:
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


@app.get("/branding")
async def public_branding():
    """Public endpoint — no auth required so login screen and shell can fetch branding."""
    from src.db import get_conjure_pool
    import src.admin.queries as admin_q
    pool = await get_conjure_pool()
    row = await admin_q.get_branding(pool)
    return dict(row) if row else {}


@app.get("/media/{media_id}")
async def public_media(media_id: str):
    """Serve media as a redirect to the data URL. No auth required."""
    from src.db import get_conjure_pool
    from fastapi.responses import Response
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT data_url, mime_type FROM media WHERE id = $1", media_id)
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")
    # Decode the base64 data URL and serve as binary
    import base64 as b64
    parts = row["data_url"].split(",", 1)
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


@app.get("/internal")
async def internal_root():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/internal/{_path:path}")
async def internal(_path: str = ""):
    """Serve index.html for any /internal path — enables client-side routing."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/{_path:path}")
async def public_catchall(_path: str = "", request: Request = None):
    """Catch-all: serve public.html for any non-reserved path. Must be last route."""
    return FileResponse(STATIC_DIR / "public.html")
