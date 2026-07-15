"""Deterministic wireframe → React.createElement code emitter.

The design canvas IS the page. This module takes a WireframeDoc and emits the
exact React function the runtime executes. No AI in this path. The wireframe
is the spec; the output is mechanical.

Output shape: a single JS string defining `function App(props) { ... }`,
suitable for splicing into the existing /generate JSON envelope. The runtime
shell wraps the App in <ErrorBoundary> and mounts it.

Convention recap (already established in WIREFRAME_PRIMER):
- React.createElement only; no JSX, no imports.
- Each section is a CSS Grid div with id 'cj-sec-<sectionId>' and 24 cols × 24
  equal rows (fixed) or content-driven rows (scrollable).
- Each component is wrapped in a div with id 'cj-cmp-<compId>' carrying the
  gridColumn/gridRow placement.
- Responsive overrides drive a <style> block emitted as the first child of
  the outer App.
- Data fetches go to /data/<connectionId>/<schema>/<table>; the runtime shell
  injects Authorization.
- Brand CSS vars (--brand-*) are set on the iframe shell and consumed here as
  string literals.

The validator (wireframe_validator.py) confirms the emitted code reflects
exactly this wireframe — every React.createElement traces to a wireframe id
or to a documented runtime call.
"""

from __future__ import annotations

import json
import re
from typing import Optional, Tuple

# Grid dimensions come from the single source of truth — the SAME definition the
# schema, the layout-intent compiler, and the canvas read. The CSS grids this
# renderer emits MUST match what the canvas renders; both derive from grid_spec
# (feedback_ai_grid_is_human_grid, feedback_two_renderers_parity).
from . import grid_spec


COVERED_KINDS: set[str] = {
    'section',
    'text',
    'blockText',
    'image',
    'divider',
    'verticalLine',
    'table',
    'button',
    'iconButton',
    'input',
    'checkbox',
    'detail',
    'aiPanel',
    # Round 2: added 2026-06-21 — full coverage.
    'tabs',
    'kpi',
    'chart',
    'cardGrid',
    'kanban',
    'filterBar',
    'richTextEditor',
    'bottomTabs',
    # Portal auth primitives: fixed built-in login form (2026-07-12) and
    # sign-out button (2026-07-13).
    'login',
    'logout',
    'sso',
    # 'modal' is included via the modals array, not the layout — the
    # used_kinds walker handles it specially.
    'modal',
}
"""Kinds the deterministic emitter handles end-to-end. The router uses this
set as a coverage gate — if a wireframe uses ONLY these kinds, the
deterministic path runs. Otherwise the AI fallback path runs (with the
rejection-warning prompt). As more kinds are added below, expand this set.
"""


# ── Public entry point ──────────────────────────────────────────────────────


def all_kinds_covered(wf: dict) -> bool:
    """True iff every component kind used anywhere in the wireframe is in
    COVERED_KINDS. Sections always pass (the kind label 'section' is in the
    set above). Modals and their contents are walked recursively."""
    if not isinstance(wf, dict):
        return False
    uncovered = _used_kinds(wf) - COVERED_KINDS
    return not uncovered


def render_page(wf: dict, ctx: 'RenderContext') -> str:
    """Render a wireframe to the JS string the runtime executes.

    Raises CoverageError if the wireframe uses kinds the renderer hasn't
    implemented yet — the caller (router) catches this and falls back to AI.
    """
    uncovered = _used_kinds(wf) - COVERED_KINDS
    if uncovered:
        raise CoverageError(sorted(uncovered))

    sections = wf.get('layout') or []
    modals = wf.get('modals') or []
    actions = wf.get('actions') or []
    page_triggers = wf.get('pageTriggers') or {}

    # Trees to emit: the desktop/base tree always, plus each authored
    # breakpoint tree. Exactly one tree mounts at runtime (picked by
    # _cjUseViewport); the others exist only as element descriptors.
    bps = wf.get('breakpoints') or {}
    trees: list[tuple[str, str, list, int]] = [
        ('desktop', '', sections, grid_spec.PAGE_COLS)]
    if isinstance(bps, dict):
        for vp, prefix in (('mobile', 'mb'), ('tablet', 'tb')):
            t = bps.get(vp)
            if isinstance(t, dict):
                trees.append((vp, prefix, t.get('layout') or [],
                              grid_spec.VIEWPORTS[vp]['cols']))
    multi_tree = len(trees) > 1

    # Within-page section routing metadata (per tree). The App renders ONE
    # section at a time, chosen from props.subRoute (the runtime owns
    # URL<->state — see project_within_page_url_convention). A section is
    # "detail-style" when it sets key_field or holds a Detail widget; any
    # non-empty subRoute whose first segment doesn't name a section falls to
    # it (matches the row-click router.go(<table>/<id>) navigation, which
    # doesn't carry a section name).
    def _is_detail_section(s):
        s = s or {}
        if s.get('key_field'):
            return True
        return any((c or {}).get('kind') == 'detail' for c in (s.get('components') or []))

    def _section_meta_js(tree_sections):
        return json.dumps([
            {'name': (s or {}).get('name'), 'def': bool((s or {}).get('default')),
             'detail': _is_detail_section(s)}
            for s in tree_sections
        ])

    # Emit one tree's sections. Record-emit selectors define the tree's hub
    # entities BEFORE any component is emitted — every data widget's scope
    # block reads ctx.record_hubs. Hubs are per-tree: only one tree is
    # mounted at a time, so its own FilterBars are the live selectors.
    # A Detail widget additionally makes its bound table a hub for the OTHER
    # widgets in its section — section-local by design; Detail-derived
    # entries win on collision so emptyBehavior is 'none' inside the detail
    # pane regardless of any selector's setting.
    def _emit_tree(tree_sections, prefix, cols):
        ctx.helper_prefix = prefix
        ctx.tree_cols = cols
        base_hubs = _collect_record_hubs({'layout': tree_sections, 'modals': modals})
        ctx.record_hubs = base_hubs

        def hubbed(s: dict) -> str:
            ctx.record_hubs = {**base_hubs, **_detail_hubs_for_section(s or {})}
            try:
                return _emit_section(s, ctx)
            finally:
                ctx.record_hubs = base_hubs

        calls = ',\n      '.join(hubbed(s) for s in tree_sections)
        return '[' + calls + ']' if calls else '[]'

    tree_arrays: dict[str, tuple[str, str]] = {}   # vp -> (sections_array, meta_js)
    for vp, prefix, tree_sections, cols in trees:
        tree_arrays[vp] = (_emit_tree(tree_sections, prefix, cols),
                           _section_meta_js(tree_sections))

    # Modals are global (shared by every tree) — emit once, on desktop
    # hubs/prefix/cols, matching how they were authored.
    ctx.helper_prefix = ''
    ctx.tree_cols = grid_spec.PAGE_COLS
    ctx.record_hubs = _collect_record_hubs({'layout': sections, 'modals': modals})
    modal_calls = ',\n      '.join(_emit_modal(m, ctx) for m in modals)

    any_scrollable = any(
        (s or {}).get('scrollable')
        for _, _, tree_sections, _ in trees for s in tree_sections
    )

    # State plumbing for modals (open/close). Each modal owns one boolean
    # plus an optional `context` payload (set when opened via rowOpenModal).
    modal_state = _emit_modal_state(modals)

    # Module-scope custom-action helpers + ctx builder + action registry.
    # Emitted even when `actions` is empty so the ctx surface (used by
    # page-trigger built-ins like openModal at page-load) is always present.
    action_helpers = _emit_action_helpers(actions, modals)

    # Page-lifecycle trigger hooks (onLoad/onReady/onUnload/onEmbedNavigate/timer).
    # The wireframe doesn't carry a page id directly — we use a stable
    # surrogate based on the DESKTOP section ids (stable across viewports)
    # so multi-instance pages don't collide.
    page_id_surrogate = ','.join(s.get('id', '') for s in sections if isinstance(s, dict))
    page_trigger_effects = _emit_all_page_trigger_effects(page_triggers, page_id_surrogate)

    modals_array = '[' + modal_calls + ']' if modal_calls else '[]'

    height_key = 'minHeight' if any_scrollable else 'height'

    # Helper components registered by stateful emitters. Each becomes a
    # module-scope `function _Cmp_<kind>_<id>(props) { ... }` declaration
    # before `function App`. This is what gives them stable identity
    # across App re-renders, so React's hooks can persist per-helper
    # state. Without this, App's re-render would recreate inline helper
    # functions every time and React would remount everything, losing
    # state on every keystroke.
    #
    # The runtime _cjApplyFilters helper is prepended too. Every data
    # widget calls it to narrow its rows by the latest FilterBar event
    # for its source. Emit it unconditionally — it's small and would
    # otherwise need a "did any widget subscribe?" coverage check.
    helper_bodies = '\n\n'.join(
        f"function {name}(props) {{\n{body}\n}}"
        for name, body in ctx.helpers.items()
    )
    helper_decls = (
        _FILTERS_RUNTIME_HELPER + "\n\n" + helper_bodies
        if helper_bodies else _FILTERS_RUNTIME_HELPER
    )

    d_secs, d_meta = tree_arrays['desktop']
    if multi_tree:
        # Per-tree arrays + runtime pick. The mounted tree is keyed by the
        # viewport name so crossing a breakpoint REMOUNTS it (components
        # re-fetch; hub selection lives outside React and survives). While
        # an authored non-desktop tree is mounted, <body> carries
        # data-cj-authored-bp — the shells' safety-net CSS is gated off by
        # it, so the authored 4/12-col grids render exactly as designed.
        tree_decls = [f"  var __dSecs = {d_secs};", f"  var __dMeta = {d_meta};"]
        pick_branches = []
        for vp, short in (('mobile', 'm'), ('tablet', 't')):
            if vp in tree_arrays:
                secs_js, meta_js = tree_arrays[vp]
                tree_decls.append(f"  var __{short}Secs = {secs_js};")
                tree_decls.append(f"  var __{short}Meta = {meta_js};")
                pick_branches.append(
                    f"if (__vp === '{vp}') {{ __secs = __{short}Secs; "
                    f"__meta = __{short}Meta; __bpAuthored = true; }}"
                )
        tree_decls_js = '\n'.join(tree_decls)
        pick_js = '\n  else '.join(pick_branches)
        viewport_block = f"""  var __vp = _cjUseViewport();
{tree_decls_js}
  var __secs = __dSecs, __meta = __dMeta, __bpAuthored = false;
  {pick_js}
  React.useEffect(function () {{
    if (__bpAuthored) {{ document.body.setAttribute('data-cj-authored-bp', ''); }}
    else {{ document.body.removeAttribute('data-cj-authored-bp'); }}
    return function () {{ document.body.removeAttribute('data-cj-authored-bp'); }};
  }}, [__bpAuthored]);"""
        section_expr = "React.createElement(React.Fragment, { key: __vp }, __secs[__i] || null)"
    else:
        viewport_block = f"""  var __secs = {d_secs};
  var __meta = {d_meta};"""
        section_expr = "(__secs[__i] || null)"

    app_fn = f"""function App(props) {{
{modal_state}
{page_trigger_effects}
{viewport_block}
  // Pick the active section from the URL sub-route. Empty -> the default
  // section; "<name>/..." -> the section named <name>; an unmatched non-empty
  // segment (e.g. the row-click's <table>/<id>) -> the detail-style section.
  // The detail reads the published selection to show the clicked record.
  var __sub = (props && props.subRoute) || '';
  var __seg = __sub.split('/')[0];
  var __i = -1;
  if (__seg) {{
    for (var k = 0; k < __meta.length; k++) {{ if (__meta[k].name === __seg) {{ __i = k; break; }} }}
    if (__i < 0) {{ for (var k = 0; k < __meta.length; k++) {{ if (__meta[k].detail) {{ __i = k; break; }} }} }}
  }}
  if (__i < 0) {{ for (var k = 0; k < __meta.length; k++) {{ if (__meta[k].def) {{ __i = k; break; }} }} }}
  if (__i < 0) {{ __i = 0; }}
  return React.createElement(
    'div',
    {{ className: 'cj-page', style: {{ {height_key}: '100vh', display: 'flex', flexDirection: 'column', margin: 0, background: 'var(--cj-page-bg, var(--brand-bg))' }} }},
    {section_expr},
    ...{modals_array}.flat()
  );
}}
"""

    viewport_helper = _VIEWPORT_RUNTIME_HELPER + "\n\n" if multi_tree else ""
    return viewport_helper + helper_decls + "\n\n" + action_helpers + "\n\n" + app_fn


# ── Errors ──────────────────────────────────────────────────────────────────


class CoverageError(Exception):
    """Raised when the wireframe uses a kind the renderer doesn't handle yet."""

    def __init__(self, uncovered: list[str]):
        self.uncovered = uncovered
        super().__init__(f"uncovered kinds: {uncovered}")


# ── Context ─────────────────────────────────────────────────────────────────


class RenderContext:
    """Carries cross-cutting render-time inputs:
    - schema_catalog: dict mapping connection_id -> {'joins': [join dicts]}
      where each join carries left_schema/left_table/left_column/
      right_schema/right_table/right_column/cardinality/enabled (the
      connection catalog's relationship matrix). Used by child-table
      auto-scope: a widget whose table has exactly one to_one join to a
      record-emit hub gets its rows narrowed by that hub's page-wide
      selection.
    - record_hubs: dict mapping 'schema.table' -> {'empty': 'all'|'none'}
      for every table selected by a record-emit FilterBar field on this
      page. Computed by render_page before sections are emitted.
    - ai_panel_ids: set of wireframe ids for aiPanel components whose
      compiled code lives in the server-spliced preamble.
    - helpers: ordered dict mapping helper-component-name -> function body.
      Each stateful emitter registers a helper here and references it by
      name. render_page prepends every helper as a module-scope function
      declaration before `function App`, so they have stable references
      across App re-renders (which is what React requires for state to
      persist).

    The helper pattern is the key to hook stability: every stateful
    wireframe component (Detail, Table, KPI, Chart, etc.) becomes a real
    React component. Its hooks belong to the helper, not to App.
    Conditional rendering (modal open/closed, tab active/inactive) is
    therefore safe — React mounts/unmounts the helper component cleanly
    and App's hook list stays constant.
    """

    def __init__(
        self,
        schema_catalog: Optional[dict] = None,
        ai_panel_ids: Optional[set[str]] = None,
    ):
        self.schema_catalog = schema_catalog or {}
        self.ai_panel_ids = ai_panel_ids or set()
        # 'schema.table' -> {'empty': 'all'|'none'} for record-emit
        # selectors on the page. Populated by render_page.
        self.record_hubs: dict[str, dict] = {}
        # Insertion-ordered (Python 3.7+ dicts are ordered).
        self.helpers: dict[str, str] = {}
        # Helper-name tree prefix. A derived breakpoint tree keeps component
        # ids on purpose, so emitting two trees would mint the same
        # _Cmp_<kind>_<id> names — render_page sets 'mb'/'tb' while emitting
        # a non-desktop tree to keep module-scope declarations distinct.
        self.helper_prefix: str = ''
        # Section grid width for the tree being emitted (24 desktop,
        # 12 tablet, 4 mobile). Same section idiom at every breakpoint —
        # only the column count differs.
        self.tree_cols: int = grid_spec.PAGE_COLS
        # Id of the modal currently being emitted, or '' at page scope.
        # Set by _emit_modal while walking its children so a Detail's
        # built-in Submit/Cancel/Delete buttons know they live in a modal
        # and close it (rather than history.back(), which is the detail-
        # as-route behavior and a no-op for event-opened modals).
        self.enclosing_modal_id: str = ''

    def key_cols(self, conn: str, qualified: str) -> list[str]:
        """Key column(s) for `qualified` (schema.table) on connection
        `conn`, from the catalog's `keys` map (key_columns / row_key,
        resolved by the router when it builds schema_catalog). Falls back
        to ['id'] — the pre-catalog behavior — when the catalog doesn't
        know the table."""
        per = self.schema_catalog.get(conn) or {}
        cols = (per.get('keys') or {}).get(qualified)
        return list(cols) if cols else ['id']

    def register_helper(self, comp_id: str, kind: str, body: str) -> str:
        """Register a helper component and return its name. The body is the
        function body (without the surrounding `function NAME(props) { ... }`
        wrapper — render_page adds that). The body must `return` a single
        React.createElement expression representing the component's full
        rendered output, including the data-cj-id cell wrapper."""
        safe_id = comp_id.replace('-', '_').replace('.', '_')
        prefix = f"{self.helper_prefix}_" if self.helper_prefix else ""
        name = f"_Cmp_{prefix}{kind}_{safe_id}"
        # If two components share an id (shouldn't, but defensive), allow
        # idempotent re-registration.
        self.helpers[name] = body
        return name


# ── Internal helpers ────────────────────────────────────────────────────────


def _used_kinds(wf: dict) -> set[str]:
    """Walk the wireframe and return the set of component kinds present. The
    sentinel 'section' is included so the coverage gate can treat sections as
    a first-class kind even though Section isn't a Component subtype."""
    kinds: set[str] = set()
    if not isinstance(wf, dict):
        return kinds

    def walk(comps: list) -> None:
        for c in comps or []:
            if not isinstance(c, dict):
                continue
            k = c.get('kind')
            if not k:
                continue
            kinds.add(k)
            if k == 'tabs':
                for t in c.get('tabs') or []:
                    walk((t or {}).get('components') or [])
            elif k == 'detail':
                walk(((c.get('layout') or {}) or {}).get('components') or [])
            elif k == 'table':
                walk(((c.get('headerStrip') or {}) or {}).get('components') or [])
                walk(((c.get('rowTemplate') or {}) or {}).get('components') or [])

    for s in wf.get('layout') or []:
        kinds.add('section')
        walk((s or {}).get('components') or [])
    # Authored breakpoint trees are rendered too — the coverage gate must
    # see their kinds as well.
    bps = wf.get('breakpoints') or {}
    if isinstance(bps, dict):
        for vp in ('mobile', 'tablet'):
            tree = bps.get(vp)
            if isinstance(tree, dict):
                for s in tree.get('layout') or []:
                    kinds.add('section')
                    walk((s or {}).get('components') or [])
    for m in wf.get('modals') or []:
        # Modal isn't gated by COVERED_KINDS as a top-level kind; treat its
        # inner components as the gate, plus add 'modal' so we know if any
        # modals are present.
        kinds.add('modal')
        walk((m or {}).get('components') or [])

    return kinds


def _js(s) -> str:
    """JSON-encode a Python value as a JS literal. None → null, bools → true/
    false, strings get proper escaping. Safe for embedding inside emitted JS."""
    return json.dumps(s, ensure_ascii=False)


def _row_id_expr(var: str, key_cols: list[str]) -> str:
    """JS expression for a row's identity, given its table's key columns.
    Single-key tables index the row directly; composite keys go through the
    _cjRowId runtime helper (emitted in _FILTERS_RUNTIME_HELPER), which
    serializes to the 'col1=v1,col2=v2' predicate the /data layer accepts."""
    if len(key_cols) == 1:
        return f"{var}[{_js(key_cols[0])}]"
    return f"_cjRowId({var}, {_js(key_cols)})"


def _grid_style(gl: dict) -> str:
    """Emit a gridColumn/gridRow style fragment from a gridLayout dict.

    The cell wrapper uses `overflow: hidden` — content that would push
    past the cell bounds is CLIPPED, not allowed to expand or wrap into
    neighbors. Text inside opts in to ellipsis truncation via the inner
    text emitter. This matches the canvas-is-spec contract: the designer
    sized the cell deliberately; if content doesn't fit, the answer is
    a bigger cell, not silent layout drift.
    """
    col = (gl or {}).get('col', 1)
    row = (gl or {}).get('row', 1)
    cs = (gl or {}).get('colSpan', 1)
    rs = (gl or {}).get('rowSpan', 1)
    return (
        f"gridColumn: '{col} / span {cs}', "
        f"gridRow: '{row} / span {rs}', "
        f"minWidth: 0, minHeight: 0, overflow: 'hidden'"
    )


def _brand_default_bg(kind: str) -> str:
    """Per-kind cell background default, per the BACKGROUND FILL rule. Mirrors
    WIREFRAME_PRIMER. Returns a CSS-color JS string literal."""
    transparent_kinds = {
        'image', 'divider', 'verticalLine', 'button', 'iconButton',
        'checkbox', 'input', 'text', 'blockText', 'bottomTabs',
        # login draws its own panel chrome on the inner element (surface +
        # border + radius), so the cell wrapper stays transparent — mirrors
        # TRANSPARENT_BG_KINDS in wireframe_render.js. logout is a bare
        # button, same treatment.
        'login',
        'logout',
        'sso',
    }
    if kind in transparent_kinds:
        return "'transparent'"
    # Default fill routes through --cj-widget-bg so a page style preset can
    # re-skin data widgets (see static/style_presets.js). No preset → the
    # var falls back to the brand surface, pixel-identical to before.
    # Explicit comp.background never goes through the var (_bg_expr returns
    # it directly) so author styling always beats the preset.
    return "'var(--cj-widget-bg, var(--brand-surface))'"


def _bg_expr(comp: dict) -> str:
    """Resolve a component's effective background as a JS string literal,
    honoring the explicit comp.background override."""
    raw = comp.get('background')
    if raw:
        return _js(raw)
    # Panes nested inside a panel (Detail layout) default to transparent so
    # they sit ON the panel's fill instead of painting the canvas-level
    # widget surface over it. A preset can tint panel children via its
    # panelChild slot (--cj-panel-child-bg). `__panelChild` is injected by
    # the panel emitter; it never appears in an authored wireframe.
    # Mirrors bgExpr in wireframe_render.js.
    if comp.get('__panelChild'):
        return "'var(--cj-panel-child-bg, transparent)'"
    return _brand_default_bg(comp.get('kind', ''))


def _wrap_cell(comp: dict, inner_js: str, *, suppress_bg: bool = False) -> str:
    """Wrap a per-kind inner element in the standard cell div: id, grid
    placement, background, brand radius. `suppress_bg` is used for buttons
    where the inner element carries the fill itself."""
    bg = "'transparent'" if suppress_bg else _bg_expr(comp)
    kind = comp.get('kind', '')
    # Buttons carry glow/offset shadows on the INNER element (style
    # presets); the wrapper's overflow:hidden would clip them dead at the
    # cell edge. Later duplicate key wins in a JS object literal, so this
    # override is appended after the grid fragment. Mirrors wrapCell in
    # wireframe_render.js.
    overflow_override = (
        "overflow: 'visible', " if kind in ('button', 'iconButton') else ""
    )
    # cj-panel-child marks a pane nested on a panel (Detail layout): its
    # FILL blends to the panel (transparent default via _bg_expr), while
    # preset widget chrome (border, shadow) stays — the component keeps
    # its identity. A preset whose chrome IS a fill effect (glass frost)
    # opts out via its panelChild slot. Mirrors wrapCell in
    # wireframe_render.js.
    panel_child_cls = ' cj-panel-child' if comp.get('__panelChild') else ''
    # comp.padding is a symmetric INSET of the pane inside its grid cell:
    # the wrapper (which carries the background and any preset border/
    # shadow) shrinks, revealing the page background around it. Margin +
    # calc, not CSS padding, so the visible pane edge moves — mirrors
    # wrapCell in wireframe_render.js.
    raw_pad = comp.get('padding')
    pad = raw_pad if isinstance(raw_pad, (int, float)) and raw_pad > 0 else 0
    inset = (
        f"margin: '{pad}px', "
        f"width: 'calc(100% - {pad * 2}px)', "
        f"height: 'calc(100% - {pad * 2}px)', "
    ) if pad else ""
    return (
        "React.createElement('div', {"
        f"id: 'cj-cmp-{comp['id']}', "
        f"'data-cj-kind': {_js(kind)}, "
        f"'data-cj-id': {_js(comp['id'])}, "
        # Stable style-preset hook (style_presets.js selectors).
        f"className: 'cj-cmp cj-kind-{kind}{panel_child_cls}', "
        "style: { "
        f"{_grid_style(comp.get('gridLayout') or {})}, "
        f"{overflow_override}"
        f"{inset}"
        f"background: {bg}, "
        "borderRadius: 'var(--cj-widget-radius, var(--brand-radius, 6px))' "
        "} }, "
        f"{inner_js})"
    )


def _split_source(src_js: str) -> Tuple[str, str]:
    """Given a SourceRef dict, emit (schemaJs, tableJs) JS expressions that
    split source.table on the first dot. Used by data-fetching emissions."""
    # Not used directly; helpers build URL strings inline. Kept for symmetry.
    raise NotImplementedError


def _qualified_split(src: dict) -> tuple[str, str, str]:
    """Return (connId, schema, table) Python strings from a source dict.
    Raises if either piece is missing."""
    conn = src.get('connectionId') or ''
    qt = src.get('table') or ''
    if '.' in qt:
        schema, table = qt.split('.', 1)
    else:
        schema, table = '', qt
    return conn, schema, table


# ── Breakpoint runtime pick ─────────────────────────────────────────────────
# Emitted (module scope, before App) ONLY when the doc has an authored
# breakpoint tree. Mirrors the JS renderer's useViewport: matchMedia at the
# canonical boundaries (mobile ≤767, tablet 768–1023), live re-pick on
# breakpoint crossing. window.__CONJURE_VIEWPORT__ (set by the canvas
# preview shell) wins over matchMedia so previews are deterministic.

_VIEWPORT_RUNTIME_HELPER = """
function _cjUseViewport() {
  function pick() {
    if (window.__CONJURE_VIEWPORT__) return window.__CONJURE_VIEWPORT__;
    try {
      if (window.matchMedia('(max-width: 767px)').matches) return 'mobile';
      if (window.matchMedia('(max-width: 1023px)').matches) return 'tablet';
    } catch (e) {}
    return 'desktop';
  }
  var st = React.useState(pick);
  React.useEffect(function () {
    if (window.__CONJURE_VIEWPORT__ || !window.matchMedia) return undefined;
    var qs = [window.matchMedia('(max-width: 767px)'),
              window.matchMedia('(max-width: 1023px)')];
    function onCh() { st[1](pick()); }
    qs.forEach(function (q) {
      q.addEventListener ? q.addEventListener('change', onCh) : q.addListener(onCh);
    });
    return function () {
      qs.forEach(function (q) {
        q.removeEventListener ? q.removeEventListener('change', onCh) : q.removeListener(onCh);
      });
    };
  }, []);
  return st[0];
}
"""


# ── Cross-widget filter plumbing ────────────────────────────────────────────
# Every data widget (Table, CardGrid, Kanban, KPI, Chart) emits the same
# subscribe-to-bus pattern so a FilterBar sharing its qualified source can
# narrow what's displayed. _cjApplyFilters is shared at module scope in the
# emitted page so each widget calls it without redefinition.

_FILTERS_RUNTIME_HELPER = """
// Apply a {fieldName: {value, type}} filter map to a row list. Empty
// filter values are no-ops. 'dropdown' values match exactly; 'search'
// values match as a case-insensitive substring.
function _cjApplyFilters(rows, filters) {
  if (!rows || !filters) return rows || [];
  var keys = Object.keys(filters);
  if (!keys.length) return rows;
  return rows.filter(function (row) {
    return keys.every(function (k) {
      var f = filters[k] || {};
      var v = f.value;
      if (v == null || v === '') return true;
      var rv = row[k];
      if (rv == null) return false;
      if (f.type === 'dropdown') return String(rv) === String(v);
      return String(rv).toLowerCase().indexOf(String(v).toLowerCase()) !== -1;
    });
  });
}

// Apply hub-selection scopes to a row list. Each scope is
// { fk, sel } where fk is this table's FK column to the hub and sel is
// the hub's current page-wide selection ({id, record} | null). A null
// selection is a no-op here — 'none' emptyBehavior is handled by the
// widget's blank state, not by filtering.
function _cjApplyScope(rows, scopes) {
  if (!rows || !scopes || !scopes.length) return rows || [];
  return rows.filter(function (row) {
    return scopes.every(function (sc) {
      if (!sc.sel) return true;
      return String(row[sc.fk]) === String(sc.sel.id);
    });
  });
}

// Composite-key record identity: serialize the key columns into the
// 'col1=v1,col2=v2' predicate string the /data OData handler accepts as
// a row id. Single-key tables never call this — their emitters inline
// row[<key>] directly. Null when any key column is missing.
function _cjRowId(row, cols) {
  if (!row) return null;
  var parts = [];
  for (var i = 0; i < cols.length; i++) {
    var v = row[cols[i]];
    if (v == null) return null;
    parts.push(cols[i] + '=' + String(v));
  }
  return parts.join(',');
}
""".strip()


