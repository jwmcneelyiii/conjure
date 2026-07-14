"""Build the component-sweep mega-wireframe: one page containing every
component kind, including the secondary render contexts (table row-template
cells, detail inner cells, tab children, modal children) that historically
hide bugs the canvas never shows.

Validates through the real WireframeDoc models before writing, so shape
errors surface here with precise paths instead of as API 422s.

Run:  poetry run python scripts/build_sweep_wireframe.py \
        --conn <connection_id> --table uploads.jim_volcanic_eruptions \
        --title-field volcano_name --cat-field country --extra-field eruption_style \
        --out /tmp/sweep_wireframe.json
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.conjure.wireframe import WireframeDoc  # noqa: E402


def build(conn: str, table: str, tf: str, cf: str, ef: str) -> dict:
    src = {"connectionId": conn, "table": table}
    bare = table.split(".")[-1]

    def gl(col, row, colspan, rowspan):
        return {"col": col, "row": row, "colSpan": colspan, "rowSpan": rowspan}

    section = {
        "id": "swp-sec",
        "kind": "section",
        "title": "Component Sweep",
        "scrollable": True,
        "components": [
            # ── visual primitives ─────────────────────────────────────
            {"id": "swp-title", "kind": "text", "text": "Component Sweep", "level": 2,
             "align": "left", "gridLayout": gl(1, 1, 8, 1)},
            {"id": "swp-blocktext", "kind": "blockText",
             "text": "A block of longer text to verify blockText renders and inherits preset text colors correctly.",
             "gridLayout": gl(9, 1, 8, 2)},
            {"id": "swp-image", "kind": "image", "src": "/branding/logo",
             "alt": "logo", "gridLayout": gl(17, 1, 4, 2)},
            {"id": "swp-divider", "kind": "divider", "gridLayout": gl(1, 3, 16, 1)},
            {"id": "swp-vline", "kind": "verticalLine", "gridLayout": gl(21, 1, 1, 2)},

            # ── controls ──────────────────────────────────────────────
            {"id": "swp-btn", "kind": "button", "label": "Open Modal",
             "action": [{"type": "openModal", "targetId": "swp-modal"}],
             "gridLayout": gl(1, 4, 4, 1)},
            {"id": "swp-iconbtn", "kind": "iconButton", "icon": "star",
             "gridLayout": gl(5, 4, 1, 1)},
            {"id": "swp-input", "kind": "input", "mode": "plain",
             "placeholder": "Type here…", "gridLayout": gl(7, 4, 5, 1)},
            {"id": "swp-dropdown", "kind": "input", "mode": "dropdownSingle",
             "placeholder": "Pick one…", "optionsStatic": ["Alpha", "Beta", "Gamma"],
             "gridLayout": gl(12, 4, 5, 1)},
            {"id": "swp-checkbox", "kind": "checkbox", "gridLayout": gl(18, 4, 2, 1)},

            # ── filter bar ────────────────────────────────────────────
            {"id": "swp-filter", "kind": "filterBar", "title": "Filters", "source": src,
             "fields": [{"field": cf, "type": "dropdown"}, {"field": tf, "type": "search"}],
             "gridLayout": gl(1, 6, 24, 3)},

            # ── table with a busy row template ────────────────────────
            {"id": "swp-table", "kind": "table", "title": "Volcano Table", "source": src,
             "rowAction": "detail",
             "headerStrip": {"cols": 12, "components": [
                 {"id": "swp-th-name", "kind": "text", "text": "Volcano", "level": "normal",
                  "align": "left", "gridLayout": gl(1, 1, 4, 1)},
                 {"id": "swp-th-cty", "kind": "text", "text": "Country", "level": "normal",
                  "align": "left", "gridLayout": gl(5, 1, 4, 1)},
             ]},
             "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": [
                 {"id": "swp-tr-name", "kind": "text", "text": "{{" + tf + "}}",
                  "level": "normal", "align": "left", "gridLayout": gl(1, 1, 4, 1)},
                 {"id": "swp-tr-cty", "kind": "input", "field": cf,
                  "gridLayout": gl(5, 1, 4, 1)},
                 {"id": "swp-tr-btn", "kind": "button", "label": "Detail",
                  "action": [{"type": "rowDetail"}], "gridLayout": gl(10, 1, 3, 1)},
             ]},
             "gridLayout": gl(1, 9, 12, 10)},

            # ── kpi + chart ───────────────────────────────────────────
            {"id": "swp-kpi", "kind": "kpi", "label": "Total Rows", "source": src,
             "mode": "simple", "metric": tf, "aggregation": "count",
             "gridLayout": gl(13, 9, 6, 4)},
            {"id": "swp-chart", "kind": "chart", "title": "By Category", "source": src,
             "chartType": "bar", "xAxis": cf, "yAxis": tf, "aggregation": "count",
             "gridLayout": gl(13, 13, 12, 6)},

            # ── cardGrid + kanban ─────────────────────────────────────
            {"id": "swp-cards", "kind": "cardGrid", "title": "Cards", "source": src,
             "titleField": tf, "bodyFields": [cf], "rowAction": "detail",
             "gridLayout": gl(1, 20, 12, 8)},
            {"id": "swp-kanban", "kind": "kanban", "title": "Kanban", "source": src,
             "groupBy": cf, "titleField": tf, "bodyFields": [ef],
             "gridLayout": gl(13, 20, 12, 8)},

            # ── detail: view + edit, with inner kinds ─────────────────
            {"id": "swp-detail-view", "kind": "detail", "title": "Detail (view)",
             "source": src, "mode": "view",
             "layout": {"components": [
                 {"id": "swp-dv-lbl", "kind": "text", "text": "Name", "level": "normal",
                  "align": "left", "gridLayout": gl(1, 1, 3, 1)},
                 {"id": "swp-dv-name", "kind": "input", "field": tf,
                  "gridLayout": gl(4, 1, 8, 1)},
                 {"id": "swp-dv-rte", "kind": "richTextEditor", "field": ef,
                  "gridLayout": gl(1, 2, 11, 3)},
             ]},
             "gridLayout": gl(1, 29, 12, 8)},
            {"id": "swp-detail-edit", "kind": "detail", "title": "Detail (edit)",
             "source": src, "mode": "edit",
             "layout": {"components": [
                 {"id": "swp-de-name", "kind": "input", "field": tf,
                  "gridLayout": gl(1, 1, 11, 1)},
                 {"id": "swp-de-rte", "kind": "richTextEditor", "field": ef,
                  "gridLayout": gl(1, 2, 11, 3)},
                 {"id": "swp-de-save", "kind": "button", "label": "Save",
                  "action": [{"type": "detailSubmit"}], "gridLayout": gl(1, 5, 4, 1)},
             ]},
             "gridLayout": gl(13, 29, 12, 8)},

            # ── standalone RTE (own source) ───────────────────────────
            {"id": "swp-rte", "kind": "richTextEditor", "title": "Standalone RTE",
             "source": src, "field": ef, "gridLayout": gl(1, 38, 12, 5)},

            # ── tabs with children ────────────────────────────────────
            {"id": "swp-tabs", "kind": "tabs", "tabStyle": "traditional",
             "tabs": [
                 {"id": "swp-tab-1", "label": "First Tab", "components": [
                     {"id": "swp-t1-text", "kind": "text", "text": "Inside tab one",
                      "align": "left", "gridLayout": gl(1, 1, 6, 1)},
                     {"id": "swp-t1-btn", "kind": "button", "label": "Tab Button",
                      "gridLayout": gl(1, 2, 4, 1)},
                 ]},
                 {"id": "swp-tab-2", "label": "Second Tab", "components": [
                     {"id": "swp-t2-kpi", "kind": "kpi", "label": "Tab KPI", "source": src,
                      "mode": "simple", "metric": tf, "aggregation": "count",
                      "gridLayout": gl(1, 1, 5, 4)},
                 ]},
             ],
             "gridLayout": gl(13, 38, 12, 6)},
        ],
    }

    modal = {
        "id": "swp-modal", "kind": "modal", "title": "Sweep Modal",
        "components": [
            {"id": "swp-m-text", "kind": "text", "text": "Hello from the modal",
             "align": "left", "gridLayout": gl(1, 1, 8, 1)},
            {"id": "swp-m-btn", "kind": "button", "label": "Close",
             "action": [{"type": "closeModal", "targetId": "swp-modal"}],
             "gridLayout": gl(1, 3, 4, 1)},
        ],
    }

    doc = {
        "schemaVersion": 1,
        # Portal components live in their OWN section — each section is its
        # own fixed grid ("the cells a human gets per surface are the
        # inviolable space"); cramming them into section 1 overcommits its
        # rows and the flexible leaf rows collapse to zero height on canvas.
        "layout": [section, {
            "id": "swp-portal-section",
            "kind": "section",
            "name": "portal-bits",
            "components": [
                # login (portal front-door primitive): canvas/Live render is
                # deliberately inert (submit shows a toast); the py-emitted
                # form is live — sweep asserts presence + zero console errors.
                {"id": "swp-login", "kind": "login", "heading": "Sweep Sign-in",
                 "gridLayout": gl(1, 1, 8, 8)},
                # navigate button (page-level target contract): '/'-prefixed
                # target must post conjure:navigate-page to the shell (new
                # tab in builder), never the section-route URL join.
                {"id": "swp-nav-btn", "kind": "button", "label": "Nav Page",
                 "action": [{"type": "navigate", "to": "/component-sweep"}],
                 "gridLayout": gl(10, 1, 4, 1)},
                # logout (portal sign-out primitive): inert on canvas/Live,
                # real POST /conjure/logout + parent reload on built pages.
                {"id": "swp-logout", "kind": "logout",
                 "gridLayout": gl(10, 3, 10, 2)},
                # sso with a provider id that exists in no DB — asserts the
                # fail-visible path: a disabled "SSO unavailable" button,
                # never a blank hole or a crash.
                {"id": "swp-sso", "kind": "sso",
                 "providerId": "00000000-0000-0000-0000-000000000000",
                 "gridLayout": gl(10, 6, 10, 2)},
            ],
        }],
        "modals": [modal],
    }
    # Validate through the real models — raises with precise paths on error.
    validated = WireframeDoc(**doc)
    return validated.model_dump()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--conn", required=True)
    ap.add_argument("--table", required=True)
    ap.add_argument("--title-field", default="volcano_name")
    ap.add_argument("--cat-field", default="country")
    ap.add_argument("--extra-field", default="eruption_style")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    doc = build(args.conn, args.table, args.title_field, args.cat_field, args.extra_field)
    Path(args.out).write_text(json.dumps(doc, indent=1))
    n = sum(1 for _ in json.dumps(doc))
    print(f"OK — validated wireframe written to {args.out} ({n} bytes)")
