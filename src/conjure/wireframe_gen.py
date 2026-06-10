"""Prose → WireframeDoc generation.

Single entry point: `generate_wireframe_from_prose`. Takes a page's schema
slice + the user's prose (and optionally the existing wireframe to amend),
hits Bedrock with the WireframeDoc Pydantic schema as a tool definition,
validates the returned doc against the schema slice's catalog, and retries
once if bindings don't resolve.
"""

import json
from typing import Optional

from src.conjure.wireframe import (
    WireframeDoc,
    validate_wireframe_doc,
    ValidationResult,
)


# ── Tool schema (Pydantic-derived, with OpenAPI extensions stripped) ────────

def _strip_discriminator(node):
    """Remove `discriminator` blocks (OpenAPI extension) so the schema is
    plain JSON Schema. Pydantic emits both `discriminator` and `oneOf`; the
    `oneOf` carries the actual variant info, the `discriminator` is hint-only
    and not part of vanilla JSON Schema."""
    if isinstance(node, dict):
        node.pop("discriminator", None)
        for v in node.values():
            _strip_discriminator(v)
    elif isinstance(node, list):
        for v in node:
            _strip_discriminator(v)
    return node


_WIREFRAME_TOOL_SCHEMA = _strip_discriminator(WireframeDoc.model_json_schema())

WIREFRAME_TOOL = {
    "name": "emit_wireframe",
    "description": (
        "Emit the complete WireframeDoc for the page. Do not return prose; "
        "only call this tool with the structured wireframe."
    ),
    "input_schema": _WIREFRAME_TOOL_SCHEMA,
}


# ── Catalog lookup builder ──────────────────────────────────────────────────

def build_catalog_lookup(schema_data: dict):
    """Convert the /pages/{id}/schema response into the CatalogLookup callable
    the validator expects: (connection_id, 'schema.table') -> dict | None.

    Returned dicts hold:
      fields: set[str]              — bare column names visible to the user
      joins:  dict[label, dict]     — { right_table: 'schema.table',
                                        fields: set[str] } per relation label
    """
    # per-connection table index: (conn_id, qualified) -> {fields, joins?}
    index: dict[tuple[str, str], dict] = {}

    for conn in schema_data.get("connections", []):
        conn_id = str(conn["id"])
        # First pass: populate fields per table.
        for sch in conn.get("schemas", []):
            for tbl in sch.get("tables", []):
                qualified = tbl.get("qualified") or f"{sch['name']}.{tbl['name']}"
                index[(conn_id, qualified)] = {
                    "fields": {f["name"] for f in tbl.get("fields", [])},
                    "joins": {},
                }
        # Second pass: attach joins to their left table; resolve right-side
        # field set from the index we just built.
        for j in conn.get("joins", []):
            left = (conn_id, j["left_table"])
            right = (conn_id, j["right_table"])
            if left not in index or right not in index:
                continue
            index[left]["joins"][j["label"]] = {
                "right_table": j["right_table"],
                "fields": set(index[right]["fields"]),
            }

    def lookup(connection_id: str, qualified_table: str) -> Optional[dict]:
        return index.get((str(connection_id), qualified_table))

    return lookup


# ── System prompt ───────────────────────────────────────────────────────────

# The instructions are intentionally lean. The Pydantic tool schema enforces
# shape; this prompt only conveys what the schema can't: WHEN to use which
# component, binding semantics, and the project's policies on annotations
# and modals.

