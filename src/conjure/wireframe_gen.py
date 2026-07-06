"""Prose → WireframeDoc generation.

Single entry point: `generate_wireframe_from_prose`. Takes a page's schema
slice + the user's prose (and optionally the existing wireframe to amend),
hits Bedrock with the COORDINATE-FREE layout-intent schema as a tool
definition (`emit_layout_intent`), compiles the returned intent into a placed
WireframeDoc via src/conjure/layout_intent.py, validates its bindings against
the schema slice's catalog, and retries once if placement or bindings fail.

The AI never emits grid coordinates — placement is owned entirely by the
deterministic compiler, so an overlapping / off-grid / uneditable layout is
unrepresentable rather than merely rejected. See project_layout_intent_compiler.
"""

import json
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from src.conjure.wireframe import (
    WireframeDoc,
    validate_wireframe_doc,
    ValidationResult,
    # Nested types reused by the gen-intent container models.
    SourceRef, TabColors, TriggerEntry,
    # Leaf component types — reused as-is (their coordinate fields are stripped
    # from the tool schema below, so the AI never emits a position).
    TextComponent, BlockTextComponent, ImageComponent, DividerComponent,
    VerticalLineComponent, CardGridComponent, KanbanComponent, KpiComponent,
    ChartComponent, FilterBarComponent, RichTextEditorComponent, AIPanelComponent,
    InputComponent, IconButtonComponent, CheckboxComponent, ButtonComponent,
)
from src.conjure.layout_intent import compile_intent, LayoutError
from src.conjure import grid_spec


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


# Fields the canvas-creation AI must not be able to populate. Stripped from
# the tool schema entirely — the model never sees these keys in its menu, so
# it cannot emit them. Pydantic keeps the fields defined (defaults apply when
# the model omits them), and the runtime/canvas/validator that read them keep
# working unchanged.
#
# The principle: AI tool schema = strict subset of what the canvas inspector
# exposes for human editing. Any field the inspector can't edit, the AI
# can't set.
#
# Responsive layout fields are author-managed via the viewport toggle and
# the separate emit_viewport_layout flow.
# Input.readOnly produces "looks like a label but is actually a bound input"
# confusion — force editable at generation.
# AIPanel.image_url is an internal vision-input field, not author-facing.
# Section/Modal/Tabs `notes` have no inspector affordance — drop from AI menu.
# Table inner-grid fields (headerStrip.cols, rowTemplate.cols/rowHeightPx)
# have no inspector affordance; defaults render correct tables.
# rowTemplate.rows IS authorable (Table settings "Row height", 1–5) so it
# stays in the schema — though table generation normally rides the
# `columns` intent and the compiler owns the strips.
_FORBIDDEN_FIELDS_GLOBAL = {
    # `gridLayout` is the desktop coordinate. Stripped so the AI emits NO
    # position at all — placement is owned entirely by the layout-intent
    # compiler (src/conjure/layout_intent.py). This is what makes an illegal
    # (overlapping / off-grid) layout unrepresentable rather than merely
    # validated-and-rejected. Responsive coords are author-managed via the
    # viewport flow; hidden flags likewise.
    "gridLayout",
    "tabletGridLayout", "mobileGridLayout",
    "hiddenOnTablet", "hiddenOnMobile",
}
_FORBIDDEN_FIELDS_BY_KIND = {
    "aiPanel": {"image_url"},
    "input":   {"readOnly"},
    "section": {"notes"},
    "modal":   {"notes"},
    "tabs":    {"notes"},
}
# For nested objects without a `kind` discriminator (Pydantic emits them as
# named $defs entries). Targeted by definition name.
_FORBIDDEN_FIELDS_BY_DEFNAME = {
    "TableHeaderStrip": {"cols"},
    # `rows` is now authorable (the Table settings "Row height" control
    # exposes 1–5), so the AI may emit it — parity with the inspector.
    # cols/rowHeightPx stay canvas-managed.
    "TableRowTemplate": {"cols", "rowHeightPx"},
}


