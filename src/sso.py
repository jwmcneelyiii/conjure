"""SAML SSO endpoints for Conjure.

Flow (per provider):
  1. GET  /sso/login?provider=<id>  → redirect user to that IdP
  2. POST /sso/acs/<id>             → receive SAML assertion, issue JWT, redirect
  3. GET  /sso/metadata/<id>        → SP metadata XML for that IdP's configuration
  4. GET  /sso/providers            → public list of enabled providers (id + name)
                                      for rendering "Log in with <name>" buttons

Multi-IdP: a tenant can define any number of named providers in the
`sso_providers` table (Admin → SSO). Each provider gets its OWN ACS URL —
a SAML response can't be trusted until it's validated against the right
IdP cert, so the URL itself must identify the provider, never the payload.

Legacy single-IdP paths (/sso/login with no provider, /sso/acs,
/sso/metadata) keep reading the original tenant_settings.saml_* columns so
an IdP configured before migration 043 needs no reconfiguration.

Provisioning policy is per provider: auto_provision controls whether an
assertion for an unknown identity creates a user at all (turn it OFF or set
a default role before pointing a large client directory at a tenant), and
default_role_id is granted on first provision. The legacy path keeps its
original behavior (auto-provision on, no roles).
"""

import asyncpg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.settings import OneLogin_Saml2_Settings
from pydantic import BaseModel
from src.auth import (
    consume_auth_code, create_auth_code, create_token, enrich_user_dict,
    set_auth_cookie,
)
from src.db import get_conjure_pool, get_tenant_settings

router = APIRouter(prefix="/sso", tags=["sso"])


def _base_url(request: Request) -> str:
    return f"{request.url.scheme}://{request.headers.get('host', 'localhost:8000')}"