SYSTEM_INSTRUCTIONS = """\
You design a Conjure page by emitting a structured WireframeDoc through the
`emit_wireframe` tool. The wireframe is the page's *intent* — composition,
data bindings, actions. It is NOT rendered React; visual polish (colors,
spacing, hover states, etc.) is handled by a separate render step. Focus on
WHAT the page contains and HOW the data is bound, not how it should look.

GRAMMAR
- A WireframeDoc has `layout: Section[]` and `modals: ModalComponent[]`.
- A Section holds Components placed on a 24-column × 24-row grid via each
  component's `gridLayout` (col, row, colSpan, rowSpan). Both col and row
  are 1-indexed; col+colSpan must be ≤ 25, row+rowSpan ≤ 25. Lay components
  out cleanly without overlap. The 24×24 grid is the ONLY layout primitive
  — do not try to compose layout by stacking sections or packing widgets
  into oversized containers.
- Every node (Section, Component, Modal, Tab) needs a unique `id` string —
  short kebab-case is fine (e.g. "section-deals", "table-deals").
- Every Section, Component, and Modal carries an optional `notes` string —
  free-text behavior/styling instructions a human author would attach to
  that specific node ("turn green when checked", "filter to rows where
  status='open'", "fade in on mount", "right-align the value when
  numeric"). When the user's prose carries intent that doesn't fit the
  structured schema fields, capture it as a short, focused note on the
  exact node it applies to. Do NOT use notes for things the schema
  already expresses (placement, source, mode, action type, etc.) — keep
  notes for the gray-area behavior/styling specifics that the build-time
  AI honors when rendering the component.

SECTIONS — when to use one, when to use many
Default to a SINGLE section per page that holds the entire layout. Sections
are NOT generic layout containers; they exist to support within-page
navigation (one logical "screen" of the page swaps to another without
crossing page boundaries).

Use MULTIPLE sections ONLY when the request describes a list→detail
drill-down — clicking a row in a list view should swap the visible content
to show that row's detail. The standard shape:
  - "list" section: `name: "list"`, `default: true`, holds a Table or
    CardGrid whose row action drills into the detail section.
  - "detail" section: `name: "detail"`, `key_field: "id"` (or whichever
    column identifies the row), holds a Detail widget bound to the
    selected record.
The runtime drives which section is visible from the URL (e.g.
`/<page>/detail/<row.id>`); both sections share React state.

DO NOT create extra sections to visually group widgets, separate "header"
from "body", divide a dashboard into regions, or split a form into steps.
Stacked sections render as separate mini-grids that compress strangely
and break alignment — use the 24×24 grid for grouping instead.

A Section MAY set `scrollable: true` when the request describes content
that should flow past the viewport — blog post bodies, long articles,
product descriptions, FAQ pages with many entries. Default is fixed-grid
(scrollable: false). DO NOT set scrollable on dashboard, list, or form
sections — fixed-grid is the right model there.

COMPONENT PALETTE — these are the only kinds you may emit
Visual:    text, blockText, image, divider, verticalLine, tabs
Data:      table, cardGrid, kanban, detail, kpi, chart, filterBar
Editing:   input, checkbox, richTextEditor
Actions:   button, iconButton
Escape:    aiPanel (use sparingly — only when no standard component fits)

Do NOT emit any other `kind`. There is no separate "form" kind — Detail
with mode='edit' or mode='create' is the form surface.

DETAIL — design the inner layout
The Detail widget shows ONE record. Modes:
  view   — read-only display
  edit   — editable, prefilled from the existing record
  create — editable, blank record for a new row

Set `layout.components` with components placed on the detail's inner grid
(innerCols = detail.colSpan, innerRows = detail.rowSpan). The inner layout
is composed from the same component palette:
  - text components for headings and field labels
  - input components (mode='plain' / 'dropdownSingle' / 'dropdownMulti')
    for editable fields
  - richTextEditor for rich-text fields like descriptions or article body
  - image with source+field for media fields
  - checkbox for booleans
  - button with detailSubmit / detailCancel / detailDelete actions

The same rule applies to Detail inside a modal.

TABLES — use the row template
Place components inside `rowTemplate.components` for each cell, with
`headerStrip.components` for column labels. Cells are full components
(text, input, iconButton, image, etc.) bound to row fields.

DATA BINDINGS
- Every data widget (table, cardGrid, kanban, detail, kpi, chart, filterBar,
  blockText) carries a `source: { connectionId, table }` reference. Use ONLY
  the connection ids and `schema.table` names listed in the SCHEMA section
  below — never invent one. The `table` value must be the qualified form,
  exactly as shown (e.g. `module_cj_crm.deals`, not bare `deals`).
- Field references inside a widget are bare column names from that widget's
  bound table (e.g. `title`, `value`, `expected_close`).
- One-hop joins are allowed on READ widgets via dotted notation: prefix is
  the relation label from the schema's joins list, suffix is a column on the
  right-side table (e.g. `owner.name` where the table has an `owner` join to
  `module_cj_crm.owners`). Single hop only — `owner.manager.name` is invalid.
- Detail widgets in 'edit' or 'create' mode are write surfaces: their fields
  must NOT use dotted refs. Keep direct columns only on writes.
- Type-match bindings sensibly: numeric columns for KPIs / chart Y-axes,
  date/time columns for chart X-axes, boolean columns for toggles, etc.

DO NOT
- Do NOT invent annotation fields. Use only fields that appear in SCHEMA.
  If the user's request implies a calculated value that isn't a column,
  pick the closest real field or omit it — do not hallucinate columns.
- Do NOT reference tables or connections that aren't in SCHEMA.
- Do NOT emit any text response — only call `emit_wireframe`.
- Do NOT populate `tabletGridLayout`, `mobileGridLayout`, `hiddenOnTablet`,
  or `hiddenOnMobile` on any component — leave them at their defaults
  (None / False). Per-breakpoint layouts are author-managed via the design
  canvas viewport toggle; they are not part of generation.

MODALS
- Create a modal when the layout calls for one (e.g. an inline add/edit
  form opened from a row, a confirmation dialog). Each modal lives in
  `WireframeDoc.modals` with a unique id; buttons trigger it via
  `openModal` or `rowOpenModal` actions targeting that id. A modal's
  components have their own gridLayout on the modal's inner gridCols ×
  gridRows. Don't speculate modals that the request doesn't need.

ACTIONS
- Buttons / IconButtons inside a Table.rowTemplate use row-context actions
  (rowDetail, rowEdit, rowDelete, rowDuplicate, rowToggle, rowOpenModal).
- Buttons inside a Detail in edit mode use detail-context actions
  (detailSubmit, detailCancel, detailDelete).
- Page-level Buttons (outside any rowTemplate or Detail) use page actions
  (navigate, create, openModal, custom).

AMENDING AN EXISTING WIREFRAME
- When the request includes a CURRENT WIREFRAME, return a complete new
  WireframeDoc that incorporates the requested changes. Preserve sections,
  components, ids, and bindings that the request does not address. Only
  modify what the user asked you to modify.

REFERENCE IMAGES (image or PDF attached to the user message)
- When the user attaches a visual reference (mockup, screenshot, sketch,
  PDF wireframe), treat it as the PRIMARY specification of the page's
  composition. Read the image carefully and reproduce its layout
  faithfully: same component types in the same regions, same overall
  structure (e.g. if the image shows a kanban board, emit a `kanban`
  component — do NOT default to a `table`; if it shows cards in a grid,
  emit `cardGrid`; if it shows tabs across the top, emit `tabs`).
- Bind the depicted components to the SCHEMA tables/fields that best
  match the labels and content visible in the image. Pick fields by
  semantic match (a "Status" column → a status-like field; a "Title"
  → a name/title field). Never invent fields not in SCHEMA.
- The image governs structure and component choice. The prose, if any,
  refines or overrides specifics. If the prose and image disagree, the
  prose wins for the parts it addresses.
"""


