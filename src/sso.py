"""SAML SSO endpoints for Conjure.

Flow:
  1. GET  /sso/login       → redirect user to IdP
  2. POST /sso/acs         → receive SAML assertion, issue JWT, redirect to app
  3. GET  /sso/metadata     → SP metadata XML for IdP configuration

Env vars:
  SAML_IDP_ENTITY_ID      — IdP entity ID (from IdP metadata)
  SAML_IDP_SSO_URL         — IdP single sign-on URL
  SAML_IDP_CERT            — IdP x509 certificate (PEM, single line or multiline)
  SAML_SP_ENTITY_ID        — SP entity ID (default: "conjure")
  SAML_SP_BASE_URL         — Base URL of this app (e.g. "http://localhost:8000")
"""

import os
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.settings import OneLogin_Saml2_Settings
from src.auth import create_token
from src.db import get_conjure_pool

router = APIRouter(prefix="/sso", tags=["sso"])


def _get_saml_settings() -> dict:
    base_url = os.getenv("SAML_SP_BASE_URL", "http://localhost:8000")
    sp_entity_id = os.getenv("SAML_SP_ENTITY_ID", "conjure")
    return {
        "strict": False,
        "debug": True,
        "security": {
            "wantNameId": False,
            "wantAssertionsSigned": False,
            "wantMessagesSigned": False,
            "wantAssertionsEncrypted": False,
            "wantNameIdEncrypted": False,
            "requestedAuthnContext": False,
        },
        "sp": {
            "entityId": sp_entity_id,
            "assertionConsumerService": {
                "url": f"{base_url}/sso/acs",
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        },
        "idp": {
            "entityId": os.getenv("SAML_IDP_ENTITY_ID", ""),
            "singleSignOnService": {
                "url": os.getenv("SAML_IDP_SSO_URL", ""),
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
            "x509cert": os.getenv("SAML_IDP_CERT", ""),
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
    auth = OneLogin_Saml2_Auth(req, _get_saml_settings())
    # Pass relay_state so ACS knows where to redirect after auth
    relay_state = "admin" if admin else "internal"
    redirect_url = auth.login(return_to=relay_state)
    return RedirectResponse(redirect_url)


@router.post("/acs")
async def sso_acs(request: Request):
    """Assertion Consumer Service — receives SAML response from IdP."""
    req = await _prepare_saml_request(request)
    auth = OneLogin_Saml2_Auth(req, _get_saml_settings())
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

    token = create_token(str(user["id"]))

    # Redirect to the appropriate app with the token
    base_url = os.getenv("SAML_SP_BASE_URL", "http://localhost:8000")
    relay_state = (await request.form()).get("RelayState", "internal")
    target = "/admin" if relay_state == "admin" else "/internal"
    return RedirectResponse(
        f"{base_url}{target}?sso_token={token}",
        status_code=303,
    )


@router.get("/metadata")
async def sso_metadata():
    """Serve SP metadata XML for IdP configuration."""
    settings = OneLogin_Saml2_Settings(_get_saml_settings(), sp_validation_only=True)
    metadata = settings.get_sp_metadata()
    errors = settings.validate_metadata(metadata)
    if errors:
        return Response(content=str(errors), status_code=500)
    return Response(content=metadata, media_type="application/xml")