def _cj_filter_subscribe_block(qualified: str) -> str:
    """Emit the standard filter-subscribe useState + useEffect block for a
    data widget bound to `qualified` (schema.table). After this block runs,
    a local `filters` variable holds the latest filter map from any
    FilterBar sharing this source."""
    if not qualified:
        # Unbound — no source to listen for; just declare an empty filters.
        return "var filters = {};"
    return (
        f"var fst = React.useState({{}}); var filters = fst[0]; var setFilters = fst[1];\n"
        "  React.useEffect(function () {\n"
        "    if (!window.Conjure || !window.Conjure.bus) return;\n"
        "    var unsubscribe = window.Conjure.bus.subscribe('filter', function (payload) {\n"
        f"      if (!payload || payload.source !== {_js(qualified)}) return;\n"
        "      setFilters(payload.filters || {});\n"
        "    });\n"
        "    return unsubscribe;\n"
        "  }, []);"
    )


def _cj_refresh_subscribe_block(qualified: str, declare_nonce: bool = True) -> str:
    """Emit a reload-nonce + refresh-bus subscription for a data widget
    bound to `qualified` (schema.table).

    When `declare_nonce` is True this declares `reloadNonce`/`setReloadNonce`;
    the widget's fetch effect must then list `reloadNonce` in its deps so a
    'refresh' bus event refetches. A widget that already owns a nonce (the
    kanban) passes declare_nonce=False and reuses its own setReloadNonce.

    'refresh' events are emitted after a modal Submit/Delete writes (see
    _emit_detail_button_handler) and by the ctx.refresh() action helper. A
    refresh with no `table`, or one matching this widget's table, reloads."""
    nonce = (
        "var _rnSt = React.useState(0); var reloadNonce = _rnSt[0]; var setReloadNonce = _rnSt[1];\n  "
        if declare_nonce else ""
    )
    if not qualified:
        return nonce.rstrip()
    return (
        nonce +
        "React.useEffect(function () {\n"
        "    if (!window.Conjure || !window.Conjure.bus) return;\n"
        "    return window.Conjure.bus.subscribe('refresh', function (payload) {\n"
        f"      var t = payload && payload.table;\n"
        f"      if (!t || t === {_js(qualified)}) setReloadNonce(function (n) {{ return n + 1; }});\n"
        "    });\n"
        "  }, []);"
    )


def _scope_defs_for(conn: str, qualified: str, ctx: 'RenderContext') -> list[dict]:
    """Resolve the hub-selection scopes for a data widget bound to
    `qualified` (schema.table) on connection `conn`.

    A scope exists when a record-emit FilterBar field on this page selects
    rows of a hub table H, and the catalog has exactly ONE to_one join from
    this widget's table to H (widget.fk → H.pk). The FK column is baked in
    at render time — deterministic, no runtime guessing.

    Ambiguity rule: two or more joins to the same hub (e.g. assigned_to
    AND created_by both → users) means auto-wiring would be a guess, so
    the widget stays unwired for that hub. Fail visibly, don't pick
    silently.
    """
    hubs = getattr(ctx, 'record_hubs', None) or {}
    if not hubs:
        return []
    joins = ((ctx.schema_catalog or {}).get(conn) or {}).get('joins') or []
    defs: list[dict] = []
    for hub_qualified, hub_meta in hubs.items():
        if hub_qualified == qualified:
            # A widget bound to the hub itself isn't scoped by it — the
            # selection is *of* its rows (highlight, not filter).
            continue
        matches = [
            j for j in joins
            if f"{j.get('left_schema')}.{j.get('left_table')}" == qualified
            and f"{j.get('right_schema')}.{j.get('right_table')}" == hub_qualified
            and j.get('cardinality', 'to_one') == 'to_one'
            and j.get('enabled', True)
        ]
        if len(matches) != 1:
            # 0 → no relationship, nothing to wire. >1 → ambiguous FK
            # path; leave unwired (the canvas surfaces this, the built
            # page just shows all rows).
            continue
        label = hub_qualified.split('.', 1)[-1]
        defs.append({
            'hub': hub_qualified,
            'fk': matches[0].get('left_column') or '',
            'empty': hub_meta.get('empty', 'all'),
            'label': label,
            # Blank-state copy differs by hub origin: a FilterBar hub has a
            # visible selector to point at; a detail-derived hub doesn't.
            'msg': (
                f"Select a {label} record to see rows"
                if hub_meta.get('src') == 'detail'
                else f"Filter by {label} to see rows"
            ),
        })
    return [d for d in defs if d['fk']]


def _cj_scope_block(conn: str, qualified: str, ctx: 'RenderContext') -> str:
    """Emit the hub-selection subscribe block for a data widget. After this
    block runs, `_cjScopes` holds [{fk, sel, empty, hub}] for _cjApplyScope,
    and `_cjScopeBlank` / `_cjScopeBlankLabel` drive the 'none'
    emptyBehavior blank state. Zero-scope widgets get inert constants so
    downstream code is uniform."""
    defs = _scope_defs_for(conn, qualified, ctx) if qualified else []
    if not defs:
        return "var _cjScopes = []; var _cjScopeBlank = false; var _cjScopeBlankLabel = '';"
    return f"""var _cjScopeDefs = {_js(defs)};
  var scst = React.useState({{}}); var _cjScopeSel = scst[0]; var _setCjScopeSel = scst[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    // Read current selections at mount — a selector may have been set
    // before this widget mounted (section switch, restored deep link).
    var init = {{}};
    _cjScopeDefs.forEach(function (d) {{
      var cur = window.Conjure.selection.get(d.hub, null);
      if (cur) init[d.hub] = cur;
    }});
    if (Object.keys(init).length) {{
      _setCjScopeSel(function (p) {{ return Object.assign({{}}, p, init); }});
    }}
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (slot !== 'primary') return;
      var hit = _cjScopeDefs.some(function (d) {{ return d.hub === t; }});
      if (!hit) return;
      _setCjScopeSel(function (p) {{ var n = Object.assign({{}}, p); n[t] = next; return n; }});
    }});
  }}, []);
  var _cjScopes = _cjScopeDefs.map(function (d) {{
    return {{ fk: d.fk, sel: _cjScopeSel[d.hub] || null, empty: d.empty, hub: d.hub, label: d.label, msg: d.msg }};
  }});
  var _cjScopeBlankLabel = '';
  var _cjScopeBlank = _cjScopes.some(function (sc) {{
    if (sc.empty === 'none' && !sc.sel) {{ _cjScopeBlankLabel = _cjScopeBlankLabel || sc.msg; return true; }}
    return false;
  }});"""


_SCALAR_FIELD_PROPS = {
    'kanban': ('groupBy', 'titleField'),
    'cardGrid': ('titleField', 'imageField'),
    'kpi': ('metric', 'metric2', 'sparklineField', 'sparklineDateField'),
    'chart': ('xAxis', 'yAxis', 'seriesField'),
}

_SHORTHAND_TOKEN_RE = re.compile(r'\{\{([A-Za-z0-9_]+\.[A-Za-z0-9_]+)\}\}')


def _dotted_bound_fields(comp: dict) -> list[str]:
    """One-hop dotted refs bound anywhere on a data widget — scalar field
    props, bodyFields, and shorthand {{relation.field}} tokens inside a
    table's header/row templates. The widget appends these to its data
    fetch as `?fields=*,<refs>` so the server resolves the joins; rows come
    back with flat 'label.tail' keys that row[field] reads directly."""
    kind = comp.get('kind') or ''
    refs: set[str] = set()

    def _maybe(v):
        if isinstance(v, str) and v.count('.') == 1 and not v.startswith('.') \
                and not v.endswith('.'):
            refs.add(v)

    for prop in _SCALAR_FIELD_PROPS.get(kind, ()):
        _maybe(comp.get(prop))
    for f in comp.get('bodyFields') or []:
        _maybe(f)

    if kind == 'table':
        def _scan(comps):
            for c in comps or []:
                if not isinstance(c, dict):
                    continue
                _maybe(c.get('field'))
                text = c.get('text')
                if isinstance(text, str):
                    for m in _SHORTHAND_TOKEN_RE.finditer(text):
                        refs.add(m.group(1))
                for key in ('headerStrip', 'rowTemplate', 'layout'):
                    sub = c.get(key)
                    if isinstance(sub, dict):
                        _scan(sub.get('components'))
                for tab in c.get('tabs') or []:
                    _scan((tab or {}).get('components'))
        for key in ('headerStrip', 'rowTemplate'):
            sub = comp.get(key)
            if isinstance(sub, dict):
                _scan(sub.get('components'))

    return sorted(refs)


def _fields_qs(comp: dict) -> str:
    """Query-string suffix for a widget's data fetch: empty when every bound
    field is direct; `?fields=*,<dotted refs>` when any traverses a join."""
    refs = _dotted_bound_fields(comp)
    if not refs:
        return ''
    return '?fields=' + ','.join(['*'] + refs)


def _walk_components(wf: dict):
    """Yield every component dict in the wireframe — sections (desktop tree
    AND every authored breakpoint tree), modals, tabs, table header/row
    templates, detail layouts. Union across trees: callers that need one
    tree pass a tree-scoped doc ({'layout': tree, 'modals': [...]})."""
    def walk(comps):
        for c in comps or []:
            if not isinstance(c, dict):
                continue
            yield c
            for tab in c.get('tabs') or []:
                yield from walk((tab or {}).get('components'))
            hs = c.get('headerStrip')
            if isinstance(hs, dict):
                yield from walk(hs.get('components'))
            rt = c.get('rowTemplate')
            if isinstance(rt, dict):
                yield from walk(rt.get('components'))
            lay = c.get('layout')
            if isinstance(lay, dict):
                yield from walk(lay.get('components'))
    for sec in wf.get('layout') or []:
        yield from walk((sec or {}).get('components'))
    bps = wf.get('breakpoints') or {}
    if isinstance(bps, dict):
        for vp in ('mobile', 'tablet'):
            tree = bps.get(vp)
            if isinstance(tree, dict):
                for sec in tree.get('layout') or []:
                    yield from walk((sec or {}).get('components'))
    for modal in wf.get('modals') or []:
        yield from walk((modal or {}).get('components'))


def collect_connection_ids(wf: dict) -> set[str]:
    """Every connectionId referenced by any source (or columnsSource) in
    the wireframe. The router uses this to load the join catalogs the
    scope blocks resolve against."""
    ids: set[str] = set()
    for comp in _walk_components(wf):
        for key in ('source', 'columnsSource', 'optionsSource'):
            src = comp.get(key)
            if isinstance(src, dict) and src.get('connectionId'):
                ids.add(src['connectionId'])
    return ids


def _collect_record_hubs(wf: dict) -> dict[str, dict]:
    """Find every record-emit FilterBar field on the page and map its
    bound table ('schema.table') to {'empty': emptyBehavior}. These are
    the page's hub entities: picking one writes the page-wide selection
    that scoped widgets subscribe to."""
    hubs: dict[str, dict] = {}
    for comp in _walk_components(wf):
        if comp.get('kind') != 'filterBar':
            continue
        src = comp.get('source') or {}
        if not src.get('connectionId') or not src.get('table'):
            continue
        _, schema, table = _qualified_split(src)
        qualified = f"{schema}.{table}"
        for f in comp.get('fields') or []:
            if isinstance(f, dict) and f.get('emit') == 'record' \
                    and f.get('type') == 'dropdown':
                if qualified not in hubs:
                    hubs[qualified] = {'empty': f.get('emptyBehavior', 'all')}
    return hubs


def _detail_hubs_for_section(sec: dict) -> dict[str, dict]:
    """Hub entries derived from the Detail widgets inside ONE section. A
    data widget sitting next to a Detail bound to parent table P is a
    related-records view when the catalog has a to_one join to P — it must
    narrow to the Detail's current record, never show the whole table.
    Registering P as a hub reuses the record-emit scoping path wholesale
    (same selection store the Detail itself reads, same join matching,
    same row filter). Scoped to the section so widgets elsewhere on the
    page keep FilterBar-hub behavior only. empty='none': with no parent
    record on screen there is nothing meaningful to list."""
    hubs: dict[str, dict] = {}

    def walk(comps):
        for c in comps or []:
            if not isinstance(c, dict):
                continue
            if c.get('kind') == 'detail':
                src = c.get('source') or {}
                if src.get('connectionId') and src.get('table'):
                    _, schema, table = _qualified_split(src)
                    hubs.setdefault(
                        f"{schema}.{table}", {'empty': 'none', 'src': 'detail'}
                    )
            for tab in c.get('tabs') or []:
                walk((tab or {}).get('components'))
            for key in ('headerStrip', 'rowTemplate', 'layout'):
                sub = c.get(key)
                if isinstance(sub, dict):
                    walk(sub.get('components'))

    walk(sec.get('components') or [])
    return hubs


def _cj_scope_blank_wrap(inner_expr: str) -> str:
    """Wrap a widget's inner expression with the 'pick one first' blank
    state, shown when a scoping hub has emptyBehavior='none' and no
    current selection. _cjScopeBlankLabel holds the full message — the
    scope def composes it (FilterBar vs detail hubs word it differently)."""
    blank_el = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', "
        "alignItems: 'center', justifyContent: 'center', padding: 12, "
        "color: 'var(--brand-text-secondary)' } }, "
        "_cjScopeBlankLabel)"
    )
    return f"(_cjScopeBlank ? {blank_el} : {inner_expr})"


# ── Custom Actions ──────────────────────────────────────────────────────────
#
# Custom Actions are author-defined behaviors. The user writes prose, the AI
# generates a JS body once at author time, and the body is stored on the
# wireframe. At runtime the body executes inside an async function with
# signature `(event, ctx)`, where:
#
#   ctx.caller        — { id, element, kind, row?, value? } when invoked from
#                       a component trigger; { kind: 'page', id } for page
#                       lifecycle hooks; undefined when no caller is meaningful
#   ctx.openModal(id)
#   ctx.closeModal(id)
#   ctx.navigate(path)
#   ctx.runAction(id) — invokes another Action with the same `caller`
#   ctx.refresh(table)
#   ctx.toast(msg, tone) — tone ∈ { 'info', 'success', 'error' }; default 'info'
#   ctx.fetch(url, opts) — same-origin HTTP; just `fetch` with no extra magic
#
# Errors thrown by an Action body are caught at the invocation site and
# surfaced as a console.error + a brief toast — silent failure is worse
# than ugly failure.


def _action_fn_name(action_id: str) -> str:
    """Stable JS identifier for an Action's module-scope helper. Replaces
    every non-identifier character with `_` so any wireframe-generated id
    is safe to use."""
    safe = re.sub(r'[^A-Za-z0-9_]', '_', action_id or '')
    return f"_action_{safe}"


def _normalize_actions(value) -> list[dict]:
    """Coerce a component's `action` field to a list of dicts.

    Accepts: None / [] / single dict / list[dict]. Single-dict is the legacy
    shape from before button.action became a list; pydantic also coerces at
    parse time, but the renderer must tolerate raw dicts that bypass pydantic
    (tests, direct callers)."""
    if not value:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return []


def _emit_action_helpers(actions: list, modals: list) -> str:
    """Emit module-scope JS for the custom-action runtime surface.

    Three things:
    1. `_cjActions` registry (id → fn) so `ctx.runAction(id)` can dispatch.
    2. `_cjMakeCtx(caller)` builder that returns the ctx object every Action
       body receives.
    3. One `async function _action_<id>(event, ctx) { <body> }` per Action
       in `actions`. Bodies are inserted verbatim — they're whatever the AI
       generated (or the user hand-edited).

    All three are emitted even when `actions` is empty, because page-trigger
    hooks may invoke built-in actions (e.g. openModal at page-load) that
    rely on the ctx surface. Only the function definitions are skipped."""
    # Action functions. Bodies are author/AI-generated JS; we trust them
    # the same way we trust aiPanel.code.
    fn_defs: list[str] = []
    registry_entries: list[str] = []
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        aid = a.get('id') or ''
        if not aid:
            continue
        fname = _action_fn_name(aid)
        body = a.get('body') or ''
        # Bodies are full statement sequences. Wrap as async so `await fetch`
        # etc. just works for the AI's generated code.
        #
        # Convenience binding: `caller` aliases `ctx.caller` at the top of
        # every body. AI-generated code frequently writes `caller.panel`
        # instead of `ctx.caller.panel` (the system prompt mentions both
        # forms and the shorthand reads more naturally in prose). With
        # the alias, both forms work — no spurious ReferenceErrors.
        fn_defs.append(
            f"async function {fname}(event, ctx) {{\n"
            f"  var caller = ctx && ctx.caller;\n"
            f"{body}\n}}"
        )
        registry_entries.append(f"{_js(aid)}: {fname}")

    # Modal id list for the modal helpers (so openModal/closeModal silently
    # ignore an unknown id rather than firing a bogus event).
    known_modal_ids = [m.get('id') for m in (modals or []) if isinstance(m, dict) and m.get('id')]

    registry = "var _cjActions = {" + ", ".join(registry_entries) + "};"

    ctx_builder = f"""function _cjMakeCtx(caller) {{
  var ctx = {{
    caller: caller,
    openModal: function (id) {{
      window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: id }} }}));
    }},
    closeModal: function (id) {{
      window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: id }} }}));
    }},
    navigate: function (path) {{
      if (window.Conjure && window.Conjure.router) window.Conjure.router.go(path);
    }},
    runAction: function (id) {{
      var fn = _cjActions[id];
      if (typeof fn !== 'function') {{ console.warn('Conjure: unknown action ' + id); return; }}
      try {{
        var p = fn(null, _cjMakeCtx(caller));
        if (p && typeof p.catch === 'function') {{
          p.catch(function (err) {{ console.error('Action ' + id + ' failed:', err); }});
        }}
      }} catch (err) {{ console.error('Action ' + id + ' threw:', err); }}
    }},
    refresh: function (table) {{
      if (window.Conjure && window.Conjure.bus) window.Conjure.bus.publish('refresh', {{ table: table }});
    }},
    toast: function (msg, tone) {{
      if (window.Conjure && window.Conjure.toast) {{
        window.Conjure.toast(String(msg), tone || 'info');
      }} else {{
        console.log('[toast/' + (tone || 'info') + ']', msg);
      }}
    }},
    fetch: function (url, opts) {{ return fetch(url, opts); }},
  }};
  return ctx;
}}"""

    pieces = [registry, ctx_builder]
    if fn_defs:
        pieces.append("\n\n".join(fn_defs))
    return "\n\n".join(pieces)


def _emit_action_invocation(action: dict, caller_js: str) -> str:
    """Emit one JS statement for a single action invocation.

    `caller_js` is a JS expression (string) that evaluates to the caller
    context object for this invocation point — e.g. `{kind: 'button', id: 'btn-x',
    element: e.currentTarget}` for a button onClick, or `{kind: 'page', id: 'page-X'}`
    for a page-load hook. Returns a statement WITHOUT a trailing semicolon
    (the caller joins with semicolons)."""
    atype = (action or {}).get('type', 'custom')
    if atype == 'runAction':
        aid = (action or {}).get('actionId') or ''
        fname = _action_fn_name(aid)
        return (
            f"(function () {{ try {{ "
            f"var p = {fname}(event, _cjMakeCtx({caller_js})); "
            f"if (p && typeof p.catch === 'function') p.catch(function (err) {{ console.error('Action {aid} failed:', err); }}); "
            f"}} catch (err) {{ console.error('Action {aid} threw:', err); }} }})()"
        )
    if atype == 'navigate':
        to = (action or {}).get('to') or ''
        return f"(window.Conjure && window.Conjure.router && window.Conjure.router.go({_js(to)}))"
    if atype == 'openModal':
        tid = (action or {}).get('targetId') or ''
        return f"window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(tid)} }} }}))"
    if atype == 'closeModal':
        tid = (action or {}).get('targetId') or ''
        return f"window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: {_js(tid)} }} }}))"
    if atype == 'create':
        src = (action or {}).get('source') or {}
        if src:
            conn, schema, table = _qualified_split(src)
            if conn and schema and table:
                return f"(window.Conjure && window.Conjure.router && window.Conjure.router.go({_js(table + '/new')}))"
        return "void 0"
    # 'custom' (legacy notes-only) and anything unknown → no-op statement.
    return "void 0"


def _emit_async_action_invocation(action: dict, caller_js: str) -> str:
    """Like `_emit_action_invocation` but every variant returns a Promise
    that always resolves (errors are caught and logged but the promise
    settles). Used by modal onClose dispatch which Promise.all's all
    trigger invocations and waits for them before committing the close.

    Built-in actions (navigate / openModal / etc.) are synchronous; we
    wrap them in `Promise.resolve()`. runAction calls an async function
    body, so its returned promise is forwarded (with a `.catch` so
    rejections don't break the chain)."""
    atype = (action or {}).get('type', 'custom')
    if atype == 'runAction':
        aid = (action or {}).get('actionId') or ''
        fname = _action_fn_name(aid)
        return (
            f"(function () {{ try {{ "
            f"var p = {fname}(event, _cjMakeCtx({caller_js})); "
            f"return (p && typeof p.then === 'function') "
            f"? p.catch(function (err) {{ console.error('Action {aid} failed:', err); }}) "
            f": Promise.resolve(); "
            f"}} catch (err) {{ console.error('Action {aid} threw:', err); return Promise.resolve(); }} }})()"
        )
    # Built-in actions: synchronous statement, wrapped in a resolved promise.
    stmt = _emit_action_invocation(action, caller_js)
    return f"(function () {{ try {{ {stmt}; }} catch (err) {{ console.error('Action invocation threw:', err); }} return Promise.resolve(); }})()"


def _triggers_for_event(comp_triggers, event_name: str) -> list:
    """Filter a component's `triggers` list to entries matching the given
    event name, preserving declared order. Returns a list of action dicts
    (the `action` field of each matching TriggerEntry)."""
    if not comp_triggers:
        return []
    out = []
    for entry in comp_triggers:
        if not isinstance(entry, dict):
            continue
        if entry.get('trigger') == event_name:
            a = entry.get('action')
            if isinstance(a, dict):
                out.append(a)
    return out


def _emit_event_handler(actions: list, caller_js: str, *, extra_prefix: str = '') -> str | None:
    """Build a JS event-handler function from a list of action invocations.
    Returns `function (event) { stmts... }` or None if there are no actions
    AND no extra_prefix (caller should then omit the prop entirely).

    `extra_prefix` is a sequence of JS statements that runs BEFORE the
    trigger actions — e.g. an existing field-update onChange that needs
    to keep working alongside the new trigger actions. Statements should
    NOT have trailing semicolons; this helper adds them."""
    if not actions and not extra_prefix:
        return None
    parts = []
    if extra_prefix:
        # extra_prefix may already include trailing punctuation; leave as-is
        parts.append(extra_prefix.rstrip(';'))
    parts.extend(_emit_action_invocation(a, caller_js) for a in actions)
    body = ";\n      ".join(parts)
    return f"function (event) {{\n      {body};\n    }}"


def _emit_page_button_handler_list(actions: list, comp_id: str, kind: str) -> str:
    """Build the onClick handler for a page-context button/iconButton from a
    list of action invocations. Returns a `function (event) { ... }` JS
    string. Each action's statement is appended in declared order; no
    awaiting between them (the user folds sequential awaits into a single
    Action body when they want that)."""
    items = _normalize_actions(actions)
    caller_js = (
        f"{{ kind: {_js(kind)}, id: {_js(comp_id)}, element: event && event.currentTarget }}"
    )
    if not items:
        return "function () {}"
    statements = ";\n      ".join(_emit_action_invocation(a, caller_js) for a in items)
    return f"function (event) {{\n      {statements};\n    }}"


def _emit_page_trigger_effect(slot_name: str, actions: list, page_id: str) -> str:
    """Emit a React.useEffect that fires the actions on the given lifecycle
    slot. Returns an empty string if no actions are configured.

    Caller object: { kind: 'page', id: pageId, trigger: slot_name }. No
    `element` because there's no clicked element at page lifecycle moments."""
    items = _normalize_actions(actions)
    if not items:
        return ""
    caller_js = (
        f"{{ kind: 'page', id: {_js(page_id)}, trigger: {_js(slot_name)} }}"
    )
    statements = ";\n      ".join(_emit_action_invocation(a, caller_js) for a in items)
    if slot_name == 'onUnload':
        # Fires when the App unmounts (page navigation away). useEffect's
        # cleanup return is the right hook.
        return f"""  React.useEffect(function () {{
    return function () {{
      var event = null;
      {statements};
    }};
  }}, []);"""
    if slot_name == 'onReady':
        # 'onReady' fires on the same mount as 'onLoad' for v1 — we don't
        # yet have a meaningful "all initial data loaded" signal. When we
        # do, this gates on that. For now identical to onLoad but kept
        # distinct so authors can use it expectantly.
        return f"""  React.useEffect(function () {{
    var event = null;
    {statements};
  }}, []);"""
    # onLoad and onEmbedNavigate both fire on mount; onEmbedNavigate also
    # listens for the embed-nav custom event. Default treatment: on-mount.
    if slot_name == 'onEmbedNavigate':
        return f"""  React.useEffect(function () {{
    function handler (event) {{
      {statements};
    }}
    window.addEventListener('cj-embed-navigate', handler);
    return function () {{ window.removeEventListener('cj-embed-navigate', handler); }};
  }}, []);"""
    # onLoad (default)
    return f"""  React.useEffect(function () {{
    var event = null;
    {statements};
  }}, []);"""


def _emit_page_trigger_timer(timer: dict, page_id: str) -> str:
    """Emit a useEffect that runs the timer's actions every intervalMs.
    Cleared on unmount."""
    if not isinstance(timer, dict):
        return ""
    items = _normalize_actions(timer.get('actions'))
    if not items:
        return ""
    interval_ms = int(timer.get('intervalMs') or 5000)
    caller_js = f"{{ kind: 'page', id: {_js(page_id)}, trigger: 'timer' }}"
    statements = ";\n        ".join(_emit_action_invocation(a, caller_js) for a in items)
    return f"""  React.useEffect(function () {{
    var iv = setInterval(function () {{
      var event = null;
      {statements};
    }}, {interval_ms});
    return function () {{ clearInterval(iv); }};
  }}, []);"""


def _emit_all_page_trigger_effects(page_triggers: dict, page_id: str) -> str:
    """Emit all configured page-trigger useEffects, joined."""
    if not isinstance(page_triggers, dict):
        return ""
    parts = []
    for slot in ('onLoad', 'onReady', 'onUnload', 'onEmbedNavigate'):
        s = _emit_page_trigger_effect(slot, page_triggers.get(slot) or [], page_id)
        if s:
            parts.append(s)
    timer_block = _emit_page_trigger_timer(page_triggers.get('timer'), page_id)
    if timer_block:
        parts.append(timer_block)
    return "\n".join(parts)


# ── Section ─────────────────────────────────────────────────────────────────


def _emit_section(sec: dict, ctx: RenderContext) -> str:
    """Emit a section: an outer grid div containing each child component
    placed by gridLayout. Fixed sections share the viewport vertically;
    scrollable sections size to content."""
    sid = sec.get('id') or ''
    scrollable = bool(sec.get('scrollable'))
    children = ', '.join(_emit_component(c, ctx) for c in sec.get('components') or [])

    if scrollable:
        grid_style = (
            "flex: '0 0 auto', "
            "display: 'grid', "
            f"gridTemplateColumns: 'repeat({ctx.tree_cols}, 1fr)', "
            f"gridAutoRows: 'minmax({grid_spec.SCROLL_MIN_ROW_PX}px, auto)', "
            f"gap: '{grid_spec.SECTION_GAP_PX}px', "
            "minHeight: 0, "
            "padding: '12px'"
        )
    else:
        grid_style = (
            "flex: 1, "
            "display: 'grid', "
            f"gridTemplateColumns: 'repeat({ctx.tree_cols}, 1fr)', "
            f"gridTemplateRows: 'repeat({grid_spec.PAGE_ROWS}, 1fr)', "
            f"gap: '{grid_spec.SECTION_GAP_PX}px', "
            "minHeight: 0, "
            "padding: '12px'"
        )

    return (
        "React.createElement('div', { "
        f"id: 'cj-sec-{sid}', "
        f"'data-cj-section': {_js(sid)}, "
        f"style: {{ {grid_style} }} "
        f"}}, {children})"
    )


# ── Component dispatcher ────────────────────────────────────────────────────


