"""Tests for the layout-intent compiler.

The contract: coordinate-free intent always compiles to a legal, non-overlapping,
schema-valid WireframeDoc — or raises LayoutError. The AI never gets to express a
position, so an illegal canvas state is unrepresentable, not merely validated.

Component payloads here are minimal `text` widgets: geometry doesn't depend on
kind, and `text` is trivially schema-valid, so these tests stay decoupled from
every component kind's required fields while still proving (a) the geometry of
the worked examples, (b) the no-overlap invariant, and (c) that the output
round-trips through the real WireframeDoc schema.
"""

import pytest

from src.conjure.layout_intent import (
    IntentDoc,
    LayoutError,
    compile_intent,
    assert_legal_layout,
    _distribute,
)
from src.conjure.wireframe import WireframeDoc


def _txt(cid, weight=1, rowSpan=1):
    """An IntentCell holding a minimal text component."""
    return {
        "weight": weight,
        "rowSpan": rowSpan,
        "component": {"id": cid, "kind": "text", "text": cid},
    }


def _by_id(wf):
    return {
        c["id"]: c["gridLayout"]
        for s in wf["layout"] for c in s["components"]
    }


def _gl(col, row, colSpan, rowSpan):
    return {"col": col, "row": row, "colSpan": colSpan, "rowSpan": rowSpan}


# ── _distribute: the arithmetic that makes overlap unsayable ─────────────────

def test_distribute_sums_to_exactly_24():
    for weights in ([1], [1, 1, 1], [2, 1, 1], [1, 2, 3, 4], [5, 5, 5, 5, 4]):
        widths = _distribute(weights, 24)
        assert sum(widths) == 24
        assert all(w >= 1 for w in widths)


def test_distribute_equal_thirds():
    assert _distribute([1, 1, 1], 24) == [8, 8, 8]


def test_distribute_weighted_2_1_1():
    # First cell twice as wide: 12 / 6 / 6.
    assert _distribute([2, 1, 1], 24) == [12, 6, 6]


def test_distribute_remainder_is_handed_out_left_to_right():
    # 24 / 7 cells = 3 each + 3 leftover → first three cells get the extra.
    widths = _distribute([1] * 7, 24)
    assert sum(widths) == 24
    assert widths == [4, 4, 4, 3, 3, 3, 3]


def test_distribute_too_many_cells_raises():
    with pytest.raises(LayoutError):
        _distribute([1] * 25, 24)


# ── Worked example 1: filter bar over a table ────────────────────────────────

def test_example_simple_list_page():
    wf = compile_intent({
        "sections": [{
            "id": "main",
            "rows": [
                {"cells": [_txt("filter", rowSpan=2)]},
                {"cells": [_txt("table", rowSpan=8)]},
            ],
        }],
    })
    g = _by_id(wf)
    assert g["filter"] == _gl(1, 1, 24, 2)
    assert g["table"] == _gl(1, 3, 24, 8)


# ── Worked example 2: dashboard with an uneven KPI row ───────────────────────

def test_example_dashboard_weighted_kpis():
    wf = compile_intent({
        "sections": [{
            "id": "main",
            "rows": [
                {"cells": [_txt("heading", rowSpan=2)]},
                {"cells": [_txt("kpi1", weight=2, rowSpan=4),
                           _txt("kpi2", rowSpan=4),
                           _txt("kpi3", rowSpan=4)]},
                {"cells": [_txt("table", rowSpan=8)]},
            ],
        }],
    })
    g = _by_id(wf)
    assert g["heading"] == _gl(1, 1, 24, 2)
    assert g["kpi1"] == _gl(1, 3, 12, 4)
    assert g["kpi2"] == _gl(13, 3, 6, 4)
    assert g["kpi3"] == _gl(19, 3, 6, 4)
    assert g["table"] == _gl(1, 7, 24, 8)


# ── Worked example 3: the hard one — a 2-level compound layout ───────────────

