"""Tests for the viewport-aware (responsive) AI canvas path.

Two contracts:

  1. The SAME intent compiler serves every device surface — desktop (24×24),
     tablet (12-col), mobile (4-col) — via page_cols/page_rows. Placement stays
     legal and non-overlapping at each width, and a device grid is row-loose so a
     tall single-column phone stack is legal where a fixed desktop grid rejects it.

  2. A device edit's write-back (fold_breakpoint_result) touches ONLY that
     breakpoint tree: the desktop layout, the other breakpoint, and existing
     shared modals are preserved; a genuinely new modal joins the shared pool but
     an existing one is never rewritten.

See docs/responsive-ai-canvas.md.
"""

import pytest

from src.conjure import grid_spec
from src.conjure.layout_intent import compile_intent, assert_legal_layout, LayoutError
from src.conjure.wireframe import WireframeDoc
from src.conjure.wireframe_gen import fold_breakpoint_result


def _txt(cid, weight=1, rowSpan=1):
    return {"weight": weight, "rowSpan": rowSpan,
            "component": {"id": cid, "kind": "text", "text": cid}}


def _by_id(wf):
    return {c["id"]: c["gridLayout"] for s in wf["layout"] for c in s["components"]}


# ── grid_spec.page_grid_for ──────────────────────────────────────────────────

def test_page_grid_for_each_viewport():
    assert grid_spec.page_grid_for("desktop") == (grid_spec.PAGE_COLS, grid_spec.PAGE_ROWS)
    assert grid_spec.page_grid_for("tablet") == (12, grid_spec.MAX_ROWS)
    assert grid_spec.page_grid_for("mobile") == (4, grid_spec.MAX_ROWS)


def test_page_grid_for_unknown_falls_back_to_desktop():
    # Unknown / malformed viewport must resolve to the strictest (desktop) grid,
    # never crash or hand out an unbounded surface.
    assert grid_spec.page_grid_for("bogus") == (grid_spec.PAGE_COLS, grid_spec.PAGE_ROWS)
    assert grid_spec.page_grid_for("") == (grid_spec.PAGE_COLS, grid_spec.PAGE_ROWS)


# ── Compilation scales to the target grid width ──────────────────────────────

_TWO_KPI_INTENT = {
    "sections": [{
        "id": "s1",
        "rows": [
            {"cells": [_txt("k1", weight=1, rowSpan=4), _txt("k2", weight=1, rowSpan=4)]},
            {"cells": [_txt("t1", rowSpan=2)]},
        ],
    }],
}


@pytest.mark.parametrize("viewport,expected_cols,full", [
    ("desktop", 24, 24),
    ("tablet", 12, 12),
    ("mobile", 4, 4),
])
def test_two_kpi_row_splits_the_grid_width(viewport, expected_cols, full):
    cols, rows = grid_spec.page_grid_for(viewport)
    assert cols == expected_cols
    wf = compile_intent(_TWO_KPI_INTENT, page_cols=cols, page_rows=rows)
    g = _by_id(wf)
    half = expected_cols // 2
    # Two equal cells split the row exactly in half, side by side, no gap.
    assert g["k1"] == {"col": 1, "row": 1, "colSpan": half, "rowSpan": 4}
    assert g["k2"] == {"col": 1 + half, "row": 1, "colSpan": half, "rowSpan": 4}
    # The full-width row below spans the whole device width.
    assert g["t1"] == {"col": 1, "row": 5, "colSpan": full, "rowSpan": 2}


@pytest.mark.parametrize("viewport", ["desktop", "tablet", "mobile"])
def test_compile_is_legal_and_schema_valid_at_every_viewport(viewport):
    cols, rows = grid_spec.page_grid_for(viewport)
    wf = compile_intent(_TWO_KPI_INTENT, page_cols=cols, page_rows=rows)
    # No component escapes the device grid width.
    for gl in _by_id(wf).values():
        assert gl["col"] + gl["colSpan"] - 1 <= cols
    # The overlap/bounds theorem holds at this width, and the doc is real-schema valid.
    assert_legal_layout(wf, page_cols=cols, page_rows=rows)
    WireframeDoc(**wf)


# ── Row-loose device grids vs. the fixed desktop grid ────────────────────────