def _emit_component(comp: dict, ctx: RenderContext) -> str:
    """Route to the per-kind emitter. Always returns a single
    React.createElement expression — never a fragment, never multiple."""
    kind = comp.get('kind')
    fn = _DISPATCH.get(kind)
    if fn is None:
        raise CoverageError([kind or '(unknown)'])
    return fn(comp, ctx)


# ── text ────────────────────────────────────────────────────────────────────


def _emit_text(comp: dict, ctx: RenderContext) -> str:
    """Single-line styled text. level 1-5 → h1-h5; 'normal' → span styled by
    fontSize. Resolves mail-merge tokens via window.Conjure.useRenderedTokens
    so {{schema.table.field}} updates with selection."""
    text = comp.get('text') or ''
    level = comp.get('level', 2)
    align = comp.get('align', 'center')
    font_family = comp.get('fontFamily', 'heading')
    # Defaults route through --cj-* so a style preset can restyle text by
    # scope (header strip, zebra rows, cards); author-explicit values stay
    # plain and always win. Mirrors renderText in wireframe_render.js.
    font_var = (
        "'var(--cj-font-heading, var(--brand-font-heading))'" if font_family == 'heading'
        else "'var(--cj-font-body, var(--brand-font-body))'"
    )

    italic = 'italic' if comp.get('italic') else 'normal'
    decoration = 'underline' if comp.get('underline') else 'none'
    text_color = (
        _js(comp['textColor']) if comp.get('textColor')
        else "'var(--cj-text-color, var(--brand-text))'"
    )

    if level == 'normal':
        tag = 'span'
        font_size_decl = (
            f"fontSize: '{int(comp['fontSize'])}px', "
            if comp.get('fontSize') else ''
        )
        default_weight = 'normal'
    else:
        tag = f'h{int(level)}'
        font_size_decl = ''
        default_weight = 'bold'

    weight = comp.get('weight') or default_weight
    justify = {'left': 'flex-start', 'center': 'center', 'right': 'flex-end'}.get(align, 'center')

    # Outer flex container handles vertical centering + horizontal alignment.
    # Inner span owns truncation: white-space nowrap + overflow hidden +
    # ellipsis so a too-long string clips with "…" at the cell boundary
    # instead of wrapping or escaping into adjacent cells.
    outer_style = (
        f"margin: 0, display: 'flex', alignItems: 'center', "
        f"justifyContent: '{justify}', height: '100%', width: '100%', "
        "minWidth: 0, overflow: 'hidden'"
    )
    inner_style = (
        f"fontFamily: {font_var}, "
        f"textAlign: {_js(align)}, "
        f"fontWeight: {_js(weight)}, "
        f"fontStyle: {_js(italic)}, "
        f"textDecoration: {_js(decoration)}, "
        f"color: {text_color}, "
        "display: 'block', minWidth: 0, maxWidth: '100%', "
        "whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', "
        f"{font_size_decl}"
    )

    def _inner(text_expr: str) -> str:
        return (
            f"React.createElement({_js(tag)}, "
            f"{{ style: {{ {outer_style} }} }}, "
            f"React.createElement('span', {{ "
            f"style: {{ {inner_style} }}, "
            f"title: typeof ({text_expr}) === 'string' ? ({text_expr}) : undefined "
            f"}}, {text_expr})"
            ")"
        )

    # Mail-merge tokens resolve against the selection store. Token text
    # becomes its OWN helper component with unconditional hooks — an inline
    # useRenderedTokens call would execute in the enclosing scope's render
    # (App, tabs helper, modal), making that scope's hook count vary with
    # the element tree (modal open, tab switch) → React #310. Mirrors
    # TokenText in wireframe_render.js.
    has_token = '{{' in text and '}}' in text
    if has_token:
        body = f"""  var text = {_js(text)};
  var st = React.useState(function () {{
    return (window.Conjure && window.Conjure.renderTokens)
      ? window.Conjure.renderTokens(text) : text;
  }});
  var resolved = st[0]; var setResolved = st[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection
        || !window.Conjure.renderTokens) return undefined;
    var recompute = function () {{
      var next = window.Conjure.renderTokens(text);
      setResolved(function (prev) {{ return prev === next ? prev : next; }});
    }};
    recompute();
    return window.Conjure.selection.subscribe(recompute);
  }}, []);
  return {_wrap_cell(comp, _inner('resolved'))};"""
        name = ctx.register_helper(comp['id'], 'text', body)
        return f"React.createElement({name}, null)"

    return _wrap_cell(comp, _inner(_js(text)))


# ── blockText ───────────────────────────────────────────────────────────────


def _emit_blocktext(comp: dict, ctx: RenderContext) -> str:
    """Multi-paragraph rich-text. Three modes:
      - Authored: comp.text holds HTML, rendered directly.
      - SQL bound: source.kind='table' + field set. Fetch one row, render row[field].
      - MCP resource bound: source.kind='mcp_resource' + uri. POST to the
        invoke endpoint, render the content. Permission denial returns 403
        which surfaces as a clear error in the block.
    """
    src = comp.get('source')
    src_kind = (src or {}).get('kind') or 'table'
    field = comp.get('field') or ''

    if src and src_kind == 'mcp_resource' and src.get('uri'):
        conn_id = src['connectionId']
        uri = src['uri']
        # Three render paths driven by comp.renderAs (seeded from the
        # resource's mime_type at bind time, overrideable by the author):
        #   plain    — preformatted text, no HTML injection
        #   markdown — marked.parse → HTML → dangerouslySetInnerHTML
        #   html     — content is already HTML → dangerouslySetInnerHTML
        # Same trust model as SQL-bound BlockText for the html/markdown paths.
        render_as = comp.get('renderAs') or 'plain'
        loading_el = "React.createElement('div', { style: { padding: 8, color: 'var(--brand-text-secondary)' } }, 'Loading…')"
        error_el = "React.createElement('div', { style: { padding: 8, color: '#b00' } }, s.error)"
        if render_as == 'markdown':
            content_el = (
                "React.createElement('div', { "
                "className: 'mcp-md', "
                "style: { padding: 12, height: '100%', overflow: 'auto' }, "
                "dangerouslySetInnerHTML: { __html: "
                "  (window.marked ? window.marked.parse(s.content || '') "
                "                 : '<pre>' + (s.content || '') + '</pre>') } "
                "})"
            )
        elif render_as == 'html':
            content_el = (
                "React.createElement('div', { "
                "className: 'mcp-html', "
                "style: { padding: 12, height: '100%', overflow: 'auto' }, "
                "dangerouslySetInnerHTML: { __html: (s.content || '') } "
                "})"
            )
        else:  # plain
            content_el = (
                "React.createElement('div', { "
                "style: { padding: 12, whiteSpace: 'pre-wrap', "
                "fontFamily: 'var(--brand-font-body)', "
                "height: '100%', overflow: 'auto' } "
                "}, s.content)"
            )
        inner_expr = f"(s.loading ? {loading_el} : s.error ? {error_el} : {content_el})"

        body = f"""  var state = React.useState({{ content: '', loading: true, error: null }});
  var s = state[0]; var setS = state[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/mcp/' + {_js(conn_id)} + '/invoke', {{
      method: 'POST', credentials: 'include',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ kind: 'resource', uri: {_js(uri)} }})
    }})
      .then(function (r) {{
        if (r.status === 403) return r.json().then(function (j) {{ throw new Error('Permission denied: ' + (j.detail || '')); }});
        if (!r.ok) return r.text().then(function (t) {{ throw new Error('HTTP ' + r.status + ': ' + t); }});
        return r.json();
      }})
      .then(function (data) {{
        if (cancelled) return;
        setS({{ content: (data && data.content) || '', loading: false, error: null }});
      }})
      .catch(function (e) {{ if (!cancelled) setS({{ content: '', loading: false, error: String(e.message || e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);
  return {_wrap_cell(comp, inner_expr)};"""

        name = ctx.register_helper(comp['id'], 'blockText', body)
        return f"React.createElement({name}, null)"

    if src and field:
        # Bound mode — fetch one row, render row[field] as HTML.
        conn, schema, table = _qualified_split(src)
        loading_el = "React.createElement('div', { style: { padding: 8, color: 'var(--brand-text-secondary)' } }, 'Loading…')"
        error_el = "React.createElement('div', { style: { padding: 8, color: '#b00' } }, s.error)"
        content_el = "React.createElement('div', { dangerouslySetInnerHTML: { __html: s.html }, style: { padding: 12 } })"
        inner_expr = f"(s.loading ? {loading_el} : s.error ? {error_el} : {content_el})"

        body = f"""  var state = React.useState({{ html: '', loading: true, error: null }});
  var s = state[0]; var setS = state[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '?limit=1')
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{
        if (cancelled) return;
        var row = (rows && rows[0]) || {{}};
        setS({{ html: row[{_js(field)}] || '', loading: false, error: null }});
      }})
      .catch(function (e) {{ if (!cancelled) setS({{ html: '', loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);
  return {_wrap_cell(comp, inner_expr)};"""

        name = ctx.register_helper(comp['id'], 'blockText', body)
        return f"React.createElement({name}, null)"

    # Authored mode — comp.text is HTML (or legacy TipTap JSON; treat the
    # whole thing as HTML — the canvas converts on load, so persisted state
    # should already be HTML for any recently-edited block).
    html = comp.get('text') or ''
    inner = (
        "React.createElement('div', { "
        f"dangerouslySetInnerHTML: {{ __html: {_js(html)} }}, "
        "style: { padding: 12, height: '100%', overflow: 'auto' } "
        "})"
    )
    return _wrap_cell(comp, inner)


# ── image ───────────────────────────────────────────────────────────────────


def _emit_image(comp: dict, ctx: RenderContext) -> str:
    """Image widget. Decorative mode (src set) renders <img>. Input mode
    (source+field) renders the row's URL and opens openMediaPicker on click.
    Empty src renders a labeled placeholder."""
    src = comp.get('source')
    field = comp.get('field') or ''
    alt = comp.get('alt') or ''

    if src and field:
        # INPUT mode — bound to a row's URL field.
        conn, schema, table = _qualified_split(src)
        rid = _row_id_expr('row', ctx.key_cols(conn, f"{schema}.{table}" if schema else table))
        image_el = (
            f"React.createElement('img', {{ src: s.url, alt: {_js(alt)}, onClick: onClick, "
            "style: { width: '100%', height: '100%', objectFit: 'contain', cursor: 'pointer' } })"
        )
        placeholder_el = (
            "React.createElement('div', { onClick: onClick, style: { border: '1px dashed var(--brand-text-secondary)', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: 'var(--brand-text-secondary)' } }, 'Click to upload')"
        )
        inner_expr = f"(s.url ? {image_el} : {placeholder_el})"

        body = f"""  var state = React.useState({{ url: '', loading: true, rowId: null }});
  var s = state[0]; var setS = state[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '?limit=1')
      .then(function (r) {{ return r.ok ? r.json() : []; }})
      .then(function (rows) {{
        if (cancelled) return;
        var row = (rows && rows[0]) || {{}};
        setS({{ url: row[{_js(field)}] || '', loading: false, rowId: {rid} }});
      }});
    return function () {{ cancelled = true; }};
  }}, []);
  var onClick = function () {{
    if (!window.Conjure || !window.Conjure.openMediaPicker) return;
    window.Conjure.openMediaPicker({{}}).then(function (url) {{
      if (!url || !s.rowId) return;
      fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '/' + encodeURIComponent(s.rowId), {{
        method: 'PATCH',
        headers: {{ 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }},
        body: JSON.stringify({{ [{_js(field)}]: url }})
      }});
      setS({{ url: url, loading: false, rowId: s.rowId }});
    }});
  }};
  return {_wrap_cell(comp, inner_expr)};"""

        name = ctx.register_helper(comp['id'], 'image', body)
        return f"React.createElement({name}, null)"

    src_url = comp.get('src') or ''
    if src_url:
        inner = (
            "React.createElement('img', { "
            f"src: {_js(src_url)}, alt: {_js(alt)}, "
            "style: { width: '100%', height: '100%', objectFit: 'contain' } "
            "})"
        )
    else:
        inner = (
            "React.createElement('div', { style: { "
            "height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', "
            "border: '1px dashed var(--brand-text-secondary)', color: 'var(--brand-text-secondary)' "
            "} }, 'Image')"
        )
    return _wrap_cell(comp, inner)


# ── divider / verticalLine ──────────────────────────────────────────────────


def _emit_divider(comp: dict, ctx: RenderContext) -> str:
    thickness = int(comp.get('thickness') or 1)
    color = (
        _js(comp['lineColor']) if comp.get('lineColor') else "'var(--brand-text-secondary)'"
    )
    inner = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', alignItems: 'center' } }, "
        "React.createElement('div', { style: { flex: 1, borderTop: '" + str(thickness) + "px solid ' + " + color + " } })"
        ")"
    )
    return _wrap_cell(comp, inner)


def _emit_vertical_line(comp: dict, ctx: RenderContext) -> str:
    thickness = int(comp.get('thickness') or 1)
    color = (
        _js(comp['lineColor']) if comp.get('lineColor') else "'var(--brand-text-secondary)'"
    )
    inner = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', justifyContent: 'center' } }, "
        "React.createElement('div', { style: { height: '100%', borderLeft: '" + str(thickness) + "px solid ' + " + color + " } })"
        ")"
    )
    return _wrap_cell(comp, inner)


# ── button / iconButton ─────────────────────────────────────────────────────


def _button_click_and_hover_actions(comp: dict) -> tuple[list, list]:
    """Resolve a button's onClick and onHover action lists from EITHER the
    new `triggers` field (preferred) OR the legacy `action` field
    (backward-compat — treated as a list of onClick actions).

    Returns (click_actions, hover_actions). Either may be empty."""
    triggers = comp.get('triggers') or []
    if triggers:
        return (
            _triggers_for_event(triggers, 'onClick'),
            _triggers_for_event(triggers, 'onHover'),
        )
    # Legacy fallback: `action` is a list of ButtonAction; treat each as onClick.
    legacy = _normalize_actions(comp.get('action'))
    return (legacy, [])


def _emit_button(comp: dict, ctx: RenderContext) -> str:
    """Render a button with its onClick and (optional) onHover wired up.
    Page-context actions (navigate, create, openModal, closeModal,
    runAction) are handled here; row- and detail-context actions are
    emitted inside the table/detail emitters where the row/record
    variable is in scope."""
    label = comp.get('label') or 'Button'
    # Defaults route through --cj-btn-* (style-preset hooks); explicit
    # background/textColor stay plain and win. Mirrors buttonInnerEl in
    # wireframe_render.js.
    bg = (
        _js(comp['background']) if comp.get('background')
        else "'var(--cj-btn-bg, var(--brand-primary))'"
    )
    _outlined = (comp.get('background') == 'transparent')
    if comp.get('textColor'):
        color = _js(comp['textColor'])
    elif _outlined:
        color = "'var(--brand-primary)'"
    else:
        color = "'var(--cj-btn-text, #fff)'"
    cid = comp.get('id') or ''
    click_actions, hover_actions = _button_click_and_hover_actions(comp)
    click_handler = _emit_page_button_handler_list(click_actions, cid, 'button')

    # onHover wired to onMouseEnter (fires once when cursor enters), not
    # onMouseOver (which fires repeatedly on inner child elements). The
    # author can write the Action to do whatever they want on mouseleave
    # (set up via DOM listener inside the body); v1 only emits the enter
    # event to keep the surface predictable. `caller.cell` is the grid
    # wrapper div — animate it for shadow/glow effects that would otherwise
    # be clipped by the wrapper's overflow:hidden.
    caller_js = (
        f"{{ kind: 'button', id: {_js(cid)}, "
        f"element: event && event.currentTarget, "
        f"cell: document.getElementById('cj-cmp-{cid}') }}"
    )
    hover_handler = _emit_event_handler(hover_actions, caller_js) if hover_actions else None

    # Match the canvas's MockButton structure exactly: an outer flex
    # wrapper with alignItems:stretch so the button fills the grid cell
    # vertically, and the button itself is a flex:1 centered control.
    # Without this the live <button> shrank to its label's intrinsic
    # height and read totally different from the canvas preview.
    border = (
        "'1.5px solid var(--brand-primary)'" if _outlined
        else "'var(--cj-btn-border, 1.5px solid transparent)'"
    )
    props = f"className: 'cj-btn', onClick: {click_handler}"
    if hover_handler:
        props += f", onMouseEnter: {hover_handler}"
    props += (
        ", style: { flex: 1, minWidth: 0, minHeight: 0, "
        "padding: '6px 16px', "
        f"border: {border}, "
        f"background: {bg}, color: {color}, "
        "borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))', "
        "display: 'flex', alignItems: 'center', justifyContent: 'center', "
        "cursor: 'pointer', fontSize: 12, fontWeight: 600, "
        "fontFamily: 'inherit', overflow: 'hidden' }"
    )

    inner = (
        "React.createElement('div', { style: { "
        "height: '100%', width: '100%', display: 'flex', alignItems: 'stretch' "
        "} }, React.createElement('button', { "
        + props +
        f" }}, {_js(label)}))"
    )
    return _wrap_cell(comp, inner, suppress_bg=True)


def _emit_page_button_handler(action: dict) -> str:
    """JS arrow function for a page-context button action."""
    atype = (action or {}).get('type', 'custom')
    if atype == 'navigate':
        to = (action or {}).get('to') or ''
        return (
            "function () { if (window.Conjure && window.Conjure.router) "
            f"window.Conjure.router.go({_js(to)}); }}"
        )
    if atype == 'openModal':
        tid = (action or {}).get('targetId') or ''
        return (
            "function () { "
            f"window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(tid)} }} }})); "
            "}"
        )
    if atype == 'create':
        # Open the canonical create route for source.table.
        src = (action or {}).get('source') or {}
        conn, schema, table = _qualified_split(src) if src else ('', '', '')
        if conn and schema and table:
            return (
                "function () { if (window.Conjure && window.Conjure.router) "
                f"window.Conjure.router.go({_js(table + '/new')}); }}"
            )
        return "function () {}"
    # 'custom' — actions of type=custom carry only a description; no
    # autogenerated behavior. Render an inert button (the wireframe primer
    # explicitly forbids inventing behavior). Future: a separate AI call
    # could compile action.description into a handler; for now we no-op.
    return "function () {}"


def _emit_icon_button(comp: dict, ctx: RenderContext) -> str:
    """Icon-only button. Mirrors _emit_button's onClick/onHover wiring —
    triggers list preferred, legacy `action` list used as fallback."""
    icon = comp.get('icon') or 'star'
    color = (
        _js(comp['iconColor']) if comp.get('iconColor') else "'var(--brand-text)'"
    )
    cid = comp.get('id') or ''
    click_actions, hover_actions = _button_click_and_hover_actions(comp)
    click_handler = _emit_page_button_handler_list(click_actions, cid, 'iconButton')

    caller_js = (
        f"{{ kind: 'iconButton', id: {_js(cid)}, "
        f"element: event && event.currentTarget, "
        f"cell: document.getElementById('cj-cmp-{cid}') }}"
    )
    hover_handler = _emit_event_handler(hover_actions, caller_js) if hover_actions else None

    props = f"onClick: {click_handler}"
    if hover_handler:
        props += f", onMouseEnter: {hover_handler}"
    props += (
        ", style: { padding: 6, borderRadius: 'var(--brand-radius, 6px)', "
        f"background: 'transparent', color: {color}, "
        "border: 'none', cursor: 'pointer', display: 'inline-flex', "
        "alignItems: 'center', justifyContent: 'center' }"
    )
    inner = (
        "React.createElement('button', { "
        + props +
        " }, "
        + _emit_icon_svg(icon, size=18)
        + ")"
    )
    return _wrap_cell(comp, inner, suppress_bg=True)


# Icon SVG path data. MUST be kept in sync with the ICONS map in
# src/static/index.html (around the line `const ICONS = {`). The
# wireframe.py ICON_NAMES Literal is the schema-side allowlist; this
# dict is the renderer-side path resolver. If a new name is added to
# index.html and ICON_NAMES, add the path here too.
_ICON_PATHS: dict[str, str] = {
    'search':         'M21 21l-4.3-4.3 M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16z',
    'edit':           'M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7 M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z',
    'trash':          'M3 6h18 M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2 M10 11v6 M14 11v6',
    'eye':            'M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7z M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
    'copy':           'M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2 M9 2h6a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1z',
    'star':           'M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z',
    'heart':          'M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z',
    'share':          'M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8 M16 6l-4-4-4 4 M12 2v13',
    'download':       'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4 M7 10l5 5 5-5 M12 15V3',
    'upload':         'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4 M17 8l-5-5-5 5 M12 3v12',
    'plus':           'M12 5v14 M5 12h14',
    'minus':          'M5 12h14',
    'check':          'M20 6L9 17l-5-5',
    'x':              'M18 6L6 18 M6 6l12 12',
    'more':           'M5 12h.01 M12 12h.01 M19 12h.01',
    'chevron-right':  'M9 18l6-6-6-6',
    'chevron-left':   'M15 18l-6-6 6-6',
    'chevron-down':   'M6 9l6 6 6-6',
    'chevron-up':     'M18 15l-6-6-6 6',
    'settings':       'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z',
    'monitor':        'M3 4h18a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z M8 21h8 M12 17v4',
    'tablet':         'M5 2h14a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M12 18h.01',
    'smartphone':     'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M12 18h.01',
    'sparkles':       'M12 3l1.5 4.5L18 9l-4.5 1.5L12 15l-1.5-4.5L6 9l4.5-1.5L12 3z M19 14l.75 2.25L22 17l-2.25.75L19 20l-.75-2.25L16 17l2.25-.75L19 14z M5 14l.75 2.25L8 17l-2.25.75L5 20l-.75-2.25L2 17l2.25-.75L5 14z',
    'info':           'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M12 16v-4 M12 8h.01',
    'bell':           'M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9 M13.73 21a2 2 0 0 1-3.46 0',
    'bookmark':       'M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z',
    'filter':         'M22 3H2l8 9.46V19l4 2v-8.54L22 3z',
    'image':          'M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5z M8.5 11a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z M21 15l-5-5L5 21',
    'help':           'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3 M12 17h.01',
}


def _emit_icon_svg(name: str, *, size: int = 18, stroke_width: int = 2) -> str:
    """Emit a React.createElement chain that renders one Lucide-style
    icon as an inline SVG (matching the canvas's `Icon` component). Splits
    the path string on `M` markers so each subpath becomes its own
    <path> element, exactly like the canvas does."""
    raw = _ICON_PATHS.get(name)
    if not raw:
        # Unknown icon — fall back to a tiny placeholder square so the
        # caller still sees SOMETHING is there and the data-cj-icon
        # attribute carries the name for debugging.
        return (
            f"React.createElement('span', {{ 'data-cj-icon': {_js(name)}, "
            f"style: {{ display: 'inline-block', width: {size}, height: {size}, "
            "border: '1px dashed currentColor' } })"
        )
    # Split on 'M' delimiter, reattach 'M' to each segment (same logic as
    # the canvas Icon component).
    segments = [s for s in raw.split('M') if s.strip()]
    paths_js = ', '.join(
        f"React.createElement('path', {{ key: {i}, d: {_js('M' + s.strip())} }})"
        for i, s in enumerate(segments)
    )
    return (
        f"React.createElement('svg', {{ "
        f"'data-cj-icon': {_js(name)}, "
        f"width: {size}, height: {size}, viewBox: '0 0 24 24', "
        f"fill: 'none', stroke: 'currentColor', strokeWidth: {stroke_width}, "
        f"strokeLinecap: 'round', strokeLinejoin: 'round', "
        f"style: {{ display: 'block', flexShrink: 0 }} "
        f"}}, {paths_js})"
    )


# ── input / checkbox ────────────────────────────────────────────────────────


def _emit_input(comp: dict, ctx: RenderContext) -> str:
    """Generic input. At page level (no row context) the input is unbound or
    refers to its own source; we render an editable control without auto-
    fetching. Inside a Table.rowTemplate or Detail, the table/detail
    emitter wraps the cell rendering with the row record in scope and uses
    a row-context branch (see _emit_table_cell_input).

    Triggers: onChange fires on every value change (every keystroke for
    plain inputs, every selection for dropdowns); onBlur fires when focus
    leaves; onEnterKey fires when Enter is pressed while focused. caller
    carries the current value at the moment of the event (or null for
    onBlur, since the focus event itself doesn't change the value)."""
    mode = comp.get('mode', 'plain')
    placeholder = comp.get('placeholder') or ''
    read_only = bool(comp.get('readOnly'))
    cid = comp.get('id') or ''

    triggers = comp.get('triggers') or []
    change_actions = _triggers_for_event(triggers, 'onChange')
    blur_actions = _triggers_for_event(triggers, 'onBlur')
    focus_actions = _triggers_for_event(triggers, 'onFocus')
    hover_actions = _triggers_for_event(triggers, 'onHover')
    enter_actions = _triggers_for_event(triggers, 'onEnterKey')

    # Unified caller for input events. All input events pass through the
    # element's current value so the author can read it without DOM lookup
    # (handy on focus/hover/blur, not just change). `cell` is the grid
    # wrapper div around the input — animate it for box-shadow / outline /
    # glow effects that would otherwise be clipped by the wrapper's
    # overflow:hidden when applied to the input itself.
    caller_js = (
        "{ kind: 'input', id: " + _js(cid)
        + ", element: event && event.currentTarget"
        + ", cell: document.getElementById('cj-cmp-" + cid + "')"
        + ", value: event && event.target ? event.target.value : null }"
    )

    change_handler = _emit_event_handler(change_actions, caller_js)
    blur_handler = _emit_event_handler(blur_actions, caller_js)
    focus_handler = _emit_event_handler(focus_actions, caller_js)
    hover_handler = _emit_event_handler(hover_actions, caller_js)
    # onEnterKey: filter onKeyDown to Enter only, then dispatch the trigger.
    enter_handler = None
    if enter_actions:
        enter_stmts = ";\n      ".join(_emit_action_invocation(a, caller_js) for a in enter_actions)
        enter_handler = (
            "function (event) {\n"
            "      if (!event || event.key !== 'Enter') return;\n"
            f"      {enter_stmts};\n"
            "    }"
        )

    extras = []
    if change_handler: extras.append(f"onChange: {change_handler}")
    if focus_handler:  extras.append(f"onFocus: {focus_handler}")
    if blur_handler:   extras.append(f"onBlur: {blur_handler}")
    if hover_handler:  extras.append(f"onMouseEnter: {hover_handler}")
    if enter_handler:  extras.append(f"onKeyDown: {enter_handler}")
    extras_js = ((", " + ", ".join(extras)) if extras else "")

    # cj-input + --cj-input-* are the style-preset hooks for form controls.
    _input_style = (
        "width: '100%', height: '100%', padding: '6px 8px', "
        "border: 'var(--cj-input-border, 1px solid var(--brand-border))', "
        "borderRadius: 'var(--cj-input-radius, var(--brand-radius, 6px))', "
        "background: 'var(--cj-input-bg, var(--brand-surface))', "
        "color: 'var(--cj-input-text, var(--brand-text))'"
    )
    if mode == 'plain':
        inner = (
            "React.createElement('input', { "
            "className: 'cj-input', "
            f"type: 'text', placeholder: {_js(placeholder)}, "
            f"style: {{ {_input_style} }}, "
            f"readOnly: {_js(read_only)}"
            + extras_js +
            " })"
        )
    else:
        # dropdown — placeholder until full options-source plumbing lands.
        static_opts = comp.get('optionsStatic') or []
        options_js = (
            ', '.join(f"React.createElement('option', {{ value: {_js(o)} }}, {_js(o)})" for o in static_opts)
            if static_opts else ''
        )
        inner = (
            "React.createElement('select', { "
            "className: 'cj-input', "
            f"style: {{ {_input_style} }}"
            + extras_js +
            " }, "
            f"React.createElement('option', {{ value: '' }}, {_js(placeholder or 'Select…')})"
            + (', ' + options_js if options_js else '')
            + ")"
        )
    return _wrap_cell(comp, inner)


def _emit_checkbox(comp: dict, ctx: RenderContext) -> str:
    label = comp.get('label') or ''
    cid = comp.get('id') or ''
    # onChange trigger wiring. Caller carries the new checked state as
    # caller.value so an Action can react to it without re-reading the DOM.
    triggers = comp.get('triggers') or []
    change_actions = _triggers_for_event(triggers, 'onChange')
    caller_js = (
        "{ kind: 'checkbox', id: " + _js(cid)
        + ", element: event && event.currentTarget"
        + ", cell: document.getElementById('cj-cmp-" + cid + "')"
        + ", value: event && event.target ? event.target.checked : null }"
    )
    change_handler = _emit_event_handler(change_actions, caller_js)
    input_props = "type: 'checkbox'"
    if change_handler:
        input_props += f", onChange: {change_handler}"
    inner = (
        "React.createElement('label', { style: { display: 'inline-flex', alignItems: 'center', gap: 6, height: '100%' } }, "
        f"React.createElement('input', {{ {input_props} }}), "
        f"React.createElement('span', null, {_js(label)})"
        ")"
    )
    return _wrap_cell(comp, inner)


