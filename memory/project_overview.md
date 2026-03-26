---
name: Conjure Project Overview
description: What Conjure is, the full tech stack, and infrastructure setup
type: project
---

Conjure is an enterprise platform where business users build their own frontend interfaces using natural language prompts. The demo vertical is a call center agent management system.

**Why:** Showcasing how business users can self-serve UI generation without engineering.
**How to apply:** Always design with "no-code business user" as the audience, not developers.

## Stack
- **Backend:** FastAPI + asyncpg (raw SQL, no ORM — Jim explicitly dislikes ORMs)
- **Frontend:** Single-file React 18 + Babel standalone via CDN, served by FastAPI as static file
- **Generated pages:** React.createElement only (no JSX) — iframe has no transpiler, no Babel
- **AI:** AWS Bedrock, AsyncAnthropicBedrock, model `us.anthropic.claude-opus-4-6-v1`
- **AWS credentials:** Named profile `[conjure]` in ~/.aws/credentials, AWS_PROFILE=conjure in .env
- **DB:** PostgreSQL 17 on AWS RDS (us-west-2)
- **Local DB access:** SSH tunnel via EC2 jump host (conjure.db.internal → RDS on port 5432)
- **Dependency mgmt:** poetry

## Databases
- `conjure_demo` — platform tables: users, pages, page_versions
- `callcenter_demo` — demo data: agents, customers, inquiries (separate DB, mirrors real product architecture)

## DB Connection (.env)
```
DATABASE_URL=postgresql://postgres:Josh%23%24%23%24%233304@localhost:5432/conjure_demo
CALLCENTER_DATABASE_URL=postgresql://postgres:Josh%23%24%23%24%233304@localhost:5432/callcenter_demo
AWS_PROFILE=conjure
```
Password is URL-encoded: Josh#$#$#3304 → Josh%23%24%23%24%233304 (asyncpg URL parsing issue with special chars)

## Key Files
- `src/static/index.html` — entire frontend (single file, React, no build step)
- `src/conjure/router.py` — Conjure API endpoints + Claude streaming
- `src/conjure/queries.py` — raw SQL queries
- `src/callcenter/router.py` / `queries.py` — call center data API
- `src/db.py` — two asyncpg connection pools
- `schema.sql` — all table definitions (both DBs)
- `migrate.py` — run migrations directly via asyncpg (use instead of TablePlus)
- `seed.py` — seeds callcenter_demo
- `seed_users.py` — creates Conjure users for each call center agent

## Infrastructure
- RDS PostgreSQL in us-west-2
- EC2 jump host (conjure-db-tunnel in SSH config)
- SSH tunnel must be active for local DB access
- Run server: `poetry run uvicorn src.main:app --reload`
- Run migrations: `poetry run python migrate.py`
