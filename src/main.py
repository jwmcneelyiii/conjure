from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager
from pathlib import Path
from src.db import close_pools
from src.conjure.router import router as conjure_router
from src.admin.router import router as admin_router
from src.data.router import router as data_router
from src.sso import router as sso_router

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await close_pools()


from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class PermissionsPolicyMiddleware(BaseHTTPMiddleware):
    """Disable FedCM so browsers don't show an 'access other apps' prompt on login."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["Permissions-Policy"] = "identity-credentials-get=(), publickey-credentials-get=()"
        return response


app = FastAPI(title="Conjure", lifespan=lifespan)

app.add_middleware(PermissionsPolicyMiddleware)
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


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/branding")
async def public_branding():
    """Public endpoint — no auth required so login screen and shell can fetch branding."""
    from src.db import get_conjure_pool
    import src.admin.queries as admin_q
    pool = await get_conjure_pool()
    row = await admin_q.get_branding(pool)
    return dict(row) if row else {}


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
    # Fallback: check for a home page
    home = await pool.fetchrow("SELECT id FROM pages WHERE is_home = true")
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