def test_example_compound_master_detail():
    # Left: three stacked inputs. Right: a KPI row above a tall chart.
    wf = compile_intent({
        "sections": [{
            "id": "main",
            "rows": [{
                "cells": [
                    {"weight": 1, "rows": [
                        {"cells": [_txt("in1", rowSpan=2)]},
                        {"cells": [_txt("in2", rowSpan=2)]},
                        {"cells": [_txt("in3", rowSpan=2)]},
                    ]},
                    {"weight": 3, "rows": [
                        {"cells": [_txt("kpiA", rowSpan=4),
                                   _txt("kpiB", rowSpan=4),
                                   _txt("kpiC", rowSpan=4)]},
                        {"cells": [_txt("chart", rowSpan=8)]},
                    ]},
                ],
            }],
        }],
    })
    g = _by_id(wf)
    # Left band = cols 1..6 (weight 1 of 4 → 6 cols), stacked vertically.
    assert g["in1"] == _gl(1, 1, 6, 2)
    assert g["in2"] == _gl(1, 3, 6, 2)
    assert g["in3"] == _gl(1, 5, 6, 2)
    # Right band = cols 7..24 (weight 3 → 18 cols). KPIs split 18/3 = 6 each.
    assert g["kpiA"] == _gl(7, 1, 6, 4)
    assert g["kpiB"] == _gl(13, 1, 6, 4)
    assert g["kpiC"] == _gl(19, 1, 6, 4)
    # Chart sits below the KPI row, full right-band width.
    assert g["chart"] == _gl(7, 5, 18, 8)
    # No overlaps anywhere, including across the nested bands.
    assert_legal_layout(wf)


# ── The invariant holds on every example, and round-trips through the schema ──

@pytest.mark.parametrize("intent", [
    {"sections": [{"rows": [{"cells": [_txt("a", rowSpan=2)]},
                            {"cells": [_txt("b", rowSpan=8)]}]}]},
    {"sections": [{"rows": [{"cells": [_txt("h", rowSpan=2)]},
                            {"cells": [_txt("k1", weight=2, rowSpan=4),
                                       _txt("k2", rowSpan=4),
                                       _txt("k3", rowSpan=4)]}]}]},
])
def test_output_is_legal_and_schema_valid(intent):
    wf = compile_intent(intent)
    assert_legal_layout(wf)          # no overlaps / in bounds
    WireframeDoc(**wf)               # round-trips through the real schema


def test_section_settings_pass_through():
    wf = compile_intent({
        "sections": [{
            "id": "s1",
            "title": "Home",
            "default": True,
            "name": "home",
            "rows": [{"cells": [_txt("a", rowSpan=2)]}],
        }],
    })
    sec = wf["layout"][0]
    assert sec["default"] is True
    assert sec["name"] == "home"
    WireframeDoc(**wf)


def test_section_rejects_unknown_field():
    # extra='forbid' on the intent schema — a bogus key is refused, not dropped.
    with pytest.raises(Exception):
        compile_intent({
            "sections": [{"id": "s1", "bogus": "x",
                          "rows": [{"cells": [_txt("a", rowSpan=2)]}]}],
        })


# ── Intent grammar enforces "exactly one of component / rows" ────────────────

def test_cell_requires_explicit_height_for_component():
    with pytest.raises(Exception):
        IntentDoc(**{"sections": [{"rows": [{"cells": [
            {"component": {"id": "x", "kind": "text", "text": "x"}}  # no rowSpan
        ]}]}]})


def test_cell_rejects_both_component_and_rows():
    with pytest.raises(Exception):
        IntentDoc(**{"sections": [{"rows": [{"cells": [
            {"rowSpan": 2, "component": {"id": "x", "kind": "text", "text": "x"},
             "rows": [{"cells": [_txt("y", rowSpan=2)]}]}
        ]}]}]})


def test_incoming_coordinates_are_discarded():
    # Even if a payload smuggles in a gridLayout, the compiler overwrites it —
    # the model gets no vote on position.
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [{
            "rowSpan": 3,
            "component": {"id": "z", "kind": "text", "text": "z",
                          "gridLayout": _gl(20, 50, 8, 1)},  # illegal, off-grid
        }]}]}]},
    )
    assert _by_id(wf)["z"] == _gl(1, 1, 24, 3)
    assert_legal_layout(wf)


# ── Containers: inner grids compiled recursively, each its own coord space ───

def _find(wf, cid):
    """Depth-first search for a component by id, through every inner grid."""
    def walk(comps):
        for c in comps:
            if c.get("id") == cid:
                return c
            for sub in (
                (c.get("rowTemplate") or {}).get("components", []),
                (c.get("headerStrip") or {}).get("components", []),
                (c.get("layout") or {}).get("components", []),
            ):
                hit = walk(sub)
                if hit:
                    return hit
            for t in c.get("tabs", []):
                hit = walk(t.get("components", []))
                if hit:
                    return hit
        return None
    for s in wf["layout"]:
        hit = walk(s["components"])
        if hit:
            return hit
    for m in wf["modals"]:
        hit = walk(m["components"])
        if hit:
            return hit
    return None