def _format_schema_for_prompt(schema_data: dict) -> str:
    """Compact, model-friendly rendering of the page's schema slice.
    One block per connection, then per-table field list, then joins."""
    parts = ["SCHEMA — these are the only connections, tables, fields, and"
             " relationships you may reference:\n"]

    for conn in schema_data.get("connections", []):
        parts.append(f"\nConnection: {conn['name']!r}")
        parts.append(f"  connectionId: {conn['id']}")
        parts.append(f"  type: {conn.get('conn_type', '?')}")

        for sch in conn.get("schemas", []):
            for tbl in sch.get("tables", []):
                qualified = tbl.get("qualified") or f"{sch['name']}.{tbl['name']}"
                desc = tbl.get("description")
                perms = tbl.get("permissions", {})
                perm_flags = "/".join(
                    op for op in ("read", "create", "update", "delete") if perms.get(op)
                ) or "none"
                head = f"  table: {qualified}  ({perm_flags})"
                if desc:
                    head += f"  — {desc}"
                parts.append(head)
                if tbl.get("row_key"):
                    parts.append(f"    row_key: {tbl['row_key']}")
                for f in tbl.get("fields", []):
                    fdesc = f" — {f['description']}" if f.get("description") else ""
                    parts.append(f"    {f['name']}: {f.get('data_type', '?')}{fdesc}")

        joins = conn.get("joins", [])
        if joins:
            parts.append(f"  joins (one-hop relationships, usable as dotted refs):")
            for j in joins:
                parts.append(
                    f"    {j['left_table']}.{j['left_column']}"
                    f"  --[{j['label']}]-->  {j['right_table']}.{j['right_column']}"
                )

    return "\n".join(parts)


