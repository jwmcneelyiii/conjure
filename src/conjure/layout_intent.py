"""Layout intent → WireframeDoc compiler.

The single most-failed problem in Conjure was AI-generated design-canvas
layouts that humans couldn't edit: overlapping components, items "glued" in
place, empty cells that rejected drops. Root cause — the model emitted raw
absolute grid coordinates (`col/row/colSpan/rowSpan`), nothing made them
legal, and the canvas inherited illegal states its own collision rules say
can't exist.

The fix is to take coordinate authorship away from the model entirely and make
illegal layouts *unrepresentable in the AI's output language*. The model emits
coordinate-free **intent** — ordered sections → rows → cells — and THIS module
deterministically computes the placement. There is no field in which the model
can express "where" anything goes, so overlap is unsayable. Creative license is
boxed inside the legal space.

What the model emits (see the Intent* models below):

    IntentDoc
      ├─ sections: IntentSection[]
      │    └─ rows: IntentRow[]            (stack vertically, in order)
      │         └─ cells: IntentCell[]     (split the row horizontally, in order)
      │              • weight   relative width within the row (default 1)
      │              • EXACTLY ONE OF:
      │                  component  a payload (id + kind + props, NO coords)
      │                             + rowSpan (explicit height, parity with a
      │                               human dragging a component to a size)
      │                  rows       a nested vertical stack (compound cell)
      └─ modals: IntentModal[]             (page-scoped modal surfaces)

CONTAINERS — table / detail / tabs / modal — carry their own inner content as
intent too, NOT as pre-placed coordinates. The compiler lays each inner grid
out against that container's own dimensions, recursively:
  * table  — `columns: [{weight?, header?, cell?}]` placed on the 12×1 strips
              (headerStrip + rowTemplate), paired by column.
  * detail — `rows: IntentRow[]` placed on the detail's inner grid
              (colSpan × rowSpan from its outer placement).
  * tabs   — `tabs: [{label, rows: IntentRow[]}]`, each tab placed on
              colSpan × (rowSpan-1).
  * modal  — `rows: IntentRow[]` placed on gridCols × gridRows.
(cardGrid / kanban are field-list driven — they have no nested grid.)

Guarantees, by construction (not by check):
  * Within a row, cells get disjoint column bands summing to exactly the grid
    width — no gaps, no overlap (see `_distribute`, largest-remainder).
  * Rows occupy disjoint row bands (a running cursor advances past each row's
    height) — rows can't overlap each other.
  * Nested content stays inside its parent cell's column band and row band, and
    each container's inner grid is its own coordinate space.
Therefore no two components in the same grid can overlap. We still ASSERT it
(`assert_legal_layout`) on every compile, recursively per grid: an overlap
would be a bug in THIS file that fails a test, never something a user sees.

Width is relative `weight` (v1: compiler fills the grid exactly → gap-free
rows, a clean subset of human capability). Height is an explicit `rowSpan`
integer the model must state — no per-kind magic a human editor has no
equivalent for. See feedback_ai_emit_human_parity / project_layout_intent_compiler.

This module does NOT import the component schemas from wireframe.py. It injects
`gridLayout` and passes component payloads through (transforming only the
container intent keys it owns), so it never needs updating when a leaf
component gains a field. Schema validity of the output is proven separately by
round-tripping through WireframeDoc in the tests.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


# Grid dimensions come from the single source of truth (grid_spec) — the SAME
# definition the schema (wireframe.py), the live renderer (wireframe_render.py),
# and the canvas (static/index.html via window.CONJURE_GRID) all read. The AI
# gets EXACTLY the cells a human gets and cannot set or exceed any of them; grid
# SIZE is as unsayable as grid POSITION (feedback_ai_grid_is_human_grid). Never
# hardcode a dimension here — change grid_spec and every surface moves together.
from .grid_spec import (
    PAGE_COLS as COLS,
    PAGE_ROWS,
    MODAL_COLS,
    MODAL_ROWS,
    MODAL_MAX_COLS,
    MODAL_MAX_ROWS,
    TABLE_COLS,
    MAX_ROWS,
)


class LayoutError(Exception):
    """Raised when intent cannot be laid out legally — e.g. a row asks for more
    cells than there are columns, or a stack overflows the grid bound. These are
    compiler-enforced limits, never silently papered over."""


# ───── Intent schema (what the AI emits — no coordinates anywhere) ───────────

class IntentCell(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Relative width within the row. The compiler distributes the row's columns
    # across cells by weight; absolute column position is never the model's to
    # choose.
    weight: int = Field(default=1, ge=1)
    # Exactly one of `component` / `rows` is set (enforced below).
    # `component`: a raw component payload (id, kind, and kind-specific props),
    # WITHOUT any grid coordinates — the compiler injects gridLayout. For
    # container kinds the payload also carries inner intent keys (columns / rows
    # / tabs) which the compiler compiles recursively.
    component: Optional[dict] = None
    # Explicit height in grid rows for a component cell. Required when
    # `component` is set: parity with a human dragging the component to a size.
    rowSpan: Optional[int] = Field(default=None, ge=1, le=MAX_ROWS)
    # `rows`: a nested vertical stack, for compound cells (e.g. a left column
    # of stacked inputs beside a tall table). Height is derived from the stack.
    rows: Optional[list['IntentRow']] = None

    @model_validator(mode='after')
    def _exactly_one(self):
        has_comp = self.component is not None
        has_rows = self.rows is not None
        if has_comp == has_rows:
            raise ValueError('IntentCell must set exactly one of `component` or `rows`')
        if has_comp and self.rowSpan is None:
            raise ValueError('IntentCell with a `component` must set an explicit `rowSpan` (height)')
        if has_rows and self.rowSpan is not None:
            raise ValueError('IntentCell with nested `rows` must not set `rowSpan` (height is derived)')
        if has_rows and len(self.rows) == 0:
            raise ValueError('IntentCell `rows` must not be empty')
        return self


class IntentRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cells: list[IntentCell] = []


class IntentSection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Optional[str] = None
    title: Optional[str] = None
    rows: list[IntentRow] = []
    # Section-level settings the canvas understands (within-page navigation).
    name: Optional[str] = None
    default: bool = False
    scrollable: bool = False
    key_field: Optional[str] = None


class IntentModal(BaseModel):
    """A page-scoped modal surface. Its inner content is intent, placed on the
    modal's grid. The grid defaults to grid_spec.MODAL_COLS × MODAL_ROWS and
    may be sized via gridCols/gridRows within 1..MODAL_MAX_* per axis — the
    SAME range the canvas's modal-settings popover offers a human, no more
    (feedback_ai_grid_is_human_grid). Position/pixel size stay unsayable."""
    model_config = ConfigDict(extra='forbid')
    id: Optional[str] = None
    title: Optional[str] = None
    gridCols: Optional[int] = Field(default=None, ge=1, le=MODAL_MAX_COLS)
    gridRows: Optional[int] = Field(default=None, ge=1, le=MODAL_MAX_ROWS)
    rows: list[IntentRow] = []


class IntentDoc(BaseModel):
    model_config = ConfigDict(extra='forbid')
    brand: Optional[str] = None
    sections: list[IntentSection] = []
    modals: list[IntentModal] = []


IntentCell.model_rebuild()


# ───── Column distribution (largest remainder, exact integer math) ───────────

def _distribute(weights: list[int], total: int) -> list[int]:
    """Split `total` columns across cells by weight. Each cell gets >= 1 column
    and the widths sum to EXACTLY `total` — no gaps, no overflow. Exact integer
    largest-remainder, so there's no float drift to leave a stray column."""
    n = len(weights)
    if n == 0:
        return []
    if total < n:
        raise LayoutError(
            f'row needs {n} cells but only {total} columns are available '
            f'(each cell needs at least 1 column)'
        )
    w = [x if x and x > 0 else 1 for x in weights]
    s = sum(w)
    # Proportional split of the FULL total, then hand out the leftover columns
    # to the largest fractional remainders (tie-broken left-to-right for stable,
    # predictable layouts). Doing this over `total` — not `total - n` — keeps
    # the true ratio: weights [1, 3] over 24 → 6 / 18, not 7 / 17.
    base = [(total * wi) // s for wi in w]
    rem = [(total * wi) % s for wi in w]
    leftover = total - sum(base)
    order = sorted(range(n), key=lambda i: (-rem[i], i))
    for k in range(leftover):
        base[order[k]] += 1
    # Enforce the min-1 floor AFTER rounding: a cell whose proportional share
    # rounded to 0 borrows a column from the current widest cell. Terminates
    # because total >= n. Applied last so it never distorts the common case.
    while True:
        zeros = [i for i in range(n) if base[i] == 0]
        if not zeros:
            break
        widest = max(range(n), key=lambda i: base[i])
        base[widest] -= 1
        base[zeros[0]] += 1
    return base


# ───── Placement ─────────────────────────────────────────────────────────────

def _place(component: dict, col: int, row: int, col_span: int, row_span: int,
           row_bound: int) -> dict:
    """Return a copy of the component payload with a freshly-computed,
    compiler-owned gridLayout. Any incoming coordinates are discarded — the
    model doesn't get a vote on position."""
    if col + col_span - 1 > COLS:
        # Unreachable given _distribute, but asserted so a future bug here
        # fails loudly instead of emitting an off-grid footprint.
        raise LayoutError(f'internal: column overflow at col={col} colSpan={col_span}')
    if row + row_span - 1 > row_bound:
        raise LayoutError(
            f'layout exceeds its {row_bound}-row grid (component '
            f'{component.get("id", "?")!r} at row={row}, rowSpan={row_span}) '
            f'— too much vertical content; reduce heights'
        )
    out = dict(component)
    for k in ('gridLayout', 'tabletGridLayout', 'mobileGridLayout'):
        out.pop(k, None)
    out['gridLayout'] = {'col': col, 'row': row, 'colSpan': col_span, 'rowSpan': row_span}
    return out


def _compile_component(comp: dict, col: int, row: int, col_span: int,
                       row_span: int, row_bound: int) -> dict:
    """Place a component at the given coords, then — if it's a container —
    compile its inner intent into wireframe inner structure against the
    container's own grid. Recurses for nested containers."""
    placed = _place(comp, col, row, col_span, row_span, row_bound)
    kind = placed.get('kind')
    if kind == 'table':
        _compile_table_inner(placed)
    elif kind == 'detail':
        _compile_detail_inner(placed, col_span, row_span)
    elif kind == 'tabs':
        _compile_tabs_inner(placed, col_span, row_span)
    return placed


def _as_rows(value) -> list[IntentRow]:
    """Coerce a list of row dicts (or IntentRows) into IntentRow objects."""
    out = []
    for r in (value or []):
        out.append(r if isinstance(r, IntentRow) else IntentRow(**r))
    return out


def _compile_table_inner(placed: dict) -> None:
    """Turn `columns: [{weight?, header?, cell?}]` into headerStrip + rowTemplate
    on the 12×1 grid, paired by column. The intent `columns` key is consumed."""
    columns = placed.pop('columns', None) or []
    if not columns:
        # No column intent — leave whatever rowTemplate exists / let defaults
        # apply. A bound table with no explicit columns still renders.
        placed.setdefault('rowTemplate', {'cols': TABLE_COLS, 'rows': 1, 'components': []})
        return
    try:
        widths = _distribute([c.get('weight', 1) for c in columns], TABLE_COLS)
    except LayoutError as e:
        raise LayoutError(f'in table {placed.get("id", "?")!r} columns: {e}') from e
    header_components: list[dict] = []
    row_components: list[dict] = []
    col = 1
    for c, w in zip(columns, widths):
        header = c.get('header')
        cell = c.get('cell')
        if header is not None:
            header_components.append(_compile_component(header, col, 1, w, 1, 1))
        if cell is not None:
            row_components.append(_compile_component(cell, col, 1, w, 1, 1))
        col += w
    placed['rowTemplate'] = {'cols': TABLE_COLS, 'rows': 1, 'components': row_components}
    if header_components:
        placed['headerStrip'] = {'cols': TABLE_COLS, 'components': header_components}


def _compile_detail_inner(placed: dict, inner_cols: int, inner_rows: int) -> None:
    """Compile `rows` against the detail's inner grid (colSpan × rowSpan from its
    outer placement) into layout.components."""
    rows = _as_rows(placed.pop('rows', None))
    try:
        sub, h = _layout_rows(rows, 1, inner_cols, 1, inner_rows)
    except LayoutError as e:
        raise LayoutError(
            f'in detail {placed.get("id", "?")!r} (inner grid '
            f'{inner_cols}×{inner_rows} from its own colSpan×rowSpan): {e}'
        ) from e
    placed['layout'] = {'components': sub}


def _compile_tabs_inner(placed: dict, inner_cols: int, outer_row_span: int) -> None:
    """Compile each tab's `rows` against the tab's inner grid
    (colSpan × (rowSpan-1)) into Tab.components."""
    inner_rows = max(1, outer_row_span - 1)
    tabs = placed.get('tabs') or []
    out_tabs: list[dict] = []
    for i, t in enumerate(tabs):
        rows = _as_rows(t.get('rows'))
        try:
            sub, h = _layout_rows(rows, 1, inner_cols, 1, inner_rows)
        except LayoutError as e:
            raise LayoutError(
                f'in tabs {placed.get("id", "?")!r}, tab '
                f'{t.get("label", i + 1)!r} (inner grid {inner_cols}×'
                f'{inner_rows} from the tabs\' colSpan×rowSpan-1): {e}'
            ) from e
        out_tabs.append({
            'id': t.get('id') or f'tab-{i + 1}',
            'label': t.get('label', f'Tab {i + 1}'),
            'components': sub,
        })
    placed['tabs'] = out_tabs


def _compile_modal(m: IntentModal, index: int) -> dict:
    """Compile a modal's rows against its grid — authored gridCols/gridRows
    (schema-clamped to the human popover's 1..MODAL_MAX_* range) or the
    MODAL_COLS × MODAL_ROWS default. Content that doesn't fit is rejected
    (LayoutError, named with the modal) and retried."""
    mid = m.id or f'modal-{index + 1}'
    grid_cols = m.gridCols or MODAL_COLS
    grid_rows = m.gridRows or MODAL_ROWS
    try:
        sub, h = _layout_rows(m.rows, 1, grid_cols, 1, grid_rows)
    except LayoutError as e:
        raise LayoutError(
            f'in modal {mid!r} ({grid_cols}×{grid_rows}, sizable up to '
            f'{MODAL_MAX_COLS}×{MODAL_MAX_ROWS} via gridCols/gridRows): {e}'
        ) from e
    modal: dict = {
        'id': mid,
        'kind': 'modal',
        'gridCols': grid_cols,
        'gridRows': grid_rows,
        'components': sub,
    }
    if m.title is not None:
        modal['title'] = m.title
    return modal


def _layout_rows(rows: list[IntentRow], col_start: int, col_width: int,
                 row_start: int, row_bound: int) -> tuple[list[dict], int]:
    """Lay out a vertical stack of rows inside the column band
    [col_start, col_start+col_width) starting at grid row `row_start`, within a
    grid `row_bound` rows tall.

    Returns (placements, height) where `height` is the total rows consumed.
    Recurses for compound (nested-rows) cells and for container components."""
    placements: list[dict] = []
    cursor = row_start
    for row in rows:
        cells = row.cells
        if not cells:
            continue
        widths = _distribute([c.weight for c in cells], col_width)
        # Assign each cell its column band, left to right.
        col = col_start
        bands: list[tuple[IntentCell, int, int]] = []
        for cell, w in zip(cells, widths):
            bands.append((cell, col, w))
            col += w
        # First pass: resolve each cell's height (and pre-layout nested stacks
        # at this row's top), then take the row height as the max.
        resolved: list[tuple[str, list[dict]]] = []
        row_height = 1
        for cell, c_col, w in bands:
            if cell.component is not None:
                resolved.append(('comp', []))
                row_height = max(row_height, cell.rowSpan)
            else:
                sub, h = _layout_rows(cell.rows, c_col, w, cursor, row_bound)
                resolved.append(('rows', sub))
                row_height = max(row_height, h)
        # Second pass: emit. Component cells sit at the row top (their own
        # height); nested stacks are already placed at `cursor`.
        for (cell, c_col, w), (kind, sub) in zip(bands, resolved):
            if kind == 'comp':
                placements.append(
                    _compile_component(cell.component, c_col, cursor, w, cell.rowSpan, row_bound)
                )
            else:
                placements.extend(sub)
        cursor += row_height
    return placements, cursor - row_start


# ───── Public API ────────────────────────────────────────────────────────────

def compile_intent(intent, *, page_cols: int = COLS, page_rows: int = PAGE_ROWS) -> dict:
    """Compile coordinate-free intent into a WireframeDoc dict with legal,
    non-overlapping grid placement for every component — page grid and every
    container's inner grid.

    `page_cols`/`page_rows` size the top-level section grid so the SAME compiler
    serves every device surface: desktop (24×24 fixed), tablet (12-col), mobile
    (4-col). Container inner grids (table = 12-col, modal = 12×12) are fixed on
    every device and are unaffected. Use grid_spec.page_grid_for(viewport) to
    resolve these.

    Accepts an IntentDoc or an equivalent plain dict. Returns a plain
    (jsonb-ready) WireframeDoc dict. Raises LayoutError if the intent cannot be
    laid out legally. The output is asserted overlap-free before return."""
    if not isinstance(intent, IntentDoc):
        intent = IntentDoc(**intent)

    layout: list[dict] = []
    for s in intent.sections:
        # A non-scrollable section is the human's fixed grid (24×24 on desktop);
        # a scrollable one — and every device grid, which is passed page_rows =
        # MAX_ROWS — grows with content.
        bound = MAX_ROWS if s.scrollable else page_rows
        sid = s.id or f'sec-{len(layout) + 1}'
        try:
            placements, _ = _layout_rows(s.rows, 1, page_cols, 1, bound)
        except LayoutError as e:
            raise LayoutError(
                f'in section {sid!r} ({page_cols}×{bound} page grid): {e}'
            ) from e
        section: dict = {
            'id': sid,
            'kind': 'section',
            'components': placements,
        }
        if s.title is not None:
            section['title'] = s.title
        if s.name is not None:
            section['name'] = s.name
        if s.default:
            section['default'] = True
        if s.scrollable:
            section['scrollable'] = True
        if s.key_field is not None:
            section['key_field'] = s.key_field
        layout.append(section)

    modals = [_compile_modal(m, i) for i, m in enumerate(intent.modals)]

    wf = {
        'schemaVersion': 1,
        'brand': intent.brand,
        'layout': layout,
        'modals': modals,
        'actions': [],
    }
    assert_legal_layout(wf, page_cols=page_cols, page_rows=page_rows)
    return wf


def _overlaps(a: dict, b: dict) -> bool:
    return not (
        a['col'] + a['colSpan'] <= b['col'] or
        b['col'] + b['colSpan'] <= a['col'] or
        a['row'] + a['rowSpan'] <= b['row'] or
        b['row'] + b['rowSpan'] <= a['row']
    )


def _assert_grid(components: list[dict], cols: int, rows: int, where: str) -> None:
    """Assert a single grid: every component in-bounds (cols × rows) and no two
    overlap. Then recurse into each component's own inner grid(s)."""
    placed: list[tuple[str, dict]] = []
    for comp in components:
        gl = comp.get('gridLayout')
        cid = comp.get('id', '?')
        if gl is None:
            raise LayoutError(f'{where}: component {cid} has no gridLayout after compile')
        if gl['col'] < 1 or gl['row'] < 1:
            raise LayoutError(f'{where}: component {cid} out of bounds: {gl}')
        if gl['col'] + gl['colSpan'] - 1 > cols:
            raise LayoutError(f'{where}: component {cid} exceeds grid width {cols}: {gl}')
        if gl['row'] + gl['rowSpan'] - 1 > rows:
            raise LayoutError(f'{where}: component {cid} exceeds grid height {rows}: {gl}')
        for other_id, other in placed:
            if _overlaps(gl, other):
                raise LayoutError(
                    f'{where}: overlap between {cid} ({gl}) and {other_id} ({other})'
                )
        placed.append((cid, gl))
        _assert_inner(comp)


def _assert_inner(comp: dict) -> None:
    """Recurse into a container component's inner grid(s), each its own
    coordinate space (so inner coords legitimately differ from the page grid)."""
    kind = comp.get('kind')
    gl = comp.get('gridLayout') or {}
    cid = comp.get('id', '?')
    if kind == 'table':
        rt = comp.get('rowTemplate') or {}
        _assert_grid(rt.get('components', []), rt.get('cols', TABLE_COLS),
                     rt.get('rows', 1), f'table {cid} rowTemplate')
        hs = comp.get('headerStrip') or {}
        if hs:
            _assert_grid(hs.get('components', []), hs.get('cols', TABLE_COLS),
                         1, f'table {cid} headerStrip')
    elif kind == 'detail':
        lay = comp.get('layout') or {}
        _assert_grid(lay.get('components', []), gl.get('colSpan', COLS),
                     gl.get('rowSpan', MAX_ROWS), f'detail {cid} layout')
    elif kind == 'tabs':
        inner_rows = max(1, gl.get('rowSpan', 2) - 1)
        for t in comp.get('tabs', []):
            _assert_grid(t.get('components', []), gl.get('colSpan', COLS),
                         inner_rows, f"tabs {cid} tab {t.get('id', '?')}")


def assert_legal_layout(wf: dict, *, page_cols: int = COLS,
                        page_rows: int = PAGE_ROWS) -> None:
    """Assert every grid in the doc is legal — page grid, each modal grid, and
    every container's inner grid, each checked in its own coordinate space.
    Non-overlap is a theorem of the compiler; this guards against a regression
    in the compiler itself. Mirrors gridOverlaps/gridCollides in the canvas.

    `page_cols`/`page_rows` bound the section grid for the target viewport
    (desktop 24×24, tablet 12-col, mobile 4-col — device grids row-loose)."""
    for section in wf.get('layout', []):
        rows_bound = MAX_ROWS if section.get('scrollable') else page_rows
        _assert_grid(section.get('components', []), page_cols, rows_bound,
                     f"section {section.get('id')}")
    for modal in wf.get('modals', []):
        # A modal's grid is its own (human- or AI-sized within the popover
        # range); validate against it, same as the binding validator does.
        _assert_grid(modal.get('components', []),
                     modal.get('gridCols') or MODAL_COLS,
                     modal.get('gridRows') or MODAL_ROWS,
                     f"modal {modal.get('id')}")
