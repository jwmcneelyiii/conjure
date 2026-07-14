# Conjure conventions

Coding rules Claude and humans must follow when working in this repo.
Short by design — if a rule needs three paragraphs of explanation it
isn't a rule.

---

## Auth: identity comes from the JWT. Period.

**Every route that mutates state (POST/PUT/PATCH/DELETE) must declare an
auth dependency.** No exceptions short of the ones listed in
"intentionally public" below.

```python
@router.post("/something")
async def something(body: SomethingRequest, user_id: str = Depends(require_user)):
    ...
```

Available dependencies in [`src/auth.py`](src/auth.py):

| Dependency | Use when |
|---|---|
| `require_user` | Any signed-in user, **including portal users**. Runtime routes only: change-password, MFA, logout, nav prefs, page-view beacon, landing. |
| `require_builder` | Authenticated AND a role with `can_build` (or superadmin). **The default for new `/conjure/*` and `/uploads/*` mutations**: page CRUD, wireframe/design saves, AI generation, builder media, uploads. Portal users hold valid sessions but must never author pages or spend AI tokens. |
| `require_admin` | Already applied to the whole `/admin` router. |
| `require_superadmin` | Already applied to `/superadmin`. |
| `require_user_or_public` | A route a public web visitor can hit (returns `__public__` if neither the `conjure_token` cookie nor an `Authorization` header is present; invalid/expired token → 401) — currently `/data/*`, `/conjure/page-errors`, `/conjure/page-view`. |
| `resolve_user_or_public` | Lax variant for **page-serving GETs only** (`/conjure/public-page(s)`): invalid/expired credential silently downgrades to `__public__` so a stale cookie never blocks a public page (and produces the correct login-redirect on portal pages). |

### Hard rules

- **Never read `user_id` from a request body, query param, or path
  segment.** It must come from `Depends(require_user)`. URL/body
  identity is forgeable.
- **Never pass the JWT in a URL.** The browser SPA carries the JWT in an
  HttpOnly `conjure_token` cookie set by login / SSO-exchange / MFA-
  enrollment / password-change. The `Authorization: Bearer` header is
  still accepted as a fallback (for any non-browser API caller and for
  inflight tabs from before the cookie cutover).
- **Page-mutating routes call `_assert_page_access(pool, page_id, user_id)`**
  before mutating, to enforce ownership.

### Intentionally public (the entire allowlist)

If you're adding a route to this list, justify it in the PR description.

| Route | Why |
|---|---|
| `POST /conjure/login` | Issues the token; can't require one. |
| `POST /sso/exchange` | Trades a single-use code for a token. |
| `GET  /sso/login`, `POST /sso/acs(/{provider_id})`, `GET /sso/metadata(/{provider_id})` | SAML round-trip; per-provider ACS validates against that IdP's cert. |
| `GET  /sso/providers` | Public catalog of enabled SSO provider names for sign-in buttons. |
| `GET  /conjure/public-home`, `/public-page`, `/public-pages` | Serve public web pages. |
| `GET  /conjure/build-options`, `/roles` | Static catalog reads. |
| `GET  /branding`, `/branding/logo`, `/branding/icon` | Public branding. |
| `GET  /media/{id}` | Public media (used in public pages). |
| `POST /email/webhooks/ses` | Gated by `SES_CONFIGURATION_SET` env + AWS-SNS-host URL allowlist. |
| `POST /webhooks/{module}/{name}` | Each handler verifies its own provider signature (Stripe HMAC, etc.). |
| `POST /deploy` | GitHub HMAC + `DEPLOY_SECRET` required; 404 without secret. |
| `GET  /health` | Health check. |
| `POST /conjure/forgot-password` | For users who can't log in. Rate-limited; identical response for found/not-found accounts (no enumeration). |
| `POST /conjure/password-reset/verify` | Read-only check of a single-use token's validity, used by the set-password UI. |
| `POST /conjure/password-reset/consume` | Single-use reset token IS the credential. Hashed in DB, 1h TTL, invalidated on use + on next reset request. |
| `POST /conjure/logout` | Clears the session cookie. Worst case: caller signs themselves out. SameSite=Lax + Origin check in `PerTenantCORSMiddleware` block cross-site logout-CSRF. |

### How to verify before merging

```bash
poetry run python scripts/check-auth-coverage.py
```

Lists every mutation route in `src/conjure/`, `src/data/`, `src/admin/`,
`src/uploads/`, and `src/email/` with its auth state. Any route that
isn't on the allowlist and isn't protected is a bug.

### Portals (public pages behind login)

