# Conjure — AI Context Prompt

Use this to get up to speed on my product Conjure before we discuss it.

---

## What Conjure Is

Conjure is an enterprise software platform that lets non-developer business users build and customize their own frontend applications on the fly using AI prompts — without ever seeing code. IT retains full governance and data control.

## Core Architecture

**IT Admin Layer**
- IT admins manage the platform via a dedicated admin UI at `/admin`
- Data connections are registered with type-specific configuration (template-driven forms)
- Four connection types supported via pluggable handler architecture:
  - **PostgreSQL**: host, port, database, credentials. Schema is auto-introspected on connection.
  - **REST API**: base URL, path template, optional auth (bearer token, API key). Catalog populated manually.
  - **AWS Services**: region, profile, service (e.g. Bedrock). Uses boto3.
  - **Python Script**: module path + function name. Any Python function that returns a list of dicts becomes a data source. This opens the entire universe — aggregate from multiple databases, APIs, AWS services, whatever.
- Connection catalog stored as a single JSON document per connection — the introspected hierarchy of schemas, tables, and fields with admin-authored descriptions and per-role permissions
- Built-in connections (e.g. the Uploads connection) are flagged with `is_builtin` and hidden from the admin connection list
- Conjure Roles define what each group of users can see and do:
  - Table-level CRUD permissions (read, create, update, delete) per role
  - Field-level visibility per role
  - `can_build` flag — controls whether the role gets the AI prompt bar or is consumer-only
  - `can_publish_to` — list of roles this role can publish pages to
  - `is_system` flag — protects built-in roles (e.g. "Public", "Administrator", "All Users") from deletion
- User management: create users, assign/remove roles, edit email/password — all from the admin UI

**Authentication**
- JWT sessions with bcrypt password hashing (24-hour token expiration)
- SAML SSO integration with AWS Identity Center (or any SAML IdP)
  - Auto-provisioning of users from SSO attributes
  - Assertion Consumer Service (ACS) endpoint
  - Service Provider metadata endpoint
  - Configurable via environment variables (SAML_IDP_ENTITY_ID, SAML_IDP_SSO_URL, SAML_IDP_CERT)
- Admin routes protected by Administrator role check

**Data Proxy**
- All data access goes through a single generic proxy: `/data/{connection_id}/{schema}/{table}`
- The proxy checks the user's roles against the catalog permissions on every request
- Field visibility filtering applied to every response — users only see fields their role permits
- The same URL pattern, same permission model, same headers regardless of whether the backend is Postgres, an API, AWS, or a Python script
- Permissions are enforced at the application layer, not the database layer — one service account per data source, Conjure gates access above it

**Annotations**
- Users can add writable columns to read-only data sources — priority dropdowns, done checkboxes, notes fields, whatever they dream up
- Annotation fields are created by the admin via the "Add Field" UI in the page settings drawer
- Claude cannot silently create annotation fields — users must explicitly add them
- Annotations are stored in Conjure's own database, keyed by connection + table + row_key + row_id
- The `row_key` field in the catalog tells the system which field uniquely identifies each row (e.g. "id", "modelId", "arn")
- Two scoping modes for published pages:
  - **Private** (default): each user has their own annotation values
  - **Group**: all users in the role see and edit the same annotations collaboratively
- Any user who can read a table can write annotations on it — no special permission needed

**Capability Dictionary**
- Dynamically generated context sent to Claude before every page generation or suggestion request
- Built from the user's roles + connection catalogs they have access to
- Can be scoped to specific connections via `connection_ids` — pages store which connections they use, and only those connections are included in subsequent prompts
- Includes: role descriptions, table descriptions, field descriptions, CRUD permissions, visible fields, data proxy URLs, annotation field markers
- Also includes branding context (CSS variables, colors, fonts) and available media library items
- Claude sees exactly what the user can access, what operations are permitted, and which fields are writable annotations

**Data Source Picker**
- When creating a new page, the welcome screen shows a two-panel layout:
  - Left panel: all data connections the user has access to, with table names listed. Uploaded spreadsheets shown individually with username prefix stripped.
  - Right panel: AI-generated suggestions tailored to the selected data sources
