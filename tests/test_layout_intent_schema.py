"""Tests for the layout-intent TOOL SCHEMA (what the AI is allowed to emit).

The contract: the tool schema the model sees has NO coordinate field anywhere —
so an overlapping / off-grid layout is unrepresentable, not merely rejected — and
a realistic intent payload both validates against the tool's model and compiles
into a schema-valid, legal WireframeDoc.
"""

from src.conjure.wireframe_gen import INTENT_TOOL, _GenIntentDoc
from src.conjure.layout_intent import compile_intent, assert_legal_layout
from src.conjure.wireframe import WireframeDoc, validate_wireframe_doc


def _all_keys(node):
    """Every property key appearing anywhere in a JSON schema."""
    keys = set()
    if isinstance(node, dict):
        props = node.get("properties")
        if isinstance(props, dict):
            keys |= set(props.keys())
        for v in node.values():
            keys |= _all_keys(v)
    elif isinstance(node, list):
        for v in node:
            keys |= _all_keys(v)
    return keys


def test_tool_schema_has_no_coordinate_fields_anywhere():
    keys = _all_keys(INTENT_TOOL["input_schema"])
    # The whole point: coordinates are unsayable.
    for forbidden in ("gridLayout", "tabletGridLayout", "mobileGridLayout",
                      "hiddenOnTablet", "hiddenOnMobile"):
        assert forbidden not in keys, f"{forbidden} leaked into the tool schema"
    # And the intent vocabulary IS present.
    assert {"sections", "rows", "cells", "weight", "rowSpan"} <= keys


def test_tool_schema_exposes_intent_container_keys():
    keys = _all_keys(INTENT_TOOL["input_schema"])
    # Containers expose intent inner-structure, not pre-placed components.
    assert "columns" in keys          # table
    assert "modals" in keys           # page-scoped modals
    # Pre-placed inner structure must NOT be offered to the AI.
    assert "headerStrip" not in keys
    assert "rowTemplate" not in keys
    assert "layout" not in keys       # detail's pre-placed layout


def test_tool_schema_grid_size_matches_human_range():
    # Pixel size stays unsayable, but a modal's GRID is human-sizable (the
    # modal-settings popover offers 1–24 per axis) — so the AI gets gridCols/
    # gridRows with exactly that range, no more (feedback_ai_grid_is_human_grid).
    keys = _all_keys(INTENT_TOOL["input_schema"])
    for forbidden in ("previewWidth", "previewHeight"):
        assert forbidden not in keys, f"{forbidden} would let the AI pixel-size a surface"
    assert {"gridCols", "gridRows"} <= keys
    modal_props = INTENT_TOOL["input_schema"]["$defs"]["_GenModal"]["properties"]
    for axis in ("gridCols", "gridRows"):
        bounds = modal_props[axis]
        assert any(v == 24 for v in _leaf_values(bounds, "maximum")), \
            f"{axis} must be capped at the human popover's max (24)"
        assert any(v == 1 for v in _leaf_values(bounds, "minimum"))


def _leaf_values(node, key):
    """All values of `key` anywhere in a schema fragment (handles anyOf)."""
    out = []
    if isinstance(node, dict):
        if key in node:
            out.append(node[key])
        for v in node.values():
            out.extend(_leaf_values(v, key))
    elif isinstance(node, list):
        for v in node:
            out.extend(_leaf_values(v, key))
    return out


# A realistic page: heading, a bound table with two columns, and an edit modal —
# text-only leaf payloads so the example stays valid without pinning every
# component kind's required fields.
_REALISTIC = {
    "sections": [{
        "id": "deals", "name": "list", "default": True,
        "rows": [
            {"cells": [{"rowSpan": 2, "component": {
                "id": "title", "kind": "text", "text": "Deals", "level": 1}}]},
            {"cells": [{"rowSpan": 12, "component": {
                "id": "tbl", "kind": "table",
                "source": {"connectionId": "c1", "table": "module_cj_crm.deals"},
                "rowAction": "openModal", "rowActionTarget": "edit-deal",
                "columns": [
                    {"weight": 2,
                     "header": {"id": "h-name", "kind": "text", "text": "Name"},
                     "cell": {"id": "c-name", "kind": "text", "text": "name"}},
                    {"weight": 1,
                     "header": {"id": "h-val", "kind": "text", "text": "Value"},
                     "cell": {"id": "c-val", "kind": "text", "text": "value"}},
                ],
            }}]},
        ],
    }],
    "modals": [{
        "id": "edit-deal", "title": "Edit Deal",
        "rows": [
            {"cells": [{"rowSpan": 2, "component": {
                "id": "m-name", "kind": "text", "text": "Name"}}]},
        ],
    }],
}


def test_realistic_intent_validates_against_tool_model():
    # The AI's output must satisfy the tool's own model.
    _GenIntentDoc(**_REALISTIC)


def test_realistic_intent_compiles_to_legal_wireframe():
    wf = compile_intent(_REALISTIC)
    assert_legal_layout(wf)
    WireframeDoc(**wf)            # round-trips through the real page schema
    # Spot-check that the AI's intent became real placement.
    sec = wf["layout"][0]
    titles = [c for c in sec["components"] if c["id"] == "title"]
    assert titles and titles[0]["gridLayout"]["col"] == 1


def test_compiled_output_passes_real_validator():
    # A pure-layout (no-source) page must satisfy the production validator that
    # gates generation — proving the compiler emits a doc the rest of the
    # pipeline accepts, not just one Pydantic likes.
    wf = compile_intent({
        "sections": [{"id": "main", "rows": [
            {"cells": [{"rowSpan": 2, "component": {
                "id": "h", "kind": "text", "text": "Welcome", "level": 1}}]},
            {"cells": [
                {"weight": 1, "rowSpan": 3, "component": {
                    "id": "a", "kind": "text", "text": "Left"}},
                {"weight": 1, "rowSpan": 3, "component": {
                    "id": "b", "kind": "text", "text": "Right"}},
            ]},
        ]}],
    })
    result = validate_wireframe_doc(wf, set(), lambda *a, **k: None)
    assert result.ok, [e.model_dump() for e in result.errors]
