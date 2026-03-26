# Conjure — AI Context Prompt

Use this to get up to speed on my product Conjure before we discuss it.

---

## What Conjure Is

Conjure is an enterprise software platform that lets non-developer business users build and customize their own frontend applications on the fly using AI prompts — without ever seeing code. IT retains full governance and data control.

## Core Architecture

**IT Admin Layer**
- IT sets up data sources and assigns permissions
- Data source types:
  - AWS: connection via assumed IAM role (permissions governed entirely by the role)
  - Databases: host, credentials with specific CRUD/DDL permissions, plus a DDL schema definition fed to the AI so it understands the data structure
- Conjure Roles = collections of data sources assigned to users/groups
- User management: simple user list mapped to roles

**User Layer**
- Users interact via natural language AI prompts to create, modify, and customize frontend interfaces using their permitted data sources
- The app adapts organically per user as they prompt — not one app deployed to everyone, but a personalized interface per user
- Each user has a personal metadata persistence layer: they can annotate shared data with their own checkboxes, flags, notes, etc. that only they see — this drives deep retention
- Users can share screens and datasets with: individual users, internal groups, or publicly

**Rendering & Sandbox**
- Code runs in a sandboxed render environment — users see the running application, never the code
- Errors are caught at runtime, fed back to the AI with full context, fixed dynamically, and hot-reloaded — the user experiences no breakage
- Claude has visibility into the error pipeline to diagnose and repair without user intervention

**BI / Analytics (Planned)**
- ClickHouse integration for BI-grade graphics
- Charts and analytics added organically inline within the user's interface — not exported to a separate dashboard

## Tech Stack
- Frontend: React / Tailwind / shadcn/ui
- Backend: Python / FastAPI / GraphQL
- AI: Anthropic Claude (via AWS Bedrock)
- Analytics: ClickHouse (planned)

**shadcn/ui** is used as the UI component library. Components (Button, Dialog, Table, Card, Select, Dropdown, etc.) are copied directly into the codebase as owned source files rather than imported from a package. Claude has strong familiarity with shadcn/ui patterns — generated code should prefer shadcn primitives over rolling raw Tailwind components from scratch. This raises the quality floor of all generated UI and ensures accessible, consistent interfaces.

## Implementation Architecture

**Client-Side Rendering Pipeline**
- All code generation, transpilation, and execution happens in the browser — the server never executes user-generated code
- Claude returns JSX as a string → Babel standalone transpiles it in the browser → output is loaded into a sandboxed iframe via blob URL
- The iframe communicates only with Conjure's own GraphQL endpoint — no arbitrary external calls
- This is the complete render pipeline: no Vite, no Webpack, no build step

**Claude API Proxy**
- Claude calls are the one server-side exception: API keys cannot live in browser code
- FastAPI acts as a secure proxy — authenticates the user, attaches the capability dictionary context, forwards to Claude via AWS Bedrock, streams the response back
- The server ferries the string; it never executes it

**Error Capture & Auto-Repair Loop**
- Four error channels are wired to a single handler: Babel transpile errors, `window.onerror`, React error boundaries, and `unhandledrejection`
- On error: current code + error message + stack trace → Claude API → fixed code → re-transpile → hot-reload
- Hard retry limit (3) with rollback to last-known-good state on failure
- Users never see errors or code — the UI shows a loading state during repair

**Capability Dictionary**
- Each data connection generates a self-describing capability object, not just credentials
- For databases: includes DDL for accessible schemas/tables, admin-authored notes on purpose and field semantics
- Admin notes shape Claude's behavior per-connection as a prompt layer
- As connections are used, Claude can enrich the dictionary with inferred purpose — the connection becomes more useful over time
- Claude reads the dictionary and writes back a plain-language summary of what it understands; admin approves — keeps the dictionary honest