def _strip_forbidden_fields(node, kind_stack=None):
    """Walk the schema and pop forbidden fields. Tracks the active component
    `kind` const as we descend so per-kind forbids apply only inside their
    own component."""
    if kind_stack is None:
        kind_stack = []
    if isinstance(node, dict):
        local_kind = None
        props = node.get("properties")
        if isinstance(props, dict):
            kind_prop = props.get("kind")
            if isinstance(kind_prop, dict) and isinstance(kind_prop.get("const"), str):
                local_kind = kind_prop["const"]
            if local_kind is not None:
                kind_stack = kind_stack + [local_kind]

            forbidden = set(_FORBIDDEN_FIELDS_GLOBAL)
            for k in kind_stack:
                forbidden |= _FORBIDDEN_FIELDS_BY_KIND.get(k, set())
            for f in forbidden:
                props.pop(f, None)

            req = node.get("required")
            if isinstance(req, list):
                node["required"] = [r for r in req if r not in forbidden]

        for v in node.values():
            _strip_forbidden_fields(v, kind_stack)
    elif isinstance(node, list):
        for v in node:
            _strip_forbidden_fields(v, kind_stack)
    return node


def _strip_forbidden_defs(schema):
    """Strip fields from named $defs entries. Used for nested non-component
    objects (TableHeaderStrip, TableRowTemplate) whose forbidden fields can't
    be detected by kind."""
    defs = schema.get("$defs") or {}
    for defname, forbidden in _FORBIDDEN_FIELDS_BY_DEFNAME.items():
        d = defs.get(defname)
        if not isinstance(d, dict):
            continue
        props = d.get("properties")
        if isinstance(props, dict):
            for f in forbidden:
                props.pop(f, None)
        req = d.get("required")
        if isinstance(req, list):
            d["required"] = [r for r in req if r not in forbidden]
    return schema


_WIREFRAME_TOOL_SCHEMA = _strip_forbidden_defs(
    _strip_forbidden_fields(
        _strip_discriminator(WireframeDoc.model_json_schema())
    )
)

WIREFRAME_TOOL = {
    "name": "emit_wireframe",
    "description": (
        "Emit the complete WireframeDoc for the page. Do not return prose; "
        "only call this tool with the structured wireframe."
    ),
    "input_schema": _WIREFRAME_TOOL_SCHEMA,
}


# ── Layout-intent tool schema (coordinate-free) ─────────────────────────────
#
# The AI emits COORDINATE-FREE intent: ordered sections → rows → cells. There
# is no `gridLayout` anywhere in this schema (stripped via _FORBIDDEN_FIELDS_
# GLOBAL), so an overlapping / off-grid layout is unrepresentable, not merely
# rejected. The layout_intent compiler turns this into a placed WireframeDoc.
#
# Leaf components are reused verbatim from wireframe.py (only their coordinate
# fields are stripped). The four CONTAINER kinds get gen-variants here whose
# inner structure is intent (columns / rows / tabs) instead of pre-placed
# components: the compiler lays each inner grid out against its own dimensions.

class _GenColumn(BaseModel):
    """One table column: a header cell + a row-body cell, paired by position.
    The compiler distributes the 12-col strips across columns by weight."""
    model_config = ConfigDict(extra='forbid')
    weight: int = Field(default=1, ge=1, description="Relative width of this column within the 12-col table strip.")
    header: Optional['_GenComponent'] = Field(default=None, description="Header-cell component (usually a text label).")
    cell: Optional['_GenComponent'] = Field(default=None, description="Row-body template component, bound to a row field.")


class _GenTable(BaseModel):
    """Table, intent form: `columns` instead of pre-placed header/row strips."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['table'] = 'table'
    notes: str = ''
    padding: int = 0
    background: Optional[str] = None
    title: Optional[str] = None
    source: Optional[SourceRef] = None
    rowAction: Optional[Literal['detail', 'edit', 'openModal', 'none']] = None
    rowActionTarget: Optional[str] = None
    triggers: list[TriggerEntry] = []
    columns: list[_GenColumn] = Field(default_factory=list, description="Ordered columns; the compiler places each across the 12-col header/row strips by weight.")


class _GenDetail(BaseModel):
    """Detail, intent form: inner `rows` instead of a pre-placed layout."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['detail'] = 'detail'
    notes: str = ''
    padding: int = 0
    background: Optional[str] = None
    title: Optional[str] = None
    source: Optional[SourceRef] = None
    mode: Literal['view', 'edit', 'create'] = 'view'
    triggers: list[TriggerEntry] = []
    rows: list['_GenRow'] = Field(default_factory=list, description="Inner layout as rows/cells; placed on the detail's own grid (its outer width × height).")