# ── table ───────────────────────────────────────────────────────────────────


def _emit_table(comp: dict, ctx: RenderContext) -> str:
    """Data table — the canonical row-template shape: fetch source, render
    headerStrip ONCE as <thead>, rowTemplate ONCE PER RECORD as <tbody> rows.

    Each header/row cell is one of the per-kind emitters above (text, input,
    button, etc.), with cell.source matching the parent table's source
    handled as row-context binding: text uses tokens; input writes row[field].

    MCP-tool sources take a different path entirely: the row template is
    bypassed and columns are inferred from the first row's keys. Per-column
    customization waits for the v2 virtual-tables refactor."""
    src = comp.get('source') or {}
    src_kind = src.get('kind') or 'table'

    # ── MCP tool source: auto-render table from POST /data/mcp/{id}/invoke ──
    if src_kind == 'mcp_tool' and src.get('tool') and src.get('connectionId'):
        return _emit_table_mcp_auto(comp, ctx)

    if not src.get('connectionId') or not src.get('table'):
        # Unbound — render a placeholder.
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound table')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)
    qualified = f"{schema}.{table}" if schema else table
    rid = _row_id_expr('row', ctx.key_cols(conn, qualified))
    title = comp.get('title')

    row_template = comp.get('rowTemplate') or {}
    header_strip = comp.get('headerStrip') or {}
    cols = int(row_template.get('cols') or 12)
    rt_rows = int(row_template.get('rows') or 1)
    row_height = int(row_template.get('rowHeightPx') or grid_spec.TABLE_ROW_HEIGHT_PX)

    header_cells_js = ', '.join(
        _emit_table_header_cell(c, qualified) for c in header_strip.get('components') or []
    )
    row_cells_js = ', '.join(
        _emit_table_row_cell(c, qualified, conn, ctx) for c in row_template.get('components') or []
    )

    row_action = comp.get('rowAction') or 'detail'
    row_action_target = comp.get('rowActionTarget') or ''

    # Table-level onRowClick triggers fire after the legacy rowAction runs.
    row_click_triggers = _triggers_for_event(comp.get('triggers'), 'onRowClick')
    on_row_click = _emit_row_click_handler(
        qualified, row_action, row_action_target, schema, table,
        table_id=comp.get('id') or '',
        row_click_triggers=row_click_triggers,
        rid=rid,
    )

    title_js = (
        f"React.createElement('h3', {{ className: 'cj-widget-title', style: {{ margin: '0 0 8px 0', fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))' }} }}, {_js(title)})"
        if title else "null"
    )

    # The wrapper createElement MUST be the outermost expression so the
    # validator (which walks AST in source order) puts the data-cj-id on
    # its stack before descending into the <table> primitives. Using
    # `var inner = createElement('table', ...); return wrapper(inner);`
    # would visit <table> first with an empty stack and flag it.
    #
    # cj-thead / cj-row / cj-selected class names + the --cj-* border vars
    # are the style-preset hooks (style_presets.js). Mirrors TableSql in
    # wireframe_render.js.
    # Frozen header: the header lives OUTSIDE the scroll container in its
    # own table (not position: sticky) so the scrollbar track starts
    # below it instead of running up the header's right edge. Column
    # alignment holds because header and body rows share the same
    # repeat(cols, 1fr) grid + 12px scrollbar gutter. The tr carries a
    # fill (--cj-thead-bg → preset, else the widget's own background).
    # Mirrors TableSql in wireframe_render.js.
    inner_branch = (
        f"React.createElement('div', {{ style: {{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }} }},\n"
        f"          {title_js},\n"
        "          React.createElement('table', { style: { width: '100%', borderCollapse: 'separate', borderSpacing: 0 } },\n"
        "            React.createElement('thead', null,\n"
        # paddingRight 12 reserves the macOS overlay-scrollbar zone (those
        # bars float over content and can't be forced to take layout
        # space); it sits INSIDE the row so the background still paints
        # edge-to-edge while cells clear the bar. Mirrors TableSql in
        # wireframe_render.js.
        f"              React.createElement('tr', {{ className: 'cj-thead', style: {{ display: 'grid', gridTemplateColumns: 'repeat({cols}, 1fr)', background: 'var(--cj-thead-bg, ' + {_bg_expr(comp)} + ')', borderBottom: 'var(--cj-thead-border, 1px solid var(--brand-border))', paddingRight: 12 }} }},\n"
        f"                {header_cells_js}\n"
        "              )\n"
        "            )\n"
        "          ),\n"
        # cj-scroll = slim styled scrollbar (shell CSS) that takes layout
        # space instead of floating over the rightmost cells; a 1fr grid
        # never legitimately scrolls sideways, so X is hidden.
        "          React.createElement('div', { className: 'cj-scroll', style: { flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden' } },\n"
        "            React.createElement('table', { style: { width: '100%', borderCollapse: 'separate', borderSpacing: 0 } },\n"
        "              React.createElement('tbody', null,\n"
        "                visibleRows.map(function (row) {\n"
        f"                  return React.createElement('tr', {{ key: {rid}, className: 'cj-row' + (selectedRowId === {rid} ? ' cj-selected' : ''), onClick: function (event) {{ setSelectedRowId({rid}); var __h = {on_row_click}; if (__h) __h(event); }}, style: {{ display: 'grid', gridTemplateColumns: 'repeat({cols}, 1fr)', gridTemplateRows: 'repeat({rt_rows}, 1fr)', height: '{row_height * rt_rows}px', borderBottom: 'var(--cj-row-border, 1px solid var(--brand-border))', cursor: {_js('pointer' if row_action != 'none' else 'default')}, paddingRight: 12, boxSizing: 'border-box' }} }},\n"
        f"                    {row_cells_js}\n"
        "                  );\n"
        "                })\n"
        "              )\n"
        "            )\n"
        "          )\n"
        "        )"
    )

    inner_expr = (
        "s.loading\n"
        "    ? React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Loading…')\n"
        "    : s.error\n"
        "    ? React.createElement('div', { style: { padding: 12, color: '#b00' } }, 'Failed to load: ' + s.error)\n"
        f"    : {inner_branch}"
    )

    body = f"""  var state = React.useState({{ rows: [], loading: true, error: null }});
  var s = state[0]; var setS = state[1];
  // Row highlight — drives the .cj-selected class that style presets skin
  // (rowSelected slot). Derived from the page-wide selection store (not
  // just local clicks) so row buttons and sibling widgets selecting the
  // same record light the row too. Mirrors TableSql in wireframe_render.js.
  var selState = React.useState(null);
  var selectedRowId = selState[0]; var setSelectedRowId = selState[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    // Read current selection at mount — row-click navigation can remount
    // this component, and subscribe() only reports FUTURE changes.
    var cur = window.Conjure.selection.get({_js(qualified)}, null);
    if (cur) setSelectedRowId(cur.id);
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (t !== {_js(qualified)} || slot !== 'primary') return;
      setSelectedRowId(next ? next.id : null);
    }});
  }}, []);
  {_cj_refresh_subscribe_block(qualified)}
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setS({{ rows: rows || [], loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, [reloadNonce]);
  {_cj_filter_subscribe_block(qualified)}
  {_cj_scope_block(conn, qualified, ctx)}
  var visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes);
  return {_wrap_cell(comp, '(' + _cj_scope_blank_wrap(inner_expr) + ')')};"""

    name = ctx.register_helper(comp['id'], 'table', body)
    return f"React.createElement({name}, null)"


def _emit_table_mcp_auto(comp: dict, ctx: RenderContext) -> str:
    """Auto-render a Table widget bound to an MCP tool. POSTs to the data
    /mcp/{id}/invoke endpoint, takes the returned list[dict] result, infers
    column names from the first row's keys, and renders a basic HTML table.

    Bypasses the standard Table machinery (headerStrip / rowTemplate) — those
    are SQL-shape concerns. The MCP path is intentionally minimal for v1; the
    v2 virtual-tables refactor will unify them through a shared row source.
    """
    src = comp.get('source') or {}
    conn_id = src['connectionId']
    tool = src['tool']
    inputs = src.get('inputs') or {}
    title = comp.get('title')

    title_js = (
        f"React.createElement('h3', {{ className: 'cj-widget-title', style: {{ margin: '0 0 8px 0', fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))' }} }}, {_js(title)})"
        if title else "null"
    )

    body = f"""  var state = React.useState({{ rows: [], loading: true, error: null }});
  var s = state[0]; var setS = state[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/mcp/' + {_js(conn_id)} + '/invoke', {{
      method: 'POST', credentials: 'include',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ kind: 'tool', name: {_js(tool)}, inputs: {_js(inputs)} }})
    }})
      .then(function (r) {{
        if (r.status === 403) return r.json().then(function (j) {{ throw new Error('Permission denied: ' + (j.detail || '')); }});
        if (!r.ok) return r.text().then(function (t) {{ throw new Error('HTTP ' + r.status + ': ' + t); }});
        return r.json();
      }})
      .then(function (data) {{
        if (cancelled) return;
        // Tool returned {{result: <value>, is_error: bool}}. We expect result
        // to be a list of dicts; coerce a single dict to a one-row list, and
        // refuse scalars (string/number) — those aren't tabular.
        var result = (data && data.result);
        var rows;
        if (Array.isArray(result)) rows = result;
        else if (result && typeof result === 'object') rows = [result];
        else throw new Error('Tool returned non-tabular data (' + (typeof result) + '); use a BlockText instead');
        setS({{ rows: rows, loading: false, error: null }});
      }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e.message || e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);

  var loadingEl = React.createElement('div', {{ style: {{ padding: 12, color: 'var(--brand-text-secondary)' }} }}, 'Loading…');
  var errorEl = React.createElement('div', {{ style: {{ padding: 12, color: '#b00' }} }}, 'Failed to load: ' + (s.error || ''));
  if (s.loading) return {_wrap_cell(comp, '(loadingEl)')};
  if (s.error)   return {_wrap_cell(comp, '(errorEl)')};

  var rows = s.rows || [];
  // Tools may return list[dict] (rich rows) or list[scalar] (list of strings/
  // numbers — e.g. list_volcanoes returns names). For scalar lists, wrap each
  // value in a one-column 'Value' row so we don't explode strings into one
  // character per column via Object.keys.
  var isScalarRows = rows.length > 0 && (rows[0] === null || typeof rows[0] !== 'object');
  var cols;
  if (isScalarRows) {{
    cols = ['Value'];
    rows = rows.map(function (r) {{ return {{ Value: r }}; }});
  }} else {{
    cols = rows.length > 0 ? Object.keys(rows[0]) : [];
  }}
  var headerCells = cols.map(function (c) {{
    return React.createElement('th', {{
      key: c,
      style: {{ padding: '6px 10px', textAlign: 'left', fontSize: 11,
                fontWeight: 600, color: 'var(--cj-text-color, var(--brand-text-secondary))',
                borderBottom: 'var(--cj-thead-border, 1px solid var(--brand-border))' }}
    }}, c);
  }});
  var bodyRows = rows.map(function (row, i) {{
    return React.createElement('tr', {{ key: i, className: 'cj-row' }},
      cols.map(function (c) {{
        var v = row[c];
        var disp = (v === null || v === undefined) ? '' : (typeof v === 'object' ? JSON.stringify(v) : String(v));
        return React.createElement('td', {{
          key: c,
          style: {{ padding: '6px 10px', fontSize: 12,
                    borderBottom: 'var(--cj-row-border, 1px solid var(--brand-border))' }}
        }}, disp);
      }})
    );
  }});

  var tableEl = React.createElement('div', {{ style: {{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }} }},
    {title_js},
    React.createElement('div', {{ className: 'cj-scroll', style: {{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden' }} }},
      React.createElement('table', {{ style: {{ width: '100%', borderCollapse: 'separate', borderSpacing: 0 }} }},
        React.createElement('thead', {{ style: {{ position: 'sticky', top: 0, zIndex: 2 }} }},
          React.createElement('tr', {{ className: 'cj-thead', style: {{ background: 'var(--cj-thead-bg, ' + {_bg_expr(comp)} + ')' }} }}, headerCells)
        ),
        React.createElement('tbody', null, bodyRows)
      )
    )
  );
  return {_wrap_cell(comp, '(tableEl)')};"""

    name = ctx.register_helper(comp['id'], 'tableMcp', body)
    return f"React.createElement({name}, null)"


def _emit_table_header_cell(c: dict, parent_table: str) -> str:
    """A header cell — same dispatcher but wrapped in <th> not <div>. The
    inner element is just the kind's display (typically a Text widget for a
    column header)."""
    kind = c.get('kind')
    gl = c.get('gridLayout') or {}
    cid = c.get('id') or ''
    # Header cells only commonly contain Text; we support a small subset
    # here. Anything else falls back to the kind's div-wrapper but inside
    # the <th>.
    if kind == 'text':
        text = c.get('text') or ''
        align = c.get('align', 'left')
        inner = (
            "React.createElement('span', { style: { "
            f"fontWeight: 'bold', textAlign: {_js(align)}, "
            "fontFamily: 'var(--brand-font-heading)', "
            "display: 'block', minWidth: 0, maxWidth: '100%', "
            "whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' "
            f"}}, title: {_js(text)} }}, {_js(text)})"
        )
    elif kind == 'iconButton':
        inner = _emit_icon_button(c, RenderContext())
    elif kind == 'checkbox':
        inner = _emit_checkbox(c, RenderContext())
    else:
        # Unsupported header content for the slice — emit a small placeholder.
        inner = "React.createElement('span', null, '')"

    style = (
        f"gridColumn: '{gl.get('col', 1)} / span {gl.get('colSpan', 1)}', "
        f"gridRow: '{gl.get('row', 1)} / span {gl.get('rowSpan', 1)}', "
        "padding: 8, textAlign: 'left', minWidth: 0, overflow: 'hidden'"
    )
    return (
        "React.createElement('th', { "
        f"id: 'cj-cmp-{cid}', "
        f"'data-cj-kind': {_js(kind)}, "
        f"'data-cj-id': {_js(cid)}, "
        f"style: {{ {style} }} "
        f"}}, {inner})"
    )


def _emit_table_row_cell(c: dict, parent_table: str, parent_conn: str = '',
                         ctx: RenderContext | None = None) -> str:
    """A row-template cell. The CURRENT ROW variable `row` is in scope (we
    emit cells inside `s.rows.map(function (row) { ... })`). Cells whose
    source matches the parent table render row[field] directly; others fall
    back to their unbound rendering."""
    kind = c.get('kind')
    gl = c.get('gridLayout') or {}
    cid = c.get('id') or ''
    field = c.get('field') or ''
    src = c.get('source') or {}
    src_table = src.get('table') or ''
    # Inheritance + bare-vs-qualified tolerance: row-template cells without
    # their own `source` inherit the table's row context; cells with a
    # matching table (bare or qualified) bind to it; cells with a
    # different explicit table are treated as foreign.
    sources_match = (not src_table) or (
        src_table == parent_table
        or src_table == parent_table.split('.')[-1]
    )
    # Effective binding for WRITE URLs (input PATCH, rowDelete/rowToggle):
    # inherited cells have no source of their own — the parent table's
    # connection + qualified table are the real target. Using the CELL's
    # (empty) source here emitted '/data////<id>' URLs on built pages.
    # Mirrors renderTableRowCell in wireframe_render.js, which has always
    # used parentSrc. Found by the 2026-07-02 component sweep.
    eff_conn = src.get('connectionId') or parent_conn
    eff_table = src_table if (src_table and not sources_match) else parent_table
    eff_src = {'connectionId': eff_conn, 'table': eff_table}

    if kind == 'text':
        # Resolve mail-merge tokens against the row when shorthand is used
        # (handled at runtime via Conjure.renderTokens with parentTable set).
        text = c.get('text') or ''
        align = c.get('align', 'left')
        if '{{' in text:
            text_expr = (
                "window.Conjure.renderTokens(" + _js(text) +
                ", { rowRecords: { " + _js(parent_table) + ": row }, parentTable: " + _js(parent_table) + " })"
            )
        else:
            text_expr = _js(text)
        inner = (
            "React.createElement('span', { style: { "
            f"textAlign: {_js(align)}, fontFamily: 'var(--cj-font-body, var(--brand-font-body))', "
            "display: 'block', minWidth: 0, maxWidth: '100%', "
            "whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' "
            f"}}, title: typeof ({text_expr}) === 'string' ? ({text_expr}) : undefined }}, {text_expr})"
        )

    elif kind == 'input' and sources_match and field:
        read_only = bool(c.get('readOnly'))
        if read_only:
            inner = (
                f"React.createElement('span', null, String(row[{_js(field)}] == null ? '' : row[{_js(field)}]))"
            )
        else:
            _sch, _tbl = (eff_table.split('.', 1) + [''])[:2] if '.' in eff_table else ('', eff_table)
            _rid = _row_id_expr('row', ctx.key_cols(eff_conn, eff_table) if ctx else ['id'])
            inner = (
                "React.createElement('input', { "
                f"type: 'text', defaultValue: row[{_js(field)}] || '', "
                "onBlur: function (e) { "
                f"  if ({_rid} == null) return;"
                f"  fetch('/data/{eff_conn}/{_sch}/{_tbl}/' + encodeURIComponent({_rid}), {{ "
                "    method: 'PATCH', "
                "    headers: { 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }, "
                f"    body: JSON.stringify({{ [{_js(field)}]: e.target.value }}) "
                "  }); "
                "}, "
                "onClick: function (e) { e.stopPropagation(); }, "
                "className: 'cj-input', "
                "style: { width: '100%', padding: '4px 6px', border: 'var(--cj-input-border, 1px solid var(--brand-border))', borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))', background: 'var(--cj-input-bg, var(--brand-surface))', color: 'var(--cj-input-text, var(--brand-text))' } "
                "})"
            )

    elif kind == 'checkbox' and sources_match and field:
        inner = (
            "React.createElement('input', { "
            "type: 'checkbox', "
            f"defaultChecked: !!row[{_js(field)}], "
            "onClick: function (e) { e.stopPropagation(); } "
            "})"
        )

    elif kind == 'button':
        # Row-context button. Honor action.type variants emitted by the
        # canvas. e.stopPropagation so it doesn't trigger the row click.
        # Multi-action: every entry in `action` fires in declared order,
        # each as a (row, e) invocation against the per-entry handler.
        action_list = _normalize_actions(c.get('action'))
        cid = c.get('id') or ''
        handler_calls = "; ".join(
            f"({_emit_row_button_handler(a, parent_table, eff_src, cid, ctx)})(row, e)"
            for a in action_list
        )
        label = c.get('label') or ''
        # Same cj-btn / --cj-btn-* preset hooks as _emit_button — the canvas
        # renders template buttons through the standalone path, so without
        # these the live table's buttons silently un-theme. Mirrors
        # renderTableRowCell in wireframe_render.js.
        row_btn_bg = (
            _js(c['background']) if c.get('background')
            else "'var(--cj-btn-bg, var(--brand-primary))'"
        )
        row_btn_color = (
            _js(c['textColor']) if c.get('textColor')
            else "'var(--cj-btn-text, #fff)'"
        )
        inner = (
            "React.createElement('button', { "
            "className: 'cj-btn', "
            f"onClick: function (e) {{ e.stopPropagation(); {handler_calls}; }}, "
            "style: { padding: '4px 8px', "
            "borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 4px))', "
            f"background: {row_btn_bg}, color: {row_btn_color}, "
            "border: 'var(--cj-btn-border, none)', cursor: 'pointer' } "
            f"}}, {_js(label)})"
        )

    elif kind == 'iconButton':
        action_list = _normalize_actions(c.get('action'))
        cid = c.get('id') or ''
        handler_calls = "; ".join(
            f"({_emit_row_button_handler(a, parent_table, eff_src, cid, ctx)})(row, e)"
            for a in action_list
        )
        icon = c.get('icon') or 'star'
        icon_color = c.get('iconColor') or ''
        button_style = (
            "background: 'transparent', border: 'none', cursor: 'pointer', "
            "padding: 4, display: 'inline-flex', alignItems: 'center', justifyContent: 'center'"
            + (f", color: {_js(icon_color)}" if icon_color else ", color: 'var(--brand-primary)'")
        )
        inner = (
            "React.createElement('button', { "
            f"onClick: function (e) {{ e.stopPropagation(); {handler_calls}; }}, "
            f"style: {{ {button_style} }} "
            f"}}, {_emit_icon_svg(icon, size=16)})"
        )

    elif kind == 'image' and sources_match and field:
        # Row-bound image cell — read the URL from row[field].
        inner = (
            "(function () {"
            f"var u = row[{_js(field)}];"
            "return u ? React.createElement('img', { src: u, style: { width: '100%', height: '100%', objectFit: 'contain' } })"
            "         : React.createElement('span', { style: { color: 'var(--brand-text-secondary)' } }, '—');"
            "})()"
        )

    else:
        # Anything else inside a row template — fall back to its standalone
        # rendering (unbound). Useful for static text/icons.
        sub = _emit_component(c, RenderContext())
        # The standalone emitter wraps in a div with grid placement; strip
        # the wrapper and just keep the inner expression — but for the slice
        # we accept the nested wrapper. The validator will still trace cid.
        inner = sub
        # Don't double-wrap below; emit the <td> with the wrapper inside.

    # Button cells stay overflow-visible so preset glow shadows aren't
    # clipped at the cell edge (same rule as _wrap_cell).
    cell_overflow = 'visible' if kind in ('button', 'iconButton') else 'hidden'
    style = (
        f"gridColumn: '{gl.get('col', 1)} / span {gl.get('colSpan', 1)}', "
        f"gridRow: '{gl.get('row', 1)} / span {gl.get('rowSpan', 1)}', "
        "padding: 4, display: 'flex', alignItems: 'center', "
        f"minWidth: 0, overflow: '{cell_overflow}'"
    )
    return (
        "React.createElement('td', { "
        f"id: 'cj-cmp-{cid}', "
        f"'data-cj-kind': {_js(kind)}, "
        f"'data-cj-id': {_js(cid)}, "
        f"style: {{ {style} }} "
        f"}}, {inner})"
    )


def _emit_row_button_handler(action: dict, parent_table: str, src: dict, comp_id: str = '',
                             ctx: RenderContext | None = None) -> str:
    """Emit a JS function that takes (row, event) and performs the row
    action. Returns a JS arrow expression.

    Most branches use the (row) signature historically; `event` is now
    declared too so the runAction branch (and any future event-aware
    row action) can pass it through to the action body.

    `comp_id` is the button component's wireframe id; needed by the
    runAction branch to construct `caller.id` and `caller.cell`."""
    atype = (action or {}).get('type', 'custom')
    conn = src.get('connectionId') or ''
    rid = _row_id_expr('row', ctx.key_cols(conn, parent_table) if ctx else ['id'])
    if atype == 'rowDetail':
        # Publish selection BEFORE navigating — mirror the whole-row click
        # handler. A Detail pane on the same page consumes selection via
        # Conjure.useSelection(parent_table); without this publish the
        # button navigates but the pane keeps the previous record.
        return (
            "function (row, event) { "
            "window.Conjure && window.Conjure.selection && window.Conjure.selection.set("
            f"{_js(parent_table)}, null, {{ id: {rid}, record: row }}); "
            "if (window.Conjure && window.Conjure.router) "
            f"window.Conjure.router.go({_js(parent_table.split('.')[-1])} + '/' + {rid}); }}"
        )
    if atype == 'rowDelete':
        confirm_msg = "if (!window.confirm('Delete?')) return; " if action.get('confirm') else ""
        schema, table = (parent_table.split('.', 1) + [''])[:2] if '.' in parent_table else ('', parent_table)
        return (
            "function (row, event) { "
            + confirm_msg +
            f"fetch('/data/{conn}/{schema}/{table}/' + encodeURIComponent({rid}), {{ method: 'DELETE', headers: {{ 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }} }}); "
            "}"
        )
    if atype == 'rowToggle':
        field = (action or {}).get('field') or ''
        schema, table = (parent_table.split('.', 1) + [''])[:2] if '.' in parent_table else ('', parent_table)
        return (
            "function (row, event) { "
            f"fetch('/data/{conn}/{schema}/{table}/' + encodeURIComponent({rid}), {{ "
            "  method: 'PATCH', "
            "  headers: { 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }, "
            f"  body: JSON.stringify({{ [{_js(field)}]: !row[{_js(field)}] }}) "
            "}); "
            "}"
        )
    if atype == 'rowOpenModal':
        tid = (action or {}).get('targetId') or ''
        # Publish selection BEFORE dispatching the open event — mirror the
        # whole-row click handler. The modal's Detail consumes selection
        # via Conjure.useSelection(parent_table); without this publish it
        # shows the previously-selected row (or 'Select an item.').
        return (
            "function (row, event) { "
            "window.Conjure && window.Conjure.selection && window.Conjure.selection.set("
            f"{_js(parent_table)}, null, {{ id: {rid}, record: row }}); "
            f"window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(tid)}, context: row }} }})); "
            "}"
        )
    if atype == 'rowEdit':
        # No standalone edit page — best effort: navigate to detail.
        # Selection published first, same as rowDetail.
        return (
            "function (row, event) { "
            "window.Conjure && window.Conjure.selection && window.Conjure.selection.set("
            f"{_js(parent_table)}, null, {{ id: {rid}, record: row }}); "
            "if (window.Conjure && window.Conjure.router) "
            f"window.Conjure.router.go({_js(parent_table.split('.')[-1])} + '/' + {rid}); }}"
        )
    if atype == 'closeModal':
        # Useful when a row button sits inside a modal — closes that modal.
        tid = (action or {}).get('targetId') or ''
        return (
            "function (row, event) { "
            f"window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: {_js(tid)} }} }})); "
            "}"
        )
    if atype == 'runAction':
        aid = (action or {}).get('actionId') or ''
        fname = _action_fn_name(aid)
        caller_js = (
            "{ kind: 'button', id: " + _js(comp_id)
            + ", row: row, element: event && event.currentTarget"
            + (", cell: document.getElementById('cj-cmp-" + comp_id + "')" if comp_id else "")
            + " }"
        )
        return (
            "function (row, event) { try { "
            f"var p = {fname}(event, _cjMakeCtx({caller_js})); "
            f"if (p && typeof p.catch === 'function') p.catch(function (err) {{ console.error('Action {aid} failed:', err); }}); "
            f"}} catch (err) {{ console.error('Action {aid} threw:', err); }} }}"
        )
    # custom and unknowns — no-op.
    return "function () {}"


def _emit_row_click_handler(
    parent_table: str, row_action: str, target: str, schema: str, table: str,
    *, table_id: str = '', row_click_triggers: list | None = None,
    caller_kind: str = 'table', rid: str = "row['id']",
) -> str:
    """The whole-row click handler. Always publishes selection; runs the
    configured rowAction (default 'detail'); then fires onRowClick (or
    onCardClick — same caller shape, different `caller.kind`) trigger
    actions in declared order with `caller.row` populated. The trigger
    actions chain AFTER the rowAction so the row's primary navigation
    happens first (matching the user's mental "clicking goes to detail").
    Returns an IIFE expression that takes `row` and produces the actual
    onClick handler with row in closure plus `event` as the handler param.

    `caller_kind` is used as `caller.kind` in trigger callers — 'table'
    for table rows, 'cardGrid' for card grid cards, 'kanban' for kanban
    cards. Lets one Action distinguish where it was invoked from.

    `rid` is the JS expression for the clicked row's identity (from
    _row_id_expr — the table's catalog key, not a hardcoded id)."""
    publish = (
        "window.Conjure && window.Conjure.selection && window.Conjure.selection.set("
        f"{_js(parent_table)}, null, {{ id: {rid}, record: row }});"
    )
    if row_action == 'none':
        body = publish
    elif row_action == 'openModal' and target:
        body = (
            publish +
            f"window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(target)}, context: row }} }}));"
        )
    elif row_action == 'edit':
        body = (
            publish +
            f"window.Conjure && window.Conjure.router && window.Conjure.router.go({_js(table)} + '/' + {rid});"
        )
    else:
        # default 'detail'
        body = (
            publish +
            f"window.Conjure && window.Conjure.router && window.Conjure.router.go({_js(table)} + '/' + {rid});"
        )

    # Append onRowClick / onCardClick trigger dispatches. `row` and `event`
    # are both in scope inside the inner handler; caller carries them
    # through to the action body. `caller.kind` differentiates table
    # rows from card-grid / kanban cards.
    trigger_stmts = ""
    if row_click_triggers:
        caller_js = (
            "{ kind: " + _js(caller_kind) + ", id: " + _js(table_id)
            + ", row: row, element: event && event.currentTarget }"
        )
        trigger_stmts = " " + "; ".join(
            _emit_action_invocation(a, caller_js) for a in row_click_triggers
        ) + ";"

    return (
        "function (row) { return function (event) { "
        + body + trigger_stmts +
        " }; }(row)"
    )


