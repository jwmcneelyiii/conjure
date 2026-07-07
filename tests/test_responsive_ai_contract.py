"""Phase 4 responsive contract: the AI never authors per-breakpoint layout.

- `breakpoints` (and the deprecated per-component override fields) must be
  absent from BOTH AI tool schemas — the model literally cannot emit them.
- The WireframeDoc model still round-trips an authored `breakpoints` tree
  (canvas-authored; carried across prose regeneration by the endpoint).
"""

import json

from src.conjure.wireframe_gen import _WIREFRAME_TOOL_SCHEMA, _INTENT_TOOL_SCHEMA
from src.conjure.wireframe import WireframeDoc, validate_wireframe_doc


_FORBIDDEN_KEYS = {
    "breakpoints", "gridLayout",
    "tabletGridLayout", "mobileGridLayout", "hiddenOnTablet", "hiddenOnMobile",
}


def _all_property_names(schema):
    """Every `properties` key anywhere in the schema (incl. $defs)."""
    names = set()

    def walk(node):
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                names.update(props.keys())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return names


def test_breakpoints_absent_from_wireframe_tool_schema():
    names = _all_property_names(_WIREFRAME_TOOL_SCHEMA)
    assert _FORBIDDEN_KEYS.isdisjoint(names), \
        f"forbidden keys leaked into emit_wireframe schema: {_FORBIDDEN_KEYS & names}"


def test_breakpoints_absent_from_intent_tool_schema():
    names = _all_property_names(_INTENT_TOOL_SCHEMA)
    assert _FORBIDDEN_KEYS.isdisjoint(names), \
        f"forbidden keys leaked into emit_intent schema: {_FORBIDDEN_KEYS & names}"


def test_wireframe_doc_roundtrips_authored_breakpoints():
    doc = {
        "schemaVersion": 1,
        "layout": [{"id": "s1", "kind": "section", "components": [
            {"id": "t1", "kind": "text", "text": "Desktop",
             "gridLayout": {"col": 1, "row": 1, "colSpan": 8, "rowSpan": 2}}]}],
        "breakpoints": {"mobile": {"layout": [
            {"id": "s1", "kind": "section", "components": [
                {"id": "t1", "kind": "text", "text": "Desktop",
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 2}}]}]}},
    }
    parsed = WireframeDoc.model_validate(doc)
    assert parsed.breakpoints is not None
    assert parsed.breakpoints.mobile is not None
    assert parsed.breakpoints.mobile.layout[0].components[0].gridLayout.colSpan == 4
    # And it validates (mobile 4-col within bounds). No data bindings here, so
    # empty connection scope + a no-op catalog lookup suffice.
    result = validate_wireframe_doc(doc, set(), lambda cid, tbl: None)
    assert result.ok, result.model_dump()
