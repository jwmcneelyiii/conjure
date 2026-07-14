"""WireframeDoc — structured IR for Design Mode page intent.

A WireframeDoc represents a page's design as a tree of Sections, each holding
Components placed on a 24-column × 24-row grid. Each Component carries its
own grid placement (col, row, colSpan, rowSpan) and optional data binding.
Source of truth for Design Mode authoring; lives in pages.wireframe_doc as a
draft and in page_versions.wireframe_doc as immutable snapshots; sent to
the generation pipeline alongside prose/image inputs at Build time.

Generation maps grid placements directly to CSS Grid in the rendered React.
This is more explicit and less ambiguous than the prior Section/Row/Column flow
model, and lets the model produce correct multi-row/column layouts on the
first try.

Humans never see the JSON. The canvas renders it; the model reads it.

Bindings reference (connection_id, schema.table) for sources and bare field
names for fields. Reads allow dotted notation (customer.name); writes
(Form.fields, Button.action.create) reject dots. `source` is Optional so a
draft mid-sketch (palette dropped, not yet bound) is valid; the validator
flags missing sources at Build time.

Storage columns are nullable: prose-only pages keep working unchanged.

Responsive layouts — independent trees per breakpoint. `doc.layout` is the
desktop/base tree and always exists. `doc.breakpoints.mobile` /
`doc.breakpoints.tablet` are each either None (not authored — the runtime
renders the desktop tree, and on narrow screens the iframe-shell safety-net
CSS auto-stacks it to one column) or a COMPLETE, independent section tree on
that breakpoint's grid (mobile 4-col, tablet 12-col; see grid_spec.VIEWPORTS).
Component/section ids may repeat ACROSS trees (a mobile tree derived from
desktop keeps ids so bindings, action targets, and ?sel= deep links keep
working) but must be unique WITHIN a tree. Exactly one tree is mounted at a
time. Modals, actions, and pageTriggers are global — shared by all trees.
Author-managed via the design canvas viewport toggle; the AI generation
prompt never populates breakpoint trees.

DEPRECATED (pre-2026-07 override model): each Component still carries
`tabletGridLayout` / `mobileGridLayout` / `hiddenOnTablet` / `hiddenOnMobile`
fields so old docs load under extra='forbid'. They are inert — renderers
ignore them and the canvas strips them on save. Do not read or write them.
"""

import re
from typing import Annotated, Literal, Union, Callable, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Grid dimensions come from the single source of truth — the SAME definition the
# layout-intent compiler, the live renderer, and the canvas read. Never hardcode
# a grid number here; change grid_spec and every surface moves together
# (feedback_ai_grid_is_human_grid).
from . import grid_spec


# ───── Grid placement ───────────────────────────────────────────────────────

class GridLayout(BaseModel):
    """Where on a section's grid this component sits. 1-indexed.
    Used for desktop (24-col × 24-row), tablet (12-col), AND mobile (4-col)
    layouts. Mobile and tablet layouts stack components vertically (each
    component on its own row), so they legitimately need many more rows
    than the desktop grid — a Detail with 26 fields needs 26 mobile rows.

    Therefore: cols cap at 24 (desktop is the widest grid) but rows cap at
    a much looser bound so mobile/tablet rows aren't constrained. Per-
    breakpoint contextual validation (when needed) lives in
    validate_wireframe_doc."""
    model_config = ConfigDict(extra='forbid')
    col: int = Field(default=1, ge=1, le=grid_spec.MAX_COLS)
    row: int = Field(default=1, ge=1, le=grid_spec.MAX_ROWS)
    colSpan: int = Field(default=2, ge=1, le=grid_spec.MAX_COLS)
    rowSpan: int = Field(default=1, ge=1, le=grid_spec.MAX_ROWS)

    @model_validator(mode='after')
    def _within_grid(self):
        # Cols cap at 24 (desktop grid width). Rows are uncapped at this
        # layer because mobile/tablet stacking legitimately produces tall
        # grids; per-breakpoint validation (when present) takes the tighter
        # contextual bound.
        if self.col + self.colSpan - 1 > grid_spec.MAX_COLS:
            raise ValueError(f'col+colSpan exceeds grid width (col={self.col}, colSpan={self.colSpan})')
        return self


# ───── Bindings ─────────────────────────────────────────────────────────────

class SourceRef(BaseModel):
    """Binding from a component to a data source. `kind` discriminates:

      'table'        — SQL-shaped (connectionId + table='schema.table')
      'mcp_resource' — MCP resource (connectionId + uri)
      'mcp_tool'     — MCP tool (connectionId + tool + optional inputs)

    Defaults preserve historical behavior: wireframes saved before MCP bindings
    existed had only connectionId + table; loading them yields kind='table'.
    """
    model_config = ConfigDict(extra='forbid')
    connectionId: str = Field(
        description="Connection ID — must match a connection listed in SCHEMA. "
                    "If the SCHEMA shows it as type 'mcp', set kind='mcp_tool' "
                    "(or 'mcp_resource') instead of leaving it as the default 'table'."
    )
    table: str = Field(
        default='',
        description="Qualified 'schema.table'. ONLY for kind='table'. Leave empty "
                    "and DO NOT use this field when kind='mcp_tool' or 'mcp_resource'."
    )
    kind: Literal['table', 'mcp_resource', 'mcp_tool'] = Field(
        default='table',
        description="Source kind. Set to 'mcp_tool' when binding to an MCP "
                    "connection's tool (then fill `tool`, optionally `inputs`). "
                    "Set to 'mcp_resource' when binding to a static MCP resource "
                    "(then fill `uri`). Only use the default 'table' when the "
                    "connection is SQL-shaped with schemas/tables in SCHEMA."
    )
    uri: Optional[str] = Field(
        default=None,
        description="Resource URI. ONLY for kind='mcp_resource'."
    )
    tool: Optional[str] = Field(
        default=None,
        description="MCP tool name (matches an entry in SCHEMA's 'mcp tools' list "
                    "for this connection). REQUIRED when kind='mcp_tool'."
    )
    inputs: Optional[dict] = Field(
        default=None,
        description="Optional inputs object passed to the MCP tool, shape matches "
                    "the tool's input_schema. ONLY for kind='mcp_tool'."
    )


# ───── Visual components ────────────────────────────────────────────────────

class TextComponent(BaseModel):
    """Single-line styled text widget. Covers titles (h1-h5), labels, captions,
    and arbitrary normal-weight text. Wireframe intent: render at the chosen
    level OR at an explicit fontSize when level='normal'. Brand pack supplies
    the actual fonts; comp.fontFamily picks between brand-heading and
    brand-body. Optional overrides for weight, italic, underline, alignment,
    color, and background.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['text'] = 'text'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    text: str
    # Size: 1-5 selects a heading level (h1-h5 with brand-pack font sizes);
    # 'normal' opts out of heading semantics and uses fontSize instead.
    level: Literal[1, 2, 3, 4, 5, 'normal'] = 2
    # Px size, only meaningful when level='normal'. AI uses this directly.
    fontSize: Optional[int] = None
    # Which brand font to use. 'heading' = var(--brand-font-heading),
    # 'body' = var(--brand-font-body).
    fontFamily: Literal['heading', 'body'] = 'heading'
    # Weight override. None = derive from level (heading levels = bold,
    # 'normal' level = normal).
    weight: Optional[Literal['normal', 'bold']] = None
    italic: bool = False
    underline: bool = False
    align: Literal['left', 'center', 'right'] = 'center'
    background: Optional[str] = None
    textColor: Optional[str] = None


class BlockTextComponent(BaseModel):
    """Multi-paragraph rich-text content. Distinct from TextComponent which is
    single-line styled text (titles, labels, captions). Two modes:

    AUTHORED (default) — comp.text holds an HTML string authored in the
        design canvas via the Quill editor. Used for static prose: "About
        Us" copy, intro paragraphs, marketing pitches. The runtime renders
        the HTML directly via dangerouslySetInnerHTML.

    BOUND — comp.source + comp.field set. The runtime fetches the indicated
        row's field at runtime and renders ITS HTML value. Used for
        rendering blog post bodies, product descriptions, FAQ answers — any
        case where the content lives in the database. comp.text is unused
        in this mode.

    Backwards compat: legacy wireframes hold TipTap doc JSON in comp.text.
    The design canvas detects this on load and converts to HTML for Quill;
    the runtime renderer keeps a parallel JSON-aware fallback so existing
    pages render correctly until they're re-saved."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['blockText'] = 'blockText'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    text: str = ''                    # authored HTML (or legacy TipTap JSON)
    # Bound-mode binding (optional). When source+field are both set, the
    # runtime ignores comp.text and reads the field instead.
    source: Optional[SourceRef] = None
    field: str = ''
    # For MCP resource bindings only: how to render the fetched content.
    # Seeded from the resource's mime_type at bind time; author can override
    # via the "Treat as" dropdown in settings. Ignored for SQL/authored modes.
    renderAs: Literal['plain', 'markdown', 'html'] = 'plain'


