# P0 Security Audit — 2026-05-15

Audit of the two P0 items from the security kanban, plus findings discovered while running it. All findings are **pre-fix** state of `security_audit` branch (HEAD `58a62e9`).

---

## P0-A — Unauthenticated mutation routes

### Scope of the gap

**`src/conjure/router.py`** has 30 mutation endpoints. Only **6 verify the caller** via `Depends(require_user)`:

| Has auth | Route |
|---|---|
| ✅ | `POST /conjure/pages/{page_id}/available-media/{media_id}` |
| ✅ | `DELETE /conjure/pages/{page_id}/available-media/{media_id}` |
| ✅ | `DELETE /conjure/pages/{page_id}` |
| ✅ | `POST /conjure/media` |
| ✅ | `DELETE /conjure/media/{media_id}` |
| ✅ | `POST /conjure/login` *(intentional — public)* |

The remaining **24 routes have no caller verification**. Of those, the following also trust a `user_id` (or related identity) from the request body or path:

| Route | Identity source trusted |
|---|---|
| `POST /conjure/suggest` | `body.user_id` |
| `POST /conjure/debug-prompt` | `body.user_id` |
| `POST /conjure/chat` | `body.user_id` |
| `POST /conjure/generate` | `body.user_id` |
| `POST /conjure/ai-panel/generate` | derived from `page.user_id` (path trusted) |
| `POST /conjure/users` | account creation, no captcha |
| `POST /conjure/annotation-fields` | mutates catalog — no caller |
| `POST /conjure/annotation-fields/delete` | mutates catalog — no caller |
| `POST /conjure/page-errors` | `body.user_id` |
| `PUT  /conjure/users/{user_id}/nav-order` | path `user_id` |
| `PUT  /conjure/users/{user_id}/nav-tree` | path `user_id` |
| `POST /conjure/users/{user_id}/pages/draft` | path `user_id` |
| `POST /conjure/pages` | `body.user_id` |
| `PUT  /conjure/pages/{page_id}` | no identity at all |
| `PUT  /conjure/pages/{page_id}/wireframe-doc` | no identity at all |
| `POST /conjure/pages/{page_id}/wireframe-from-prose` | `body.user_id` |
| `POST /conjure/pages/{page_id}/set-connection-ids` | no identity at all |
| `POST /conjure/pages/backfill-connection-ids` | **bulk** — no identity at all |
| `POST /conjure/pages/{page_id}/set-embeds` | no identity at all |
| `POST /conjure/pages/{page_id}/set-purpose` | no identity at all |
| `POST /conjure/pages/{page_id}/set-build-options` | no identity at all |
| `POST /conjure/pages/{page_id}/set-widget-settings` | no identity at all |
| `POST /conjure/pages/{page_id}/landing` | `body.user_id` |
| `POST /conjure/pages/{page_id}/clone` | `body.user_id` (clone *to* arbitrary user) |
| `PATCH /conjure/pages/{page_id}/meta` | no identity at all |
| `POST /conjure/pages/{page_id}/publish` | `body.user_id` |
| `POST /conjure/pages/{page_id}/unpublish` | no identity at all |
| `POST /conjure/pages/{page_id}/set-published-version` | no identity at all |
| `POST /conjure/pages/{page_id}/restore` | `body.user_id` |

### Read endpoints with the same shape (info disclosure)

These accept a `user_id` from path/query and return whatever that user is allowed to see — useful for an attacker that has a tenant URL and wants to enumerate:

- `GET /conjure/available-connections/{user_id}`
- `GET /conjure/available-tables/{user_id}`
- `GET /conjure/users/{user_id}`
- `GET /conjure/users/{user_id}/pages`
- `GET /conjure/pages/{page_id}/schema?user_id=`
- `GET /conjure/debug/capability-context?user_id=` *(debug endpoint in prod)*

### Exploitation

An unauthenticated caller with knowledge of a tenant URL can:

