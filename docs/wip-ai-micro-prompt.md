# WIP — `ai_micro_prompt` branch

Branch state captured 2026-05-10. Two related-but-separable pieces of work
landed on this branch and were parked before either was production-ready.

## What's on the branch

### 1. Server-side aiPanel splice (the "magic trick" — token + time win)

Today the page-level `/generate` AI call sees each aiPanel's compiled
React function in its prompt and is instructed to hoist it verbatim into
the page module. That's pure waste — every iteration burns input tokens
reading code the AI didn't change and output tokens reproducing it.

This branch refactors so the page-level AI **never sees the panel code**.
The server splices it in directly. End-to-end:

- `src/conjure/router.py` new helpers around line ~1850:
  - `_walk_aipanels(wf, visit)` — shared walker
  - `_build_ai_panel_preamble(wf)` — builds the boundary class + every
    panel's function definition, wrapped in sentinel comments
  - `_strip_ai_panel_preamble(code)` — removes the sentinel block from
    saved code before sending it back to the AI on iterative edits
  - `_strip_ai_panel_code_from_wireframe(wf)` — returns a deepcopy with
    `code` removed from each aiPanel and replaced by a `_hasCode`
    boolean flag
- `AI_PANEL_KIND_BLOCK` rewritten — the AI is told it must NOT define
  `AiPanel_*` functions or `_AiPanelBoundary`; it just emits call sites
- `WIREFRAME_PRIMER` aiPanel field-mapping doc updated to reference
  `comp._hasCode` instead of `comp.code`
- `/generate` endpoint:
  - strips the preamble from `existing_code` before adding it as a
    prior user message
  - strips `code` from the wireframe before JSON-dumping into the
    system prompt
  - prepends a freshly built preamble to the stream before Claude's
    tokens start

Sentinel markers (kept stable so future strips work):

```
// __CONJURE_AI_PANEL_PREAMBLE_START__
class _AiPanelBoundary { ... }
function AiPanel_<id>(props) { ... }
// __CONJURE_AI_PANEL_PREAMBLE_END__
```

### 2. `page_versions.created_by` audit column

- New migration: `migrations/platform/016_page_versions_created_by.sql`
  (just `ALTER TABLE page_versions ADD COLUMN IF NOT EXISTS created_by
  uuid;`). **Not yet run on any database.** Refresh introspection after.
- `src/conjure/queries.py` — every `page_versions` INSERT now writes
  `created_by` (4 sites: create_page, clone_page, update_page_code,
  restore_version). All accept an optional `user_id` parameter.
- `src/conjure/router.py` — PUT `/pages/{page_id}` and POST
  `/pages/{page_id}/restore` look up the page and stamp the **page
  owner** uuid as the editor. This is correct for the self-owned-page
  case (everything today). It is NOT correct for shared/published-page
  collaboration if/when that arrives — at that point the actual editor
  uuid must come from an authenticated session, which means the auth
  hardening below is a prerequisite.

## What was tested

- Helpers in isolation via a Python REPL smoke test:
  - `_build_ai_panel_preamble` produces a sentinel-wrapped block with
    the boundary class and only panels that have non-empty code
  - `_strip_ai_panel_code_from_wireframe` removes `code`, sets
    `_hasCode` correctly, leaves the original wireframe untouched
  - `_strip_ai_panel_preamble` round-trips: build → strip yields the
    original body
  - All helpers are no-ops when wireframe is `None` or has no aiPanels
- `from src.conjure import router` imports cleanly

## What was NOT tested

- **No end-to-end test through a live `/generate` request.** The first
  attempt at building a page on this branch hung (canvas spun, nothing
  rendered). The hypothesis was that an inadvertent
  `Depends(require_user)` added to PUT `/pages/{page_id}` was causing
  401s on save (the frontend doesn't send Authorization headers for
  `/pages` writes). The dep was rolled back. **The fix was never
  confirmed.** If the splice path is still broken, the bug is somewhere
  in `/generate` itself, not in the auth dep.

  First thing to do when picking this back up: run the dev server on
  this branch, open a normal page (no aiPanels), click Code, and confirm
  the build completes and saves. If yes, the auth dep was the culprit
  and we move on. If no, dig into `/generate` — likely candidates are
  the `_strip_ai_panel_preamble(page["code"])` call or the
  preamble-yield in the stream wrapper.