# ── detail ──────────────────────────────────────────────────────────────────


def _emit_detail(comp: dict, ctx: RenderContext) -> str:
    """Detail surface. Emitted as a module-scope React component helper so
    its useState/useSelection hooks belong to the helper, not to App.
    This means a modal/tab parent can safely return null when closed —
    React unmounts the helper cleanly, App's hook list stays constant."""
    src = comp.get('source') or {}
    if not src.get('connectionId') or not src.get('table'):
        # Unbound — no hooks, no helper needed. Inline rendering is fine.
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound detail')"
        )
        return _wrap_cell(comp, inner)

    mode = comp.get('mode', 'view')
    layout = comp.get('layout') or {}
    gl = comp.get('gridLayout') or {}
    inner_cols = int(gl.get('colSpan', 12))
    inner_rows = max(1, int(gl.get('rowSpan', 6)))

    conn, schema, table = _qualified_split(src)
    qualified = f"{schema}.{table}"
    # 'create' seeds a blank record; 'view'/'edit' hydrate from selection.
    rec_fallback = "{}" if mode == 'create' else "(selected && selected.record) || null"

    children = ', '.join(_emit_detail_inner(c, qualified, mode, conn, ctx) for c in layout.get('components') or [])

    # Post-event trigger dispatch — _detailOnSave / _detailOnCancel /
    # _detailOnDelete are defined in the helper body below and called by
    # the detail-context button handlers AFTER their respective actions
    # complete (Submit/Cancel/Delete). Always emitted (no-op if no
    # triggers configured) so the button handlers can call them
    # unconditionally without a defined-check.
    cid = comp.get('id') or ''
    caller_js = (
        "{ kind: 'detail', id: " + _js(cid)
        + ", element: document.getElementById('cj-cmp-" + cid + "')"
        + ", cell: document.getElementById('cj-cmp-" + cid + "')"
        + ", record: rec, row: rec }"
    )
    def _detail_trigger_block(event_name: str) -> str:
        actions = _triggers_for_event(comp.get('triggers'), event_name)
        if not actions:
            return ""
        return "; ".join(_emit_action_invocation(a, caller_js) for a in actions) + ";"
    on_save_stmts = _detail_trigger_block('onSave')
    on_cancel_stmts = _detail_trigger_block('onCancel')
    on_delete_stmts = _detail_trigger_block('onDelete')

    title_js = (
        f"React.createElement('h3', {{ style: {{ margin: '0 0 8px 0', fontFamily: 'var(--brand-font-heading)' }} }}, {_js(comp.get('title') or '')})"
        if comp.get('title') else "null"
    )

    # Inner grid track template:
    # - First column is `auto` (sized to its widest single-column content), so
    #   the canonical "label-in-col-1" layout sizes labels to their actual
    #   text width instead of crushing them to a fraction of the parent.
    # - Remaining columns share the leftover space proportionally with
    #   `minmax(0, 1fr)` so values can shrink (and ellipsis-truncate) without
    #   forcing the whole grid to overflow.
    # - When inner_cols == 1 there are no remaining columns; emit just `auto`.
    if inner_cols <= 1:
        cols_template = "'auto'"
    else:
        cols_template = f"'auto repeat({inner_cols - 1}, minmax(0, 1fr))'"

    body = f"""  // Selection subscription with UNCONDITIONAL hooks — gating a hook call
  // on window.Conjure availability makes the hook count vary between
  // renders if the runtime attaches late, which is React error #310.
  // Same subscribe pattern as the table's row-highlight effect. Lazy
  // initializer reads the current selection synchronously so the first
  // render shows the record, not a 'Select an item' flash.
  var selSt = React.useState(function () {{
    return (window.Conjure && window.Conjure.selection)
      ? window.Conjure.selection.get({_js(qualified)}, null) : null;
  }});
  var selected = selSt[0]; var setSelected = selSt[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    var cur = window.Conjure.selection.get({_js(qualified)}, null);
    if (cur) setSelected(cur);
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (t !== {_js(qualified)} || slot !== 'primary') return;
      setSelected(next);
    }});
  }}, []);
  var recState = React.useState(null);
  // 'create' mode starts from a blank record (never a selected row) so the
  // form renders empty and Submit POSTs a new row. 'view'/'edit' hydrate
  // from the page-wide selection. Mirrors DetailCell in wireframe_render.js.
  var rec = recState[0] != null ? recState[0] : {rec_fallback};
  var setRec = recState[1];
  var updateField = function (f, v) {{ setRec(Object.assign({{}}, rec || {{}}, {{ [f]: v }})); }};
  // Detail post-event triggers — empty no-ops when nothing configured.
  // Called by detail-context button handlers after Submit/Cancel/Delete
  // actions complete. `rec` is the form record at the moment of the
  // event; `event` is null since these fire from fetch.then callbacks
  // without a DOM event.
  var _detailOnSave = function () {{ var event = null; {on_save_stmts} }};
  var _detailOnCancel = function () {{ var event = null; {on_cancel_stmts} }};
  var _detailOnDelete = function () {{ var event = null; {on_delete_stmts} }};
  var inner = !rec
    ? React.createElement('div', {{ style: {{ padding: 12, color: 'var(--brand-text-secondary)' }} }}, 'Select an item.')
    : React.createElement('div', {{ style: {{ height: '100%', display: 'flex', flexDirection: 'column' }} }},
        {title_js},
        React.createElement('div', {{ id: 'cj-cmp-{comp['id']}-inner', style: {{ display: 'grid', gridTemplateColumns: {cols_template}, gridTemplateRows: 'repeat({inner_rows}, 1fr)', gap: 8, height: '100%', containerType: 'inline-size' }} }},
          {children}
        )
      );
  return {_wrap_cell(comp, 'inner')};"""

    name = ctx.register_helper(comp['id'], 'detail', body)
    return f"React.createElement({name}, null)"


def _emit_detail_inner(c: dict, parent_table: str, mode: str, parent_conn: str = '',
                       ctx: RenderContext | None = None) -> str:
    """Render one inner detail-layout component. The record is in scope as
    `rec`; updates go through `updateField(field, value)`.

    Each cell wrapper has padding + overflow:hidden so labels and values
    don't run together visually when the cell is tight. Single-line text
    content (labels and view-mode values) gets ellipsis truncation. The
    designer can give a field more rowSpan if they want wrap-and-grow.
    """
    kind = c.get('kind')
    gl = c.get('gridLayout') or {}
    cid = c.get('id') or ''
    field = c.get('field') or ''
    src = c.get('source') or {}
    # Inheritance + bare-vs-qualified tolerance: inner cells inherit the
    # Detail's row context when they omit `source` entirely (the common
    # shape — the AI prompt discourages repeating the parent's binding)
    # OR specify the same table in either qualified or bare form. Only a
    # different explicit table is treated as a foreign binding.
    src_table = (src.get('table') or '') if src else ''
    sources_match = (not src_table) or (
        src_table == parent_table
        or src_table == parent_table.split('.')[-1]
    )

    # Reusable inline span for single-line, ellipsis-truncated text.
    def truncated_span(value_js: str, *, weight: str = 'normal') -> str:
        return (
            "React.createElement('span', { "
            "style: { display: 'block', minWidth: 0, maxWidth: '100%', "
            f"whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', fontWeight: {_js(weight)} "
            "}, "
            f"title: typeof ({value_js}) === 'string' ? ({value_js}) : undefined "
            f"}}, {value_js})"
        )

    if kind == 'text':
        text = c.get('text') or ''
        align = c.get('align', 'left')
        weight = c.get('weight') or ('bold' if c.get('level') != 'normal' else 'normal')
        # Map align → justifyContent. textAlign on a flex container doesn't
        # position block children (truncated_span is display:block) — only
        # inline content inside one. Mirrors _emit_text.
        justify = {'left': 'flex-start', 'right': 'flex-end'}.get(align, 'center')
        if '{{' in text:
            value_js = (
                "window.Conjure.renderTokens(" + _js(text) +
                ", { detailRecords: { " + _js(parent_table) + ": rec }, parentTable: " + _js(parent_table) + " })"
            )
        else:
            value_js = _js(text)
        inner = (
            "React.createElement('div', { style: { "
            f"textAlign: {_js(align)}, height: '100%', "
            f"justifyContent: {_js(justify)}, "
            "display: 'flex', alignItems: 'center', minWidth: 0, overflow: 'hidden' "
            "} }, "
            + truncated_span(value_js, weight=weight) + ")"
        )
    elif kind == 'input' and sources_match and field:
        if mode == 'view':
            value_js = f"String(rec[{_js(field)}] == null ? '' : rec[{_js(field)}])"
            inner = (
                "React.createElement('div', { style: { "
                "height: '100%', display: 'flex', alignItems: 'center', minWidth: 0, overflow: 'hidden' "
                "} }, "
                + truncated_span(value_js) + ")"
            )
        else:
            inner = (
                "React.createElement('input', { "
                f"type: 'text', value: rec[{_js(field)}] || '', "
                f"onChange: function (e) {{ updateField({_js(field)}, e.target.value); }}, "
                "className: 'cj-input', "
                "style: { width: '100%', minWidth: 0, padding: '6px 8px', border: 'var(--cj-input-border, 1px solid var(--brand-border))', borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))', boxSizing: 'border-box' } "
                "})"
            )
    elif kind == 'checkbox' and sources_match and field:
        if mode == 'view':
            inner = (
                f"React.createElement('div', null, rec[{_js(field)}] ? '✓' : '—')"
            )
        else:
            inner = (
                "React.createElement('input', { "
                f"type: 'checkbox', checked: !!rec[{_js(field)}], "
                f"onChange: function (e) {{ updateField({_js(field)}, e.target.checked); }} "
                "})"
            )
    elif kind == 'richTextEditor' and sources_match and field:
        # Detail-context rich text — binds to the CURRENT RECORD (rec),
        # writing through updateField like input cells. The standalone
        # emitter requires comp.source and fetches the FIRST row, so
        # falling through to it inside a Detail shows "Unbound" (or the
        # wrong record). Mirrors renderDetailInner in wireframe_render.js.
        rte_placeholder = c.get('placeholder') or ''
        rte_toolbar = c.get('toolbar') or [
            'bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link',
        ]
        if mode == 'view':
            # Stored value is editor-produced HTML — render it.
            inner = (
                "React.createElement('div', { className: 'cj-scroll', style: { height: '100%', overflow: 'auto' }, "
                f"dangerouslySetInnerHTML: {{ __html: String(rec[{_js(field)}] == null ? '' : rec[{_js(field)}]) }} }})"
            )
        else:
            inner = (
                "((!window.Conjure || !window.Conjure.RichTextEditor) ? "
                "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Rich text editor not loaded.') : "
                "React.createElement('div', { style: { height: '100%', minHeight: 0 } }, "
                # Keyed by record id — Quill is uncontrolled after mount, so
                # switching the Detail to another record must remount it.
                "React.createElement(window.Conjure.RichTextEditor, { "
                f"key: 'rte-' + ({_row_id_expr('rec', ctx.key_cols(parent_conn, parent_table) if ctx else ['id'])} == null ? '' : {_row_id_expr('rec', ctx.key_cols(parent_conn, parent_table) if ctx else ['id'])}), "
                f"value: String(rec[{_js(field)}] == null ? '' : rec[{_js(field)}]), "
                f"placeholder: {_js(rte_placeholder)}, toolbar: {_js(rte_toolbar)}, "
                f"onChange: function (html) {{ updateField({_js(field)}, html); }} "
                "})))"
            )
    elif kind == 'button':
        # Detail-context button. Multi-action: every entry in `action`
        # fires in declared order. Each handler is a `function (event)`
        # that reads `rec` from the enclosing helper scope.
        action_list = _normalize_actions(c.get('action'))
        cid = c.get('id') or ''
        # Buttons inside a Detail inherit the DETAIL's binding — their own
        # `source` is empty in the common authored shape, and building the
        # write URL from it emitted '/data//<schema.table>/…' (empty conn).
        # Same inherited-write-URL bug family as the table row cells.
        # Found by the 2026-07-02 component sweep.
        _btn_src = src if src.get('connectionId') else {
            'connectionId': parent_conn, 'table': parent_table,
        }
        handler_calls = "; ".join(
            f"({_emit_detail_button_handler(a, parent_table, _btn_src, cid, ctx)})(event)"
            for a in action_list
        )
        label = c.get('label') or ''
        # Mirror buttonInnerEl in wireframe_render.js: same fill-the-cell
        # flex structure and the same cj-btn / --cj-btn-* preset hooks.
        # (The old bare content-width button here was a canvas-vs-live
        # divergence the JS side had already fixed.)
        det_outlined = (c.get('background') == 'transparent')
        det_bg = (
            _js(c['background']) if c.get('background')
            else "'var(--cj-btn-bg, var(--brand-primary))'"
        )
        if c.get('textColor'):
            det_color = _js(c['textColor'])
        elif det_outlined:
            det_color = "'var(--brand-primary)'"
        else:
            det_color = "'var(--cj-btn-text, #fff)'"
        det_border = (
            "'1.5px solid var(--brand-primary)'" if det_outlined
            else "'var(--cj-btn-border, 1.5px solid transparent)'"
        )
        inner = (
            "React.createElement('div', { style: { height: '100%', width: '100%', display: 'flex', alignItems: 'stretch' } }, "
            "React.createElement('button', { "
            "className: 'cj-btn', "
            f"onClick: function (event) {{ {handler_calls}; }}, "
            "style: { flex: 1, minWidth: 0, minHeight: 0, padding: '6px 16px', "
            f"border: {det_border}, background: {det_bg}, color: {det_color}, "
            "borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))', "
            "display: 'flex', alignItems: 'center', justifyContent: 'center', "
            "cursor: 'pointer', fontSize: 12, fontWeight: 600, fontFamily: 'inherit', overflow: 'hidden' } "
            f"}}, {_js(label)}))"
        )
    else:
        # Full-widget kinds (KPI, chart, table, …) placed on the Detail
        # panel: mark them as panel children so _wrap_cell defaults their
        # background to transparent — they blend with the panel they sit
        # on rather than painting the canvas-level surface color. Pass the
        # REAL ctx (not a throwaway RenderContext) so helper-based kinds
        # register their module-scope helper where render_page can emit it
        # — a fresh context here left the helper reference undeclared in
        # the built page.
        inner = _emit_component({**c, '__panelChild': True}, ctx or RenderContext())

    # Button cells stay overflow-visible so preset glow shadows aren't
    # clipped at the cell edge (same rule as _wrap_cell and the table
    # row-cell path).
    detail_overflow = 'visible' if kind in ('button', 'iconButton') else 'hidden'
    style = (
        f"gridColumn: '{gl.get('col', 1)} / span {gl.get('colSpan', 1)}', "
        f"gridRow: '{gl.get('row', 1)} / span {gl.get('rowSpan', 1)}', "
        f"minWidth: 0, minHeight: 0, overflow: '{detail_overflow}', "
        "padding: '4px 8px', boxSizing: 'border-box'"
    )
    return (
        "React.createElement('div', { "
        f"id: 'cj-cmp-{cid}', "
        f"'data-cj-kind': {_js(kind)}, "
        f"'data-cj-id': {_js(cid)}, "
        f"style: {{ {style} }} "
        f"}}, {inner})"
    )


def _emit_detail_button_handler(action: dict, parent_table: str, src: dict, comp_id: str = '',
                                ctx: RenderContext | None = None) -> str:
    """Emit the onClick handler for a button placed INSIDE a Detail's
    form layout. `rec` (the form's record state) is in scope from the
    enclosing helper.

    `comp_id` enables the runAction branch to build caller.id/caller.cell.
    All branches use the parameterless `function ()` signature historically;
    runAction needs `event` so its handler accepts it explicitly."""
    atype = (action or {}).get('type', 'custom')
    conn = src.get('connectionId') or ''
    schema, table = (parent_table.split('.', 1) + [''])[:2] if '.' in parent_table else ('', parent_table)
    rid = _row_id_expr('rec', ctx.key_cols(conn, parent_table) if ctx else ['id'])
    # When the Detail lives inside a modal, its built-in Submit/Cancel/Delete
    # close THAT modal on completion. Outside a modal (detail-as-route) they
    # fall back to history.back() — the original behavior.
    modal_id = ctx.enclosing_modal_id if ctx else ''
    close_modal_js = (
        f"window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: {_js(modal_id)} }} }})); "
        if modal_id else ""
    )
    # After a successful write, tell any table/kanban bound to this table to
    # reload. (ctx.refresh emits the same event; tables subscribe to it.)
    refresh_js = (
        f"window.Conjure && window.Conjure.bus && window.Conjure.bus.publish('refresh', {{ table: {_js(parent_table)} }}); "
    )
    if atype == 'detailSubmit':
        return (
            "function () { "
            f"var __rid = {rid}; "
            f"var u = '/data/{conn}/{schema}/{table}' + (__rid != null ? '/' + encodeURIComponent(__rid) : ''); "
            f"fetch(u, {{ method: __rid != null ? 'PATCH' : 'POST', headers: {{ 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }}, body: JSON.stringify(rec) }}).then(function (r) {{ if (r.ok) {{ {refresh_js}if (typeof _detailOnSave === 'function') _detailOnSave(); {close_modal_js}}} }}); "
            "}"
        )
    if atype == 'detailDelete':
        confirm_msg = "if (!window.confirm('Delete?')) return; " if action.get('confirm') else ""
        return (
            "function () { "
            + confirm_msg +
            f"var __rid = {rid}; "
            "if (__rid == null) return; "
            f"fetch('/data/{conn}/{schema}/{table}/' + encodeURIComponent(__rid), {{ method: 'DELETE', headers: {{ 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }} }}).then(function (r) {{ if (r.ok) {{ {refresh_js}if (typeof _detailOnDelete === 'function') _detailOnDelete(); {close_modal_js}}} }}); "
            "}"
        )
    if atype == 'detailCancel':
        if modal_id:
            return (
                "function () { if (typeof _detailOnCancel === 'function') _detailOnCancel(); "
                f"{close_modal_js}}}"
            )
        return (
            "function () { if (typeof _detailOnCancel === 'function') _detailOnCancel(); if (window.history && window.history.length > 1) window.history.back(); }"
        )
    if atype == 'openModal':
        tid = (action or {}).get('targetId') or ''
        return (
            "function () { "
            f"window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(tid)}, context: rec }} }})); "
            "}"
        )
    if atype == 'closeModal':
        tid = (action or {}).get('targetId') or ''
        return (
            "function () { "
            f"window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: {_js(tid)} }} }})); "
            "}"
        )
    if atype == 'runAction':
        aid = (action or {}).get('actionId') or ''
        fname = _action_fn_name(aid)
        # caller.record = the in-progress form record (`rec` in scope).
        # caller.row aliases the same for consistency with row-context.
        caller_js = (
            "{ kind: 'button', id: " + _js(comp_id)
            + ", element: event && event.currentTarget"
            + (", cell: document.getElementById('cj-cmp-" + comp_id + "')" if comp_id else "")
            + ", record: rec, row: rec }"
        )
        return (
            "function (event) { try { "
            f"var p = {fname}(event, _cjMakeCtx({caller_js})); "
            f"if (p && typeof p.catch === 'function') p.catch(function (err) {{ console.error('Action {aid} failed:', err); }}); "
            f"}} catch (err) {{ console.error('Action {aid} threw:', err); }} }}"
        )
    return "function () {}"


# ── aiPanel ─────────────────────────────────────────────────────────────────


def _emit_aipanel(comp: dict, ctx: RenderContext) -> str:
    """Call-site for an aiPanel. The function body itself is server-spliced
    via the existing preamble path in router.py — here we just reference it.
    When _hasCode is false (no compiled body yet), render the canonical
    'not yet compiled' placeholder."""
    cid = comp.get('id') or ''
    has_code = bool(comp.get('_hasCode')) or cid in ctx.ai_panel_ids
    if has_code:
        fn_name = 'AiPanel_' + cid.replace('-', '_')
        inner = (
            "React.createElement(_AiPanelBoundary, { panelName: " + _js(comp.get('title') or 'Panel') + " }, "
            f"React.createElement({fn_name}, {{}}))"
        )
    else:
        inner = (
            "React.createElement('div', { style: { padding: 12, border: '1px dashed var(--brand-text-secondary)', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--brand-text-secondary)' } }, "
            "'AI Panel — prompt not yet compiled. Open settings and click Regenerate to compile.'"
            ")"
        )
    return _wrap_cell(comp, inner)


# ── login ───────────────────────────────────────────────────────────────────


def _emit_login(comp: dict, ctx: RenderContext) -> str:
    """Fixed built-in login form for portal front-door pages. Bindingless —
    the whole flow is baked in here and talks to the platform auth
    endpoints. Emitted as a module-scope helper (like Detail/Kanban) so its
    stage/field state survives App re-renders.

    Stages: credentials → mfa (when the account has TOTP enrolled), and
    credentials → forgot → sent. On success the session cookie is set by
    the parent shell's fetch bridge; we just postMessage the parent
    ('conjure:login-complete') and let it navigate away.

    The canvas / live preview counterpart (renderLogin in
    wireframe_render.js) renders the credentials stage pixel-identical but
    deliberately inert — submitting in the builder's browser would
    overwrite the builder's own session cookie.
    """
    heading = comp.get('heading') or 'Sign in'
    button_label = comp.get('buttonLabel') or 'Sign in'
    show_forgot = comp.get('showForgot') is not False

    body = f"""  // Login state machine: 'credentials' | 'mfa' | 'forgot' | 'sent' | 'done'.
  var stSt = React.useState('credentials'); var stage = stSt[0]; var setStage = stSt[1];
  var unSt = React.useState(''); var username = unSt[0]; var setUsername = unSt[1];
  var pwSt = React.useState(''); var password = pwSt[0]; var setPassword = pwSt[1];
  var mcSt = React.useState(''); var mfaCode = mcSt[0]; var setMfaCode = mcSt[1];
  var msSt = React.useState(''); var mfaSession = msSt[0]; var setMfaSession = msSt[1];
  var fiSt = React.useState(''); var identifier = fiSt[0]; var setIdentifier = fiSt[1];
  var erSt = React.useState(''); var error = erSt[0]; var setError = erSt[1];
  var bySt = React.useState(false); var busy = bySt[0]; var setBusy = bySt[1];
  // /conjure/* error details may be a string or a validation object —
  // only strings are shown verbatim (429 lockout / rate-limit messages
  // included); anything else falls back to a generic message.
  var detailOf = function (data, fallback) {{
    var d = data && data.detail;
    return typeof d === 'string' && d ? d : fallback;
  }};
  var finish = function () {{
    // Cookie is already set by the parent shell's fetch bridge — tell the
    // parent so it can navigate away; show a brief signed-in state
    // meanwhile.
    setStage('done');
    window.parent.postMessage({{ type: 'conjure:login-complete' }}, '*');
  }};
  var submitCredentials = function (e) {{
    e.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    fetch('/conjure/login', {{
      method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ username: username, password: password }})
    }}).then(function (res) {{
      return res.json().catch(function () {{ return {{}}; }}).then(function (data) {{
        if (res.ok && data.requires_mfa) {{ setMfaSession(String(data.mfa_session || '')); setMfaCode(''); setStage('mfa'); return; }}
        if (res.ok) {{ finish(); return; }}
        setError(detailOf(data, 'Sign-in failed'));
      }});
    }}).catch(function (err) {{ setError('Sign-in failed: ' + err.message); }})
      .then(function () {{ setBusy(false); }});
  }};
  var submitMfa = function (e) {{
    e.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    fetch('/conjure/login', {{
      method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ mfa_session: mfaSession, mfa_code: mfaCode }})
    }}).then(function (res) {{
      return res.json().catch(function () {{ return {{}}; }}).then(function (data) {{
        if (res.ok) {{ finish(); return; }}
        // 401 covers both a bad code and an expired MFA session — stay on
        // the mfa stage; the Start over link below returns to credentials.
        setError(detailOf(data, 'Verification failed'));
      }});
    }}).catch(function (err) {{ setError('Verification failed: ' + err.message); }})
      .then(function () {{ setBusy(false); }});
  }};
  var submitForgot = function (e) {{
    e.preventDefault();
    if (busy) return;
    setBusy(true); setError('');
    fetch('/conjure/forgot-password', {{
      method: 'POST', headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify({{ identifier: identifier }})
    }}).then(function () {{
      // The endpoint always returns the same generic success (no account
      // enumeration) — never branch on the response.
      setStage('sent');
    }}).catch(function (err) {{ setError('Request failed: ' + err.message); }})
      .then(function () {{ setBusy(false); }});
  }};
  var startOver = function (e) {{
    e.preventDefault();
    setPassword(''); setMfaCode(''); setMfaSession(''); setError('');
    setStage('credentials');
  }};
  // The built-page iframe is sandboxed WITHOUT allow-forms (a form can
  // navigate the frame off-site with data in the URL, so it stays off).
  // Native submission — submit buttons, implicit Enter submit — is blocked
  // by the browser before any JS runs. Buttons are therefore type=button
  // with onClick, and Enter submits through this key handler.
  var enterKey = function (fn) {{
    return function (e) {{ if (e.key === 'Enter') {{ fn(e); }} }};
  }};
  // cj-input / cj-btn + --cj-* vars are the style-preset hooks; fallbacks
  // are the pre-preset look. Mirrors renderInput / buttonInnerEl styling.
  var inputStyle = {{
    width: '100%', padding: '8px 10px',
    background: 'var(--cj-input-bg, var(--brand-bg))',
    color: 'var(--cj-input-text, var(--brand-text))',
    border: 'var(--cj-input-border, 1px solid var(--brand-border))',
    borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
    outline: 'none', fontSize: 13, boxSizing: 'border-box'
  }};
  var btnStyle = {{
    padding: '8px 16px',
    border: 'var(--cj-btn-border, 1.5px solid transparent)',
    background: 'var(--cj-btn-bg, var(--brand-primary))',
    color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
    borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
    cursor: busy ? 'default' : 'pointer', opacity: busy ? 0.6 : 1,
    fontSize: 13, fontWeight: 600, fontFamily: 'inherit'
  }};
  var linkStyle = {{
    fontSize: 12, color: 'var(--brand-primary)', textDecoration: 'none',
    cursor: 'pointer', alignSelf: 'flex-start'
  }};
  var headingEl = React.createElement('h3', {{ style: {{ margin: '0 0 4px 0', fontFamily: 'var(--brand-font-heading)' }} }}, {_js(heading)});
  var errorEl = error ? React.createElement('div', {{ style: {{ color: '#b00', fontSize: 12 }} }}, error) : null;
  var noteEl = function (text) {{
    return React.createElement('div', {{ style: {{ fontSize: 12, color: 'var(--brand-text-secondary)' }} }}, text);
  }};
  var formStyle = {{ display: 'flex', flexDirection: 'column', gap: 10 }};
  var stageEl;
  if (stage === 'credentials') {{
    stageEl = React.createElement('form', {{ onSubmit: submitCredentials, style: formStyle }},
      headingEl,
      React.createElement('input', {{ className: 'cj-input', type: 'text', placeholder: 'Email or username', autoComplete: 'username', value: username, onChange: function (e) {{ setUsername(e.target.value); }}, onKeyDown: enterKey(submitCredentials), style: inputStyle }}),
      React.createElement('input', {{ className: 'cj-input', type: 'password', placeholder: 'Password', autoComplete: 'current-password', value: password, onChange: function (e) {{ setPassword(e.target.value); }}, onKeyDown: enterKey(submitCredentials), style: inputStyle }}),
      errorEl,
      React.createElement('button', {{ className: 'cj-btn', type: 'button', onClick: submitCredentials, disabled: busy, style: btnStyle }}, {_js(button_label)}),
      {'''React.createElement('a', { href: '#', onClick: function (e) { e.preventDefault(); setError(''); setStage('forgot'); }, style: linkStyle }, 'Forgot password?')''' if show_forgot else 'null'}
    );
  }} else if (stage === 'mfa') {{
    stageEl = React.createElement('form', {{ onSubmit: submitMfa, style: formStyle }},
      headingEl,
      noteEl('Enter the 6-digit code from your authenticator app, or a backup code.'),
      // No maxLength / numeric keyboard hint: the same field accepts the
      // longer alphanumeric BACKUP codes (server verifies either kind).
      React.createElement('input', {{ className: 'cj-input', type: 'text', placeholder: '123456', autoComplete: 'one-time-code', value: mfaCode, onChange: function (e) {{ setMfaCode(e.target.value); }}, onKeyDown: enterKey(submitMfa), style: inputStyle }}),
      errorEl,
      React.createElement('button', {{ className: 'cj-btn', type: 'button', onClick: submitMfa, disabled: busy, style: btnStyle }}, 'Verify'),
      React.createElement('a', {{ href: '#', onClick: startOver, style: linkStyle }}, 'Start over')
    );
  }} else if (stage === 'forgot') {{
    stageEl = React.createElement('form', {{ onSubmit: submitForgot, style: formStyle }},
      headingEl,
      noteEl("Enter your email or username and we'll send a reset link."),
      React.createElement('input', {{ className: 'cj-input', type: 'text', placeholder: 'Email or username', autoComplete: 'username', value: identifier, onChange: function (e) {{ setIdentifier(e.target.value); }}, onKeyDown: enterKey(submitForgot), style: inputStyle }}),
      errorEl,
      React.createElement('button', {{ className: 'cj-btn', type: 'button', onClick: submitForgot, disabled: busy, style: btnStyle }}, 'Send reset link'),
      React.createElement('a', {{ href: '#', onClick: startOver, style: linkStyle }}, 'Back to sign in')
    );
  }} else if (stage === 'sent') {{
    stageEl = React.createElement('div', {{ style: formStyle }},
      headingEl,
      noteEl('If an account exists, a reset email is on its way.'),
      React.createElement('a', {{ href: '#', onClick: startOver, style: linkStyle }}, 'Back to sign in')
    );
  }} else {{
    // 'done' — the parent shell is navigating away; brief confirmation.
    stageEl = React.createElement('div', {{ style: formStyle }},
      headingEl,
      noteEl('Signed in…')
    );
  }}
  var inner = React.createElement('div', {{ style: {{
    height: '100%', boxSizing: 'border-box', overflow: 'auto',
    display: 'flex', flexDirection: 'column', justifyContent: 'center',
    padding: 20,
    background: 'var(--brand-surface)',
    border: '1px solid var(--brand-border)',
    borderRadius: 'var(--brand-radius, 6px)'
  }} }}, stageEl);
  return {_wrap_cell(comp, 'inner')};"""

    name = ctx.register_helper(comp['id'], 'login', body)
    return f"React.createElement({name}, null)"


