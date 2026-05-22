# App bundle format

This is the on-disk shape of a published app, as it lives in the apps
S3 bucket and is consumed by the per-tenant install path.

## S3 layout

Apps share the existing `TENANTS_S3_BUCKET` (where `tenants.json` and
`platform_settings.json` already live) — no new bucket, no new env var.
Everything app-related lives under the `apps/` prefix:

```
{TENANTS_S3_BUCKET}/
  tenants.json
  platform_settings.json
  apps/
    catalog.json
    {app_slug}/
      {version}/
        bundle.json
        media/
          {media_uuid}.{ext}
```

- `catalog.json` lists every app + every published version. It's the
  one file a tenant install path needs to discover what's available
  before fetching a specific bundle.
- `apps/{slug}/{version}/bundle.json` is the immutable, signed-by-its-
  contents artifact for one published version.
- `apps/{slug}/{version}/media/*` holds the raw bytes for media items
  referenced by the bundle. Same UUID is used in the filename as in
  the bundle's media manifest — these UUIDs are preserved across
  tenants at install time (no remap).

## `catalog.json`

```json
{
  "generated_at": "2026-05-21T14:00:00Z",
  "apps": [
    {
      "uuid": "01234567-89ab-cdef-0123-456789abcdef",
      "slug": "crm-essentials",
      "name": "CRM Essentials",
      "description": "Customer relationship management — contacts, deals, pipelines.",
      "current_version": "1.2.0",
      "versions": ["1.0.0", "1.1.0", "1.2.0"]
    }
  ]
}
```

`current_version` is the version that should be installed on every
subscribed tenant. When a publish flips it, the per-tenant install
path updates every subscriber to that version.

## `bundle.json`

```json
{
  "app_uuid": "01234567-89ab-cdef-0123-456789abcdef",
  "app_slug": "crm-essentials",
  "app_name": "CRM Essentials",
  "version": "1.2.0",
  "published_at": "2026-05-21T14:00:00Z",
  "notes": "Adds deal-stage kanban view; fixes #42.",

  "required_modules": [
    { "name": "module_cj_crm", "min_migration": 17 }
  ],

  "folder_root": "crm-essentials",

  "pages": [
    {
      "uuid": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      "title": "Customers",
      "nav_path": "crm-essentials/customers",
      "code": "function App(props){ /* ... */ }",
      "description": "List of all customers.",
      "is_home": false,
      "purpose": "internal",
      "embeds": [],
      "available_media": [],
      "widget_settings": null,
      "build_options": {},

      "connection_refs": [
        { "placeholder": "__CONN_module_cj_crm__", "module": "module_cj_crm" }
      ]
    }
  ],

  "media": [
    {
      "uuid": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
      "name": "logo.png",
      "mime_type": "image/png",
      "size_bytes": 12345,
      "file": "media/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb.png"
    }
  ]
}
```

### Field notes

- **`app_uuid`** — stable identity. Same value across every tenant that
  installs this app. Stored on every installed page row as `app_uuid`.
- **`app_slug`** — human identity, denormalized onto installed page rows
  so tenant DB queries don't need to cross to the publisher's DB.
- **`version`** — string, matches the `versions[]` entry in the catalog.
  No version-channel semantics in v1; there's just "current" vs not.
- **`required_modules`** — each entry names a module and the minimum
  migration number that module must be at on the destination tenant.
  At install time:
    1. If the module isn't installed at all, fail with clear error.
    2. If the module's applied-migration level is below `min_migration`,
       run the missing migrations from the platform's `migrations/{module}/`
       directory (same files the superadmin migration tool uses).
       Then proceed.
  No SQL is carried in the bundle — the migration files ship with the
  platform deployment. Schema-changing app versions are therefore
  coupled to platform deployments; code-only versions are not.
- **`folder_root`** — the nav_path prefix the app's pages live under at
  install time. Tenant admin can later rename this to mount the app
  somewhere else in their nav tree; the install path uses this as the
  initial prefix.
- **`pages[].uuid`** — page UUID that travels across tenants. UPSERT on
  install: if destination already has a page with this UUID under this
  `app_uuid`, update it in place; otherwise insert. This is what makes
  publishes idempotent and what makes updates "always converge."
- **`pages[].connection_refs`** — every connection UUID the page's code
  references is replaced at *publish* time with a placeholder
  (`__CONN_<module_name>__`), and `connection_refs` records the
  module each placeholder resolves to. At install time, the install
  path looks up the destination tenant's connection for that module
  and substitutes its UUID back in. This is the only string-replace
  step in the entire install path.
- **`media[]`** — every media item the bundle references. UUIDs are
  preserved across tenants (cross-tenant uniqueness is what UUIDs are
  for; collisions are cryptographically improbable). On install:
  UPSERT into the tenant's `media` table by UUID, and upload the bytes
  to the destination's S3 prefix (`{tenant_id}/{uuid}.{ext}`).

## Install/update semantics

Per-tenant install runs as one transaction:

1. Verify every `required_modules[]` entry has the module installed on
   destination and is at the required `min_migration` level. If a module
   is missing, abort with clear error. If a module is behind on
   migrations, run the missing ones from `migrations/{module}/` before
   proceeding.
2. For each `media[]` entry: upsert the `media` row by UUID; upload
   bytes to destination S3 if not already there (skipping if hash
   matches — separate optimization, optional for v1).
3. For each `pages[]` entry: substitute `connection_refs` placeholders
   with destination's connection UUIDs in the code; upsert the page
   row by (uuid, app_uuid).
4. Delete any pages with this `app_uuid` whose UUIDs are NOT in this
   bundle — they were removed in this version of the app.
5. Update `installed_apps` for this tenant with the new version.

Failure at any step rolls back the transaction; the tenant stays on
the previous version. `app_subscriptions.last_error` records what went
wrong for the rollout-status view.

## Versioning

No semver semantics in v1. A "version" is just a string identifier
(`1.0.0`, `1.0.1`, `2026-05-21`, `beta-3` — whatever the publisher
chooses). The publisher's only meaningful action is flipping
`current_version` in the apps row, which the publish path fans out
to every subscriber.

To "roll back" v1.2 → v1.1: just flip `current_version` back to v1.1
in the apps row. The publish path re-runs against every subscriber
and converges them to v1.1.

## What's NOT in the bundle

- **Wireframe / design_canvas / wireframe_doc** — apps ship as code
  only. The wireframe stays in the publisher tenant. Tenants who
  install the app can't see or edit the design canvas for app pages.
- **Page versions / history** — only the current `code` for each page.
  Bundles aren't a version-control system; the publisher tenant
  retains the full history.
- **Roles / role names** — code is capability-based; the runtime
  doesn't expose role names. Publishing role is controlled by the
  destination tenant.
- **User-specific state** — annotations, per-user nav, drafts. Those
  belong to tenants, not apps.
