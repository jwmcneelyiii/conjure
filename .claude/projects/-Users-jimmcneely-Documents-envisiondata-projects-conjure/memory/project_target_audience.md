---
name: Target audience for page building
description: Pages are built for a target audience (self or a specific role) using capability intersection logic
type: project
---

Pages now have a target audience set at creation time via `target_type` ('self' or 'role') and `target_role_id`.

When building for a role, the AI capability context uses the INTERSECTION of the creator's and target role's permissions:
- Tables: both must have read access
- Fields: both must have visibility
- Operations: intersection of both, so the target's limits determine what's interactive vs read-only
- The creator's role info is omitted from the prompt; only the target role's description and permissions are shown

**Why:** If a page is built using the creator's full privileges and then published to a role with fewer privileges, the page breaks. Building for the target upfront ensures the AI generates code that works for the audience.

**How to apply:** The "Building for" picker only shows roles the user can publish to. "Everyone" was removed — if someone wants an all-users role, they create one manually. The debug endpoint at `/conjure/debug/capability-context` can verify what the AI sees.