- Users click connections to select/deselect — suggestions and capability context filter accordingly
- Selected `connection_ids` are stored on the page and used for all subsequent prompts against that page
- This results in smaller, more focused AI context and faster page generation

**Spreadsheet Uploads**
- Users can upload CSV or XLSX files directly from the welcome screen
- Upload flow:
  1. File parsed, column types inferred (text, bigint, numeric, boolean, date, timestamp)
  2. Preview dialog shows columns with editable names and types
  3. On confirm, a real Postgres table is created in the `uploads` schema as `{username}_{tablename}`
  4. All rows are inserted
  5. A hidden system connection's catalog is auto-refreshed with the new table
  6. All roles automatically get full CRUD permissions on uploaded tables
- Uploaded data works identically to any other data source — same permissions model, same data proxy, same AI page builder
- The system auto-creates the `uploads` schema and system connection on startup

**Visual Prompts (Design Upload)**
- Users can upload wireframes, mockups, screenshots, or PDFs as page prompts
- "Upload a Design" button on the welcome screen accepts images and PDFs (5MB max)
- Images sent to Claude as base64 image content blocks; PDFs sent as document content blocks
- Text prompt is optional alongside the image — defaults to "Build a page that looks like this design"
- The design image is stored on the page version for reference

**User Layer**
- Users interact via natural language AI prompts to create, modify, and customize frontend interfaces
- The app adapts organically per user as they prompt — not one app deployed to everyone, but a personalized interface
- Each user's iframe receives their identity as `window.__CONJURE_USER_ID__` so all data requests are scoped to the correct user
- Users with `can_build` roles get the prompt bar and can create/edit pages; consumer-only roles see published pages without design tools

**Publishing Model**
- Designers build pages in their personal space, then publish to a role
- Published pages are visible to everyone with that role
- Publishing creates a copy — the designer keeps their draft for future edits
- Re-publishing updates the published copy with the designer's current code
- `can_publish_to` on roles controls who can publish where (e.g. Agent Manager can publish to Agent role)
- Published pages cannot be renamed or deleted by consumers — only the author and admins
- The prompt bar is hidden when viewing someone else's published page
- Group annotations can be toggled per publish — when enabled, the author's annotations are promoted to group-visible

**Rendering & Sandbox**
- Claude generates React component code using `React.createElement()` — no JSX, no transpilation needed
- Code is loaded into a sandboxed iframe via blob URL with `sandbox="allow-scripts allow-same-origin"`
- The iframe injects `window.__CONJURE_USER_ID__` and `window.__CONJURE_GROUP_ANNOTATIONS__` as runtime context
- Users see the running application, never the code

**Navigation**
- Hierarchical folder-based navigation stored as `nav_tree` JSONB on the users table
- Drag-and-drop to reorder pages and move between folders
- Create/rename/delete folders via right-click context menu
- Folder open/closed state persisted to localStorage across sessions
- Users can set any page as their landing page
- Claude returns a `nav_path` and `title` alongside generated code — nav entries created automatically

**Page Versioning**
- Every code update auto-commits a snapshot to `page_versions`
- Each version stores: code, prompt used, version label, AI builder notes, and design image (if any)
- Versions tab in settings drawer shows expandable entries with prompt and AI notes
- Restore creates a new version labeled "Restore — [original label]"
- Full code snapshots stored as text blobs — not diffs, not git

**AI Builder Notes**
- Claude returns notes with every generation explaining design decisions, flagging concerns, and suggesting next steps
- Notes are persisted on each page version and viewable in the expandable versions list
- Prompt instructions require Claude to always include notes

**Self-Healing Error Handling**
- Iframe catches runtime errors, syntax errors, fetch errors, and unhandled rejections
- Error panel shows at the bottom of the page with error details
- "Auto-fix" button sends the error context back to Claude for automatic code repair
- 3-attempt retry cap — after exhaustion, user can "Send Report to Admin"
- Admin panel shows all reported errors with full forensic detail (error type, message, stack trace, failed URL, HTTP status, response body)
- Admins can mark errors as resolved; unresolved error count shown in admin nav

