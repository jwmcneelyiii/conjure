"""Tests for the deterministic wireframe renderer and AST validator.

These exercise the contract: wireframe → emit → validate → no violations
when clean; wireframe + hallucinated emission → validator catches it.
"""

import pytest

from src.conjure.wireframe_render import (
    render_page,
    RenderContext,
    all_kinds_covered,
    CoverageError,
)
from src.conjure.wireframe_validator import (
    validate_emitted_code,
    collect_wireframe_ids,
)


def _wireframe(*components, modals=None):
    return {
        "schemaVersion": 1,
        "brand": None,
        "layout": [
            {
                "id": "sec-1",
                "kind": "section",
                "components": list(components),
            }
        ],
        "modals": modals or [],
    }


# ── Coverage gate ───────────────────────────────────────────────────────────


def test_render_page_routes_one_section_at_a_time():
    # A list section + a detail section must emit within-page routing (render
    # ONE section keyed off props.subRoute), NOT stack both. This is the fix for
    # the list+detail page that rendered both sections crammed together.
    wf = {
        "schemaVersion": 1, "brand": None, "modals": [],
        "layout": [
            {"id": "list", "kind": "section", "name": "list", "default": True,
             "components": [{"id": "t", "kind": "text", "text": "Hi",
                             "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}]},
            {"id": "detail", "kind": "section", "name": "detail", "key_field": "id",
             "components": [{"id": "d", "kind": "detail",
                             "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 8},
                             "layout": {"components": []}}]},
        ],
    }
    code = render_page(wf, RenderContext())
    # Routing scaffold present; subRoute consumed.
    assert "props.subRoute" in code
    assert "__meta" in code and "__secs[" in code
    # The detail section is flagged detail-style (has key_field).
    assert '"detail": true' in code
    # The default section is flagged.
    assert '"def": true' in code
    # Sections are NOT unconditionally spread anymore.
    assert "].flat(),\n    ...[" not in code


def test_covered_kinds_pass():
    wf = _wireframe(
        {"id": "t-1", "kind": "text", "text": "hi", "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    assert all_kinds_covered(wf)


def test_uncovered_kind_fails_coverage():
    # Synthetic "future" kind that the renderer doesn't know about. The
    # coverage gate exists to keep the deterministic path safe when new
    # kinds are added — they must opt in via COVERED_KINDS and _DISPATCH.
    wf = _wireframe(
        {"id": "x-1", "kind": "futureKind", "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 4}}
    )
    assert not all_kinds_covered(wf)
    with pytest.raises(CoverageError):
        render_page(wf, RenderContext())


# ── Per-kind renders + validation ───────────────────────────────────────────


def test_text_renders_clean():
    wf = _wireframe(
        {"id": "t-1", "kind": "text", "text": "Hello", "level": 2, "align": "left",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "Hello" in code


def test_table_renders_clean():
    wf = _wireframe(
        {
            "id": "tbl-1",
            "kind": "table",
            "source": {"connectionId": "c", "table": "s.t"},
            "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 12},
            "rowAction": "detail",
            "rowActionTarget": "",
            "headerStrip": {
                "cols": 12,
                "components": [
                    {"id": "h-name", "kind": "text", "text": "Name", "level": "normal", "align": "left",
                     "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}},
                ],
            },
            "rowTemplate": {
                "cols": 12, "rows": 1, "rowHeightPx": 44,
                "components": [
                    {"id": "c-name", "kind": "text", "text": "{{name}}", "level": "normal",
                     "source": {"connectionId": "c", "table": "s.t"},
                     "align": "left",
                     "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}},
                ],
            },
        }
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # Table is present, fetch is present, no stray inputs/selects/filters.
    assert "React.createElement('table'" in code
    assert "/data/" in code
    assert "input" not in code or "React.createElement('input'" not in code


def test_button_renders_clean():
    wf = _wireframe(
        {"id": "b-1", "kind": "button", "label": "Save",
         "action": {"type": "custom", "description": "save the thing"},
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "React.createElement('button'" in code


def test_input_renders_clean():
    wf = _wireframe(
        {"id": "i-1", "kind": "input", "mode": "plain", "placeholder": "type",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_detail_renders_clean():
    wf = _wireframe(
        {
            "id": "d-1",
            "kind": "detail",
            "source": {"connectionId": "c", "table": "s.t"},
            "mode": "view",
            "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 6},
            "layout": {
                "components": [
                    {"id": "d-label", "kind": "text", "text": "Name:", "align": "left",
                     "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}},
                    {"id": "d-input", "kind": "input", "mode": "plain", "field": "name",
                     "source": {"connectionId": "c", "table": "s.t"},
                     "gridLayout": {"col": 5, "row": 1, "colSpan": 8, "rowSpan": 1}},
                ]
            }
        }
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


# ── Validator tripwire (the whole point) ────────────────────────────────────


def test_validator_catches_stray_input():
    wf = _wireframe(
        {"id": "t-1", "kind": "text", "text": "Title",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    bad_code = (
        "function App(props) {"
        "  return React.createElement('div', null,"
        "    React.createElement('input', { type: 'text', placeholder: 'search' })"
        "  );"
        "}"
    )
    result = validate_emitted_code(bad_code, wf)
    assert not result.ok
    assert any(v.kind == "stray_element" and v.tag == "input" for v in result.violations)


def test_validator_catches_unknown_id():
    wf = _wireframe(
        {"id": "t-1", "kind": "text", "text": "Title",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    bad_code = (
        "function App(props) {"
        "  return React.createElement('div', { 'data-cj-id': 'phantom-id' }, 'X');"
        "}"
    )
    result = validate_emitted_code(bad_code, wf)
    assert not result.ok
    assert any(v.kind == "unknown_id" for v in result.violations)


def test_validator_allows_nested_primitive():
    """A <button> INSIDE a wireframe-declared component is allowed."""
    wf = _wireframe(
        {"id": "b-1", "kind": "button", "label": "Save",
         "action": {"type": "custom", "description": "x"},
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_validator_catches_extra_filter_select():
    """The exact failure mode that broke detention-facilities: a <select>
    rendered as a filter dropdown not declared in the wireframe."""
    wf = _wireframe(
        {
            "id": "tbl-1",
            "kind": "table",
            "source": {"connectionId": "c", "table": "s.t"},
            "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 12},
            "rowAction": "detail",
            "headerStrip": {"cols": 12, "components": []},
            "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": []},
        }
    )
    bad_code = (
        "function App(props) {"
        "  return React.createElement('div', null,"
        "    React.createElement('select', null,"
        "      React.createElement('option', null, 'All States'),"
        "      React.createElement('option', null, 'CA')"
        "    ),"
        "    React.createElement('div', { 'data-cj-id': 'tbl-1' },"
        "      React.createElement('table', null)"
        "    )"
        "  );"
        "}"
    )
    result = validate_emitted_code(bad_code, wf)
    assert not result.ok
    # Both select and option-without-ancestor should be flagged.
    tags = {v.tag for v in result.violations if v.kind == "stray_element"}
    assert "select" in tags


# ── Round 2: remaining 8 kinds ──────────────────────────────────────────────


def test_tabs_renders_clean():
    wf = _wireframe(
        {"id": "tb-1", "kind": "tabs", "tabStyle": "traditional",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 6},
         "tabs": [
             {"id": "t-a", "label": "A", "components": [
                 {"id": "t-a-text", "kind": "text", "text": "in A",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
             ]},
             {"id": "t-b", "label": "B", "components": []},
         ]}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "useState(0)" in code
    assert "in A" in code


def test_kpi_renders_clean():
    wf = _wireframe(
        {"id": "kpi-1", "kind": "kpi", "mode": "simple",
         "source": {"connectionId": "c", "table": "s.t"},
         "metric": "amount", "aggregation": "sum",
         "prefix": "$", "decimals": 2, "label": "Revenue",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 6}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "aggregate" in code  # the local agg helper got emitted


def test_chart_renders_clean():
    wf = _wireframe(
        {"id": "ch-1", "kind": "chart", "chartType": "bar",
         "source": {"connectionId": "c", "table": "s.t"},
         "xAxis": "month", "yAxis": "revenue", "aggregation": "sum",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 12}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "window.Recharts" in code


def test_card_grid_renders_clean():
    wf = _wireframe(
        {"id": "cg-1", "kind": "cardGrid",
         "source": {"connectionId": "c", "table": "s.t"},
         "titleField": "name", "bodyFields": ["city", "state"],
         "rowAction": "detail",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "auto-fit" in code  # the auto-fit grid template


def test_kanban_renders_clean():
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "s.t"},
         "groupBy": "status", "titleField": "name", "bodyFields": ["assignee"],
         "rowAction": "detail",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "+ Add item" in code


def test_filter_bar_renders_clean():
    # Legacy bare-string fields shape — must keep working via coercion.
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": ["status", "owner"],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # publishes via Conjure.bus
    assert "bus.publish('filter'" in code


def test_filter_bar_search_field_emits_input():
    """A field with type='search' renders an <input type='text'>, no fetch
    for distinct values is needed."""
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": [{"field": "name", "type": "search"}],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # Search renders as a text input with a placeholder.
    assert "React.createElement('input', { type: 'text'," in code
    # No fetch is emitted when no dropdowns exist.
    assert "fetch('/data/'" not in code or "setDistinctValues" not in code


def test_filter_bar_dropdown_field_emits_select_and_fetches_distincts():
    """A field with type='dropdown' renders a <select>, and the helper
    fetches the source on mount to derive distinct values."""
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": [{"field": "state", "type": "dropdown"}],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # Dropdown renders as a select with an "All X" option.
    assert "React.createElement('select'" in code
    # Fetch + distinct value derivation is emitted only when dropdowns exist.
    assert "setDistinctValues" in code
    assert "fetch('/data/'" in code


def test_filter_bar_mixed_fields_emits_both():
    """A filterBar with both a search field and a dropdown field renders
    each with the correct control."""
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": [
             {"field": "name", "type": "search"},
             {"field": "state", "type": "dropdown"},
         ],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # Both controls present.
    assert "React.createElement('input', { type: 'text'," in code
    assert "React.createElement('select'" in code
    # Only the dropdown field name is in the distinct-values fetch.
    assert "[\"state\"]" in code  # _js(['state']) emission


def test_filter_bar_payload_includes_per_field_type():
    """Filter events must carry the per-field type so consumers can use
    the correct match semantics: 'dropdown' → exact equality, 'search' →
    case-insensitive substring. Without this, a filter bar with a search
    box for 'CA' would match every state containing 'ca' (California,
    Canada, North Carolina) instead of just California."""
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": [
             {"field": "name", "type": "search"},
             {"field": "state", "type": "dropdown"},
         ],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
    )
    code = render_page(wf, RenderContext())
    # The per-field type map is embedded in the helper so publish-time
    # can tag each value with its type.
    assert '"name": "search"' in code
    assert '"state": "dropdown"' in code
    # The publish call wraps each value with { value, type }.
    assert 'typed[k] = { value: s[k], type: _filterTypes[k] || \'search\' };' in code


def test_data_widget_subscribes_to_filter_bus_and_applies():
    """A Table bound to the same source as a FilterBar must subscribe to
    the bus 'filter' event and apply the filters before rendering rows.
    Without this wiring, the FilterBar is a no-op — the symptom your user
    saw: filter values change but the list doesn't react."""
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "s.t"},
         "fields": [{"field": "state", "type": "dropdown"}],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}},
        {"id": "tbl-1", "kind": "table",
         "source": {"connectionId": "c", "table": "s.t"},
         "headerStrip": {"cols": 12, "components": []},
         "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": []},
         "gridLayout": {"col": 1, "row": 3, "colSpan": 24, "rowSpan": 22}},
    )
    code = render_page(wf, RenderContext())
    # The runtime helper that applies filters is present.
    assert "function _cjApplyFilters(rows, filters) {" in code
    # The table subscribes to the bus 'filter' event for its source.
    assert "window.Conjure.bus.subscribe('filter'" in code
    # It applies filters (and hub scopes) before rendering rows.
    assert "visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes)" in code
    # And iterates visibleRows, not s.rows, in the tbody.
    assert "visibleRows.map(function (row)" in code


def test_data_widgets_all_subscribe_consistently():
    """KPI, Chart, CardGrid, Kanban should all use the same subscribe +
    apply pattern as Table so a single FilterBar narrows ALL co-bound
    sibling widgets on the page."""
    base_src = {"connectionId": "c", "table": "s.t"}
    cases = [
        ("kpi-1", {"id": "kpi-1", "kind": "kpi", "mode": "simple",
                   "source": base_src, "metric": "x", "aggregation": "sum",
                   "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 4}}),
        ("ch-1", {"id": "ch-1", "kind": "chart", "chartType": "bar",
                  "source": base_src, "xAxis": "month", "yAxis": "revenue",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 12}}),
        ("cg-1", {"id": "cg-1", "kind": "cardGrid",
                  "source": base_src, "titleField": "name", "bodyFields": [],
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}),
        ("kb-1", {"id": "kb-1", "kind": "kanban",
                  "source": base_src, "groupBy": "status", "titleField": "name", "bodyFields": [],
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}),
    ]
    for label, comp in cases:
        wf = _wireframe(comp)
        code = render_page(wf, RenderContext())
        assert "window.Conjure.bus.subscribe('filter'" in code, f"{label} missing bus subscribe"
        assert "_cjApplyFilters" in code, f"{label} missing filter application"


def test_filter_field_schema_coerces_bare_strings():
    """Pydantic loader: a wireframe whose fields is list[str] must coerce
    each string to FilterField(field=name, type='search'). This preserves
    backward compat for pages saved before the schema change."""
    from src.conjure.wireframe import WireframeDoc, FilterField
    doc = WireframeDoc(
        schemaVersion=1,
        layout=[{
            "id": "sec-1", "kind": "section", "components": [
                {"id": "fb-1", "kind": "filterBar",
                 "source": {"connectionId": "c", "table": "s.t"},
                 "fields": ["status", "owner"],
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}}
            ]
        }],
    )
    fb = doc.layout[0].components[0]
    assert len(fb.fields) == 2
    assert all(isinstance(f, FilterField) for f in fb.fields)
    assert fb.fields[0].field == "status" and fb.fields[0].type == "search"
    assert fb.fields[1].field == "owner" and fb.fields[1].type == "search"


def test_rich_text_editor_renders_clean():
    wf = _wireframe(
        {"id": "rte-1", "kind": "richTextEditor",
         "source": {"connectionId": "c", "table": "s.t"}, "field": "body_html",
         "toolbar": ["bold", "italic", "headings"],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "window.Conjure.RichTextEditor" in code


def test_bottom_tabs_renders_clean():
    wf = _wireframe(
        {"id": "bt-1", "kind": "bottomTabs",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}}
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    assert "Conjure.embeds" in code


def test_text_truncates_with_ellipsis():
    """Text widgets must emit ellipsis-truncation styles so over-long
    content clips at cell bounds instead of wrapping or escaping."""
    wf = _wireframe(
        {"id": "t-long", "kind": "text",
         "text": "this is a fairly long string that would normally wrap or overflow",
         "level": 2, "align": "left",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 2, "rowSpan": 1}}
    )
    code = render_page(wf, RenderContext())
    # The truncation styles must be present on the inner text element.
    assert "textOverflow: 'ellipsis'" in code
    assert "whiteSpace: 'nowrap'" in code
    # And the cell wrapper overflows hidden, not auto.
    assert "overflow: 'hidden'" in code


def test_cell_wrapper_uses_hidden_overflow_not_auto():
    """The cell wrapper for any component must use overflow:hidden so
    content can't escape laterally into adjacent cells. The previous
    'auto' setting let long values bleed into the next column."""
    wf = _wireframe(
        {"id": "t-1", "kind": "text", "text": "x",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}},
        {"id": "t-2", "kind": "text", "text": "y",
         "gridLayout": {"col": 5, "row": 1, "colSpan": 4, "rowSpan": 1}},
    )
    code = render_page(wf, RenderContext())
    # Cell wrappers all use overflow: hidden — search for the wrap pattern.
    assert "overflow: 'auto'" not in code or code.count("overflow: 'hidden'") > code.count("overflow: 'auto'")


def test_detail_field_value_truncates():
    """A view-mode Detail with a bound text label and a long value must
    truncate the value with ellipsis, not let it wrap and overlap the
    label cell. This is the detention-facilities Detail modal failure
    mode."""
    wf = _wireframe(
        {
            "id": "d-1",
            "kind": "detail",
            "source": {"connectionId": "c", "table": "s.t"},
            "mode": "view",
            "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 6},
            "layout": {
                "components": [
                    {"id": "lbl", "kind": "text", "text": "Name",
                     "level": "normal", "weight": "bold", "align": "left",
                     "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}},
                    {"id": "val", "kind": "text", "text": "{{name}}",
                     "level": "normal", "align": "left",
                     "source": {"connectionId": "c", "table": "s.t"},
                     "gridLayout": {"col": 5, "row": 1, "colSpan": 8, "rowSpan": 1}},
                ]
            }
        }
    )
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()
    # Detail inner cells must carry truncation styles. Look for them.
    assert "textOverflow: 'ellipsis'" in code


def test_modal_with_title_and_close_passes_self_validation():
    """Regression: a modal with title + close-X used to emit an <h3> and
    <button> not wrapped in any data-cj-id ancestor, causing the
    deterministic renderer to fail its OWN validator and silently fall
    through to AI. The fix: the modal overlay div carries data-cj-id=mid.

    This test would catch that regression — if the modal's title h3 or
    close button looks stray to the validator, the deterministic path
    bails and the user gets AI-hallucinated output."""
    wf = {
        "schemaVersion": 1,
        "layout": [
            {"id": "sec-1", "kind": "section", "components": [
                {"id": "open-btn", "kind": "button", "label": "Open",
                 "action": {"type": "openModal", "targetId": "mdl-1"},
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
            ]}
        ],
        "modals": [
            {"id": "mdl-1", "kind": "modal", "title": "Facility Details",
             "showCloseX": True, "blockBackground": True,
             "gridCols": 12, "gridRows": 12, "components": [
                 {"id": "d-1", "kind": "detail",
                  "source": {"connectionId": "c", "table": "s.t"}, "mode": "view",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 10},
                  "layout": {"components": [
                      {"id": "lbl", "kind": "text", "text": "Name", "align": "left",
                       "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}},
                      {"id": "val", "kind": "text", "text": "{{name}}", "align": "left",
                       "source": {"connectionId": "c", "table": "s.t"},
                       "gridLayout": {"col": 5, "row": 1, "colSpan": 8, "rowSpan": 1}},
                  ]}},
                 {"id": "close-btn", "kind": "button", "label": "Close",
                  "action": {"type": "custom", "description": "close"},
                  "gridLayout": {"col": 1, "row": 11, "colSpan": 12, "rowSpan": 2}}
             ]}
        ],
    }
    assert all_kinds_covered(wf)
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, "modal emission must validate cleanly — was: " + result.summary()


def test_modal_no_title_no_close_still_validates():
    """Modal with no title (empty string) and no close-X should still
    validate cleanly. Guards against an emit path where the absence of
    title/close happens to make the validator pass for the wrong reason."""
    wf = {
        "schemaVersion": 1,
        "layout": [
            {"id": "sec-1", "kind": "section", "components": [
                {"id": "t-1", "kind": "text", "text": "hi",
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
            ]}
        ],
        "modals": [
            {"id": "mdl-2", "kind": "modal", "title": "",
             "showCloseX": False, "blockBackground": True,
             "gridCols": 6, "gridRows": 6, "components": [
                 {"id": "inside", "kind": "text", "text": "modal content",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 6}}
             ]}
        ],
    }
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_modal_with_stateful_child_uses_helper_pattern():
    """Critical hooks-safety invariant: when a modal contains a stateful
    child (Detail/Table/KPI/etc.), the child MUST be refactored into a
    module-scope React component helper so its hooks belong to the
    helper, not to App. Then conditional `return null` on the modal is
    safe — React mounts/unmounts the helper cleanly without changing
    App's hook call count.

    The forbidden anti-pattern: inline IIFE children that call
    React.useState directly inside App's render. Those move hooks into
    App's render, and opening the modal mid-session adds new hooks,
    crashing the whole tree."""
    wf = {
        "schemaVersion": 1,
        "layout": [
            {"id": "sec-1", "kind": "section", "components": [
                {"id": "t-1", "kind": "text", "text": "Page",
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
            ]}
        ],
        "modals": [
            {"id": "mdl-1", "kind": "modal", "title": "Detail",
             "gridCols": 12, "gridRows": 12, "components": [
                 {"id": "d-1", "kind": "detail",
                  "source": {"connectionId": "c", "table": "s.t"}, "mode": "view",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 12},
                  "layout": {"components": []}}
             ]}
        ],
    }
    code = render_page(wf, RenderContext())
    # The Detail child must be a module-scope helper component declaration.
    assert "function _Cmp_detail_d_1(props) {" in code
    # The App body must reference it via createElement, NOT inline an IIFE.
    assert "React.createElement(_Cmp_detail_d_1, null)" in code
    # And validates cleanly.
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_tabs_with_stateful_panel_children_use_helper_pattern():
    """Same invariant for tabs — switching tabs mounts/unmounts the
    panel's child helpers. The children must be module-scope helpers,
    not inline IIFEs whose hooks would belong to App."""
    wf = _wireframe(
        {"id": "tb-1", "kind": "tabs",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 12},
         "tabs": [
             {"id": "t-a", "label": "A", "components": [
                 {"id": "tbl-in-a", "kind": "table",
                  "source": {"connectionId": "c", "table": "s.t"},
                  "headerStrip": {"cols": 12, "components": []},
                  "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": []},
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 11}}
             ]},
             {"id": "t-b", "label": "B", "components": [
                 {"id": "kpi-in-b", "kind": "kpi", "mode": "simple",
                  "source": {"connectionId": "c", "table": "s.t"},
                  "metric": "x", "aggregation": "sum",
                  "gridLayout": {"col": 1, "row": 1, "colSpan": 6, "rowSpan": 6}}
             ]}
         ]}
    )
    code = render_page(wf, RenderContext())
    # Both stateful children must be module-scope helpers.
    assert "function _Cmp_table_tbl_in_a(props) {" in code
    assert "function _Cmp_kpi_kpi_in_b(props) {" in code
    # Referenced by createElement.
    assert "React.createElement(_Cmp_table_tbl_in_a, null)" in code
    assert "React.createElement(_Cmp_kpi_kpi_in_b, null)" in code
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_full_coverage_kitchen_sink():
    """A wireframe that uses every covered kind together. Confirms (a) the
    coverage gate accepts it, (b) every emitter co-exists without breakage,
    (c) the validator passes the emission."""
    wf = {
        "schemaVersion": 1,
        "layout": [
            {"id": "sec-A", "kind": "section", "components": [
                {"id": "x-text", "kind": "text", "text": "Title",
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 1}},
                {"id": "x-kpi", "kind": "kpi", "mode": "simple",
                 "source": {"connectionId": "c", "table": "s.t"},
                 "metric": "a", "aggregation": "sum",
                 "gridLayout": {"col": 1, "row": 2, "colSpan": 6, "rowSpan": 4}},
                {"id": "x-chart", "kind": "chart", "chartType": "bar",
                 "source": {"connectionId": "c", "table": "s.t"},
                 "xAxis": "m", "yAxis": "v",
                 "gridLayout": {"col": 7, "row": 2, "colSpan": 12, "rowSpan": 4}},
                {"id": "x-table", "kind": "table",
                 "source": {"connectionId": "c", "table": "s.t"},
                 "headerStrip": {"cols": 12, "components": [
                     {"id": "h-name", "kind": "text", "text": "Name",
                      "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}}
                 ]},
                 "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": [
                     {"id": "c-name", "kind": "text", "text": "{{name}}",
                      "source": {"connectionId": "c", "table": "s.t"},
                      "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}}
                 ]},
                 "gridLayout": {"col": 1, "row": 6, "colSpan": 24, "rowSpan": 12}},
            ]}
        ],
        "modals": [],
    }
    assert all_kinds_covered(wf)
    code = render_page(wf, RenderContext())
    result = validate_emitted_code(code, wf)
    assert result.ok, result.summary()


def test_id_manifest_includes_all_layers():
    wf = {
        "schemaVersion": 1,
        "layout": [
            {"id": "sec-A", "kind": "section", "components": [
                {"id": "tbl-1", "kind": "table",
                 "source": {"connectionId": "c", "table": "s.t"},
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 12},
                 "headerStrip": {"cols": 12, "components": [
                     {"id": "h-1", "kind": "text", "text": "x",
                      "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}}
                 ]},
                 "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": [
                     {"id": "c-1", "kind": "text", "text": "y",
                      "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}}
                 ]}}
            ]}
        ],
        "modals": [
            {"id": "mdl-1", "kind": "modal", "components": [
                {"id": "btn-mdl", "kind": "button", "label": "OK",
                 "action": {"type": "custom", "description": "x"},
                 "gridLayout": {"col": 1, "row": 1, "colSpan": 4, "rowSpan": 1}}
            ]}
        ],
    }
    ids = collect_wireframe_ids(wf)
    assert ids == {"sec-A", "tbl-1", "h-1", "c-1", "mdl-1", "btn-mdl"}


# ── Hub-selection scoping (record-emit filters + child auto-scope) ──────────


_PROJ_JOINS = [
    {"left_schema": "public", "left_table": "tasks", "left_column": "project_id",
     "right_schema": "public", "right_table": "projects", "right_column": "id",
     "label": "project", "cardinality": "to_one", "enabled": True},
    {"left_schema": "public", "left_table": "project_statuses", "left_column": "project_id",
     "right_schema": "public", "right_table": "projects", "right_column": "id",
     "label": "project", "cardinality": "to_one", "enabled": True},
]


def _record_filter_bar(empty="none"):
    return {"id": "fb-1", "kind": "filterBar",
            "source": {"connectionId": "c", "table": "public.projects"},
            "fields": [{"field": "name", "type": "dropdown",
                        "emit": "record", "emptyBehavior": empty}],
            "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 2}}


def test_record_emit_filter_wires_child_scope():
    """A record-emit projects selector + a tasks table one FK hop away:
    the emitted table subscribes to the projects selection with the FK
    column baked in at render time, and rows pass through _cjApplyScope."""
    wf = _wireframe(
        _record_filter_bar(),
        {"id": "tbl-1", "kind": "table",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "headerStrip": {"cols": 12, "components": []},
         "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": []},
         "gridLayout": {"col": 1, "row": 3, "colSpan": 24, "rowSpan": 20}},
    )
    ctx = RenderContext(schema_catalog={"c": {"joins": _PROJ_JOINS}})
    code = render_page(wf, ctx)
    # The hub was collected from the record-emit field.
    assert ctx.record_hubs == {"public.projects": {"empty": "none"}}
    # FilterBar: entity selector writes/clears the page-wide selection.
    assert "window.Conjure.selection.set(\"public.projects\"" in code.replace("'", '"')
    assert "recordRows" in code
    # Record fields never ride the value-filter bus.
    assert "_recordSkip" in code
    # Table: scope defs baked with the FK column, applied around filters.
    assert "_cjScopeDefs" in code
    assert '"fk": "project_id"' in code.replace("'", '"')
    assert "_cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes)" in code
    # emptyBehavior 'none' → blank state present.
    assert "Filter by " in code


def test_record_emit_scope_all_behavior_no_blank_requirement():
    """emptyBehavior 'all' still wires the scope but the widget renders
    normally with no selection (blank state stays inert)."""
    wf = _wireframe(
        _record_filter_bar(empty="all"),
        {"id": "kpi-1", "kind": "kpi", "mode": "simple",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "metric": "id", "aggregation": "count",
         "gridLayout": {"col": 1, "row": 3, "colSpan": 6, "rowSpan": 4}},
    )
    ctx = RenderContext(schema_catalog={"c": {"joins": _PROJ_JOINS}})
    code = render_page(wf, ctx)
    assert '"empty": "all"' in code.replace("'", '"')
    assert "_cjApplyScope" in code


def test_ambiguous_fk_paths_do_not_wire():
    """Two joins from the widget table to the hub (assigned_to AND
    created_by → users) is a guess the renderer must not make: the widget
    stays unwired (inert scope constants, no _cjScopeDefs)."""
    joins = [
        {"left_schema": "public", "left_table": "tasks", "left_column": "assigned_to",
         "right_schema": "public", "right_table": "users", "right_column": "id",
         "label": "assignee", "cardinality": "to_one", "enabled": True},
        {"left_schema": "public", "left_table": "tasks", "left_column": "created_by",
         "right_schema": "public", "right_table": "users", "right_column": "id",
         "label": "creator", "cardinality": "to_one", "enabled": True},
    ]
    wf = _wireframe(
        {"id": "fb-1", "kind": "filterBar",
         "source": {"connectionId": "c", "table": "public.users"},
         "fields": [{"field": "name", "type": "dropdown", "emit": "record"}],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 2}},
        {"id": "cg-1", "kind": "cardGrid",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "titleField": "title", "bodyFields": [],
         "gridLayout": {"col": 1, "row": 3, "colSpan": 24, "rowSpan": 20}},
    )
    ctx = RenderContext(schema_catalog={"c": {"joins": joins}})
    code = render_page(wf, ctx)
    assert "_cjScopeDefs" not in code
    assert "var _cjScopes = []; var _cjScopeBlank = false" in code


def test_kanban_columns_source_emits_stable_columns():
    """columnsSource kanban: fetches the columns table, orders columns,
    matches cards by key, renders empty columns, seeds the hub FK on add."""
    wf = _wireframe(
        _record_filter_bar(),
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status_id", "titleField": "title", "bodyFields": [],
         "columnsSource": {"connectionId": "c", "table": "public.project_statuses"},
         "columnsLabelField": "name", "columnsKeyField": "id",
         "columnsOrderField": "sort_order",
         "gridLayout": {"col": 1, "row": 3, "colSpan": 24, "rowSpan": 20}},
    )
    ctx = RenderContext(schema_catalog={"c": {"joins": _PROJ_JOINS}})
    code = render_page(wf, ctx)
    # Second fetch for the columns table.
    assert "project_statuses" in code
    # Union scope block: rows AND columns tables both hub-scoped.
    assert "_cjRowScopeDefs" in code
    assert "_cjColScopeDefs" in code
    # Column build from rows of the columns table + overflow column.
    assert "_colKey" in code and "_colOrder" in code
    assert "'—'" in code
    # Add-item seeds the selected hub FK.
    assert "seed[sc.fk] = sc.sel.id" in code


def test_legacy_kanban_unchanged_without_columns_source():
    """No columnsSource → distinct-groupBy columns, no columns fetch."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title", "bodyFields": [],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "_cjRowScopeDefs" not in code
    assert "cols = Object.keys(groups)" in code


# ── Dotted (joined) bound fields in widget fetches ──────────────────────────


def test_dotted_bound_fields_fetch_with_fields_param():
    """A kanban showing assignee.name must ask the server to resolve the
    join: fetch URL carries ?fields=*,<dotted refs>. Direct-only widgets
    keep the bare URL."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title",
         "bodyFields": ["assignee.name", "due"],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "?fields=*,assignee.name" in code

    wf2 = _wireframe(
        {"id": "kb-2", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title", "bodyFields": ["due"],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code2 = render_page(wf2, RenderContext())
    assert "?fields=" not in code2


def test_table_row_template_tokens_collect_dotted_refs():
    """Shorthand {{relation.field}} tokens inside a rowTemplate ride the
    table's fetch as dotted ?fields= refs."""
    wf = _wireframe(
        {"id": "tbl-1", "kind": "table",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "headerStrip": {"cols": 12, "components": []},
         "rowTemplate": {"cols": 12, "rows": 1, "rowHeightPx": 44, "components": [
             {"id": "c-1", "kind": "text", "text": "{{assignee.name}}",
              "source": {"connectionId": "c", "table": "public.tasks"},
              "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 1}},
         ]},
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 20}},
    )
    code = render_page(wf, RenderContext())
    assert "?fields=*,assignee.name" in code


def test_join_discovery_suffix_match():
    """status_id must find project_statuses when no bare statuses table
    exists — but stay quiet when two compound tables both match."""
    from src.admin.introspect import _discover_joins

    def _tbl(*fields):
        return {"fields": [{"name": f} for f in fields]}

    schemas = {"public": {"tables": {
        "tasks": _tbl("id", "title", "status_id"),
        "project_statuses": {"fields": [{"name": "id"}, {"name": "name"}],
                              "name": "project_statuses"},
    }}}
    # _discover_joins reads t["name"] via _record? Build minimal shapes it uses.
    for t_name, t in schemas["public"]["tables"].items():
        t.setdefault("name", t_name)
    joins = _discover_joins(schemas, fk_rows=[])
    hits = [j for j in joins
            if j["left_table"] == "tasks" and j["right_table"] == "project_statuses"
            and j["cardinality"] == "to_one"]
    assert len(hits) == 1, joins
    assert hits[0]["left_column"] == "status_id"
    assert hits[0]["discovery"] == "pattern"

    # Ambiguous: two *_statuses tables → no guess.
    schemas2 = {"public": {"tables": {
        "tasks": _tbl("id", "status_id"),
        "project_statuses": _tbl("id", "name"),
        "order_statuses": _tbl("id", "name"),
    }}}
    for t_name, t in schemas2["public"]["tables"].items():
        t.setdefault("name", t_name)
    joins2 = _discover_joins(schemas2, fk_rows=[])
    assert not [j for j in joins2 if j["left_column"] == "status_id"]


# ── Kanban drag & drop ──────────────────────────────────────────────────────


def test_kanban_dnd_emits_handlers_and_patch():
    """cardOrderField enables within-column reorder: cards sort by it,
    drops renumber via PATCH, adds seed the position, and onCardMove
    triggers fire after persist."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status_id", "titleField": "title", "bodyFields": [],
         "cardOrderField": "position",
         "triggers": [{"trigger": "onCardMove",
                       "action": {"type": "runAction", "actionId": "act-1"}}],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "var performDrop = function (id, at)" in code
    assert "var cardPointerDown = function (row)" in code
    assert "var canDrag = true" in code
    assert "'data-cj-kb-col': col.k" in code
    assert "method: 'PATCH'" in code
    assert "var orderField = \"position\"" in code or "var orderField = 'position'" in code
    assert "seed[orderField] = (count || 0) + 1" in code
    # onCardMove dispatch runs after the PATCH chain resolves.
    assert "fromColumn: fromColKey, toColumn: col.k" in code


def test_kanban_without_order_field_still_drags_across():
    """No cardOrderField → cross-column drag only; no renumbering, no
    position seeding."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title", "bodyFields": [],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "var canDrag = true" in code
    assert "var orderField = \"\"" in code or "var orderField = ''" in code
    assert "if (sameCol && !orderField) return;" in code


def test_kanban_dotted_group_by_disables_drag():
    """A dotted groupBy is read-only (writes can't traverse joins) —
    drag must be off."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "project_status.name", "titleField": "title", "bodyFields": [],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "var canDrag = false" in code


# ── Kanban add button + context menu ────────────────────────────────────────


def test_kanban_add_modal_and_context_menu():
    """addAction='openModal' routes + Add through the modal with the seed
    as context; every kanban gets the right-click menu with confirm-gated
    delete and refetch-on-success."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status_id", "titleField": "title", "bodyFields": [],
         "cardOrderField": "position",
         "addAction": "openModal", "addActionTarget": "mdl-add",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
        modals=[{"id": "mdl-add", "kind": "modal", "components": []}],
    )
    code = render_page(wf, RenderContext())
    assert "cj-open-modal" in code and "mdl-add" in code
    assert "_cjRenderCtxMenu" in code
    assert "window.confirm('Delete" in code
    assert "method: 'DELETE'" in code
    assert "setReloadNonce" in code
    assert "Move to top" in code


def test_kanban_add_none_hides_button():
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title", "bodyFields": [],
         "addAction": "none",
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "+ Add item" not in code


def test_kanban_quick_add_surfaces_failure():
    """Quick add must check the response and toast on failure — a table
    with required fields 500s and previously died silently."""
    wf = _wireframe(
        {"id": "kb-1", "kind": "kanban",
         "source": {"connectionId": "c", "table": "public.tasks"},
         "groupBy": "status", "titleField": "title", "bodyFields": [],
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 24}},
    )
    code = render_page(wf, RenderContext())
    assert "Add failed: " in code
    assert "use an Add modal" in code


def test_table_multi_row_template():
    """rowTemplate.rows > 1: each data row renders rows × rowHeightPx tall
    with a matching inner grid — the 'Row height' Table setting."""
    wf = _wireframe(
        {"id": "tbl-1", "kind": "table",
         "source": {"connectionId": "c", "table": "s.t"},
         "headerStrip": {"cols": 12, "components": []},
         "rowTemplate": {"cols": 12, "rows": 3, "rowHeightPx": 44, "components": [
             {"id": "c-1", "kind": "text", "text": "{{name}}",
              "source": {"connectionId": "c", "table": "s.t"},
              "gridLayout": {"col": 1, "row": 1, "colSpan": 12, "rowSpan": 2}},
         ]},
         "gridLayout": {"col": 1, "row": 1, "colSpan": 24, "rowSpan": 20}},
    )
    code = render_page(wf, RenderContext())
    assert "repeat(3, 1fr)" in code
    assert "height: '132px'" in code


def test_row_template_rows_bounded():
    """rows is clamped 1–5 at the schema layer."""
    import pytest as _pytest
    from src.conjure.wireframe import TableRowTemplate
    assert TableRowTemplate(rows=5).rows == 5
    with _pytest.raises(Exception):
        TableRowTemplate(rows=6)
    with _pytest.raises(Exception):
        TableRowTemplate(rows=0)