**Versioning**
- Every prompt auto-commits a snapshot silently — no diffs, no confirmations, no code shown to user
- Users can label any version with a plain-language string (equivalent to a git commit message)
- Full code snapshots stored as text blobs in Postgres (TOAST handles compression) — not diffs, not git
- Restore is always a single row fetch regardless of history length
- Unlabeled versions older than 30 days are pruned automatically

```sql
CREATE TABLE screen_versions (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL,
  screen_id   uuid NOT NULL,
  version_num integer NOT NULL,
  code        text NOT NULL,
  prompt      text,
  label       text,
  created_at  timestamptz DEFAULT now()
);
```

**Navigation**
- Nav entries are created automatically as a side effect of screen creation
- Claude returns a suggested nav label and group alongside the generated code in a single JSON response
- Users can rename, reorder, group, and delete nav entries
- Nav state is stored per user in a separate `nav_items` table, independent of screen versions
- After a few prompts the user has a real navigation sidebar — the psychological shift from "chatting with AI" to "I have an application" is a key demo moment

**Claude API Response Shape**
Each Claude generation returns a single JSON object:
```json
{
  "code": "...",
  "nav_label": "Q3 Sales by Region",
  "nav_group": "Sales"
}
```

## The Core Value Proposition

Enterprise software development is too slow, too expensive, always out of date, and consistently misses what users actually need. The result is shadow IT — business users solving their own problems outside IT governance (Airtable, FileMaker, personal SaaS tools, rogue spreadsheets with live data).

Conjure doesn't go around IT. It gives IT the tools to finally say yes.

IT owns the platform, controls data access, enforces permissions, and maintains governance. Business users get the interfaces they actually need, built in minutes, adapting to how they individually work. No dev cycle. No budget negotiation. No six-month wait.

## Key Selling Points
- **Eliminates shadow IT** by making governed self-service possible
- **IT is the hero**, not the casualty — they own the platform and the permissions model
- **Personal metadata layer** creates deep user-level retention
- **Sandbox + auto-repair** removes the "non-developers will break things" objection
- **ClickHouse BI inline** brings analytics into the workflow context, not a separate tool
- **Horizontally applicable** — every enterprise with data and users who need it

## Ethical Foundation
- Anti-surveillance language baked into contracts by design
- Built on Anthropic/Claude intentionally — values alignment with Anthropic's refusal to enable mass surveillance or autonomous weapons
- Designed to empower humans to do their jobs better, not to extract data about them

## Business Context
- Jim is the solo founder, currently at concept/early build stage
- Built using Claude — the product is its own proof of concept
- Initial target: MV Demo — single user, hardcoded data connections, no multi-tenancy — to establish wow factor before seeking funding
- Multi-tenancy architecture is understood and planned but deferred until post-funding
- Go-to-market plan: live demo with a small business, build a working screen in minutes using their real data, pilot for two weeks
- Potential acquirers: Cloudflare, Datadog, CrowdStrike, Cribl
- Seeking a co-founder with enterprise sales/go-to-market background

# Stack & Hosting Decisions (MVP)

## AWS account: EnvisionData (no new account for MVP)
- Backend: FastAPI (Python), serving both API routes and the frontend static file
- Frontend shell: Single index.html using React and Babel standalone via CDN — no Node, no build step, no package.json
- The shell is intentionally minimal: prompt input bar, iframe render target, and a nav mount point. It has no UI opinions of its own.
- The nav sidebar is not a static shell element — it is populated dynamically from Claude's nav_label/nav_group responses, emerging organically as the user builds screens
- Single Docker container deployment (FastAPI serves everything)
- No multi-tenancy for MVP, but the IT admin layer — data source configuration, permissions, Conjure roles — is the first thing built after the core render loop. It is architecturally foundational to the entire product and cannot be deferred far.

# Demo Dataset

- Scenario: Generic customer service call center
- Agents take inbound inquiries, currently a manual/paper-based workflow
- Captures the IT governance story naturally: sensitive customer data, operational stakes, obvious need for structured tooling
- Demo screens: inquiry intake form, agent queue, status dashboard, SLA tracking
- Relatable to virtually any enterprise audience