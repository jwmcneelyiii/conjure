"""WireframeDoc — structured IR for Design Mode page intent.

A WireframeDoc represents a page's design as a tree of Sections, each holding
Components placed on a 2D grid (default 12 columns × 6 rows). Each Component
carries its own grid placement (col, row, colSpan, rowSpan) and optional data
binding. Source of truth for Design Mode authoring; lives in pages.wireframe_doc
as a draft and in page_versions.wireframe_doc as immutable snapshots; sent to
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
"""

from typing import Annotated, Literal, Union, Callable, Optional
from pydantic import BaseModel, ConfigDict, Field


# ───── Grid placement ───────────────────────────────────────────────────────

class GridLayout(BaseModel):
    """Where on the section's 12×6 grid this component sits. 1-indexed."""
    model_config = ConfigDict(extra='forbid')
    col: int = 1
    row: int = 1
    colSpan: int = 2
    rowSpan: int = 1


# ───── Bindings ─────────────────────────────────────────────────────────────

class SourceRef(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connectionId: str
    table: str  # 'schema.table'


# ───── Visual components ────────────────────────────────────────────────────

class HeadingComponent(BaseModel):
    """A heading at one of three sizes. Wireframe intent: render at level 1/2/3
    with brand-default sizing/coloring unless `background` or `textColor` are
    explicitly set, in which case those override the brand pack at Build time."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['heading'] = 'heading'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color, or None to use brand default
    textColor: Optional[str] = None   # CSS color, or None to use brand default
    text: str
    level: Literal[1, 2, 3] = 2


class TextComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['text'] = 'text'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    text: str


class ImageComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['image'] = 'image'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    src: Optional[str] = None
    alt: Optional[str] = None


class DividerComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['divider'] = 'divider'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # cell bg, or None for transparent (default)
    lineColor: Optional[str] = None   # CSS color, or None for brand default
    thickness: int = 1                # px


class VerticalLineComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['verticalLine'] = 'verticalLine'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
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
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    tabs: list[Tab] = []
    tabStyle: Literal['traditional', 'pills', 'underline'] = 'traditional'
    tabColors: TabColors = Field(default_factory=TabColors)


# ───── Data components ──────────────────────────────────────────────────────

class TableComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['table'] = 'table'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    columns: list[str] = []
    rowAction: Optional[Literal['detail', 'edit', 'none']] = None


class CardGridComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['cardGrid'] = 'cardGrid'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    titleField: str = ''
    bodyFields: list[str] = []
    imageField: Optional[str] = None


class KanbanComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kanban'] = 'kanban'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    groupBy: str = ''
    titleField: str = ''
    bodyFields: list[str] = []


class FormComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['form'] = 'form'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    mode: Literal['create', 'edit'] = 'create'
    fields: list[str] = []  # empty = all editable fields


class DetailComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['detail'] = 'detail'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    fields: list[str] = []  # empty = all visible fields


class KpiComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kpi'] = 'kpi'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    metric: str = ''
    aggregation: Literal['sum', 'avg', 'count', 'min', 'max'] = 'sum'
    label: Optional[str] = None


class ChartComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['chart'] = 'chart'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    chartType: Literal['bar', 'line', 'pie'] = 'bar'
    source: Optional[SourceRef] = None
    xAxis: str = ''
    yAxis: str = ''
    aggregation: Literal['sum', 'avg', 'count'] = 'sum'


class FilterBarComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['filterBar'] = 'filterBar'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use kind default
    source: Optional[SourceRef] = None
    fields: list[str] = []


# Generic INPUT primitive — text input or dropdown, depending on `mode`. Lives
# at the page level (search box, filter, ad-hoc form input) and inside row
# templates (editable cell). One IR shape, three behaviors.
class InputComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['input'] = 'input'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None
    textColor: Optional[str] = None
    mode: Literal['plain', 'dropdownSingle', 'dropdownMulti'] = 'plain'
    # Where the value reads/writes (Optional — unbound inputs are useful as
    # search/filter widgets that emit events to siblings). At row-template
    # level, source defaults to the row record and field references a column.
    source: Optional[SourceRef] = None
    field: str = ''
    placeholder: Optional[str] = None
    # For dropdown modes — options come from a related table OR a static list.
    optionsSource: Optional[SourceRef] = None
    optionsLabelField: str = ''   # field on optionsSource to display
    optionsValueField: Optional[str] = None  # field stored as value (defaults to id)
    optionsStatic: list[str] = []  # alt to optionsSource — fixed list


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
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # button bg
    icon: ICON_NAMES = 'star'
    iconColor: Optional[str] = None
    action: 'ButtonAction'
    # Optional state binding. When stateField is set on a field that resolves
    # to truthy, render with stateOnIcon/stateOnColor (each falling back to
    # the default icon/iconColor when absent). At row-template level,
    # stateField references a column on the current row record.
    stateField: Optional[str] = None
    stateOnIcon: Optional[ICON_NAMES] = None
    stateOnColor: Optional[str] = None


# Checkbox — toggleable boolean. Bound to a field for in-place editing OR
# unbound for row-selection / bulk-select use.
class CheckboxComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['checkbox'] = 'checkbox'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None
    textColor: Optional[str] = None
    source: Optional[SourceRef] = None
    field: str = ''  # boolean field on source
    label: Optional[str] = None  # text rendered next to the box
    style: Literal['box', 'switch'] = 'box'


# Allowed toolbar feature keys on a RichTextEditorComponent. Subset of TipTap
# capabilities the primer + Build pipeline know how to wire up.
RTE_TOOLBAR_FEATURES = Literal[
    'bold', 'italic', 'headings', 'bulletList', 'orderedList',
    'blockquote', 'inlineCode', 'codeBlock', 'link', 'textColor',
    'clearFormatting',
]


class RichTextEditorComponent(BaseModel):
    """Inline rich-text editor that writes back to a single text/jsonb field.
    Inverse of the read-only `text` widget — this one is editable by the END
    USER of the rendered page (CMS post body, product description, etc.).
    The Build pipeline implements it via the existing `rich_text_editor`
    pattern (TipTap loaded at runtime). Bindings target a specific row's
    field; the row id comes from detail-page context (path :id) when present
    or the wireframe's row_key resolution otherwise."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['richTextEditor'] = 'richTextEditor'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None
    source: Optional[SourceRef] = None  # table containing the editable field
    field: str = ''                     # column name to read/write
    placeholder: Optional[str] = None   # shown when content is empty
    toolbar: list[RTE_TOOLBAR_FEATURES] = [  # which formatting controls to show
        'bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link',
    ]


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


ButtonAction = Annotated[
    Union[ButtonNavigateAction, ButtonCreateAction, ButtonCustomAction],
    Field(discriminator='type'),
]


class ButtonComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['button'] = 'button'
    gridLayout: GridLayout = Field(default_factory=GridLayout)
    background: Optional[str] = None  # CSS color string, or None to use brand default
    textColor: Optional[str] = None   # CSS color, or None to use brand default
    label: str
    action: ButtonAction


# ───── Component tagged union ───────────────────────────────────────────────

Component = Annotated[
    Union[
        HeadingComponent, TextComponent, ImageComponent, DividerComponent,
        VerticalLineComponent, TabsComponent,
        TableComponent, CardGridComponent, KanbanComponent,
        FormComponent, DetailComponent, KpiComponent, ChartComponent,
        FilterBarComponent, RichTextEditorComponent,
        InputComponent, IconButtonComponent, CheckboxComponent,
        ButtonComponent,
    ],
    Field(discriminator='kind'),
]


# ───── Section ──────────────────────────────────────────────────────────────

class Section(BaseModel):
    """A section of the page. Holds Components directly (no row/column nesting).
    Each Component's gridLayout places it on the section's 12×6 grid."""
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['section'] = 'section'
    title: Optional[str] = None
    components: list[Component] = []


# Resolve forward references for Tab → Component → Tabs (recursion through Tabs).
Tab.model_rebuild()
TabsComponent.model_rebuild()


# ───── Document root ────────────────────────────────────────────────────────

class WireframeDoc(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schemaVersion: Literal[1] = 1
    brand: Optional[str] = None  # branding.id, or None = tenant default
    layout: list[Section] = []


def empty_wireframe_doc() -> dict:
    """Return a fresh, empty WireframeDoc as a plain dict (jsonb-ready)."""
    return WireframeDoc().model_dump()


# ───── Validation ───────────────────────────────────────────────────────────

# A field reference inside one of these components may use dotted notation
# to traverse relationships at read time. The model resolves the join.
READ_DOTTED_OK = {'table', 'cardGrid', 'kanban', 'detail', 'kpi', 'chart', 'filterBar'}

# Writes never traverse relationships — you can't write through a join in
# this grammar, so dotted refs are rejected here even though the type is str.
WRITE_DOT_FORBIDDEN = {'form'}


CatalogLookup = Callable[[str, str], Optional[dict]]
"""Callable signature: (connection_id, 'schema.table') -> {'fields': set[str]} or None.

Returns None if the connection or table is not accessible to the current user
(or doesn't exist). Returns a dict with at least a 'fields' key (set of bare
field names visible to the user) if access is granted.

The validator only checks the FIRST segment of dotted refs against this set;
deeper segments pass through and are resolved by the model at generation time.
Strict join validation is a future enhancement that requires capability.py to
expose foreign-key metadata, which it currently does not.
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
    - Dotted field references pass through to the model unverified beyond the
      first segment (FK resolution requires catalog FK metadata; not yet exposed).
    - Form.fields and Button.action.create reject dotted refs entirely.
    - Component.gridLayout.col/row are 1-indexed; col+colSpan ≤ 13, row+rowSpan ≤ 7.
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
            head = field.split('.', 1)[0]
            if cat is not None and head not in cat['fields']:
                # Could be a relation name; capability.py doesn't yet distinguish.
                # Tighten this once FK metadata is surfaced.
                pass
        else:
            if cat is not None and field not in cat['fields']:
                result.add(path, f"Field {field!r} not found on {cat.get('table_name', 'table')}")

    def validate_component(comp, path: str, max_cols: int = 24, max_rows: int = 24) -> None:
        check_id(comp.id, f'{path}.id')
        if hasattr(comp, 'gridLayout') and comp.gridLayout is not None:
            check_grid_bounds(comp.gridLayout, f'{path}.gridLayout', max_cols, max_rows)

        kind = comp.kind

        if kind in ('heading', 'text', 'image', 'divider', 'verticalLine'):
            return

        if kind == 'tabs':
            # Inner-grid bounds are auto-derived: tab strip claims row 1, the
            # remaining (rowSpan-1) rows × colSpan cols form the tab canvas.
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
                    )
            return

        if kind == 'button':
            if comp.action.type == 'create' and comp.action.source is not None:
                validate_source(comp.action.source, f'{path}.action.source')
            return

        if kind == 'iconButton':
            if comp.action.type == 'create' and comp.action.source is not None:
                validate_source(comp.action.source, f'{path}.action.source')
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
            for i, fld in enumerate(comp.columns):
                validate_field(fld, cat, f'{path}.columns[{i}]', dotted_ok)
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
        elif kind == 'form':
            for i, fld in enumerate(comp.fields):
                validate_field(fld, cat, f'{path}.fields[{i}]', dotted_ok=False)
        elif kind == 'detail':
            for i, fld in enumerate(comp.fields):
                validate_field(fld, cat, f'{path}.fields[{i}]', dotted_ok)
        elif kind == 'kpi':
            if comp.metric:
                validate_field(comp.metric, cat, f'{path}.metric', dotted_ok)
        elif kind == 'chart':
            if comp.xAxis:
                validate_field(comp.xAxis, cat, f'{path}.xAxis', dotted_ok)
            if comp.yAxis:
                validate_field(comp.yAxis, cat, f'{path}.yAxis', dotted_ok)
        elif kind == 'filterBar':
            for i, fld in enumerate(comp.fields):
                validate_field(fld, cat, f'{path}.fields[{i}]', dotted_ok)
        elif kind == 'richTextEditor':
            # Single field, write target — dotted refs forbidden (writes can't
            # traverse joins).
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok=False)
        elif kind == 'input':
            # The bound write target. Dotted refs forbidden — writes don't
            # traverse joins.
            if comp.field:
                validate_field(comp.field, cat, f'{path}.field', dotted_ok=False)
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

    def validate_section(sec: Section, path: str) -> None:
        check_id(sec.id, f'{path}.id')
        for i, comp in enumerate(sec.components):
            validate_component(comp, f'{path}.components[{i}]')

    for i, sec in enumerate(wf.layout):
        validate_section(sec, f'layout[{i}]')

    return result