- Mutate any user's pages and nav tree by sending their `user_id`
- Publish, clone, or wipe any page given its UUID
- Spam Anthropic via `/generate`, `/chat`, `/suggest` charged to your account
- Bulk-modify all pages via `/pages/backfill-connection-ids`
- Mutate the connection **catalog** via the annotation-field routes (changes the AI's capability dictionary)

---

## P0-B — Data router trusts `x-user-id` header (not previously on the kanban)

**This is bigger than P0-A.** The kanban said `src/data/router.py` was clean. It isn't.

Every endpoint in [`src/data/router.py`](../src/data/router.py) — the actual CRUD API against connected data sources — reads identity from an `x-user-id` HTTP header that nothing verifies:

```python
async def read_rows(..., x_user_id: str = Header(..., alias="x-user-id"), ...):
    handler, ... = await _resolve_request(connection_id, schema, table, x_user_id, "read")
```

Endpoints affected:
- `GET    /data/{conn_id}/{schema}/{table}`
- `GET    /data/{conn_id}/{schema}/{table}/{row_id}`
- `POST   /data/{conn_id}/{schema}/{table}`
- `PUT    /data/{conn_id}/{schema}/{table}/{row_id}`
- `DELETE /data/{conn_id}/{schema}/{table}/{row_id}`

The AI-prompt instructions ([router.py:660, 2491, 3439](../src/conjure/router.py)) explicitly tell generated iframe code to send `x-user-id: window.__CONJURE_USER_ID__`, a client-controlled value. There is no JWT check, no comparison to a session, nothing.

### Exploitation

Anyone hitting `/data/...` can set `x-user-id` to:
- `__public__` → run as the Public role
- Any user UUID they can guess or scrape → impersonate that user, inheriting their roles and RBAC

This is the **primary** data API. RBAC is enforced server-side based on roles attached to whatever `x-user-id` claims to be — so the role check is honest but pointed at a forged identity.

---

## P0-C — SSO token in URL parameter

[`src/sso.py:147–154`](../src/sso.py#L147) issues the JWT and redirects with it as a query string:

```python
token = await create_token(str(user["id"]))
return RedirectResponse(
    f"{_base_url(request)}{target}?sso_token={token}",
    status_code=303,
)
```

[`src/static/index.html:11413–11419`](../src/static/index.html#L11413) and [`src/static/admin.html:3816–3821`](../src/static/admin.html#L3816) both consume it from the URL and stash it in `localStorage`.

### Leak vectors (in order of likelihood)

1. **ALB / nginx access logs** — full URL including query string is logged by default
2. **Browser history sync** (Chrome/Safari/Firefox sync across devices)
3. **Referer header** — once the user lands on `/internal?sso_token=...`, every third-party asset request from that page (analytics, CDN, fonts) sends a `Referer` header containing the token. Current `Referrer-Policy: strict-origin-when-cross-origin` strips it for cross-origin requests, **but** same-origin and any other documents loaded same-origin still see it. CDN-hosted fonts/scripts on a different origin are protected; analytics tags on subdomains often are not.
4. **Copy-paste** — anyone who copies the URL while it's still in the address bar shares a live valid token
5. **Browser extensions / password managers** that snapshot URLs

### Once in `localStorage`

Storage in `localStorage` means an XSS anywhere in the same origin — including AI-generated iframes that aren't isolated *enough* — can read the token. Iframe sandbox uses `allow-same-origin allow-scripts`, which lets the iframe reach into the parent's `localStorage` if it's on the same origin (and blob: URLs are same-origin). Whether the current sandbox actually achieves cross-origin depends on the blob URL handling — worth a separate verification.

---

## Bonus findings discovered during the audit

These weren't on the kanban but are in the same blast radius:

### B-1 (P0) — Unauthenticated module-webhook dispatcher

[`src/main.py:203–233`](../src/main.py#L203):

```python
@app.post("/webhooks/{module}/{name}")
async def module_webhook(module: str, name: str, request: Request):
    mod = importlib.import_module(f"src.scripts.{module}")
    handler = getattr(mod, f"webhook_{name}", None)
    ...
    result = await handler(body=body, headers=headers)
```

No signature verification, no auth, no allowlist. Any unauthenticated caller can invoke any function named `webhook_*` in any module under `src/scripts/`. Treat as RCE-shaped depending on what those handlers do (Stripe webhooks in the example comment imply payment side-effects).

### B-2 (P1) — SAML defaults are insecure

[`src/sso.py:38–47`](../src/sso.py#L38):

```python
"strict": False,
"debug": True,
"security": {
    "wantNameId": False,
    "wantAssertionsSigned": False,
    "wantMessagesSigned": False,
    "wantAssertionsEncrypted": False,
    ...
},
```

With `wantAssertionsSigned: False`, the SP accepts unsigned SAML assertions — a classic SAML spoofing condition. `strict: False` and `debug: True` should not be on in production regardless.

### B-3 (P2) — SES webhook accepts unsigned SNS messages

[`src/email/router.py:21`](../src/email/router.py#L21) processes SNS notifications without verifying the SNS signature. Spoofable; impact limited to corrupting `contact_activities.metadata` (delivered/opened/bounced timestamps). Data poisoning, not breach.

### B-4 (P2) — Deploy webhook falls open if `DEPLOY_SECRET` is unset

[`src/main.py:181–186`](../src/main.py#L181): `if secret: ... verify HMAC`. If the env var is missing, signature verification is skipped and the deploy script runs on any POST. Add a hard fail when the secret is unset.

---

## Recommended fix sequence

The two P0 holes (A and B) collapse into one design decision: **derive identity from the JWT on every authenticated route, ignore client-provided `user_id` everywhere.** Concretely:

1. **Foundation** — add `Depends(require_user)` at the *router level* on `src/conjure/router.py` and `src/data/router.py`, with an explicit allowlist for public routes (`/login`, `/me` for token check, anything intentionally anonymous).
2. **Identity sourcing** — change every handler signature to take `user_id: str = Depends(require_user)` and **delete** `user_id` fields from every BaseModel where it's currently a body param. Same for the data router's `x_user_id: Header(...)` parameters.
3. **Ownership checks** — for routes that take a `page_id`, add a "caller must own this page (or have a permission that grants edit)" check. The `pages.user_id` column already exists.
4. **Frontend** — wrap all `/conjure/*` and `/data/*` fetches in a helper that injects `Authorization: Bearer ${localStorage.conjure_token}`. AI-generated iframe code needs the same treatment (currently uses raw `fetch` per the prompt instructions).
5. **SSO token in URL (P0-C)** — switch the post-ACS redirect to one of:
   - (a) Set token as an HTTP-only `Secure SameSite=Lax` cookie and redirect to a clean URL, **or**
   - (b) Short-lived (~30s) one-time `auth_code` in the URL, exchanged at `/sso/exchange` for the JWT (and migrate everything else to cookies later).
   Either way, also fix the SAML defaults (B-2).
6. **Hot-patch the module webhook** (B-1) — at minimum, require an `X-Webhook-Signature` HMAC with a per-module secret, or take the route off until it's signed.

Steps 1–3 are mechanical and big. Step 4 is the bigger surface area because of AI-generated code in iframes — every existing page in the database will continue to send `x-user-id`, which the server now ignores in favor of the cookie/JWT, but the page may still construct URLs assuming the user it sees in `window.__CONJURE_USER_ID__`. Worth deciding up front whether existing AI-generated pages need to be regenerated.

---

## Scope summary

| Area | Status |
|---|---|
| `src/conjure/router.py` mutation routes | **30 routes; 6 protected, 24 unprotected** |
| `src/data/router.py` (entire data API) | **5 routes; 0 verify identity** |
| `src/admin/router.py` | router-level `Depends(require_admin)` — OK |
| `src/uploads/router.py` | router-level `Depends(require_user)` — OK |
| `src/email/router.py` | SES webhook open (B-3) |
| `src/main.py` `/webhooks/*` dispatcher | open (B-1) |
| `src/main.py` `/deploy` | HMAC if `DEPLOY_SECRET` set; fails open otherwise (B-4) |
| SSO ACS redirect | token in URL (P0-C), SAML defaults insecure (B-2) |
