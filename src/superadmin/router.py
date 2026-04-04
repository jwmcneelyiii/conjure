"""
Super-Admin panel — tenant management, provisioning, migrations, demo reset.

Server-rendered HTML, separate auth via SUPER_ADMIN_PASSWORD env var.
Completely isolated from the main Conjure app and its branding.
"""

import os
import json
from pathlib import Path
from fastapi import APIRouter, Request, HTTPException, Form
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from src.db import get_tenants, get_pool_for_tenant, reload_tenants, set_current_tenant
from src.migrations import get_current_version, apply_migrations

router = APIRouter(prefix="/super-admin", tags=["super-admin"])

TENANTS_PATH = Path(__file__).resolve().parent.parent.parent / "tenants.json"
COOKIE_NAME = "sa_session"
SECRET = os.getenv("SUPER_ADMIN_PASSWORD", "")


def _check_auth(request: Request):
    if not SECRET:
        raise HTTPException(status_code=500, detail="SUPER_ADMIN_PASSWORD not set")
    if request.cookies.get(COOKIE_NAME) != SECRET:
        raise HTTPException(status_code=302, headers={"Location": "/super-admin/login"})


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!DOCTYPE html>
<html><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} — Conjure Super Admin</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family:system-ui,sans-serif; background:#0f172a; color:#e2e8f0; padding:24px; }}
  h1 {{ color:#f1f5f9; margin-bottom:16px; font-size:24px; }}
  h2 {{ color:#94a3b8; margin:24px 0 12px; font-size:18px; }}
  a {{ color:#60a5fa; text-decoration:none; }}
  a:hover {{ text-decoration:underline; }}
  table {{ border-collapse:collapse; width:100%; margin:12px 0; }}
  th,td {{ text-align:left; padding:8px 12px; border:1px solid #334155; }}
  th {{ background:#1e293b; color:#94a3b8; font-size:13px; text-transform:uppercase; }}
  td {{ font-size:14px; }}
  .btn {{ display:inline-block; padding:6px 16px; border-radius:6px; border:none;
          font-size:13px; cursor:pointer; text-decoration:none; color:#fff; }}
  .btn-blue {{ background:#2563eb; }}
  .btn-blue:hover {{ background:#1d4ed8; }}
  .btn-red {{ background:#dc2626; }}
  .btn-red:hover {{ background:#b91c1c; }}
  .btn-green {{ background:#16a34a; }}
  .btn-green:hover {{ background:#15803d; }}
  .card {{ background:#1e293b; border:1px solid #334155; border-radius:8px; padding:16px; margin:12px 0; }}
  input,select {{ padding:6px 10px; border-radius:4px; border:1px solid #475569;
                  background:#0f172a; color:#e2e8f0; font-size:14px; }}
  label {{ display:block; margin:8px 0 4px; font-size:13px; color:#94a3b8; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:600; }}
  .badge-green {{ background:#16a34a33; color:#4ade80; }}
  .badge-yellow {{ background:#ca8a0433; color:#facc15; }}
  .badge-red {{ background:#dc262633; color:#f87171; }}
  nav {{ margin-bottom:24px; display:flex; gap:16px; align-items:center; }}
  nav a {{ font-size:14px; }}
  .flash {{ background:#16a34a33; border:1px solid #16a34a; padding:8px 16px; border-radius:6px;
            margin-bottom:16px; font-size:14px; color:#4ade80; }}
</style>
</head><body>
<nav>
  <strong style="color:#f1f5f9;font-size:18px;">Conjure Super Admin</strong>
  <a href="/super-admin/dashboard">Dashboard</a>
  <a href="/super-admin/provision">Provision</a>
  <a href="/super-admin/logout" style="margin-left:auto;color:#94a3b8;font-size:13px;">Logout</a>
</nav>
{body}
</body></html>""")


@router.get("")
async def super_admin_root(request: Request):
    if request.cookies.get(COOKIE_NAME) == SECRET and SECRET:
        return RedirectResponse("/super-admin/dashboard", status_code=302)
    return RedirectResponse("/super-admin/login", status_code=302)


# ── Auth ────────────────────────────────────────────────────

@router.get("/login")
async def login_page():
    return HTMLResponse("""<!DOCTYPE html>
<html><head>
<meta charset="UTF-8"><title>Super Admin Login</title>
<style>
  body { font-family:system-ui; background:#0f172a; color:#e2e8f0;
         display:flex; align-items:center; justify-content:center; height:100vh; }
  form { background:#1e293b; padding:32px; border-radius:8px; border:1px solid #334155; }
  input { display:block; margin:12px 0; padding:8px 12px; width:260px;
          border:1px solid #475569; border-radius:4px; background:#0f172a; color:#e2e8f0; }
  button { padding:8px 24px; background:#2563eb; color:#fff; border:none;
           border-radius:4px; cursor:pointer; font-size:14px; }
  button:hover { background:#1d4ed8; }
  h2 { margin-bottom:8px; }
</style>
</head><body>
<form method="POST" action="/super-admin/login">
  <h2>Super Admin</h2>
  <input type="password" name="password" placeholder="Password" autofocus>
  <button type="submit">Sign In</button>
</form>
</body></html>""")


@router.post("/login")
async def login_submit(password: str = Form(...)):
    if not SECRET or password != SECRET:
        return RedirectResponse("/super-admin/login", status_code=302)
    resp = RedirectResponse("/super-admin/dashboard", status_code=302)
    resp.set_cookie(COOKIE_NAME, SECRET, httponly=True, samesite="lax", max_age=86400)
    return resp


@router.get("/logout")
async def logout():
    resp = RedirectResponse("/super-admin/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME)
    return resp


# ── Dashboard ───────────────────────────────────────────────

@router.get("/dashboard")
async def dashboard(request: Request):
    _check_auth(request)
    tenants = get_tenants() or {}

    rows = ""
    for hostname, cfg in tenants.items():
        display = cfg.get("display_name", hostname)
        is_demo = cfg.get("is_demo", False)
        # Extract database name from URL
        from urllib.parse import urlparse
        db_name = urlparse(cfg.get("database_url", "")).path.lstrip("/") or "?"
        try:
            pool = await get_pool_for_tenant(hostname)
            version = await get_current_version(pool)
            user_count = await pool.fetchval("SELECT count(*) FROM users") or 0
            status = '<span class="badge badge-green">OK</span>'
        except Exception as e:
            version = "?"
            user_count = "?"
            status = f'<span class="badge badge-red">Error</span>'

        demo_badge = ' <span class="badge badge-yellow">DEMO</span>' if is_demo else ""
        reset_btn = f"""<form method="POST" action="/super-admin/reset-demo/{hostname}" style="display:inline">
            <button class="btn btn-red" onclick="return confirm('Reset {display} to golden state?')">Reset</button>
        </form>""" if is_demo else ""
        migrate_btn = f"""<form method="POST" action="/super-admin/migrate/{hostname}" style="display:inline">
            <button class="btn btn-blue">Update</button>
        </form>"""

        rows += f"""<tr>
            <td><a href="/super-admin/edit/{hostname}">{display}</a>{demo_badge}</td>
            <td style="font-family:monospace;font-size:12px">{hostname}</td>
            <td style="font-family:monospace;font-size:12px">{db_name}</td>
            <td>{status}</td>
            <td>{version}</td>
            <td>{user_count}</td>
            <td>{migrate_btn} {reset_btn}</td>
        </tr>"""

    if not rows:
        rows = '<tr><td colspan="7" style="text-align:center;color:#64748b">No tenants configured. <a href="/super-admin/provision">Provision one.</a></td></tr>'

    return _page("Dashboard", f"""
<h1>Tenant Dashboard</h1>
<table>
  <tr><th>Tenant</th><th>Hostname</th><th>Database</th><th>Status</th><th>Schema Ver</th><th>Users</th><th>Actions</th></tr>
  {rows}
</table>
""")


# ── Update ─────────────────────────────────────────────────

@router.post("/migrate/{hostname}")
async def migrate_tenant(hostname: str, request: Request):
    _check_auth(request)
    tenants = get_tenants() or {}
    if hostname not in tenants:
        raise HTTPException(status_code=404, detail="Tenant not found")

    set_current_tenant(hostname)
    pool = await get_pool_for_tenant(hostname)
    applied = await apply_migrations(pool)

    msg = f"Applied {len(applied)} migration(s)" if applied else "Already up to date"
    return _page("Update", f"""
<h1>Migration — {tenants[hostname].get('display_name', hostname)}</h1>
<div class="flash">{msg}</div>
{'<ul>' + ''.join(f'<li>{m}</li>' for m in applied) + '</ul>' if applied else ''}
<br><a href="/super-admin/dashboard" class="btn btn-blue">Back to Dashboard</a>
""")


# ── Edit Tenant ─────────────────────────────────────────────

@router.get("/edit/{hostname}")
async def edit_form(hostname: str, request: Request):
    _check_auth(request)
    tenants = get_tenants() or {}
    if hostname not in tenants:
        raise HTTPException(status_code=404, detail="Tenant not found")

    cfg = tenants[hostname]
    display = cfg.get("display_name", "")
    db_url = cfg.get("database_url", "")
    is_demo = cfg.get("is_demo", False)

    return _page(f"Edit — {display}", f"""
<h1>Edit Tenant: {display}</h1>
<div class="card">
  <form method="POST" action="/super-admin/edit/{hostname}">
    <label>Hostname</label>
    <input type="text" name="new_hostname" value="{hostname}" style="width:400px">

    <label>Display Name</label>
    <input type="text" name="display_name" value="{display}" style="width:400px">

    <label>Database URL</label>
    <input type="text" name="database_url" value="{db_url}" style="width:400px">

    <label style="margin-top:12px">
      <input type="checkbox" name="is_demo" value="true" {"checked" if is_demo else ""}> Demo tenant (can be reset)
    </label>

    <br><br>
    <button type="submit" class="btn btn-green">Save Changes</button>
    <a href="/super-admin/dashboard" class="btn btn-blue" style="margin-left:8px">Cancel</a>
  </form>
</div>
<div class="card" style="margin-top:24px;border-color:#dc2626">
  <h2 style="color:#f87171;margin:0 0 8px">Danger Zone</h2>
  <form method="POST" action="/super-admin/delete/{hostname}" style="display:inline">
    <button class="btn btn-red" onclick="return confirm('Remove tenant {display} from the registry? This does NOT delete the database.')">
      Remove Tenant
    </button>
  </form>
  <p style="margin-top:8px;font-size:12px;color:#64748b">Removes from tenants.json only. The database is not affected.</p>
</div>
""")


@router.post("/edit/{hostname}")
async def edit_submit(
    hostname: str,
    request: Request,
    new_hostname: str = Form(...),
    display_name: str = Form(...),
    database_url: str = Form(...),
    is_demo: str = Form(""),
):
    _check_auth(request)
    tenants = get_tenants() or {}
    if hostname not in tenants:
        raise HTTPException(status_code=404, detail="Tenant not found")

    cfg = {
        "database_url": database_url,
        "display_name": display_name,
        "is_demo": is_demo == "true",
    }

    # If hostname changed, remove old key
    if new_hostname != hostname:
        if new_hostname in tenants:
            raise HTTPException(status_code=409, detail=f"Hostname '{new_hostname}' already exists")
        del tenants[hostname]

    tenants[new_hostname] = cfg

    with open(TENANTS_PATH, "w") as f:
        json.dump(tenants, f, indent=2)
    reload_tenants()

    return RedirectResponse("/super-admin/dashboard", status_code=302)


@router.post("/delete/{hostname}")
async def delete_tenant(hostname: str, request: Request):
    _check_auth(request)
    tenants = get_tenants() or {}
    if hostname not in tenants:
        raise HTTPException(status_code=404, detail="Tenant not found")

    del tenants[hostname]
    with open(TENANTS_PATH, "w") as f:
        json.dump(tenants, f, indent=2)
    reload_tenants()

    return RedirectResponse("/super-admin/dashboard", status_code=302)


# ── Demo Reset ──────────────────────────────────────────────

@router.post("/reset-demo/{hostname}")
async def reset_demo(hostname: str, request: Request):
    _check_auth(request)
    tenants = get_tenants() or {}
    if hostname not in tenants or not tenants[hostname].get("is_demo"):
        raise HTTPException(status_code=400, detail="Not a demo tenant")

    set_current_tenant(hostname)
    pool = await get_pool_for_tenant(hostname)

    # Truncate all user-generated data, preserving system roles and schema
    await pool.execute("""
        TRUNCATE page_errors, annotations, page_versions, pages,
                 user_roles, users, media, websites, branding
        CASCADE
    """)

    # Re-seed system roles
    await pool.execute("""
        INSERT INTO roles (name, description, is_system)
        SELECT name, description, is_system FROM (VALUES
            ('Administrator', 'Full system access', true),
            ('Public', 'Unauthenticated public visitors', true),
            ('All Users', 'All authenticated internal users', true)
        ) AS v(name, description, is_system)
        WHERE NOT EXISTS (SELECT 1 FROM roles WHERE roles.name = v.name)
    """)

    return _page("Demo Reset", f"""
<h1>Demo Reset Complete</h1>
<div class="flash">Tenant "{tenants[hostname].get('display_name', hostname)}" has been reset to a clean state.</div>
<p style="margin:12px 0;color:#94a3b8">System roles preserved. All pages, users, media, and branding cleared.</p>
<br><a href="/super-admin/dashboard" class="btn btn-blue">Back to Dashboard</a>
""")


# ── Provision ───────────────────────────────────────────────

@router.get("/provision")
async def provision_form(request: Request):
    _check_auth(request)
    return _page("Provision New Tenant", """
<h1>Provision New Tenant</h1>
<div class="card">
  <form method="POST" action="/super-admin/provision">
    <label>Hostname (e.g. acme.envisiondata.com)</label>
    <input type="text" name="hostname" required style="width:400px">

    <label>Display Name</label>
    <input type="text" name="display_name" required style="width:400px">

    <label>Database URL</label>
    <input type="text" name="database_url" required style="width:400px"
           placeholder="postgresql://user:pass@host:5432/dbname">

    <label style="margin-top:12px">
      <input type="checkbox" name="is_demo" value="true"> Demo tenant (can be reset)
    </label>

    <label style="margin-top:16px;font-weight:600">Modules</label>
    <label><input type="checkbox" name="modules" value="callcenter"> Call Center / Inquiry Management</label>
    <label><input type="checkbox" name="modules" value="crm"> CRM</label>
    <label><input type="checkbox" name="modules" value="pm"> Project Management</label>

    <br><br>
    <button type="submit" class="btn btn-green">Provision Tenant</button>
  </form>
</div>
<p style="margin-top:12px;color:#64748b;font-size:13px">
  The database must already exist. This runs bootstrap.sql + selected modules against it
  and registers the tenant in tenants.json.
</p>
""")


@router.post("/provision")
async def provision_submit(
    request: Request,
    hostname: str = Form(...),
    display_name: str = Form(...),
    database_url: str = Form(...),
    is_demo: str = Form(""),
    modules: list[str] = Form([]),
):
    _check_auth(request)
    tenants = get_tenants() or {}

    if hostname in tenants:
        raise HTTPException(status_code=409, detail=f"Tenant '{hostname}' already exists")

    # Run bootstrap.sql
    bootstrap_sql = (TENANTS_PATH.parent / "sql" / "bootstrap.sql").read_text()
    pool = await get_pool_for_tenant(hostname)

    # The pool needs a database_url — temporarily register tenant so get_pool_for_tenant works
    tenants[hostname] = {
        "database_url": database_url,
        "display_name": display_name,
        "is_demo": is_demo == "true",
    }
    # Write tenants.json immediately so db.py can find the URL
    with open(TENANTS_PATH, "w") as f:
        json.dump(tenants, f, indent=2)
    reload_tenants()

    pool = await get_pool_for_tenant(hostname)

    try:
        await pool.execute(bootstrap_sql)
    except Exception as e:
        # If bootstrap fails (e.g. tables already exist), that's OK for idempotent runs
        print(f"[provision] Bootstrap note: {e}")

    # Apply selected modules
    modules_dir = TENANTS_PATH.parent / "sql" / "modules"
    for mod in modules:
        mod_file = modules_dir / f"module_{mod}.sql"
        if mod_file.exists():
            try:
                await pool.execute(mod_file.read_text())
            except Exception as e:
                print(f"[provision] Module {mod} note: {e}")

    # Run migrations
    set_current_tenant(hostname)
    applied = await apply_migrations(pool)

    # Ensure uploads system
    from src.main import ensure_uploads_system
    set_current_tenant(hostname)
    await ensure_uploads_system(database_url)

    return _page("Provisioned", f"""
<h1>Tenant Provisioned</h1>
<div class="flash">"{display_name}" ({hostname}) is ready.</div>
<div class="card">
  <p><strong>Hostname:</strong> {hostname}</p>
  <p><strong>Modules:</strong> {', '.join(modules) if modules else 'None'}</p>
  <p><strong>Demo:</strong> {'Yes' if is_demo == 'true' else 'No'}</p>
  <p><strong>Migrations applied:</strong> {len(applied)}</p>
</div>
<br><a href="/super-admin/dashboard" class="btn btn-blue">Go to Dashboard</a>
""")
