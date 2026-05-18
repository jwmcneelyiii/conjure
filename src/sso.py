"""SAML SSO endpoints for Conjure.

Flow:
  1. GET  /sso/login       → redirect user to IdP
  2. POST /sso/acs         → receive SAML assertion, issue JWT, redirect to app
  3. GET  /sso/metadata    → SP metadata XML for IdP configuration

Per-tenant configuration lives in the tenant_settings table:
  saml_sp_entity_id    — SP entity ID (unique per tenant)
  saml_idp_entity_id   — IdP entity ID
  saml_idp_sso_url     — IdP single sign-on URL
  saml_idp_cert_ssm    — SSM path to IdP x509 cert (PEM)

The SP base URL is derived from the incoming request's scheme + host header,
so a single process can serve any number of tenant hostnames.
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.settings import OneLogin_Saml2_Settings
from pydantic import BaseModel
from src.auth import (
    consume_auth_code, create_auth_code, create_token, set_auth_cookie,
)
from src.db import get_conjure_pool, get_tenant_settings

router = APIRouter(prefix="/sso", tags=["sso"])


def _base_url(request: Request) -> str:
    return f"{request.url.scheme}://{request.headers.get('host', 'localhost:8000')}"


async def _get_saml_settings(request: Request) -> dict:
    ts = await get_tenant_settings()
    if not ts.get("saml_idp_entity_id") or not ts.get("saml_idp_sso_url") or not ts.get("saml_idp_cert"):
        raise HTTPException(status_code=404, detail="SSO is not configured for this tenant")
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
            "entityId": ts.get("saml_sp_entity_id") or "conjure",
            "assertionConsumerService": {
                "url": f"{base_url}/sso/acs",
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        },
        "idp": {
            "entityId": ts["saml_idp_entity_id"],
            "singleSignOnService": {
                "url": ts["saml_idp_sso_url"],
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
            "x509cert": ts["saml_idp_cert"],
        },
    }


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


@router.get("/login")
async def sso_login(request: Request, admin: str = ""):
    """Redirect user to the IdP for authentication."""
    req = await _prepare_saml_request(request)
    auth = OneLogin_Saml2_Auth(req, await _get_saml_settings(request))
    relay_state = "admin" if admin else "internal"
    redirect_url = auth.login(return_to=relay_state)
    return RedirectResponse(redirect_url)


@router.post("/acs")
async def sso_acs(request: Request):
    """Assertion Consumer Service — receives SAML response from IdP."""
    req = await _prepare_saml_request(request)
    auth = OneLogin_Saml2_Auth(req, await _get_saml_settings(request))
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

    # Single-use auth code in the URL (not the JWT). The JWT itself never
    # appears in a URL — so it can't leak via ALB access logs, Referer, or
    # browser history. The frontend exchanges the code for a JWT via a POST
    # to /sso/exchange immediately after landing.
    code = create_auth_code(str(user["id"]))

    relay_state = (await request.form()).get("RelayState", "internal")
    target = "/admin" if relay_state == "admin" else "/internal"
    return RedirectResponse(
        f"{_base_url(request)}{target}?auth_code={code}",
        status_code=303,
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

    from src.data.permissions import get_user_roles
    roles = await get_user_roles(user_id)
    user_dict = dict(user)
    user_dict["roles"] = roles
    user_dict["can_build"] = any(r.get("can_build", False) for r in roles)
    user_dict["role_ids"] = [r.get("id") for r in roles if r.get("id")]
    user_dict["is_superadmin"] = bool(user.get("is_superadmin"))
    token = await create_token(user_id)
    user_dict["token"] = token
    set_auth_cookie(response, request, token)
    return user_dict


@router.get("/metadata")
async def sso_metadata(request: Request):
    """Serve SP metadata XML for IdP configuration."""
    settings = OneLogin_Saml2_Settings(await _get_saml_settings(request), sp_validation_only=True)
    metadata = settings.get_sp_metadata()
    errors = settings.validate_metadata(metadata)
    if errors:
        return Response(content=str(errors), status_code=500)
    return Response(content=metadata, media_type="application/xml")