def _emit_logout(comp: dict, ctx: RenderContext) -> str:
    """Fixed built-in sign-out button for portal pages. Bindingless. POSTs
    /conjure/logout (the parent shell's same-origin fetch clears the
    HttpOnly cookie — sessions are tenant-wide, so this signs out of
    everything) then postMessages the parent ('conjure:logout-complete'),
    which reloads; the serve gate bounces the now-anonymous visitor to the
    portal front door with ?next= pointing back here.

    The canvas / live preview counterpart (renderLogout in
    wireframe_render.js) is pixel-identical but deliberately inert — a live
    click in the builder would kill the builder's own session.
    """
    label = comp.get('label') or 'Sign out'
    show_user = 'true' if comp.get('showUser') is not False else 'false'

    body = f"""  var bySt = React.useState(false); var busy = bySt[0]; var setBusy = bySt[1];
  var dnSt = React.useState(false); var done = dnSt[0]; var setDone = dnSt[1];
  var unSt = React.useState(''); var username = unSt[0]; var setUsername = unSt[1];
  React.useEffect(function () {{
    if (!{show_user}) return undefined;
    var alive = true;
    fetch('/conjure/me').then(function (res) {{
      return res.ok ? res.json() : null;
    }}).then(function (data) {{
      if (alive && data && data.username) setUsername(String(data.username));
    }}).catch(function () {{}});
    return function () {{ alive = false; }};
  }}, []);
  var signOut = function () {{
    if (busy || done) return;
    setBusy(true);
    fetch('/conjure/logout', {{ method: 'POST' }}).catch(function () {{}}).then(function () {{
      // Cookie is gone either way; the parent reloads and the serve gate
      // takes the visitor to the front door with ?next= back to this page.
      setDone(true);
      window.parent.postMessage({{ type: 'conjure:logout-complete' }}, '*');
    }});
  }};
  var btnStyle = {{
    padding: '8px 16px',
    border: 'var(--cj-btn-border, 1.5px solid transparent)',
    background: 'var(--cj-btn-bg, var(--brand-primary))',
    color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
    borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
    cursor: (busy || done) ? 'default' : 'pointer', opacity: (busy || done) ? 0.6 : 1,
    fontSize: 13, fontWeight: 600, fontFamily: 'inherit', whiteSpace: 'nowrap'
  }};
  var inner = React.createElement('div', {{ style: {{
    height: '100%', boxSizing: 'border-box', overflow: 'hidden',
    display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 10
  }} }},
    (username && !done) ? React.createElement('span', {{ style: {{
      fontSize: 12, color: 'var(--brand-text-secondary)', overflow: 'hidden',
      textOverflow: 'ellipsis', whiteSpace: 'nowrap'
    }} }}, 'Signed in as ' + username) : null,
    React.createElement('button', {{ className: 'cj-btn', type: 'button',
      onClick: signOut, disabled: busy || done, style: btnStyle }},
      done ? 'Signed out…' : {_js(label)})
  );
  return {_wrap_cell(comp, 'inner')};"""

    name = ctx.register_helper(comp['id'], 'logout', body)
    return f"React.createElement({name}, null)"


def _emit_sso(comp: dict, ctx: RenderContext) -> str:
    """Fixed built-in federated sign-in button. Bindingless. Resolves the
    provider's CURRENT name from the public /sso/providers list at mount
    (renames in admin propagate without a rebuild; a deleted/disabled
    provider renders a visibly dead "unavailable" button). Click posts
    'conjure:sso-start' to the parent shell, which does the top-level
    redirect to /sso/login?provider=…&return_to=<?next or portal home or
    here> — the sandboxed iframe can't navigate the browser itself.

    Canvas / live preview counterpart (renderSso in wireframe_render.js) is
    pixel-identical but deliberately inert.
    """
    provider_id = comp.get('providerId') or ''
    label = comp.get('label') or ''

    body = f"""  var pvSt = React.useState(null); var provider = pvSt[0]; var setProvider = pvSt[1];
  var ldSt = React.useState(true); var loading = ldSt[0]; var setLoading = ldSt[1];
  React.useEffect(function () {{
    var alive = true;
    if (!{_js(provider_id)}) {{ setLoading(false); return undefined; }}
    fetch('/sso/providers?surface=all').then(function (res) {{
      return res.ok ? res.json() : [];
    }}).then(function (list) {{
      if (!alive) return;
      var hit = null;
      (list || []).forEach(function (p) {{ if (p && p.id === {_js(provider_id)}) hit = p; }});
      setProvider(hit);
      setLoading(false);
    }}).catch(function () {{ if (alive) setLoading(false); }});
    return function () {{ alive = false; }};
  }}, []);
  var available = !!provider;
  var text = {_js(label)} || (provider ? ('Log in with ' + (provider.name || 'SSO'))
    : (loading ? '…' : 'SSO unavailable'));
  var start = function () {{
    if (!available) return;
    window.parent.postMessage({{ type: 'conjure:sso-start', provider: {_js(provider_id)} }}, '*');
  }};
  var btnStyle = {{
    padding: '8px 16px', width: '100%',
    border: 'var(--cj-btn-border, 1.5px solid transparent)',
    background: 'var(--cj-btn-bg, var(--brand-primary))',
    color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
    borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
    cursor: available ? 'pointer' : 'default', opacity: available ? 1 : 0.5,
    fontSize: 13, fontWeight: 600, fontFamily: 'inherit', whiteSpace: 'nowrap',
    overflow: 'hidden', textOverflow: 'ellipsis'
  }};
  var inner = React.createElement('div', {{ style: {{
    height: '100%', boxSizing: 'border-box', overflow: 'hidden',
    display: 'flex', alignItems: 'center'
  }} }},
    React.createElement('button', {{ className: 'cj-btn', type: 'button',
      onClick: start, disabled: !available, style: btnStyle }}, text)
  );
  return {_wrap_cell(comp, 'inner')};"""

    name = ctx.register_helper(comp['id'], 'sso', body)
    return f"React.createElement({name}, null)"


# ── tabs ────────────────────────────────────────────────────────────────────


def _emit_tabs(comp: dict, ctx: RenderContext) -> str:
    """Tabbed UI. Recursive container — inner grid is auto-derived from the
    outer tabs widget's colSpan/rowSpan."""
    gl = comp.get('gridLayout') or {}
    inner_cols = int(gl.get('colSpan', 12))
    inner_rows = max(1, int(gl.get('rowSpan', 6)) - 1)
    tabs = comp.get('tabs') or []
    style = comp.get('tabStyle', 'traditional')
    colors = comp.get('tabColors') or {}

    # Defaults route through --cj-tab-* so a style preset can re-skin tabs
    # (style_presets.js tab/tabSelected/tabContent/tabStrip slots);
    # author-set tabColors stay plain and always win. Mirrors TabsCell in
    # wireframe_render.js.
    content_bg = _js(colors.get('contentBg')) if colors.get('contentBg') else "'var(--cj-tab-content-bg, var(--brand-bg))'"
    tab_unsel_bg = _js(colors.get('tabUnselectedBg')) if colors.get('tabUnselectedBg') else (
        "'var(--cj-tab-bg, transparent)'" if style == 'pills'
        else "'var(--cj-tab-bg, color-mix(in srgb, var(--brand-text-secondary) 8%, transparent 92%))'"
    )
    tab_sel_bg = _js(colors.get('tabSelectedBg')) if colors.get('tabSelectedBg') else "'var(--cj-tab-sel-bg, var(--brand-primary))'"
    # Traditional active tabs match the content pane (that's the point of
    # the traditional shape) unless a preset/author says otherwise.
    if colors.get('tabSelectedBg'):
        tab_sel_bg_traditional = _js(colors['tabSelectedBg'])
    elif colors.get('contentBg'):
        tab_sel_bg_traditional = _js(colors['contentBg'])
    else:
        tab_sel_bg_traditional = "'var(--cj-tab-sel-bg, var(--cj-tab-content-bg, var(--brand-bg)))'"
    text_sel = _js(colors.get('textSelected')) if colors.get('textSelected') else "'var(--cj-tab-sel-text, var(--brand-text))'"
    text_unsel = _js(colors.get('textUnselected')) if colors.get('textUnselected') else "'var(--cj-tab-text, var(--brand-text-secondary))'"
    underline_color = _js(colors.get('underlineColor')) if colors.get('underlineColor') else "'var(--cj-tab-underline, var(--brand-primary))'"

    # Only the active tab's children render. This is safe because each
    # child that needs state is a module-scope React component helper
    # — React mounts/unmounts them cleanly when activeIdx changes. Tabs'
    # own activeIdx state lives in the Tabs widget's render scope (the
    # IIFE here), which is itself wrapped in a cell wrapper — App's
    # hook list doesn't see it because the IIFE returns a single
    # createElement to App's children list. (When this Tabs widget is
    # itself converted to a helper, that becomes structurally cleaner;
    # the current IIFE form works because activeIdx is the only state
    # at this level and it's always called from the same position.)
    tab_panels = []
    for i, t in enumerate(tabs):
        kids = ', '.join(
            _emit_tab_inner_component(c, inner_cols, inner_rows, ctx)
            for c in t.get('components') or []
        )
        tab_panels.append(
            "(activeIdx === " + str(i) + " ? "
            "React.createElement('div', { className: 'cj-tab-content', style: { flex: '1 1 auto', display: 'grid', "
            f"gridTemplateColumns: 'repeat({inner_cols}, 1fr)', "
            f"gridTemplateRows: 'repeat({inner_rows}, 1fr)', minHeight: 0, "
            f"background: {content_bg} "
            "} }, " + (kids or 'null') + ")"
            " : null)"
        )
    panels_js = ', '.join(tab_panels) if tab_panels else 'null'

    # onTabChange trigger dispatch. caller carries activeTabId/Index so
    # the action knows which tab is now showing. Same `caller.cell`
    # convention as other component triggers so authors can animate the
    # tabs container (shadow, glow on switch, etc.).
    cid = comp.get('id') or ''
    tab_change_actions = _triggers_for_event(comp.get('triggers'), 'onTabChange')

    def _tab_change_dispatch_js(idx: int, tab_id: str) -> str:
        """Emit the JS statements to fire onTabChange for a specific tab."""
        if not tab_change_actions:
            return ""
        caller_js = (
            "{ kind: 'tabs', id: " + _js(cid)
            + ", element: event && event.currentTarget"
            + ", cell: document.getElementById('cj-cmp-" + cid + "')"
            + ", activeTabIndex: " + str(idx)
            + ", activeTabId: " + _js(tab_id) + " }"
        )
        return "; " + "; ".join(_emit_action_invocation(a, caller_js) for a in tab_change_actions)

    # Tab strip — buttons. Styling per tabStyle.
    button_renders = []
    for i, t in enumerate(tabs):
        label = t.get('label') or f'Tab {i + 1}'
        # The button is interactive — wrap in its own data-cj-id matching the
        # tab id so the validator traces it. Tab ids are wireframe-declared.
        tid = t.get('id') or f"tab-{i}"
        if style == 'traditional':
            # Only the ACTIVE tab overlaps downward (folder-tab notch);
            # overlap depth is preset-tunable via --cj-tab-overlap.
            btn_style = (
                "padding: '6px 12px', cursor: 'pointer', border: 'var(--cj-tab-border, 1px solid var(--brand-border))', "
                "borderBottom: 'none', borderTopLeftRadius: 6, borderTopRightRadius: 6, "
                "marginBottom: activeIdx === " + str(i) + " ? 'var(--cj-tab-overlap, -1px)' : 0, "
                "background: activeIdx === " + str(i) + f" ? {tab_sel_bg_traditional} : {tab_unsel_bg}, "
                "color: activeIdx === " + str(i) + f" ? {text_sel} : {text_unsel}, "
                "fontWeight: activeIdx === " + str(i) + " ? 600 : 400"
            )
            strip_bottom = "borderBottom: 'var(--cj-tabstrip-border, 1px solid var(--brand-border))'"
        elif style == 'pills':
            btn_style = (
                "padding: '6px 12px', cursor: 'pointer', border: 'var(--cj-tab-border, none)', "
                "borderRadius: 6, "
                f"background: activeIdx === " + str(i) + f" ? {tab_sel_bg} : {tab_unsel_bg}, "
                f"color: activeIdx === " + str(i) + f" ? {text_sel} : {text_unsel}, "
                "fontWeight: activeIdx === " + str(i) + " ? 600 : 400"
            )
            strip_bottom = ""
        else:  # underline
            btn_style = (
                "padding: '6px 12px', cursor: 'pointer', background: 'transparent', border: 'none', "
                "borderBottom: activeIdx === " + str(i) + f" ? '2px solid ' + {underline_color} + '' : 'none', "
                "marginBottom: -1, "
                "color: activeIdx === " + str(i) + f" ? {text_sel} : {text_unsel}, "
                "fontWeight: activeIdx === " + str(i) + " ? 600 : 400"
            )
            strip_bottom = "borderBottom: 'var(--cj-tabstrip-border, 1px solid var(--brand-border))'"
        change_stmts = _tab_change_dispatch_js(i, tid)
        button_renders.append(
            "React.createElement('button', { "
            f"key: {_js(tid)}, "
            f"'data-cj-id': {_js(tid)}, "
            "className: 'cj-tab' + (activeIdx === " + str(i) + " ? ' cj-selected' : ''), "
            "onClick: function (event) { setActiveIdx(" + str(i) + ")" + change_stmts + "; }, "
            f"style: {{ {btn_style} }} "
            f"}}, {_js(label)})"
        )
    buttons_js = ', '.join(button_renders) if button_renders else 'null'

    strip_extra = ', ' + strip_bottom if strip_bottom else ''

    inner_expr = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 } }, "
        f"React.createElement('div', {{ className: 'cj-tabstrip', style: {{ display: 'flex', flexWrap: 'wrap', gap: 4, flex: '0 0 auto'{strip_extra} }} }}, "
        f"{buttons_js}"
        "), "
        f"{panels_js}"
        ")"
    )

    body = f"""  var st = React.useState(0); var activeIdx = st[0]; var setActiveIdx = st[1];
  return {_wrap_cell(comp, inner_expr)};"""

    name = ctx.register_helper(comp['id'], 'tabs', body)
    return f"React.createElement({name}, null)"


def _emit_tab_inner_component(c: dict, inner_cols: int, inner_rows: int, ctx: RenderContext) -> str:
    """A component placed inside a tab's grid. Its gridLayout is relative to
    the tabs widget's inner colSpan × (rowSpan-1) grid; otherwise it renders
    identically to the top-level dispatcher."""
    return _emit_component(c, ctx)


# ── kpi ─────────────────────────────────────────────────────────────────────


def _emit_kpi(comp: dict, ctx: RenderContext) -> str:
    """Large-number tile. Fetches the source, computes the aggregation
    client-side (simple math), formats with prefix/suffix/decimals."""
    src = comp.get('source') or {}
    if not src.get('connectionId') or not src.get('table'):
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound KPI')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)
    mode = comp.get('mode', 'simple')
    metric = comp.get('metric') or ''
    agg = comp.get('aggregation', 'sum')
    metric2 = comp.get('metric2') or ''
    agg2 = comp.get('aggregation2') or 'count'
    prefix = comp.get('prefix') or ''
    suffix = comp.get('suffix') or ''
    decimals = comp.get('decimals')
    label = comp.get('label') or ''

    decimals_js = _js(decimals) if decimals is not None else "null"

    # cj-kpi-value / cj-kpi-label classes + --cj-* fallbacks are the
    # style-preset hooks. Mirrors KpiCell in wireframe_render.js.
    label_el = (
        f"React.createElement('div', {{ className: 'cj-kpi-label', style: {{ marginTop: 4, fontSize: 12, color: 'var(--cj-kpi-label-color, var(--brand-text-secondary))' }} }}, {_js(label)})"
        if label else "null"
    )

    loading_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, '…')"
    error_el = "React.createElement('div', { style: { padding: 12, color: '#b00' } }, s.error)"
    content_el = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: 12 } }, "
        "React.createElement('div', { className: 'cj-kpi-value', style: { fontSize: 36, fontWeight: 700, fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))', color: 'var(--cj-kpi-value-color, var(--brand-text))' } }, format(v)), "
        f"{label_el})"
    )
    inner_expr = f"(s.loading ? {loading_el} : s.error ? {error_el} : {content_el})"

    body = f"""  var st = React.useState({{ rows: [], loading: true, error: null }});
  var s = st[0]; var setS = st[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setS({{ rows: rows || [], loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);
  var aggregate = function (rows, field, op) {{
    if (op === 'count') return rows.length;
    if (op === 'distinctCount') {{ var seen = {{}}; rows.forEach(function (r) {{ seen[r[field]] = true; }}); return Object.keys(seen).length; }}
    var vals = rows.map(function (r) {{ return Number(r[field]); }}).filter(function (v) {{ return !isNaN(v); }});
    if (vals.length === 0) return 0;
    if (op === 'sum') return vals.reduce(function (a, b) {{ return a + b; }}, 0);
    if (op === 'avg') return vals.reduce(function (a, b) {{ return a + b; }}, 0) / vals.length;
    if (op === 'min') return Math.min.apply(null, vals);
    if (op === 'max') return Math.max.apply(null, vals);
    if (op === 'median') {{ var sorted = vals.slice().sort(function (a, b) {{ return a - b; }}); var mid = Math.floor(sorted.length / 2); return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2; }}
    return 0;
  }};
  var format = function (n) {{
    var d = {decimals_js};
    var mode = {_js(mode)};
    if (d == null) d = (mode === 'simple') ? 0 : (mode === 'ratio') ? 2 : 1;
    if (mode === 'percentOfTotal' || mode === 'percentChange') n = n * 100;
    var fixed = (typeof n === 'number' && isFinite(n)) ? n.toFixed(d) : '—';
    var parts = fixed.split('.');
    parts[0] = parts[0].replace(/\\B(?=(\\d{{3}})+(?!\\d))/g, ',');
    fixed = parts.join('.');
    var auto_suffix = (mode === 'percentOfTotal' || mode === 'percentChange') ? '%' : '';
    return {_js(prefix)} + fixed + (auto_suffix || {_js(suffix)});
  }};
  {_cj_filter_subscribe_block(f"{schema}.{table}")}
  {_cj_scope_block(conn, f"{schema}.{table}", ctx)}
  var visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes);
  var v = 0;
  var m = {_js(mode)};
  if (!s.loading && !s.error) {{
    if (m === 'simple') v = aggregate(visibleRows, {_js(metric)}, {_js(agg)});
    else if (m === 'ratio' || m === 'percentOfTotal') {{
      var num = aggregate(visibleRows, {_js(metric)}, {_js(agg)});
      var denom = aggregate(visibleRows, {_js(metric2 or metric)}, {_js(agg2)});
      v = denom !== 0 ? num / denom : 0;
    }}
  }}
  return {_wrap_cell(comp, _cj_scope_blank_wrap(inner_expr))};"""

    name = ctx.register_helper(comp['id'], 'kpi', body)
    return f"React.createElement({name}, null)"


# ── chart ───────────────────────────────────────────────────────────────────


def _emit_chart(comp: dict, ctx: RenderContext) -> str:
    """Recharts-backed chart. Fetches source, aggregates per xAxis, renders
    the configured chartType inside ResponsiveContainer."""
    src = comp.get('source') or {}
    if not src.get('connectionId') or not src.get('table'):
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound chart')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)
    ct = comp.get('chartType', 'bar')
    x = comp.get('xAxis') or ''
    y = comp.get('yAxis') or ''
    agg = comp.get('aggregation', 'sum')
    series_field = comp.get('seriesField')
    stack_mode = comp.get('stackMode', 'none')
    show_legend = bool(comp.get('showLegend', True))
    show_values = bool(comp.get('showValues', False))
    show_grid = bool(comp.get('showGrid', True))
    sort_by = comp.get('sortBy', 'none')
    sort_dir = comp.get('sortDir', 'desc')
    limit_val = comp.get('limit')
    title = comp.get('title') or ''

    title_el = (
        f"React.createElement('h3', {{ style: {{ margin: '0 0 8px 0', fontFamily: 'var(--brand-font-heading)' }} }}, {_js(title)})"
        if title else "null"
    )
    loading_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Loading chart…')"
    error_el = "React.createElement('div', { style: { padding: 12, color: '#b00' } }, s.error)"
    no_lib_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Chart library not loaded.')"
    content_el = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column' } }, "
        f"{title_el}, "
        "React.createElement('div', { style: { flex: 1, minHeight: 0 } }, "
        "React.createElement(window.Recharts.ResponsiveContainer, { width: '100%', height: '100%' }, chart())"
        "))"
    )
    inner_expr = (
        f"(s.loading ? {loading_el} : s.error ? {error_el} : !window.Recharts ? {no_lib_el} : {content_el})"
    )

    body = f"""  var st = React.useState({{ rows: [], loading: true, error: null }});
  var s = st[0]; var setS = st[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setS({{ rows: rows || [], loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);
  var R = window.Recharts || {{}};
  var agg_fn = function (values, op) {{
    if (op === 'count') return values.length;
    if (op === 'distinctCount') {{ var seen = {{}}; values.forEach(function (v) {{ seen[v] = true; }}); return Object.keys(seen).length; }}
    var nums = values.map(Number).filter(function (v) {{ return !isNaN(v); }});
    if (!nums.length) return 0;
    if (op === 'sum') return nums.reduce(function (a, b) {{ return a + b; }}, 0);
    if (op === 'avg') return nums.reduce(function (a, b) {{ return a + b; }}, 0) / nums.length;
    if (op === 'min') return Math.min.apply(null, nums);
    if (op === 'max') return Math.max.apply(null, nums);
    return 0;
  }};
  {_cj_filter_subscribe_block(f"{schema}.{table}")}
  {_cj_scope_block(conn, f"{schema}.{table}", ctx)}
  var visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes);
  var groups = {{}};
  var seriesKeys = {{}};
  visibleRows.forEach(function (r) {{
    var k = r[{_js(x)}];
    var sk = {_js(series_field) if series_field else 'null'} ? r[{_js(series_field) if series_field else "''"}] : '__main__';
    seriesKeys[sk] = true;
    groups[k] = groups[k] || {{ __x: k }};
    groups[k][sk] = (groups[k][sk] || []).concat([r[{_js(y)}]]);
  }});
  var keys = Object.keys(seriesKeys);
  var data = Object.keys(groups).map(function (k) {{
    var row = {{ __x: groups[k].__x }};
    keys.forEach(function (sk) {{ row[sk] = agg_fn(groups[k][sk] || [], {_js(agg)}); }});
    return row;
  }});
  var sortBy = {_js(sort_by)};
  var sortDir = {_js(sort_dir)};
  if (sortBy !== 'none') {{
    var dir = sortDir === 'asc' ? 1 : -1;
    data.sort(function (a, b) {{
      if (sortBy === 'xAxis') {{
        return String(a.__x == null ? '' : a.__x).localeCompare(String(b.__x == null ? '' : b.__x)) * dir;
      }}
      var av = keys.reduce(function (sum, sk) {{ return sum + (Number(a[sk]) || 0); }}, 0);
      var bv = keys.reduce(function (sum, sk) {{ return sum + (Number(b[sk]) || 0); }}, 0);
      return (av - bv) * dir;
    }});
  }}
  var _limit = {_js(limit_val)};
  if (_limit && _limit > 0 && data.length > _limit) {{ data = data.slice(0, _limit); }}
  var palette = ['var(--brand-primary)', '#6b7280', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6'];
  var ct = {_js(ct)};
  var chart = function () {{
    if (ct === 'pie' || ct === 'donut') {{
      return React.createElement(R.PieChart, null,
        React.createElement(R.Pie, {{ data: data, dataKey: keys[0], nameKey: '__x', cx: '50%', cy: '50%', outerRadius: '80%', innerRadius: ct === 'donut' ? '45%' : 0, label: {_js(show_values)} }},
          data.map(function (_, i) {{ return React.createElement(R.Cell, {{ key: i, fill: palette[i % palette.length] }}); }})
        ),
        React.createElement(R.Tooltip, null),
        {_js(show_legend)} ? React.createElement(R.Legend, {{ wrapperStyle: {{ maxHeight: 96, overflowY: 'auto' }} }}) : null
      );
    }}
    if (ct === 'scatter') {{
      return React.createElement(R.ScatterChart, null,
        {_js(show_grid)} ? React.createElement(R.CartesianGrid, null) : null,
        React.createElement(R.XAxis, {{ dataKey: {_js(x)}, type: 'number' }}),
        React.createElement(R.YAxis, {{ dataKey: {_js(y)}, type: 'number' }}),
        React.createElement(R.Tooltip, null),
        React.createElement(R.Scatter, {{ data: visibleRows, fill: palette[0] }})
      );
    }}
    var Outer = (ct === 'bar' || ct === 'horizontalBar') ? R.BarChart : (ct === 'line') ? R.LineChart : R.AreaChart;
    var Series = (ct === 'bar' || ct === 'horizontalBar') ? R.Bar : (ct === 'line') ? R.Line : R.Area;
    return React.createElement(Outer, {{ data: data, layout: ct === 'horizontalBar' ? 'vertical' : 'horizontal' }},
      {_js(show_grid)} ? React.createElement(R.CartesianGrid, null) : null,
      React.createElement(R.XAxis, ct === 'horizontalBar' ? {{ type: 'number' }} : {{ dataKey: '__x' }}),
      React.createElement(R.YAxis, ct === 'horizontalBar' ? {{ type: 'category', dataKey: '__x' }} : null),
      React.createElement(R.Tooltip, null),
      {_js(show_legend)} && keys.length > 1 ? React.createElement(R.Legend, null) : null,
      keys.map(function (sk, i) {{
        return React.createElement(Series, {{ key: sk, dataKey: sk, name: sk === '__main__' ? {_js(y or 'value')} : sk, fill: palette[i % palette.length], stroke: palette[i % palette.length], stackId: {_js(stack_mode == 'stacked')} ? 'stack' : undefined }});
      }})
    );
  }};
  return {_wrap_cell(comp, _cj_scope_blank_wrap(inner_expr))};"""

    name = ctx.register_helper(comp['id'], 'chart', body)
    return f"React.createElement({name}, null)"