def test_table_columns_compile_to_paired_header_and_row():
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [{
            "rowSpan": 8,
            "component": {
                "id": "tbl", "kind": "table",
                "columns": [
                    {"weight": 1, "header": {"id": "h-name", "kind": "text", "text": "Name"},
                     "cell": {"id": "c-name", "kind": "text", "text": "name"}},
                    {"weight": 2, "header": {"id": "h-desc", "kind": "text", "text": "Desc"},
                     "cell": {"id": "c-desc", "kind": "text", "text": "desc"}},
                ],
            },
        }]}]}],
    })
    tbl = _find(wf, "tbl")
    # Outer placement on the page grid.
    assert tbl["gridLayout"] == _gl(1, 1, 24, 8)
    # Inner 12-col strips, paired by column: 1/3 → 4 cols, 2/3 → 8 cols.
    assert _find(wf, "h-name")["gridLayout"] == _gl(1, 1, 4, 1)
    assert _find(wf, "c-name")["gridLayout"] == _gl(1, 1, 4, 1)
    assert _find(wf, "h-desc")["gridLayout"] == _gl(5, 1, 8, 1)
    assert _find(wf, "c-desc")["gridLayout"] == _gl(5, 1, 8, 1)
    # "columns" is intent-only and must not survive into the schema-bound table.
    assert "columns" not in tbl
    assert_legal_layout(wf)
    WireframeDoc(**wf)


def test_detail_inner_grid_uses_outer_span_and_is_own_coord_space():
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [{
            "rowSpan": 6,
            "component": {
                "id": "det", "kind": "detail", "mode": "edit",
                "rows": [
                    {"cells": [_txt("f-name", rowSpan=2)]},
                    {"cells": [_txt("f-email", weight=1, rowSpan=2),
                               _txt("f-phone", weight=1, rowSpan=2)]},
                ],
            },
        }]}]}],
    })
    det = _find(wf, "det")
    assert det["gridLayout"] == _gl(1, 1, 24, 6)         # full-width, 6 tall
    # Inner grid is detail.colSpan(24) × rowSpan(6), 1-indexed from its own origin.
    assert _find(wf, "f-name")["gridLayout"] == _gl(1, 1, 24, 2)
    assert _find(wf, "f-email")["gridLayout"] == _gl(1, 3, 12, 2)
    assert _find(wf, "f-phone")["gridLayout"] == _gl(13, 3, 12, 2)
    assert "rows" not in det                              # intent key consumed
    # The detail at (1,1) and its inner field at (1,1) must NOT false-collide —
    # they live in different coordinate spaces. This is the whole point.
    assert_legal_layout(wf)
    WireframeDoc(**wf)


def test_tabs_inner_grid_is_colspan_by_rowspan_minus_one():
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [{
            "rowSpan": 9,
            "component": {
                "id": "tabset", "kind": "tabs",
                "tabs": [
                    {"label": "Overview", "rows": [{"cells": [_txt("ov", rowSpan=3)]}]},
                    {"label": "Details", "rows": [{"cells": [_txt("dt", rowSpan=3)]}]},
                ],
            },
        }]}]}],
    })
    assert _find(wf, "tabset")["gridLayout"] == _gl(1, 1, 24, 9)
    # Inner grid: colSpan 24 × (rowSpan-1)=8.
    assert _find(wf, "ov")["gridLayout"] == _gl(1, 1, 24, 3)
    assert _find(wf, "dt")["gridLayout"] == _gl(1, 1, 24, 3)
    assert_legal_layout(wf)
    WireframeDoc(**wf)


def test_modal_inner_grid_and_round_trip():
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [_txt("a", rowSpan=2)]}]}],
        "modals": [{
            "id": "edit-modal", "title": "Edit",
            "rows": [
                {"cells": [_txt("m-title", rowSpan=2)]},
                {"cells": [_txt("m-save", weight=1, rowSpan=2),
                           _txt("m-cancel", weight=1, rowSpan=2)]},
            ],
        }],
    })
    modal = wf["modals"][0]
    assert modal["id"] == "edit-modal"
    assert modal["gridCols"] == 12 and modal["gridRows"] == 12
    assert _find(wf, "m-title")["gridLayout"] == _gl(1, 1, 12, 2)   # 12-col modal grid
    assert _find(wf, "m-save")["gridLayout"] == _gl(1, 3, 6, 2)
    assert _find(wf, "m-cancel")["gridLayout"] == _gl(7, 3, 6, 2)
    assert_legal_layout(wf)
    WireframeDoc(**wf)


