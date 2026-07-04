# Task: deep-link the page-wide record selection

Carryover from the 2026-07-03/04 session that shipped the
filter-entity-selection feature set (see
[filter-entity-selection-plan.md](filter-entity-selection-plan.md) —
everything there through step 6 is in production). This is the deferred
step 7.

## Goal

A record-emit filter selection (e.g. "the selected Project" on a kanban
page) should survive refresh, participate in back/forward, and be
shareable: paste the URL to a colleague and they open the page with that
project already selected and every scoped widget narrowed.

## What already exists (verified working in production)

- **Selection store**: `window.Conjure.selection` —
  `get/set/clear/subscribe`, per-table, slot-aware (default `primary`),
  defined in the iframe shell inside
  [src/static/index.html](../src/static/index.html) (search
  `window.Conjure.selection =`). `set` mirrors to the bus as a `select`
  event for embeds.
- **Record-emit filters** write it: FilterBar fields with
  `emit: 'record'` list the bound table's ROWS; picking calls
  `selection.set(qualified, null, {id, record})`, clearing calls
  `selection.clear(qualified)`. Both renderers
  ([src/static/wireframe_render.js](../src/static/wireframe_render.js)
  `FilterBarCell`, [src/conjure/wireframe_render.py](../src/conjure/wireframe_render.py)
  `_emit_filter_bar`).
- **Widgets already handle late selection**: every scope block reads the
  current selection at mount before subscribing, so a selection restored
  from the URL before/around mount narrows everything correctly. The
  filter dropdown itself also mount-syncs (shows the restored pick).
- **Within-page URL convention** (load-bearing, see memory
  `project_within_page_url_convention`): page = one nav entry; the
  RUNTIME owns URL↔state; the AI never writes routing strings. Existing
  precedent: row clicks do `Conjure.router.go(table + '/' + id)`, detail
  sections resolve the id from `props.subRoute`, and the parent SPA owns
  the real browser URL — the iframe is sandboxed (opaque origin) and
  syncs routes with the parent via postMessage (`conjure:navigate`;
  hash-based, e.g. `/internal/untitled#items/<uuid>`).
- The build-AI contract already describes the inbound case ("URL
  provides an id without a record — bookmark/share/refresh"): see the
  PAGE_CONTRACT rules in [src/conjure/router.py](../src/conjure/router.py)
  (search "bookmark/share/refresh").

## Design decisions to make FIRST (discuss with Jim before coding)

1. **Which selections are URL-worthy.** Recommendation: only hub
   selections (tables with a record-emit filter field on the page) —
   NOT every row-click selection, or URLs churn on every card click and
   the back button becomes noise. `_collect_record_hubs` /
   `collectRecordHubs` already compute exactly this set in both
   renderers.
2. **Encoding.** The hash sub-route grammar is already claimed by
   section/detail routing (`#<section>/...` and `#<table>/<id>`), so a
   bare `#projects/<id>` would collide with the row-click detail route.
   Options: a query-style suffix inside the hash
   (`#items/123?sel.projects=<id>`), a dedicated segment prefix, or a
   real query param on the parent URL. Must round-trip through the
   existing parent↔iframe postMessage route sync — reuse it, don't
   build a second channel.
3. **Precedence on load** when both a detail route and a selection are
   present, and what Clear does to the URL (drop the param, don't push
   history spam — probably `replaceState` for selection changes,
   `pushState` only for navigation).
4. **Multiple hubs** on one page (rare but legal): one param per hub
   table.

## Implementation sketch

- Runtime-owned, in the selection store or a small companion in the
  iframe shell: subscribe to selection changes for hub tables → post the
  encoded selection to the parent (existing route-sync channel) → parent
  updates the URL. On boot, parent passes the initial route/selection in
  (it already passes `__CONJURE_INITIAL_HASH__`); the shell decodes and
  `selection.set`s BEFORE the app mounts, with `record: null` (widgets
  filter by `sel.id`; the filter label needs the record — the FilterBar
  already fetches its rows and mount-syncs by id, so label display works
  without a fetch-by-id).
- Both renderers need NO widget changes (they read selection at mount).
  The work is: shell encode/decode + parent URL sync + FilterBar no-op
  check (it already mount-syncs).
- Python-emitted and JS-rendered pages share the same iframe shell, so
  one shell implementation covers both paths. Public pages
  (public.html) have NO selection store at all — explicitly out of
  scope unless Jim says otherwise (pre-existing gap, noted in the plan
  doc).

## Constraints / house rules

- Runtime owns URL↔state; the AI prompts must not be taught to emit any
  routing strings for this.
- Two renderers stay in lockstep for anything renderer-side.
- Canvas mode never touches the URL.
- Validate nothing new server-side — this is pure client runtime.

## Verification recipe

Playwright harness at `~/Documents/envisiondata/conjure-pw-tools`
(venv + scripts; auth = paste a fresh `conjure_token` cookie value into
`.token`, cookie domain localhost, tokens live 24h). Proven test page:
`/internal/untitled` — kanban of `module_projects.items`, record-emit
projects filter (`emptyBehavior: none`), statuses columns. E2E to prove:
pick project → URL updates; hard reload → board restored scoped + filter
shows the project; Clear → URL param gone; back button → previous
selection. Run the repo tests with `poetry run pytest tests/ -q`
(83 passing before this task); JSX changes are checked by extracting the
`text/babel` block and parsing with the vendored Babel via
`osascript -l JavaScript` (node is broken on this machine — use
`poetry run python`, never bare `python3`).
