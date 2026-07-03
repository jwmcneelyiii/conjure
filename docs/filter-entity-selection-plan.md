# Filters, entity selection, and child auto-scope — scoped plan

**STATUS 2026-07-03: steps 1–6 implemented on branch
`filter_entity_selection`** (schema + validator, FilterBar record mode,
child auto-scope, kanban columnsSource, inspector controls + wiring
summary, AI prompts, renderer tests). Still open: deep-link URL param
(step 7), explicit inspector pick for ambiguous FK paths (today they
just don't wire, with a warning in the FilterBar settings summary), and
a selection store for public.html (record selectors silently no-op on
public pages — all consumers guard on window.Conjure.selection).

Drafted 2026-07-03. Finishes the second half of the page-data-context
model agreed 2026-06-14 (see
[canvas-ai-enforcement-wip.md](canvas-ai-enforcement-wip.md#L77) — the
"everything auto-binds from page context" half). Motivating bug: a
FilterBar on `projects.name` cannot scope a Tasks kanban whose columns
come from `project_statuses`, even though both tables are one FK hop
from `projects` in the catalog.

## Diagnosis (verified 2026-07-03)

- FilterBar publishes on the bus with **exact-table matching**
  (`wireframe_render.py` publish ~3489, subscribe ~447). Cross-table
  filters are unrepresentable at every layer: schema, canvas UI, runtime.
- Kanban columns are just distinct `groupBy` values **present in the
  filtered rows** — empty columns vanish; columns-from-another-table is
  unrepresentable.
- The `page_data_context` branch merged (selection store, mail-merge
  tokens, slash picker) but child-table auto-filter survives only as a
  build-AI prompt instruction (`router.py:304-310`) and an unconsumed
  `schema_catalog` docstring in the deterministic renderer
  (`wireframe_render.py:219`). FilterBar was never integrated with the
  selection store.

## The model

The page's connection(s) + the catalog's FK web ARE the page data
context. A filter over a parent entity is an **entity selector**: it
writes the chosen row into the page-wide selection store
(`Conjure.selection`), and every component whose table is one FK hop
from that entity auto-scopes. Filter and kanban never talk to each
other — both talk to the hub. No two-hop traversal; each spoke is one
hop (`tasks.project_id → projects.id`,
`project_statuses.project_id → projects.id`).

## Schema changes (wireframe.py)

`FilterField` gains two fields (defaults preserve existing pages):

- `emit: 'value' | 'record'` (default `'value'`)
  - `value` — today's semantics. Dropdown lists **distinct values of the
    column**; match is a column-value comparison on same-table widgets.
  - `record` — entity selector. Dropdown lists **rows of the bound
    table** (label = `field`, value = row id; duplicate labels appear
    twice because they are different records). Picking writes
    `Conjure.selection.set(table, {id, record})`; clearing writes null.
    Requires `type: 'dropdown'`.
- `emptyBehavior: 'all' | 'none'` (default `'all'`)
  - `all` — no selection → widgets show all rows (volcano-data case).
  - `none` — no selection → dependent widgets render a blank
    "pick a …" state (project-kanban case).
  - Forced exception: a widget whose `columnsSource` depends on the
    selected entity is blank-slate regardless (no project → no column
    set exists to render).

Validator: `record` mode requires the bound table in the page catalog
with a usable id; warn (author-visible chip, per the graceful-degradation
convention) when no component on the page has an FK path to the filter's
table — the selector would scope nothing.

## Child auto-scope (deterministic renderer — the real fix)

Implement build-order steps 5–6 from the original doc in
`wireframe_render.py` (and `wireframe_render.js` in lockstep — two
renderers, keep parity):

1. Finally consume `RenderContext.schema_catalog`. At render time, for
   each data widget (Table, CardGrid, Kanban, KPI, Chart, Detail),
   check: does my table have a catalog FK to a table that has a
   record-emit selector (or selection-writing list) on this page?
2. If exactly one FK path: emit a subscription to that table's selection
   with the join column baked in. Postgres → server-side
   `?where=<fk>:eq:<id>` refetch; non-postgres → client-side filter.
3. If multiple FK paths to the same hub (e.g. `assigned_to` and
   `created_by` both → users): do NOT guess. Leave unwired, surface in
   the inspector as a required pick. Fail visibly.
4. If no FK path: unwired, author-visible canvas chip
   ("no Project→Task relationship found; showing all rows"), hidden in
   the rendered page.
5. Empty selection honors the filter's `emptyBehavior`.

Inspector shows all derived wiring: "Scoped by: Project filter (via
project_id)" with detach. No mystery components.

## Kanban `columnsSource`

New optional binding on `KanbanComponent`:

- `columnsSource: SourceRef` + `columnsLabelField` + `columnsKeyField`
  (+ optional `columnsOrderField`).
- Columns = rows of `columnsSource`, scoped by the same hub selection
  (one hop), stable order, **empty columns render** — you can drag a
  task into "Done" when nothing is Done yet.
- Card grouping matches `row[groupBy]` against `columnsKeyField`.
- Absent `columnsSource` → today's distinct-values behavior unchanged.

## AI + tooling parity (same PR, not follow-ups)

- Canvas-creation AI schema/prompt: may emit `emit`, `emptyBehavior`,
  `columnsSource` — AI emit = human-canvas parity, and only what the
  inspector exposes.
- Build-AI PAGE_CONTRACT: replace the prose-only auto-filter instruction
  with the deterministic behavior description (the renderer owns it now;
  the AI must not invent filter clauses).
- Validator coverage per above.
- Playwright sweep: add a projects/statuses/tasks fixture page covering
  record-emit filter → kanban rescope, empty-column render, blank-slate
  vs show-all, and the ambiguous-FK inspector pick.

## Deep-linking (small, last)

Record-emit selection participates in the within-page URL convention:
runtime writes `?<table>=<id>` on selection, reads it on mount
(bookmark/share/refresh restores the board). Runtime owns the URL↔state
mapping; AI never writes routing strings. The build-AI prompt already
contemplates the inbound case (`router.py:301-303`).

## Sequencing

1. Schema + validator (`emit`, `emptyBehavior`) — inert on its own.
2. FilterBar record mode in both renderers (writes selection; value
   mode keeps the legacy bus for existing pages).
3. Child auto-scope in both renderers (consume `schema_catalog`).
4. Kanban `columnsSource`.
5. Inspector wiring display + ambiguity pick + canvas chips.
6. AI prompt/schema updates + Playwright fixture.
7. Deep-link param.

Steps 1–3 fix the motivating bug; 4 fixes kanban columns properly;
5–7 make it authorable, enforceable, and shareable.
