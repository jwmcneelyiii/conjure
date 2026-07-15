"""Single source of truth for the design-canvas grid — the cells a human is
handed for every surface.

This module is the ONE place grid dimensions are defined. Everything that needs
them DERIVES from here instead of keeping its own copy:
  - the schema (wireframe.py) — ModalComponent / table-strip defaults, and the
    GridLayout column/row bounds
  - the layout-intent compiler (layout_intent.py) — the cells the AI may fill
  - the live renderer (wireframe_render.py) — the CSS grids it emits
  - the design canvas (static/index.html) — injected as `window.CONJURE_GRID`
    at serve time, so the canvas reads these instead of its own literals

The rule (feedback_ai_grid_is_human_grid): the AI gets EXACTLY the cells a human
gets. Change a value here and the canvas, the renderer, the schema, and the AI
all move together — there is no second copy to drift.

Pure constants only — this module imports nothing from the app, so anything can
import it without a cycle.
"""

# Page section — the top-level grid. Fixed and uniform when non-scrollable.
PAGE_COLS = 24
PAGE_ROWS = 24

# Absolute caps. Columns never exceed the page width. Rows are capped loosely
# because a SCROLLABLE section (and tablet/mobile stacking) legitimately grows
# past the fixed page height; this doubles as the GridLayout row bound.
MAX_COLS = 24
MAX_ROWS = 200

# Modal — inner grid DEFAULT (what a freshly-placed modal starts with) and the
# per-axis bounds. The modal-settings popover in the canvas lets a human set
# the grid anywhere in 1..MODAL_MAX_* — so the AI (layout intent) gets exactly
# the same range, no more (feedback_ai_grid_is_human_grid).
MODAL_COLS = 12
MODAL_ROWS = 12
MODAL_MAX_COLS = 24
MODAL_MAX_ROWS = 24
MODAL_PREVIEW_W = 1000
MODAL_PREVIEW_H = 640

# Table header/row strips — a fixed N-col × 1-row grid.
TABLE_COLS = 12
TABLE_ROWS = 1
TABLE_ROW_HEIGHT_PX = 44

# Tabs — the tab strip eats this many rows off the top; content gets the rest.
TAB_HEADER_ROWS = 1

# Rendering knobs shared by the canvas and the live renderer.
SECTION_GAP_PX = 8
SCROLL_MIN_ROW_PX = 40   # grid-auto-rows: minmax(40px, auto) for scrollable

# Non-desktop breakpoint grids (cols × rows). Rows match the desktop section.
VIEWPORTS = {
    "tablet": {"cols": 12, "rows": PAGE_ROWS},
    "mobile": {"cols": 4,  "rows": PAGE_ROWS},
}


def page_grid_for(viewport: str) -> tuple[int, int]:
    """(cols, rows) for the page/section grid at a viewport.

    Desktop is the fixed 24×24 human grid. Tablet (12-col) and mobile (4-col)
    keep their narrower column width but are ROW-LOOSE (MAX_ROWS): a phone
    legitimately stacks tall and scrolls, so the section-height bound must not
    reject a long single-column stack. Mirrors the GridLayout schema, where
    cols cap at the desktop width but rows are uncapped for mobile/tablet.

    Unknown viewports fall back to desktop — the safe, strictest grid."""
    if viewport == "desktop" or viewport not in VIEWPORTS:
        return PAGE_COLS, PAGE_ROWS
    return VIEWPORTS[viewport]["cols"], MAX_ROWS


def detail_inner_grid(col_span: int, row_span: int) -> tuple[int, int]:
    """A Detail's inner grid is derived from its outer placement on its parent."""
    return col_span, row_span


def tabs_inner_grid(col_span: int, row_span: int) -> tuple[int, int]:
    """A Tabs widget's inner grid: full width, height minus the tab strip."""
    return col_span, max(1, row_span - TAB_HEADER_ROWS)


def as_dict() -> dict:
    """Serializable spec for injection into the canvas (window.CONJURE_GRID)."""
    return {
        "page_cols": PAGE_COLS,
        "page_rows": PAGE_ROWS,
        "max_cols": MAX_COLS,
        "max_rows": MAX_ROWS,
        "modal_cols": MODAL_COLS,
        "modal_rows": MODAL_ROWS,
        "modal_max_cols": MODAL_MAX_COLS,
        "modal_max_rows": MODAL_MAX_ROWS,
        "modal_preview_w": MODAL_PREVIEW_W,
        "modal_preview_h": MODAL_PREVIEW_H,
        "table_cols": TABLE_COLS,
        "table_rows": TABLE_ROWS,
        "table_row_height_px": TABLE_ROW_HEIGHT_PX,
        "tab_header_rows": TAB_HEADER_ROWS,
        "section_gap_px": SECTION_GAP_PX,
        "scroll_min_row_px": SCROLL_MIN_ROW_PX,
        "viewports": VIEWPORTS,
    }