class ImageComponent(BaseModel):
    """Image widget. Two modes:

    DECORATIVE — `src` set (a static `/media/<id>` URL or external URL),
    `source`/`field` left empty. Renders the image directly. This is the
    historical behavior.

    INPUT — `source` and `field` set, `src` is ignored at runtime. Renders
    the bound row's column value (a URL string) as the image; clicking
    opens `window.Conjure.openMediaPicker(...)` to pick or upload media,
    then PATCHes the URL back into the bound field. Suitable for avatar
    fields, product photo fields, etc.

    `field` cannot use dotted notation in INPUT mode — writes never
    traverse joins. Same policy as Detail in edit/create mode.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['image'] = 'image'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    src: Optional[str] = None
    alt: Optional[str] = None
    source: Optional[SourceRef] = None  # bound table for INPUT mode
    field: str = ''                      # column to read/write (URL string)


class DividerComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['divider'] = 'divider'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # cell bg, or None for transparent (default)
    lineColor: Optional[str] = None   # CSS color, or None for brand default
    thickness: int = 1                # px


class VerticalLineComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['verticalLine'] = 'verticalLine'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # cell bg, or None for transparent (default)
    lineColor: Optional[str] = None   # CSS color, or None for brand default
    thickness: int = 1                # px


class Tab(BaseModel):
    """A single tab within a TabsComponent — itself a mini-grid of components."""
    model_config = ConfigDict(extra='forbid')
    id: str
    label: str
    components: list['Component'] = []  # placed on the tab's grid


class TabColors(BaseModel):
    """Per-Tabs-widget color overrides. Each field is a CSS color string or
    None to fall back to brand defaults (resolved at render time per tabStyle).
    Inactive keys for the current style are still stored — switching styles
    preserves the user's palette."""
    model_config = ConfigDict(extra='forbid')
    contentBg: Optional[str] = None        # background of the active-tab content area
    tabUnselectedBg: Optional[str] = None  # background of inactive tab labels
    tabSelectedBg: Optional[str] = None    # pills only; traditional auto-equals contentBg
    textSelected: Optional[str] = None     # text color on active tab label
    textUnselected: Optional[str] = None   # text color on inactive tab labels
    underlineColor: Optional[str] = None   # underline style only — color of the indicator


class TabsComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['tabs'] = 'tabs'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    tabs: list[Tab] = []
    tabStyle: Literal['traditional', 'pills', 'underline'] = 'traditional'
    tabColors: TabColors = Field(default_factory=TabColors)
    # Unified trigger→action wiring. v1 wires onTabChange (fires when the
    # user switches to a different tab). caller carries `activeTabId`
    # and `activeTabIndex` so the action knows which tab is now showing.
    triggers: list['TriggerEntry'] = []


# ───── Data components ──────────────────────────────────────────────────────

class TableHeaderStrip(BaseModel):
    """A horizontal strip of components rendered ONCE as the table's header.
    Components are placed via their gridLayout in a `cols`-wide grid (default
    12). Typically text labels (column titles), maybe a sort indicator or a
    bulk-select master checkbox — but anything in the palette is allowed."""
    model_config = ConfigDict(extra='forbid')
    cols: int = grid_spec.TABLE_COLS
    components: list['Component'] = []


class TableRowTemplate(BaseModel):
    """The repeated row body — rendered ONCE PER DATA RECORD. Components are
    placed via their gridLayout in a `cols`-wide × `rows`-tall grid (default
    12 × 1). At Build, each placed component renders inside an HTML row
    whose data context is the current record; cells whose `source` matches
    the parent table's source resolve `field` against the row."""
    model_config = ConfigDict(extra='forbid')
    cols: int = grid_spec.TABLE_COLS
    # Grid rows per DATA ROW (1–5). Taller templates stack fields
    # vertically (title over description, badge rows) — each data row
    # renders rows × rowHeightPx tall. Authored via the Table settings
    # "Row height" control.
    rows: int = Field(default=grid_spec.TABLE_ROWS, ge=1, le=5)
    rowHeightPx: int = grid_spec.TABLE_ROW_HEIGHT_PX
    components: list['Component'] = []


class TableComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['table'] = 'table'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    # Optional user-supplied heading rendered above the table. When None or
    # empty, the AI picks one at Build time from context (source table,
    # column set, prose prompt). When set, the AI uses this string verbatim.
    title: Optional[str] = None
    source: Optional[SourceRef] = None
    # Whole-row click action. 'detail' navigates to the row's detail page;
    # 'edit' opens an inline edit form; 'openModal' opens the modal whose
    # id is rowActionTarget (passing the row record as context, like
    # rowOpenModal); 'none' makes rows static.
    rowAction: Optional[Literal['detail', 'edit', 'openModal', 'none']] = None
    rowActionTarget: Optional[str] = None  # modal id when rowAction == 'openModal'
    headerStrip: Optional[TableHeaderStrip] = None
    rowTemplate: TableRowTemplate = Field(default_factory=TableRowTemplate)
    # Unified trigger→action wiring. v1 wires onRowClick and onRowSelected;
    # other entries are silently ignored. Coexists with rowAction (the
    # legacy whole-row navigation): rowAction fires first, then triggers.
    triggers: list['TriggerEntry'] = []


class CardGridComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['cardGrid'] = 'cardGrid'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    title: Optional[str] = None  # heading above the grid; AI fills if None/empty
    source: Optional[SourceRef] = None
    titleField: str = ''
    bodyFields: list[str] = []
    imageField: Optional[str] = None
    # Whole-card click action — same vocabulary as TableComponent.rowAction.
    rowAction: Optional[Literal['detail', 'edit', 'openModal', 'none']] = None
    rowActionTarget: Optional[str] = None
    # Unified trigger→action wiring. v1 wires onCardClick (fires after the
    # legacy rowAction runs). caller carries `caller.row` with the clicked
    # record.
    triggers: list['TriggerEntry'] = []


class KanbanComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kanban'] = 'kanban'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    title: Optional[str] = None  # heading above the board; AI fills if None/empty
    source: Optional[SourceRef] = None
    groupBy: str = ''
    titleField: str = ''
    bodyFields: list[str] = []
    # Column set from a related table instead of distinct groupBy values.
    # When columnsSource is set, columns = the ROWS of that table (label =
    # columnsLabelField, ordered by columnsOrderField when set, else by
    # label). Cards land in the column whose columnsKeyField value matches
    # the card row's groupBy value. Empty columns still render — you can
    # drag/add a task into "Done" when nothing is Done yet. Rows matching
    # no column collect in a trailing "—" column so data is never hidden.
    # Absent columnsSource → legacy distinct-values behavior.
    columnsSource: Optional[SourceRef] = None
    columnsLabelField: str = ''
    columnsKeyField: str = ''
    columnsOrderField: str = ''
    # Numeric column on the CARD table that stores within-column position.
    # When set: cards sort by it, and drag-drop reordering INSIDE a column
    # is enabled (drops renumber the column and PATCH each moved card).
    # When empty: cards can still be dragged BETWEEN columns (that's just a
    # groupBy write), but not reordered within one — we never offer a
    # reorder that silently doesn't persist.
    cardOrderField: str = ''
    # "+ Add item" behavior. 'quick' POSTs a bare row seeded with the
    # column value / hub FK / position — fine for tables with no required
    # text fields. 'openModal' opens addActionTarget (a modal holding a
    # create-mode Detail) with the same seed passed as modal context.
    # 'none' hides the button.
    addAction: Literal['quick', 'openModal', 'none'] = 'quick'
    addActionTarget: Optional[str] = None
    # Whole-card click action — same vocabulary as TableComponent.rowAction.
    rowAction: Optional[Literal['detail', 'edit', 'openModal', 'none']] = None
    rowActionTarget: Optional[str] = None
    # Unified trigger→action wiring. onCardClick fires after the legacy
    # rowAction runs (caller.row = clicked record). onCardMove fires after
    # a drag-drop move persists (caller.row = moved record with its new
    # values, caller.fromColumn / caller.toColumn = column keys).
    triggers: list['TriggerEntry'] = []


class DetailLayout(BaseModel):
    """Grid-based detail layout. Inner grid auto-derives from the DetailComponent's
    gridLayout (innerCols = colSpan, innerRows = rowSpan) so what you design IS
    what gets rendered. Components placed via their gridLayout — Inputs bound to
    fields on the detail's source, Text widgets as section titles or field labels,
    Buttons with detail-context actions (detailSubmit/detailCancel/custom)."""
    model_config = ConfigDict(extra='forbid')
    components: list['Component'] = []


class DetailComponent(BaseModel):
    """A record-detail surface. Binds to ONE record (via source — the row id is
    resolved at runtime from page context, route params, or a passed-in row in
    the modal-open case).

    `mode` controls editability:
      - 'view'   → read-only display of the record.
      - 'edit'   → editable, prefilled from the existing record.
      - 'create' → editable, blank record for a new row. detailSubmit POSTs;
                   detailCancel discards.

    `layout` carries the inner grid-based design — Inputs, Text labels,
    RichTextEditor, Image, Checkbox, Buttons placed on an inner grid sized
    by the detail's outer colSpan × rowSpan.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['detail'] = 'detail'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    title: Optional[str] = None  # heading above the detail; AI fills if None/empty
    source: Optional[SourceRef] = None
    mode: Literal['view', 'edit', 'create'] = 'view'
    layout: DetailLayout = Field(default_factory=DetailLayout)
    # Unified trigger→action wiring. Post-event hooks: onSave fires after a
    # detailSubmit fetch succeeds (HTTP 2xx); onCancel fires when a
    # detailCancel button runs; onDelete fires after a detailDelete fetch
    # succeeds. caller carries `caller.record` with the form's record
    # at the moment the action completed.
    triggers: list['TriggerEntry'] = []


class KpiComponent(BaseModel):
    """A large-number-and-label tile.

    `mode` controls the computation:
      - 'simple'         → AGG(metric)                    (the historic KPI)
      - 'ratio'          → AGG1(metric) / AGG2(metric2)   (e.g. fatality rate)
      - 'percentOfTotal' → AGG1(metric) / AGG2(metric2)   formatted as a %
                          (semantically the same math as ratio; suffix '%'
                          and ×100 are applied at render time)
      - 'percentChange'  → (current - previous) / previous, where current
                          and previous are derived from the time window —
                          AI's free to interpret "last week vs week prior"
                          based on context, or the explicit period field.

    Optional sparkline (`sparklineField` + `sparklineDateField`) renders a
    tiny trend chart under the number. Format options (`prefix`, `suffix`,
    `decimals`) shape the displayed value.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kpi'] = 'kpi'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    mode: Literal['simple', 'ratio', 'percentOfTotal', 'percentChange'] = 'simple'
    metric: str = ''
    aggregation: Literal['sum', 'avg', 'count', 'min', 'max', 'distinctCount', 'median'] = 'sum'
    metric2: str = ''   # used by ratio / percentOfTotal / percentChange
    aggregation2: Optional[Literal['sum', 'avg', 'count', 'min', 'max', 'distinctCount', 'median']] = None
    label: Optional[str] = None
    # Display formatting — applied at render time. prefix/suffix wrap the
    # number ("$" → "$1,234"; "%" → "12%"); decimals controls precision
    # (None = sensible default per mode).
    prefix: Optional[str] = None
    suffix: Optional[str] = None
    decimals: Optional[int] = None
    # Optional sparkline trend chart under the value. Both fields required
    # when sparkline is active. sparklineGrain bins the date dimension.
    sparklineField: Optional[str] = None
    sparklineDateField: Optional[str] = None
    sparklineGrain: Optional[Literal['day', 'week', 'month', 'quarter', 'year']] = None


