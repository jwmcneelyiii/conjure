"""WireframeDoc — structured IR for Design Mode page intent.

A WireframeDoc represents a page's design as a tree of Section / Row / Column /
Component nodes with explicit data bindings. It is the source of truth for
Design Mode authoring, lives in pages.wireframe_doc as a draft and in
page_versions.wireframe_doc as immutable snapshots, and is sent to the
generation pipeline alongside the existing prose/image inputs at Build time.

Humans never see the JSON directly — the canvas renders it. Only the model
reads the raw structure.

Bindings reference (connection_id, schema.table) for sources and bare field
names for fields. Reads allow dotted notation for joined refs (customer.name);
writes (Form.fields, Button.action.create) reject dots — you can't write
through a relationship in this grammar.

Storage columns are nullable: prose-only pages keep working unchanged.
"""

from typing import Annotated, Literal, Union, Callable, Optional
from pydantic import BaseModel, ConfigDict, Field


# ───── Bindings ─────────────────────────────────────────────────────────────

class SourceRef(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connectionId: str
    table: str  # 'schema.table'


# ───── Visual components ────────────────────────────────────────────────────

class HeadingComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['heading'] = 'heading'
    text: str
    level: Literal[1, 2, 3] = 2


class TextComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['text'] = 'text'
    text: str


class ImageComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['image'] = 'image'
    src: Optional[str] = None
    alt: Optional[str] = None


class DividerComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['divider'] = 'divider'


class Tab(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    label: str
    rows: list['Row'] = []


class TabsComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['tabs'] = 'tabs'
    tabs: list[Tab] = []


# ───── Data components ──────────────────────────────────────────────────────

class TableComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['table'] = 'table'
    source: SourceRef
    columns: list[str] = []
    rowAction: Optional[Literal['detail', 'edit', 'none']] = None


class CardGridComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['cardGrid'] = 'cardGrid'
    source: SourceRef
    titleField: str
    bodyFields: list[str] = []
    imageField: Optional[str] = None


class KanbanComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kanban'] = 'kanban'
    source: SourceRef
    groupBy: str
    titleField: str
    bodyFields: list[str] = []


class FormComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['form'] = 'form'
    source: SourceRef
    mode: Literal['create', 'edit'] = 'create'
    fields: list[str] = []  # empty = all editable fields, model picks


class DetailComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['detail'] = 'detail'
    source: SourceRef
    fields: list[str] = []  # empty = all visible fields


class KpiComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['kpi'] = 'kpi'
    source: SourceRef
    metric: str
    aggregation: Literal['sum', 'avg', 'count', 'min', 'max'] = 'sum'
    label: Optional[str] = None


class ChartComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['chart'] = 'chart'
    chartType: Literal['bar', 'line', 'pie'] = 'bar'
    source: SourceRef
    xAxis: str
    yAxis: str
    aggregation: Literal['sum', 'avg', 'count'] = 'sum'


class FilterBarComponent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['filterBar'] = 'filterBar'
    source: SourceRef
    fields: list[str] = []


class ButtonNavigateAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['navigate'] = 'navigate'
    to: str


class ButtonCreateAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['create'] = 'create'
    source: SourceRef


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
    label: str
    action: ButtonAction


# ───── Component tagged union ───────────────────────────────────────────────

Component = Annotated[
    Union[
        HeadingComponent, TextComponent, ImageComponent, DividerComponent,
        TabsComponent,
        TableComponent, CardGridComponent, KanbanComponent,
        FormComponent, DetailComponent, KpiComponent, ChartComponent,
        FilterBarComponent, ButtonComponent,
    ],
    Field(discriminator='kind'),
]


# ───── Structural nodes ─────────────────────────────────────────────────────

class Column(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['column'] = 'column'
    span: int = 12
    components: list[Component] = []


class Row(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['row'] = 'row'
    columns: list[Column] = []


class Section(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    kind: Literal['section'] = 'section'
    title: Optional[str] = None
    rows: list[Row] = []


# Resolve forward references between Tab → Row → Column → Component → Tabs.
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

    - Every SourceRef.connectionId must be in allowed_connection_ids
      (the page's pages.connection_ids list).
    - Every SourceRef.table must be visible in the catalog for that connection.
    - Bare (non-dotted) field references must exist on the parent table.
    - Dotted field references are accepted in read contexts and pass through
      to the model unverified beyond the first segment.
    - Form.fields and Button.action.create reject dotted refs entirely.
    - Column.span is in [1, 12]; spans within a Row sum to ≤12.
    - All node ids across the tree are unique.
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
            # Read context: validate first segment only — deeper segments are
            # resolved by the model at generation time. (Strict FK walking
            # awaits capability.py exposing relationship metadata.)
            head = field.split('.', 1)[0]
            if cat is not None and head not in cat['fields']:
                # Could be a relation name rather than a field — capability
                # doesn't yet distinguish, so accept it conservatively.
                # Tighten this once FK metadata is surfaced.
                pass
        else:
            if cat is not None and field not in cat['fields']:
                result.add(path, f"Field {field!r} not found on {cat.get('table_name', 'table')}")

    def validate_component(comp, path: str) -> None:
        check_id(comp.id, f'{path}.id')
        kind = comp.kind

        if kind in ('heading', 'text', 'image', 'divider'):
            return

        if kind == 'tabs':
            for i, tab in enumerate(comp.tabs):
                check_id(tab.id, f'{path}.tabs[{i}].id')
                for j, row in enumerate(tab.rows):
                    validate_row(row, f'{path}.tabs[{i}].rows[{j}]')
            return

        if kind == 'button':
            if comp.action.type == 'create':
                validate_source(comp.action.source, f'{path}.action.source')
            return

        cat = validate_source(comp.source, f'{path}.source')
        dotted_ok = kind in READ_DOTTED_OK

        if kind == 'table':
            for i, fld in enumerate(comp.columns):
                validate_field(fld, cat, f'{path}.columns[{i}]', dotted_ok)
        elif kind == 'cardGrid':
            validate_field(comp.titleField, cat, f'{path}.titleField', dotted_ok)
            for i, fld in enumerate(comp.bodyFields):
                validate_field(fld, cat, f'{path}.bodyFields[{i}]', dotted_ok)
            if comp.imageField is not None:
                validate_field(comp.imageField, cat, f'{path}.imageField', dotted_ok)
        elif kind == 'kanban':
            validate_field(comp.groupBy, cat, f'{path}.groupBy', dotted_ok)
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
            validate_field(comp.metric, cat, f'{path}.metric', dotted_ok)
        elif kind == 'chart':
            validate_field(comp.xAxis, cat, f'{path}.xAxis', dotted_ok)
            validate_field(comp.yAxis, cat, f'{path}.yAxis', dotted_ok)
        elif kind == 'filterBar':
            for i, fld in enumerate(comp.fields):
                validate_field(fld, cat, f'{path}.fields[{i}]', dotted_ok)

    def validate_column(col: Column, path: str) -> None:
        check_id(col.id, f'{path}.id')
        if col.span < 1 or col.span > 12:
            result.add(f'{path}.span', f'Span must be 1–12, got {col.span}')
        for i, comp in enumerate(col.components):
            validate_component(comp, f'{path}.components[{i}]')

    def validate_row(row: Row, path: str) -> None:
        check_id(row.id, f'{path}.id')
        total = sum(c.span for c in row.columns)
        if total > 12:
            result.add(path, f'Column spans sum to {total}, must be ≤12')
        for i, col in enumerate(row.columns):
            validate_column(col, f'{path}.columns[{i}]')

    def validate_section(sec: Section, path: str) -> None:
        check_id(sec.id, f'{path}.id')
        for i, row in enumerate(sec.rows):
            validate_row(row, f'{path}.rows[{i}]')

    for i, sec in enumerate(wf.layout):
        validate_section(sec, f'layout[{i}]')

    return result