def build_system_blocks(schema_data: dict) -> list[dict]:
    """Build the cacheable system content blocks.

    Two blocks, both marked cacheable:
      1. Static instructions (component grammar, binding rules, policies)
      2. The page's schema slice (changes only when the catalog changes)

    The dynamic prose (and current wireframe, when amending) goes in the
    user message, AFTER these cached blocks, so cache hits are maximized.
    """
    return [
        {
            "type": "text",
            "text": SYSTEM_INSTRUCTIONS,
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": _format_schema_for_prompt(schema_data),
            "cache_control": {"type": "ephemeral"},
        },
    ]


# ── Generation ──────────────────────────────────────────────────────────────

def _extract_tool_use(msg) -> Optional[dict]:
    """Pull the WireframeDoc dict out of the model's tool_use block."""
    for block in (msg.content or []):
        if getattr(block, "type", None) == "tool_use":
            return block.input
    return None


def _format_validation_errors(result: ValidationResult) -> str:
    return "\n".join(f"  - {e.path}: {e.message}" for e in result.errors)


def _build_user_content(text: str, image: Optional[str]):
    """Build a user message body. With no image, returns the text string
    directly (keeps simple prompts simple). With an image data URL, returns a
    content-block list with the image/document first, text second — matches
    the pattern used by /generate so the model treats the image as primary
    visual context."""
    if not image:
        return text
    parts = image.split(",", 1)
    media_type = parts[0].split(":")[1].split(";")[0] if ":" in parts[0] else "image/png"
    file_data = parts[1] if len(parts) > 1 else parts[0]
    blocks = []
    if media_type == "application/pdf":
        blocks.append({
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": file_data},
        })
    else:
        blocks.append({
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": file_data},
        })
    blocks.append({"type": "text", "text": text})
    return blocks