class ChartComponent(BaseModel):
    """Chart visualization with multi-series support.

    `chartType` is the visual form. Most types share the same xAxis (one
    dimension) + yAxis (one metric) shape; scatter uses xAxis and yAxis as
    two metrics (no aggregation). seriesField (optional) is a SECOND
    dimension that breaks the metric into multiple series — colored bars/
    lines per category. `stackMode` controls how multiple series compose
    (only meaningful when seriesField is set AND chartType is bar / area /
    horizontalBar).

    Date dimensions: when xAxisType='date', the AI bins the xAxis values
    by xAxisGrain (day/week/…/year) before plotting. Categorical xAxes
    (default) plot the field's distinct values directly.

    Sort + limit shape the result set: sortBy='yAxis' + limit=10 →
    "top 10 by metric." sortBy='xAxis' is useful for date axes.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['chart'] = 'chart'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    # Optional user-supplied title rendered above the chart. When None or
    # empty, the AI picks a title from context at Build time. When set, the
    # AI uses this string verbatim.
    title: Optional[str] = None
    chartType: Literal[
        'bar', 'line', 'pie', 'area', 'scatter', 'donut', 'horizontalBar',
    ] = 'bar'
    source: Optional[SourceRef] = None
    xAxis: str = ''
    yAxis: str = ''
    aggregation: Literal['sum', 'avg', 'count', 'min', 'max', 'distinctCount', 'median'] = 'sum'
    # Series breakdown. When set, the metric is split per distinct value of
    # this field — multi-line/stack/group depending on chartType + stackMode.
    seriesField: Optional[str] = None
    stackMode: Literal['none', 'stacked', 'grouped'] = 'none'
    # Date dimension support — bins xAxis values when type='date'.
    xAxisType: Literal['category', 'date'] = 'category'
    xAxisGrain: Optional[Literal['day', 'week', 'month', 'quarter', 'year']] = None
    # Sort + Top-N. sortBy='none' = backend's natural order; 'xAxis' sorts
    # by the dimension; 'yAxis' sorts by the metric (Top N).
    sortBy: Literal['none', 'xAxis', 'yAxis'] = 'none'
    sortDir: Literal['asc', 'desc'] = 'desc'
    limit: Optional[int] = None
    # Display flags.
    showLegend: bool = True
    showValues: bool = False  # value labels on bars/points
    showGrid: bool = True


class FilterField(BaseModel):
    """One field on a FilterBar with its per-field control type.

    type='search'   → freeform <input type="text">; on change, publishes
                      the typed substring as the filter value. Right for
                      high-cardinality columns like names, descriptions.
    type='dropdown' → <select> populated from the bound source. Right for
                      categorical / low-cardinality columns like state,
                      status, owner — or, with emit='record', for picking
                      a parent entity.

    emit='value'  → the choice is a column-value match. Dropdown options
                    are the sorted DISTINCT VALUES of the column; the
                    chosen value narrows same-table widgets via the
                    filter bus (today's semantics).
    emit='record' → the choice is an entity selection. Dropdown options
                    are the ROWS of the bound table (label = this field,
                    value = row id — duplicate labels appear twice
                    because they are different records). Picking writes
                    the row into the page-wide selection store
                    (Conjure.selection), which auto-scopes every data
                    widget whose table has a catalog FK to this table.
                    Requires type='dropdown'.

    emptyBehavior — what dependent widgets do when a record-emit field
    has no selection: 'all' shows all rows unscoped; 'none' shows a
    "pick one" blank state. Only meaningful when emit='record'.
    """
    model_config = ConfigDict(extra='forbid')
    field: str
    type: Literal['search', 'dropdown'] = 'search'
    emit: Literal['value', 'record'] = 'value'
    emptyBehavior: Literal['all', 'none'] = 'all'


class FilterBarComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['filterBar'] = 'filterBar'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use kind default
    title: Optional[str] = None  # short label like "Filters"; AI fills if None/empty
    source: Optional[SourceRef] = None
    fields: list[FilterField] = []

    @model_validator(mode='before')
    @classmethod
    def _coerce_legacy_string_fields(cls, data):
        """Backward compat: older wireframes stored fields as bare strings
        (list[str]). Coerce each string to FilterField(field=name,
        type='search') so existing pages keep loading."""
        if isinstance(data, dict):
            f = data.get('fields')
            if isinstance(f, list):
                coerced = []
                for item in f:
                    if isinstance(item, str):
                        coerced.append({'field': item, 'type': 'search'})
                    else:
                        coerced.append(item)
                data = {**data, 'fields': coerced}
        return data


# Generic INPUT primitive — text input or dropdown, depending on `mode`. Lives
# at the page level (search box, filter, ad-hoc form input) and inside row
# templates (editable cell). One IR shape, three behaviors.
class InputComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['input'] = 'input'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None
    textColor: Optional[str] = None
    mode: Literal['plain', 'dropdownSingle', 'dropdownMulti'] = 'plain'
    # Where the value reads/writes (Optional — unbound inputs are useful as
    # search/filter widgets that emit events to siblings). At row-template
    # level, source defaults to the row record and field references a column.
    source: Optional[SourceRef] = None
    field: str = ''
    placeholder: Optional[str] = None
    # When True, render as a static display of the bound field's value rather
    # than an editable control. Common for row-template cells that just SHOW
    # data ("Name" column you can read but not type into). Independent of the
    # mode — a readOnly dropdownSingle resolves the option label and renders
    # it as text.
    readOnly: bool = False
    # For dropdown modes — options come from a related table OR a static list.
    optionsSource: Optional[SourceRef] = None
    optionsLabelField: str = ''   # field on optionsSource to display
    optionsValueField: Optional[str] = None  # field stored as value (defaults to id)
    optionsStatic: list[str] = []  # alt to optionsSource — fixed list
    # Unified trigger→action wiring. v1 wires onChange (fires on every
    # value change), onBlur (focus leaves the input), and onEnterKey
    # (Enter pressed while focused). caller.value carries the current
    # value at the moment the trigger fires.
    triggers: list['TriggerEntry'] = []


# Curated icon set for IconButtonComponent. Names map to lucide-style SVGs at
# render time. Add more as needed; keep this list short to drive UI choice.
ICON_NAMES = Literal[
    'search', 'edit', 'trash', 'eye', 'copy', 'star', 'heart', 'share',
    'download', 'upload', 'plus', 'minus', 'check', 'x', 'more',
    'chevron-right', 'chevron-left', 'chevron-down', 'chevron-up',
    'settings', 'info', 'bell', 'bookmark', 'filter',
]


# Icon-only button. Action governs onClick; optional state binding flips the
# visual between two looks (filled/hollow star, on/off heart, etc.).
class IconButtonComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['iconButton'] = 'iconButton'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # button bg
    icon: ICON_NAMES = 'star'
    iconColor: Optional[str] = None
    # Action(s) fired on click. Accepts either a single action (legacy shape)
    # or a list of actions; a pre-validator coerces single→list at parse
    # time. Actions in the list fire in declared order, kicked off in
    # sequence without awaiting each other (sequential awaiting is folded
    # into a single Action body when needed).
    #
    # SUPERSEDED by `triggers` for new page-context authoring (onClick +
    # onHover). Kept here for backward compat: existing wireframes still
    # parse, and renderer falls back to `action` (treating each entry as
    # onClick) when `triggers` is empty. Row/detail-context buttons still
    # use `action` since their context-specific verbs (rowDelete, etc.)
    # haven't been migrated to triggers yet.
    action: list['ButtonAction'] = []
    # Unified trigger→action wiring (preferred for page-context buttons).
    # Available triggers: onClick, onHover.
    triggers: list['TriggerEntry'] = []
    # Optional state binding. When stateField is set on a field that resolves
    # to truthy, render with stateOnIcon/stateOnColor (each falling back to
    # the default icon/iconColor when absent). At row-template level,
    # stateField references a column on the current row record.
    stateField: Optional[str] = None
    stateOnIcon: Optional[ICON_NAMES] = None
    stateOnColor: Optional[str] = None

    @model_validator(mode='before')
    @classmethod
    def _coerce_action_to_list(cls, data):
        if isinstance(data, dict) and 'action' in data:
            v = data.get('action')
            if v is None:
                data['action'] = []
            elif isinstance(v, dict):
                data['action'] = [v]
        return data


# Checkbox — toggleable boolean. Bound to a field for in-place editing OR
# unbound for row-selection / bulk-select use.
class CheckboxComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['checkbox'] = 'checkbox'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None
    textColor: Optional[str] = None
    source: Optional[SourceRef] = None
    field: str = ''  # boolean field on source
    label: Optional[str] = None  # text rendered next to the box
    style: Literal['box', 'switch'] = 'box'
    # Unified trigger→action wiring. v1 wires onChange; other entries are
    # silently ignored by the renderer. See TriggerEntry above.
    triggers: list['TriggerEntry'] = []


# Allowed toolbar feature keys on a RichTextEditorComponent. These map to
# the Quill toolbar config inside `window.Conjure.RichTextEditor` (see the
# _RTE_TOOLBAR_MAP definition in the iframe shell).
RTE_TOOLBAR_FEATURES = Literal[
    'bold', 'italic', 'underline', 'strike',
    'headings', 'bulletList', 'orderedList',
    'blockquote', 'inlineCode', 'codeBlock',
    'link', 'image',
    'textColor', 'backgroundColor', 'clearFormatting',
]


class RichTextEditorComponent(BaseModel):
    """Inline rich-text editor that writes back to a single text field.
    Inverse of the read-only `text` widget — this one is editable by the END
    USER of the rendered page (CMS post body, product description, etc.).
    Implemented at runtime as `window.Conjure.RichTextEditor` (a Quill-backed
    controlled React component baked into the iframe shell); the AI just drops
    it into the page with value/onChange wiring instead of regenerating an
    editor implementation per build."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['richTextEditor'] = 'richTextEditor'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None
    title: Optional[str] = None  # heading above the editor; AI fills if None/empty
    source: Optional[SourceRef] = None  # table containing the editable field
    field: str = ''                     # column name to read/write
    placeholder: Optional[str] = None   # shown when content is empty
    toolbar: list[RTE_TOOLBAR_FEATURES] = [  # which formatting controls to show
        'bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link',
    ]
    # Unified trigger→action wiring. v1 wires onChange (fires when the
    # editor's content changes — typically per keystroke or formatting
    # operation). caller carries `caller.value` with the new HTML string.
    triggers: list['TriggerEntry'] = []


class AIPanelComponent(BaseModel):
    """A controlled escape hatch — a labeled cell on the canvas where the AI
    is free to generate arbitrary JSX (custom maps, gauges, Sankey diagrams,
    embeddable iframes, anything that doesn't fit the standard component
    catalog). The user writes a `prompt` describing what the panel should
    do; a separate AI call (POST /conjure/ai-panel/generate) compiles that
    prompt against the page's available data sources and returns JSX that
    gets cached in `code`. The page-level Build then splices that cached
    code into the rendered page inside an error boundary.

    Distinct from the page-level Build because regenerating ONE panel is
    a small AI call; rebuilding the whole page is a long one. Designers
    iterate on a panel's prompt freely without touching the rest.

    Two operating modes (see project_wireframe_is_product memory for the
    full policy):

      live   — destination tenant regenerates code from the prompt at
               build time. Free-floating creativity. Use during iteration.
      frozen — the cached code ships verbatim. Tenant-specific values get
               stored as template placeholders ({{CONNECTION_ID:module_X}})
               and the destination resolves them via simple substitution
               at build time. No AI call, no drift, no hallucination.
               Use when shipping vertical-market solutions where panel
               behavior must be identical across tenants.

    For shipped solutions: freeze panels that are crucial; leave less-
    critical panels live. The wireframe export endpoint should warn if
    any aiPanel in a shipped wireframe is still in `live` mode."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['aiPanel'] = 'aiPanel'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None
    title: Optional[str] = None  # heading above the panel; AI fills if None/empty
    prompt: str = ''             # user's natural-language description
    code: Optional[str] = None   # cached generated JSX (function definition)
    mode: Literal['live', 'frozen'] = 'live'
    image_url: Optional[str] = None  # optional vision input for the prompt


class LoginComponent(BaseModel):
    """Fixed, built-in login form for portal front-door pages. Bindingless —
    no source, no fields; the whole credentials → MFA → forgot-password flow
    is baked into the renderer and talks to the platform auth endpoints
    (/conjure/login, /conjure/forgot-password). The canvas / live preview
    renders it deliberately inert (submitting in the builder's browser would
    overwrite the builder's own session cookie); the built page emits the
    real form.

    Deliberately NOT in the AI vocabulary in v1 — the page AI never emits
    this kind; authors place it by hand."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['login'] = 'login'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None
    heading: Optional[str] = None      # panel heading; renderer defaults to "Sign in"
    buttonLabel: Optional[str] = None  # submit label; renderer defaults to "Sign in"
    showForgot: Optional[bool] = None  # show the "Forgot password?" link; default True


class LogoutComponent(BaseModel):
    """Fixed, built-in sign-out button for portal pages. Bindingless. On a
    built page it POSTs /conjure/logout (clears the session cookie — the
    session is tenant-wide, so this signs out of everything) and asks the
    parent shell to reload; the serve gate then bounces the visitor to the
    portal front door with ?next= pointing back. Canvas / live preview
    renders it deliberately inert, same reason as login: a live click would
    kill the builder's own session.

    Like login, NOT in the AI vocabulary in v1 — authors place it by hand
    (palette group "Auth")."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['logout'] = 'logout'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    padding: int = 0
    background: Optional[str] = None
    label: Optional[str] = None      # button label; renderer defaults to "Sign out"
    showUser: Optional[bool] = None  # show "Signed in as <username>"; default True


class SsoComponent(BaseModel):
    """Fixed, built-in federated sign-in button ("Log in with <provider>").
    Bindingless. providerId references a named sso_providers row; on a built
    page a click asks the parent shell (postMessage) to do the top-level
    redirect to /sso/login?provider=… — the sandboxed iframe can't navigate
    the browser itself. The return leg comes back with a single-use
    auth_code the shell exchanges for the session cookie. The runtime
    resolves the provider's current name from the public /sso/providers
    list, so renaming a provider in admin updates every button that didn't
    override its label; a deleted/disabled provider renders a visibly dead
    "unavailable" button instead of vanishing.

    Canvas / live preview render it deliberately inert (a live click would
    SSO the BUILDER somewhere mid-design). Like login/logout, NOT in the AI
    vocabulary in v1 — authors place it by hand (palette group "Auth")."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['sso'] = 'sso'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    padding: int = 0
    background: Optional[str] = None
    providerId: Optional[str] = None  # sso_providers row id; unset = unconfigured
    label: Optional[str] = None       # renderer defaults to "Log in with <name>"


# ── Page-context actions ────────────────────────────────────────────────────

class ButtonNavigateAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['navigate'] = 'navigate'
    to: str


class ButtonCreateAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['create'] = 'create'
    source: Optional[SourceRef] = None


class ButtonCustomAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['custom'] = 'custom'
    description: str


# ── Row-context actions ─────────────────────────────────────────────────────
# Used by Button / IconButton placed inside a TableRowTemplate. Each fires
# against the current row record at click time. The settings UI surfaces
# these instead of the page-context actions when the cell is inside a row
# template.

class ButtonRowDetailAction(BaseModel):
    """Navigate to this row's detail page — `<table>/{row.id}` (or whatever
    the table's `row_key` is)."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowDetail'] = 'rowDetail'


class ButtonRowEditAction(BaseModel):
    """Open an inline edit form (modal/drawer) for this row."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowEdit'] = 'rowEdit'


class ButtonRowDeleteAction(BaseModel):
    """DELETE this row. When confirm=True, show a confirmation dialog first."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowDelete'] = 'rowDelete'
    confirm: bool = True


class ButtonRowDuplicateAction(BaseModel):
    """POST a copy of this row. The duplicated row's id is generated by the
    DB; AI may navigate to the new record after success (best effort)."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowDuplicate'] = 'rowDuplicate'


class ButtonRowToggleAction(BaseModel):
    """Toggle a boolean field on this row in place. PATCH /data/.../{row.id}
    with {field: !current}. Pairs naturally with IconButton's stateField
    binding so the visual flips when the toggle fires."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowToggle'] = 'rowToggle'
    field: str  # the boolean field to toggle


# ── Detail-context actions ──────────────────────────────────────────────────
# Used by Button / IconButton placed inside a DetailLayout (Detail in 'edit'
# or 'create' mode). The settings UI surfaces these instead of page-context
# actions when the cell is inside a detail's layout grid.

class ButtonDetailSubmitAction(BaseModel):
    """Submit the detail: POST (create mode) or PATCH (edit mode) to
    /data/<connectionId>/<schema>/<table> with current field values. On
    success, the detail shows an in-place confirmation; on failure, an
    in-place error. When inside a modal, success closes the modal."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['detailSubmit'] = 'detailSubmit'


class ButtonDetailCancelAction(BaseModel):
    """Discard detail changes. In a modal context, close it. On a dedicated
    detail page, navigate back. AI picks the right behavior based on
    surrounding context."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['detailCancel'] = 'detailCancel'


class ButtonDetailDeleteAction(BaseModel):
    """DELETE the current record. Only valid when the surrounding Detail is in
    'edit' mode (the record exists). When confirm=True, show a confirmation
    dialog first. On success, navigate back / close the modal."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['detailDelete'] = 'detailDelete'
    confirm: bool = True


# ── Modal-trigger actions ───────────────────────────────────────────────────
# Open a modal declared at page level (WireframeDoc.modals). The modal
# overlays the page; on close it returns to the page state below.

class ButtonOpenModalAction(BaseModel):
    """Open the modal with id=targetId. The modal must exist in
    WireframeDoc.modals. Page-context — no row record is passed; the modal's
    inner Detail (if any) uses its own source binding directly."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['openModal'] = 'openModal'
    targetId: str


class ButtonRowOpenModalAction(BaseModel):
    """Open the modal with id=targetId, passing the current row record as the
    "active row" context. Inside a Table.rowTemplate; an inner Detail in the
    modal binds to the passed row (so an edit modal pre-fills with that row's
    values)."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['rowOpenModal'] = 'rowOpenModal'
    targetId: str


class ButtonCloseModalAction(BaseModel):
    """Close the modal with id=targetId. Useful when a user-added button inside
    a modal needs to close it (the built-in × button handles the simple case)."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['closeModal'] = 'closeModal'
    targetId: str


class ButtonRunActionAction(BaseModel):
    """Invoke a custom Action defined in WireframeDoc.actions. The custom
    Action's body is AI-generated JS that runs against a `ctx` object
    (openModal, closeModal, navigate, runAction, refresh, toast, fetch) plus
    `caller` (the invoking component's id/element/row/value, depending on
    trigger). See [[project_actions]] for the full v1 spec."""
    model_config = ConfigDict(extra='forbid')
    type: Literal['runAction'] = 'runAction'
    actionId: str


ButtonAction = Annotated[
    Union[
        ButtonNavigateAction, ButtonCreateAction, ButtonCustomAction,
        ButtonRowDetailAction, ButtonRowEditAction, ButtonRowDeleteAction,
        ButtonRowDuplicateAction, ButtonRowToggleAction,
        ButtonDetailSubmitAction, ButtonDetailCancelAction, ButtonDetailDeleteAction,
        ButtonOpenModalAction, ButtonRowOpenModalAction,
        ButtonCloseModalAction, ButtonRunActionAction,
    ],
    Field(discriminator='type'),
]


# ───── Triggers (unified per-component event → action wiring) ───────────────
#
# Components support a `triggers` list where each entry pairs a trigger name
# with an action invocation. Replaces per-trigger fields (onChange/onBlur/...)
# with one ordered list that the inspector renders as a flat "+Add" surface.
# Order within a trigger matters — two entries with `trigger: 'onChange'`
# fire in declared order.
#
# The trigger names are component-specific in practice but listed as one
# enum here so we don't need to touch every component schema when we add a
# new trigger. The canvas inspector restricts the picker per component; the
# renderer wires the ones that apply and silently ignores entries with
# triggers the component doesn't support.

TRIGGER_NAMES = Literal[
    # Button / IconButton
    'onClick', 'onHover',
    # Input / RichTextEditor
    'onChange', 'onBlur', 'onEnterKey',
    # Modal
    'onOpen', 'onClose',
    # Table
    'onRowClick', 'onRowSelected',
    # CardGrid / Kanban
    'onCardClick', 'onCardMove',
    # Tabs / BottomTabs
    'onTabChange',
    # Detail post-event hooks (distinct from button-IN-detail actions)
    'onSave', 'onCancel', 'onDelete',
    # Page lifecycle (used by WireframeDoc.pageTriggers slots if/when we
    # collapse those into the unified shape)
    'onLoad', 'onReady', 'onUnload', 'onEmbedNavigate', 'onTimer',
]


class TriggerEntry(BaseModel):
    """One row in a component's `triggers` list: which event fires, what to
    do. Action is the same discriminated union buttons use (the type is
    historically called ButtonAction but is now general-purpose)."""
    model_config = ConfigDict(extra='forbid')
    trigger: TRIGGER_NAMES
    action: ButtonAction


class ButtonComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['button'] = 'button'
    notes: str = ''
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    # DEPRECATED overrides — inert; see "Responsive layouts" in module docstring.
    tabletGridLayout: Optional[GridLayout] = None
    mobileGridLayout: Optional[GridLayout] = None
    hiddenOnTablet: bool = False
    hiddenOnMobile: bool = False
    # Symmetric inset in px between the cell's grid bounds and the pane
    # itself: padding shrinks the pane, revealing the page background
    # around it. Default 0 = pane flush to cell edges; cells touch when
    # authored adjacent. Authors / AI bump this when a card should float
    # visibly inside its grid slot.
    padding: int = 0
    background: Optional[str] = None  # CSS color string, or None to use brand default
    textColor: Optional[str] = None   # CSS color, or None to use brand default
    label: str
    # Action(s) fired on click. Accepts either a single action (legacy shape)
    # or a list of actions; pre-validator coerces single→list at parse time.
    # SUPERSEDED by `triggers` for new page-context authoring — see notes
    # on IconButtonComponent.
    action: list[ButtonAction] = []
    # Unified trigger→action wiring (preferred for page-context buttons).
    # Available triggers: onClick, onHover.
    triggers: list[TriggerEntry] = []

    @model_validator(mode='before')
    @classmethod
    def _coerce_action_to_list(cls, data):
        if isinstance(data, dict) and 'action' in data:
            v = data.get('action')
            if v is None:
                data['action'] = []
            elif isinstance(v, dict):
                data['action'] = [v]
        return data


# ───── Component tagged union ───────────────────────────────────────────────

Component = Annotated[
    Union[
        TextComponent, BlockTextComponent, ImageComponent, DividerComponent,
        VerticalLineComponent, TabsComponent,
        TableComponent, CardGridComponent, KanbanComponent,
        DetailComponent, KpiComponent, ChartComponent,
        FilterBarComponent, RichTextEditorComponent, AIPanelComponent,
        LoginComponent, LogoutComponent, SsoComponent,
        InputComponent, IconButtonComponent, CheckboxComponent,
        ButtonComponent,
    ],
    Field(discriminator='kind'),
]


# ───── Modal ────────────────────────────────────────────────────────────────

class ModalComponent(BaseModel):
    """A page-level modal surface. Opened by buttons or row actions targeting
    its id; overlays the page when active. Has its own inner grid for placing
    widgets — typically a Detail (edit/create), but free to hold anything
    (text + buttons for confirmations, charts for insights, etc.).

    Lives in WireframeDoc.modals (page-scoped, not inside a section); has no
    gridLayout because it doesn't claim grid cells on the page itself.

    `gridCols` × `gridRows` defines the modal's inner placement grid. The
    modal's rendered viewport is sized proportionally (the runtime picks
    sensible pixel dimensions); resizable=True lets the user re-fit at runtime.
    """
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['modal'] = 'modal'
    notes: str = ''
    title: Optional[str] = None
    showCloseX: bool = True
    resizable: bool = True
    draggable: bool = False
    blockBackground: bool = True  # darken/disable page behind when open
    gridCols: int = grid_spec.MODAL_COLS
    gridRows: int = grid_spec.MODAL_ROWS
    # Pixel dimensions used as the modal's preferred initial size — both in
    # the design canvas (resize handle drags these) AND at runtime. Defaulted
    # at the schema boundary so the wireframe is always the single source of
    # truth: any modal that hits the API gets normalized to these values if
    # absent, then canvas and runtime read the exact same number. Without
    # this normalization both sides invented their own fallback and rendered
    # different sizes.
    previewWidth: int = grid_spec.MODAL_PREVIEW_W
    previewHeight: int = grid_spec.MODAL_PREVIEW_H
    # Per-breakpoint overrides. None = inherit the desktop value above.
    # The canvas writes to these when the user edits a modal while the
    # viewport toggle is on tablet/mobile; the renderer emits @media rules
    # that swap in these values at the matching breakpoint at runtime.
    # gridCols/gridRows are also per-breakpoint because the inner
    # components' tablet/mobileGridLayout coordinates are addressed against
    # the breakpoint's grid, not the desktop one.
    tabletPreviewWidth: Optional[int] = None
    tabletPreviewHeight: Optional[int] = None
    tabletGridCols: Optional[int] = None
    tabletGridRows: Optional[int] = None
    mobilePreviewWidth: Optional[int] = None
    mobilePreviewHeight: Optional[int] = None
    mobileGridCols: Optional[int] = None
    mobileGridRows: Optional[int] = None
    components: list[Component] = []
    # Unified trigger→action wiring. v1 wires onOpen (fires when modal
    # transitions closed→open) and onClose (fires when open→closed,
    # regardless of cause — × button / backdrop / Escape / programmatic,
    # per Jim's "simpler" call). Other entries silently ignored.
    triggers: list['TriggerEntry'] = []


# ───── Section ──────────────────────────────────────────────────────────────

class Section(BaseModel):
    """A section of the page. Holds Components directly (no row/column nesting).
    Each Component's gridLayout places it on the section's 24×24 grid.

    Sections are sub-units within a single page (the page is the nav-tree
    entity; sections are layout subdivisions). Multiple sections enable
    within-page navigation (list → detail) without crossing page boundaries.
    See project_within_page_url_convention.md for the URL contract."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['section'] = 'section'
    notes: str = ''
    title: Optional[str] = None
    components: list[Component] = []
    # ── Per-section settings (added 2026-05-04 for within-page navigation) ──
    # URL segment identifier when the page has multiple sections. None means
    # this section has no URL segment (only valid for the default section, or
    # when the page has just one section). Author-editable in the gear popover.
    name: Optional[str] = None
    # When True, the section's content can flow past the viewport — the
    # geometric-grid contract is relaxed for this section only. Used for
    # blog-post bodies, long-form content, article-style pages.
    scrollable: bool = False
    # When True, this section is shown at /pagename (no trailing segment).
    # Exactly one section per page should be marked default; if zero or many
    # are, the runtime falls back to the first section in layout order.
    default: bool = False
    # For id-bearing sections (those that show a single record's detail), the
    # column on the bound table that appears in the URL — typically 'id' or
    # 'slug'. None means this section is not id-bearing.
    key_field: Optional[str] = None


# Resolve forward references for Tab → Component → Tabs (recursion through Tabs).
Tab.model_rebuild()
TabsComponent.model_rebuild()
TableHeaderStrip.model_rebuild()
TableRowTemplate.model_rebuild()
TableComponent.model_rebuild()
DetailLayout.model_rebuild()
DetailComponent.model_rebuild()
ModalComponent.model_rebuild()


# ───── Per-breakpoint layout trees ──────────────────────────────────────────

class BreakpointTree(BaseModel):
    """A complete, independent section tree for one non-desktop breakpoint.

    Wrapper object (rather than a bare list[Section]) so per-tree metadata
    can be added later without another doc-shape change. An authored tree —
    even one with a single empty section — replaces the desktop tree
    entirely at its breakpoint; there is no per-component inheritance."""
    model_config = ConfigDict(extra='forbid')
    layout: list[Section] = []


class Breakpoints(BaseModel):
    """Authored non-desktop trees. None = not authored: the runtime renders
    the desktop tree at that width and the iframe-shell safety-net CSS
    auto-stacks it. Desktop has no entry here — it IS doc.layout."""
    model_config = ConfigDict(extra='forbid')
    mobile: Optional[BreakpointTree] = None
    tablet: Optional[BreakpointTree] = None


# ───── Document root ────────────────────────────────────────────────────────

# ───── Actions (custom behaviors authored in prose, generated as JS) ────────
#
# An Action is a named bundle of behavior. The user writes prose describing
# what should happen ("highlight the caller in orange for 2 seconds"); an
# AI generates the JS body once at author time; the runtime calls the body
# with a `ctx` object (openModal, closeModal, navigate, runAction, refresh,
# toast, fetch) plus `caller` (the invoking component's id/element/row/value,
# depending on trigger). Actions are referenced by ButtonRunActionAction
# (button onClick lists) and by PageTriggers (page-level lifecycle hooks).
#
# Reference integrity: deleting an Action cascade-removes every
# runAction-typed entry that targeted its id. Enforced in the canvas at
# delete time and in the server when an action is removed via the wireframe
# PUT (the validator could re-check, but v1 trusts the client to scrub).

class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    name: str
    # The author's prose. Slash-tokens (/canvas, /data, /caller, /action)
    # are stored inline as plain text in the prose; the editor resolves
    # them visually as chips. The AI generation endpoint receives the
    # resolved prose plus the trigger context (what `caller` looks like
    # for this invocation point) when producing `body`.
    prose: str = ''
    # The generated JS, stored as a string. Runtime emits this as the body
    # of an async function: `async function _action_<id>(event, ctx) { <body> }`.
    body: str = ''
    # ISO 8601 timestamp of the last successful generation. The editor uses
    # this to flag "prose has changed since last generation" so the user
    # knows the body is stale relative to the prose.
    lastGeneratedAt: Optional[str] = None


# ───── Page triggers (lifecycle hooks) ──────────────────────────────────────
# Page-level invocation slots. Each slot holds 0..N action invocations
# (same shape as button.action entries). All slots accept the full
# ButtonAction union for v1 simplicity; the canvas filters to context-
# appropriate options in the UI, and the runtime no-ops on incompatible
# entries (a row-context action on a page-load slot quietly does nothing).

class TimerTrigger(BaseModel):
    model_config = ConfigDict(extra='forbid')
    intervalMs: int = 5000
    actions: list[ButtonAction] = []


class PageTriggers(BaseModel):
    model_config = ConfigDict(extra='forbid')
    onLoad: list[ButtonAction] = []
    onReady: list[ButtonAction] = []
    onUnload: list[ButtonAction] = []
    onEmbedNavigate: list[ButtonAction] = []
    timer: Optional[TimerTrigger] = None


class WireframeDoc(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schemaVersion: Literal[1] = 1
    brand: Optional[str] = None  # branding.id, or None = tenant default
    # Page style preset (platform catalog name, see static/style_presets.js).
    # None = inherit the tenant default (branding.default_style_preset);
    # 'none' = explicitly plain (opt out of the tenant default). Unknown
    # names degrade to plain rendering — the shell resolves, never errors.
    stylePreset: Optional[str] = None
    layout: list[Section] = []
    # Independent per-breakpoint trees (mobile 4-col, tablet 12-col). None —
    # the common case — means no breakpoint has been authored. See the module
    # docstring for the fallback contract.
    breakpoints: Optional[Breakpoints] = None
    # Page-scoped modal surfaces. Addressed by id from button/row openModal
    # actions. A page can declare zero or many modals; they don't appear on
    # the layout grid until triggered.
    modals: list[ModalComponent] = []
    # Page-scoped custom Actions (see Action above). Referenced by
    # ButtonRunActionAction entries. Empty list when the page has no
    # custom actions authored.
    actions: list[Action] = []
    # Page lifecycle trigger hooks. Each slot fires the listed actions at
    # the corresponding moment in the page's lifecycle.
    pageTriggers: PageTriggers = Field(default_factory=PageTriggers)


def empty_wireframe_doc() -> dict:
    """Return a fresh, empty WireframeDoc as a plain dict (jsonb-ready)."""
    return WireframeDoc().model_dump()


# ───── Validation ───────────────────────────────────────────────────────────

# A field reference inside one of these components may use dotted notation
# to traverse relationships at read time. The model resolves the join.
READ_DOTTED_OK = {'table', 'cardGrid', 'kanban', 'detail', 'kpi', 'chart', 'filterBar', 'blockText'}

# Writes never traverse relationships — you can't write through a join in
# this grammar, so dotted refs are rejected here even though the type is str.
# 'detail' in 'edit'/'create' mode is a write surface; the validator handles
# the per-mode dotted-ref policy inline (see validate_component for 'detail').
WRITE_DOT_FORBIDDEN: set[str] = set()


_TOKEN_RE = re.compile(r'\{\{([^{}]+)\}\}')


def _validate_text_tokens(
    text: str,
    allowed_connection_ids: set,
    catalog_lookup: 'CatalogLookup',
    path: str,
    result: 'ValidationResult',
    parent_source: 'Optional[SourceRef]' = None,
) -> None:
    """Parse {{...}} tokens out of `text` and validate each against the
    page's catalog.

    Token grammar:
      - Full form (always valid):
          {{schema.table.field}}            direct field — 3 segments
          {{schema.table.relation.field}}   one-hop      — 4 segments
      - Shorthand (only valid when `parent_source` is set, e.g. inside a
        Table rowTemplate, Detail layout, or other data container):
          {{field}}            direct field on parent_source — 1 segment
          {{relation.field}}   one-hop on parent_source      — 2 segments

    Shorthand at the page level (no parent_source) is rejected.

    Errors are appended to `result` with the given path prefix; this
    function never raises.
    """
    if not text:
        return
    for m in _TOKEN_RE.finditer(text):
        body = m.group(1).strip()
        token_display = '{{' + body + '}}'
        if not body:
            result.add(path, f"Malformed token {token_display}: empty token body")
            continue
        parts = body.split('.')

        qualified_table = None
        field_path = None

        if len(parts) >= 3:
            # Full form
            if len(parts) > 4:
                result.add(
                    path,
                    f"Token {token_display}: more than one relationship hop "
                    "(only schema.table.field and schema.table.relation.field are supported)",
                )
                continue
            qualified_table = parts[0] + '.' + parts[1]
            field_path = parts[2:]
        else:
            # Shorthand — needs parent_source
            if parent_source is None:
                result.add(
                    path,
                    f"Token {token_display}: shorthand syntax requires the component to be "
                    "inside a data container (Detail layout, Table row template, etc.). "
                    "At the page level, use full form {{schema.table.field}}.",
                )
                continue
            qualified_table = parent_source.table
            field_path = parts

        cat = None
        for conn_id in allowed_connection_ids:
            cat = catalog_lookup(conn_id, qualified_table)
            if cat is not None:
                break
        if cat is None:
            result.add(
                path,
                f"Token {token_display}: table {qualified_table!r} not found in any page connection",
            )
            continue

        if len(field_path) == 1:
            field_name = field_path[0]
            if field_name not in cat['fields']:
                result.add(
                    path,
                    f"Token {token_display}: field {field_name!r} not found on {qualified_table}",
                )
        elif len(field_path) == 2:
            relation, field_name = field_path
            joins = cat.get('joins') or {}
            join = joins.get(relation)
            if not join:
                avail = sorted(joins.keys())
                hint = f" (known relations: {', '.join(avail)})" if avail else \
                       " (no relationships configured on this table)"
                result.add(
                    path,
                    f"Token {token_display}: no relation {relation!r} on {qualified_table}{hint}",
                )
                continue
            right_fields = join.get('fields') or set()
            if field_name not in right_fields:
                result.add(
                    path,
                    f"Token {token_display}: field {field_name!r} not found on "
                    f"joined table {join.get('right_table', '?')!r}",
                )
        else:
            result.add(path, f"Malformed token {token_display}: invalid field path")


CatalogLookup = Callable[[str, str], Optional[dict]]
"""Callable signature: (connection_id, 'schema.table') -> dict | None.

Returns None when the table isn't accessible to the user. On success the dict
holds at least:

  fields: set[str]
      Bare field names on the parent table the user can read.

  joins: dict[str, dict]   (optional)
      Maps relation label -> { 'right_table': 'schema.table',
                               'fields': set[str] }
      The label is the dotted-ref prefix (e.g. 'customer' for `customer.name`)
      and 'fields' is the set of names on the right-side table visible to the
      user. Missing/empty means no joins are configured for this table.

Validator caps relationship traversal at ONE hop: `customer.name` ✓,
`customer.organization.name` ✗.
"""


class ValidationIssue(BaseModel):
    path: str
    message: str


class ValidationResult(BaseModel):
    ok: bool
    errors: list[ValidationIssue] = []

    def add(self, path: str, message: str) -> None:
        self.errors.append(ValidationIssue(path=path, message=message))
        self.ok = False


def validate_wireframe_doc(
    doc: dict,
    allowed_connection_ids: set[str],
    catalog_lookup: CatalogLookup,
) -> ValidationResult:
    """Validate a WireframeDoc against connection scope and the live catalog.

    Pydantic handles shape validation when constructing WireframeDoc. This
    function adds the semantic checks the model can't enforce structurally:

    - Every SourceRef.connectionId must be in allowed_connection_ids.
    - Every SourceRef.table must be visible in the catalog for that connection.
    - Bare (non-dotted) field references must exist on the parent table.
    - Dotted field references must traverse exactly one hop via a configured
      join: the head is a relation label, the tail is a real field on the
      right-side table.
    - Write surfaces (Detail.layout inputs, Image input mode, etc.) and
      Button.action.create reject dotted refs entirely.
    - Component.gridLayout.col/row are 1-indexed; col+colSpan ≤ 25, row+rowSpan ≤ 25.
    - All node ids across the tree are unique.
    - Unbound data widgets (source is None) — flagged but not fatal here; the
      Build pipeline rejects unbound widgets, but drafts can be incomplete.
    """
    result = ValidationResult(ok=True)

    try:
        wf = WireframeDoc(**doc)
    except Exception as exc:
        result.add('$', f'Shape validation failed: {exc}')
        return result

    # Id uniqueness is scoped PER TREE: within one tree's sections plus the
    # global modals, ids must be unique. The same id in the desktop tree and
    # an authored breakpoint tree is legal and expected (a derived mobile
    # tree keeps ids so bindings/actions/deep-links keep working). seen_ids
    # is re-seeded from the modal-scope base before each tree's walk.
    seen_ids: set[str] = set()

    def check_id(node_id: str, path: str) -> None:
        if node_id in seen_ids:
            result.add(path, f'Duplicate node id: {node_id}')
        seen_ids.add(node_id)

    def check_grid_bounds(layout: GridLayout, path: str, max_cols: int = 24, max_rows: int = 24) -> None:
        if layout.col < 1 or layout.col > max_cols:
            result.add(f'{path}.col', f'col must be in 1..{max_cols}, got {layout.col}')
        if layout.row < 1 or layout.row > max_rows:
            result.add(f'{path}.row', f'row must be in 1..{max_rows}, got {layout.row}')
        if layout.colSpan < 1 or layout.col + layout.colSpan - 1 > max_cols:
            result.add(f'{path}.colSpan', f'col+colSpan exceeds grid width ({max_cols})')
        if layout.rowSpan < 1 or layout.row + layout.rowSpan - 1 > max_rows:
            result.add(f'{path}.rowSpan', f'row+rowSpan exceeds grid height ({max_rows})')

    def validate_source(source: SourceRef, path: str) -> Optional[dict]:
        if source.connectionId not in allowed_connection_ids:
            result.add(path, f"Connection {source.connectionId!r} is not attached to this page")
            return None
        cat = catalog_lookup(source.connectionId, source.table)
        if cat is None:
            result.add(path, f"Table {source.table!r} not found or not visible in connection {source.connectionId}")
            return None
        return cat

    def validate_field(field: str, cat: Optional[dict], path: str, dotted_ok: bool) -> None:
        if not field:
            result.add(path, 'Empty field reference')
            return
        if '.' in field:
            if not dotted_ok:
                result.add(path, f"Dotted field reference {field!r} not allowed here (writes can't traverse relationships)")
                return
            # One-hop cap: more than one dot is invalid.
            if field.count('.') > 1:
                result.add(path, f"Dotted field reference {field!r} traverses more than one hop "
                                  f"(only single-hop joins like 'customer.name' are supported)")
                return
            if cat is None:
                return  # source already flagged elsewhere
            head, tail = field.split('.', 1)
            joins = cat.get('joins') or {}
            join = joins.get(head)
            if not join:
                avail = sorted(joins.keys())
                hint = f" (known relations: {', '.join(avail)})" if avail else \
                       " (no relationships configured for this table)"
                result.add(path, f"Unknown relation {head!r} in {field!r}{hint}")
                return
            right_fields = join.get('fields') or set()
            if tail not in right_fields:
                result.add(path, f"Field {tail!r} not found on joined table {join.get('right_table', '?')!r}")
        else:
            if cat is not None and field not in cat['fields']:
                result.add(path, f"Field {field!r} not found on {cat.get('table_name', 'table')}")

    def validate_component(
        comp,
        path: str,
        max_cols: int = 24,
        max_rows: int = 24,
        parent_source: Optional[SourceRef] = None,
    ) -> None:
        check_id(comp.id, f'{path}.id')
        if hasattr(comp, 'gridLayout') and comp.gridLayout is not None:
            check_grid_bounds(comp.gridLayout, f'{path}.gridLayout', max_cols, max_rows)

        kind = comp.kind

        if kind in ('divider', 'verticalLine', 'aiPanel', 'login', 'logout', 'sso'):
            # Truly source-less kinds with no data references in their text.
            return

        if kind == 'text':
            # Text content may contain mail-merge tokens. Full form tokens
            # name their own table; shorthand tokens (1-2 segments) resolve
            # against parent_source (the enclosing container's bound table).
            if hasattr(comp, 'text') and comp.text:
                _validate_text_tokens(
                    comp.text, allowed_connection_ids, catalog_lookup,
                    f'{path}.text', result, parent_source=parent_source,
                )
            return

        if kind == 'blockText':
            # BlockText: authored HTML may contain mail-merge tokens; bound
            # mode (source+field set) shows one record's full HTML field.
            if comp.text:
                _validate_text_tokens(
                    comp.text, allowed_connection_ids, catalog_lookup,
                    f'{path}.text', result, parent_source=parent_source,
                )
            if comp.source is not None:
                cat = validate_source(comp.source, f'{path}.source')
                if comp.field:
                    validate_field(comp.field, cat, f'{path}.field', dotted_ok=True)
            return

        if kind == 'image':
            # Decorative mode (no source): nothing to validate against the
            # catalog — `src` is a literal URL.
            # Input mode (source + field set): validate the binding. Image
            # input is a write surface (writes a URL string back to the
            # bound column), so dotted refs are forbidden — same policy
            # as Detail in edit mode.
            if comp.source is None:
                return
            cat = validate_source(comp.source, f'{path}.source')
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok=False)
            return

        if kind == 'tabs':
            # Inner-grid bounds are auto-derived: tab strip claims row 1, the
            # remaining (rowSpan-1) rows × colSpan cols form the tab canvas.
            # Tabs has no source itself — pass parent_source through so
            # shorthand tokens inside a Tab inside a Detail still resolve
            # against the Detail.
            cgl = comp.gridLayout or GridLayout()
            inner_cols = cgl.colSpan
            inner_rows = max(1, cgl.rowSpan - 1)
            for i, tab in enumerate(comp.tabs):
                check_id(tab.id, f'{path}.tabs[{i}].id')
                for j, child in enumerate(tab.components):
                    validate_component(
                        child,
                        f'{path}.tabs[{i}].components[{j}]',
                        max_cols=inner_cols,
                        max_rows=inner_rows,
                        parent_source=parent_source,
                    )
            return

        if kind == 'button':
            # `action` is a list of ButtonAction (legacy single→list coerced
            # at parse time). Walk it so create-actions with explicit sources
            # are catalog-validated.
            for a_idx, a in enumerate(comp.action or []):
                if getattr(a, 'type', None) == 'create' and getattr(a, 'source', None) is not None:
                    validate_source(a.source, f'{path}.action[{a_idx}].source')
            return

        if kind == 'iconButton':
            for a_idx, a in enumerate(comp.action or []):
                if getattr(a, 'type', None) == 'create' and getattr(a, 'source', None) is not None:
                    validate_source(a.source, f'{path}.action[{a_idx}].source')
            # State binding lives on the row record at row-template-time, so
            # there's no source to validate here. The row-template validator
            # (future) will enforce stateField against the row's table.
            return

        # Unbound data widgets (still being sketched) have no source. Skip
        # field-level checks; the missing source will surface at Build time.
        if comp.source is None:
            return
        cat = validate_source(comp.source, f'{path}.source')
        dotted_ok = kind in READ_DOTTED_OK

        if kind == 'table':
            # Header strip — components placed in a 12×1 grid; recurse with
            # those bounds so cell gridLayouts are checked.
            # Row template iterates the table's source one record at a time,
            # so cells inside it inherit comp.source as their parent_source
            # for shorthand token resolution. Header cells follow the same
            # rule (a column heading might say "{{name}}" using shorthand).
            if comp.headerStrip is not None:
                hs = comp.headerStrip
                for j, child in enumerate(hs.components):
                    validate_component(
                        child,
                        f'{path}.headerStrip.components[{j}]',
                        max_cols=hs.cols, max_rows=1,
                        parent_source=comp.source,
                    )
            # Row template — components placed in a cols × rows grid.
            rt = comp.rowTemplate
            for j, child in enumerate(rt.components):
                validate_component(
                    child,
                    f'{path}.rowTemplate.components[{j}]',
                    max_cols=rt.cols, max_rows=rt.rows,
                    parent_source=comp.source,
                )
        elif kind == 'cardGrid':
            if comp.titleField:
                validate_field(comp.titleField, cat, f'{path}.titleField', dotted_ok)
            for i, fld in enumerate(comp.bodyFields):
                validate_field(fld, cat, f'{path}.bodyFields[{i}]', dotted_ok)
            if comp.imageField is not None:
                validate_field(comp.imageField, cat, f'{path}.imageField', dotted_ok)
        elif kind == 'kanban':
            if comp.groupBy:
                validate_field(comp.groupBy, cat, f'{path}.groupBy', dotted_ok)
            if comp.titleField:
                validate_field(comp.titleField, cat, f'{path}.titleField', dotted_ok)
            for i, fld in enumerate(comp.bodyFields):
                validate_field(fld, cat, f'{path}.bodyFields[{i}]', dotted_ok)
            if comp.cardOrderField:
                # Write target (position PATCHes) — direct column only.
                validate_field(comp.cardOrderField, cat,
                               f'{path}.cardOrderField', dotted_ok=False)
            if comp.columnsSource is not None:
                # Column set bound to a related table's rows. Label/key
                # must be direct columns on THAT table.
                cols_cat = validate_source(comp.columnsSource, f'{path}.columnsSource')
                if not comp.columnsLabelField or not comp.columnsKeyField:
                    result.add(
                        f'{path}.columnsSource',
                        'columnsSource requires both columnsLabelField and '
                        'columnsKeyField',
                    )
                if comp.columnsLabelField:
                    validate_field(comp.columnsLabelField, cols_cat,
                                   f'{path}.columnsLabelField', dotted_ok=False)
                if comp.columnsKeyField:
                    validate_field(comp.columnsKeyField, cols_cat,
                                   f'{path}.columnsKeyField', dotted_ok=False)
                if comp.columnsOrderField:
                    validate_field(comp.columnsOrderField, cols_cat,
                                   f'{path}.columnsOrderField', dotted_ok=False)
                if not comp.groupBy:
                    result.add(
                        f'{path}.groupBy',
                        'columnsSource requires groupBy (the card field '
                        'matched against columnsKeyField)',
                    )
        elif kind == 'detail':
            # Layout grid: recurse into placed components. Inner grid bounds
            # mirror the detail's outer placement (Tabs-style auto-derive).
            # Detail's source is the parent_source for its inner components;
            # a Text inside a project Detail can use shorthand {{name}} to
            # mean projects.name.
            cgl = comp.gridLayout or GridLayout()
            inner_cols = cgl.colSpan
            inner_rows = max(1, cgl.rowSpan)
            for j, child in enumerate(comp.layout.components):
                validate_component(
                    child,
                    f'{path}.layout.components[{j}]',
                    max_cols=inner_cols, max_rows=inner_rows,
                    parent_source=comp.source,
                )
        elif kind == 'kpi':
            if comp.metric:
                validate_field(comp.metric, cat, f'{path}.metric', dotted_ok)
            if comp.metric2:
                validate_field(comp.metric2, cat, f'{path}.metric2', dotted_ok)
            if comp.sparklineField:
                validate_field(comp.sparklineField, cat, f'{path}.sparklineField', dotted_ok)
            if comp.sparklineDateField:
                validate_field(comp.sparklineDateField, cat, f'{path}.sparklineDateField', dotted_ok)
        elif kind == 'chart':
            if comp.xAxis:
                validate_field(comp.xAxis, cat, f'{path}.xAxis', dotted_ok)
            if comp.yAxis:
                validate_field(comp.yAxis, cat, f'{path}.yAxis', dotted_ok)
            if comp.seriesField:
                validate_field(comp.seriesField, cat, f'{path}.seriesField', dotted_ok)
        elif kind == 'filterBar':
            for i, fld in enumerate(comp.fields):
                # comp.fields is list[FilterField]; each carries .field and
                # .type. Only the column name is validated against the
                # catalog — the type is structural.
                validate_field(fld.field, cat, f'{path}.fields[{i}].field', dotted_ok)
                if fld.emit == 'record':
                    # Record emit is an entity pick — only a dropdown can
                    # present rows, and the label must be a direct column
                    # (the option's value is the row id).
                    if fld.type != 'dropdown':
                        result.add(
                            f'{path}.fields[{i}].emit',
                            "emit='record' requires type='dropdown' "
                            "(a search box can't select a row)",
                        )
                    if '.' in fld.field:
                        result.add(
                            f'{path}.fields[{i}].field',
                            "emit='record' requires a direct column as the "
                            "option label (dotted refs not supported here)",
                        )
        elif kind == 'richTextEditor':
            # Single field, write target — dotted refs forbidden (writes can't
            # traverse joins).
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok=False)
        elif kind == 'blockText':
            # Bound mode: validate the optional source/field. Authored mode
            # has neither set and skips validation.
            if comp.source and comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok)
        elif kind == 'input':
            # readOnly Input is a display surface (parallels Detail mode='view'),
            # so dotted refs are allowed. An editable Input is a write target,
            # so dotted refs are rejected — writes can't traverse joins.
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field',
                               dotted_ok=(dotted_ok and comp.readOnly))
            # Dropdown options — separately-sourced reference data.
            if comp.optionsSource is not None:
                opts_cat = validate_source(comp.optionsSource, f'{path}.optionsSource')
                if comp.optionsLabelField:
                    validate_field(
                        comp.optionsLabelField, opts_cat,
                        f'{path}.optionsLabelField', dotted_ok=False,
                    )
                if comp.optionsValueField:
                    validate_field(
                        comp.optionsValueField, opts_cat,
                        f'{path}.optionsValueField', dotted_ok=False,
                    )
        elif kind == 'checkbox':
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok=False)

    def validate_section(sec: Section, path: str, max_cols: int = 24, max_rows: int = 24) -> None:
        check_id(sec.id, f'{path}.id')
        for i, comp in enumerate(sec.components):
            validate_component(comp, f'{path}.components[{i}]', max_cols=max_cols, max_rows=max_rows)

    # Modals first — they're global (shared by every tree), so their ids form
    # the base id-scope each tree's walk is seeded with. Inner components
    # validate on the modal's own grid (gridCols × gridRows); modals don't
    # claim cells on any section grid.
    modal_ids: set[str] = set()
    for mi, modal in enumerate(wf.modals):
        path = f'modals[{mi}]'
        check_id(modal.id, f'{path}.id')
        if modal.id in modal_ids:
            result.add(f'{path}.id', f'duplicate modal id {modal.id!r}')
        modal_ids.add(modal.id)
        for ci, comp in enumerate(modal.components):
            validate_component(
                comp, f'{path}.components[{ci}]',
                max_cols=modal.gridCols, max_rows=modal.gridRows,
            )
    shared_ids = set(seen_ids)

    # Every tree: desktop (doc.layout) plus each authored breakpoint tree,
    # walked with its own grid bounds and its own id scope. Non-desktop rows
    # bound at MAX_ROWS, not 24 — stacked trees are legitimately tall.
    def _authored_trees():
        yield 'layout', wf.layout, 24, 24
        bp = wf.breakpoints
        if bp is not None:
            for vp in ('mobile', 'tablet'):
                tree = getattr(bp, vp)
                if tree is not None:
                    yield (f'breakpoints.{vp}.layout', tree.layout,
                           grid_spec.VIEWPORTS[vp]['cols'], grid_spec.MAX_ROWS)

    for tree_path, sections, tree_cols, tree_rows in _authored_trees():
        seen_ids.clear()
        seen_ids.update(shared_ids)
        for i, sec in enumerate(sections):
            validate_section(sec, f'{tree_path}[{i}]', max_cols=tree_cols, max_rows=tree_rows)

    # openModal / rowOpenModal targets must reference a real modal id.
    def check_modal_targets(comp, path: str) -> None:
        kind = getattr(comp, 'kind', None)
        if kind == 'button' or kind == 'iconButton':
            act = getattr(comp, 'action', None)
            t = getattr(act, 'type', None) if act else None
            if t in ('openModal', 'rowOpenModal'):
                if act.targetId not in modal_ids:
                    result.add(
                        f'{path}.action.targetId',
                        f'unknown modal id {act.targetId!r} '
                        f'(known: {sorted(modal_ids) or "none"})',
                    )
        # Whole-row click action targeting a modal — for Table, CardGrid,
        # and Kanban. rowActionTarget must resolve when rowAction='openModal'.
        if kind in ('table', 'cardGrid', 'kanban'):
            ra = getattr(comp, 'rowAction', None)
            tgt = getattr(comp, 'rowActionTarget', None)
            if ra == 'openModal':
                if not tgt:
                    result.add(
                        f'{path}.rowActionTarget',
                        "rowAction='openModal' requires rowActionTarget (modal id)",
                    )
                elif tgt not in modal_ids:
                    result.add(
                        f'{path}.rowActionTarget',
                        f'unknown modal id {tgt!r} '
                        f'(known: {sorted(modal_ids) or "none"})',
                    )
        if kind == 'kanban' and getattr(comp, 'addAction', None) == 'openModal':
            atgt = getattr(comp, 'addActionTarget', None)
            if not atgt:
                result.add(
                    f'{path}.addActionTarget',
                    "addAction='openModal' requires addActionTarget (modal id)",
                )
            elif atgt not in modal_ids:
                result.add(
                    f'{path}.addActionTarget',
                    f'unknown modal id {atgt!r} '
                    f'(known: {sorted(modal_ids) or "none"})',
                )
        # Recurse into containers.
        if kind == 'tabs':
            for ti, tab in enumerate(getattr(comp, 'tabs', []) or []):
                for ci, child in enumerate(getattr(tab, 'components', []) or []):
                    check_modal_targets(child, f'{path}.tabs[{ti}].components[{ci}]')
        elif kind == 'detail':
            layout = getattr(comp, 'layout', None)
            if layout is not None:
                for ci, child in enumerate(layout.components):
                    check_modal_targets(child, f'{path}.layout.components[{ci}]')
        elif kind == 'table':
            hs = getattr(comp, 'headerStrip', None)
            if hs is not None:
                for ci, child in enumerate(hs.components):
                    check_modal_targets(child, f'{path}.headerStrip.components[{ci}]')
            rt = getattr(comp, 'rowTemplate', None)
            if rt is not None:
                for ci, child in enumerate(rt.components):
                    check_modal_targets(child, f'{path}.rowTemplate.components[{ci}]')

    for tree_path, sections, _cols, _rows in _authored_trees():
        for si, sec in enumerate(sections):
            for ci, comp in enumerate(sec.components):
                check_modal_targets(comp, f'{tree_path}[{si}].components[{ci}]')
    for mi, modal in enumerate(wf.modals):
        for ci, comp in enumerate(modal.components):
            check_modal_targets(comp, f'modals[{mi}].components[{ci}]')

    return result
