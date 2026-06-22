"""Smoke test the deterministic renderer + validator end-to-end on a
representative wireframe (modeled on the detention-facilities page that
hallucinated filters).

Run: poetry run python scripts/smoke_wireframe_render.py
"""

import json
import sys
from pathlib import Path

# Make `src.*` imports work when run from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.conjure.wireframe_render import render_page, RenderContext, all_kinds_covered, CoverageError
from src.conjure.wireframe_validator import validate_emitted_code, collect_wireframe_ids


WIREFRAME = {
    "schemaVersion": 1,
    "brand": None,
    "layout": [
        {
            "id": "sec-main",
            "kind": "section",
            "title": "Detention Facilities",
            "components": [
                {
                    "id": "title-1",
                    "kind": "text",
                    "text": "Detention Facilities",
                    "level": 2,
                    "align": "left",
                    "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 2},
                },
                {
                    "id": "tbl-facilities",
                    "kind": "table",
                    "source": {"connectionId": "conn-cct", "table": "api.v1_facilities"},
                    "gridLayout": {"col": 1, "row": 3, "colSpan": 24, "rowSpan": 22},
                    "rowAction": "detail",
                    "rowActionTarget": "",
                    "headerStrip": {
                        "cols": 12,
                        "components": [
                            {"id": "h-name", "kind": "text", "text": "Facility", "level": "normal", "fontSize": 14, "align": "left", "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 1}},
                            {"id": "h-city", "kind": "text", "text": "City", "level": "normal", "fontSize": 14, "align": "left", "gridLayout": {"col": 7, "row": 1, "colSpan": 3, "rowSpan": 1}},
                            {"id": "h-state", "kind": "text", "text": "State", "level": "normal", "fontSize": 14, "align": "left", "gridLayout": {"col": 10, "row": 1, "colSpan": 3, "rowSpan": 1}},
                        ],
                    },
                    "rowTemplate": {
                        "cols": 12,
                        "rows": 1,
                        "rowHeightPx": 44,
                        "components": [
                            {"id": "c-name", "kind": "text", "text": "{{name}}", "level": "normal", "fontSize": 14, "align": "left", "source": {"connectionId": "conn-cct", "table": "api.v1_facilities"}, "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 1}},
                            {"id": "c-city", "kind": "text", "text": "{{city}}", "level": "normal", "fontSize": 14, "align": "left", "source": {"connectionId": "conn-cct", "table": "api.v1_facilities"}, "gridLayout": {"col": 7, "row": 1, "colSpan": 3, "rowSpan": 1}},
                            {"id": "c-state", "kind": "text", "text": "{{state}}", "level": "normal", "fontSize": 14, "align": "left", "source": {"connectionId": "conn-cct", "table": "api.v1_facilities"}, "gridLayout": {"col": 10, "row": 1, "colSpan": 3, "rowSpan": 1}},
                        ],
                    },
                },
            ],
        }
    ],
    "modals": [],
}


def main() -> int:
    print("== Coverage check ==")
    if not all_kinds_covered(WIREFRAME):
        print("FAIL: wireframe uses uncovered kinds")
        return 1
    print("ok")

    print("\n== Render ==")
    code = render_page(WIREFRAME, RenderContext())
    print(f"emitted {len(code)} bytes; first 300:")
    print(code[:300])
    print("…")

    print("\n== Validate ==")
    result = validate_emitted_code(code, WIREFRAME)
    if result.ok:
        print("ok — no hallucinations")
    else:
        print("VIOLATIONS:")
        for v in result.violations:
            print("  -", v)
        return 1

    print("\n== Negative test: inject a hallucinated filter ==")
    # Construct mutated emitted code that contains a free-floating <input>
    # which is NOT inside any cj-cmp-* wrapper — the validator must catch
    # this.
    bad_code = code.replace(
        "// (no modals)",
        "// (no modals)\n  var __bad = React.createElement('input', { type: 'text', placeholder: 'Search facilities…' });"
    )
    bad_result = validate_emitted_code(bad_code, WIREFRAME)
    if bad_result.ok:
        print("FAIL: validator missed the injected <input>")
        return 1
    print("good — validator caught:")
    for v in bad_result.violations:
        print("  -", v)

    print("\n== Wireframe ids known to the validator ==")
    ids = collect_wireframe_ids(WIREFRAME)
    print(", ".join(sorted(ids)))

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