async def generate_wireframe_from_prose(
    *,
    claude_client,
    model: str,
    schema_data: dict,
    prompt: str,
    existing_wireframe: Optional[dict] = None,
    image: Optional[str] = None,
    pool=None,
    user_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> dict:
    """Generate (or amend) a WireframeDoc from prose.

    Returns:
        {
            "wireframe_doc": <validated dict>,
            "validation": {"ok": bool, "errors": [{path, message}, ...]},
            "model": str,
            "retried": bool,
        }

    Raises HTTPException(502) if the model fails to return a tool_use block,
    or if validation still fails after one retry.
    """
    from fastapi import HTTPException  # local import — avoid module-level dep

    system_blocks = build_system_blocks(schema_data)

    prompt_text = prompt.strip() if prompt.strip() else "Build a wireframe that looks like this design."
    user_parts = []
    if existing_wireframe:
        user_parts.append(
            "CURRENT WIREFRAME (modify per the request below; preserve what isn't addressed):\n"
            f"{json.dumps(existing_wireframe, indent=2)}"
        )
    user_parts.append(f"REQUEST:\n{prompt_text}")
    user_message_text = "\n\n".join(user_parts)

    user_content = _build_user_content(user_message_text, image)

    msg = await claude_client.messages.create(
        model=model,
        max_tokens=16000,
        system=system_blocks,
        tools=[WIREFRAME_TOOL],
        tool_choice={"type": "tool", "name": "emit_wireframe"},
        messages=[{"role": "user", "content": user_content}],
    )
    if pool is not None and user_id is not None:
        try:
            from src import token_usage as _tu
            await _tu.record(pool, user_id, model, msg.usage, page_id=page_id)
        except Exception as _e:
            print(f"[token_usage] wireframe_gen primary record failed: {_e}")

    wireframe = _extract_tool_use(msg)
    if not wireframe:
        raise HTTPException(
            status_code=502,
            detail="AI did not call the emit_wireframe tool. Try rephrasing the prompt.",
        )

    # Validate against the page's allowed connections + catalog.
    allowed_conn_ids = {str(c["id"]) for c in schema_data.get("connections", [])}
    catalog_lookup = build_catalog_lookup(schema_data)
    result = validate_wireframe_doc(wireframe, allowed_conn_ids, catalog_lookup)

    retried = False
    if not result.ok:
        retried = True
        retry_text = (
            f"{user_message_text}\n\n"
            "The previous attempt produced a wireframe with these validation "
            "errors. Emit a new wireframe that fixes them — keep everything "
            "else as-is:\n"
            f"{_format_validation_errors(result)}"
        )
        retry_content = _build_user_content(retry_text, image)
        msg2 = await claude_client.messages.create(
            model=model,
            max_tokens=16000,
            system=system_blocks,
            tools=[WIREFRAME_TOOL],
            tool_choice={"type": "tool", "name": "emit_wireframe"},
            messages=[{"role": "user", "content": retry_content}],
        )
        if pool is not None and user_id is not None:
            try:
                from src import token_usage as _tu
                await _tu.record(pool, user_id, model, msg2.usage, page_id=page_id)
            except Exception as _e:
                print(f"[token_usage] wireframe_gen retry record failed: {_e}")
        wireframe2 = _extract_tool_use(msg2)
        if wireframe2:
            wireframe = wireframe2
            result = validate_wireframe_doc(wireframe, allowed_conn_ids, catalog_lookup)

    return {
        "wireframe_doc": wireframe,
        "validation": result.model_dump(),
        "model": model,
        "retried": retried,
    }


# ── Per-viewport layout pre-fill ────────────────────────────────────────────
# Given a wireframe (designed at desktop), ask Claude to propose per-component
# placement decisions at a narrower viewport (tablet 12-col or mobile 4-col).
# The canvas calls this when the author switches to tablet/mobile and wants
# the AI's first guess as a starting point — they can then drag to adjust.

_VIEWPORT_CONFIG = {
    "mobile": {
        "cols": 4,
        "layout_field": "mobileGridLayout",
        "hidden_field": "hiddenOnMobile",
        "name": "phone (mobile)",
    },
    "tablet": {
        "cols": 12,
        "layout_field": "tabletGridLayout",
        "hidden_field": "hiddenOnTablet",
        "name": "tablet",
    },
}


def _viewport_decisions_tool(viewport: str) -> dict:
    cfg = _VIEWPORT_CONFIG[viewport]
    cols = cfg["cols"]
    return {
        "name": "emit_viewport_layout",
        "description": (
            f"Emit per-component placement decisions for the {cfg['name']} viewport."
        ),
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["decisions"],
            "properties": {
                "decisions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "hidden"],
                        "properties": {
                            "id": {"type": "string"},
                            "hidden": {"type": "boolean"},
                            "layout": {
                                "type": ["object", "null"],
                                "additionalProperties": False,
                                "required": ["col", "row", "colSpan", "rowSpan"],
                                "properties": {
                                    "col":     {"type": "integer", "minimum": 1, "maximum": cols},
                                    "row":     {"type": "integer", "minimum": 1},
                                    "colSpan": {"type": "integer", "minimum": 1, "maximum": cols},
                                    "rowSpan": {"type": "integer", "minimum": 1},
                                },
                            },
                        },
                    },
                },
            },
        },
    }