**Branding & White-Labeling**
- Admin "Branding" section for full visual customization:
  - Color scheme: primary, secondary, neutral, mood, background, surface, text, text_secondary
  - Typography: heading font, body font (Google Fonts supported)
  - UI controls: border radius (sharp/medium/rounded/pill), density, shadow style
  - Logo and icon upload (stored as base64 data URLs)
- URL scraper: paste a URL and Claude extracts colors, fonts, and brand identity automatically
- Brand settings injected as CSS custom properties into all pages (internal, public, and admin)
- AI capability context includes branding so generated pages match the brand out of the box
- App name customization for white-label deployments

**Websites & Public Pages**
- Pages can have purpose: 'internal' (default), 'web_page' (public), or 'widget' (embed only)
- Websites table maps domains to branding and default embeds
- Public pages served at configurable paths (e.g. `/about`, `/services`, empty for home)
- Public page rendering via `public.html` — fetches page by domain + path, injects branding and embeds
- Favicon support per page or from branding fallback

**Embed & Widget System**
- Pages with `purpose = 'widget'` can be embedded into other pages
- Embeds configured per page: `[{page_id, placement}]` with placements: header, footer, sidebar, content
- Websites can have `default_embeds` applied to all pages on that domain
- Widget code injected as global React functions in the iframe before the main page loads

**Navigation Contract — `window.Conjure.router`**
The shell injects a router into every page and embed iframe. Page code and embed
code MUST use this router for in-page navigation. Never touch `window.location.hash`
directly, never hide/show sibling embeds from your own code — the shell is the
only router.

API:
- `Conjure.router.go(name)` — navigate to a route. Routes are slash-separated
  strings (e.g. `"home"`, `"about"`, `"whiteboard/abc-123-uuid"`).
- `Conjure.router.current()` — returns the current route string.
- `Conjure.router.params()` — returns an object of params extracted from a
  matched parameterized route (see below).
- `Conjure.router.onChange(fn)` — subscribe; `fn(route, params)` is called on
  every route change. Returns an unsubscribe function.
- `Conjure.router.register(name, element)` — register a DOM element to be
  shown only when its route is active. Used by routed embeds, but page code
  can also call it directly to declare in-page views.

Declarative click triggers — any element with `data-conjure-route="name"`
navigates to that route on click automatically. No JavaScript needed:
```html
<a data-conjure-route="services">Services</a>
<button data-conjure-route="whiteboard/abc-123">Open whiteboard</button>
```

Parameterized routes — register a view with a `:param` segment to capture
dynamic values:
```js
// In a whiteboard editor embed:
Conjure.router.register('whiteboard/:id', myRootEl);
Conjure.router.onChange(function(route, params) {
  if (params.id) loadWhiteboard(params.id);
});
```
Then `Conjure.router.go('whiteboard/abc-123-uuid')` shows the editor and
exposes `params().id === 'abc-123-uuid'`.

Special routes: an empty route (`''`) shows views registered as `'home'`.

**Media Library**
- Upload images via admin or user interface (2MB max, stored as base64 data URLs)
- Public serving at `/media/{id}` with 24-hour cache headers
- Available media injected into AI capability context so generated pages can reference uploaded images
- Used for logos, hero images, team photos, etc.

**Page Settings Drawer**
- Tabbed settings panel accessible from any page:
  - **Settings**: purpose, target audience, internal path, public path, favicon, description
  - **Data**: shows active data connections for this page, allows adding more
  - **Embeds**: configure embedded widgets and their placement
  - **Media**: browse and copy media URLs
  - **Versions**: expandable version history with prompts, AI notes, and restore
  - **Annotations**: view and manage annotation fields on this page's data tables
  - **Prompt**: debug view of the full system prompt sent to Claude

