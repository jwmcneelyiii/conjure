# Conjure — AI Context Prompt

Use this to get up to speed on my product Conjure before we discuss it.

---

## What Conjure Is

Conjure is an enterprise software platform that lets non-developer business users build and customize their own frontend applications on the fly using AI prompts — without ever seeing code. IT retains full governance and data control.

## Core Architecture

**IT Admin Layer (Built)**
- IT admins manage the platform via a dedicated admin UI at `/admin`
- Data connections are registered with type-specific configuration (template-driven forms)
- Four connection types supported via pluggable handler architecture:
  - **PostgreSQL**: host, port, database, credentials. Schema is auto-introspected on connection.
  - **REST API**: base URL, path template, optional auth (bearer token, API key). Catalog populated manually.
  - **AWS Services**: region, profile, service (e.g. Bedrock). Uses boto3.
  - **Python Script**: module path + function name. Any Python function that returns a list of dicts becomes a data source. This opens the entire universe — aggregate from multiple databases, APIs, AWS services, whatever.
- Connection catalog stored as a single JSON document per connection — the introspected hierarchy of schemas, tables, and fields with admin-authored descriptions and per-role permissions
- Conjure Roles define what each group of users can see and do:
  - Table-level CRUD permissions (read, create, update, delete) per role
  - Field-level visibility per role
  - `can_build` flag — controls whether the role gets the AI prompt bar or is consumer-only
  - `can_publish_to` — list of roles this role can publish pages to
  - `is_system` flag — protects built-in roles (e.g. "Public") from deletion
- User management: create users, assign/remove roles, edit email/password — all from the admin UI

**Data Proxy (Built)**
- All data access goes through a single generic proxy: `/data/{connection_id}/{schema}/{table}`
- The proxy checks the user's roles against the catalog permissions on every request
- Field visibility filtering applied to every response — users only see fields their role permits
- The same URL pattern, same permission model, same headers regardless of whether the backend is Postgres, an API, AWS, or a Python script
- Permissions are enforced at the application layer, not the database layer — one service account per data source, Conjure gates access above it

**Annotations (Built)**
- Users can add writable columns to read-only data sources — priority dropdowns, done checkboxes, notes fields, whatever they dream up
- Annotation fields can be created by the admin in the catalog editor, or auto-created on the fly when Claude generates a page that needs them
- Annotations are stored in Conjure's own database, keyed by connection + table + row_key + row_id
- The `row_key` field in the catalog tells the system which field uniquely identifies each row (e.g. "id", "modelId", "arn")
- Two scoping modes for published pages:
  - **Private** (default): each user has their own annotation values
  - **Group**: all users in the role see and edit the same annotations collaboratively
- Any user who can read a table can write annotations on it — no special permission needed

**Capability Dictionary (Built)**
- Dynamically generated context sent to Claude before every page generation or suggestion request
- Built from the user's roles + all connection catalogs they have access to
- Includes: role descriptions, table descriptions, field descriptions, CRUD permissions, visible fields, data proxy URLs, annotation field markers
- Claude sees exactly what the user can access, what operations are permitted, and which fields are writable annotations
- Suggestions are tailored to the user's role and aware of their existing pages to avoid duplicates

**User Layer (Built)**
- Users interact via natural language AI prompts to create, modify, and customize frontend interfaces
- The app adapts organically per user as they prompt — not one app deployed to everyone, but a personalized interface
- Each user's iframe receives their identity as `window.__CONJURE_USER_ID__` so all data requests are scoped to the correct user
- Users with `can_build` roles get the prompt bar and can create/edit pages; consumer-only roles see published pages without design tools

**Publishing Model (Built)**
- Designers build pages in their personal space, then publish to a role
- Published pages are visible to everyone with that role
- Publishing creates a copy — the designer keeps their draft for future edits
- Re-publishing updates the published copy with the designer's current code
- `can_publish_to` on roles controls who can publish where (e.g. Agent Manager can publish to Agent role)
- Published pages cannot be renamed or deleted by consumers — only the author and admins
- The prompt bar is hidden when viewing someone else's published page
- Group annotations can be toggled per publish — when enabled, the author's annotations are promoted to group-visible

**Rendering & Sandbox (Built)**
- Claude generates React component code using `React.createElement()` — no JSX, no transpilation needed
- Code is loaded into a sandboxed iframe via blob URL with `sandbox="allow-scripts allow-same-origin"`
- The iframe injects `window.__CONJURE_USER_ID__` and `window.__CONJURE_GROUP_ANNOTATIONS__` as runtime context
- Users see the running application, never the code

**Navigation (Built)**
- Nav entries are created automatically as a side effect of page creation
- Claude returns a `nav_path` (e.g. "reports/sla", "inquiries/my-queue") and `title` alongside the generated code
- The nav sidebar groups pages by the first segment of the nav_path
- Users can rename, reorder (drag-and-drop), and delete nav entries via right-click context menu
- Users can set any page as their landing page
- After a few prompts the user has a real navigation sidebar — the psychological shift from "chatting with AI" to "I have an application" is a key demo moment

**Versioning (Built)**
- Every code update auto-commits a snapshot to `page_versions` — no diffs, no confirmations, no code shown to user
- Full code snapshots stored as text blobs in Postgres — not diffs, not git
- Restore is always a single row fetch regardless of history length

