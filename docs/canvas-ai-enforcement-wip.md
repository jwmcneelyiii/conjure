# Canvas-creation AI enforcement — status + handoff

Started 2026-06-13. Substantial work shipped 2026-06-14. The enforcement
phase is done; the data-context phase is the next coherent unit of work
and is deferred to its own branch.

---

## What shipped (2026-06-13 → 2026-06-14)

All changes are on the current branch, untested in production but
verified to import cleanly and Pydantic enforcement is working in the
unit-style smoke tests.

### Enforcement layer — server side
- **AI tool schema stripped** of fields the canvas inspector doesn't
  expose: `tabletGridLayout`, `mobileGridLayout`, `hiddenOnTablet`,
  `hiddenOnMobile` (all components), `Input.readOnly`,
  `AIPanel.image_url`, container-level `notes` (Section, Modal, Tabs),
  and table internals (`TableHeaderStrip.cols`, `TableRowTemplate.cols`,
  `TableRowTemplate.rows`, `TableRowTemplate.rowHeightPx`).
  Implementation: `_strip_forbidden_fields` + `_strip_forbidden_defs` in
  [src/conjure/wireframe_gen.py](../src/conjure/wireframe_gen.py).
- **GridLayout structurally bounded**: `Field(ge=1, le=24)` on col, row,
  colSpan, rowSpan, plus a `model_validator` that rejects
  `col+colSpan>25` or `row+rowSpan>25` at Pydantic construction. See
  [src/conjure/wireframe.py:41-66](../src/conjure/wireframe.py#L41).
- **Canvas-creation flow hard-rejects** on schema-violation. After the
  one retry, raises `HTTPException(502, detail={error, message, errors:
  [...], retried})`. The streaming wrapper surfaces it cleanly as
  `{"error": ..., "wireframe_doc": null}` → canvas error UX.
- **PUT /wireframe-doc and POST /save-design now run shape validation**
  via `_validate_wireframe_shape` in
  [src/conjure/router.py](../src/conjure/router.py). 422 on shape
  failure with per-path error list.
- **Viewport flow's `id` field is a closed enum** of actual component
  IDs in the current wireframe; hallucinations hard-reject 502 instead
  of being silently dropped.
- **Redundant DO NOT lines removed** from SYSTEM_INSTRUCTIONS.

### Inspector adds — UI side
- **Image.alt** text input (placed before background-fill section so
  it's visible in both decorative and input modes).
- **Input.optionsValueField** field-picker (next to the existing
  optionsLabelField picker).

### Hotfixes from Jim's real-world testing (2026-06-14)
- **Prompt teaches inner-grid widths** for `headerStrip` (12×1),
  `rowTemplate` (12×1), `Detail.layout` (detail.colSpan × detail.rowSpan),
  `Modal.components` (gridCols × gridRows), `Tab.components`
  (tabs.colSpan × tabs.rowSpan-1). New "INNER GRIDS" section in
  SYSTEM_INSTRUCTIONS. Was the cause of the 502 Jim hit (AI placing
  cells inside a 12-wide rowTemplate at col=20, colSpan=4).
- **Prompt forbids AI from emitting `{{table.field}}` mail-merge tokens**
  in Text/BlockText until the runtime resolver lands. Was the cause of
  "text components with mystery dynamic data" pages — AI was inserting
  tokens that don't currently resolve, so they rendered as literal text.

### Error UX
- Frontend formats structured error details for `alert()` so
  `[object Object]` no longer appears.
- Catch block ALSO logs the raw structured error object to console (not
  just the wrapped Error) so it's expandable + right-click-copyable in
  DevTools.

---

## DEFERRED to a separate focused branch — the data-context work

The mail-merge feature (`{{table.field}}` tokens in Text/BlockText) and
the "everything auto-binds from page context" model are part of one
coherent feature, and shipping any piece without the others produces a
broken-feature state. Jim explicitly called this out on 2026-06-14:
the data context cleanup is a necessary foundation that affects ALL
design canvas components, not just Text/BlockText.

### The model (agreed in conversation 2026-06-14)

The page already declares its subject via its connection(s):
- Page → connection(s) (already today; no schema change)
- Connection → web of tables + joins (already today; the catalog)
- Each component → picks a table from that web (already today's source
  pattern)
- **NEW**: Selection per entity type is shared across the page. Click a
  row in any Projects-bound list → that record becomes the page-wide
  `selection.projects`. Every component bound to projects reads the same
  slot.
- **NEW**: Tokens like `{{schema.table.field}}` are SELF-DESCRIBING —
  they name the table inline. The runtime parses, looks up the table in
  the connection web, finds the effective record (rowTemplate iteration
  > parent Detail's record > page selection), reads the field. No need
  for Text/BlockText to carry their own `source` field.
- **NEW**: A Detail bound to Projects on a page that has a Projects list
  AUTO-shows the selected project. No row-id plumbing.
- **NEW**: A child Table (e.g., Tasks list on a Projects page)
  AUTO-filters via the catalog's known FK (`tasks.project_id →
  projects.id`).
- Multi-connection pages OK; same-schema collisions don't happen in
  practice (Jim 2026-06-14).
- Multiple lists on a page = filtered views of the same entity (kanban,
  "today's" subset). Selection is still ONE record per entity type
  because a human focuses on one thing at a time.
- Truly cross-subject pages = separate pages. If you think you have two
  subjects on one page, you really have two pages.

### Status: PHASE 2 SHIPPED on branch `page_data_context` (2026-06-15)

All Phase 2 work landed in one session: runtime selection store + token
resolver, Build-AI PAGE_CONTRACT updates, canvas-creation AI prompt
allowing tokens again with validator coverage, and the _TokenFieldPicker
UI integrated into both Text and BlockText gear popovers. The vestigial
single-bind-field UI in TextSettingsButton was removed (also a 422 trap
under Phase 1's PUT validation — it was writing comp.source to a field
TextComponent's Pydantic doesn't declare).

One bug shipped + patched in-session: _TokenFieldPicker used bare
`useMemo` but the canvas only destructures useState/useEffect/useRef/
useCallback from React at index.html:178. Patched to React.useMemo.

### Shorthand syntax SHIPPED (2026-06-15)

Phase 2 verified on a real Projects page; shorthand layered on the same
day on branch `page_data_context`.

- **Runtime**: `Conjure.renderTokens(text, ctx)` accepts `ctx.parentTable`.
  1- and 2-segment tokens (`{{field}}`, `{{relation.field}}`) resolve
  against it. Full form (3-4 segments) unchanged.
- **Validator**: `_validate_text_tokens` accepts `parent_source` arg;
  shorthand rejected at page level with an actionable error.
  `validate_component` threads `parent_source` through Tabs (pass-through),
  Table.headerStrip + rowTemplate (from `comp.source`), Detail.layout
  (from `comp.source`), Modal (None — its inner Detail re-sets it).
- **Build-AI prompt**: documents both forms, `ctx.parentTable` in the
  context object, when-to-prefer-shorthand guidance, with updated code
  examples for rowTemplate and Detail.layout cases.
- **Canvas-creation AI prompt**: explicit "PREFER SHORTHAND inside data
  containers, USE FULL FORM at page level" with mixed-context examples.
- **Gear-popover picker** (`_TokenFieldPicker`): accepts `parentSource`
  prop. When set, shows a tinted "Fields on `<parent.table>`" section
  expanded at top with shorthand insertion; "Other tables (full form)"
  follows below (parent excluded from that list).
- **Threading**: `parentSource` was already piped from `MockTable` and
  `MockDetail` through `ComponentCard` to children's renderers; just
  added it to the call sites for `_TextSettingsButton` /
  `_BlockTextSettingsButton`.

### Slash-command insertion SHIPPED (2026-06-15)

Author types `/` at a word boundary inside Text or BlockText editor →
floating field picker opens at the caret with auto-focused search +
filter-as-you-type + keyboard nav → pick → token inserted at cursor
position. The gear-popover picker stays as the discoverability and
editing fallback.

In [src/static/index.html](../src/static/index.html):

- **`_buildSlashFieldList(pageSchema, parentSource)`**: flat list of
  every available field as `{token, primary, secondary, group}`. Parent
  table's fields get shorthand `{{field}}` tokens; others get full-form
  `{{schema.table.field}}`. Same logic for one-hop relations.
- **`_SlashCommandPopover`**: portal-rendered floating panel positioned
  at viewport coords. Search input auto-focuses. Filter ranking is
  prefix-on-primary > substring-on-primary > substring-on-secondary.
  ↑/↓/Enter/Escape keyboard, click-outside dismiss, auto-flip-above on
  bottom overflow. Capped at top 30 results.
- **BlockText / Quill** (`_BlockTextQuillEditor`): `text-change`
  listener detects `/` at word boundary, silently deletes it via
  `q.deleteText(idx, 1, 'silent')`, opens popover at `q.getBounds(idx)`.
  On pick: `q.insertText(insertIdx, token, 'user')` +
  `q.setSelection(insertIdx + token.length, 0)`. The `/` never appears
  in saved HTML.
- **MockText / native input**: `onKeyDown` intercepts `/` with
  `e.preventDefault()`. Caret-x computed via canvas-measured text width
  in the input's computed font, accounting for left/right/center
  alignment. On pick: replace saved selection range with token,
  restore focus, place caret after token via
  `setSelectionRange(pos, pos)`.
- **Word-boundary trigger** (`[.,;:!?"'(]` or whitespace or start): URLs
  (`https://`, `path/to/file`) and prose like "and/or" don't accidentally
  trigger.

Both surfaces (slash command + gear popover) call the same `onPick`
callback in their parent. Token resolution semantics are identical.

### Status as of session end

`page_data_context` branch unmerged. Single coherent change set covering
Phase 2 runtime + Build-AI prompts + canvas-creation prompts + validator
+ inspector adds + shorthand syntax + slash command. Verified end-to-end
working on a real Projects page during session.

### Architectural refinements added 2026-06-15

**Named selection slots (forward-compat for comparison views).** Selection
store is modeled as `selection[table][slot] = recordId` from day one, where
`slot` defaults to `"primary"`. In the 99% case everything reads/writes the
default slot and the word "slot" never surfaces in the UI. A future
comparison-view feature (left project / right project on one page) adds an
optional `selectionSlot: str = "primary"` field to list components and
their consumers (Detail, Table, etc.) — additive, no migration. Token
syntax may later get a `:slot` suffix (e.g. `{{projects:left.name}}`) but
we defer that until needed.

The kanban is the reference for what's NOT a slot: kanban columns are
visual splits of ONE selection, not multiple selections. All columns write
to `selection.projects.primary`.

**Catalog completeness is assumed; degraded behavior is graceful.**
`page_data_context` builds on whatever joins the catalog currently has.
Better FK introspection and manual relationship creation are separate
workstreams ([[project_db_relationships_v1]]). When joins are missing:
- Child-table auto-filter (Tasks-on-Projects-page): if no
  `tasks.project_id → projects.id` join exists, the Tasks Table shows
  ALL tasks unfiltered, with an author-visible chip in the canvas chrome
  ("🔗 no Project→Task relationship found; showing all rows"). Hidden
  in the rendered page.
- Dotted mail-merge tokens (`{{tasks.project.name}}`): validator rejects
  at save time if the relation isn't in the catalog. The picker only
  offers relations that exist.
- Detail auto-binding: depends on selection, not relationships —
  unaffected.

### Build order when this branch starts

1. **Page data context model** — formalize page→connections→table-web
   as the universe; ensure all components pull tables from it.
2. **Runtime shared selection state** — page-scoped React state, per
   entity. Selection store with `get(table)` / `set(table, recordId)`.
3. **List components write to selection** — Table, CardGrid, Kanban: on
   row click, set selection for their entity. Also read to highlight
   the selected row.
4. **Mail-merge token resolver** — parse `{{table.field}}` and
   `{{table.relation.field}}`. Walk: rowTemplate row → Detail record →
   page selection. Wire into Text/BlockText render.
5. **Implicit Detail binding** — when `Detail.source` matches the
   page's selected entity, auto-show that record. Removes manual
   row-id wiring on most pages.
6. **Child table auto-filter** — when `Table.source` has a catalog
   join to a page-selected entity, auto-filter rows. Removes manual
   filter wiring on most pages.
7. **Field picker UI** — `{+}` button next to Text inline editor,
   custom Quill toolbar button for BlockText. Popover groups all
   tables in the page's connection web; expandable per table to show
   direct fields + one-hop relations. Picking inserts
   `{{table.field}}` at cursor.
8. **Remove vestigial half-built single-bind-field UI** in
   `_TextSettingsButton` at [index.html:6926-6959](../src/static/index.html#L6926).
   Also drop the unused `comp.source` field handling on TextComponent
   in the Pydantic schema (or keep it for backwards compat if existing
   wireframes have it set).

This whole branch is "the foundation that affects every data binding."
High blast radius (every existing page might subtly change behavior).
Worth a dedicated focused pass.

---

## What did NOT change

- BlockText's existing single-bound-field UI still exists (the
  `source` + `field` dropdown for "show one record's HTML as the whole
  block"). It works in the limited case; the broader mail-merge
  redesign will subsume or clean it up.
- TextComponent still has the half-built single-bind-field UI in its
  gear popover (the regex `^\s*\{\{([\w.]+)\}\}\s*$` matcher). Vestigial
  and produces tokens that don't resolve at runtime, but kept in place
  to avoid further churn until the data-context branch.
- The `_collect_all_component_ids` walker doesn't yet descend into
  the Modal's inner components when building the viewport's enum;
  modals' children aren't part of the viewport-prefill scope today.

---

## Key file references

- Pydantic IR: [src/conjure/wireframe.py](../src/conjure/wireframe.py)
- AI tool + system prompt + gen functions:
  [src/conjure/wireframe_gen.py](../src/conjure/wireframe_gen.py)
- Canvas-creation endpoint:
  [src/conjure/router.py:5014-5091](../src/conjure/router.py#L5014)
- Viewport prefill endpoint:
  [src/conjure/router.py:5093-5148](../src/conjure/router.py#L5093)
- PUT/save shape validation:
  [src/conjure/router.py:4948-5012](../src/conjure/router.py#L4948)
- Frontend inspector + palette:
  [src/static/index.html](../src/static/index.html)
- Inspector adds:
  - Image.alt: [index.html ~9780](../src/static/index.html#L9780)
  - Input.optionsValueField:
    [index.html ~8283](../src/static/index.html#L8283)
- Error UX:
  [index.html ~13508 + 13580](../src/static/index.html#L13508)

---

## Open questions for when the data-context branch starts

1. **Token syntax precision.** `{{schema.table.field}}` is unambiguous
   but verbose. Allow `{{table.field}}` shorthand when unique? Picker
   inserts the shortest unambiguous form?
2. **Initial-load empty state.** On a page with a Projects list but no
   selection yet (just loaded), what does `{{projects.name}}` in a Text
   resolve to? Empty string? Placeholder text? The first record? Hidden?
3. **Cross-component selection coordination.** When multiple lists show
   the same entity (filtered Table + kanban of same Projects), they all
   write to `selection.projects` — clicking in one updates the other.
   Confirm desired behavior and the runtime API for it.
4. **Selection persistence.** Does the selected record survive page
   refresh? If so, via URL (preferred per
   [[project_within_page_url_convention]]) or session state?
