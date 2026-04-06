---
name: Module marketplace vision
description: Conjure modules = schema + pre-built page, marketplace of installable apps, module_ prefix convention
type: project
---

Modules are the core product strategy going forward. Each module is a schema (prefixed `module_`) plus a working page/page_version snapshot.

**Provisioning flow:** Admin UI shows `module_%` schemas in source DB, checkboxes to copy schema + page to a target tenant database. Auto-creates schema-scoped connection and catalog.

**Module = schema + page:** Copying just the schema isn't enough — the pre-built frontend app (page version) must travel with it so tenants get a working app immediately, no prompting needed.

**Marketplace vision:** Curate best pages into installable modules. Tenants browse a catalog and click install. Examples: whiteboard, CRM, project management, wiki, wireframing, Slack replacement — each is just a schema + a page.

**Why:** Jim can build working apps in minutes with Conjure. Packaging them as modules turns that into a scalable product catalog. The AI-generated UI is the differentiator — no other platform ships pre-built apps that are also fully customizable via prompts.

**How to apply:** When building provisioning features, always treat schema and page as a unit. The `module_` prefix convention is how the system identifies available modules.