```sql
CREATE TABLE page_versions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id     uuid NOT NULL REFERENCES pages(id),
  version_num integer NOT NULL,
  code        text NOT NULL,
  prompt      text,
  label       text,
  created_at  timestamptz DEFAULT now()
);
```

**Claude API Response Shape**
Each Claude generation returns a single JSON object:
```json
{
  "code": "...",
  "nav_path": "inquiries/my-queue",
  "title": "My Inquiry Queue",
  "new_annotations": [
    {"connection_id": "...", "schema": "...", "table": "...", "name": "priority", "data_type": "text", "description": "..."}
  ]
}
```
`new_annotations` is optional — Claude includes it when it needs annotation fields that don't exist yet in the catalog, and the system creates them automatically.

## Tech Stack
- Frontend: React / Tailwind CSS (CDN-loaded, no build step)
- Backend: Python / FastAPI / REST
- Database: PostgreSQL (asyncpg, raw SQL — no ORM)
- AI: Anthropic Claude (via AWS Bedrock)
- Deployment: Single Docker container on AWS (EnvisionData account)

## The Core Value Proposition

Enterprise software development is too slow, too expensive, always out of date, and consistently misses what users actually need. The result is shadow IT — business users solving their own problems outside IT governance (Airtable, FileMaker, personal SaaS tools, rogue spreadsheets with live data).

Conjure doesn't go around IT. It gives IT the tools to finally say yes.

IT owns the platform, controls data access, enforces permissions, and maintains governance. Business users get the interfaces they actually need, built in minutes, adapting to how they individually work. No dev cycle. No budget negotiation. No six-month wait.

## Key Selling Points
- **Eliminates shadow IT** by making governed self-service possible
- **IT is the hero**, not the casualty — they own the platform and the permissions model
- **Annotations on anything** — users add their own writable columns to any data source, including read-only ones
- **Connects to anything** — Postgres, REST APIs, AWS services, Python scripts. If you can write a function that returns data, Conjure can serve it.
- **Publishing model** — designers build, consumers use. Role-based page distribution with group or private annotations.
- **Sandbox rendering** — users see applications, never code. No "non-developers will break things" objection.
- **Horizontally applicable** — every enterprise with data and users who need it

## Ethical Foundation
- Anti-surveillance language baked into contracts by design
- Built on Anthropic/Claude intentionally — values alignment with Anthropic's refusal to enable mass surveillance or autonomous weapons
- Designed to empower humans to do their jobs better, not to extract data about them

## Business Context
- Jim is the solo founder, MVD (minimum viable demo) is feature-complete pending authentication
- Built using Claude — the product is its own proof of concept
- Go-to-market plan: live demo with a small business, build a working screen in minutes using their real data, pilot for two weeks
- Multi-tenancy architecture is understood and planned but deferred until post-funding
- Potential acquirers: Cloudflare, Datadog, CrowdStrike, Cribl
- Seeking a co-founder with enterprise sales/go-to-market background

## Stack & Hosting Decisions (MVD)

**AWS account: EnvisionData**
- Backend: FastAPI (Python), serving both REST API routes and frontend static files
- Frontend shell: Single `index.html` using React and Babel standalone via CDN — no Node, no build step, no package.json
- Admin UI: Single `admin.html` at `/admin` — same stack, manages connections, roles, users, catalog
- The shell is intentionally minimal: prompt input bar, iframe render target, and a nav sidebar
- Single Docker container deployment (FastAPI serves everything)

## Demo Data Sources
- **Call Center DB** (PostgreSQL): agents, customers, inquiries — captures the IT governance story with sensitive customer data
- **JSONPlaceholder** (REST API): posts, users, comments, todos — demonstrates API connectivity
- **AWS Bedrock** (AWS): foundation models — demonstrates cloud service integration
- **Infrastructure Inventory** (Python Script): load balancers aggregated from multiple sources — demonstrates the script handler

## Future Features

**Authentication (Next Up)**
- JWT sessions with password hashing (replace current plaintext)
- SSO integration (SAML/OIDC) for enterprise identity providers (Okta, Azure AD, Google Workspace)
- Admin route protection

**Error Capture & Self-Healing**
- Wire error channels in the iframe (window.onerror, React error boundaries, unhandledrejection) to a single handler
- On error: current code + error message + stack trace sent to Claude for automatic repair
- Hard retry limit with rollback to last-known-good version
- Users never see errors or code — the UI shows a loading state during repair

**Version Labels**
- Allow users to label any version with a plain-language description (like a save point)
- Browse and restore labeled versions from within the UI

**Capability Dictionary Enrichment**
- As connections are used, Claude enriches the catalog with inferred purpose and field semantics
- Claude reads the dictionary and writes back a plain-language summary of what it understands; admin approves
- The connection becomes more useful and better-described over time

**"Everyone" System Role**
- A system role that every user is automatically assigned to on creation
- Enables publishing pages to the entire user base (company directory, calendar, announcements)

**Multi-Role Publishing**
- Publish a single page to multiple roles simultaneously with different annotation modes per role
- Example: published to "Agent" with group annotations, published to "Executive" with group read-only annotations

**Group Read-Only Annotations**
- Third annotation mode: author's annotations are visible to the group but only the author can edit them
- Useful for curated/editorial annotations (manager sets priorities, team sees them but can't change them)

**Page Cloning**
- Clone a page to your personal space for experimentation while keeping the original intact