# ── cardGrid ────────────────────────────────────────────────────────────────


def _emit_card_grid(comp: dict, ctx: RenderContext) -> str:
    """Grid of cards. Title from titleField, body from bodyFields, optional
    thumbnail from imageField. Auto-fit columns reflow with cell width."""
    src = comp.get('source') or {}
    if not src.get('connectionId') or not src.get('table'):
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound card grid')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)
    qualified = f"{schema}.{table}"
    rid = _row_id_expr('row', ctx.key_cols(conn, qualified))
    title_field = comp.get('titleField') or ''
    body_fields = comp.get('bodyFields') or []
    image_field = comp.get('imageField')
    row_action = comp.get('rowAction') or 'detail'
    row_action_target = comp.get('rowActionTarget') or ''
    title = comp.get('title') or ''

    card_click_triggers = _triggers_for_event(comp.get('triggers'), 'onCardClick')
    on_click = _emit_row_click_handler(
        qualified, row_action, row_action_target, schema, table,
        table_id=comp.get('id') or '',
        row_click_triggers=card_click_triggers,
        caller_kind='cardGrid',
        rid=rid,
    )

    title_el = (
        f"React.createElement('h3', {{ className: 'cj-widget-title', style: {{ margin: '0 0 8px 0' }} }}, {_js(title)})"
        if title else "null"
    )
    img_field_js = _js(image_field) if image_field else 'null'
    img_field_str = _js(image_field) if image_field else "''"
    loading_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Loading…')"
    error_el = "React.createElement('div', { style: { padding: 12, color: '#b00' } }, s.error)"
    # cj-card / cj-selected / cj-card-name / cj-card-sub classes + the
    # --cj-card-* fallbacks are the style-preset hooks. Mirrors
    # CardGridCell in wireframe_render.js.
    content_el = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column' } }, "
        f"{title_el}, "
        "React.createElement('div', { className: 'cj-scroll', style: { flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12, padding: 4 } }, "
        "visibleRows.map(function (row) { "
        f"return React.createElement('div', {{ key: {rid}, className: 'cj-card' + (selectedRowId === {rid} ? ' cj-selected' : ''), onClick: function (event) {{ setSelectedRowId({rid}); var __h = {on_click}; if (__h) __h(event); }}, style: {{ background: 'var(--cj-card-bg, var(--brand-surface))', border: 'var(--cj-card-border, 1px solid var(--brand-border))', borderRadius: 'var(--cj-card-radius, var(--brand-radius, 6px))', padding: 12, cursor: {_js('pointer' if row_action != 'none' else 'default')}, display: 'flex', flexDirection: 'column', gap: 6 }} }}, "
        f"{img_field_js} && row[{img_field_str}] ? React.createElement('img', {{ src: row[{img_field_str}], style: {{ width: '100%', height: 100, objectFit: 'cover', borderRadius: 4 }} }}) : null, "
        f"React.createElement('div', {{ className: 'cj-card-name', style: {{ fontWeight: 600 }} }}, String(row[{_js(title_field)}] || '')), "
        "bodyFields.map(function (f) { return React.createElement('div', { key: f, className: 'cj-card-sub', style: { fontSize: 13, color: 'var(--cj-card-sub-color, var(--brand-text-secondary))' } }, String(row[f] || '')); })"
        "); })"
        "))"
    )
    inner_expr = f"(s.loading ? {loading_el} : s.error ? {error_el} : {content_el})"

    body = f"""  var st = React.useState({{ rows: [], loading: true, error: null }});
  var s = st[0]; var setS = st[1];
  // Card highlight — derived from the page-wide selection store (not just
  // local clicks), same as the table's row highlight. Mirrors
  // CardGridCell in wireframe_render.js.
  var selState = React.useState(null);
  var selectedRowId = selState[0]; var setSelectedRowId = selState[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    // Read current selection at mount — row-click navigation can remount
    // this component, and subscribe() only reports FUTURE changes.
    var cur = window.Conjure.selection.get({_js(qualified)}, null);
    if (cur) setSelectedRowId(cur.id);
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (t !== {_js(qualified)} || slot !== 'primary') return;
      setSelectedRowId(next ? next.id : null);
    }});
  }}, []);
  {_cj_refresh_subscribe_block(qualified)}
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setS({{ rows: rows || [], loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, [reloadNonce]);
  {_cj_filter_subscribe_block(qualified)}
  {_cj_scope_block(conn, qualified, ctx)}
  var visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes);
  var bodyFields = {_js(body_fields)};
  return {_wrap_cell(comp, _cj_scope_blank_wrap(inner_expr))};"""

    name = ctx.register_helper(comp['id'], 'cardGrid', body)
    return f"React.createElement({name}, null)"


# ── kanban ──────────────────────────────────────────────────────────────────


def _emit_kanban(comp: dict, ctx: RenderContext) -> str:
    """Column board grouped by groupBy field. Cards show titleField +
    bodyFields. Click follows rowAction. Includes a + Add item button per
    column.

    Columns come from one of two places:
    - Legacy (no columnsSource): the distinct groupBy values present in
      the visible rows. Empty columns can't exist by construction.
    - columnsSource: the ROWS of a related table define the column set
      (label = columnsLabelField, key matched against card groupBy via
      columnsKeyField, ordered by columnsOrderField or label). Empty
      columns render; cards matching no column collect in a trailing '—'
      column so data is never hidden. The columns table is hub-scoped
      like any data widget (per-project status sets work).
    """
    src = comp.get('source') or {}
    if not src.get('connectionId') or not src.get('table'):
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound kanban')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)
    qualified = f"{schema}.{table}"
    rid = _row_id_expr('row', ctx.key_cols(conn, qualified))
    rid_r = _row_id_expr('r', ctx.key_cols(conn, qualified))
    group_by = comp.get('groupBy') or ''
    title_field = comp.get('titleField') or ''
    body_fields = comp.get('bodyFields') or []
    row_action = comp.get('rowAction') or 'detail'
    row_action_target = comp.get('rowActionTarget') or ''
    title = comp.get('title') or ''

    cols_src = comp.get('columnsSource') or {}
    has_cols_source = bool(cols_src.get('connectionId') and cols_src.get('table')
                           and comp.get('columnsLabelField') and comp.get('columnsKeyField'))
    cols_conn = cols_schema = cols_table = ''
    cols_qualified = ''
    if has_cols_source:
        cols_conn, cols_schema, cols_table = _qualified_split(cols_src)
        cols_qualified = f"{cols_schema}.{cols_table}"

    card_click_triggers = _triggers_for_event(comp.get('triggers'), 'onCardClick')
    on_click = _emit_row_click_handler(
        qualified, row_action, row_action_target, schema, table,
        table_id=comp.get('id') or '',
        row_click_triggers=card_click_triggers,
        caller_kind='kanban',
        rid=rid,
    )

    # Drag & drop config. Cross-column moves write the card's groupBy —
    # available whenever groupBy is a direct column (writes can't traverse
    # joins). Within-column reorder needs cardOrderField; without it,
    # same-column drops are no-ops rather than a reorder that silently
    # doesn't persist. Mirrors KanbanCell in wireframe_render.js.
    order_field = comp.get('cardOrderField') or ''
    can_drag = bool(group_by) and '.' not in group_by
    add_action = comp.get('addAction') or 'quick'
    add_target = comp.get('addActionTarget') or ''
    move_actions = _triggers_for_event(comp.get('triggers'), 'onCardMove')
    _cid = comp.get('id') or ''
    _move_caller_js = (
        "{ kind: 'kanban', id: " + _js(_cid)
        + ", cell: document.getElementById('cj-cmp-" + _cid + "')"
        + ", row: Object.assign({}, moving, movePatch)"
        + ", fromColumn: fromColKey, toColumn: col.k }"
    )
    move_dispatch = ""
    if move_actions:
        _stmts = "; ".join(_emit_action_invocation(a, _move_caller_js) for a in move_actions)
        move_dispatch = f"(function () {{ var event = null; {_stmts}; }})();"

    title_el = (
        f"React.createElement('h3', {{ style: {{ margin: '0 0 8px 0', flex: 'none' }} }}, {_js(title)})"
        if title else "null"
    )
    loading_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Loading…')"
    error_el = "React.createElement('div', { style: { padding: 12, color: '#b00' } }, s.error)"
    card_cursor = "'grab'" if can_drag else _js('pointer' if row_action != 'none' else 'default')
    # A real drag suppresses the click that follows pointerup — wrap the
    # shared row-click handler rather than teaching it about kanban DnD.
    guarded_click = (
        f"function (event) {{ if (suppressClickRef.current) return; return ({on_click})(event); }}"
    )
    content_el = (
        f"React.createElement('div', {{ 'data-cj-kb': {_js(comp.get('id') or '')}, style: {{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0, overflow: 'hidden' }} }}, "
        f"{title_el}, "
        "React.createElement('div', { className: 'cj-scroll', style: { flex: 1, minHeight: 0, display: 'flex', flexDirection: 'row', gap: 12, overflowX: 'auto', padding: 4 } }, "
        "cols.map(function (col) { "
        "var cards = groups[col.k] || []; "
        "var isDropCol = dragId != null && dropAt && dropAt.col === col.k && col.k !== '—'; "
        "var indicator = function (key) { return React.createElement('div', { key: '__drop-' + key, style: { height: 3, borderRadius: 2, background: 'var(--brand-primary)', flex: 'none' } }); }; "
        "var cardEls = []; "
        "cards.forEach(function (row, i) { "
        "if (isDropCol && dropAt.idx === i) cardEls.push(indicator(i)); "
        f"cardEls.push(React.createElement('div', {{ key: {rid}, onClick: {guarded_click}, onPointerDown: cardPointerDown(row), onContextMenu: cardContextMenu(row, col.k), 'data-cj-kb-card': '', 'data-cj-kb-idx': i, style: {{ padding: 8, background: 'var(--brand-surface)', borderRadius: 4, opacity: dragId != null && String(dragId) === String({rid}) ? 0.4 : 1, userSelect: {_js('none') if can_drag else 'undefined'}, cursor: {card_cursor} }} }}, "
        f"React.createElement('div', {{ style: {{ fontWeight: 600 }} }}, String(row[{_js(title_field)}] || '')), "
        "bodyFields.map(function (f) { return React.createElement('div', { key: f, style: { fontSize: 12, color: 'var(--brand-text-secondary)' } }, String(row[f] || '')); })"
        ")); "
        "}); "
        "if (isDropCol && dropAt.idx >= cards.length) cardEls.push(indicator('end')); "
        "return React.createElement('div', { key: col.k, 'data-cj-kb-col': col.k, style: { minWidth: 240, display: 'flex', flexDirection: 'column', minHeight: 0, background: 'var(--brand-bg)', border: isDropCol ? '1px solid var(--brand-primary)' : '1px solid var(--brand-border)', borderRadius: 'var(--brand-radius, 6px)' } }, "
        "React.createElement('div', { style: { flex: 'none', padding: 8, fontWeight: 600, borderBottom: '1px solid var(--brand-border)' } }, col.label + ' (' + cards.length + ')'), "
        "React.createElement('div', { className: 'cj-scroll', style: { flex: 1, minHeight: 0, overflowY: 'auto', padding: 6, display: 'flex', flexDirection: 'column', gap: 6 } }, cardEls), "
        "React.createElement('div', { style: { flex: 'none', padding: 6, borderTop: '1px solid var(--brand-border)' } }, "
        + ("null"
           if add_action == 'none' else
           "col.k === '—' ? null : React.createElement('button', { onClick: addClick(col.raw, cards.length), style: { width: '100%', padding: '6px 8px', background: 'transparent', border: '1px dashed var(--brand-text-secondary)', borderRadius: 4, cursor: 'pointer', color: 'var(--brand-text-secondary)' } }, '+ Add item')")
        + ")"
        "); })"
        "), "
        "_cjRenderCtxMenu()"
        ")"
    )
    inner_expr = f"(loading ? {loading_el} : s.error ? {error_el} : {content_el})"

    # Hub-selection scopes. The kanban is the one widget with TWO scoped
    # tables (rows + columns), so it emits a union subscription instead of
    # the shared _cj_scope_block: one selection-state map covering every
    # hub either table joins to, then per-table scope arrays derived from
    # it. Ambiguity and zero-join rules match _scope_defs_for.
    row_scope_defs = _scope_defs_for(conn, qualified, ctx)
    col_scope_defs = (
        _scope_defs_for(cols_conn, cols_qualified, ctx) if has_cols_source else []
    )
    hub_defs: list[dict] = []
    _seen_hubs: set[str] = set()
    for d in row_scope_defs + col_scope_defs:
        if d['hub'] not in _seen_hubs:
            _seen_hubs.add(d['hub'])
            hub_defs.append({'hub': d['hub'], 'empty': d['empty'], 'label': d['label'], 'msg': d['msg']})
    if hub_defs:
        scope_block = f"""var _cjHubDefs = {_js(hub_defs)};
  var _cjRowScopeDefs = {_js(row_scope_defs)};
  var _cjColScopeDefs = {_js(col_scope_defs)};
  var scst = React.useState({{}}); var _cjScopeSel = scst[0]; var _setCjScopeSel = scst[1];
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    var init = {{}};
    _cjHubDefs.forEach(function (d) {{
      var cur = window.Conjure.selection.get(d.hub, null);
      if (cur) init[d.hub] = cur;
    }});
    if (Object.keys(init).length) {{
      _setCjScopeSel(function (p) {{ return Object.assign({{}}, p, init); }});
    }}
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (slot !== 'primary') return;
      var hit = _cjHubDefs.some(function (d) {{ return d.hub === t; }});
      if (!hit) return;
      _setCjScopeSel(function (p) {{ var n = Object.assign({{}}, p); n[t] = next; return n; }});
    }});
  }}, []);
  var _cjMapScope = function (d) {{ return {{ fk: d.fk, sel: _cjScopeSel[d.hub] || null, empty: d.empty, hub: d.hub, label: d.label }}; }};
  var _cjScopes = _cjRowScopeDefs.map(_cjMapScope);
  var _cjColScopes = _cjColScopeDefs.map(_cjMapScope);
  var _cjScopeBlankLabel = '';
  var _cjScopeBlank = _cjHubDefs.some(function (d) {{
    if (d.empty === 'none' && !_cjScopeSel[d.hub]) {{ _cjScopeBlankLabel = _cjScopeBlankLabel || d.msg; return true; }}
    return false;
  }});"""
    else:
        scope_block = (
            "var _cjScopes = []; var _cjColScopes = []; "
            "var _cjScopeBlank = false; var _cjScopeBlankLabel = '';"
        )

    if has_cols_source:
        cols_fetch_block = f"""var cst = React.useState({{ rows: [], loading: true, error: null }});
  var colSt = cst[0]; var setColSt = cst[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(cols_conn)} + '/' + {_js(cols_schema)} + '/' + {_js(cols_table)})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setColSt({{ rows: rows || [], loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setColSt({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);"""
        cols_build_block = f"""var _colKey = {_js(comp.get('columnsKeyField') or '')};
  var _colLabel = {_js(comp.get('columnsLabelField') or '')};
  var _colOrder = {_js(comp.get('columnsOrderField') or '')};
  var _visCols = _cjApplyScope(colSt.rows, _cjColScopes).slice();
  _visCols.sort(function (a, b) {{
    if (_colOrder) {{
      var av = a[_colOrder], bv = b[_colOrder];
      var an = Number(av), bn = Number(bv);
      if (!isNaN(an) && !isNaN(bn)) return an - bn;
      return String(av == null ? '' : av).localeCompare(String(bv == null ? '' : bv));
    }}
    return String(a[_colLabel] == null ? '' : a[_colLabel]).localeCompare(String(b[_colLabel] == null ? '' : b[_colLabel]));
  }});
  var cols = _visCols.map(function (r) {{
    return {{ k: String(r[_colKey]), raw: r[_colKey], label: String(r[_colLabel] == null ? '' : r[_colLabel]) }};
  }});
  var _known = {{}};
  cols.forEach(function (c) {{ _known[c.k] = true; }});
  var groups = {{}};
  visibleRows.forEach(function (r) {{
    var k = String(r[groupBy] == null ? '' : r[groupBy]);
    if (!_known[k]) k = '—';
    (groups[k] = groups[k] || []).push(r);
  }});
  if (groups['—'] && groups['—'].length) {{ cols = cols.concat([{{ k: '—', raw: null, label: '—' }}]); }}
  var loading = s.loading || colSt.loading;"""
    else:
        cols_fetch_block = ""
        cols_build_block = """var groups = {};
  visibleRows.forEach(function (r) { var k = String(r[groupBy] == null || r[groupBy] === '' ? '—' : r[groupBy]); (groups[k] = groups[k] || []).push(r); });
  var cols = Object.keys(groups).map(function (k) { return { k: k, raw: k, label: k }; });
  var loading = s.loading;"""

    body = f"""  var st = React.useState({{ rows: [], loading: true, error: null }});
  var s = st[0]; var setS = st[1];
  var nSt = React.useState(0); var reloadNonce = nSt[0]; var setReloadNonce = nSt[1];
  var cmSt = React.useState(null); var ctxMenu = cmSt[0]; var setCtxMenu = cmSt[1];
  var _cjToast = function (msg) {{
    if (window.Conjure && window.Conjure.toast) window.Conjure.toast(msg, 'error');
    else console.error(msg);
  }};
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) {{ setS({{ rows: rows || [], loading: false, error: null }}); setPatches({{}}); }} }})
      .catch(function (e) {{ if (!cancelled) setS({{ rows: [], loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, [reloadNonce]);
  {_cj_refresh_subscribe_block(qualified, declare_nonce=False)}
  {cols_fetch_block}
  {_cj_filter_subscribe_block(qualified)}
  {scope_block}
  // DnD state: dragged row id, drop slot {{col, idx}}, optimistic patches
  // ({{rowId: {{field: value}}}}) layered over rows until the server
  // confirms (reverted + toasted on failure). Mirrors KanbanCell.
  var dgSt = React.useState(null); var dragId = dgSt[0]; var setDragId = dgSt[1];
  var dpSt = React.useState(null); var dropAt = dpSt[0]; var setDropAt = dpSt[1];
  var pSt = React.useState({{}}); var patches = pSt[0]; var setPatches = pSt[1];
  // Refs are the authoritative DnD state — the pointer handlers are
  // window-level listeners created at pointerdown, so React state would
  // be stale inside them. State copies drive visuals only. Mirrors
  // KanbanCell in wireframe_render.js.
  var dragIdRef = React.useRef(null);
  var dropRef = React.useRef(null);
  var suppressClickRef = React.useRef(false);
  var canDrag = {_js(can_drag)};
  var orderField = {_js(order_field)};
  var visibleRows = _cjApplyScope(_cjApplyFilters(s.rows, filters), _cjScopes);
  visibleRows = visibleRows.map(function (r) {{
    return patches[{rid_r}] ? Object.assign({{}}, r, patches[{rid_r}]) : r;
  }});
  var bodyFields = {_js(body_fields)};
  var groupBy = {_js(group_by)};
  {cols_build_block}
  if (orderField) {{
    Object.keys(groups).forEach(function (k) {{
      groups[k].sort(function (a, b) {{
        var an = Number(a[orderField]), bn = Number(b[orderField]);
        if (!isNaN(an) && !isNaN(bn)) return an - bn;
        return String(a[orderField] == null ? '' : a[orderField]).localeCompare(String(b[orderField] == null ? '' : b[orderField]));
      }});
    }});
  }}
  // Pointer-based drag — NOT HTML5 DnD: the built-page iframe is
  // sandboxed without allow-same-origin, where Chrome's native drag
  // events are unreliable. Drag arms after 5px of movement so plain
  // clicks pass through; a real drag suppresses the click after
  // pointerup. Mirrors cardPointerDown/performDrop in KanbanCell.
  var setDrop = function (next) {{ dropRef.current = next; setDropAt(next); }};
  var cardPointerDown = function (row) {{
    return function (e) {{
      if (!canDrag) return;
      if (e.button != null && e.button !== 0) return;
      var startX = e.clientX, startY = e.clientY;
      var active = false;
      var cardEl = e.currentTarget;
      var kbRoot = cardEl.closest ? cardEl.closest('[data-cj-kb]') : null;
      // Floating ghost — a clone of the card that follows the cursor.
      // We own the drag (pointer events), so there's no native drag
      // image; this is its replacement. Mirrors KanbanCell.
      var ghost = null;
      var grabX = 0, grabY = 0;
      var makeGhost = function () {{
        var r = cardEl.getBoundingClientRect();
        grabX = startX - r.left; grabY = startY - r.top;
        ghost = cardEl.cloneNode(true);
        ghost.style.position = 'fixed';
        ghost.style.left = r.left + 'px';
        ghost.style.top = r.top + 'px';
        ghost.style.width = r.width + 'px';
        ghost.style.margin = '0';
        ghost.style.pointerEvents = 'none';
        ghost.style.opacity = '0.85';
        ghost.style.zIndex = '9999';
        ghost.style.boxShadow = '0 8px 24px rgba(0,0,0,0.3)';
        document.body.appendChild(ghost);
      }};
      var killGhost = function () {{
        if (ghost && ghost.parentNode) ghost.parentNode.removeChild(ghost);
        ghost = null;
      }};
      var hitTest = function (ev) {{
        var el = document.elementFromPoint(ev.clientX, ev.clientY);
        if (!el || !el.closest) return null;
        var colEl = el.closest('[data-cj-kb-col]');
        if (!colEl || (kbRoot && !kbRoot.contains(colEl))) return null;
        var colK = colEl.getAttribute('data-cj-kb-col');
        if (colK === '—') return null;
        var cardEl = el.closest('[data-cj-kb-card]');
        var idx;
        if (cardEl && colEl.contains(cardEl)) {{
          var i = parseInt(cardEl.getAttribute('data-cj-kb-idx'), 10) || 0;
          var rect = cardEl.getBoundingClientRect();
          idx = (ev.clientY - rect.top) < rect.height / 2 ? i : i + 1;
        }} else {{
          idx = colEl.querySelectorAll('[data-cj-kb-card]').length;
        }}
        return {{ col: colK, idx: idx }};
      }};
      var onMove = function (ev) {{
        if (!active) {{
          var dx = ev.clientX - startX, dy = ev.clientY - startY;
          if (dx * dx + dy * dy < 25) return;
          active = true;
          dragIdRef.current = {rid};
          setDragId({rid});
          makeGhost();
        }}
        ev.preventDefault();
        if (ghost) {{
          ghost.style.left = (ev.clientX - grabX) + 'px';
          ghost.style.top = (ev.clientY - grabY) + 'px';
        }}
        var slot = hitTest(ev);
        var cur = dropRef.current;
        if (!slot) {{ if (cur) setDrop(null); return; }}
        if (!cur || cur.col !== slot.col || cur.idx !== slot.idx) setDrop(slot);
      }};
      var onUp = function () {{
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        killGhost();
        if (!active) return;
        suppressClickRef.current = true;
        setTimeout(function () {{ suppressClickRef.current = false; }}, 0);
        var at = dropRef.current;
        var id = dragIdRef.current;
        dragIdRef.current = null;
        setDragId(null);
        setDrop(null);
        if (at != null && id != null) performDrop(id, at);
      }};
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    }};
  }};
  var performDrop = function (id, at) {{
      var col = null;
      cols.forEach(function (c) {{ if (c.k === at.col) col = c; }});
      if (col == null || col.k === '—') return;
      var moving = null; var fromColKey = null; var origIdx = -1;
      cols.forEach(function (c) {{
        (groups[c.k] || []).forEach(function (r, i) {{
          if (String({rid_r}) === String(id)) {{ moving = r; fromColKey = c.k; origIdx = i; }}
        }});
      }});
      if (!moving) return;
      var sameCol = fromColKey === col.k;
      if (sameCol && !orderField) return;
      var target = (groups[col.k] || []).filter(function (r) {{ return String({rid_r}) !== String(id); }});
      var idx = at.idx;
      if (sameCol && origIdx >= 0 && origIdx < idx) idx = idx - 1;
      idx = Math.max(0, Math.min(idx, target.length));
      if (sameCol && idx === origIdx) return;
      target.splice(idx, 0, moving);
      var movePatch = {{}};
      if (!sameCol) movePatch[groupBy] = col.raw;
      var updates = [];
      if (orderField) {{
        // Renumber the target column 1..n; PATCH only what changed.
        target.forEach(function (r, i) {{
          var want = i + 1;
          var patch = String({rid_r}) === String(id) ? Object.assign({{}}, movePatch) : {{}};
          if (Number(r[orderField]) !== want) patch[orderField] = want;
          if (Object.keys(patch).length) updates.push({{ id: {rid_r}, patch: patch }});
        }});
      }} else if (Object.keys(movePatch).length) {{
        updates.push({{ id: id, patch: movePatch }});
      }}
      if (!updates.length) return;
      setPatches(function (p) {{
        var n = Object.assign({{}}, p);
        updates.forEach(function (u) {{ n[u.id] = Object.assign({{}}, n[u.id] || {{}}, u.patch); }});
        return n;
      }});
      var chain = Promise.resolve();
      updates.forEach(function (u) {{
        chain = chain.then(function () {{
          return fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '/' + encodeURIComponent(u.id), {{
            method: 'PATCH',
            headers: {{ 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }},
            body: JSON.stringify(u.patch)
          }}).then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); }});
        }});
      }});
      chain.then(function () {{
        {move_dispatch}
      }}).catch(function (err) {{
        setPatches(function (p) {{
          var n = Object.assign({{}}, p);
          updates.forEach(function (u) {{ delete n[u.id]; }});
          return n;
        }});
        if (window.Conjure && window.Conjure.toast) window.Conjure.toast('Move failed: ' + err.message, 'error');
        else console.error('Kanban move failed', err);
      }});
  }};
  var addClick = function (colValue, count) {{
    return function () {{
      var seed = {{}}; seed[groupBy] = colValue;
      // Adding while hub-scoped seeds the FK too — a task added to a
      // project-filtered board belongs to that project.
      _cjScopes.forEach(function (sc) {{ if (sc.sel) seed[sc.fk] = sc.sel.id; }});
      // New card lands at the bottom of its column.
      if (orderField) seed[orderField] = (count || 0) + 1;
      if ({_js(add_action)} === 'openModal' && {_js(add_target)}) {{
        // The modal (a create-mode Detail) does the real add; the seed
        // rides along as modal context.
        window.dispatchEvent(new CustomEvent('cj-open-modal', {{ detail: {{ id: {_js(add_target)}, context: seed }} }}));
        return;
      }}
      fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)}, {{
        method: 'POST', headers: {{ 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }},
        body: JSON.stringify(seed)
      }}).then(function (r) {{
        if (!r.ok) throw new Error('HTTP ' + r.status + (r.status >= 500 ? ' (the table may require fields quick-add can’t provide — use an Add modal)' : ''));
        setReloadNonce(function (n) {{ return n + 1; }});
      }}).catch(function (e) {{ _cjToast('Add failed: ' + e.message); }});
    }};
  }};
  // ── Right-click context menu (Edit / Move to top / Delete) ──────────
  var cardContextMenu = function (row, colK) {{
    return function (e) {{
      e.preventDefault();
      e.stopPropagation();
      setCtxMenu({{ x: e.clientX, y: e.clientY, row: row, colK: colK }});
    }};
  }};
  React.useEffect(function () {{
    if (!ctxMenu) return undefined;
    var dismiss = function () {{ setCtxMenu(null); }};
    window.addEventListener('pointerdown', dismiss);
    window.addEventListener('blur', dismiss);
    return function () {{
      window.removeEventListener('pointerdown', dismiss);
      window.removeEventListener('blur', dismiss);
    }};
  }}, [ctxMenu]);
  var menuDelete = function (row) {{
    var label = String(row[{_js(title_field)}] || {rid});
    if (!window.confirm('Delete "' + label + '"? This cannot be undone.')) return;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '/' + encodeURIComponent({rid}), {{
      method: 'DELETE',
      headers: {{ 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }}
    }}).then(function (r) {{
      if (!r.ok) throw new Error(r.status === 403 ? 'your role can’t delete from this table' : 'HTTP ' + r.status);
      setReloadNonce(function (n) {{ return n + 1; }});
    }}).catch(function (e) {{ _cjToast('Delete failed: ' + e.message); }});
  }};
  var _cjRenderCtxMenu = function () {{
    if (!ctxMenu) return null;
    var row = ctxMenu.row;
    var item = function (label, onPick, danger) {{
      return React.createElement('div', {{
        key: label,
        onPointerDown: function (e) {{ e.stopPropagation(); setCtxMenu(null); onPick(); }},
        style: {{ padding: '7px 14px', fontSize: 12, cursor: 'pointer', color: danger ? '#dc2626' : 'var(--brand-text)', whiteSpace: 'nowrap' }},
        onMouseEnter: function (e) {{ e.currentTarget.style.background = 'var(--brand-bg)'; }},
        onMouseLeave: function (e) {{ e.currentTarget.style.background = 'transparent'; }}
      }}, label);
    }};
    var items = [];
    if ({_js(row_action)} !== 'none') {{
      items.push(item('Edit', function () {{ ({on_click})({{ currentTarget: null }}); }}));
    }}
    if (orderField && canDrag) {{
      items.push(item('Move to top', function () {{ performDrop({rid}, {{ col: ctxMenu.colK, idx: 0 }}); }}));
    }}
    items.push(item('Delete…', function () {{ menuDelete(row); }}, true));
    return React.createElement('div', {{
      key: '__ctxmenu',
      style: {{ position: 'fixed', left: ctxMenu.x, top: ctxMenu.y, zIndex: 10000, minWidth: 150, padding: '4px 0', background: 'var(--brand-surface)', border: '1px solid var(--brand-border)', borderRadius: 'var(--brand-radius, 6px)', boxShadow: '0 8px 24px rgba(0,0,0,0.25)' }}
    }}, items);
  }};
  return {_wrap_cell(comp, _cj_scope_blank_wrap(inner_expr))};"""

    name = ctx.register_helper(comp['id'], 'kanban', body)
    return f"React.createElement({name}, null)"