def _build_saml_settings(request: Request, *, sp_entity_id: str | None,
                         idp_entity_id: str, idp_sso_url: str, idp_cert: str,
                         acs_path: str) -> dict:
    base_url = _base_url(request)
    return {
        # strict: True rejects SAML responses that fail signature, replay, or
        # destination checks. debug: False prevents the library from emitting
        # response internals on failure. Together these close the "accept any
        # SAML assertion" hole the previous defaults left open.
        "strict": True,
        "debug": False,
        "security": {
            "wantNameId": False,
            # Require the IdP to sign assertions. Without this, the SP would
            # accept an unsigned (forgeable) assertion as authentic. AWS IAM
            # Identity Center signs assertions by default; if your IdP doesn't,
            # SSO will fail until it's enabled there.
            "wantAssertionsSigned": True,
            "wantMessagesSigned": False,
            "wantAssertionsEncrypted": False,
            "wantNameIdEncrypted": False,
            "requestedAuthnContext": False,
        },
        "sp": {
            "entityId": sp_entity_id or "conjure",
            "assertionConsumerService": {
                "url": f"{base_url}{acs_path}",
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        },
        "idp": {
            "entityId": idp_entity_id,
            "singleSignOnService": {
                "url": idp_sso_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
            "x509cert": idp_cert,
        },
    }


async def _get_saml_settings(request: Request) -> dict:
    """Legacy single-IdP settings from tenant_settings.saml_* columns."""
    ts = await get_tenant_settings()
    if not ts.get("saml_idp_entity_id") or not ts.get("saml_idp_sso_url") or not ts.get("saml_idp_cert"):
        raise HTTPException(status_code=404, detail="SSO is not configured for this tenant")
    return _build_saml_settings(
        request,
        sp_entity_id=ts.get("saml_sp_entity_id"),
        idp_entity_id=ts["saml_idp_entity_id"],
        idp_sso_url=ts["saml_idp_sso_url"],
        idp_cert=ts["saml_idp_cert"],
        acs_path="/sso/acs",
    )


async def _load_provider(provider_id: str) -> dict:
    """Fetch an enabled, fully-configured provider row or raise 404. The
    404s are deliberately vague — this is an unauthenticated surface."""
    pool = await get_conjure_pool()
    try:
        row = await pool.fetchrow(
            "SELECT * FROM sso_providers WHERE id = $1", provider_id
        )
    except (asyncpg.exceptions.UndefinedTableError, asyncpg.exceptions.DataError):
        raise HTTPException(status_code=404, detail="Unknown SSO provider")
    if (not row or not row["enabled"] or not row["idp_entity_id"]
            or not row["idp_sso_url"] or not row["idp_cert"]):
        raise HTTPException(status_code=404, detail="Unknown SSO provider")
    return dict(row)


def _provider_saml_settings(request: Request, provider: dict) -> dict:
    return _build_saml_settings(
        request,
        sp_entity_id=provider.get("sp_entity_id"),
        idp_entity_id=provider["idp_entity_id"],
        idp_sso_url=provider["idp_sso_url"],
        idp_cert=provider["idp_cert"],
        acs_path=f"/sso/acs/{provider['id']}",
    )


async def _prepare_saml_request(request: Request) -> dict:
    """Convert FastAPI request to the format python3-saml expects."""
    form_data = {}
    if request.method == "POST":
        form_data = dict(await request.form())
    return {
        "https": "on" if request.url.scheme == "https" else "off",
        "http_host": request.headers.get("host", "localhost:8000"),
        "script_name": request.url.path,
        "get_data": dict(request.query_params),
        "post_data": form_data,
    }


@router.get("/providers")
async def list_providers(surface: str = "internal"):
    """Public: enabled, fully-configured providers as {id, name} for sign-in
    buttons ("Log in with <name>"). No secrets — names and ids only.
    `surface` filters by where the button is being rendered: 'internal' or
    'admin' apply the per-provider show_on_* flags; 'all' returns every
    enabled provider (used by the builder's SSO-component picker — portal
    front doors are authored, so no flag applies); anything else means
    internal. Falls back to a single generic entry when only the legacy
    tenant_settings config exists (pre-043 tenants keep their SSO button)."""
    flag = "show_on_admin" if surface == "admin" else "show_on_internal"
    if surface == "all":
        flag = "TRUE"  # no visibility filter; enabled+configured only
    pool = await get_conjure_pool()
    rows = []
    base_query = (
        "SELECT id, name FROM sso_providers "
        "WHERE enabled AND idp_entity_id IS NOT NULL "
        "AND idp_sso_url IS NOT NULL AND idp_cert IS NOT NULL "
    )
    try:
        rows = await pool.fetch(base_query + f"AND {flag} IS NOT FALSE ORDER BY name")
    except asyncpg.exceptions.UndefinedTableError:
        rows = []
    except asyncpg.exceptions.UndefinedColumnError:
        # 043 applied but not 044 — no visibility flags yet; show everywhere.
        rows = await pool.fetch(base_query + "ORDER BY name")
    if rows:
        return [{"id": str(r["id"]), "name": r["name"] or "SSO"} for r in rows]
    ts = await get_tenant_settings()
    if ts.get("saml_idp_entity_id") and ts.get("saml_idp_sso_url") and ts.get("saml_idp_cert"):
        # Legacy config: empty id → the un-parameterized /sso/login path.
        return [{"id": "", "name": "SSO"}]
    return []


def _safe_return_path(raw: str) -> str | None:
    """Accept only same-origin relative paths as a post-SSO return target —
    '/portal-page-1?next=…' yes; '//evil.com', 'https://…', 'admin' no."""
    if raw and raw.startswith("/") and not raw.startswith("//"):
        return raw
    return None


@router.get("/login")
async def sso_login(request: Request, admin: str = "", provider: str = "",
                    return_to: str = ""):
    """Redirect user to the IdP for authentication. `provider` selects a
    named IdP from sso_providers; empty = the legacy tenant_settings one.
    `return_to` (a same-origin relative path) sends the user back to a
    PUBLIC page after the round-trip — the portal SSO flow; without it the
    legacy admin/internal destinations apply."""
    req = await _prepare_saml_request(request)
    if provider:
        saml_settings = _provider_saml_settings(request, await _load_provider(provider))
    else:
        saml_settings = await _get_saml_settings(request)
    auth = OneLogin_Saml2_Auth(req, saml_settings)
    relay_state = _safe_return_path(return_to) or ("admin" if admin else "internal")
    redirect_url = auth.login(return_to=relay_state)
    return RedirectResponse(redirect_url)


async def _handle_acs(request: Request, saml_settings: dict,
                      *, auto_provision: bool, default_role_id) -> Response:
    """Shared ACS body: validate the assertion against the given provider's
    settings, resolve/provision the user per policy, redirect with a
    single-use auth code."""
    req = await _prepare_saml_request(request)
    auth = OneLogin_Saml2_Auth(req, saml_settings)
    auth.process_response()
    errors = auth.get_errors()

    if errors:
        error_reason = auth.get_last_error_reason()
        return Response(
            content=f"SAML authentication failed: {error_reason or errors}",
            status_code=401,
        )

    if not auth.is_authenticated():
        return Response(content="Authentication failed", status_code=401)

    # Extract user attributes from SAML assertion
    attrs = auth.get_attributes()
    name_id = auth.get_nameid()  # usually the email

    # Try to find user by email or username
    email = (
        attrs.get("email", [None])[0]
        or attrs.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress", [None])[0]
        or name_id
    )
    username = (
        attrs.get("username", [None])[0]
        or attrs.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name", [None])[0]
        or email.split("@")[0] if email else None
    )

    pool = await get_conjure_pool()

    # Look up by email first, then by username
    user = None
    if email:
        user = await pool.fetchrow("SELECT * FROM users WHERE email = $1", email)
    if not user and username:
        user = await pool.fetchrow("SELECT * FROM users WHERE username = $1", username)

    if not user:
        if not auto_provision:
            # Valid identity, but this provider doesn't create accounts.
            return Response(
                content="No account exists for this identity. Contact your administrator.",
                status_code=403,
            )
        # Auto-provision: create user from SSO attributes
        user = await pool.fetchrow(
            """
            INSERT INTO users (username, password, email)
            VALUES ($1, $2, $3)
            RETURNING *
            """,
            username,
            "__sso__",  # placeholder — SSO users don't use password login
            email,
        )
        if default_role_id:
            # Provision-time only: role changes after that belong to admins.
            await pool.execute(
                "INSERT INTO user_roles (user_id, role_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                user["id"], default_role_id,
            )

    # Single-use auth code in the URL (not the JWT). The JWT itself never
    # appears in a URL — so it can't leak via ALB access logs, Referer, or
    # browser history. The frontend exchanges the code for a JWT via a POST
    # to /sso/exchange immediately after landing.
    code = create_auth_code(str(user["id"]))

    relay_state = str((await request.form()).get("RelayState", "internal"))
    public_path = _safe_return_path(relay_state)
    if public_path:
        # Portal flow: back to the public page the visitor started from.
        # public.html exchanges the auth_code at boot (before the serve
        # gate runs) so the cookie exists by the time the page is fetched.
        sep = "&" if "?" in public_path else "?"
        return RedirectResponse(
            f"{_base_url(request)}{public_path}{sep}auth_code={code}",
            status_code=303,
        )
    target = "/admin" if relay_state == "admin" else "/internal"
    return RedirectResponse(
        f"{_base_url(request)}{target}?auth_code={code}",
        status_code=303,
    )


@router.post("/acs")
async def sso_acs(request: Request):
    """Legacy Assertion Consumer Service (tenant_settings config). Original
    behavior preserved: auto-provision on, no default role."""
    return await _handle_acs(
        request, await _get_saml_settings(request),
        auto_provision=True, default_role_id=None,
    )


@router.post("/acs/{provider_id}")
async def sso_acs_provider(provider_id: str, request: Request):
    """Per-provider Assertion Consumer Service — each IdP is configured with
    its own ACS URL, so the provider (and its cert) is identified by the
    path before anything in the payload is trusted."""
    provider = await _load_provider(provider_id)
    return await _handle_acs(
        request, _provider_saml_settings(request, provider),
        auto_provision=bool(provider.get("auto_provision", True)),
        default_role_id=provider.get("default_role_id"),
    )


class ExchangeRequest(BaseModel):
    auth_code: str


@router.post("/exchange")
async def sso_exchange(body: ExchangeRequest, request: Request, response: Response):
    """Trade a single-use auth code for the JWT it was minted for.

    Called by the frontend immediately after an SSO landing. The token is
    written to the HttpOnly session cookie; we also keep it in the JSON
    response so any leftover legacy client paths still find it. Returns
    the full user record so the frontend has roles/permissions ready to
    render.
    """
    user_id = consume_auth_code(body.auth_code)

    pool = await get_conjure_pool()
    user = await pool.fetchrow("SELECT * FROM users WHERE id = $1", user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    user_dict = await enrich_user_dict(user)
    token = await create_token(user_id)
    user_dict["token"] = token
    set_auth_cookie(response, request, token)
    from src import audit
    await audit.log_event(pool, "sso_login", user_id=user_id, request=request)
    return user_dict


def _metadata_response(saml_settings: dict) -> Response:
    settings = OneLogin_Saml2_Settings(saml_settings, sp_validation_only=True)
    metadata = settings.get_sp_metadata()
    errors = settings.validate_metadata(metadata)
    if errors:
        return Response(content=str(errors), status_code=500)
    return Response(content=metadata, media_type="application/xml")


@router.get("/metadata")
async def sso_metadata(request: Request):
    """Serve SP metadata XML for IdP configuration (legacy single-IdP)."""
    return _metadata_response(await _get_saml_settings(request))


@router.get("/metadata/{provider_id}")
async def sso_metadata_provider(provider_id: str, request: Request):
    """Serve SP metadata XML for one named provider (its own ACS URL)."""
    provider = await _load_provider(provider_id)
    return _metadata_response(_provider_saml_settings(request, provider))