def _tall_stack(n):
    return {"sections": [{"id": "s", "rows": [
        {"cells": [_txt(f"c{i}", rowSpan=2)]} for i in range(n)
    ]}]}


def test_mobile_tall_stack_is_legal():
    # 30 stacked components → 60 rows, past the 24-row desktop bound. On a phone
    # this is a normal scroll, so the device grid is row-loose (MAX_ROWS) and it
    # must compile.
    cols, rows = grid_spec.page_grid_for("mobile")
    wf = compile_intent(_tall_stack(30), page_cols=cols, page_rows=rows)
    used = max(c["gridLayout"]["row"] + c["gridLayout"]["rowSpan"] - 1
              for c in wf["layout"][0]["components"])
    assert used == 60
    assert_legal_layout(wf, page_cols=cols, page_rows=rows)


def test_desktop_tall_stack_still_rejected():
    # The SAME stack on a non-scrollable desktop section overflows the fixed
    # 24-row grid — the compiler must still reject it (parity with pre-change
    # behavior; the row-loose relaxation is device-only).
    with pytest.raises(LayoutError):
        compile_intent(_tall_stack(30),
                       page_cols=grid_spec.PAGE_COLS, page_rows=grid_spec.PAGE_ROWS)


# ── fold_breakpoint_result: device write-back touches only its own tree ──────

def _full_doc():
    return {
        "schemaVersion": 1,
        "layout": [{"id": "d1", "kind": "section", "components": [{"id": "wd"}]}],
        "modals": [{"id": "modalA", "kind": "modal", "title": "Desktop edit"}],
        "actions": [{"id": "actX"}],
        "stylePreset": "midnight",
        "breakpoints": {"tablet": {"layout": [{"id": "tb1"}]}},
    }


def test_fold_writes_only_the_target_breakpoint():
    doc = _full_doc()
    fresh = {"layout": [{"id": "m1", "kind": "section", "components": [{"id": "wm"}]}],
             "modals": []}
    merged = fold_breakpoint_result(doc, "mobile", fresh)
    # Target breakpoint took the fresh tree...
    assert merged["breakpoints"]["mobile"] == {"layout": fresh["layout"]}
    # ...while desktop, the OTHER breakpoint, actions, and preset are untouched.
    assert merged["layout"] == doc["layout"]
    assert merged["breakpoints"]["tablet"] == {"layout": [{"id": "tb1"}]}
    assert merged["actions"] == doc["actions"]
    assert merged["stylePreset"] == "midnight"


def test_fold_merges_new_modal_into_the_shared_pool():
    doc = _full_doc()
    fresh = {"layout": [], "modals": [{"id": "modalB", "kind": "modal", "title": "Mobile edit"}]}
    merged = fold_breakpoint_result(doc, "mobile", fresh)
    by_id = {m["id"]: m for m in merged["modals"]}
    assert set(by_id) == {"modalA", "modalB"}          # new modal joined the pool
    assert by_id["modalB"]["title"] == "Mobile edit"


def test_fold_never_rewrites_an_existing_shared_modal():
    # A device edit that re-emits an existing modal id with different content must
    # NOT clobber the shared (desktop) version.
    doc = _full_doc()
    fresh = {"layout": [], "modals": [{"id": "modalA", "kind": "modal", "title": "HIJACKED"}]}
    merged = fold_breakpoint_result(doc, "mobile", fresh)
    by_id = {m["id"]: m for m in merged["modals"]}
    assert by_id["modalA"]["title"] == "Desktop edit"  # preserved, not overwritten


def test_fold_does_not_mutate_the_input_doc():
    doc = _full_doc()
    fold_breakpoint_result(doc, "mobile", {"layout": [{"id": "x"}], "modals": []})
    # Original doc unchanged (deep-copied inside the helper).
    assert "mobile" not in doc["breakpoints"]
    assert doc["breakpoints"] == {"tablet": {"layout": [{"id": "tb1"}]}}


def test_fold_with_no_existing_doc_creates_a_shell():
    merged = fold_breakpoint_result(None, "mobile", {"layout": [{"id": "x"}], "modals": []})
    assert merged["breakpoints"]["mobile"] == {"layout": [{"id": "x"}]}
    assert merged["layout"] == []
    assert merged["modals"] == []