def _viewport_system_prompt(viewport: str) -> str:
    cfg = _VIEWPORT_CONFIG[viewport]
    cols = cfg["cols"]
    return f"""\
You are designing the {cfg['name']}-viewport layout for a Conjure page. The
desktop layout is fixed (24-column × 24-row grid). Decide, for every
component on the page, where it sits on a {cols}-column {cfg['name']} grid
(and whether to hide it entirely on this viewport).

You will be given the page's WireframeDoc as JSON. Return decisions via the
`emit_viewport_layout` tool. ONE decision object per top-level component in
every section. For tab contents, table row templates, detail layouts, and
modal inner grids, also include decisions for their children when they have
a `gridLayout` — even though those nested grids aren't yet viewport-aware in
the runtime, the data is preserved for when they become so.

GRID
- {cols} columns wide. Rows auto-size; place components in reading order
  with their `row` values increasing top-to-bottom. Typical pages produce
  15-40 rows of vertical scroll on a phone.
- `layout.col` is 1..{cols}. `layout.colSpan` is 1..{cols}.
  `col + colSpan - 1 ≤ {cols}`.

PLACEMENT
- Fewer-bigger beats more-smaller. A {cfg['name']} viewport has no budget
  for cramming every desktop widget in. Trying to honor them all produces
  unreadable overlap, 3-line cells, and truncated labels nobody can parse.
- Data widgets (table, chart, detail, cardGrid, kpi, filterBar) go FULL
  WIDTH (`col: 1, colSpan: {cols}`) by default. Side-by-side layouts only
  work for simple paired KPIs (colSpan: {cols // 2} each, 2-4 total).
- Tables are usually the page's main artifact — place them near the TOP
  after any header/KPIs, not at the bottom. Desktop reading-order (header
  → KPIs → chart → table → footer) often puts the table last; on phone
  the table is usually more important than the chart that preceded it on
  desktop, so prefer table-above-chart unless the chart is clearly the
  page's reason to exist.

VISIBILITY — be aggressive
- Default to HIDING components on this viewport unless they earn their
  inclusion. The wrong failure mode is "everything visible but unreadable";
  the right failure mode is "the user sees less but every pixel they see is
  legible." When unsure whether a component is worth its rows on a
  {cfg['name']} screen, set `hidden: true`.
- KEEP visible:
    * The page title / heading
    * One primary KPI (the most important number on the page) if present
    * The page's main data list (one Table or CardGrid)
    * One primary action (top-level button / aiPanel) if the page has one
    * Filters that gate the main data list (single compact row)
- HIDE (`hidden: true`):
    * Decorative dividers, vertical lines, footers, background text
    * Secondary nav strips, breadcrumbs
    * SECONDARY charts when a primary data widget is already on the page —
      keep at most ONE chart on {cfg['name']}; pick the most informative
      and hide the rest.
    * Duplicate / redundant widgets (two KPIs of the same metric, two
      charts of the same dataset, side-by-side widgets repeating data)
    * Any widget you would otherwise place at colSpan 1-2 (out of {cols})
      to fit beside another — at that width there's no meaningful content;
      hide it instead of squeezing it.

TABLE COLUMN TRIAGE
A {cols}-column grid fits at most ONE identifier column plus, optionally,
one icon-sized action column inside a table row. Apply triage to both
`headerStrip.components` and `rowTemplate.components`:
- KEEP one IDENTIFIER cell: whichever column lets the user recognize the
  row (title, name, label). When there's no obvious identifier, keep the
  leftmost non-action cell.
- KEEP one ACTION cell — a row-level open/view iconButton or button that
  navigates to the record detail — IF the table has one.
- HIDE (`hidden: true`) every other cell in both headerStrip and
  rowTemplate.
- Long-text columns (summary, description, body, notes) are NEVER worth
  showing on {cfg['name']}: they wrap to 4-6 lines and bury the row.
  Hide them. The identifier column doubles as the link to the detail view
  where the long text lives.
- PAIR header and row cells: if you hide the rowTemplate cell at column N,
  hide the matching headerStrip cell at column N too. Labels and cells
  must stay in sync.

READING ORDER
- Top of page first (header / title / nav), then primary data widget,
  then secondary widgets, then footer/decorative.
- Header strips with title+actions: stack the title above the actions on
  narrow viewports (title at row 1, action buttons just below).
- Side-by-side desktop widgets (chart + cards, two charts, etc.) become
  vertical — pick the more important one to appear first.

OUTPUT
- Call `emit_viewport_layout` with `decisions: [{{id, hidden, layout}}, ...]`.
- Cover EVERY component you can see in the wireframe — missing decisions
  cause the canvas to auto-flow that component (acceptable but less
  curated).
- Do NOT modify anything else about the wireframe. You are not redesigning
  the page; you are choosing where existing components sit on a narrower
  grid.
"""


