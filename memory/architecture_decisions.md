---
name: Architecture Decisions
description: Key technical decisions made and the reasoning behind them
type: project
---

**No ORM — raw asyncpg SQL only.**
Why: Jim explicitly dislikes ORMs.
How to apply: Never suggest SQLAlchemy, Tortoise, etc. All queries go in queries.py as raw SQL strings.

**nav_path is slash-notation, nav_tree derived dynamically.**
Why: Avoids storing/syncing a separate nav structure. nav_path like "inquiries/my-queue" gives implicit grouping.
How to apply: Never add a nav_items or nav_groups table. Build the tree from pages at render time.

**Generated pages use React.createElement, no JSX.**
Why: The iframe has no transpiler. Babel was removed from the iframe template.
How to apply: System prompt must explicitly forbid JSX syntax, import, export, require, exports. Force React.createElement() and function App() {}.

**Generated pages fetch with absolute URLs.**
Why: Pages run in an iframe loaded from a blob:// URL, so relative paths fail.
How to apply: System prompt enforces `http://127.0.0.1:8000/callcenter/*` absolute URLs.

**Two separate PostgreSQL databases.**
Why: Mirrors real product architecture where Conjure platform data and customer data source are separate.
How to apply: conjure_demo = platform, callcenter_demo = demo data source. Two separate asyncpg pools.

**Claude response must be pure JSON, no preamble.**
Why: Claude sometimes adds conversational text before the JSON, breaking the parser.
How to apply: System prompt says "Your entire response must start with { and end with } — nothing else". Frontend parser also extracts JSON by finding first { and last }.

**use migrate.py instead of TablePlus for schema changes.**
Why: TablePlus ("TableFuck") proved unreliable — appeared to execute queries but didn't.
How to apply: Add migrations to MIGRATIONS list in migrate.py, run `poetry run python migrate.py`.