def test_inner_grid_overflow_raises():
    # Detail is only 3 rows tall but its fields need 4 — must be refused, not
    # silently clipped or allowed to overflow.
    with pytest.raises(LayoutError):
        compile_intent({
            "sections": [{"rows": [{"cells": [{
                "rowSpan": 3,
                "component": {
                    "id": "det", "kind": "detail",
                    "rows": [
                        {"cells": [_txt("f1", rowSpan=2)]},
                        {"cells": [_txt("f2", rowSpan=2)]},
                    ],
                },
            }]}]}],
        })


def test_modal_overflow_rejected_and_error_names_the_modal():
    # Content taller than the modal's grid (default 12 rows here) is refused,
    # and the error says WHICH surface overflowed so the gen retry can fix the
    # right thing instead of guessing.
    rows = [{"cells": [_txt(f"f{i}", rowSpan=2)]} for i in range(7)]  # 14 > 12
    with pytest.raises(LayoutError, match=r"in modal 'big'"):
        compile_intent({
            "sections": [{"rows": [{"cells": [_txt("a", rowSpan=2)]}]}],
            "modals": [{"id": "big", "title": "Too Tall", "rows": rows}],
        })


def test_modal_grid_is_sizable_within_the_human_range():
    # The modal-settings popover lets a human size the grid 1–24 per axis, so
    # the same intent is sayable by the AI: 14 rows of content fit a
    # gridRows=14 modal (the identical content overflows the 12-row default —
    # see test_modal_overflow_rejected_and_error_names_the_modal).
    rows = [{"cells": [_txt(f"f{i}", rowSpan=2)]} for i in range(7)]  # 14 rows
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [_txt("a", rowSpan=2)]}]}],
        "modals": [{"id": "big", "title": "Tall But Sized", "gridRows": 14,
                    "rows": rows}],
    })
    modal = wf["modals"][0]
    assert modal["gridCols"] == 12 and modal["gridRows"] == 14
    assert_legal_layout(wf)


def test_modal_grid_beyond_human_range_is_rejected():
    # Beyond the popover's 1–24 clamp stays unsayable (schema ge/le bounds).
    with pytest.raises(Exception):
        compile_intent({
            "sections": [{"rows": [{"cells": [_txt("a", rowSpan=2)]}]}],
            "modals": [{"id": "m", "gridCols": 25, "gridRows": 40,
                        "rows": [{"cells": [_txt("x", rowSpan=2)]}]}],
        })


def test_nonscrollable_section_is_capped_at_24_rows():
    # A human's fixed page section is 24 rows. Content past that is rejected...
    rows = [{"cells": [_txt(f"r{i}", rowSpan=3)]} for i in range(9)]  # 27 > 24
    with pytest.raises(LayoutError):
        compile_intent({"sections": [{"id": "s", "rows": rows}]})


def test_scrollable_section_may_exceed_24_rows():
    # ...unless the section is scrollable — the one surface that grows.
    rows = [{"cells": [_txt(f"r{i}", rowSpan=3)]} for i in range(9)]  # 27 rows
    wf = compile_intent({"sections": [{"id": "s", "scrollable": True, "rows": rows}]})
    assert wf["layout"][0]["scrollable"] is True
    assert_legal_layout(wf)


def test_nested_container_table_inside_tab():
    # A table inside a tab — recursion must place the page grid, the tab grid,
    # AND the table's inner strips, each in its own coordinate space.
    wf = compile_intent({
        "sections": [{"rows": [{"cells": [{
            "rowSpan": 10,
            "component": {
                "id": "tabs", "kind": "tabs",
                "tabs": [{"label": "Data", "rows": [{"cells": [{
                    "rowSpan": 8,
                    "component": {
                        "id": "inner-tbl", "kind": "table",
                        "columns": [
                            {"header": {"id": "ih", "kind": "text", "text": "H"},
                             "cell": {"id": "ic", "kind": "text", "text": "c"}},
                        ],
                    },
                }]}]}],
            },
        }]}]}],
    })
    assert _find(wf, "inner-tbl")["gridLayout"] == _gl(1, 1, 24, 8)   # within the tab grid
    assert _find(wf, "ih")["gridLayout"] == _gl(1, 1, 12, 1)          # within the table strip
    assert _find(wf, "ic")["gridLayout"] == _gl(1, 1, 12, 1)
    assert_legal_layout(wf)
    WireframeDoc(**wf)