**Claude API Response Shape**
Each Claude generation returns a single JSON object:
```json
{
  "code": "...",
  "nav_path": "inquiries/my-queue",
  "title": "My Inquiry Queue",
  "version_label": "Initial inquiry dashboard",
  "notes": "Built a tabbed view with..."
}
```

## Tech Stack
- Frontend: React / Tailwind CSS (CDN-loaded, no build step)
- Backend: Python / FastAPI / REST
- Database: PostgreSQL (asyncpg, raw SQL — no ORM)
- AI: Anthropic Claude (via AWS Bedrock)
- Auth: JWT + SAML SSO
- Deployment: Single Docker container on AWS (EnvisionData account)
- Dependencies managed via Poetry

## The Core Value Proposition

Enterprise software development is too slow, too expensive, always out of date, and consistently misses what users actually need. The result is shadow IT — business users solving their own problems outside IT governance (Airtable, FileMaker, personal SaaS tools, rogue spreadsheets with live data).

Conjure doesn't go around IT. It gives IT the tools to finally say yes.

IT owns the platform, controls data access, enforces permissions, and maintains governance. Business users get the interfaces they actually need, built in minutes, adapting to how they individually work. No dev cycle. No budget negotiation. No six-month wait.

## Key Selling Points
- **Eliminates shadow IT** by making governed self-service possible
- **IT is the hero**, not the casualty — they own the platform and the permissions model
- **Spreadsheet killer** — upload a CSV/XLSX and get a full interactive application in seconds, far better than any spreadsheet
- **Visual prompts** — upload wireframes, mockups, or screenshots and the AI builds them
- **Annotations on anything** — users add their own writable columns to any data source, including read-only ones
- **Connects to anything** — Postgres, REST APIs, AWS services, Python scripts. If you can write a function that returns data, Conjure can serve it.
- **Self-healing** — pages automatically attempt to fix their own runtime errors before bothering anyone
- **White-label ready** — full branding customization with URL scraping for instant brand detection
- **Publishing model** — designers build, consumers use. Role-based page distribution with group or private annotations.
- **Sandbox rendering** — users see applications, never code. No "non-developers will break things" objection.
- **Focused AI context** — pages track which data sources they use, making generation faster and more accurate
- **Public websites** — build customer-facing web pages on the same platform, same data, same brand
- **Horizontally applicable** — every enterprise with data and users who need it

## Ethical Foundation
- Anti-surveillance language baked into contracts by design
- Built on Anthropic/Claude intentionally — values alignment with Anthropic's refusal to enable mass surveillance or autonomous weapons
- Designed to empower humans to do their jobs better, not to extract data about them

## Business Context
- Jim McNeely is the solo founder/architect at EnvisionData
- All features are built and working — platform is demo-ready and approaching first sales
- Built using Claude — the product is its own proof of concept
- Go-to-market: white-glove onboarding, one database per customer, QuickBooks for billing initially
- Customers point DNS at EnvisionData's nameservers (or subdomain delegation) — no customer-managed DNS
- High-traffic customers get dedicated ECS service behind a load balancer
- Module strategy: demo schemas (project manager, call center, CRM) becoming purchasable pre-built modules that share the same user/role/permission infrastructure
- First customer case study: a 3D resin printing business needing storefront, order management, customer portal, and admin — all four tiers on one platform
- envisiondata.com public website will be rebuilt using Conjure itself as a live showcase

## Demo Data Sources
- **Call Center DB** (PostgreSQL): agents, customers, inquiries — captures the IT governance story with sensitive customer data
- **JSONPlaceholder** (REST API): posts, users, comments, todos — demonstrates API connectivity
- **AWS Bedrock** (AWS): foundation models — demonstrates cloud service integration
- **Infrastructure Inventory** (Python Script): load balancers aggregated from multiple sources — demonstrates the script handler
- **Projects** (PostgreSQL): projects, items, contacts, comments, statuses — the project manager the team actually uses
- **CRM Demo** (PostgreSQL): companies, contacts, deals, deal_stages, activities — sales pipeline management
- **Uploads** (System): user-uploaded spreadsheets stored as real Postgres tables
