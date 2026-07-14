#!/usr/bin/env python3
"""Audit mutation routes (POST/PUT/PATCH/DELETE) across the codebase and
report which ones have an auth dependency.

Catches the failure mode that caused the P0-A security finding: a new
mutation route landing without `Depends(require_user)`, identity read
from request body or path instead.

Run before merging anything that touches routes:

    python scripts/check-auth-coverage.py

Exit code 0 = clean. Non-zero = there's an unprotected mutation route
that isn't on the explicit allowlist.

See CLAUDE.md for the full rule and the allowlist.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ROUTER_FILES = [
    "src/conjure/router.py",
    "src/data/router.py",
    "src/admin/router.py",
    "src/admin/superadmin.py",
    "src/uploads/router.py",
    "src/email/router.py",
    "src/sso.py",
    "src/main.py",
]

# Auth dependencies the audit recognizes as "protected."
AUTH_DEPS = {
    "require_user",
    "require_admin",
    "require_superadmin",
    "require_user_or_public",
    "require_builder",  # authenticated + can_build; builder-authoring routes
}

# Routes that are intentionally callable without auth. Keep in sync with
# CLAUDE.md. New entries should be justified in the PR description.
PUBLIC_ALLOWLIST = {
    ("POST", "/conjure/login"),
    ("POST", "/sso/exchange"),
    ("GET",  "/sso/login"),
    ("POST", "/sso/acs"),
    ("POST", "/sso/acs/{provider_id}"),  # per-IdP ACS; assertion validated against that provider's cert
    ("GET",  "/sso/metadata"),
    ("GET",  "/sso/metadata/{provider_id}"),
    ("GET",  "/sso/providers"),          # public catalog: enabled provider names for sign-in buttons
    ("POST", "/email/webhooks/ses"),       # gated by SES_CONFIGURATION_SET + URL allowlist
    ("POST", "/webhooks/{module}/{name}"), # each handler verifies its own provider signature
    ("POST", "/deploy"),                   # GitHub HMAC + DEPLOY_SECRET
    ("GET",  "/health"),
    # Password-reset flow — exists precisely to serve users who can't log in.
    # Each endpoint has its own auth substitute:
    ("POST", "/conjure/forgot-password"),         # rate-limited; identical response for found/not-found (no enumeration)
    ("POST", "/conjure/password-reset/verify"),   # read-only; reveals only token validity
    ("POST", "/conjure/password-reset/consume"),  # single-use reset token IS the credential
    # Logout just clears the session cookie. SameSite=Lax + the Origin
    # check in PerTenantCORSMiddleware block cross-site logout-CSRF; the
    # worst a successful call can do is end the caller's own session.
    ("POST", "/conjure/logout"),
}

ROUTE_RE = re.compile(
    r'@(?:app|router)\.(post|put|patch|delete|get)\(\s*"([^"]+)"',
    re.IGNORECASE,
)


def router_prefix(text: str) -> str:
    """Find the APIRouter(prefix=...) declaration in a file, if any."""
    m = re.search(r'APIRouter\([^)]*prefix\s*=\s*"([^"]*)"', text)
    return m.group(1) if m else ""


def router_has_router_level_dep(text: str) -> bool:
    """Did the APIRouter(...) call list one of our auth deps as a
    router-level dependency (covers every route in the file)?"""
    m = re.search(r'APIRouter\(([^)]*)\)', text)
    if not m:
        return False
    block = m.group(1)
    if "dependencies" not in block:
        return False
    return any(dep in block for dep in AUTH_DEPS)


def block_after(text: str, start: int, lines: int = 8) -> str:
    """Return ~`lines` lines of text starting at `start`."""
    out = []
    pos = start
    for _ in range(lines):
        nl = text.find("\n", pos)
        if nl < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:nl])
        pos = nl + 1
    return "\n".join(out)


def audit_file(path: Path) -> list[tuple[str, str, bool]]:
    text = path.read_text()
    prefix = router_prefix(text)
    router_level = router_has_router_level_dep(text)

    rows: list[tuple[str, str, bool]] = []
    for m in ROUTE_RE.finditer(text):
        method = m.group(1).upper()
        path_part = m.group(2)
        full = (prefix or "") + path_part
        # Inspect the next handful of lines for any auth dep mention.
        snippet = block_after(text, m.end(), lines=8)
        has_auth = router_level or any(dep in snippet for dep in AUTH_DEPS)
        rows.append((method, full, has_auth))
    return rows


def main() -> int:
    all_rows: list[tuple[str, str, str, bool]] = []
    for rel in ROUTER_FILES:
        p = REPO_ROOT / rel
        if not p.exists():
            continue
        for method, full, has_auth in audit_file(p):
            all_rows.append((rel, method, full, has_auth))

    mutations = [r for r in all_rows if r[1] in ("POST", "PUT", "PATCH", "DELETE")]
    reads = [r for r in all_rows if r[1] == "GET"]

    print("=== mutation routes ===")
    print(f"{'file':40} {'meth':6} {'path':50} {'auth':4}")
    failures: list[tuple[str, str, str]] = []
    for rel, method, full, has_auth in sorted(mutations, key=lambda r: (r[0], r[2])):
        allowed = (method, full) in PUBLIC_ALLOWLIST
        if has_auth:
            mark = "OK"
        elif allowed:
            mark = "PUB"
        else:
            mark = "MISS"
            failures.append((rel, method, full))
        print(f"{rel:40} {method:6} {full:50} {mark}")

    print()
    print(f"{len(mutations)} mutation routes total, {len(failures)} unprotected and not on the allowlist")

    if failures:
        print()
        print("UNPROTECTED MUTATION ROUTES:")
        for rel, method, full in failures:
            print(f"  {method} {full}   ({rel})")
        print()
        print("Add Depends(require_user) (or a stronger dep), or justify and")
        print("add to PUBLIC_ALLOWLIST in this script and to CLAUDE.md.")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