class _GenTab(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Optional[str] = None
    label: str
    rows: list['_GenRow'] = Field(default_factory=list, description="This tab's content as rows/cells, placed on the tab's inner grid.")


class _GenTabs(BaseModel):
    """Tabs, intent form: each tab carries `rows` instead of pre-placed components."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['tabs'] = 'tabs'
    padding: int = 0
    background: Optional[str] = None
    tabStyle: Literal['traditional', 'pills', 'underline'] = 'traditional'
    tabColors: TabColors = Field(default_factory=TabColors)
    triggers: list[TriggerEntry] = []
    tabs: list[_GenTab] = []


# The component a cell may hold: every leaf kind as-is, plus the three in-cell
# container variants. (Modals are page-scoped, declared at the doc level.)
_GenComponent = Annotated[
    Union[
        TextComponent, BlockTextComponent, ImageComponent, DividerComponent,
        VerticalLineComponent, CardGridComponent, KanbanComponent, KpiComponent,
        ChartComponent, FilterBarComponent, RichTextEditorComponent, AIPanelComponent,
        InputComponent, IconButtonComponent, CheckboxComponent, ButtonComponent,
        _GenTable, _GenDetail, _GenTabs,
    ],
    Field(discriminator='kind'),
]


class _GenCell(BaseModel):
    model_config = ConfigDict(extra='forbid')
    weight: int = Field(default=1, ge=1, description="Relative width of this cell within its row.")
    component: Optional[_GenComponent] = Field(default=None, description="A single component in this cell. Set EXACTLY ONE of `component` or `rows`.")
    rowSpan: Optional[int] = Field(default=None, ge=1, le=grid_spec.PAGE_ROWS, description="Explicit height in grid rows, 1 to 24. REQUIRED when `component` is set. A component cannot be taller than the 24-row section grid.")
    rows: Optional[list['_GenRow']] = Field(default=None, description="A nested vertical stack of rows instead of a single component (compound cell). Set EXACTLY ONE of `component` or `rows`.")


class _GenRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cells: list[_GenCell] = Field(default_factory=list, description="Cells split this row left-to-right; widths come from each cell's weight.")


class _GenSection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Optional[str] = None
    title: Optional[str] = None
    name: Optional[str] = None
    default: bool = False
    # No `scrollable`: the canvas doesn't yet render scrollable sections the way
    # the live runtime does (canvas crams into the fixed 24-row grid; live grows
    # + scrolls), so an AI-set scrollable section renders inconsistently and
    # can't be edited. Unsayable until the canvas honors scrollable. The compiler
    # caps non-scrollable sections at 24 rows, so the AI can only produce
    # fixed-grid sections that render identically in canvas and live.
    key_field: Optional[str] = None
    rows: list[_GenRow] = Field(default_factory=list, description="Vertical stack of rows that make up this section.")


class _GenModal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    title: Optional[str] = None
    # No gridCols/gridRows: a modal is a FIXED grid (grid_spec.MODAL_COLS ×
    # MODAL_ROWS). The AI fills the cells a human modal gets; it can't resize it.
    rows: list[_GenRow] = Field(default_factory=list, description="Modal content as rows/cells, placed on the modal's fixed grid. Design to fit; you cannot make the modal bigger.")


class _GenIntentDoc(BaseModel):
    model_config = ConfigDict(extra='forbid')
    brand: Optional[str] = None
    sections: list[_GenSection] = Field(default_factory=list, description="The page's sections, top to bottom.")
    modals: list[_GenModal] = Field(default_factory=list, description="Page-scoped modal surfaces, opened by button / row actions.")


# Resolve the recursive forward refs (component ↔ cell ↔ row, column → component).
for _m in (_GenColumn, _GenDetail, _GenTab, _GenCell, _GenRow):
    _m.model_rebuild()


_INTENT_TOOL_SCHEMA = _strip_forbidden_defs(
    _strip_forbidden_fields(
        _strip_discriminator(_GenIntentDoc.model_json_schema())
    )
)
# Prune orphaned coordinate defs. After gridLayout/tablet/mobile fields are
# stripped from every component, Pydantic still leaves their type defs in
# `$defs` unreferenced. Remove them so the AI's tool schema contains NO
# coordinate-shaped definition at all — truly unsayable, not just unreferenced.
for _orphan in ("GridLayout",):
    (_INTENT_TOOL_SCHEMA.get("$defs") or {}).pop(_orphan, None)

INTENT_TOOL = {
    "name": "emit_layout_intent",
    "description": (
        "Emit the page as coordinate-free layout intent: ordered sections → rows "
        "→ cells. You choose WHAT goes where and how wide/tall (cell weight + "
        "rowSpan); the system computes exact, non-overlapping grid placement. "
        "Do not return prose; only call this tool."
    ),
    "input_schema": _INTENT_TOOL_SCHEMA,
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
You design a Conjure page by emitting coordinate-free LAYOUT INTENT through the
`emit_layout_intent` tool. You describe WHAT the page contains, HOW it's
arranged (as ordered rows and cells), and HOW the data is bound — you do NOT
place anything at grid coordinates. The system computes exact, non-overlapping
placement from your intent. Visual polish (colors, spacing, hover states) is a
separate render step. Focus on composition and data binding.

LAYOUT GRAMMAR — rows and cells, never coordinates
- The page is `sections: Section[]` plus page-scoped `modals: Modal[]`.
- A Section is an ordered list of `rows`. Rows stack top-to-bottom.
- A Row is an ordered list of `cells`. Cells split the row left-to-right.
- A Cell sets EXACTLY ONE of:
    • `component` — a single component, PLUS `rowSpan` (its height in grid
      rows; REQUIRED) and optional `weight` (its relative width in the row).
    • `rows` — a nested vertical stack of rows, for compound areas (e.g. a
      narrow left column of stacked widgets beside a tall one). No rowSpan.
- WIDTH is relative `weight`: a row of three weight-1 cells = equal thirds;
  weights 2,1,1 = 50% / 25% / 25%. The system fills the row's full width
  exactly — no gaps. HEIGHT is the explicit `rowSpan` you give each component
  (how many grid rows tall: a heading ~2, a KPI ~4, a filter bar ~1-2, a table
  or chart ~8-12). Bigger numbers = taller.
- You CANNOT overlap, leave gaps, or place anything off-grid — those states are
  unrepresentable here. Just describe the arrangement; placement is automatic.
- Every node (Section, component, Modal) needs a unique `id` string — short
  kebab-case is fine (e.g. "deals-table", "edit-modal").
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

- Every Component carries an optional `padding: int` (px, default 0).
  Symmetric inset of the pane inside its grid cell — the pane itself
  shrinks, revealing the page background as a gutter around it. Cells
  touch their grid neighbors at padding 0; bump it (typically 8 / 12 /
  16) when a component reads as a card-style container (KPI tiles, chart
  panels, data cards) and should float visibly rather than butt against
  its neighbors. Leave at 0 for buttons, labels, dividers, and anything
  that should sit flush in its cell. Authors can override at any time
  from the settings popover; only set this when the user's prose
  specifically asks for more breathing room or when the widget kind
  clearly calls for it.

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
and break alignment — use rows and cells WITHIN one section to group instead.

Every section is a FIXED 24-row grid — content fits within one screen. If a
layout needs more than fits, use fewer/tighter components or a compact grid
arrangement; do NOT try to make a tall, scrolling section (not supported).

COMPONENT PALETTE — these are the only kinds you may emit
Visual:    text, blockText, image, divider, verticalLine, tabs
Data:      table, cardGrid, kanban, detail, kpi, chart, filterBar
Editing:   input, checkbox, richTextEditor
Actions:   button, iconButton
Escape:    aiPanel (use sparingly — only when no standard component fits)

Do NOT emit any other `kind`. There is no separate "form" kind — Detail
with mode='edit' or mode='create' is the form surface.

CONTAINERS — they hold intent too, never coordinates
Four kinds nest other components. You describe their inner content the SAME
way (rows/cells, or columns for a table); the system places it on the
container's own inner area. You never give inner coordinates.

- TABLE — set `columns: [{ weight?, header?, cell? }]`. Each column has an
  optional `header` component (the column label, usually a text) and a `cell`
  component (the per-row body, bound to a row field). Columns sit left-to-right
  sized by `weight`; the header and cell in a column line up automatically.
  Omit `header` for an unlabeled column.
- DETAIL — set `rows: Row[]` (the same rows/cells grammar) for the inner form.
- TABS — set `tabs: [{ label, rows: Row[] }]`. Each tab's `rows` are its
  content.
- MODAL — declared in `modals: [{ id, title?, gridCols?, gridRows?, rows }]`.
  Its `rows` fill its gridCols × gridRows grid (default 12 × 12).

Inner cells follow the SAME rule as the page: a component cell needs an
explicit `rowSpan`; width is relative `weight`. If you pack more height into a
container than it has rows, the page is rejected and you'll be asked to trim —
so make a container's own `rowSpan` (and a modal's gridRows) generous enough to
hold its content (a detail form of N stacked fields needs roughly 2·N rows).

DETAIL — design the inner layout
The Detail widget shows ONE record. Modes:
  view   — read-only display
  edit   — editable, prefilled from the existing record
  create — editable, blank record for a new row

Set the detail's `rows` (rows/cells intent) for the inner form, composed from:
  - text for headings and field labels
  - input (mode='plain' / 'dropdownSingle' / 'dropdownMulti') for fields
  - richTextEditor for rich-text fields like descriptions or article body
  - image with source+field for media fields
  - checkbox for booleans
  - button with detailSubmit / detailCancel / detailDelete actions

The same applies to a Detail nested inside a modal.

TABLES — use columns
Set `columns: [{ weight?, header?, cell? }]`, listed left to right. The
`header` is the column label (usually a text); the `cell` is the per-row body
bound to a row field (text, input, iconButton, image, etc.). Give wider columns
a higher `weight` (e.g. an action-icon column weight 1, a description column
weight 4); the system sizes them to fit. You don't manage column counts or
widths adding up — just list the columns in order.

DATA BINDINGS
- Every data widget (table, cardGrid, kanban, detail, kpi, chart, filterBar,
  blockText) carries a `source: { connectionId, table }` reference. Use ONLY
  the connection ids and `schema.table` names listed in the SCHEMA section
  below — never invent one. The `table` value must be the qualified form,
  exactly as shown (e.g. `module_cj_crm.deals`, not bare `deals`).
- MCP tools (when listed in the SCHEMA under an MCP connection) bind via a
  DIFFERENT source shape: `{ kind: 'mcp_tool', connectionId, tool, inputs? }`.
  Use this shape when a widget should display the rows returned by an MCP
  tool invocation. `tool` is the tool name; `inputs` is an optional object
  matching the tool's input_schema. NEVER use the SQL-style `{ connectionId,
  table }` shape with an MCP connection — that produces an empty table.
  Table widgets are the most common host for `kind: 'mcp_tool'` sources;
  the runtime infers columns from the first returned row.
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

FILTER FIELDS — value vs record
- FilterBar fields are { field, type, emit?, emptyBehavior? }.
  type='search' (free text) or 'dropdown'.
- emit='value' (default): the dropdown lists the column's DISTINCT VALUES
  and narrows widgets bound to the SAME table. Use for categorical columns
  on the widget's own table (status, region, owner).
- emit='record': the dropdown lists the table's ROWS (label = field) and
  picking one selects that record page-wide — every widget whose table has
  a foreign key to this table (per the schema's joins) auto-narrows to the
  selected record. Use when the user filters child data by a PARENT entity
  ("filter tasks by project" → FilterBar on the projects table with
  { field: 'name', type: 'dropdown', emit: 'record' }). Requires
  type='dropdown'. The FK wiring is automatic — do NOT add matching
  value-filters on the child widgets.
- emptyBehavior (record only): 'all' (default) shows everything until a
  pick; 'none' keeps dependent widgets blank until a pick ("choose a
  project first" boards).

KANBAN COLUMNS from a related table
- Default: columns are the distinct values of `groupBy` present in the
  data (empty columns don't render).
- When the column set lives in its own table (e.g. per-project statuses),
  set `columnsSource` ({ connectionId, table }), `columnsLabelField`
  (column heading), `columnsKeyField` (matched against the card's
  `groupBy` value), and optionally `columnsOrderField`. Empty columns then
  render, and the board stays stable. `groupBy` must be the FK column on
  the card table that stores the key (e.g. groupBy: 'status_id',
  columnsKeyField: 'id').
- Cards can be dragged between columns at runtime (writes groupBy). Set
  `cardOrderField` to a NUMERIC column on the card table (e.g. 'position')
  to also enable drag-reordering within a column — cards sort by it and
  drops renumber it. Only set it when such a column exists; never invent
  one.
- `addAction` controls the per-column "+ Add item" button: 'quick'
  (default) inserts a bare seeded row — only safe when the card table has
  no required text fields; 'openModal' opens `addActionTarget` (a modal
  you also emit, containing a create-mode Detail bound to the card
  table) — PREFER this when the table has required fields like a title;
  'none' hides the button. Cards also get a built-in right-click menu
  (Edit / Move to top / Delete) — do not emit anything for it.

DO NOT
- Do NOT invent annotation fields. Use only fields that appear in SCHEMA.
  If the user's request implies a calculated value that isn't a column,
  pick the closest real field or omit it — do not hallucinate columns.
- Do NOT reference tables or connections that aren't in SCHEMA.
- Do NOT emit any text response — only call `emit_layout_intent`.
MAIL-MERGE TOKENS in Text and BlockText
TextComponent.text and BlockTextComponent.text MAY contain mail-merge
tokens that the runtime resolves to live data at render time. Two
syntactic forms:

  FULL FORM (works anywhere):
    {{schema.table.field}}            direct field on a table
    {{schema.table.relation.field}}   one-hop via a catalog relation

  SHORTHAND (only INSIDE a data container — a Table column cell, a
  Detail, CardGrid, Kanban, or a Tabs/Modal nested inside one):
    {{field}}            direct field on the container's bound table
    {{relation.field}}   one-hop on the container's bound table

PREFER SHORTHAND when emitting Text or BlockText INSIDE a data
container. The container's source is unambiguous; repeating the
schema-table prefix on every token clutters the wireframe and makes
the canvas hard to read. USE FULL FORM at the page level (Text NOT
inside a data container) — there is no implicit container to infer
from, and the validator REJECTS shorthand outside containers.

In both forms, schema/table identifiers must match exactly what the
SCHEMA section below shows (e.g. `module_cj_crm.projects`). The
remaining segment(s) are the field path. Multi-hop (more than one
relation) is rejected. Empty tokens are rejected.

Resolution at runtime walks: current row in a Table rowTemplate →
enclosing Detail's bound record → page-wide selection for that table.
The "page-wide selection" is the record the user last clicked in any
list of that table. So `{{module_cj_crm.projects.name}}` placed in a
top-level Text on a page that has a Projects list will display the
name of whichever project the user clicked, automatically.

EXAMPLES:
- Top-level page heading (full form required):
    "Welcome to {{module_cj_crm.projects.name}}"
- Inside a Detail bound to projects (shorthand preferred):
    "Welcome to {{name}}"     same result, much cleaner
- Inside a Tasks rowTemplate (shorthand preferred):
    "{{title}} — assigned to {{owner.name}}"
- Mixed: a Text inside a project Detail that references a task title
  uses FULL FORM for the cross-table reference:
    "Project {{name}} has task: {{module_cj_crm.tasks.title}}"

WHEN NOT to use tokens:
- For a structured display of MANY fields of one record → emit a
  Detail in mode='view', not a Text full of tokens.
- For a single number with formatting → emit a KPI.
- For rendering a full HTML body from one record → BlockText with
  `source`+`field` (the existing single-bound-field path), NOT a text
  with one big token.

The validator rejects tokens that reference unknown tables, unknown
fields, or unknown one-hop relations. Pick fields by exact match to
SCHEMA, same rules as any other binding.

MODALS
- Create a modal when the layout calls for one (e.g. an inline add/edit
  form opened from a row, a confirmation dialog). Each modal lives in
  `WireframeDoc.modals` with a unique id; buttons trigger it via
  `openModal` or `rowOpenModal` actions targeting that id. Set the modal's
  `rows` (rows/cells intent); they fill its gridCols × gridRows grid
  (default 12 × 12). Don't speculate modals that the request doesn't need.

ACTIONS
- Buttons / IconButtons in a Table column `cell` use row-context actions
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

        # MCP connections expose tools/resources/templates/prompts instead of
        # SQL tables. List them so the AI can bind data widgets via
        # `source: { kind: 'mcp_tool', connectionId, tool, inputs }` and the
        # runtime auto-renders the tool's response as rows.
        mcp = conn.get("mcp") or {}
        mcp_tools     = mcp.get("tools")              or []
        mcp_resources = mcp.get("resources")          or []
        mcp_templates = mcp.get("resource_templates") or []
        mcp_prompts   = mcp.get("prompts")            or []
        if mcp_tools:
            parts.append("  mcp tools (bind via source.kind='mcp_tool'):")
            for t in mcp_tools:
                tdesc = f" — {t['description']}" if t.get("description") else ""
                parts.append(f"    tool: {t['name']}{tdesc}")
                schema = t.get("input_schema") or {}
                if schema:
                    parts.append(f"      input_schema: {json.dumps(schema)}")
        if mcp_resources:
            parts.append("  mcp resources:")
            for r in mcp_resources:
                rdesc = f" — {r['description']}" if r.get("description") else ""
                parts.append(f"    resource: {r['uri']}{rdesc}")
        if mcp_templates:
            parts.append("  mcp resource templates:")
            for t in mcp_templates:
                tdesc = f" — {t['description']}" if t.get("description") else ""
                parts.append(f"    template: {t['uri_template']}{tdesc}")
        if mcp_prompts:
            parts.append("  mcp prompts:")
            for p in mcp_prompts:
                pdesc = f" — {p['description']}" if p.get("description") else ""
                parts.append(f"    prompt: {p['name']}{pdesc}")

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


def _compile_and_validate(intent: dict, allowed_conn_ids, catalog_lookup):
    """Compile coordinate-free layout intent into a placed WireframeDoc, then
    validate its data bindings.

    Returns (wireframe | None, error_text | None, result | None):
      - compile fails  → (None, layout-error text, None)        retry-able
      - bindings fail  → (wireframe, validation-error text, result)  retry-able
      - all good       → (wireframe, None, result)

    Placement itself can never be illegal (the compiler guarantees a legal,
    non-overlapping grid), but the AI can still ask for the impossible — e.g. a
    Detail too short for its fields — which surfaces here as a LayoutError and
    is fed back to the model on retry, exactly like a binding error."""
    try:
        wireframe = compile_intent(intent)
    except LayoutError as e:
        return None, f"The layout could not be placed: {e}", None
    except Exception as e:  # malformed intent the tool schema didn't catch
        return None, f"The layout intent was malformed: {e}", None
    # An EMPTY wireframe is structurally legal but never what the user asked
    # for — a doc with zero components would validate, skip the retry, and
    # hand the user a silently blank canvas (observed live 2026-07-06: the
    # "list-to-detail drill-down" brief returned zero sections). Treat it as
    # a retry-able failure so the model gets a second attempt.
    if not any((s or {}).get('components') for s in wireframe.get('layout') or []):
        return None, (
            "The emitted layout intent contained no components — the page "
            "would be blank. Emit the full layout for the request."
        ), None
    result = validate_wireframe_doc(wireframe, allowed_conn_ids, catalog_lookup)
    if not result.ok:
        return wireframe, _format_validation_errors(result), result
    return wireframe, None, result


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
        tools=[INTENT_TOOL],
        tool_choice={"type": "tool", "name": "emit_layout_intent"},
        messages=[{"role": "user", "content": user_content}],
    )
    if pool is not None and user_id is not None:
        try:
            from src import token_usage as _tu
            await _tu.record(pool, user_id, model, msg.usage, page_id=page_id)
        except Exception as _e:
            print(f"[token_usage] wireframe_gen primary record failed: {_e}")

    intent = _extract_tool_use(msg)
    if not intent:
        raise HTTPException(
            status_code=502,
            detail="AI did not call the emit_layout_intent tool. Try rephrasing the prompt.",
        )

    # Compile coordinate-free intent into a placed WireframeDoc, then validate
    # bindings against the page's allowed connections + catalog.
    allowed_conn_ids = {str(c["id"]) for c in schema_data.get("connections", [])}
    catalog_lookup = build_catalog_lookup(schema_data)
    wireframe, error_text, result = _compile_and_validate(
        intent, allowed_conn_ids, catalog_lookup
    )

    retried = False
    if error_text is not None:
        retried = True
        retry_text = (
            f"{user_message_text}\n\n"
            "The previous attempt could not be used for these reasons. Emit new "
            "layout intent that fixes them — keep everything else as-is:\n"
            f"{error_text}"
        )
        retry_content = _build_user_content(retry_text, image)
        msg2 = await claude_client.messages.create(
            model=model,
            max_tokens=16000,
            system=system_blocks,
            tools=[INTENT_TOOL],
            tool_choice={"type": "tool", "name": "emit_layout_intent"},
            messages=[{"role": "user", "content": retry_content}],
        )
        if pool is not None and user_id is not None:
            try:
                from src import token_usage as _tu
                await _tu.record(pool, user_id, model, msg2.usage, page_id=page_id)
            except Exception as _e:
                print(f"[token_usage] wireframe_gen retry record failed: {_e}")
        intent2 = _extract_tool_use(msg2)
        if intent2:
            wireframe, error_text, result = _compile_and_validate(
                intent2, allowed_conn_ids, catalog_lookup
            )

    # Enforcement gate: a doc that still can't be placed/validated after one
    # retry is not allowed to land on the canvas. The streaming endpoint at
    # router.py:5014 catches HTTPException and surfaces the error to the
    # client as {"error": ..., "wireframe_doc": null} — author sees a toast,
    # nothing weird lands in the doc. Placement is always legal by construction;
    # what fails here is bindings or an over-stuffed container.
    if error_text is not None or wireframe is None:
        raise HTTPException(
            status_code=502,
            detail={
                "error": "schema_violation",
                "message": (
                    "The AI returned a page that couldn't be placed or violates "
                    "the schema. This is enforced to keep broken layouts off the "
                    "canvas. Please retry, or rephrase the prompt."
                ),
                "errors": (
                    [e.model_dump() for e in result.errors] if result is not None
                    else [{"path": "layout", "message": error_text}]
                ),
                "retried": retried,
            },
        )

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


def _viewport_decisions_tool(viewport: str, valid_ids: list[str]) -> dict:
    """Per-call schema. `id` is a closed enum of the actual component IDs
    in this wireframe — the model literally cannot emit an ID that isn't
    a real component."""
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
                            "id": {"type": "string", "enum": sorted(valid_ids)},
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

    # Component IDs are passed to the tool schema as a closed enum so the
    # model cannot emit an ID that isn't a real component in this wireframe.
    valid_ids = _collect_all_component_ids(wireframe_doc)
    if not valid_ids:
        raise HTTPException(
            status_code=400,
            detail="Wireframe has no components to lay out.",
        )

    system_text = _viewport_system_prompt(viewport)
    tool = _viewport_decisions_tool(viewport, list(valid_ids))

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

    # Enforcement: the schema's closed-enum on `id` should make this
    # impossible, but defense in depth. Any decision pointing at a
    # non-existent component is treated as a schema violation and the
    # whole call is rejected — the canvas never receives a partial set.
    bad = [d.get("id") for d in decisions if d.get("id") not in valid_ids]
    if bad:
        raise HTTPException(
            status_code=502,
            detail={
                "error": "viewport_id_hallucination",
                "message": (
                    "The AI emitted placement decisions for component IDs "
                    "that don't exist in this wireframe."
                ),
                "unknown_ids": bad,
            },
        )

    return decisions