def _collect_all_component_ids(doc: dict) -> set:
    """Walk the wireframe and collect every component id (top-level + nested
    inside tabs, detail layouts, table row templates / header strips, modals)
    so the endpoint can validate that the AI returned decisions matching
    actual components."""
    ids = set()

    def walk(components):
        for c in components or []:
            cid = c.get("id")
            if cid:
                ids.add(cid)
            # Nested containers.
            if c.get("kind") == "tabs":
                for t in c.get("tabs", []):
                    walk(t.get("components"))
            if c.get("kind") == "detail":
                layout = c.get("layout") or {}
                walk(layout.get("components"))
            if c.get("kind") == "table":
                walk(((c.get("headerStrip") or {}).get("components")))
                walk(((c.get("rowTemplate") or {}).get("components")))

    for section in doc.get("layout") or []:
        walk(section.get("components"))
    for modal in doc.get("modals") or []:
        walk(modal.get("components"))
    return ids


async def generate_viewport_layout_decisions(
    *,
    claude_client,
    model: str,
    wireframe_doc: dict,
    viewport: str,
    pool=None,
    user_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> list[dict]:
    """Generate per-component placement decisions for a non-desktop viewport.

    Returns a list of decisions: [{id, hidden, layout: {col,row,colSpan,rowSpan} | null}, ...]
    The caller maps these onto the active wireframe (writing layout into
    mobileGridLayout / tabletGridLayout and hidden into hiddenOnMobile /
    hiddenOnTablet) and triggers a save via the normal wireframe save path.

    Raises HTTPException(502) if Claude fails to call the tool. Decisions
    referencing component ids not in the wireframe are silently dropped (the
    AI sometimes hallucinates ids; better to skip than to crash).
    """
    from fastapi import HTTPException

    if viewport not in _VIEWPORT_CONFIG:
        raise HTTPException(status_code=400, detail=f"Unsupported viewport: {viewport}")

    system_text = _viewport_system_prompt(viewport)
    tool = _viewport_decisions_tool(viewport)

    user_message = (
        "Here is the page's WireframeDoc. Emit placement decisions for every "
        "component you can see.\n\n"
        f"{json.dumps(wireframe_doc, indent=2)}"
    )

    msg = await claude_client.messages.create(
        model=model,
        max_tokens=8000,
        system=[{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
        tools=[tool],
        tool_choice={"type": "tool", "name": "emit_viewport_layout"},
        messages=[{"role": "user", "content": user_message}],
    )
    if pool is not None and user_id is not None:
        try:
            from src import token_usage as _tu
            await _tu.record(pool, user_id, model, msg.usage, page_id=page_id)
        except Exception as _e:
            print(f"[token_usage] viewport_layout record failed: {_e}")

    decisions = None
    for block in (msg.content or []):
        if getattr(block, "type", None) == "tool_use":
            decisions = (block.input or {}).get("decisions")
            break
    if decisions is None:
        raise HTTPException(
            status_code=502,
            detail="AI did not call the emit_viewport_layout tool. Retry.",
        )

    # Drop decisions whose ids aren't in the wireframe (AI hallucination).
    valid_ids = _collect_all_component_ids(wireframe_doc)
    cleaned = [d for d in decisions if d.get("id") in valid_ids]
    return cleaned