A **portal** (`portals` table, managed in Admin → Portals) is a named
group of web pages behind a shared front door. The rules:

- The portal carries **no role**. Each member page keeps its own
  `target_role_id`; the serve-time gate in `/conjure/public-page`
  checks THAT role. One portal can hold pages for several roles.
- `pages.portal_id NULL` = public page (must be Public-targeted —
  the gate 404s any other combination). Set = only a signed-in user
  holding the page's role gets the code. **Everything fails closed**:
  dangling portal_id, missing front door, unset role → no serve.
- The front door is an ordinary Public web page holding the built-in
  `login` wireframe component (fixed runtime — never AI-emitted).
  Login is pure identity: it never fails for authorization reasons;
  the page-level role check happens after, on every request.
- Portal users are ordinary users. That's why `require_builder`
  exists — see the dependency table above.

### History

The original auth design protected `/admin/*` and `/uploads/*` at the
router level (via `dependencies=[Depends(require_admin/require_user)]`).
`/conjure/*` did not — auth was per-route and got skipped on most
mutations during a year of feature work. That gap was the entire P0-A
finding in [docs/security-audit-p0.md](docs/security-audit-p0.md). The
fix made every conjure mutation route explicitly auth-gated; this
document and the check script exist so the same drift doesn't happen
again.

---

## Secret rotation

### JWT signing keys

- Each tenant has a current key (`tenant_settings.jwt_secret_ssm`) and,
  during a rotation window, a previous key (`jwt_secret_previous_ssm`).
- `decode_token` tries the current key first; on signature mismatch and
  if `jwt_secret_previous_expires_at > now()`, it tries the previous key.
- The in-app scheduler in [`src/secret_rotation.py`](src/secret_rotation.py)
  sweeps every 6 hours and rotates any tenant whose current key is older
  than `JWT_ROTATE_AFTER_DAYS` (default 90).
- Manual rotation: `POST /admin/superadmin/tenants/{tenant_id}/rotate-jwt-secret`.
- Emergency rotation (kicks every session immediately): same endpoint
  with `?force_invalidate=true`. Use only when a key is suspected to
  have leaked.
- Overlap window: `JWT_ROTATION_OVERLAP_HOURS` (default 25, slightly
  longer than the 24h token TTL so no routine rotation interrupts a
  live session).

### Tenant database passwords

- Each tenant has its own Postgres role (`cj_<tenant_id>`) — rotation is
  per-tenant and never touches another tenant's credentials.
- Manual rotation today: `POST /admin/superadmin/tenants/{tenant_id}/rotate-password`,
  also reachable via the "Rotate Password" button under Superadmin →
  Tenants in `admin.html`. The action is idempotent — it converges a
  tenant onto its canonical per-tenant role, even if the tenant was still
  on the older shared `conjure_app` role.

### What's NOT rotated automatically

Stripe keys, SAML certs, connection secrets — all are admin-UI rotatable
on demand. No schedule. Rotate when an upstream forces it (Stripe key
compromised, IdP rotates its cert) or as part of routine ops.

---

## Dependency vulnerabilities

Every push and every day at 07:00 UTC, GitHub Actions runs `pip-audit`
against `poetry.lock` ([.github/workflows/pip-audit.yml](.github/workflows/pip-audit.yml)).
If any dependency has a known CVE, the workflow fails. To check locally:

```bash
poetry run pip-audit
```

When a CVE shows up:
1. Read the `--desc on` output to understand if Conjure is actually
   exposed (sometimes the vulnerable code path isn't one we use).
2. Bump the package — `poetry update <pkg>` for transitive deps, or
   widen the version constraint in `pyproject.toml` first if it's a
   direct dep capped below the fixed version.
3. Re-run `poetry run pip-audit` to confirm 0 findings.
4. If a finding is genuinely a false positive or unexploitable in
   context, suppress it with `--ignore-vuln <ID>` in the workflow file
   and leave a comment explaining why.

---

## Other rules worth knowing

- **Migrations are append-only.** Never edit a numbered migration that's
  already run; add a new higher-numbered file.
- **Claude doesn't run DDL directly.** Write the migration as a new
  numbered SQL file; the user applies it via the superadmin migration
  tool. (App-publish module migrations are bundled and run through the
  same machinery automatically, but that's the app-publish path, not
  Claude's dev path.)
- **No ORM.** Raw asyncpg, parameterized queries, numbered SQL migrations.
- **Minimal DB constraints.** Avoid NOT NULL / FK / CHECK / enums unless
  there's a strong reason; rely on application logic.
- **Don't start servers.** The user runs their own uvicorn.
- **Use Poetry.** `poetry add`, not `pip install`.