# ── filterBar ───────────────────────────────────────────────────────────────


def _emit_filter_bar(comp: dict, ctx: RenderContext) -> str:
    """Row of filter controls. Each field has its own type:
    - 'search'   → freeform <input type="text">; publishes the typed
                   substring on every change. Right for high-cardinality
                   columns like names or descriptions.
    - 'dropdown' → <select>. With emit='value' (default) it's populated
                   with the sorted distinct values of the column and
                   publishes the chosen value (empty string = "All") on
                   the filter bus. With emit='record' it's populated with
                   the ROWS of the bound table (label = field, value =
                   row id) and picking writes the row into the page-wide
                   selection store (Conjure.selection) — the hub that
                   auto-scopes every widget with a catalog FK to this
                   table.

    Sibling data widgets sharing this source listen on the
    Conjure.bus 'filter' event with payload { source, filters }, where
    `filters` is a { fieldName: chosenValue } map across all VALUE-emit
    fields. Record-emit fields never ride the filter bus — they are
    entity selections, not column matches.

    Backward compat: a legacy fields entry that's a bare string is
    coerced to { field: name, type: 'search' } below — preserving how
    older filterBars behaved (free-text by default).
    """
    src = comp.get('source') or {}
    raw_fields = comp.get('fields') or []
    fields: list[dict] = []
    for f in raw_fields:
        if isinstance(f, str):
            fields.append({'field': f, 'type': 'search', 'emit': 'value'})
        elif isinstance(f, dict):
            fields.append({
                'field': f.get('field', ''),
                'type': f.get('type', 'search'),
                'emit': f.get('emit', 'value'),
            })
    record_fields = [f['field'] for f in fields
                     if f['emit'] == 'record' and f['type'] == 'dropdown']

    qualified = ''
    conn = schema = table = ''
    if src.get('connectionId') and src.get('table'):
        conn, schema, table = _qualified_split(src)
        qualified = f"{schema}.{table}"
    rid_r = _row_id_expr('r', ctx.key_cols(conn, qualified) if qualified else ['id'])
    rid_row = _row_id_expr('row', ctx.key_cols(conn, qualified) if qualified else ['id'])
    title = comp.get('title') or ''

    field_blocks = []
    for f in fields:
        fname = f['field']
        ftype = f['type']
        # cj-input + --cj-input-* are the style-preset hooks for form
        # controls (fallbacks = pre-preset look). Mirrors FilterBarCell in
        # wireframe_render.js.
        control_style = (
            "width: '100%', padding: '6px 8px', "
            "border: 'var(--cj-input-border, 1px solid var(--brand-border))', "
            "borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))', "
            "background: 'var(--cj-input-bg, var(--brand-surface))', "
            "color: 'var(--cj-input-text, var(--brand-text))'"
        )
        if ftype == 'dropdown' and f.get('emit') == 'record':
            # Entity selector — options are ROWS (value = row id, label =
            # this field). Picking writes the page-wide selection; the
            # filter bus is not involved.
            control = (
                "React.createElement('select', { "
                "className: 'cj-input', "
                f"value: state[{_js(fname)}] || '', "
                f"onChange: recordChange({_js(fname)}), "
                f"style: {{ {control_style} }} "
                "}, "
                f"React.createElement('option', {{ value: '' }}, 'All ' + {_js(table or fname)}), "
                f"recordRows.map(function (r) {{ return React.createElement('option', {{ key: String({rid_r}), value: String({rid_r}) }}, String(r[{_js(fname)}] == null ? {rid_r} : r[{_js(fname)}])); }})"
                ")"
            )
        elif ftype == 'dropdown':
            control = (
                "React.createElement('select', { "
                "className: 'cj-input', "
                f"value: state[{_js(fname)}] || '', "
                f"onChange: function (e) {{ var n = Object.assign({{}}, state, {{ [{_js(fname)}]: e.target.value }}); setState(n); publishFilter(n); }}, "
                f"style: {{ {control_style} }} "
                "}, "
                f"React.createElement('option', {{ value: '' }}, 'All ' + {_js(fname)}), "
                f"(distinctValues[{_js(fname)}] || []).map(function (v) {{ return React.createElement('option', {{ key: String(v), value: String(v) }}, String(v)); }})"
                ")"
            )
        else:
            control = (
                "React.createElement('input', { type: 'text', "
                "className: 'cj-input', "
                f"placeholder: 'Search ' + {_js(fname)} + '…', "
                f"value: state[{_js(fname)}] || '', "
                f"onChange: function (e) {{ var n = Object.assign({{}}, state, {{ [{_js(fname)}]: e.target.value }}); setState(n); publishFilter(n); }}, "
                f"style: {{ {control_style} }} "
                "})"
            )
        field_blocks.append(
            "React.createElement('div', { style: { minWidth: 140, flex: '1 1 140px', display: 'flex', flexDirection: 'column', gap: 4 } }, "
            f"React.createElement('label', {{ style: {{ fontSize: 11, color: 'var(--brand-text-secondary)' }} }}, {_js(fname)}), "
            f"{control})"
        )
    fields_js = ', '.join(field_blocks) if field_blocks else 'null'

    title_el = (
        f"React.createElement('h4', {{ style: {{ margin: 0, fontSize: 13, fontWeight: 600 }} }}, {_js(title)})"
        if title else "null"
    )
    inner_expr = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column', gap: 8, padding: 8 } }, "
        f"{title_el}, "
        "React.createElement('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '8px 12px', alignItems: 'flex-end' } }, "
        f"{fields_js}, "
        # Clear is a neutral control, not a primary action — it takes the
        # input treatment (cj-input), not the button one.
        "React.createElement('button', { className: 'cj-input', onClick: clearAll, style: { padding: '6px 12px', border: 'var(--cj-input-border, 1px solid var(--brand-border))', borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))', background: 'var(--cj-input-bg, transparent)', color: 'var(--cj-input-text, var(--brand-text))', cursor: 'pointer', marginLeft: 'auto' } }, 'Clear')"
        "))"
    )

    # Only fetch when a field actually needs source rows: value-emit
    # dropdowns derive distinct values; record-emit dropdowns list the
    # rows themselves. Search-only filterBars need no round trip.
    dropdown_field_names = [f['field'] for f in fields
                            if f['type'] == 'dropdown' and f['emit'] != 'record']
    fetch_block = ""
    if (dropdown_field_names or record_fields) and conn and schema and table:
        record_sort = ""
        if record_fields:
            # Rows sorted once by the first record field's label — the
            # typical case is a single entity selector per bar.
            record_sort = f"""
        var sorted = (rows || []).slice().sort(function (a, b) {{
          var af = a[{_js(record_fields[0])}]; var bf = b[{_js(record_fields[0])}];
          return String(af == null ? '' : af).localeCompare(String(bf == null ? '' : bf));
        }});
        setRecordRows(sorted);"""
        fetch_block = f"""  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + {_js(_fields_qs(comp))})
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{
        if (cancelled) return;
        var dv = {{}};
        {_js(dropdown_field_names)}.forEach(function (f) {{
          var seen = {{}};
          (rows || []).forEach(function (row) {{
            var v = row[f];
            if (v != null && v !== '') seen[String(v)] = true;
          }});
          dv[f] = Object.keys(seen).sort();
        }});
        setDistinctValues(dv);{record_sort}
      }})
      .catch(function () {{ /* leave distinctValues empty on error */ }});
    return function () {{ cancelled = true; }};
  }}, []);"""

    # Per-field type map used at publish time so consumers can pick the
    # right match semantics: 'dropdown' → exact match, 'search' → case-
    # insensitive substring. Internal state stores plain values; the type
    # is applied as the value leaves on the bus. Record-emit fields never
    # ride the bus — their state key is skipped at publish time.
    field_type_map = {f['field']: f['type'] for f in fields}

    # Record-emit plumbing: selection writes on change, mount-sync so the
    # select reflects a selection made elsewhere (row click, restored
    # deep link), and Clear clears the hub selection too.
    record_block = ""
    if record_fields:
        record_block = f"""  var _recordFields = {_js(record_fields)};
  var recordChange = function (fname) {{
    return function (e) {{
      var val = e.target.value;
      var n = Object.assign({{}}, state); n[fname] = val; setState(n);
      if (!window.Conjure || !window.Conjure.selection) return;
      if (val === '') {{ window.Conjure.selection.clear({_js(qualified)}); return; }}
      var row = null;
      for (var i = 0; i < recordRows.length; i++) {{
        if (String({_row_id_expr('recordRows[i]', ctx.key_cols(conn, qualified) if qualified else ['id'])}) === val) {{ row = recordRows[i]; break; }}
      }}
      window.Conjure.selection.set({_js(qualified)}, null, {{ id: row ? {rid_row} : val, record: row }});
    }};
  }};
  React.useEffect(function () {{
    if (!window.Conjure || !window.Conjure.selection) return undefined;
    var cur = window.Conjure.selection.get({_js(qualified)}, null);
    if (cur) {{
      setState(function (p) {{ var n = Object.assign({{}}, p); _recordFields.forEach(function (f) {{ n[f] = String(cur.id); }}); return n; }});
    }}
    return window.Conjure.selection.subscribe(function (t, slot, next) {{
      if (t !== {_js(qualified)} || slot !== 'primary') return;
      setState(function (p) {{ var n = Object.assign({{}}, p); _recordFields.forEach(function (f) {{ n[f] = next ? String(next.id) : ''; }}); return n; }});
    }});
  }}, []);"""

    clear_selection_js = (
        f" if (window.Conjure && window.Conjure.selection) window.Conjure.selection.clear({_js(qualified)});"
        if record_fields else ""
    )

    body = f"""  var st = React.useState({{}}); var state = st[0]; var setState = st[1];
  var dvs = React.useState({{}}); var distinctValues = dvs[0]; var setDistinctValues = dvs[1];
  var rst = React.useState([]); var recordRows = rst[0]; var setRecordRows = rst[1];
{fetch_block}
  var _filterTypes = {_js(field_type_map)};
  var _recordSkip = {_js({f: True for f in record_fields})};
  var publishFilter = function (s) {{
    if (!window.Conjure || !window.Conjure.bus) return;
    var typed = {{}};
    Object.keys(s || {{}}).forEach(function (k) {{
      if (_recordSkip[k]) return;
      typed[k] = {{ value: s[k], type: _filterTypes[k] || 'search' }};
    }});
    window.Conjure.bus.publish('filter', {{ source: {_js(qualified)}, filters: typed }});
  }};
  var clearAll = function () {{ setState({{}}); publishFilter({{}});{clear_selection_js} }};
{record_block}
  return {_wrap_cell(comp, inner_expr)};"""

    name = ctx.register_helper(comp['id'], 'filterBar', body)
    return f"React.createElement({name}, null)"


# ── richTextEditor ──────────────────────────────────────────────────────────


def _rte_trigger_dispatch(comp: dict, cid: str) -> str:
    """Emit the JS statements that fire onChange triggers from inside the
    RTE's onChange callback. The callback receives `html` (the new HTML),
    and there's no DOM event — Quill's API is value-only. We synthesize
    `event = null` so action invocations that reference `event` don't
    explode (most don't, but the wrapper is parameterless on `event`)."""
    change_actions = _triggers_for_event(comp.get('triggers'), 'onChange')
    if not change_actions:
        return ""
    caller_js = (
        "{ kind: 'richTextEditor', id: " + _js(cid)
        + ", element: document.getElementById('cj-cmp-" + cid + "')"
        + ", cell: document.getElementById('cj-cmp-" + cid + "')"
        + ", value: html }"
    )
    stmts = ";\n      ".join(_emit_action_invocation(a, caller_js) for a in change_actions)
    return f"(function () {{ var event = null; {stmts}; }})();"


def _emit_rich_text_editor(comp: dict, ctx: RenderContext) -> str:
    """Editable rich-text bound to source/field. Renders via
    window.Conjure.RichTextEditor (the Quill-backed runtime primitive).

    Triggers: onChange fires when the editor's content changes (per
    keystroke / formatting operation). caller carries the new HTML in
    caller.value. caller.element and caller.cell both point at the grid
    wrapper since the editor itself is a runtime component, not a single
    DOM element. There's no DOM event for an RTE onChange (Quill emits
    just the HTML string), so `event` is null inside the action body."""
    src = comp.get('source') or {}
    field = comp.get('field') or ''
    placeholder = comp.get('placeholder') or ''
    toolbar = comp.get('toolbar') or [
        'bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link',
    ]
    title = comp.get('title') or ''
    cid = comp.get('id') or ''

    if not src.get('connectionId') or not src.get('table') or not field:
        inner = (
            "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Unbound rich text editor')"
        )
        return _wrap_cell(comp, inner)

    conn, schema, table = _qualified_split(src)

    title_el = (
        f"React.createElement('h3', {{ style: {{ margin: '0 0 8px 0' }} }}, {_js(title)})"
        if title else "null"
    )
    loading_el = "React.createElement('div', { style: { padding: 12 } }, 'Loading…')"
    no_lib_el = "React.createElement('div', { style: { padding: 12, color: 'var(--brand-text-secondary)' } }, 'Editor not loaded.')"
    content_el = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column' } }, "
        f"{title_el}, "
        "React.createElement('div', { style: { flex: 1, minHeight: 0 } }, "
        f"React.createElement(window.Conjure ? window.Conjure.RichTextEditor : 'div', {{ value: ((s.row && s.row[{_js(field)}]) || ''), onChange: onChange, toolbar: {_js(toolbar)}, placeholder: {_js(placeholder)} }})"
        "))"
    )
    inner_expr = (
        f"(s.loading ? {loading_el} : (!window.Conjure || !window.Conjure.RichTextEditor) ? {no_lib_el} : {content_el})"
    )

    body = f"""  var st = React.useState({{ row: null, loading: true, error: null }});
  var s = st[0]; var setS = st[1];
  React.useEffect(function () {{
    var cancelled = false;
    fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '?limit=1')
      .then(function (r) {{ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }})
      .then(function (rows) {{ if (!cancelled) setS({{ row: (rows && rows[0]) || {{}}, loading: false, error: null }}); }})
      .catch(function (e) {{ if (!cancelled) setS({{ row: {{}}, loading: false, error: String(e) }}); }});
    return function () {{ cancelled = true; }};
  }}, []);
  var onChange = function (html) {{
    var next = Object.assign({{}}, s.row || {{}}); next[{_js(field)}] = html;
    setS({{ row: next, loading: false, error: null }});
    if (next.id) {{
      fetch('/data/' + {_js(conn)} + '/' + {_js(schema)} + '/' + {_js(table)} + '/' + next.id, {{
        method: 'PATCH', headers: {{ 'Content-Type': 'application/json', 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }},
        body: JSON.stringify({{ [{_js(field)}]: html }})
      }});
    }}
    {_rte_trigger_dispatch(comp, cid)}
  }};
  return {_wrap_cell(comp, inner_expr)};"""

    name = ctx.register_helper(comp['id'], 'richTextEditor', body)
    return f"React.createElement({name}, null)"


# ── bottomTabs ──────────────────────────────────────────────────────────────


def _emit_bottom_tabs(comp: dict, ctx: RenderContext) -> str:
    """Mobile-style bottom-tab navigation. Reads window.Conjure.embeds and
    renders a tap-strip across the bottom for each embed with
    nav.in_tabs=true, capped at 5. Active embed fills the top region."""
    inner_expr = (
        "React.createElement('div', { style: { height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0, background: 'var(--brand-bg)' } }, "
        "React.createElement('div', { style: { flex: 1, minHeight: 0, overflow: 'auto' } }, "
        "active && window[active.funcName] ? React.createElement(window[active.funcName], { key: active.widgetId }) : null"
        "), "
        "React.createElement('div', { style: { flex: 'none', display: 'flex', flexDirection: 'row', borderTop: '1px solid var(--brand-border)', background: 'var(--brand-primary)', color: '#fff' } }, "
        "tabs.map(function (t, i) { "
        "return React.createElement('button', { key: t.widgetId, onClick: function () { setActiveIdx(i); }, style: { flex: 1, padding: '10px 6px', background: 'transparent', border: 'none', color: i === activeIdx ? '#fff' : 'rgba(255,255,255,0.7)', cursor: 'pointer', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2, fontWeight: i === activeIdx ? 600 : 400 } }, "
        "React.createElement('span', { style: { fontSize: 18 } }, (t.widget_settings && t.widget_settings.nav && t.widget_settings.nav.tab_icon) || '•'), "
        "React.createElement('span', { style: { fontSize: 11 } }, (t.widget_settings && t.widget_settings.nav && t.widget_settings.nav.tab_label) || t.title)"
        "); "
        "})"
        "))"
    )

    body = f"""  var embeds = (window.Conjure && window.Conjure.embeds) || [];
  var tabs = embeds.filter(function (e) {{
    return e && e.widget_settings && e.widget_settings.nav && e.widget_settings.nav.in_tabs;
  }}).slice(0, 5);
  var st = React.useState(0); var activeIdx = st[0]; var setActiveIdx = st[1];
  var active = tabs[activeIdx];
  return {_wrap_cell(comp, inner_expr)};"""

    name = ctx.register_helper(comp['id'], 'bottomTabs', body)
    return f"React.createElement({name}, null)"


# ── Modals ──────────────────────────────────────────────────────────────────


def _emit_modal_state(modals: list) -> str:
    """Top-of-App hook plumbing for modal open state. Also dispatches
    per-modal onOpen / onClose trigger actions when state transitions.

    onOpen: trigger dispatch is deferred via setTimeout(0) so React has
    committed the render and the panel exists in the DOM by the time
    the Action body runs.

    onClose: when the modal has onClose triggers, we CAPTURE the panel
    reference BEFORE setting open:false, fire the triggers synchronously
    against the still-mounted panel, then commit the close after the
    returned promises resolve. This is what lets exit animations work —
    the action animates the visible panel, awaits its own animation,
    and only THEN does the system unmount the modal. Without triggers,
    we close immediately (current behavior preserved)."""
    if not modals:
        return "  // (no modals)"

    # Build per-modal trigger dispatch arms.
    open_arms: list[str] = []
    close_arms: list[str] = []
    for m in modals or []:
        if not isinstance(m, dict):
            continue
        mid = m.get('id') or ''
        if not mid:
            continue
        trigs = m.get('triggers') or []
        open_actions = _triggers_for_event(trigs, 'onOpen')
        close_actions = _triggers_for_event(trigs, 'onClose')
        if open_actions:
            # See class docstring re: onOpen caller shape + animate() timing.
            caller_js = (
                "{ kind: 'modal', id: " + _js(mid) +
                ", element: document.getElementById('cj-mdl-" + mid + "-panel')" +
                ", panel: document.getElementById('cj-mdl-" + mid + "-panel')" +
                ", backdrop: document.getElementById('cj-mdl-" + mid + "') }"
            )
            stmts = ";\n          ".join(_emit_action_invocation(a, caller_js) for a in open_actions)
            open_arms.append(f"if (id === {_js(mid)}) {{\n          {stmts};\n        }}")
        if close_actions:
            # Close arms: panelEl + backdropEl are captured in the handler
            # BEFORE setModalState, so the action sees still-mounted DOM.
            # Each action returns a Promise; Promise.all is awaited before
            # the system commits the actual close (open: false).
            caller_js = (
                "{ kind: 'modal', id: " + _js(mid) +
                ", element: panelEl, panel: panelEl, backdrop: backdropEl }"
            )
            promises = ", ".join(_emit_async_action_invocation(a, caller_js) for a in close_actions)
            close_arms.append(
                f"if (id === {_js(mid)}) {{\n"
                f"          return Promise.all([{promises}]);\n"
                f"        }}"
            )

    open_dispatch = "\n        ".join(open_arms) if open_arms else ""
    close_dispatch_arms = "\n        ".join(close_arms) if close_arms else ""

    open_dispatch_block = (
        f"setTimeout(function () {{\n        var event = e;\n        {open_dispatch}\n      }}, 0);"
        if open_dispatch else ""
    )

    # Close flow: when ANY modal has onClose triggers, the handler captures
    # panel/backdrop refs, runs the matching arm to get its promise, then
    # commits the close after that promise resolves. If no arm matches
    # (or modal has no onClose triggers), close immediately.
    has_close_arms = bool(close_arms)
    if has_close_arms:
        close_handler_body = f"""var id = (e && e.detail && e.detail.id) || null;
      if (!id) return;
      var panelEl = document.getElementById('cj-mdl-' + id + '-panel');
      var backdropEl = document.getElementById('cj-mdl-' + id);
      function commitClose () {{
        setModalState(function (s) {{ var n = Object.assign({{}}, s); n[id] = {{ open: false, context: null }}; return n; }});
      }}
      var triggerPromise = (function () {{
        var event = e;
        {close_dispatch_arms}
        return null;
      }})();
      if (triggerPromise && typeof triggerPromise.then === 'function') {{
        triggerPromise.then(commitClose, commitClose);
      }} else {{
        commitClose();
      }}"""
    else:
        close_handler_body = """var id = (e && e.detail && e.detail.id) || null;
      if (!id) return;
      setModalState(function (s) { var n = Object.assign({}, s); n[id] = { open: false, context: null }; return n; });"""

    return f"""  var modalsOpen = React.useState({{}});
  var modalState = modalsOpen[0]; var setModalState = modalsOpen[1];
  React.useEffect(function () {{
    function onOpen (e) {{
      var id = (e && e.detail && e.detail.id) || null;
      var ctx = (e && e.detail && e.detail.context) || null;
      if (!id) return;
      setModalState(function (s) {{ var n = Object.assign({{}}, s); n[id] = {{ open: true, context: ctx }}; return n; }});
      {open_dispatch_block}
    }}
    function onClose (e) {{
      {close_handler_body}
    }}
    window.addEventListener('cj-open-modal', onOpen);
    window.addEventListener('cj-close-modal', onClose);
    return function () {{
      window.removeEventListener('cj-open-modal', onOpen);
      window.removeEventListener('cj-close-modal', onClose);
    }};
  }}, []);"""


def _emit_modal(m: dict, ctx: RenderContext) -> str:
    mid = m.get('id') or ''
    cols = int(m.get('gridCols') or grid_spec.MODAL_COLS)
    rows = int(m.get('gridRows') or grid_spec.MODAL_ROWS)
    title = m.get('title') or ''
    show_x = bool(m.get('showCloseX', True))
    block_bg = bool(m.get('blockBackground', True))
    # Pydantic Modal schema (src/conjure/wireframe.py) defaults previewWidth
    # to 1000 and previewHeight to 640. Any wireframe that came through the
    # API has these set. The `or` fallbacks here match those schema defaults
    # so a direct-dict caller (tests, scripts) still gets the canvas's size,
    # not a different made-up number.
    pw = m.get('previewWidth') or 1000
    ph = m.get('previewHeight') or 640

    # Mark modal scope while emitting children so a Detail's built-in
    # Submit/Cancel/Delete buttons close THIS modal on completion. Restore
    # the prior value after (modals can't nest today, but keep it correct).
    _prev_modal = ctx.enclosing_modal_id
    ctx.enclosing_modal_id = mid
    try:
        children = ', '.join(_emit_component(c, ctx) for c in m.get('components') or [])
    finally:
        ctx.enclosing_modal_id = _prev_modal

    backdrop = "'rgba(0,0,0,0.4)'" if block_bg else "'transparent'"

    # Modal returns null when closed — children (which are now module-
    # scope React component helpers, not inline IIFEs) get unmounted
    # cleanly by React. Their state is discarded; their hooks belong to
    # their own component, not to App. Opening the modal mounts them
    # fresh. App's hook list stays constant.
    inner = f"""(function () {{
      var st = modalState[{_js(mid)}];
      if (!st || !st.open) return null;
      function close () {{ window.dispatchEvent(new CustomEvent('cj-close-modal', {{ detail: {{ id: {_js(mid)} }} }})); }}
      return React.createElement('div', {{ id: 'cj-mdl-{mid}', 'data-cj-id': {_js(mid)}, 'data-cj-kind': 'modal', onClick: function (e) {{ if (e.target === e.currentTarget) close(); }}, style: {{ position: 'fixed', inset: 0, zIndex: 1000, background: {backdrop}, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }} }},
        React.createElement('div', {{ id: 'cj-mdl-{mid}-panel', className: 'cj-modal', style: {{ width: {pw}, height: {ph}, maxWidth: 'calc(100vw - 48px)', maxHeight: 'calc(100vh - 48px)', background: 'var(--cj-modal-bg, var(--brand-bg))', borderRadius: 'var(--cj-modal-radius, var(--brand-radius, 8px))', display: 'flex', flexDirection: 'column', padding: 16, overflow: 'hidden' }} }},
          React.createElement('div', {{ style: {{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 12, flexShrink: 0 }} }},
            React.createElement('h3', {{ style: {{ margin: 0, fontSize: 16, fontWeight: 600, color: 'var(--brand-text)' }} }}, {_js(title)}),
            {('React.createElement("button", { onClick: close, style: { background: "transparent", border: "none", cursor: "pointer", fontSize: 20, color: "var(--brand-text)", lineHeight: 1, padding: 0 } }, "×")') if show_x else 'null'}
          ),
          React.createElement('div', {{ id: 'cj-modal-{mid}-inner', style: {{ flex: 1, display: 'grid', gridTemplateColumns: 'repeat({cols}, 1fr)', gridTemplateRows: 'repeat({rows}, 1fr)', gap: 8, minHeight: 0, overflow: 'auto' }} }},
            {children}
          )
        )
      );
    }})()"""

    return inner


# ── Dispatcher table ────────────────────────────────────────────────────────


_DISPATCH = {
    'text': _emit_text,
    'blockText': _emit_blocktext,
    'image': _emit_image,
    'divider': _emit_divider,
    'verticalLine': _emit_vertical_line,
    'button': _emit_button,
    'iconButton': _emit_icon_button,
    'input': _emit_input,
    'checkbox': _emit_checkbox,
    'table': _emit_table,
    'detail': _emit_detail,
    'aiPanel': _emit_aipanel,
    'login': _emit_login,
    'logout': _emit_logout,
    'sso': _emit_sso,
    'tabs': _emit_tabs,
    'kpi': _emit_kpi,
    'chart': _emit_chart,
    'cardGrid': _emit_card_grid,
    'kanban': _emit_kanban,
    'filterBar': _emit_filter_bar,
    'richTextEditor': _emit_rich_text_editor,
    'bottomTabs': _emit_bottom_tabs,
}
