---
name: Current State
description: What's working in Conjure as of 2026-03-25, and what's planned next
type: project
---

**As of 2026-03-25** — End of session 2.

## Working
- Login (username/password → user session)
- AI suggestions on first login (streaming, clickable)
- AI page generation from natural language prompts (streaming, Claude via Bedrock)
- Generated pages render in iframe using React.createElement (no JSX/transpiler)
- Sidebar nav with slash-notation grouping (e.g. "inquiries / my-queue")
- Right-click context menu: Rename, Move (drag handles), Set as Landing Page, Delete
- Inline rename (Enter/Escape/blur)
- Drag-to-move pages within nav
- Delete with custom confirm modal
- Landing page: ⌂ icon on right side of nav item, persists across logins
- Prompt bar shows "Modifying: [title]" when a page is active
- New Page clears iframe to blank
- Page versioning (page_versions table, snapshot before each overwrite)
- Prompt restored on parse failure so user can retry

## Next Phase: Data Connections
Jim is thinking about UX for this. The concept: Conjure is data-source agnostic. Users should be able to connect their own data sources, not just the hardcoded callcenter_demo. This is the next major feature.

Key questions to think through:
- How does a user register a data source (DB connection string? API URL?)
- How does Conjure learn the schema of a connected source?
- Does the AI get schema context when generating pages for that source?
- Is it one data source per user, or multiple?
- How does the generated page know which data source's API to call?

## Known Gaps / Future Work
- Auto-repair loop (catch iframe errors → Claude → re-render) — not built
- No real auth (passwords stored plaintext) — acceptable for demo
- Fetch URLs hardcoded to 127.0.0.1:8000 in both system prompt and generated pages