## Known transition risk for pre-existing aiPanel pages

Pages built before this branch have inline `_AiPanelBoundary` and
`function AiPanel_*` definitions in their saved code, but **no sentinel
markers**. On the next regen with this branch's code:

- `_strip_ai_panel_preamble` finds no sentinels → leaves the inline
  defs in `existing_code` sent to the AI
- The new `AI_PANEL_KIND_BLOCK` instructs the AI to drop them
- If the AI complies, server prepends a fresh sentinel-wrapped preamble,
  result is clean
- If the AI keeps the inline defs (a real risk — models often preserve
  existing code as a safety default), result has duplicate
  `_AiPanelBoundary` and duplicate `AiPanel_*` declarations →
  page module fails to load

Mitigations to consider before shipping:
- Add a heuristic stripper that detects pre-sentinel inline defs (look
  for `class _AiPanelBoundary` followed by one or more
  `function AiPanel_*` declarations at the top of the module) and
  removes them
- Or: write a one-time migration that finds existing aiPanel pages and
  wraps their inline defs in sentinels
- Or: just don't re-Code any pre-existing aiPanel pages until they're
  rebuilt from scratch (operationally fine if there are few of them)

Count how many existing pages on production actually have aiPanel
components before deciding the mitigation strategy.

## Security gap discovered while doing this work (separate, larger)

The audit attempt surfaced a much bigger issue: `src/conjure/router.py`
has ~22 mutation routes with no auth enforcement. PUT `/pages/{id}`,
POST `/pages`, POST `/pages/{id}/restore`, etc. — anyone with a valid
page UUID can mutate any page. Several routes also accept `user_id`
from the request body without validating it against an authenticated
session, which makes them spoofable.

**This pre-dates the branch** — the routes have been like this since
March 2026 when the front end first went live. `src/admin`, `src/data`,
`src/uploads`, and `src/email` are clean.

Decision: park the security audit as its own kanban item, do it on a
separate branch off `production` after the Vancouver conference
(2026-04-24), before any next paying customer onboards. The audit work
is more important than the splice work and should land first; the
splice branch can rebase on the post-audit `production`.

The audit will also enable a real `created_by` (authenticated editor
uuid, not page-owner fallback) — at which point the audit column on this
branch becomes meaningful.

## Files changed on this branch

```
migrations/platform/016_page_versions_created_by.sql  (new)
src/conjure/queries.py                                (page_versions INSERTs + restore)
src/conjure/router.py                                 (splice helpers, AI_PANEL_KIND_BLOCK,
                                                      WIREFRAME_PRIMER aiPanel doc, /generate)
docs/wip-ai-micro-prompt.md                           (this file)
```

## Pickup checklist for future-you

1. Confirm branch is checked out and dev server points at it.
2. Run migration `016_page_versions_created_by.sql` in Beekeeper.
   Refresh introspection.
3. Test #1: build a normal page (no aiPanels) — confirm it works.
   This is the regression check; if this fails, debug `/generate`
   before doing anything else.
4. Test #2: build a brand-new page with one aiPanel. Verify the saved
   code has the sentinel block at the top and no duplicate
   `AiPanel_*` defs in the AI body.
5. Test #3: iterate on that page. Should be noticeably faster than
   the equivalent build on `production`.
6. Test #4: open a pre-existing aiPanel page (count them first), click
   Code, watch for duplicate identifiers.
7. Decide on the transition-risk mitigation (heuristic stripper vs.
   one-time migration vs. tolerate).
8. Once #3 and #4 are clean, ship.
