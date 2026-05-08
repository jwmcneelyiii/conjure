# Conjure — Product State Report
**Company:** EnvisionData
**Date:** 2026-05-07
**Status:** v1 frozen, demo-ready

## One-liner
Conjure is a multi-tenant, white-label business application platform where non-technical users build internal tools, customer portals, and public-facing pages by sketching wireframes on a visual canvas — the AI renders them into working React against governed company data.

## What a user actually does
1. An admin connects data sources (Postgres, REST APIs, AWS, Python scripts) and grants per-role CRUD/visibility on schemas, tables, fields.
2. A "builder" user lays out a page on a **visual design canvas** — picks a table, drops a Table/CardGrid/Kanban/Detail/Modal/Chart/KPI widget, sets bindings via gear-icon pickers, drags layouts on a 2D grid.
3. They click **Build**. The AI generates a working React page wired to that tenant's data, with branding, role permissions, and self-healing error handling baked in.
4. They publish it to a role. Consumer users with that role see it as a normal app — no design tools, no prompt bar.
5. Errors surface in plain English to consumers and as auto-fixable diffs to builders.

Authoring modalities: visual canvas (primary), prose prompts, image uploads, chat. Same pipeline.

## The architectural insight (Conjure's actual moat)
**The wireframe is the product. Code is regenerated per tenant.**

- A page is a `WireframeDoc` — structured JSON IR. It's the source of truth, the version unit, and the unit of cross-tenant distribution.
- AI is a *rendering engine*: given (wireframe + tenant's connection IDs + branding + data catalog), it produces tenant-specific React. Same wireframe, different tenants, different code.
- This is what makes **vertical-market resale** possible: you build a wireframe-based solution once (e.g. a dental practice CRM, an e-comm fulfillment app), and any tenant can install the schema + drop the wireframe in. Their AI renders the local code. Repeatable, testable, no consultant rebuild.
- Reverse direction (code → wireframe) is intentionally a non-feature.

## Frozen v1 feature surface

### Authoring
- Visual design canvas with marquee multi-select, group move/duplicate/delete, in-canvas Modal designer
- Widget kinds: Table, CardGrid, Kanban, Detail (view/edit/create modes), Modal, Chart (7 types incl. donut/scatter), KPI (4 modes + sparkline), Buttons, IconButtons, Rich Text (Quill), Form fields (incl. static-value dropdowns)
- One-hop FK joins surfaced in field pickers (auto-detected from constraints + name patterns)
- Per-section settings: name, scrollable, default, key_field
- Within-page navigation (list ↔ detail) via React state with shareable URLs (`/page/section/:slug`)
- Copy/paste, AI prompt sections per component, live preview

### Runtime
- React 18 + Tailwind + Recharts + Quill loaded into both runtime iframe shells
- Self-healing error pipeline: 4 error layers (runtime, syntax, fetch, console), auto-fix loop with strict guardrails, builder-vs-consumer error UX, full forensic logging to `page_errors`
- Public pages (unauthenticated role), embedded widgets, media library, spreadsheet uploads

### Platform / governance
- Multi-tenant by hostname → DB routing; tenant config in S3 as single source of truth
- Auth: username/password + SAML SSO with AWS Identity Center
- Connector framework: postgres / REST API / AWS / Python script handlers, all permission-checked at proxy
- Role-based publishing model designed (`can_build`, `can_publish_to`, role-bound pages)
- Branding/white-label: paste a URL → auto-scrape colors/fonts/logo, per-page brand selection, themed shell, brand injected into AI context
- Two-instance HA cluster behind ALB, idempotent Ansible provisioning + one-command rolling deploy
- pgBouncer, asyncpg pools, IAM roles, SSM secrets — production-shaped infra

### Built-in modules (own dogfood)
- `module_cj_core` — shared contacts/organizations substrate
- `module_cj_crm` — companies, contacts, deals, deal stages, activities, owners (Jim's personal CRM, productizing)
- Project management demo schema
- Call center demo schema

## Target market / ICP
- Mid-market businesses currently stitching together Shopify + Airtable + Zapier + custom spreadsheets
- Verticals where SaaS is too generic and custom dev is too expensive (specialty manufacturing, professional services, niche e-comm, agencies)
- Internal IT teams who want to ship apps without React engineers
- Resellers / consultants serving a vertical (this is the strategic bet)

## Business model
- **Base platform** (per-tenant SaaS)
- **Module add-ons** (CRM, PM, call center, CMS, web inquiries, eventually SentinelWAF as a premium data connection)
- **Data modeling consulting** at $150/hr — the modules demo good design, consulting customizes
- **Vertical-market solutions** (future) — packaged wireframes + schema for an industry, sold as turnkey

## First case study (pilot)
Jim's son's 3D resin-printing business — Instagram-driven action figure sales, $5k orders from a single post, currently on Google Forms + spreadsheets. Hits all four tiers on one platform: public storefront, customer portal, internal print-queue ops, admin/payments. Too complex for Shopify, too small for custom dev. Prototype in flight.

## Eating own cooking
envisiondata.com is being rebuilt with Conjure's own public-page builder. The marketing site IS the demo.

## Strategic moats
1. **Wireframe portability** — competitors that "AI-generate apps from prompts" produce non-portable code. Conjure's wireframe-as-IR makes vertical-market distribution real.
2. **Governed data bindings** — the AI can't freelance against schemas it doesn't have permission to read. Enterprise-safe by construction.
3. **Self-healing pipeline** — builders see fixable errors with full console context; consumers see plain English. AI failures are a feature, not a crisis.
4. **Module + substrate strategy** — shared contacts/orgs across modules means CRM, blog, portal, helpdesk are inherently connected, not stitched.
5. **Frozen vs live AI panels** (designed) — escape hatch for arbitrary JSX with explicit drift policy. Lets sold solutions stay deterministic while prototypes stay creative.

## Roadmap (post-freeze)
- Page portability across tenants (the foundational module-distribution work)
- Custom actions framework (replace static CRUD permissions with dynamic script/API connections)
- Superadmin panel for per-tenant model selection + tenant management
- Tenant provisioning automation (12-step instant spin-up exposed as a Conjure data source)
- Embedded widgets (parked for v1; standalone pages are the v1 story)
- Customer portal v2 (separate auth pipeline, paid customization)

## Stack (one breath)
Python (FastAPI) + asyncpg + raw SQL (no ORM) + numbered migrations + Pydantic. Frontend is Tailwind + React 18 + Recharts + Quill loaded into runtime iframes. AI generation via Anthropic API with focused capability context. Postgres-per-tenant, schema-per-module. Two-box ALB-fronted EC2 today, ECS/Fargate later.
