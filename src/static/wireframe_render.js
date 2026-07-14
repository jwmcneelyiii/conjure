// Deterministic wireframe → React renderer.
//
// Single source of truth for both the design canvas and the live runtime
// iframe. Replaces the Python emitter at src/conjure/wireframe_render.py.
//
// The renderer takes a wireframe doc and returns a React element tree.
// Same code path serves both surfaces; `ctx.canvasMode` switches off
// interactivity (data fetches, navigation, form submits) so the canvas
// renders the same DOM as the runtime but as a static preview that the
// editing chrome overlays on top of.
//
// Loaded as a plain script (no module system) — exposes everything on
// window.Conjure.render so the iframe shell and the canvas can both
// grab it.

(function () {
  'use strict';

  function init() {
    var h = React.createElement;

    // ── Icon paths (Lucide-style) ────────────────────────────────────────
    // Ported verbatim from _ICON_PATHS in wireframe_render.py. Keep in
    // sync with the canvas's icon palette.
    var ICON_PATHS = {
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
    };

    // ── Helpers ──────────────────────────────────────────────────────────

    // Per-kind cell background default: transparent for visually-light or
    // overlay-style widgets, surface color for data-bearing widgets.
    // Mirrors _brand_default_bg in wireframe_render.py.
    var TRANSPARENT_BG_KINDS = new Set([
      'text', 'button', 'iconButton', 'image', 'divider', 'verticalLine',
      'aiPanel', 'tabs', 'bottomTabs', 'login', 'logout', 'sso',
    ]);

    // Data-bearing widgets route their DEFAULT fill through --cj-widget-bg
    // so a page style preset can re-skin them (see style_presets.js).
    // With no preset stylesheet the var falls back to the brand surface —
    // pixel-identical to the pre-preset look. Author-explicit backgrounds
    // never go through the var (bgExpr returns them directly) so they
    // always beat the preset.
    function brandDefaultBg(kind) {
      return TRANSPARENT_BG_KINDS.has(kind)
        ? 'transparent'
        : 'var(--cj-widget-bg, var(--brand-surface))';
    }

    function bgExpr(comp) {
      var explicit = comp && comp.background;
      if (explicit) return explicit;
      // Panes nested inside a panel (Detail layout) default to transparent
      // so they sit ON the panel's fill instead of painting the canvas-
      // level widget surface over it. Author-explicit backgrounds still
      // win above; a preset can tint panel children via its panelChild
      // slot (--cj-panel-child-bg). `__panelChild` is injected by the
      // panel renderer; it never appears in an authored wireframe.
      // Mirrors _bg_expr in wireframe_render.py.
      if (comp && comp.__panelChild) return 'var(--cj-panel-child-bg, transparent)';
      return brandDefaultBg(comp && comp.kind);
    }

    function gridStyle(gl) {
      var layout = gl || {};
      return {
        gridColumn: (layout.col || 1) + ' / span ' + (layout.colSpan || 1),
        gridRow:    (layout.row || 1) + ' / span ' + (layout.rowSpan || 1),
        minWidth: 0, minHeight: 0, overflow: 'hidden',
      };
    }

    function qualifiedSplit(src) {
      var conn = (src && src.connectionId) || '';
      var qt = (src && src.table) || '';
      var idx = qt.indexOf('.');
      if (idx >= 0) return [conn, qt.slice(0, idx), qt.slice(idx + 1)];
      return [conn, '', qt];
    }

    // Record identity. Tables are keyed by the catalog's key columns
    // (`keys` map on the per-connection schemaCatalog entry: qualified
    // table -> [col, ...]), NOT by a hardcoded `id` — OData/FMP sources
    // routinely key on something else. Single-column keys resolve to the
    // raw value; composite keys serialize to the 'col1=v1,col2=v2'
    // predicate string the /data OData handler accepts as a row id.
    // Fallback when the catalog has no entry (mock rows, script sources,
    // canvas): 'id', which preserves the old behavior exactly.
    function cjKeyCols(ctx, conn, qualified) {
      var perConn = ctx && ctx.schemaCatalog && ctx.schemaCatalog[conn];
      var cols = perConn && perConn.keys && perConn.keys[qualified];
      return (cols && cols.length) ? cols : ['id'];
    }

    function cjRowIdFn(ctx, conn, qualified) {
      var cols = cjKeyCols(ctx, conn, qualified);
      if (cols.length === 1) {
        var k = cols[0];
        return function (row) {
          var v = row ? row[k] : null;
          return v == null ? null : v;
        };
      }
      return function (row) {
        if (!row) return null;
        var parts = [];
        for (var i = 0; i < cols.length; i++) {
          var v = row[cols[i]];
          if (v == null) return null;
          parts.push(cols[i] + '=' + String(v));
        }
        return parts.join(',');
      };
    }

    // Wraps a per-kind inner React element in the standard cell div.
    // `suppressBg` is used for buttons that carry their own fill.
    //
    // gridColumn/gridRow position the cell in a CSS-grid parent (live
    // runtime path). When the parent is NOT a grid — as happens in the
    // design canvas where `ComponentCard` wraps each rendered cell in
    // its own positioned div — the grid props are no-ops, so we also
    // pin width/height to 100% so the inner content fills the wrapping
    // div instead of collapsing to its intrinsic size. Belt-and-
    // suspenders: in a grid parent this is redundant (items stretch to
    // their track by default) but harmless.
    function wrapCell(comp, inner, opts) {
      var suppressBg = opts && opts.suppressBg;
      // `padding` is universal on every Component. Defaults to 0 (pane
      // flush to cell edges). Numeric px — a symmetric INSET of the pane
      // itself: the wrapper (which carries the background and any preset
      // border/shadow) shrinks inside its grid cell, revealing the canvas
      // background around it. Margin + calc (not CSS padding) so the
      // visible pane edge moves, not just the content.
      var pad = (comp && typeof comp.padding === 'number') ? comp.padding : 0;
      var style = Object.assign({}, gridStyle(comp.gridLayout), {
        background: suppressBg ? 'transparent' : bgExpr(comp),
        borderRadius: 'var(--cj-widget-radius, var(--brand-radius, 6px))',
        width: pad ? 'calc(100% - ' + (pad * 2) + 'px)' : '100%',
        height: pad ? 'calc(100% - ' + (pad * 2) + 'px)' : '100%',
        margin: pad || undefined,
      });
      // Buttons carry glow/offset shadows on the INNER element (style
      // presets); the wrapper's overflow:hidden would clip them dead at
      // the cell edge. Shadows are paint-only (no hit-testing) and paint
      // order keeps later siblings above, so letting them bleed is safe.
      if (comp.kind === 'button' || comp.kind === 'iconButton') {
        style.overflow = 'visible';
      }
      return h('div', {
        id: 'cj-cmp-' + comp.id,
        'data-cj-kind': comp.kind,
        'data-cj-id': comp.id,
        // Stable style-preset hook (style_presets.js selectors).
        // cj-panel-child marks a pane nested on a panel (Detail layout):
        // its FILL blends to the panel (transparent default via bgExpr),
        // while preset widget chrome (border, shadow) stays — the
        // component keeps its identity. A preset whose chrome IS a fill
        // effect (glass frost) opts out via its panelChild slot.
        className: 'cj-cmp cj-kind-' + comp.kind
          + (comp.__panelChild ? ' cj-panel-child' : ''),
        key: comp.id,
        style: style,
      }, inner);
    }

    // Lucide-style icon as inline SVG. Splits the path string on `M`
    // markers so each subpath becomes its own <path>, exactly like the
    // canvas Icon component does.
    function emitIconSvg(name, size, strokeWidth) {
      size = size || 18;
      strokeWidth = strokeWidth || 2;
      var raw = ICON_PATHS[name];
      if (!raw) {
        // Unknown icon — placeholder square, name carried via data attr.
        return h('span', {
          'data-cj-icon': name,
          style: {
            display: 'inline-block',
            width: size, height: size,
            border: '1px dashed currentColor',
          },
        });
      }
      var segments = raw.split('M').map(function (s) { return s.trim(); })
                                   .filter(function (s) { return s.length > 0; });
      var paths = segments.map(function (s, i) {
        return h('path', { key: i, d: 'M' + s });
      });
      return h('svg', {
        'data-cj-icon': name,
        width: size, height: size,
        viewBox: '0 0 24 24',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: strokeWidth,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        style: { display: 'block', flexShrink: 0 },
      }, paths);
    }

    // Coerce ButtonComponent.action (legacy single | new list) into a list.
    function normalizeActions(value) {
      if (value == null) return [];
      if (Array.isArray(value)) return value;
      if (typeof value === 'object') return [value];
      return [];
    }

    // ── Action system ────────────────────────────────────────────────────
    //
    // Authors wire UI events (button clicks, input changes, page lifecycle,
    // etc.) to actions defined on the wireframe. Action types:
    //   navigate     → router.go(to)
    //   openModal    → dispatch cj-open-modal event
    //   closeModal   → dispatch cj-close-modal event
    //   create       → router.go(<table>/new) (kept for backward compat)
    //   runAction    → invoke ctx.actions[id] (custom JS body)
    //   custom       → legacy no-op
    // Mirrors _emit_action_invocation in wireframe_render.py.

    // AsyncFunction constructor — same shape as Function(...) but produces
    // an async function so authored bodies can use `await fetch(...)`.
    var AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

    function compileAction(action) {
      if (!action || !action.id || !action.body) return null;
      try {
        // Match the Python emitter's `_emit_action_helpers`: top-of-body
        // `var caller = ctx && ctx.caller;` so authors can write
        // `caller.row` instead of `ctx.caller.row`.
        return new AsyncFunction('event', 'ctx',
          'var caller = ctx && ctx.caller;\n' + action.body
        );
      } catch (e) {
        console.error('Conjure: failed to compile action ' + action.id, e);
        return null;
      }
    }

    function buildActionRegistry(wf) {
      var registry = {};
      var actions = (wf && wf.actions) || [];
      for (var i = 0; i < actions.length; i++) {
        var a = actions[i];
        var fn = compileAction(a);
        if (fn) registry[a.id] = fn;
      }
      return registry;
    }

    function makeActionCtx(caller, renderCtx) {
      // Mirrors `_cjMakeCtx` in wireframe_render.py — the surface authored
      // action bodies receive.
      var ctx = {
        caller: caller,
        openModal: function (id) {
          window.dispatchEvent(new CustomEvent('cj-open-modal', { detail: { id: id } }));
        },
        closeModal: function (id) {
          window.dispatchEvent(new CustomEvent('cj-close-modal', { detail: { id: id } }));
        },
        navigate: function (path) {
          if (window.Conjure && window.Conjure.router) window.Conjure.router.go(path);
        },
        runAction: function (id) {
          var fn = renderCtx.actions && renderCtx.actions[id];
          if (typeof fn !== 'function') {
            console.warn('Conjure: unknown action ' + id);
            return;
          }
          try {
            var p = fn(null, makeActionCtx(caller, renderCtx));
            if (p && typeof p.catch === 'function') {
              p.catch(function (err) { console.error('Action ' + id + ' failed:', err); });
            }
          } catch (err) { console.error('Action ' + id + ' threw:', err); }
        },
        refresh: function (table) {
          if (window.Conjure && window.Conjure.bus) window.Conjure.bus.publish('refresh', { table: table });
        },
        toast: function (msg, tone) {
          if (window.Conjure && window.Conjure.toast) {
            window.Conjure.toast(String(msg), tone || 'info');
          } else {
            console.log('[toast/' + (tone || 'info') + ']', msg);
          }
        },
        fetch: function (url, opts) { return fetch(url, opts); },
      };
      return ctx;
    }

    function invokeAction(action, caller, renderCtx, event) {
      // canvasMode suppresses all action behavior — the canvas surface
      // routes clicks to selection instead. Components handle that at the
      // event-handler level, but as a defense-in-depth this also short-
      // circuits anything that slipped through.
      if (renderCtx.canvasMode) return;
      var atype = (action && action.type) || 'custom';
      if (atype === 'runAction') {
        var aid = action.actionId || '';
        var fn = renderCtx.actions && renderCtx.actions[aid];
        if (typeof fn !== 'function') {
          console.warn('Conjure: unknown action ' + aid);
          return;
        }
        try {
          var p = fn(event || null, makeActionCtx(caller, renderCtx));
          if (p && typeof p.catch === 'function') {
            p.catch(function (err) { console.error('Action ' + aid + ' failed:', err); });
          }
        } catch (err) { console.error('Action ' + aid + ' threw:', err); }
        return;
      }
      if (atype === 'navigate') {
        var to = action.to || '';
        if (window.Conjure && window.Conjure.router) window.Conjure.router.go(to);
        return;
      }
      if (atype === 'openModal') {
        window.dispatchEvent(new CustomEvent('cj-open-modal', {
          detail: { id: action.targetId || '' },
        }));
        return;
      }
      if (atype === 'closeModal') {
        window.dispatchEvent(new CustomEvent('cj-close-modal', {
          detail: { id: action.targetId || '' },
        }));
        return;
      }
      if (atype === 'create') {
        var src = action.source || {};
        var parts = qualifiedSplit(src);
        if (parts[0] && parts[1] && parts[2]) {
          if (window.Conjure && window.Conjure.router) {
            window.Conjure.router.go(parts[2] + '/new');
          }
        }
        return;
      }
      // 'custom' (legacy notes-only) and unknowns — no-op.
    }

    function runActions(actions, caller, renderCtx, event) {
      var list = normalizeActions(actions);
      for (var i = 0; i < list.length; i++) {
        invokeAction(list[i], caller, renderCtx, event);
      }
    }

    function triggersForEvent(triggers, eventName) {
      if (!triggers || !triggers.length) return [];
      var out = [];
      for (var i = 0; i < triggers.length; i++) {
        var entry = triggers[i];
        if (entry && entry.trigger === eventName
              && entry.action && typeof entry.action === 'object') {
          out.push(entry.action);
        }
      }
      return out;
    }

    function buttonClickAndHoverActions(comp) {
      // New `triggers` field wins when present; legacy `action` field is
      // treated as a list of onClick actions for backward compat.
      var triggers = comp.triggers || [];
      if (triggers.length) {
        return [
          triggersForEvent(triggers, 'onClick'),
          triggersForEvent(triggers, 'onHover'),
        ];
      }
      return [normalizeActions(comp.action), []];
    }

    function makeButtonCaller(comp, event) {
      return {
        kind: comp.kind || 'button',
        id: comp.id || '',
        element: event && event.currentTarget,
        cell: document.getElementById('cj-cmp-' + (comp.id || '')),
      };
    }

    // ── Component renderers ──────────────────────────────────────────────
    //
    // Each renderer takes (comp, ctx) and returns a React element.
    // `ctx.canvasMode` toggles interactivity-suppressing variants.

    function renderText(comp, ctx) {
      // Mirrors _emit_text in wireframe_render.py.
      //   level 1-5  → h1-h5, default weight bold
      //   level=normal → <span>, default weight normal, optional fontSize override
      // Outer flex container handles vertical centering + horizontal align.
      // Inner span owns the truncation (white-space:nowrap + ellipsis) so
      // long text clips at the cell boundary instead of wrapping.
      var text = comp.text || '';
      var level = comp.level == null ? 2 : comp.level;
      var align = comp.align || 'center';
      var italic = comp.italic ? 'italic' : 'normal';
      var decoration = comp.underline ? 'underline' : 'none';
      // Defaults route through --cj-* so a style preset can recolor text
      // by scope (header strip, zebra rows, cards); author-explicit
      // values stay plain and always win.
      var color = comp.textColor || 'var(--cj-text-color, var(--brand-text))';
      var fontFamily = comp.fontFamily === 'body'
        ? 'var(--cj-font-body, var(--brand-font-body))'
        : 'var(--cj-font-heading, var(--brand-font-heading))';

      var tag, defaultWeight;
      var fontSizeOverride = null;
      if (level === 'normal') {
        tag = 'span';
        defaultWeight = 'normal';
        if (comp.fontSize) fontSizeOverride = comp.fontSize + 'px';
      } else {
        tag = 'h' + (parseInt(level, 10) || 2);
        defaultWeight = 'bold';
      }
      var weight = comp.weight || defaultWeight;

      var justify = align === 'left' ? 'flex-start'
                  : align === 'right' ? 'flex-end' : 'center';

      var innerSpanStyle = {
        display: 'block', minWidth: 0, maxWidth: '100%',
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        fontFamily: fontFamily,
        textAlign: align,
        fontWeight: weight,
        fontStyle: italic,
        textDecoration: decoration,
        color: color,
      };
      if (fontSizeOverride) innerSpanStyle.fontSize = fontSizeOverride;

      function build(resolved) {
        var titleAttr = typeof resolved === 'string' ? resolved : undefined;
        var outer = h(tag, {
          style: {
            margin: 0,
            display: 'flex', alignItems: 'center', justifyContent: justify,
            height: '100%', width: '100%',
            minWidth: 0, overflow: 'hidden',
          },
        }, h('span', { style: innerSpanStyle, title: titleAttr }, resolved));
        return wrapCell(comp, outer);
      }

      // Mail-merge tokens. canvasMode shows the raw template so the author
      // can see what they're editing; live mode resolves against the
      // selection store. Token text mounts as a REAL component (TokenText)
      // rather than calling the useRenderedTokens hook inline here —
      // renderText runs inside whatever component is currently rendering
      // (PageRoot, tabs, a modal), so an inline hook would land in that
      // parent's hook list and make its count vary with the element tree
      // (modal open, tab switch) → React #310.
      var hasToken = text.indexOf('{{') >= 0 && text.indexOf('}}') >= 0;
      if (hasToken && !ctx.canvasMode) {
        return h(TokenText, { key: comp.id, text: text, build: build });
      }
      return build(text);
    }

    // Selection-driven mail-merge text. Hooks are UNCONDITIONAL (unlike
    // Conjure.useRenderedTokens, which early-returns hook-free for
    // token-less text) so this component's hook count never varies.
    // setState with an identical resolved string is a no-op re-render.
    function TokenText(props) {
      var text = props.text;
      var st = React.useState(function () {
        return (window.Conjure && window.Conjure.renderTokens)
          ? window.Conjure.renderTokens(text) : text;
      });
      var resolved = st[0]; var setResolved = st[1];
      React.useEffect(function () {
        if (!window.Conjure || !window.Conjure.selection
            || !window.Conjure.renderTokens) return undefined;
        var recompute = function () {
          var next = window.Conjure.renderTokens(text);
          setResolved(function (prev) { return prev === next ? prev : next; });
        };
        recompute(); // selection may have changed between init and mount
        return window.Conjure.selection.subscribe(recompute);
      }, []);
      return props.build(resolved);
    }

    function renderDivider(comp, ctx) {
      var thickness = parseInt(comp.thickness, 10) || 1;
      var color = comp.lineColor || 'var(--brand-text-secondary)';
      return wrapCell(comp, h('div', {
        style: { height: '100%', display: 'flex', alignItems: 'center' },
      }, h('div', {
        style: { flex: 1, borderTop: thickness + 'px solid ' + color },
      })));
    }

    function renderVerticalLine(comp, ctx) {
      var thickness = parseInt(comp.thickness, 10) || 1;
      var color = comp.lineColor || 'var(--brand-text-secondary)';
      return wrapCell(comp, h('div', {
        style: { height: '100%', display: 'flex', justifyContent: 'center' },
      }, h('div', {
        style: { height: '100%', borderLeft: thickness + 'px solid ' + color },
      })));
    }

    // ── button / iconButton ──────────────────────────────────────────────
    //
    // Matches the canvas's MockButton DOM exactly: outer flex-stretch
    // wrapper fills the cell, inner <button> is flex:1 with centered
    // label. Without this the button shrinks to its label's intrinsic
    // height and reads completely different from the canvas preview —
    // see the bug we fixed yesterday.

    // Shared button visual — the styled <button> in a fill wrapper so it
    // stretches to its grid cell. Single-sourced so page buttons (renderButton)
    // and detail-inner buttons (DetailCell) render IDENTICALLY; only the click
    // wiring differs. Kills the "detail button doesn't fill its cell" drift.
    function buttonInnerEl(comp, onClick, onMouseEnter, ctx) {
      var label = comp.label || 'Button';
      var explicitBg = comp.background;
      var outlined = explicitBg === 'transparent';
      // Default (non-explicit) values route through --cj-btn-* so a page
      // style preset can re-skin buttons; author-explicit background /
      // textColor (incl. the outlined variant) stay plain and win.
      var bg = explicitBg || 'var(--cj-btn-bg, var(--brand-primary))';
      var color = comp.textColor
        || (outlined ? 'var(--brand-primary)' : 'var(--cj-btn-text, #fff)');
      var border = outlined
        ? '1.5px solid var(--brand-primary)'
        : 'var(--cj-btn-border, 1.5px solid transparent)';
      var btn = h('button', {
        onClick: onClick,
        onMouseEnter: onMouseEnter,
        className: 'cj-btn',
        style: {
          flex: 1, minWidth: 0, minHeight: 0,
          padding: '6px 16px',
          border: border,
          background: bg, color: color,
          borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          cursor: ctx.canvasMode ? 'default' : 'pointer',
          fontSize: 12, fontWeight: 600,
          fontFamily: 'inherit', overflow: 'hidden',
        },
      }, label);
      return h('div', {
        style: {
          height: '100%', width: '100%',
          display: 'flex', alignItems: 'stretch',
        },
      }, btn);
    }

    function renderButton(comp, ctx) {
      var clickAndHover = buttonClickAndHoverActions(comp);
      var clickActions = clickAndHover[0];
      var hoverActions = clickAndHover[1];

      var onClick = ctx.canvasMode
        ? null
        : function (event) {
            var caller = makeButtonCaller(comp, event);
            runActions(clickActions, caller, ctx, event);
          };
      var onMouseEnter = ctx.canvasMode || !hoverActions.length
        ? null
        : function (event) {
            var caller = makeButtonCaller(comp, event);
            runActions(hoverActions, caller, ctx, event);
          };

      return wrapCell(comp, buttonInnerEl(comp, onClick, onMouseEnter, ctx), { suppressBg: true });
    }

    function renderIconButton(comp, ctx) {
      var iconName = comp.icon || 'star';
      var iconSize = comp.iconSize || 18;
      var iconColor = comp.iconColor || 'var(--brand-primary)';
      var background = comp.background || 'transparent';

      var clickAndHover = buttonClickAndHoverActions(comp);
      var clickActions = clickAndHover[0];
      var hoverActions = clickAndHover[1];

      var onClick = ctx.canvasMode
        ? null
        : function (event) {
            var caller = makeButtonCaller(comp, event);
            runActions(clickActions, caller, ctx, event);
          };
      var onMouseEnter = ctx.canvasMode || !hoverActions.length
        ? null
        : function (event) {
            var caller = makeButtonCaller(comp, event);
            runActions(hoverActions, caller, ctx, event);
          };

      var btn = h('button', {
        onClick: onClick,
        onMouseEnter: onMouseEnter,
        style: {
          width: '100%', height: '100%',
          background: background, border: 'none',
          cursor: ctx.canvasMode ? 'default' : 'pointer',
          padding: 4,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          color: iconColor,
        },
      }, emitIconSvg(iconName, iconSize));

      return wrapCell(comp, btn, { suppressBg: true });
    }

    // ── input / checkbox (page context) ─────────────────────────────────
    //
    // Page-context inputs are unbound or refer to their own source; we
    // render an editable control without auto-fetching. Inside a Table.row
    // template or Detail.layout, the parent emitter wraps the cell with
    // row context and uses a row-context branch (ported later).

    function renderInput(comp, ctx) {
      var mode = comp.mode || 'plain';
      var placeholder = comp.placeholder || '';
      var readOnly = !!comp.readOnly;
      var triggers = comp.triggers || [];
      var changeActions = triggersForEvent(triggers, 'onChange');
      var blurActions = triggersForEvent(triggers, 'onBlur');
      var focusActions = triggersForEvent(triggers, 'onFocus');
      var hoverActions = triggersForEvent(triggers, 'onHover');
      var enterActions = triggersForEvent(triggers, 'onEnterKey');

      function caller(event) {
        return {
          kind: 'input',
          id: comp.id || '',
          element: event && event.currentTarget,
          cell: document.getElementById('cj-cmp-' + (comp.id || '')),
          value: event && event.target ? event.target.value : null,
        };
      }

      // cj-input + --cj-input-* are the style-preset hooks for form
      // controls; the fallbacks are the pre-preset look.
      var inputStyle = {
        width: '100%', height: '100%',
        padding: '6px 10px',
        background: 'var(--cj-input-bg, var(--brand-bg))',
        color: 'var(--cj-input-text, var(--brand-text))',
        border: 'var(--cj-input-border, 1px solid var(--brand-border))',
        borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
        outline: 'none', fontSize: 13,
        boxSizing: 'border-box',
      };

      var wrap = function (control) {
        return wrapCell(comp, h('div', {
          style: {
            width: '100%', height: '100%',
            display: 'flex', alignItems: 'center',
          },
        }, control));
      };

      var onEvents = ctx.canvasMode ? {} : {
        onChange: changeActions.length
          ? function (e) { runActions(changeActions, caller(e), ctx, e); }
          : undefined,
        onBlur: blurActions.length
          ? function (e) { runActions(blurActions, caller(e), ctx, e); }
          : undefined,
        onFocus: focusActions.length
          ? function (e) { runActions(focusActions, caller(e), ctx, e); }
          : undefined,
        onMouseEnter: hoverActions.length
          ? function (e) { runActions(hoverActions, caller(e), ctx, e); }
          : undefined,
        onKeyDown: enterActions.length
          ? function (e) {
              if (e.key === 'Enter') runActions(enterActions, caller(e), ctx, e);
            }
          : undefined,
      };

      if (mode === 'dropdown') {
        var opts = (comp.options || []).map(function (o, i) {
          return h('option', { key: i, value: o.value },
            o.label != null ? o.label : o.value);
        });
        opts.unshift(h('option', { key: '__placeholder', value: '' },
          placeholder || 'Select…'));
        var select = h('select', Object.assign({
          className: 'cj-input',
          disabled: readOnly || ctx.canvasMode,
          defaultValue: '',
          style: inputStyle,
        }, onEvents), opts);
        return wrap(select);
      }

      // plain
      var input = h('input', Object.assign({
        className: 'cj-input',
        type: 'text',
        placeholder: placeholder,
        readOnly: readOnly || ctx.canvasMode,
        style: inputStyle,
      }, onEvents));
      return wrap(input);
    }

    function renderCheckbox(comp, ctx) {
      var triggers = comp.triggers || [];
      var changeActions = triggersForEvent(triggers, 'onChange');
      var label = comp.label || '';

      function caller(event) {
        return {
          kind: 'checkbox',
          id: comp.id || '',
          element: event && event.currentTarget,
          cell: document.getElementById('cj-cmp-' + (comp.id || '')),
          value: event && event.target ? !!event.target.checked : null,
        };
      }

      var onChange = ctx.canvasMode || !changeActions.length
        ? undefined
        : function (e) { runActions(changeActions, caller(e), ctx, e); };

      var box = h('input', {
        type: 'checkbox',
        disabled: ctx.canvasMode,
        onChange: onChange,
        style: { margin: 0, cursor: ctx.canvasMode ? 'default' : 'pointer' },
      });

      return wrapCell(comp, h('div', {
        style: {
          height: '100%',
          display: 'inline-flex', alignItems: 'center', gap: 8,
          padding: '0 8px',
        },
      }, [
        h(React.Fragment, { key: 'box' }, box),
        label
          ? h('span', { key: 'lbl', style: { fontSize: 13 } }, label)
          : null,
      ]));
    }

    // ── blockText ────────────────────────────────────────────────────────
    //
    // Three modes:
    //   1. Authored — comp.text is HTML, rendered directly.
    //   2. SQL bound — source.kind='table' + field. Fetch one row, render
    //      row[field] as HTML.
    //   3. MCP resource bound — source.kind='mcp_resource' + uri. POST to
    //      the invoke endpoint, render content.
    // In canvas mode, bound modes render a static placeholder (matches the
    // canvas's MockBlockText "binding label" preview).

    function renderBlockText(comp, ctx) {
      var src = comp.source;
      var srcKind = (src && src.kind) || 'table';
      var field = comp.field || '';

      // Canvas-mode preview for bound modes.
      if (ctx.canvasMode && src && (field || src.uri)) {
        return wrapCell(comp, h('div', {
          style: {
            height: '100%', padding: 12,
            display: 'flex', flexDirection: 'column', gap: 6,
            fontSize: 11, color: 'var(--brand-text-secondary)',
          },
        }, [
          h('div', { key: 'lbl' }, [
            src.table || src.uri || '',
            h('span', {
              key: 'f',
              style: { color: 'var(--brand-primary)' },
            }, '.' + field),
            h('span', {
              key: 'mode',
              style: { marginLeft: 6, fontStyle: 'italic' },
            }, '(rendered ' + (srcKind === 'mcp_resource' ? 'MCP' : 'HTML') + ')'),
          ]),
        ]));
      }

      // MCP resource bound — fetch via the invoke endpoint.
      if (src && srcKind === 'mcp_resource' && src.uri) {
        return h(McpResourceBlock, {
          key: comp.id,
          comp: comp, connId: src.connectionId, uri: src.uri,
          renderAs: comp.renderAs || 'plain',
        });
      }

      // SQL bound — fetch one row, render row[field] as HTML.
      if (src && field) {
        var parts = qualifiedSplit(src);
        return h(SqlBoundBlock, {
          key: comp.id, comp: comp,
          conn: parts[0], schema: parts[1], table: parts[2], field: field,
        });
      }

      // Authored — comp.text is HTML.
      var html = comp.text || '';
      return wrapCell(comp, h('div', {
        dangerouslySetInnerHTML: { __html: html },
        style: { padding: 12, height: '100%', overflow: 'auto' },
      }));
    }

    function SqlBoundBlock(props) {
      var comp = props.comp;
      var stateHook = React.useState({ html: '', loading: true, error: null });
      var s = stateHook[0]; var setS = stateHook[1];
      React.useEffect(function () {
        var cancelled = false;
        fetch('/data/' + props.conn + '/' + props.schema + '/' + props.table + '?limit=1')
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (cancelled) return;
            var row = (rows && rows[0]) || {};
            setS({ html: row[props.field] || '', loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ html: '', loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, []);
      var inner = s.loading
        ? h('div', { style: { padding: 8, color: 'var(--brand-text-secondary)' } }, 'Loading…')
        : s.error
          ? h('div', { style: { padding: 8, color: '#b00' } }, s.error)
          : h('div', {
              dangerouslySetInnerHTML: { __html: s.html },
              style: { padding: 12 },
            });
      return wrapCell(comp, inner);
    }

    function McpResourceBlock(props) {
      var comp = props.comp;
      var stateHook = React.useState({ content: '', loading: true, error: null });
      var s = stateHook[0]; var setS = stateHook[1];
      React.useEffect(function () {
        var cancelled = false;
        fetch('/data/mcp/' + props.connId + '/invoke', {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: 'resource', uri: props.uri }),
        })
          .then(function (r) {
            if (r.status === 403) {
              return r.json().then(function (j) {
                throw new Error('Permission denied: ' + (j.detail || ''));
              });
            }
            if (!r.ok) {
              return r.text().then(function (t) {
                throw new Error('HTTP ' + r.status + ': ' + t);
              });
            }
            return r.json();
          })
          .then(function (data) {
            if (cancelled) return;
            setS({ content: (data && data.content) || '', loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ content: '', loading: false, error: String(e.message || e) });
          });
        return function () { cancelled = true; };
      }, []);

      var content;
      if (s.loading) {
        content = h('div', {
          style: { padding: 8, color: 'var(--brand-text-secondary)' },
        }, 'Loading…');
      } else if (s.error) {
        content = h('div', { style: { padding: 8, color: '#b00' } }, s.error);
      } else if (props.renderAs === 'markdown') {
        var md = window.marked
          ? window.marked.parse(s.content || '')
          : '<pre>' + (s.content || '') + '</pre>';
        content = h('div', {
          className: 'mcp-md',
          style: { padding: 12, height: '100%', overflow: 'auto' },
          dangerouslySetInnerHTML: { __html: md },
        });
      } else if (props.renderAs === 'html') {
        content = h('div', {
          className: 'mcp-html',
          style: { padding: 12, height: '100%', overflow: 'auto' },
          dangerouslySetInnerHTML: { __html: s.content || '' },
        });
      } else {
        content = h('div', {
          style: {
            padding: 12, whiteSpace: 'pre-wrap',
            fontFamily: 'var(--brand-font-body)',
            height: '100%', overflow: 'auto',
          },
        }, s.content);
      }
      return wrapCell(comp, content);
    }

    // ── Source-inheritance match (shared by Table row cells + Detail inner)
    //
    // An inner cell inherits its container's source when its own `source`
    // is absent or empty; otherwise we accept either the qualified
    // ('schema.table') or bare ('table') form because the AI emits these
    // inconsistently. Only a different explicit table is treated as a
    // foreign binding.
    function sourcesMatch(src, parentTable) {
      var srcTable = (src && src.table) || '';
      if (!srcTable) return true;
      if (srcTable === parentTable) return true;
      var bare = parentTable.indexOf('.') >= 0
        ? parentTable.slice(parentTable.lastIndexOf('.') + 1)
        : parentTable;
      return srcTable === bare;
    }

    // ── Filter plumbing (shared by data widgets) ─────────────────────────
    //
    // Every data widget (Table, CardGrid, Kanban, KPI, Chart) subscribes
    // to filter events for its qualified source. A FilterBar sharing the
    // same source publishes a `{fieldName: {value, type}}` map; widgets
    // narrow their fetched rows accordingly. Mirrors _cjApplyFilters +
    // _cj_filter_subscribe_block in wireframe_render.py.

    function applyFilters(rows, filters) {
      if (!rows || !filters) return rows || [];
      var keys = Object.keys(filters);
      if (keys.length === 0) return rows;
      return rows.filter(function (row) {
        for (var i = 0; i < keys.length; i++) {
          var key = keys[i];
          var spec = filters[key];
          if (!spec) continue;
          var v = spec.value;
          if (v == null || v === '') continue;
          var cell = row[key];
          if (spec.type === 'search') {
            if (cell == null) return false;
            if (String(cell).toLowerCase().indexOf(String(v).toLowerCase()) < 0) return false;
          } else {
            // dropdown: exact-match
            if (String(cell) !== String(v)) return false;
          }
        }
        return true;
      });
    }

    function useFilters(qualified) {
      var fst = React.useState({});
      var filters = fst[0]; var setFilters = fst[1];
      React.useEffect(function () {
        if (!qualified || !window.Conjure || !window.Conjure.bus) return undefined;
        return window.Conjure.bus.subscribe('filter', function (payload) {
          if (!payload || payload.source !== qualified) return;
          setFilters(payload.filters || {});
        });
      }, []);
      return filters;
    }

    // Reload nonce: subscribe to the 'refresh' bus and bump a counter when a
    // 'refresh' event arrives for this widget's table (or with no table =
    // refresh all). Widgets thread the returned nonce into their fetch
    // effect's deps so a modal Submit/Delete (which emits 'refresh' after a
    // successful write) reloads the list. Mirrors _cj_refresh_subscribe_block
    // in wireframe_render.py.
    function useReloadNonce(qualified) {
      var nst = React.useState(0);
      var nonce = nst[0]; var setNonce = nst[1];
      React.useEffect(function () {
        if (!window.Conjure || !window.Conjure.bus) return undefined;
        return window.Conjure.bus.subscribe('refresh', function (payload) {
          var t = payload && payload.table;
          if (!t || t === qualified) setNonce(function (n) { return n + 1; });
        });
      }, []);
      return nonce;
    }

    // ── Hub-selection scoping (child auto-scope) ─────────────────────────
    //
    // A record-emit FilterBar field turns its bound table into a page
    // "hub": picking a row writes the page-wide Conjure.selection. Every
    // data widget whose table has exactly ONE to_one catalog join to a
    // hub auto-narrows its rows to the selected record (widget.fk ===
    // selection.id). Zero joins → nothing wires. Two or more joins to
    // the same hub (assigned_to AND created_by → users) → ambiguous, so
    // nothing wires either: fail visibly, never guess. Mirrors
    // _scope_defs_for / _cj_scope_block / _cjApplyScope in
    // wireframe_render.py.

    function applyScope(rows, scopes) {
      if (!rows || !scopes || !scopes.length) return rows || [];
      return rows.filter(function (row) {
        return scopes.every(function (sc) {
          if (!sc.sel) return true;
          return String(row[sc.fk]) === String(sc.sel.id);
        });
      });
    }

    // ── Dotted (one-hop joined) bound fields ─────────────────────────────
    //
    // A widget bound to `assignee.name` needs the server to resolve the
    // join — plain /data/<t> only returns direct columns. When any bound
    // field is dotted, the fetch appends `?fields=*,<refs>`; rows come
    // back with flat 'label.tail' keys that row[field] reads directly.
    // Mirrors _dotted_bound_fields / _fields_qs in wireframe_render.py.

    var SCALAR_FIELD_PROPS = {
      kanban: ['groupBy', 'titleField'],
      cardGrid: ['titleField', 'imageField'],
      kpi: ['metric', 'metric2', 'sparklineField', 'sparklineDateField'],
      chart: ['xAxis', 'yAxis', 'seriesField'],
    };
    var SHORTHAND_TOKEN_RE = /\{\{([A-Za-z0-9_]+\.[A-Za-z0-9_]+)\}\}/g;

    function dottedBoundFields(comp) {
      var kind = comp.kind || '';
      var refs = {};
      function maybe(v) {
        if (typeof v === 'string' && v.split('.').length === 2
            && v[0] !== '.' && v[v.length - 1] !== '.') {
          refs[v] = true;
        }
      }
      (SCALAR_FIELD_PROPS[kind] || []).forEach(function (p) { maybe(comp[p]); });
      (comp.bodyFields || []).forEach(maybe);
      if (kind === 'table') {
        var scan = function (comps) {
          (comps || []).forEach(function (c) {
            if (!c) return;
            maybe(c.field);
            if (typeof c.text === 'string') {
              var m;
              SHORTHAND_TOKEN_RE.lastIndex = 0;
              while ((m = SHORTHAND_TOKEN_RE.exec(c.text)) !== null) refs[m[1]] = true;
            }
            if (c.headerStrip) scan(c.headerStrip.components);
            if (c.rowTemplate) scan(c.rowTemplate.components);
            if (c.layout && c.layout.components) scan(c.layout.components);
            (c.tabs || []).forEach(function (tab) { scan((tab || {}).components); });
          });
        };
        if (comp.headerStrip) scan(comp.headerStrip.components);
        if (comp.rowTemplate) scan(comp.rowTemplate.components);
      }
      return Object.keys(refs).sort();
    }

    function fieldsQs(comp) {
      var refs = dottedBoundFields(comp);
      if (!refs.length) return '';
      return '?fields=' + ['*'].concat(refs).join(',');
    }

    function scopeDefsFor(conn, qualified, ctx) {
      // Canvas authoring shows mock content — never the runtime blank
      // state or selection-narrowed rows.
      if (ctx && ctx.canvasMode) return [];
      var hubs = (ctx && ctx.recordHubs) || {};
      var hubNames = Object.keys(hubs);
      if (!hubNames.length || !qualified) return [];
      var cat = (ctx && ctx.schemaCatalog && ctx.schemaCatalog[conn]) || {};
      var joins = cat.joins || [];
      var defs = [];
      hubNames.forEach(function (hub) {
        // A widget bound to the hub itself isn't scoped by it — the
        // selection is *of* its rows (highlight, not filter).
        if (hub === qualified) return;
        // Joins arrive in one of two shapes: the raw DB catalog
        // ({left_schema, left_table: 'bare'}) or the page-schema payload
        // ({left_table: 'schema.table'}, already permission-filtered).
        var jq = function (j, schemaKey, tableKey) {
          var t = j[tableKey] || '';
          if (t.indexOf('.') >= 0) return t;
          return (j[schemaKey] || '') + '.' + t;
        };
        var matches = joins.filter(function (j) {
          return jq(j, 'left_schema', 'left_table') === qualified
            && jq(j, 'right_schema', 'right_table') === hub
            && (j.cardinality || 'to_one') === 'to_one'
            && (j.enabled !== false);
        });
        if (matches.length !== 1 || !matches[0].left_column) return;
        var meta = hubs[hub] || {};
        var label = hub.split('.').pop();
        defs.push({
          hub: hub,
          fk: matches[0].left_column,
          empty: meta.empty || 'all',
          label: label,
          // Blank-state copy differs by hub origin: a FilterBar hub has a
          // visible selector to point at; a detail-derived hub doesn't.
          msg: meta.src === 'detail'
            ? 'Select a ' + label + ' record to see rows'
            : 'Filter by ' + label + ' to see rows',
        });
      });
      return defs;
    }

    // Selection-state map for a set of scope defs: { hubQualified:
    // {id, record} | null }. Reads current values at mount (a selector
    // may fire before this widget mounts), then tracks changes.
    function useScopeSel(defs) {
      var st = React.useState({});
      var sel = st[0]; var setSel = st[1];
      React.useEffect(function () {
        if (!defs.length || !window.Conjure || !window.Conjure.selection) return undefined;
        var init = {};
        defs.forEach(function (d) {
          var cur = window.Conjure.selection.get(d.hub, null);
          if (cur) init[d.hub] = cur;
        });
        if (Object.keys(init).length) {
          setSel(function (p) { return Object.assign({}, p, init); });
        }
        return window.Conjure.selection.subscribe(function (t, slot, next) {
          if (slot !== 'primary') return;
          if (!defs.some(function (d) { return d.hub === t; })) return;
          setSel(function (p) { var n = Object.assign({}, p); n[t] = next; return n; });
        });
      }, []);
      return sel;
    }

    function makeScopes(defs, sel) {
      return defs.map(function (d) {
        return { fk: d.fk, sel: sel[d.hub] || null, empty: d.empty, hub: d.hub, label: d.label };
      });
    }

    function scopeBlankInfo(defs, sel) {
      var label = '';
      var blank = defs.some(function (d) {
        if (d.empty === 'none' && !sel[d.hub]) { label = label || d.msg; return true; }
        return false;
      });
      return { blank: blank, label: label };
    }

    // One-stop hook for single-table widgets. Returns
    // { scopes, blank, blankLabel }.
    function useScopes(conn, qualified, ctx) {
      var defs = scopeDefsFor(conn, qualified, ctx);
      var sel = useScopeSel(defs);
      var info = scopeBlankInfo(defs, sel);
      return { scopes: makeScopes(defs, sel), blank: info.blank, blankLabel: info.label };
    }

    // `label` is the full blank-state message — the scope def composes it
    // (FilterBar vs detail hubs word it differently).
    function scopeBlankEl(label) {
      return h('div', {
        style: {
          height: '100%', display: 'flex', alignItems: 'center',
          justifyContent: 'center', padding: 12,
          color: 'var(--brand-text-secondary)',
        },
      }, label);
    }

    // ── kpi ──────────────────────────────────────────────────────────────
    //
    // Large-number tile. Fetches the source, computes the aggregation
    // client-side, formats with prefix/suffix/decimals. Modes: simple,
    // ratio, percentOfTotal, percentChange.

    function renderKpi(comp, ctx) {
      var src = comp.source || {};
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound KPI'));
      }
      return h(KpiCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function KpiCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = schema + '.' + table;
      var mode = comp.mode || 'simple';
      var metric = comp.metric || '';
      var agg = comp.aggregation || 'sum';
      var metric2 = comp.metric2 || '';
      var agg2 = comp.aggregation2 || 'count';
      var prefix = comp.prefix || '';
      var suffix = comp.suffix || '';
      var decimals = comp.decimals;
      var label = comp.label || '';

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];
      var filters = useFilters(qualified);
      var scope = useScopes(conn, qualified, ctx);
      var reloadNonce = useReloadNonce(qualified);

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (!cancelled) setS({ rows: rows || [], loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, [reloadNonce]);

      function aggregate(rows, field, op) {
        if (op === 'count') return rows.length;
        if (op === 'distinctCount') {
          var seen = {};
          for (var i = 0; i < rows.length; i++) seen[rows[i][field]] = true;
          return Object.keys(seen).length;
        }
        var vals = rows.map(function (r) { return Number(r[field]); })
                       .filter(function (v) { return !isNaN(v); });
        if (vals.length === 0) return 0;
        if (op === 'sum') return vals.reduce(function (a, b) { return a + b; }, 0);
        if (op === 'avg') return vals.reduce(function (a, b) { return a + b; }, 0) / vals.length;
        if (op === 'min') return Math.min.apply(null, vals);
        if (op === 'max') return Math.max.apply(null, vals);
        if (op === 'median') {
          var sorted = vals.slice().sort(function (a, b) { return a - b; });
          var mid = Math.floor(sorted.length / 2);
          return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
        }
        return 0;
      }

      function format(n) {
        var d = decimals;
        if (d == null) d = (mode === 'simple') ? 0 : (mode === 'ratio') ? 2 : 1;
        if (mode === 'percentOfTotal' || mode === 'percentChange') n = n * 100;
        var fixed = (typeof n === 'number' && isFinite(n)) ? n.toFixed(d) : '—';
        var sp = fixed.split('.');
        sp[0] = sp[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
        fixed = sp.join('.');
        var autoSuffix = (mode === 'percentOfTotal' || mode === 'percentChange') ? '%' : '';
        return prefix + fixed + (autoSuffix || suffix);
      }

      var visibleRows = applyScope(applyFilters(s.rows, filters), scope.scopes);
      var v = 0;
      if (!s.loading && !s.error) {
        if (mode === 'simple') v = aggregate(visibleRows, metric, agg);
        else if (mode === 'ratio' || mode === 'percentOfTotal') {
          var num = aggregate(visibleRows, metric, agg);
          var denom = aggregate(visibleRows, metric2 || metric, agg2);
          v = denom !== 0 ? num / denom : 0;
        }
      }

      var inner;
      if (scope.blank) {
        inner = scopeBlankEl(scope.blankLabel);
      } else if (s.loading) {
        inner = h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, '…');
      } else if (s.error) {
        inner = h('div', { style: { padding: 12, color: '#b00' } }, s.error);
      } else {
        inner = h('div', {
          style: {
            height: '100%',
            display: 'flex', flexDirection: 'column',
            alignItems: 'center', justifyContent: 'center',
            padding: 12,
          },
        }, [
          h('div', {
            key: 'val',
            className: 'cj-kpi-value',
            style: {
              fontSize: 36, fontWeight: 700,
              fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))',
              color: 'var(--cj-kpi-value-color, var(--brand-text))',
            },
          }, format(v)),
          label
            ? h('div', {
                key: 'lbl',
                className: 'cj-kpi-label',
                style: {
                  marginTop: 4, fontSize: 12,
                  color: 'var(--cj-kpi-label-color, var(--brand-text-secondary))',
                },
              }, label)
            : null,
        ]);
      }
      return wrapCell(comp, inner);
    }

    // ── tabs ─────────────────────────────────────────────────────────────
    //
    // Tabbed UI. Inner grid is derived from the outer tabs widget's
    // colSpan/rowSpan (minus one row for the tab strip). Three styles:
    // traditional, pills, underline. onTabChange triggers fire when the
    // user switches tabs.

    function renderTabs(comp, ctx) {
      return h(TabsCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function TabsCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var st = React.useState(0);
      var activeIdx = st[0]; var setActiveIdx = st[1];
      var gl = comp.gridLayout || {};
      var innerCols = parseInt(gl.colSpan, 10) || 12;
      var innerRows = Math.max(1, (parseInt(gl.rowSpan, 10) || 6) - 1);
      var tabs = comp.tabs || [];
      var style = comp.tabStyle || 'traditional';
      var colors = comp.tabColors || {};
      // Defaults route through --cj-tab-* so a style preset can re-skin
      // tabs (style_presets.js tab/tabSelected/tabContent/tabStrip slots);
      // author-set tabColors stay plain and always win.
      var contentBg = colors.contentBg
        || 'var(--cj-tab-content-bg, var(--brand-bg))';
      var tabUnselBg = colors.tabUnselectedBg
        || (style === 'pills'
              ? 'var(--cj-tab-bg, transparent)'
              : 'var(--cj-tab-bg, color-mix(in srgb, var(--brand-text-secondary) 8%, transparent 92%))');
      var tabSelBg = colors.tabSelectedBg || 'var(--cj-tab-sel-bg, var(--brand-primary))';
      // Traditional active tabs match the content pane (that's the point
      // of the traditional shape) unless a preset/author says otherwise.
      var tabSelBgTraditional = colors.tabSelectedBg
        || (colors.contentBg
              ? colors.contentBg
              : 'var(--cj-tab-sel-bg, var(--cj-tab-content-bg, var(--brand-bg)))');
      var textSel = colors.textSelected || 'var(--cj-tab-sel-text, var(--brand-text))';
      var textUnsel = colors.textUnselected || 'var(--cj-tab-text, var(--brand-text-secondary))';
      var underlineColor = colors.underlineColor || 'var(--cj-tab-underline, var(--brand-primary))';

      var tabChangeActions = triggersForEvent(comp.triggers, 'onTabChange');

      function tabBtnStyle(i) {
        if (style === 'traditional') {
          return {
            padding: '6px 12px', cursor: 'pointer',
            border: 'var(--cj-tab-border, 1px solid var(--brand-border))',
            borderBottom: 'none',
            borderTopLeftRadius: 6, borderTopRightRadius: 6,
            // Only the ACTIVE tab overlaps downward — it must cover the
            // content pane's top border to read as an open folder tab.
            // Overlap size comes from the preset (--cj-tab-overlap) so
            // thick-bordered presets can cut a deeper notch. Inactive
            // tabs sit ON the line.
            marginBottom: activeIdx === i ? 'var(--cj-tab-overlap, -1px)' : 0,
            background: activeIdx === i ? tabSelBgTraditional : tabUnselBg,
            color: activeIdx === i ? textSel : textUnsel,
            fontWeight: activeIdx === i ? 600 : 400,
          };
        }
        if (style === 'pills') {
          return {
            padding: '6px 12px', cursor: 'pointer',
            border: 'var(--cj-tab-border, none)',
            borderRadius: 6,
            background: activeIdx === i ? tabSelBg : tabUnselBg,
            color: activeIdx === i ? textSel : textUnsel,
            fontWeight: activeIdx === i ? 600 : 400,
          };
        }
        // underline
        return {
          padding: '6px 12px', cursor: 'pointer',
          background: 'transparent', border: 'none',
          borderBottom: activeIdx === i ? ('2px solid ' + underlineColor) : 'none',
          marginBottom: -1,
          color: activeIdx === i ? textSel : textUnsel,
          fontWeight: activeIdx === i ? 600 : 400,
        };
      }
      var stripStyle = {
        display: 'flex', flexWrap: 'wrap', gap: 4, flex: '0 0 auto',
      };
      if (style !== 'pills') {
        stripStyle.borderBottom = 'var(--cj-tabstrip-border, 1px solid var(--brand-border))';
      }

      var stripChildren = tabs.map(function (t, i) {
        var tid = t.id || ('tab-' + i);
        return h('button', {
          key: tid,
          'data-cj-id': tid,
          className: 'cj-tab' + (activeIdx === i ? ' cj-selected' : ''),
          onClick: function (event) {
            setActiveIdx(i);
            if (tabChangeActions.length) {
              var caller = {
                kind: 'tabs', id: comp.id || '',
                element: event && event.currentTarget,
                cell: document.getElementById('cj-cmp-' + (comp.id || '')),
                activeTabIndex: i, activeTabId: tid,
              };
              runActions(tabChangeActions, caller, ctx, event);
            }
          },
          style: tabBtnStyle(i),
        }, t.label || ('Tab ' + (i + 1)));
      });

      var panel = null;
      var active = tabs[activeIdx];
      if (active) {
        var kids = (active.components || []).map(function (c) {
          // Tab inner components inherit the tabs widget's inner grid.
          return renderComponent(c, ctx);
        });
        panel = h('div', {
          className: 'cj-tab-content',
          style: {
            flex: '1 1 auto', display: 'grid',
            gridTemplateColumns: 'repeat(' + innerCols + ', 1fr)',
            gridTemplateRows: 'repeat(' + innerRows + ', 1fr)',
            minHeight: 0, background: contentBg,
          },
        }, kids);
      }

      var inner = h('div', {
        style: {
          height: '100%', display: 'flex', flexDirection: 'column',
          minHeight: 0,
        },
      }, [
        h('div', { key: 'strip', className: 'cj-tabstrip', style: stripStyle }, stripChildren),
        h(React.Fragment, { key: 'panel' }, panel),
      ]);
      return wrapCell(comp, inner);
    }

    function renderBottomTabs(comp, ctx) {
      // Same logic as renderTabs but tab strip rendered below the panel.
      // Reuses TabsCell with a `bottom: true` flag.
      return h(BottomTabsCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function BottomTabsCell(props) {
      // Identical to TabsCell except strip is rendered after the panel.
      var comp = props.comp; var ctx = props.ctx;
      var st = React.useState(0);
      var activeIdx = st[0]; var setActiveIdx = st[1];
      var gl = comp.gridLayout || {};
      var innerCols = parseInt(gl.colSpan, 10) || 12;
      var innerRows = Math.max(1, (parseInt(gl.rowSpan, 10) || 6) - 1);
      var tabs = comp.tabs || [];
      var colors = comp.tabColors || {};
      var contentBg = colors.contentBg || 'var(--brand-bg)';
      var textSel = colors.textSelected || 'var(--brand-text)';
      var textUnsel = colors.textUnselected || 'var(--brand-text-secondary)';
      var tabChangeActions = triggersForEvent(comp.triggers, 'onTabChange');

      var stripChildren = tabs.map(function (t, i) {
        var tid = t.id || ('tab-' + i);
        return h('button', {
          key: tid,
          'data-cj-id': tid,
          onClick: function (event) {
            setActiveIdx(i);
            if (tabChangeActions.length) {
              var caller = {
                kind: 'bottomTabs', id: comp.id || '',
                element: event && event.currentTarget,
                cell: document.getElementById('cj-cmp-' + (comp.id || '')),
                activeTabIndex: i, activeTabId: tid,
              };
              runActions(tabChangeActions, caller, ctx, event);
            }
          },
          style: {
            padding: '6px 12px', cursor: 'pointer',
            background: 'transparent', border: 'none',
            borderTop: activeIdx === i ? '2px solid var(--brand-primary)' : 'none',
            marginTop: -1,
            color: activeIdx === i ? textSel : textUnsel,
            fontWeight: activeIdx === i ? 600 : 400,
            flex: 1,
          },
        }, t.label || ('Tab ' + (i + 1)));
      });

      var active = tabs[activeIdx];
      var panel = active ? h('div', {
        style: {
          flex: '1 1 auto', display: 'grid',
          gridTemplateColumns: 'repeat(' + innerCols + ', 1fr)',
          gridTemplateRows: 'repeat(' + innerRows + ', 1fr)',
          minHeight: 0, background: contentBg,
        },
      }, (active.components || []).map(function (c) {
        return renderComponent(c, ctx);
      })) : null;

      var inner = h('div', {
        style: {
          height: '100%', display: 'flex', flexDirection: 'column',
          minHeight: 0,
        },
      }, [
        h(React.Fragment, { key: 'panel' }, panel),
        h('div', {
          key: 'strip',
          style: {
            display: 'flex', flexWrap: 'wrap', gap: 0,
            flex: '0 0 auto',
            borderTop: '1px solid var(--brand-border)',
          },
        }, stripChildren),
      ]);
      return wrapCell(comp, inner);
    }

    // ── table ────────────────────────────────────────────────────────────
    //
    // Three paths: MCP-tool source (auto-render via /data/mcp/invoke),
    // unbound (placeholder), and SQL (headerStrip + rowTemplate per row).
    // Row clicks publish selection to the Conjure store + run the
    // configured rowAction + fire onRowClick triggers. Row cells inherit
    // the table's source — same inheritance rule as Detail inner cells.

    function renderTable(comp, ctx) {
      var src = comp.source || {};
      var srcKind = src.kind || 'table';
      if (srcKind === 'mcp_tool' && src.tool && src.connectionId) {
        return h(TableMcp, { key: comp.id, comp: comp, ctx: ctx });
      }
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound table'));
      }
      return h(TableSql, { key: comp.id, comp: comp, ctx: ctx });
    }

    function TableSql(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = schema ? schema + '.' + table : table;
      var rowId = cjRowIdFn(ctx, conn, qualified);
      var rowTemplate = comp.rowTemplate || {};
      var headerStrip = comp.headerStrip || {};
      var cols = parseInt(rowTemplate.cols, 10) || 12;
      var rtRows = parseInt(rowTemplate.rows, 10) || 1;
      var rowHeight = parseInt(rowTemplate.rowHeightPx, 10) || 44;
      var rowAction = comp.rowAction || 'detail';
      var rowActionTarget = comp.rowActionTarget || '';
      var rowClickTriggers = triggersForEvent(comp.triggers, 'onRowClick');
      var title = comp.title;

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];
      var filters = useFilters(qualified);
      var scope = useScopes(conn, qualified, ctx);
      var reloadNonce = useReloadNonce(qualified);
      // Row highlight — drives the .cj-selected class that style presets
      // skin (rowSelected slot). Derived from the page-wide selection
      // store (not just local clicks) so row buttons and sibling widgets
      // selecting the same record light the row too.
      var selSt = React.useState(null);
      var selectedRowId = selSt[0]; var setSelectedRowId = selSt[1];
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!window.Conjure || !window.Conjure.selection) return undefined;
        // Read current selection at mount — row-click navigation can
        // remount this component, and subscribe() only reports FUTURE
        // changes; without the initial read the highlight is lost.
        var cur = window.Conjure.selection.get(qualified, null);
        if (cur) setSelectedRowId(cur.id);
        return window.Conjure.selection.subscribe(function (t, slot, next) {
          if (t !== qualified || slot !== 'primary') return;
          setSelectedRowId(next ? next.id : null);
        });
      }, []);

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (!cancelled) setS({ rows: rows || [], loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, [reloadNonce]);

      if (scope.blank) {
        return wrapCell(comp, scopeBlankEl(scope.blankLabel));
      }
      if (s.loading) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading…'));
      }
      if (s.error) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: '#b00' },
        }, 'Failed to load: ' + s.error));
      }

      var visibleRows = applyScope(applyFilters(s.rows, filters), scope.scopes);

      function rowOnClick(row) {
        return function (event) {
          if (ctx.canvasMode) return;
          setSelectedRowId(rowId(row));
          // Publish selection then run rowAction then fire onRowClick triggers.
          if (window.Conjure && window.Conjure.selection) {
            window.Conjure.selection.set(qualified, null, { id: rowId(row), record: row });
          }
          if (rowAction === 'openModal' && rowActionTarget) {
            window.dispatchEvent(new CustomEvent('cj-open-modal', {
              detail: { id: rowActionTarget, context: row },
            }));
          } else if (rowAction === 'edit' || rowAction === 'detail') {
            if (window.Conjure && window.Conjure.router) {
              window.Conjure.router.go(table + '/' + rowId(row));
            }
          }
          if (rowClickTriggers.length) {
            var caller = {
              kind: 'table', id: comp.id || '',
              element: event && event.currentTarget,
              cell: document.getElementById('cj-cmp-' + (comp.id || '')),
              row: row,
            };
            runActions(rowClickTriggers, caller, ctx, event);
          }
        };
      }

      var headerCells = (headerStrip.components || []).map(function (c) {
        return renderTableHeaderCell(c, qualified, ctx);
      });

      var bodyRows = visibleRows.map(function (row) {
        var cells = (rowTemplate.components || []).map(function (c) {
          return renderTableRowCell(c, qualified, comp.source, row, ctx);
        });
        return h('tr', {
          key: rowId(row),
          onClick: rowOnClick(row),
          className: 'cj-row' + (selectedRowId === rowId(row) ? ' cj-selected' : ''),
          style: {
            display: 'grid',
            gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
            gridTemplateRows: 'repeat(' + rtRows + ', 1fr)',
            height: (rowHeight * rtRows) + 'px',
            borderBottom: 'var(--cj-row-border, 1px solid var(--brand-border))',
            cursor: (rowAction === 'none' || ctx.canvasMode) ? 'default' : 'pointer',
            // Overlay-scrollbar gutter — see the thead comment.
            paddingRight: 12,
            boxSizing: 'border-box',
          },
        }, cells);
      });

      var inner = h('div', {
        style: { height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 },
      }, [
        title
          ? h('h3', {
              key: 'title',
              className: 'cj-widget-title',
              style: { margin: '0 0 8px 0', fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))' },
            }, title)
          : null,
        // Frozen header lives OUTSIDE the scroll container (own table,
        // not position: sticky) so the scrollbar track starts below it
        // instead of running up the header's right edge. Column
        // alignment holds because header and body rows share the same
        // repeat(cols, 1fr) grid + 12px scrollbar gutter.
        h('table', {
          key: 'headtable',
          style: { width: '100%', borderCollapse: 'separate', borderSpacing: 0 },
        }, h('thead', null,
          h('tr', {
            className: 'cj-thead',
            style: {
              display: 'grid',
              gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
              background: 'var(--cj-thead-bg, ' + bgExpr(comp) + ')',
              borderBottom: 'var(--cj-thead-border, 1px solid var(--brand-border))',
              // Right padding reserves the overlay-scrollbar zone (macOS
              // overlay bars float over content and CANNOT be forced to
              // take layout space). Padding sits INSIDE the row, so the
              // background still paints edge-to-edge while cells clear
              // the bar. Matches the body rows.
              paddingRight: 12,
            },
          }, headerCells))),
        h('div', {
          key: 'scroll',
          // cj-scroll = slim styled scrollbar (shell CSS). Styling a
          // webkit scrollbar makes it CLASSIC (takes layout space), so
          // it can no longer float over the rightmost cells. overflowX
          // hidden: a 1fr grid never legitimately scrolls sideways.
          className: 'cj-scroll',
          style: { flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden' },
        }, h('table', {
          style: { width: '100%', borderCollapse: 'separate', borderSpacing: 0 },
        }, h('tbody', { key: 'tbody' }, bodyRows))),
      ]);

      return wrapCell(comp, inner);
    }

    function TableMcp(props) {
      var comp = props.comp; var ctx = props.ctx;
      var src = comp.source || {};
      var connId = src.connectionId;
      var tool = src.tool;
      var inputs = src.inputs || {};
      var title = comp.title;

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/mcp/' + connId + '/invoke', {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: 'tool', name: tool, inputs: inputs }),
        })
          .then(function (r) {
            if (r.status === 403) {
              return r.json().then(function (j) {
                throw new Error('Permission denied: ' + (j.detail || ''));
              });
            }
            if (!r.ok) {
              return r.text().then(function (t) {
                throw new Error('HTTP ' + r.status + ': ' + t);
              });
            }
            return r.json();
          })
          .then(function (data) {
            if (cancelled) return;
            var result = data && data.result;
            var rows;
            if (Array.isArray(result)) rows = result;
            else if (result && typeof result === 'object') rows = [result];
            else throw new Error(
              'Tool returned non-tabular data (' + (typeof result) +
              '); use a BlockText instead'
            );
            setS({ rows: rows, loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({
              rows: [], loading: false, error: String(e.message || e),
            });
          });
        return function () { cancelled = true; };
      }, []);

      if (s.loading) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading…'));
      }
      if (s.error) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: '#b00' },
        }, 'Failed to load: ' + (s.error || '')));
      }

      var rows = s.rows || [];
      // Tools may return list[dict] or list[scalar]. For scalar lists,
      // wrap each value as a one-column { Value: v } row so we don't
      // explode strings into one character per column via Object.keys.
      var isScalarRows = rows.length > 0
        && (rows[0] === null || typeof rows[0] !== 'object');
      var cols;
      if (isScalarRows) {
        cols = ['Value'];
        rows = rows.map(function (r) { return { Value: r }; });
      } else {
        cols = rows.length > 0 ? Object.keys(rows[0]) : [];
      }

      var headerCells = cols.map(function (c) {
        return h('th', {
          key: c,
          style: {
            padding: '6px 10px', textAlign: 'left', fontSize: 11,
            fontWeight: 600,
            color: 'var(--cj-text-color, var(--brand-text-secondary))',
            borderBottom: 'var(--cj-thead-border, 1px solid var(--brand-border))',
          },
        }, c);
      });

      var bodyRows = rows.map(function (row, i) {
        return h('tr', { key: i, className: 'cj-row' }, cols.map(function (c) {
          var v = row[c];
          var disp = (v === null || v === undefined)
            ? ''
            : (typeof v === 'object' ? JSON.stringify(v) : String(v));
          return h('td', {
            key: c,
            style: {
              padding: '6px 10px', fontSize: 12,
              borderBottom: 'var(--cj-row-border, 1px solid var(--brand-border))',
            },
          }, disp);
        }));
      });

      var inner = h('div', {
        style: { height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 },
      }, [
        title
          ? h('h3', {
              key: 'title',
              className: 'cj-widget-title',
              style: { margin: '0 0 8px 0', fontFamily: 'var(--cj-font-heading, var(--brand-font-heading))' },
            }, title)
          : null,
        h('div', {
          key: 'scroll',
          // cj-scroll = slim styled scrollbar (shell CSS). Styling a
          // webkit scrollbar makes it CLASSIC (takes layout space), so
          // it can no longer float over the rightmost cells. overflowX
          // hidden: a 1fr grid never legitimately scrolls sideways.
          className: 'cj-scroll',
          style: { flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden' },
        }, h('table', {
          style: { width: '100%', borderCollapse: 'separate', borderSpacing: 0 },
        }, [
          h('thead', {
            key: 'thead',
            style: { position: 'sticky', top: 0, zIndex: 2 },
          }, h('tr', {
            className: 'cj-thead',
            style: { background: 'var(--cj-thead-bg, ' + bgExpr(comp) + ')' },
          }, headerCells)),
          h('tbody', { key: 'tbody' }, bodyRows),
        ])),
      ]);
      return wrapCell(comp, inner);
    }

    function renderTableHeaderCell(c, parentTable, ctx) {
      var kind = c.kind;
      var gl = c.gridLayout || {};
      var cid = c.id || '';
      var inner;
      if (kind === 'text') {
        var text = c.text || '';
        var align = c.align || 'left';
        inner = h('span', {
          style: {
            fontWeight: 'bold', textAlign: align,
            fontFamily: 'var(--brand-font-heading)',
            display: 'block', minWidth: 0, maxWidth: '100%',
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          },
          title: text,
        }, text);
      } else if (kind === 'iconButton') {
        inner = renderIconButton(c, ctx);
      } else if (kind === 'checkbox') {
        inner = renderCheckbox(c, ctx);
      } else {
        inner = h('span', null, '');
      }
      return h('th', {
        id: 'cj-cmp-' + cid,
        key: cid,
        'data-cj-kind': kind,
        'data-cj-id': cid,
        style: {
          gridColumn: (gl.col || 1) + ' / span ' + (gl.colSpan || 1),
          gridRow: (gl.row || 1) + ' / span ' + (gl.rowSpan || 1),
          padding: 8, textAlign: 'left', minWidth: 0, overflow: 'hidden',
        },
      }, inner);
    }

    function renderTableRowCell(c, parentTable, parentSrc, row, ctx) {
      // Row-template cell with the current row in closure. Cells whose
      // source matches the parent table render row[field] directly;
      // others fall back to their standalone (unbound) rendering.
      var kind = c.kind;
      var gl = c.gridLayout || {};
      var cid = c.id || '';
      var field = c.field || '';
      var src = c.source || {};
      var matches = sourcesMatch(src, parentTable);
      var inner;

      if (kind === 'text') {
        var text = c.text || '';
        var align = c.align || 'left';
        var rendered = text;
        if (text.indexOf('{{') >= 0
              && !ctx.canvasMode
              && window.Conjure && window.Conjure.renderTokens) {
          var rr = {}; rr[parentTable] = row;
          rendered = window.Conjure.renderTokens(text, {
            rowRecords: rr, parentTable: parentTable,
          });
        }
        inner = h('span', {
          style: {
            textAlign: align,
            fontFamily: 'var(--cj-font-body, var(--brand-font-body))',
            display: 'block', minWidth: 0, maxWidth: '100%',
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
          },
          title: typeof rendered === 'string' ? rendered : undefined,
        }, rendered);
      } else if (kind === 'input' && matches && field) {
        var readOnly = !!c.readOnly;
        if (readOnly) {
          inner = h('span', null, String(row[field] == null ? '' : row[field]));
        } else {
          var conn = (parentSrc && parentSrc.connectionId) || '';
          var parts = qualifiedSplit(parentSrc || {});
          var sch = parts[1], tbl = parts[2];
          var editRowId = cjRowIdFn(ctx, conn, parentTable);
          inner = h('input', {
            className: 'cj-input',
            type: 'text',
            defaultValue: row[field] || '',
            onBlur: ctx.canvasMode ? undefined : function (e) {
              if (editRowId(row) == null) return;
              var body = {}; body[field] = e.target.value;
              fetch('/data/' + conn + '/' + sch + '/' + tbl + '/' + encodeURIComponent(editRowId(row)), {
                method: 'PATCH',
                headers: {
                  'Content-Type': 'application/json',
                  'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
                },
                body: JSON.stringify(body),
              });
            },
            onClick: function (e) { e.stopPropagation(); },
            disabled: ctx.canvasMode,
            style: {
              width: '100%', padding: '4px 6px',
              border: 'var(--cj-input-border, 1px solid var(--brand-border))',
              borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
              background: 'var(--cj-input-bg, var(--brand-surface))',
              color: 'var(--cj-input-text, var(--brand-text))',
            },
          });
        }
      } else if (kind === 'checkbox' && matches && field) {
        inner = h('input', {
          type: 'checkbox',
          defaultChecked: !!row[field],
          disabled: ctx.canvasMode,
          onClick: function (e) { e.stopPropagation(); },
        });
      } else if (kind === 'button') {
        var actionList = normalizeActions(c.action);
        var label = c.label || '';
        // Same cj-btn / --cj-btn-* preset hooks as buttonInnerEl — the
        // canvas renders template buttons through the standalone path, so
        // without these the live table's buttons silently un-theme.
        inner = h('button', {
          className: 'cj-btn',
          onClick: function (e) {
            e.stopPropagation();
            if (ctx.canvasMode) return;
            for (var i = 0; i < actionList.length; i++) {
              invokeRowAction(actionList[i], parentTable, parentSrc, row, c.id || '', ctx, e);
            }
          },
          style: {
            padding: '4px 8px',
            borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 4px))',
            background: c.background || 'var(--cj-btn-bg, var(--brand-primary))',
            color: c.textColor || 'var(--cj-btn-text, #fff)',
            border: 'var(--cj-btn-border, none)',
            cursor: ctx.canvasMode ? 'default' : 'pointer',
          },
        }, label);
      } else if (kind === 'iconButton') {
        var actionListIb = normalizeActions(c.action);
        var iconName = c.icon || 'star';
        var iconSize = c.iconSize || 16;
        inner = h('button', {
          onClick: function (e) {
            e.stopPropagation();
            if (ctx.canvasMode) return;
            for (var i = 0; i < actionListIb.length; i++) {
              invokeRowAction(actionListIb[i], parentTable, parentSrc, row, c.id || '', ctx, e);
            }
          },
          style: {
            background: 'transparent', border: 'none',
            cursor: ctx.canvasMode ? 'default' : 'pointer',
            padding: 4,
            display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
            color: c.iconColor || 'var(--brand-primary)',
          },
        }, emitIconSvg(iconName, iconSize));
      } else if (kind === 'image' && matches && field) {
        var u = row[field];
        inner = u
          ? h('img', {
              src: u,
              style: { width: '100%', height: '100%', objectFit: 'contain' },
            })
          : h('span', { style: { color: 'var(--brand-text-secondary)' } }, '—');
      } else {
        // Fall back to standalone rendering (unbound).
        inner = renderComponent(c, ctx);
      }

      return h('td', {
        id: 'cj-cmp-' + cid,
        key: cid,
        'data-cj-kind': kind,
        'data-cj-id': cid,
        style: {
          gridColumn: (gl.col || 1) + ' / span ' + (gl.colSpan || 1),
          gridRow: (gl.row || 1) + ' / span ' + (gl.rowSpan || 1),
          padding: 4, display: 'flex', alignItems: 'center',
          minWidth: 0,
          // Button cells stay overflow-visible so preset glow shadows
          // aren't clipped at the cell edge (same rule as wrapCell).
          overflow: (kind === 'button' || kind === 'iconButton') ? 'visible' : 'hidden',
        },
      }, inner);
    }

    function invokeRowAction(action, parentTable, parentSrc, row, compId, ctx, event) {
      // Row-context action invocation. Mirrors _emit_row_button_handler in
      // wireframe_render.py. Each handler takes (row, event) and performs
      // the row action against the current row. canvasMode short-circuits.
      if (ctx.canvasMode) return;
      var atype = (action && action.type) || 'custom';
      var conn = (parentSrc && parentSrc.connectionId) || '';
      var parts = qualifiedSplit(parentSrc || {});
      var schema = parts[1], table = parts[2];
      var rowId = cjRowIdFn(ctx, conn, parentTable);
      var bareTable = parentTable.indexOf('.') >= 0
        ? parentTable.slice(parentTable.lastIndexOf('.') + 1)
        : parentTable;

      if (atype === 'rowDetail' || atype === 'rowEdit') {
        // Publish selection BEFORE navigating — mirror the whole-row
        // click handler, so a Detail pane on the same page updates.
        // Same fix rowOpenModal already had.
        if (window.Conjure && window.Conjure.selection) {
          window.Conjure.selection.set(parentTable, null, { id: rowId(row), record: row });
        }
        if (window.Conjure && window.Conjure.router) {
          window.Conjure.router.go(bareTable + '/' + rowId(row));
        }
        return;
      }
      if (atype === 'rowDelete') {
        if (action.confirm && !window.confirm('Delete?')) return;
        fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(rowId(row)), {
          method: 'DELETE',
          headers: {
            'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
          },
        });
        return;
      }
      if (atype === 'rowToggle') {
        var field = action.field || '';
        var body = {}; body[field] = !row[field];
        fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(rowId(row)), {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
            'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
          },
          body: JSON.stringify(body),
        });
        return;
      }
      if (atype === 'rowOpenModal') {
        if (window.Conjure && window.Conjure.selection) {
          window.Conjure.selection.set(parentTable, null, { id: rowId(row), record: row });
        }
        window.dispatchEvent(new CustomEvent('cj-open-modal', {
          detail: { id: action.targetId || '', context: row },
        }));
        return;
      }
      if (atype === 'closeModal') {
        window.dispatchEvent(new CustomEvent('cj-close-modal', {
          detail: { id: action.targetId || '' },
        }));
        return;
      }
      if (atype === 'runAction') {
        var aid = action.actionId || '';
        var fn = ctx.actions && ctx.actions[aid];
        if (typeof fn !== 'function') {
          console.warn('Conjure: unknown action ' + aid);
          return;
        }
        var caller = {
          kind: 'button', id: compId, row: row,
          element: event && event.currentTarget,
          cell: compId
            ? document.getElementById('cj-cmp-' + compId)
            : null,
        };
        try {
          var p = fn(event, makeActionCtx(caller, ctx));
          if (p && typeof p.catch === 'function') {
            p.catch(function (err) {
              console.error('Action ' + aid + ' failed:', err);
            });
          }
        } catch (err) {
          console.error('Action ' + aid + ' threw:', err);
        }
        return;
      }
      // unknowns / custom — no-op.
    }

    // ── detail ───────────────────────────────────────────────────────────
    //
    // Form-shaped widget bound to a single record. Reads the current
    // selection via Conjure.useSelection; renders inner cells inside a
    // grid where the first column is auto-sized for labels. View mode
    // shows static values; edit/create modes show editable inputs.
    // onSave / onCancel / onDelete triggers fire AFTER the respective
    // detail-context action completes.

    function renderDetail(comp, ctx) {
      var src = comp.source || {};
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound detail'));
      }
      return h(DetailCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function DetailCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var schema = parts[1], table = parts[2];
      var qualified = schema + '.' + table;
      var mode = comp.mode || 'view';
      var layout = comp.layout || {};
      var gl = comp.gridLayout || {};
      var innerCols = parseInt(gl.colSpan, 10) || 12;
      var innerRows = Math.max(1, parseInt(gl.rowSpan, 10) || 6);

      // Selection subscription with UNCONDITIONAL hooks — gating a hook
      // call on window.Conjure availability makes the hook count vary
      // between renders if the runtime attaches late, which is React
      // error #310. Same subscribe pattern as TableSql's row highlight.
      // Lazy initializer reads the current selection synchronously so the
      // first render shows the record, not a 'Select an item' flash.
      var selSt = React.useState(function () {
        return (window.Conjure && window.Conjure.selection)
          ? window.Conjure.selection.get(qualified, null) : null;
      });
      var selected = selSt[0]; var setSelected = selSt[1];
      React.useEffect(function () {
        if (!window.Conjure || !window.Conjure.selection) return undefined;
        var cur = window.Conjure.selection.get(qualified, null);
        if (cur) setSelected(cur);
        return window.Conjure.selection.subscribe(function (t, slot, next) {
          if (t !== qualified || slot !== 'primary') return;
          setSelected(next);
        });
      }, []);
      var recState = React.useState(null);
      var setRec = recState[1];
      // 'create' mode starts from a blank record (never a selected row) so
      // the form renders empty and Submit POSTs a new row. 'view'/'edit'
      // hydrate from the page-wide selection. Mirrors _emit_detail in
      // wireframe_render.py.
      var rec = recState[0] != null
        ? recState[0]
        : (mode === 'create' ? {} : (selected && selected.record) || null);

      function updateField(f, v) {
        setRec(Object.assign({}, rec || {}, (function () {
          var o = {}; o[f] = v; return o;
        })()));
      }

      // Trigger dispatch helpers — closures so detail-context button
      // handlers can call them without re-resolving the trigger list.
      function fireTrigger(eventName) {
        var actions = triggersForEvent(comp.triggers, eventName);
        if (!actions.length) return;
        var caller = {
          kind: 'detail', id: comp.id || '',
          element: document.getElementById('cj-cmp-' + (comp.id || '')),
          cell: document.getElementById('cj-cmp-' + (comp.id || '')),
          record: rec, row: rec,
        };
        runActions(actions, caller, ctx, null);
      }
      var detailHooks = {
        onSave: function () { fireTrigger('onSave'); },
        onCancel: function () { fireTrigger('onCancel'); },
        onDelete: function () { fireTrigger('onDelete'); },
      };

      // Inner-grid columns template — N equal 1fr columns. Matches the
      // canvas's MockDetail so authored positions render at the same
      // visual cell coords in both surfaces, and so cells scale
      // proportionally on narrower viewports instead of collapsing the
      // first column to its content size (which truncated labels at
      // tablet/mobile width when nothing else lived in column 1).
      var colsTemplate = 'repeat(' + innerCols + ', 1fr)';

      var titleEl = comp.title
        ? h('h3', {
            key: 'title',
            style: {
              margin: '0 0 8px 0', fontFamily: 'var(--brand-font-heading)',
            },
          }, comp.title)
        : null;

      var innerEl;
      if (!rec) {
        innerEl = h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Select an item.');
      } else {
        var children = (layout.components || []).map(function (c) {
          return renderDetailInner(c, qualified, comp.source, rec, mode,
                                    updateField, detailHooks, ctx);
        });
        innerEl = h('div', {
          style: {
            height: '100%', display: 'flex', flexDirection: 'column',
          },
        }, [
          titleEl,
          h('div', {
            key: 'grid',
            id: 'cj-cmp-' + (comp.id || '') + '-inner',
            style: {
              display: 'grid',
              gridTemplateColumns: colsTemplate,
              gridTemplateRows: 'repeat(' + innerRows + ', 1fr)',
              gap: 0, height: '100%',
              containerType: 'inline-size',
            },
          }, children),
        ]);
      }

      return wrapCell(comp, innerEl);
    }

    function renderDetailInner(c, parentTable, parentSrc, rec, mode,
                                 updateField, detailHooks, ctx) {
      var kind = c.kind;
      var gl = c.gridLayout || {};
      var cid = c.id || '';
      var field = c.field || '';
      var src = c.source || {};
      var matches = sourcesMatch(src, parentTable);

      function truncatedSpan(value, weight) {
        return h('span', {
          style: {
            display: 'block', minWidth: 0, maxWidth: '100%',
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            fontWeight: weight || 'normal',
          },
          title: typeof value === 'string' ? value : undefined,
        }, value);
      }

      var inner;
      if (kind === 'text') {
        var text = c.text || '';
        var align = c.align || 'left';
        var weight = c.weight
          || (c.level && c.level !== 'normal' ? 'bold' : 'normal');
        var rendered = text;
        if (text.indexOf('{{') >= 0
              && !ctx.canvasMode
              && window.Conjure && window.Conjure.renderTokens) {
          var dr = {}; dr[parentTable] = rec;
          rendered = window.Conjure.renderTokens(text, {
            detailRecords: dr, parentTable: parentTable,
          });
        }
        // Map align → justifyContent (parent is flex; textAlign on a flex
        // container doesn't position block children, only inline content
        // inside one). Mirrors renderText so author-set alignment works
        // identically whether the text lives at the page top level or
        // inside a Detail layout.
        var justify = align === 'left' ? 'flex-start'
                    : align === 'right' ? 'flex-end' : 'center';
        inner = h('div', {
          style: {
            textAlign: align, height: '100%',
            display: 'flex', alignItems: 'center', justifyContent: justify,
            minWidth: 0, overflow: 'hidden',
          },
        }, truncatedSpan(rendered, weight));
      } else if (kind === 'input' && matches && field) {
        if (mode === 'view') {
          inner = h('div', {
            style: {
              height: '100%', display: 'flex', alignItems: 'center',
              minWidth: 0, overflow: 'hidden',
            },
          }, truncatedSpan(
            String(rec[field] == null ? '' : rec[field])
          ));
        } else {
          inner = h('input', {
            className: 'cj-input',
            type: 'text',
            value: rec[field] == null ? '' : rec[field],
            disabled: ctx.canvasMode,
            onChange: ctx.canvasMode
              ? undefined
              : function (e) { updateField(field, e.target.value); },
            style: {
              width: '100%', minWidth: 0,
              padding: '6px 8px',
              border: 'var(--cj-input-border, 1px solid var(--brand-border))',
              borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
              boxSizing: 'border-box',
            },
          });
        }
      } else if (kind === 'checkbox' && matches && field) {
        if (mode === 'view') {
          inner = h('div', null, rec[field] ? '✓' : '—');
        } else {
          inner = h('input', {
            type: 'checkbox',
            checked: !!rec[field],
            disabled: ctx.canvasMode,
            onChange: ctx.canvasMode
              ? undefined
              : function (e) { updateField(field, e.target.checked); },
          });
        }
      } else if (kind === 'richTextEditor' && matches && field) {
        // Detail-context rich text — binds to the CURRENT RECORD (rec),
        // writing through updateField like input cells. The standalone
        // renderer requires comp.source and fetches the FIRST row, so
        // falling through to it inside a Detail shows "Unbound" (or the
        // wrong record) — this branch is the fix.
        if (mode === 'view') {
          // Stored value is editor-produced HTML — render it.
          inner = h('div', {
            className: 'cj-scroll',
            style: { height: '100%', overflow: 'auto' },
            dangerouslySetInnerHTML: {
              __html: String(rec[field] == null ? '' : rec[field]),
            },
          });
        } else if (!window.Conjure || !window.Conjure.RichTextEditor) {
          inner = h('div', {
            style: { padding: 12, color: 'var(--brand-text-secondary)' },
          }, 'Rich text editor not loaded.');
        } else {
          inner = h('div', {
            style: { height: '100%', minHeight: 0 },
          }, h(window.Conjure.RichTextEditor, {
            // Keyed by record id — Quill is uncontrolled after mount, so
            // switching the Detail to another record must remount it.
            key: 'rte-' + (function () {
              var rid = cjRowIdFn(ctx, (parentSrc && parentSrc.connectionId) || '', parentTable)(rec);
              return rid == null ? '' : rid;
            })(),
            value: String(rec[field] == null ? '' : rec[field]),
            placeholder: c.placeholder || '',
            toolbar: c.toolbar
              || ['bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link'],
            readOnly: !!ctx.canvasMode,
            onChange: ctx.canvasMode
              ? undefined
              : function (html) { updateField(field, html); },
          }));
        }
      } else if (kind === 'button') {
        var actionList = normalizeActions(c.action);
        // Same shared visual as page buttons so it FILLS its cell (was a bare,
        // content-width button — the canvas-vs-live divergence). Only the
        // detail-context action wiring differs.
        var onBtnClick = function (event) {
          if (ctx.canvasMode) return;
          for (var i = 0; i < actionList.length; i++) {
            invokeDetailAction(actionList[i], parentTable, parentSrc,
                                rec, c.id || '', ctx, event, detailHooks);
          }
        };
        inner = buttonInnerEl(c, onBtnClick, null, ctx);
      } else {
        // Full-widget kinds (KPI, chart, table, …) placed on the Detail
        // panel: mark them as panel children so wrapCell defaults their
        // background to transparent — they blend with the panel they sit
        // on rather than painting the canvas-level surface color.
        inner = renderComponent(Object.assign({}, c, { __panelChild: true }), ctx);
      }

      return h('div', {
        id: 'cj-cmp-' + cid,
        key: cid,
        'data-cj-kind': kind,
        'data-cj-id': cid,
        style: {
          gridColumn: (gl.col || 1) + ' / span ' + (gl.colSpan || 1),
          gridRow: (gl.row || 1) + ' / span ' + (gl.rowSpan || 1),
          minWidth: 0, minHeight: 0,
          // Button cells stay overflow-visible so preset glow shadows
          // aren't clipped at the cell edge (same rule as wrapCell and
          // the table row-cell path). Shadows are paint-only; DOM paint
          // order keeps later sibling cells' content above the bleed.
          overflow: (kind === 'button' || kind === 'iconButton') ? 'visible' : 'hidden',
          padding: '4px 8px', boxSizing: 'border-box',
        },
      }, inner);
    }

    function invokeDetailAction(action, parentTable, parentSrc, rec,
                                 compId, ctx, event, detailHooks) {
      if (ctx.canvasMode) return;
      var atype = (action && action.type) || 'custom';
      var conn = (parentSrc && parentSrc.connectionId) || '';
      var parts = qualifiedSplit(parentSrc || {});
      var schema = parts[1], table = parts[2];
      var recId = cjRowIdFn(ctx, conn, parentTable)(rec);
      // When the Detail lives inside a modal, its built-in Submit/Cancel/
      // Delete close THAT modal on completion; outside a modal (detail-as-
      // route) Cancel falls back to history.back(). Mirrors the .py emitter.
      var modalId = ctx.enclosingModalId || '';
      function closeEnclosingModal() {
        if (!modalId) return;
        window.dispatchEvent(new CustomEvent('cj-close-modal', {
          detail: { id: modalId },
        }));
      }
      // After a successful write, tell any table/kanban bound to this table
      // to reload (tables subscribe to the 'refresh' bus).
      function emitRefresh() {
        if (window.Conjure && window.Conjure.bus) {
          window.Conjure.bus.publish('refresh', { table: parentTable });
        }
      }

      if (atype === 'detailSubmit') {
        var url = '/data/' + conn + '/' + schema + '/' + table
                  + (recId != null ? '/' + encodeURIComponent(recId) : '');
        fetch(url, {
          method: recId != null ? 'PATCH' : 'POST',
          headers: {
            'Content-Type': 'application/json',
            'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
          },
          body: JSON.stringify(rec || {}),
        }).then(function (r) {
          if (r.ok) {
            emitRefresh();
            if (detailHooks && detailHooks.onSave) detailHooks.onSave();
            closeEnclosingModal();
          }
        });
        return;
      }
      if (atype === 'detailDelete') {
        if (action.confirm && !window.confirm('Delete?')) return;
        if (recId == null) return;
        fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(recId), {
          method: 'DELETE',
          headers: {
            'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
          },
        }).then(function (r) {
          if (r.ok) {
            emitRefresh();
            if (detailHooks && detailHooks.onDelete) detailHooks.onDelete();
            closeEnclosingModal();
          }
        });
        return;
      }
      if (atype === 'detailCancel') {
        if (detailHooks && detailHooks.onCancel) detailHooks.onCancel();
        if (modalId) {
          closeEnclosingModal();
        } else if (window.history && window.history.length > 1) {
          window.history.back();
        }
        return;
      }
      if (atype === 'openModal') {
        window.dispatchEvent(new CustomEvent('cj-open-modal', {
          detail: { id: action.targetId || '', context: rec },
        }));
        return;
      }
      if (atype === 'closeModal') {
        window.dispatchEvent(new CustomEvent('cj-close-modal', {
          detail: { id: action.targetId || '' },
        }));
        return;
      }
      if (atype === 'runAction') {
        var aid = action.actionId || '';
        var fn = ctx.actions && ctx.actions[aid];
        if (typeof fn !== 'function') {
          console.warn('Conjure: unknown action ' + aid);
          return;
        }
        var caller = {
          kind: 'button', id: compId, record: rec, row: rec,
          element: event && event.currentTarget,
          cell: compId
            ? document.getElementById('cj-cmp-' + compId)
            : null,
        };
        try {
          var p = fn(event, makeActionCtx(caller, ctx));
          if (p && typeof p.catch === 'function') {
            p.catch(function (err) {
              console.error('Action ' + aid + ' failed:', err);
            });
          }
        } catch (err) {
          console.error('Action ' + aid + ' threw:', err);
        }
        return;
      }
      // Built-in page actions (navigate / openModal / closeModal handled
      // above) — anything else falls through to the page invoker.
      var caller2 = { kind: 'button', id: compId, record: rec, row: rec };
      invokeAction(action, caller2, ctx, event);
    }

    // ── aiPanel ──────────────────────────────────────────────────────────
    //
    // AI Panel is a user-authored function compiled at design time. Each
    // panel's compiled JS lives at comp.code on the wireframe. In the
    // legacy Python-emit path, those bodies were concatenated as a
    // preamble in front of pages.code; the iframe's eval put each one on
    // window.AiPanel_<id>. With the unified renderer driving the iframe
    // directly (Phase 4), nothing evals that preamble, so PageRoot has
    // to compile and register the bodies itself before any panel renders.
    // See _build_ai_panel_preamble in src/conjure/router.py for the
    // original.

    var _AiPanelBoundary = (function () {
      function _AiPanelBoundary(props) {
        React.Component.call(this, props);
        this.state = { error: null };
      }
      _AiPanelBoundary.prototype = Object.create(React.Component.prototype);
      _AiPanelBoundary.prototype.constructor = _AiPanelBoundary;
      _AiPanelBoundary.getDerivedStateFromError = function (error) {
        return { error: error };
      };
      _AiPanelBoundary.prototype.render = function () {
        if (this.state.error) {
          var msg = (this.state.error && this.state.error.message)
            ? this.state.error.message
            : String(this.state.error);
          return h('div', {
            className: 'p-4 text-sm text-red-700 bg-red-50 border border-red-200 rounded',
          }, (this.props.panelName || 'Panel') + ' encountered an error: ' + msg);
        }
        return this.props.children;
      };
      return _AiPanelBoundary;
    })();
    // Expose for pages whose code might reference it (back-compat with
    // the Python preamble, which defined it at top-level).
    if (typeof window !== 'undefined' && !window._AiPanelBoundary) {
      window._AiPanelBoundary = _AiPanelBoundary;
    }

    var _AI_PANEL_FN_DECL_RE = /function\s+(AiPanel_[A-Za-z0-9_]+)\s*\(/;

    function _compileOneAiPanel(comp) {
      // Compile comp.code into a React component and register it at
      // window.AiPanel_<comp.id>. Canonicalizes the function name to the
      // current comp.id so duplicated panels (which inherit their source
      // panel's id-baked-into-fn-name) still resolve correctly. Mirrors
      // _build_ai_panel_preamble's rewrite step.
      var raw = comp && comp.code;
      if (typeof raw !== 'string' || !raw.trim()) return false;
      var code = raw.trim();
      var compId = comp.id || '';
      var expectedFn = 'AiPanel_' + compId.replace(/-/g, '_');
      var m = code.match(_AI_PANEL_FN_DECL_RE);
      if (m && m[1] !== expectedFn) {
        code = code.split(m[1]).join(expectedFn);
      }
      try {
        var factory = new Function(code + '\nreturn ' + expectedFn + ';');
        window[expectedFn] = factory();
        return true;
      } catch (e) {
        console.error('Conjure: failed to compile ' + expectedFn, e);
        return false;
      }
    }

    // Iterate every section list in the doc: the desktop tree (wf.layout)
    // plus each AUTHORED breakpoint tree. Union walk — collectors that need
    // one tree pass a tree-scoped doc ({layout: tree, modals: [...]}).
    // Mirrors _walk_components' tree coverage in wireframe_render.py.
    function eachTreeSections(wf, fn) {
      ((wf && wf.layout) || []).forEach(fn);
      var bps = (wf && wf.breakpoints) || {};
      ['mobile', 'tablet'].forEach(function (vp) {
        var tree = bps[vp];
        if (tree && typeof tree === 'object') {
          (tree.layout || []).forEach(fn);
        }
      });
    }

    function _walkAiPanels(wf, visit) {
      // Walk every aiPanel anywhere in the wireframe (sections — every
      // tree — tabs, detail layouts, table strips, modals). Mirrors
      // _walk_aipanels in router.py.
      if (!wf || typeof wf !== 'object') return;
      function walk(comps) {
        if (!Array.isArray(comps)) return;
        for (var i = 0; i < comps.length; i++) {
          var c = comps[i];
          if (!c || typeof c !== 'object') continue;
          if (c.kind === 'aiPanel') visit(c);
          if (c.kind === 'tabs' && Array.isArray(c.tabs)) {
            for (var j = 0; j < c.tabs.length; j++) {
              walk((c.tabs[j] || {}).components);
            }
          }
          if (c.kind === 'detail') {
            walk(((c.layout) || {}).components);
          }
          if (c.kind === 'table') {
            walk(((c.headerStrip) || {}).components);
            walk(((c.rowTemplate) || {}).components);
          }
        }
      }
      eachTreeSections(wf, function (s) { walk(s && s.components); });
      (wf.modals || []).forEach(function (m) { walk(m && m.components); });
    }

    function compileAndRegisterAiPanels(wf) {
      // Returns the set of comp.ids that have a successfully-compiled
      // function on window. The renderer uses this set (via ctx) to
      // decide whether to invoke window.AiPanel_<id> or show the
      // not-yet-compiled placeholder.
      var registered = new Set();
      _walkAiPanels(wf, function (comp) {
        if (_compileOneAiPanel(comp)) {
          registered.add(comp.id);
        }
      });
      return registered;
    }

    function renderAiPanel(comp, ctx) {
      var cid = comp.id || '';
      // Three signals of "compiled": (1) the server-stripped flag the
      // page-AI sees, (2) the live ctx set populated by PageRoot at
      // mount, (3) the wireframe's own comp.code field (present on
      // raw wireframe_doc reads from the DB). Any one is sufficient.
      var hasCode = !!comp._hasCode
                 || (ctx.aiPanelIds && ctx.aiPanelIds.has && ctx.aiPanelIds.has(cid))
                 || (typeof comp.code === 'string' && comp.code.trim().length > 0);
      var inner;
      if (hasCode) {
        var fnName = 'AiPanel_' + cid.replace(/-/g, '_');
        var Fn = window[fnName];
        if (typeof Fn === 'function') {
          inner = h(_AiPanelBoundary,
            { panelName: comp.title || 'Panel' },
            h(Fn, {}));
        } else {
          inner = h('div', {
            style: {
              padding: 12, border: '1px dashed var(--brand-text-secondary)',
              height: '100%',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              color: 'var(--brand-text-secondary)',
            },
          }, 'AI Panel function not loaded.');
        }
      } else {
        inner = h('div', {
          style: {
            padding: 12, border: '1px dashed var(--brand-text-secondary)',
            height: '100%',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            color: 'var(--brand-text-secondary)',
          },
        }, 'AI Panel — prompt not yet compiled. Open settings and click Regenerate to compile.');
      }
      return wrapCell(comp, inner);
    }

    // ── login ────────────────────────────────────────────────────────────
    //
    // Fixed built-in login form for portal front-door pages. The canvas /
    // live preview renders the credentials stage VISUALLY identical to the
    // built page but deliberately inert: submitting here would POST
    // /conjure/login from the BUILDER's browser and overwrite the builder's
    // own session cookie. The real state machine (mfa / forgot / sent
    // stages, endpoint wiring) lives in _emit_login in wireframe_render.py.

    function renderLogin(comp, ctx) {
      var heading = comp.heading || 'Sign in';
      var buttonLabel = comp.buttonLabel || 'Sign in';
      var showForgot = comp.showForgot !== false;

      // Inert submit — never touches /conjure/login from the builder.
      var inert = function (e) {
        e.preventDefault();
        if (window.Conjure && window.Conjure.toast) {
          window.Conjure.toast('Would sign in when live — the form works on the published page');
        }
      };

      // cj-input / cj-btn + --cj-* vars are the style-preset hooks;
      // fallbacks are the pre-preset look. Mirrors _emit_login styling.
      var inputStyle = {
        width: '100%', padding: '8px 10px',
        background: 'var(--cj-input-bg, var(--brand-bg))',
        color: 'var(--cj-input-text, var(--brand-text))',
        border: 'var(--cj-input-border, 1px solid var(--brand-border))',
        borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
        outline: 'none', fontSize: 13, boxSizing: 'border-box',
      };
      var btnStyle = {
        padding: '8px 16px',
        border: 'var(--cj-btn-border, 1.5px solid transparent)',
        background: 'var(--cj-btn-bg, var(--brand-primary))',
        color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
        borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
        cursor: ctx.canvasMode ? 'default' : 'pointer',
        fontSize: 13, fontWeight: 600, fontFamily: 'inherit',
      };
      var linkStyle = {
        fontSize: 12, color: 'var(--brand-primary)', textDecoration: 'none',
        cursor: ctx.canvasMode ? 'default' : 'pointer',
        alignSelf: 'flex-start',
      };

      var form = h('form', {
        onSubmit: inert,
        style: { display: 'flex', flexDirection: 'column', gap: 10 },
      }, [
        h('h3', {
          key: 'heading',
          style: { margin: '0 0 4px 0', fontFamily: 'var(--brand-font-heading)' },
        }, heading),
        h('input', {
          key: 'username',
          className: 'cj-input', type: 'text',
          placeholder: 'Email or username', autoComplete: 'username',
          readOnly: ctx.canvasMode,
          style: inputStyle,
        }),
        h('input', {
          key: 'password',
          className: 'cj-input', type: 'password',
          placeholder: 'Password', autoComplete: 'current-password',
          readOnly: ctx.canvasMode,
          style: inputStyle,
        }),
        h('button', {
          key: 'submit',
          // type=button + onClick, never a native submit — mirrors the
          // emitted component, where the sandboxed built-page iframe
          // (no allow-forms) blocks native form submission entirely.
          className: 'cj-btn', type: 'button', onClick: inert,
          style: btnStyle,
        }, buttonLabel),
        showForgot
          ? h('a', { key: 'forgot', href: '#', onClick: inert, style: linkStyle },
              'Forgot password?')
          : null,
      ]);

      // Panel chrome lives on the inner element (the cell wrapper is
      // transparent for 'login' — see TRANSPARENT_BG_KINDS). Mirrors the
      // container _emit_login emits.
      var panel = h('div', {
        style: {
          height: '100%', boxSizing: 'border-box', overflow: 'auto',
          display: 'flex', flexDirection: 'column', justifyContent: 'center',
          padding: 20,
          background: 'var(--brand-surface)',
          border: '1px solid var(--brand-border)',
          borderRadius: 'var(--brand-radius, 6px)',
        },
      }, form);

      return wrapCell(comp, panel);
    }

    // ── logout ───────────────────────────────────────────────────────────
    //
    // Fixed built-in sign-out button for portal pages. Canvas / live
    // preview is VISUALLY identical to the built page but deliberately
    // inert — a live click would POST /conjure/logout from the BUILDER's
    // browser and kill the builder's own session. The real behavior
    // (logout POST + conjure:logout-complete to the parent shell) lives in
    // _emit_logout in wireframe_render.py.

    function renderLogout(comp, ctx) {
      var label = comp.label || 'Sign out';
      var showUser = comp.showUser !== false;

      var inert = function (e) {
        e.preventDefault();
        if (window.Conjure && window.Conjure.toast) {
          window.Conjure.toast('Would sign out when live — the button works on the published page');
        }
      };

      var btnStyle = {
        padding: '8px 16px',
        border: 'var(--cj-btn-border, 1.5px solid transparent)',
        background: 'var(--cj-btn-bg, var(--brand-primary))',
        color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
        borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
        cursor: ctx.canvasMode ? 'default' : 'pointer',
        fontSize: 13, fontWeight: 600, fontFamily: 'inherit',
        whiteSpace: 'nowrap',
      };

      var inner = h('div', {
        style: {
          height: '100%', boxSizing: 'border-box', overflow: 'hidden',
          display: 'flex', alignItems: 'center', justifyContent: 'flex-end',
          gap: 10,
        },
      }, [
        showUser ? h('span', {
          key: 'who',
          style: { fontSize: 12, color: 'var(--brand-text-secondary)',
                   overflow: 'hidden', textOverflow: 'ellipsis',
                   whiteSpace: 'nowrap' },
        }, 'Signed in as …') : null,
        h('button', {
          key: 'btn',
          className: 'cj-btn', type: 'button', onClick: inert,
          style: btnStyle,
        }, label),
      ]);

      return wrapCell(comp, inner);
    }

    // ── sso ──────────────────────────────────────────────────────────────
    //
    // Fixed built-in federated sign-in button. Canvas / live preview is
    // deliberately inert (a live click would SSO the BUILDER somewhere
    // mid-design) and shows a static label — the BUILT page resolves the
    // provider's current display name at mount and posts conjure:sso-start
    // to the parent shell (see _emit_sso in wireframe_render.py).

    function renderSso(comp, ctx) {
      var label = comp.label || 'Log in with SSO';

      var inert = function (e) {
        e.preventDefault();
        if (window.Conjure && window.Conjure.toast) {
          window.Conjure.toast('Would start SSO sign-in when live');
        }
      };

      var btnStyle = {
        padding: '8px 16px', width: '100%',
        border: 'var(--cj-btn-border, 1.5px solid transparent)',
        background: 'var(--cj-btn-bg, var(--brand-primary))',
        color: 'var(--cj-btn-text, var(--brand-text-on-primary, #fff))',
        borderRadius: 'var(--cj-btn-radius, var(--brand-radius, 6px))',
        cursor: ctx.canvasMode ? 'default' : 'pointer',
        fontSize: 13, fontWeight: 600, fontFamily: 'inherit',
        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
      };

      var inner = h('div', {
        style: {
          height: '100%', boxSizing: 'border-box', overflow: 'hidden',
          display: 'flex', alignItems: 'center',
        },
      }, h('button', {
        className: 'cj-btn', type: 'button', onClick: inert, style: btnStyle,
      }, label));

      return wrapCell(comp, inner);
    }

    // ── filterBar ────────────────────────────────────────────────────────
    //
    // Row of filter controls. Each field is either 'search' (freeform
    // substring) or 'dropdown' (sorted distinct values fetched once).
    // Publishes filter changes on Conjure.bus 'filter' for sibling data
    // widgets sharing the same source.

    function renderFilterBar(comp, ctx) {
      return h(FilterBarCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function FilterBarCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var src = comp.source || {};
      var rawFields = comp.fields || [];
      var fields = rawFields.map(function (f) {
        if (typeof f === 'string') return { field: f, type: 'search', emit: 'value' };
        return {
          field: (f && f.field) || '',
          type: (f && f.type) || 'search',
          emit: (f && f.emit) || 'value',
        };
      });
      var parts = qualifiedSplit(src);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = (conn && schema && table) ? (schema + '.' + table) : '';
      var rowId = cjRowIdFn(ctx, conn, qualified);
      var title = comp.title || '';

      var st = React.useState({});
      var state = st[0]; var setState = st[1];
      var dvs = React.useState({});
      var distinctValues = dvs[0]; var setDistinctValues = dvs[1];
      var rrs = React.useState([]);
      var recordRows = rrs[0]; var setRecordRows = rrs[1];

      // Value-emit dropdowns list distinct values; record-emit dropdowns
      // list the rows themselves (entity selector — picking writes the
      // page-wide Conjure.selection, never the filter bus).
      var dropdownFields = fields.filter(function (f) { return f.type === 'dropdown' && f.emit !== 'record'; })
                                  .map(function (f) { return f.field; });
      var recordFields = fields.filter(function (f) { return f.type === 'dropdown' && f.emit === 'record'; })
                                .map(function (f) { return f.field; });

      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if ((!dropdownFields.length && !recordFields.length) || !qualified) return undefined;
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (cancelled) return;
            var dv = {};
            dropdownFields.forEach(function (f) {
              var seen = {};
              (rows || []).forEach(function (row) {
                var v = row[f];
                if (v != null && v !== '') seen[String(v)] = true;
              });
              dv[f] = Object.keys(seen).sort();
            });
            setDistinctValues(dv);
            if (recordFields.length) {
              // Rows sorted once by the first record field's label —
              // the typical case is a single entity selector per bar.
              var lf = recordFields[0];
              var sorted = (rows || []).slice().sort(function (a, b) {
                var af = a[lf]; var bf = b[lf];
                return String(af == null ? '' : af).localeCompare(String(bf == null ? '' : bf));
              });
              setRecordRows(sorted);
            }
          })
          .catch(function () {});
        return function () { cancelled = true; };
      }, []);

      // Mount-sync: the select reflects a selection made elsewhere (row
      // click, restored deep link) — and Clear from another surface.
      React.useEffect(function () {
        if (ctx.canvasMode || !recordFields.length) return undefined;
        if (!window.Conjure || !window.Conjure.selection) return undefined;
        var cur = window.Conjure.selection.get(qualified, null);
        if (cur) {
          setState(function (p) {
            var n = Object.assign({}, p);
            recordFields.forEach(function (f) { n[f] = String(cur.id); });
            return n;
          });
        }
        return window.Conjure.selection.subscribe(function (t, slot, next) {
          if (t !== qualified || slot !== 'primary') return;
          setState(function (p) {
            var n = Object.assign({}, p);
            recordFields.forEach(function (f) { n[f] = next ? String(next.id) : ''; });
            return n;
          });
        });
      }, []);

      var fieldTypes = {};
      var recordSkip = {};
      fields.forEach(function (f) {
        fieldTypes[f.field] = f.type;
        if (f.emit === 'record' && f.type === 'dropdown') recordSkip[f.field] = true;
      });

      function publishFilter(s) {
        if (ctx.canvasMode) return;
        if (!window.Conjure || !window.Conjure.bus) return;
        var typed = {};
        Object.keys(s || {}).forEach(function (k) {
          if (recordSkip[k]) return;
          typed[k] = { value: s[k], type: fieldTypes[k] || 'search' };
        });
        window.Conjure.bus.publish('filter', { source: qualified, filters: typed });
      }

      function onChange(fname) {
        return function (e) {
          var next = Object.assign({}, state);
          next[fname] = e.target.value;
          setState(next);
          publishFilter(next);
        };
      }

      function recordChange(fname) {
        return function (e) {
          if (ctx.canvasMode) return;
          var val = e.target.value;
          var next = Object.assign({}, state);
          next[fname] = val;
          setState(next);
          if (!window.Conjure || !window.Conjure.selection) return;
          if (val === '') { window.Conjure.selection.clear(qualified); return; }
          var row = null;
          for (var i = 0; i < recordRows.length; i++) {
            if (String(rowId(recordRows[i])) === val) { row = recordRows[i]; break; }
          }
          window.Conjure.selection.set(qualified, null, { id: row ? rowId(row) : val, record: row });
        };
      }

      function clearAll() {
        setState({});
        publishFilter({});
        if (recordFields.length && !ctx.canvasMode
            && window.Conjure && window.Conjure.selection) {
          window.Conjure.selection.clear(qualified);
        }
      }

      var fieldBlocks = fields.map(function (f, i) {
        var fname = f.field;
        var control;
        // cj-input + --cj-input-* are the style-preset hooks for form
        // controls; the fallbacks are the pre-preset look.
        var controlStyle = {
          width: '100%', padding: '6px 8px',
          border: 'var(--cj-input-border, 1px solid var(--brand-border))',
          borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
          background: 'var(--cj-input-bg, var(--brand-surface))',
          color: 'var(--cj-input-text, var(--brand-text))',
        };
        if (f.type === 'dropdown' && f.emit === 'record') {
          // Entity selector — options are ROWS (value = row id, label =
          // this field). Duplicate labels appear twice: different records.
          var ropts = [h('option', { key: '__all', value: '' }, 'All ' + (table || fname))];
          recordRows.forEach(function (r) {
            ropts.push(h('option', {
              key: String(rowId(r)), value: String(rowId(r)),
            }, String(r[fname] == null ? rowId(r) : r[fname])));
          });
          control = h('select', {
            className: 'cj-input',
            value: state[fname] || '',
            onChange: recordChange(fname),
            disabled: ctx.canvasMode,
            style: controlStyle,
          }, ropts);
        } else if (f.type === 'dropdown') {
          var opts = [h('option', { key: '__all', value: '' }, 'All ' + fname)];
          (distinctValues[fname] || []).forEach(function (v) {
            opts.push(h('option', { key: String(v), value: String(v) }, String(v)));
          });
          control = h('select', {
            className: 'cj-input',
            value: state[fname] || '',
            onChange: onChange(fname),
            disabled: ctx.canvasMode,
            style: controlStyle,
          }, opts);
        } else {
          control = h('input', {
            className: 'cj-input',
            type: 'text',
            placeholder: 'Search ' + fname + '…',
            value: state[fname] || '',
            onChange: onChange(fname),
            disabled: ctx.canvasMode,
            style: controlStyle,
          });
        }
        return h('div', {
          key: fname || ('f' + i),
          style: {
            minWidth: 140, flex: '1 1 140px',
            display: 'flex', flexDirection: 'column', gap: 4,
          },
        }, [
          h('label', {
            key: 'lbl',
            style: { fontSize: 11, color: 'var(--brand-text-secondary)' },
          }, fname),
          control,
        ]);
      });

      var inner = h('div', {
        style: {
          height: '100%', display: 'flex', flexDirection: 'column',
          gap: 8, padding: 8,
        },
      }, [
        title
          ? h('h4', {
              key: 'title',
              style: { margin: 0, fontSize: 13, fontWeight: 600 },
            }, title)
          : null,
        h('div', {
          key: 'row',
          style: {
            display: 'flex', flexWrap: 'wrap', gap: '8px 12px',
            alignItems: 'flex-end',
          },
        }, fieldBlocks.concat([
          h('button', {
            key: '__clear',
            // Clear is a neutral control, not a primary action — it takes
            // the input treatment (cj-input), not the button one.
            className: 'cj-input',
            onClick: clearAll,
            disabled: ctx.canvasMode,
            style: {
              padding: '6px 12px',
              border: 'var(--cj-input-border, 1px solid var(--brand-border))',
              borderRadius: 'var(--cj-input-radius, var(--brand-radius, 4px))',
              background: 'var(--cj-input-bg, transparent)',
              color: 'var(--cj-input-text, var(--brand-text))',
              cursor: ctx.canvasMode ? 'default' : 'pointer',
              marginLeft: 'auto',
            },
          }, 'Clear'),
        ])),
      ]);
      return wrapCell(comp, inner);
    }

    // ── cardGrid ─────────────────────────────────────────────────────────
    //
    // Grid of cards. Title from titleField, body from bodyFields, optional
    // thumbnail from imageField. Auto-fit columns reflow with cell width.
    // Card click publishes selection + runs rowAction + fires onCardClick.

    function renderCardGrid(comp, ctx) {
      var src = comp.source || {};
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound card grid'));
      }
      return h(CardGridCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function CardGridCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = schema + '.' + table;
      var rowId = cjRowIdFn(ctx, conn, qualified);
      var titleField = comp.titleField || '';
      var bodyFields = comp.bodyFields || [];
      var imageField = comp.imageField || null;
      var rowAction = comp.rowAction || 'detail';
      var rowActionTarget = comp.rowActionTarget || '';
      var title = comp.title || '';
      var cardClickTriggers = triggersForEvent(comp.triggers, 'onCardClick');

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];
      var filters = useFilters(qualified);
      var scope = useScopes(conn, qualified, ctx);
      var reloadNonce = useReloadNonce(qualified);
      // Card highlight — derived from the page-wide selection store (not
      // just local clicks), same as TableSql's row highlight.
      var selSt = React.useState(null);
      var selectedRowId = selSt[0]; var setSelectedRowId = selSt[1];
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!window.Conjure || !window.Conjure.selection) return undefined;
        // Read current selection at mount — row-click navigation can
        // remount this component, and subscribe() only reports FUTURE
        // changes; without the initial read the highlight is lost.
        var cur = window.Conjure.selection.get(qualified, null);
        if (cur) setSelectedRowId(cur.id);
        return window.Conjure.selection.subscribe(function (t, slot, next) {
          if (t !== qualified || slot !== 'primary') return;
          setSelectedRowId(next ? next.id : null);
        });
      }, []);

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (!cancelled) setS({ rows: rows || [], loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, [reloadNonce]);

      if (scope.blank) {
        return wrapCell(comp, scopeBlankEl(scope.blankLabel));
      }
      if (s.loading) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading…'));
      }
      if (s.error) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: '#b00' },
        }, s.error));
      }

      var visibleRows = applyScope(applyFilters(s.rows, filters), scope.scopes);
      function onCardClick(row) {
        return function (event) {
          if (ctx.canvasMode) return;
          setSelectedRowId(rowId(row));
          if (window.Conjure && window.Conjure.selection) {
            window.Conjure.selection.set(qualified, null, { id: rowId(row), record: row });
          }
          if (rowAction === 'openModal' && rowActionTarget) {
            window.dispatchEvent(new CustomEvent('cj-open-modal', {
              detail: { id: rowActionTarget, context: row },
            }));
          } else if (rowAction === 'edit' || rowAction === 'detail') {
            if (window.Conjure && window.Conjure.router) {
              window.Conjure.router.go(table + '/' + rowId(row));
            }
          }
          if (cardClickTriggers.length) {
            var caller = {
              kind: 'cardGrid', id: comp.id || '',
              element: event && event.currentTarget,
              cell: document.getElementById('cj-cmp-' + (comp.id || '')),
              row: row,
            };
            runActions(cardClickTriggers, caller, ctx, event);
          }
        };
      }

      var inner = h('div', {
        style: { height: '100%', display: 'flex', flexDirection: 'column' },
      }, [
        title ? h('h3', { key: 'title', className: 'cj-widget-title', style: { margin: '0 0 8px 0' } }, title) : null,
        h('div', {
          key: 'grid',
          className: 'cj-scroll',
          style: {
            flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
            gap: 12, padding: 4,
          },
        }, visibleRows.map(function (row) {
          return h('div', {
            key: rowId(row),
            onClick: onCardClick(row),
            className: 'cj-card' + (selectedRowId === rowId(row) ? ' cj-selected' : ''),
            style: {
              background: 'var(--cj-card-bg, var(--brand-surface))',
              border: 'var(--cj-card-border, 1px solid var(--brand-border))',
              borderRadius: 'var(--cj-card-radius, var(--brand-radius, 6px))',
              padding: 12,
              cursor: (rowAction === 'none' || ctx.canvasMode) ? 'default' : 'pointer',
              display: 'flex', flexDirection: 'column', gap: 6,
            },
          }, [
            imageField && row[imageField]
              ? h('img', {
                  key: 'img',
                  src: row[imageField],
                  style: {
                    width: '100%', height: 100,
                    objectFit: 'cover', borderRadius: 4,
                  },
                })
              : null,
            h('div', {
              key: 'title',
              className: 'cj-card-name',
              style: { fontWeight: 600 },
            }, String(row[titleField] || '')),
          ].concat(bodyFields.map(function (f) {
            return h('div', {
              key: f,
              className: 'cj-card-sub',
              style: { fontSize: 13, color: 'var(--cj-card-sub-color, var(--brand-text-secondary))' },
            }, String(row[f] || ''));
          })));
        })),
      ]);
      return wrapCell(comp, inner);
    }

    // ── kanban ───────────────────────────────────────────────────────────
    //
    // Column board grouped by groupBy field. Cards show titleField +
    // bodyFields. Click follows rowAction. + Add item per column POSTs
    // a new row seeded with the column's groupBy value.

    function renderKanban(comp, ctx) {
      var src = comp.source || {};
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound kanban'));
      }
      return h(KanbanCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function KanbanCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = schema + '.' + table;
      var rowId = cjRowIdFn(ctx, conn, qualified);
      var groupBy = comp.groupBy || '';
      var titleField = comp.titleField || '';
      var bodyFields = comp.bodyFields || [];
      var rowAction = comp.rowAction || 'detail';
      var rowActionTarget = comp.rowActionTarget || '';
      var title = comp.title || '';
      var cardClickTriggers = triggersForEvent(comp.triggers, 'onCardClick');
      var cardMoveTriggers = triggersForEvent(comp.triggers, 'onCardMove');

      // Drag & drop. Cross-column moves write the card's groupBy — always
      // available (groupBy must be a direct column; you can't write through
      // a join). Within-column reorder needs cardOrderField (a numeric
      // column that stores position); without it, same-column drops are
      // no-ops rather than a reorder that silently doesn't persist.
      var orderField = comp.cardOrderField || '';
      var canDrag = !ctx.canvasMode && !!groupBy && groupBy.indexOf('.') < 0;

      // Column set from a related table (stable columns, empties render)
      // — mirrors _emit_kanban's columnsSource path in wireframe_render.py.
      var colsSrc = comp.columnsSource || {};
      var hasColsSource = !!(colsSrc.connectionId && colsSrc.table
        && comp.columnsLabelField && comp.columnsKeyField);
      var colParts = hasColsSource ? qualifiedSplit(colsSrc) : ['', '', ''];
      var colConn = colParts[0], colSchema = colParts[1], colTable = colParts[2];
      var colQualified = hasColsSource ? (colSchema + '.' + colTable) : '';

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];
      var cst = React.useState({ rows: [], loading: hasColsSource, error: null });
      var colSt = cst[0]; var setColSt = cst[1];
      var filters = useFilters(qualified);
      // Bumping the nonce refetches rows — used after quick-add / delete
      // so the board reflects server truth without a page reload.
      var nSt = React.useState(0); var reloadNonce = nSt[0]; var setReloadNonce = nSt[1];
      // Also refetch when a 'refresh' bus event names this table (or names
      // none = refresh all) — e.g. a modal Submit/Delete writing a row.
      React.useEffect(function () {
        if (!window.Conjure || !window.Conjure.bus) return undefined;
        return window.Conjure.bus.subscribe('refresh', function (payload) {
          var t = payload && payload.table;
          if (!t || t === qualified) setReloadNonce(function (n) { return n + 1; });
        });
      }, []);
      // Right-click context menu: { x, y, row, colK } | null.
      var cmSt = React.useState(null); var ctxMenu = cmSt[0]; var setCtxMenu = cmSt[1];
      // DnD state: the dragged row id, the current drop slot {col, idx},
      // and optimistic field patches ({rowId: {field: value}}) layered
      // over fetched rows until the server confirms (reverted on failure).
      var dgSt = React.useState(null); var dragId = dgSt[0]; var setDragId = dgSt[1];
      var dpSt = React.useState(null); var dropAt = dpSt[0]; var setDropAt = dpSt[1];
      var pSt = React.useState({}); var patches = pSt[0]; var setPatches = pSt[1];
      // Effective per-table ops when the catalog carries them (live path,
      // audience-intersected). Absent → affordances show and the server's
      // 403 is surfaced as a toast. Never a client-side security boundary.
      var tableOps = (ctx.schemaCatalog && ctx.schemaCatalog[conn]
        && ctx.schemaCatalog[conn].ops && ctx.schemaCatalog[conn].ops[qualified]) || null;
      var canCreate = !tableOps || tableOps.create !== false;
      var canDelete = !tableOps || tableOps.delete !== false;
      var addAction = comp.addAction || 'quick';
      var addTarget = comp.addActionTarget || '';
      function toast(msg, tone) {
        if (window.Conjure && window.Conjure.toast) window.Conjure.toast(msg, tone || 'error');
        else console.error(msg);
      }
      // Refs are the authoritative DnD state — the pointer handlers are
      // window-level listeners created at pointerdown, so React state
      // would be stale inside them. State copies drive visuals only.
      var dragIdRef = React.useRef(null);
      var dropRef = React.useRef(null);
      var suppressClickRef = React.useRef(false);

      // The kanban is the one widget with TWO scoped tables (rows +
      // columns): one union selection subscription, per-table scope
      // arrays derived from it.
      var rowScopeDefs = scopeDefsFor(conn, qualified, ctx);
      var colScopeDefs = hasColsSource ? scopeDefsFor(colConn, colQualified, ctx) : [];
      var hubDefs = [];
      var seenHubs = {};
      rowScopeDefs.concat(colScopeDefs).forEach(function (d) {
        if (!seenHubs[d.hub]) { seenHubs[d.hub] = true; hubDefs.push(d); }
      });
      var scopeSel = useScopeSel(hubDefs);
      var rowScopes = makeScopes(rowScopeDefs, scopeSel);
      var colScopes = makeScopes(colScopeDefs, scopeSel);
      var blankInfo = scopeBlankInfo(hubDefs, scopeSel);

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (cancelled) return;
            setS({ rows: rows || [], loading: false, error: null });
            // Fresh server truth supersedes any optimistic move patches.
            setPatches({});
          })
          .catch(function (e) {
            if (!cancelled) setS({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, [reloadNonce]);

      React.useEffect(function () {
        if (!hasColsSource || ctx.canvasMode) {
          if (hasColsSource) setColSt({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + colConn + '/' + colSchema + '/' + colTable)
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (!cancelled) setColSt({ rows: rows || [], loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setColSt({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, []);

      // Context-menu dismissal. MUST sit above the loading/blank early
      // returns with the other hooks — a hook after a conditional return
      // changes the hook count between renders and crashes the component.
      React.useEffect(function () {
        if (!ctxMenu) return undefined;
        var dismiss = function () { setCtxMenu(null); };
        window.addEventListener('pointerdown', dismiss);
        window.addEventListener('blur', dismiss);
        return function () {
          window.removeEventListener('pointerdown', dismiss);
          window.removeEventListener('blur', dismiss);
        };
      }, [ctxMenu]);

      if (blankInfo.blank) {
        return wrapCell(comp, scopeBlankEl(blankInfo.label));
      }
      if (s.loading || colSt.loading) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading…'));
      }
      if (s.error) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: '#b00' },
        }, s.error));
      }

      var visibleRows = applyScope(applyFilters(s.rows, filters), rowScopes);
      // Optimistic move patches layer over fetched rows until confirmed.
      visibleRows = visibleRows.map(function (r) {
        return patches[rowId(r)] ? Object.assign({}, r, patches[rowId(r)]) : r;
      });
      var groups = {};
      var cols;
      if (hasColsSource) {
        var colKey = comp.columnsKeyField;
        var colLabel = comp.columnsLabelField;
        var colOrder = comp.columnsOrderField || '';
        var visCols = applyScope(colSt.rows, colScopes).slice();
        visCols.sort(function (a, b) {
          if (colOrder) {
            var av = a[colOrder], bv = b[colOrder];
            var an = Number(av), bn = Number(bv);
            if (!isNaN(an) && !isNaN(bn)) return an - bn;
            return String(av == null ? '' : av).localeCompare(String(bv == null ? '' : bv));
          }
          return String(a[colLabel] == null ? '' : a[colLabel])
            .localeCompare(String(b[colLabel] == null ? '' : b[colLabel]));
        });
        cols = visCols.map(function (r) {
          return { k: String(r[colKey]), raw: r[colKey], label: String(r[colLabel] == null ? '' : r[colLabel]) };
        });
        var known = {};
        cols.forEach(function (c) { known[c.k] = true; });
        visibleRows.forEach(function (r) {
          var k = String(r[groupBy] == null ? '' : r[groupBy]);
          if (!known[k]) k = '—';
          (groups[k] = groups[k] || []).push(r);
        });
        // Cards matching no column collect in a trailing '—' column so
        // data is never hidden.
        if (groups['—'] && groups['—'].length) {
          cols = cols.concat([{ k: '—', raw: null, label: '—' }]);
        }
      } else {
        visibleRows.forEach(function (r) {
          var k = String(r[groupBy] == null || r[groupBy] === '' ? '—' : r[groupBy]);
          (groups[k] = groups[k] || []).push(r);
        });
        cols = Object.keys(groups).map(function (k) {
          return { k: k, raw: k, label: k };
        });
      }
      if (orderField) {
        Object.keys(groups).forEach(function (k) {
          groups[k].sort(function (a, b) {
            var an = Number(a[orderField]), bn = Number(b[orderField]);
            if (!isNaN(an) && !isNaN(bn)) return an - bn;
            return String(a[orderField] == null ? '' : a[orderField])
              .localeCompare(String(b[orderField] == null ? '' : b[orderField]));
          });
        });
      }

      // ── Drag & drop (pointer events) ──────────────────────────────────
      // NOT HTML5 DnD: the live iframe is sandboxed without
      // allow-same-origin (opaque origin), where Chrome's native drag
      // events are unreliable. Pointer events + elementFromPoint
      // hit-testing work everywhere. Drag arms after 5px of movement so
      // plain clicks pass through untouched; a real drag suppresses the
      // click that follows pointerup.
      function setDrop(next) {
        dropRef.current = next;
        setDropAt(next);
      }
      function cardPointerDown(row) {
        return function (e) {
          if (!canDrag) return;
          if (e.button != null && e.button !== 0) return;
          var startX = e.clientX, startY = e.clientY;
          var active = false;
          var cardEl = e.currentTarget;
          var kbRoot = cardEl.closest ? cardEl.closest('[data-cj-kb]') : null;
          // Floating ghost — a clone of the card that follows the cursor.
          // We own the drag (pointer events), so there's no native drag
          // image; this is its replacement.
          var ghost = null;
          var grabX = 0, grabY = 0;
          function makeGhost() {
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
          }
          function killGhost() {
            if (ghost && ghost.parentNode) ghost.parentNode.removeChild(ghost);
            ghost = null;
          }
          function hitTest(ev) {
            var el = document.elementFromPoint(ev.clientX, ev.clientY);
            if (!el || !el.closest) return null;
            var colEl = el.closest('[data-cj-kb-col]');
            if (!colEl || (kbRoot && !kbRoot.contains(colEl))) return null;
            var colK = colEl.getAttribute('data-cj-kb-col');
            if (colK === '—') return null;
            var cardEl = el.closest('[data-cj-kb-card]');
            var idx;
            if (cardEl && colEl.contains(cardEl)) {
              var i = parseInt(cardEl.getAttribute('data-cj-kb-idx'), 10) || 0;
              var rect = cardEl.getBoundingClientRect();
              idx = (ev.clientY - rect.top) < rect.height / 2 ? i : i + 1;
            } else {
              idx = colEl.querySelectorAll('[data-cj-kb-card]').length;
            }
            return { col: colK, idx: idx };
          }
          function onMove(ev) {
            if (!active) {
              var dx = ev.clientX - startX, dy = ev.clientY - startY;
              if (dx * dx + dy * dy < 25) return;
              active = true;
              dragIdRef.current = rowId(row);
              setDragId(rowId(row));
              makeGhost();
            }
            ev.preventDefault();
            if (ghost) {
              ghost.style.left = (ev.clientX - grabX) + 'px';
              ghost.style.top = (ev.clientY - grabY) + 'px';
            }
            var slot = hitTest(ev);
            var cur = dropRef.current;
            if (!slot) { if (cur) setDrop(null); return; }
            if (!cur || cur.col !== slot.col || cur.idx !== slot.idx) setDrop(slot);
          }
          function onUp() {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            window.removeEventListener('pointercancel', onUp);
            killGhost();
            if (!active) return;
            suppressClickRef.current = true;
            setTimeout(function () { suppressClickRef.current = false; }, 0);
            var at = dropRef.current;
            var id = dragIdRef.current;
            dragIdRef.current = null;
            setDragId(null);
            setDrop(null);
            if (at != null && id != null) performDrop(id, at);
          }
          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
          window.addEventListener('pointercancel', onUp);
        };
      }
      function performDrop(id, at) {
          var col = null;
          cols.forEach(function (c) { if (c.k === at.col) col = c; });
          if (col == null || col.k === '—') return;
          var moving = null;
          var fromColKey = null;
          var origIdx = -1;
          cols.forEach(function (c) {
            (groups[c.k] || []).forEach(function (r, i) {
              if (String(rowId(r)) === String(id)) { moving = r; fromColKey = c.k; origIdx = i; }
            });
          });
          if (!moving) return;
          var sameCol = fromColKey === col.k;
          if (sameCol && !orderField) return;
          var target = (groups[col.k] || []).filter(function (r) { return String(rowId(r)) !== String(id); });
          var idx = at.idx;
          if (sameCol && origIdx >= 0 && origIdx < idx) idx = idx - 1;
          idx = Math.max(0, Math.min(idx, target.length));
          if (sameCol && idx === origIdx) return;
          target.splice(idx, 0, moving);

          var movePatch = {};
          if (!sameCol) movePatch[groupBy] = col.raw;
          var updates = [];
          if (orderField) {
            // Renumber the target column 1..n; PATCH only what changed.
            target.forEach(function (r, i) {
              var want = i + 1;
              var patch = String(rowId(r)) === String(id) ? Object.assign({}, movePatch) : {};
              if (Number(r[orderField]) !== want) patch[orderField] = want;
              if (Object.keys(patch).length) updates.push({ id: rowId(r), patch: patch });
            });
          } else if (Object.keys(movePatch).length) {
            updates.push({ id: id, patch: movePatch });
          }
          if (!updates.length) return;

          setPatches(function (p) {
            var n = Object.assign({}, p);
            updates.forEach(function (u) { n[u.id] = Object.assign({}, n[u.id] || {}, u.patch); });
            return n;
          });
          var chain = Promise.resolve();
          updates.forEach(function (u) {
            chain = chain.then(function () {
              return fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(u.id), {
                method: 'PATCH',
                headers: {
                  'Content-Type': 'application/json',
                  'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
                },
                body: JSON.stringify(u.patch),
              }).then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); });
            });
          });
          chain.then(function () {
            if (cardMoveTriggers.length) {
              var caller = {
                kind: 'kanban', id: comp.id || '',
                cell: document.getElementById('cj-cmp-' + (comp.id || '')),
                row: Object.assign({}, moving, movePatch),
                fromColumn: fromColKey, toColumn: col.k,
              };
              runActions(cardMoveTriggers, caller, ctx, null);
            }
          }).catch(function (err) {
            // Revert the optimistic layer + fail visibly.
            setPatches(function (p) {
              var n = Object.assign({}, p);
              updates.forEach(function (u) { delete n[u.id]; });
              return n;
            });
            if (window.Conjure && window.Conjure.toast) {
              window.Conjure.toast('Move failed: ' + err.message, 'error');
            } else {
              console.error('Kanban move failed', err);
            }
          });
      }

      function onCardClick(row) {
        return function (event) {
          if (ctx.canvasMode) return;
          // A drag just ended on this card — swallow the synthetic click.
          if (suppressClickRef.current) return;
          if (window.Conjure && window.Conjure.selection) {
            window.Conjure.selection.set(qualified, null, { id: rowId(row), record: row });
          }
          if (rowAction === 'openModal' && rowActionTarget) {
            window.dispatchEvent(new CustomEvent('cj-open-modal', {
              detail: { id: rowActionTarget, context: row },
            }));
          } else if (rowAction === 'edit' || rowAction === 'detail') {
            if (window.Conjure && window.Conjure.router) {
              window.Conjure.router.go(table + '/' + rowId(row));
            }
          }
          if (cardClickTriggers.length) {
            var caller = {
              kind: 'kanban', id: comp.id || '',
              element: event && event.currentTarget,
              cell: document.getElementById('cj-cmp-' + (comp.id || '')),
              row: row,
            };
            runActions(cardClickTriggers, caller, ctx, event);
          }
        };
      }

      function addSeed(colValue, count) {
        var seed = {}; seed[groupBy] = colValue;
        // Adding while hub-scoped seeds the FK too — a task added to a
        // project-filtered board belongs to that project.
        rowScopes.forEach(function (sc) { if (sc.sel) seed[sc.fk] = sc.sel.id; });
        // New card lands at the bottom of its column.
        if (orderField) seed[orderField] = (count || 0) + 1;
        return seed;
      }
      function addClick(colValue, count) {
        return function () {
          if (ctx.canvasMode) return;
          var seed = addSeed(colValue, count);
          if (addAction === 'openModal' && addTarget) {
            // The modal (a create-mode Detail) does the real add; the
            // seed rides along as modal context.
            window.dispatchEvent(new CustomEvent('cj-open-modal', {
              detail: { id: addTarget, context: seed },
            }));
            return;
          }
          fetch('/data/' + conn + '/' + schema + '/' + table, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
            },
            body: JSON.stringify(seed),
          }).then(function (r) {
            if (!r.ok) {
              // Required fields the seed can't know about are the usual
              // cause — point the author at the modal option.
              throw new Error('HTTP ' + r.status
                + (r.status >= 500 ? ' (the table may require fields quick-add can’t provide — use an Add modal)' : ''));
            }
            setReloadNonce(function (n) { return n + 1; });
          }).catch(function (e) {
            toast('Add failed: ' + e.message);
          });
        };
      }

      // ── Right-click context menu (Edit / Move to top / Delete) ────────
      // NOTE: the dismiss effect lives up with the other hooks (before
      // the loading/blank early returns) — see the useEffect above.
      function cardContextMenu(row, colK) {
        return function (e) {
          if (ctx.canvasMode) return;
          e.preventDefault();
          e.stopPropagation();
          setCtxMenu({ x: e.clientX, y: e.clientY, row: row, colK: colK });
        };
      }
      function menuDelete(row) {
        var label = String(row[titleField] || rowId(row));
        if (!window.confirm('Delete "' + label + '"? This cannot be undone.')) return;
        fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(rowId(row)), {
          method: 'DELETE',
          headers: { 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) },
        }).then(function (r) {
          if (!r.ok) {
            throw new Error(r.status === 403
              ? 'your role can’t delete from this table'
              : 'HTTP ' + r.status);
          }
          setReloadNonce(function (n) { return n + 1; });
        }).catch(function (e) {
          toast('Delete failed: ' + e.message);
        });
      }
      function renderCtxMenu() {
        if (!ctxMenu) return null;
        var row = ctxMenu.row;
        var item = function (label, onPick, danger) {
          return h('div', {
            key: label,
            // pointerdown fires before the window dismiss listener's
            // effect teardown — run the action then close ourselves.
            onPointerDown: function (e) {
              e.stopPropagation();
              setCtxMenu(null);
              onPick();
            },
            style: {
              padding: '7px 14px', fontSize: 12, cursor: 'pointer',
              color: danger ? '#dc2626' : 'var(--brand-text)',
              whiteSpace: 'nowrap',
            },
            onMouseEnter: function (e) { e.currentTarget.style.background = 'var(--brand-bg)'; },
            onMouseLeave: function (e) { e.currentTarget.style.background = 'transparent'; },
          }, label);
        };
        var items = [];
        if (rowAction !== 'none') {
          items.push(item('Edit', function () {
            onCardClick(row)({ currentTarget: null });
          }));
        }
        if (orderField && canDrag) {
          items.push(item('Move to top', function () {
            performDrop(rowId(row), { col: ctxMenu.colK, idx: 0 });
          }));
        }
        if (canDelete) {
          items.push(item('Delete…', function () { menuDelete(row); }, true));
        }
        if (!items.length) return null;
        return h('div', {
          key: '__ctxmenu',
          style: {
            position: 'fixed', left: ctxMenu.x, top: ctxMenu.y, zIndex: 10000,
            minWidth: 150, padding: '4px 0',
            background: 'var(--brand-surface)',
            border: '1px solid var(--brand-border)',
            borderRadius: 'var(--brand-radius, 6px)',
            boxShadow: '0 8px 24px rgba(0,0,0,0.25)',
          },
        }, items);
      }

      var inner = h('div', {
        'data-cj-kb': comp.id || '',
        style: {
          height: '100%', display: 'flex', flexDirection: 'column',
          minHeight: 0, overflow: 'hidden',
        },
      }, [
        title
          ? h('h3', { key: 'title', style: { margin: '0 0 8px 0', flex: 'none' } }, title)
          : null,
        h('div', {
          key: 'cols',
          className: 'cj-scroll',
          style: {
            flex: 1, minHeight: 0,
            display: 'flex', flexDirection: 'row', gap: 12,
            overflowX: 'auto', padding: 4,
          },
        }, cols.map(function (col) {
          var cards = groups[col.k] || [];
          var isDropCol = dragId != null && dropAt && dropAt.col === col.k && col.k !== '—';
          var indicator = function (key) {
            return h('div', {
              key: '__drop-' + key,
              style: { height: 3, borderRadius: 2, background: 'var(--brand-primary)', flex: 'none' },
            });
          };
          var cardEls = [];
          cards.forEach(function (row, i) {
            if (isDropCol && dropAt.idx === i) cardEls.push(indicator(i));
            cardEls.push(h('div', {
              key: rowId(row),
              onClick: onCardClick(row),
              onPointerDown: cardPointerDown(row),
              onContextMenu: cardContextMenu(row, col.k),
              'data-cj-kb-card': '',
              'data-cj-kb-idx': i,
              style: {
                padding: 8, background: 'var(--brand-surface)',
                borderRadius: 4,
                opacity: dragId != null && String(dragId) === String(rowId(row)) ? 0.4 : 1,
                userSelect: canDrag ? 'none' : undefined,
                cursor: canDrag ? 'grab'
                  : (rowAction === 'none' || ctx.canvasMode) ? 'default' : 'pointer',
              },
            }, [
              h('div', {
                key: 'title',
                style: { fontWeight: 600 },
              }, String(row[titleField] || '')),
            ].concat(bodyFields.map(function (f) {
              return h('div', {
                key: f,
                style: {
                  fontSize: 12, color: 'var(--brand-text-secondary)',
                },
              }, String(row[f] || ''));
            }))));
          });
          if (isDropCol && dropAt.idx >= cards.length) cardEls.push(indicator('end'));
          return h('div', {
            key: col.k,
            'data-cj-kb-col': col.k,
            style: {
              minWidth: 240,
              display: 'flex', flexDirection: 'column',
              minHeight: 0,
              background: 'var(--brand-bg)',
              border: isDropCol
                ? '1px solid var(--brand-primary)'
                : '1px solid var(--brand-border)',
              borderRadius: 'var(--brand-radius, 6px)',
            },
          }, [
            h('div', {
              key: 'h',
              style: {
                flex: 'none', padding: 8, fontWeight: 600,
                borderBottom: '1px solid var(--brand-border)',
              },
            }, col.label + ' (' + cards.length + ')'),
            h('div', {
              key: 'cards',
              className: 'cj-scroll',
              style: {
                flex: 1, minHeight: 0, overflowY: 'auto', padding: 6,
                display: 'flex', flexDirection: 'column', gap: 6,
              },
            }, cardEls),
            h('div', {
              key: 'add',
              style: {
                flex: 'none', padding: 6,
                borderTop: '1px solid var(--brand-border)',
              },
            }, (col.k === '—' && hasColsSource) || addAction === 'none' || !canCreate ? null : h('button', {
              onClick: addClick(col.raw, cards.length),
              disabled: ctx.canvasMode,
              style: {
                width: '100%', padding: '6px 8px',
                background: 'transparent',
                border: '1px dashed var(--brand-text-secondary)',
                borderRadius: 4,
                cursor: ctx.canvasMode ? 'default' : 'pointer',
                color: 'var(--brand-text-secondary)',
              },
            }, '+ Add item')),
          ]);
        })),
        renderCtxMenu(),
      ]);
      return wrapCell(comp, inner);
    }

    // ── chart (Recharts) ─────────────────────────────────────────────────
    //
    // Fetches source, aggregates per xAxis (and seriesField if set),
    // renders the configured chartType inside ResponsiveContainer.

    function renderChart(comp, ctx) {
      var src = comp.source || {};
      if (!src.connectionId || !src.table) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound chart'));
      }
      return h(ChartCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function ChartCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var qualified = schema + '.' + table;
      var ct = comp.chartType || 'bar';
      var x = comp.xAxis || '';
      var y = comp.yAxis || '';
      var aggOp = comp.aggregation || 'sum';
      var seriesField = comp.seriesField || null;
      var stackMode = comp.stackMode || 'none';
      var showLegend = comp.showLegend !== false;
      var showValues = !!comp.showValues;
      var showGrid = comp.showGrid !== false;
      var title = comp.title || '';

      var st = React.useState({ rows: [], loading: true, error: null });
      var s = st[0]; var setS = st[1];
      var filters = useFilters(qualified);
      var scope = useScopes(conn, qualified, ctx);
      var reloadNonce = useReloadNonce(qualified);

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ rows: [], loading: false, error: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + fieldsQs(comp))
          .then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
          })
          .then(function (rows) {
            if (!cancelled) setS({ rows: rows || [], loading: false, error: null });
          })
          .catch(function (e) {
            if (!cancelled) setS({ rows: [], loading: false, error: String(e) });
          });
        return function () { cancelled = true; };
      }, [reloadNonce]);

      if (s.loading) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading chart…'));
      }
      if (s.error) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: '#b00' },
        }, s.error));
      }
      if (!window.Recharts) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Chart library not loaded.'));
      }

      var R = window.Recharts;
      function aggFn(values, op) {
        if (op === 'count') return values.length;
        if (op === 'distinctCount') {
          var seen = {};
          values.forEach(function (v) { seen[v] = true; });
          return Object.keys(seen).length;
        }
        var nums = values.map(Number).filter(function (v) { return !isNaN(v); });
        if (!nums.length) return 0;
        if (op === 'sum') return nums.reduce(function (a, b) { return a + b; }, 0);
        if (op === 'avg') return nums.reduce(function (a, b) { return a + b; }, 0) / nums.length;
        if (op === 'min') return Math.min.apply(null, nums);
        if (op === 'max') return Math.max.apply(null, nums);
        return 0;
      }

      var visibleRows = applyScope(applyFilters(s.rows, filters), scope.scopes);
      var groups = {};
      var seriesKeys = {};
      visibleRows.forEach(function (r) {
        var k = r[x];
        var sk = seriesField ? r[seriesField] : '__main__';
        seriesKeys[sk] = true;
        groups[k] = groups[k] || { __x: k };
        groups[k][sk] = (groups[k][sk] || []).concat([r[y]]);
      });
      var keys = Object.keys(seriesKeys);
      var data = Object.keys(groups).map(function (k) {
        var row = { __x: groups[k].__x };
        keys.forEach(function (sk) {
          row[sk] = aggFn(groups[k][sk] || [], aggOp);
        });
        return row;
      });

      // Sort + Top N — mirrors the "Sort + Top N" control in chart settings.
      // 'xAxis' sorts by category label; 'yAxis' by total aggregated value
      // across all series. limit (only offered when sorting is on) then keeps
      // the leading N rows, which is what tames a busy many-slice pie.
      var sortBy = comp.sortBy || 'none';
      var sortDir = comp.sortDir || 'desc';
      if (sortBy !== 'none') {
        var dir = sortDir === 'asc' ? 1 : -1;
        data.sort(function (a, b) {
          if (sortBy === 'xAxis') {
            return String(a.__x == null ? '' : a.__x)
              .localeCompare(String(b.__x == null ? '' : b.__x)) * dir;
          }
          var av = keys.reduce(function (sum, sk) { return sum + (Number(a[sk]) || 0); }, 0);
          var bv = keys.reduce(function (sum, sk) { return sum + (Number(b[sk]) || 0); }, 0);
          return (av - bv) * dir;
        });
      }
      var limit = comp.limit;
      if (limit && limit > 0 && data.length > limit) {
        data = data.slice(0, limit);
      }

      var palette = ['var(--brand-primary)', '#6b7280', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6'];

      function chart() {
        if (ct === 'pie' || ct === 'donut') {
          return h(R.PieChart, null, [
            h(R.Pie, {
              key: 'pie',
              data: data, dataKey: keys[0], nameKey: '__x',
              cx: '50%', cy: '50%', outerRadius: '80%',
              innerRadius: ct === 'donut' ? '45%' : 0,
              label: showValues,
            }, data.map(function (_, i) {
              return h(R.Cell, { key: i, fill: palette[i % palette.length] });
            })),
            h(R.Tooltip, { key: 'tt' }),
            // A many-category pie otherwise lets the legend grow until it
            // swallows the whole container and the pie collapses to nothing.
            // Cap + scroll the legend so the pie always keeps the bulk of the
            // height. (See also: the Sort + Top N control, which should trim
            // the slice count at the data layer.)
            showLegend ? h(R.Legend, {
              key: 'lg',
              wrapperStyle: { maxHeight: 96, overflowY: 'auto' },
            }) : null,
          ]);
        }
        if (ct === 'scatter') {
          return h(R.ScatterChart, null, [
            showGrid ? h(R.CartesianGrid, { key: 'g' }) : null,
            h(R.XAxis, { key: 'x', dataKey: x, type: 'number' }),
            h(R.YAxis, { key: 'y', dataKey: y, type: 'number' }),
            h(R.Tooltip, { key: 'tt' }),
            h(R.Scatter, { key: 'sc', data: visibleRows, fill: palette[0] }),
          ]);
        }
        var Outer = (ct === 'bar' || ct === 'horizontalBar') ? R.BarChart
                  : (ct === 'line') ? R.LineChart
                  : R.AreaChart;
        var Series = (ct === 'bar' || ct === 'horizontalBar') ? R.Bar
                   : (ct === 'line') ? R.Line
                   : R.Area;
        return h(Outer, {
          data: data,
          layout: ct === 'horizontalBar' ? 'vertical' : 'horizontal',
        }, [
          showGrid ? h(R.CartesianGrid, { key: 'g' }) : null,
          h(R.XAxis, ct === 'horizontalBar'
            ? { key: 'x', type: 'number' }
            : { key: 'x', dataKey: '__x' }),
          h(R.YAxis, ct === 'horizontalBar'
            ? { key: 'y', type: 'category', dataKey: '__x' }
            : { key: 'y' }),
          h(R.Tooltip, { key: 'tt' }),
          (showLegend && keys.length > 1) ? h(R.Legend, { key: 'lg' }) : null,
        ].concat(keys.map(function (sk, i) {
          return h(Series, {
            key: sk, dataKey: sk,
            name: sk === '__main__' ? (y || 'value') : sk,
            fill: palette[i % palette.length],
            stroke: palette[i % palette.length],
            stackId: stackMode === 'stacked' ? 'stack' : undefined,
          });
        })));
      }

      var inner = h('div', {
        style: { height: '100%', display: 'flex', flexDirection: 'column' },
      }, [
        title
          ? h('h3', {
              key: 'title',
              style: { margin: '0 0 8px 0', fontFamily: 'var(--brand-font-heading)' },
            }, title)
          : null,
        h('div', {
          key: 'wrap',
          style: { flex: 1, minHeight: 0 },
        }, h(R.ResponsiveContainer, { width: '100%', height: '100%' }, chart())),
      ]);
      return wrapCell(comp, scope.blank ? scopeBlankEl(scope.blankLabel) : inner);
    }

    // ── richTextEditor ───────────────────────────────────────────────────
    //
    // Editable rich-text bound to source/field. Renders via
    // window.Conjure.RichTextEditor (the Quill-backed runtime primitive).
    // onChange fires after every keystroke / formatting change.

    function renderRichTextEditor(comp, ctx) {
      var src = comp.source || {};
      var field = comp.field || '';
      if (ctx.canvasMode) {
        // Canvas mock — never fetches, never needs the Quill primitive
        // (which only exists in the live iframe shell). Inside a Detail
        // the source is INHERITED, so a field alone means bound; only a
        // truly field-less editor shows the unbound hint. Bindings stay
        // visible per the canvas-is-editable contract.
        var boundChip = field
          ? h('span', {
              style: {
                fontSize: 11, padding: '1px 8px', borderRadius: 999,
                background: 'color-mix(in srgb, var(--brand-primary) 18%, transparent)',
                color: 'var(--brand-primary)',
              },
            }, '{{' + field + '}}')
          : h('span', {
              style: { fontSize: 11, color: 'var(--brand-text-secondary)' },
            }, 'Unbound rich text editor');
        return wrapCell(comp, h('div', {
          style: {
            height: '100%', display: 'flex', flexDirection: 'column',
            border: '1px solid var(--brand-border)',
            borderRadius: 'var(--brand-radius, 6px)', overflow: 'hidden',
          },
        }, [
          h('div', {
            key: 'toolbar',
            style: {
              display: 'flex', gap: 10, padding: '4px 10px', flex: 'none',
              borderBottom: '1px solid var(--brand-border)',
              color: 'var(--brand-text-secondary)', fontSize: 12,
            },
          }, ['B', 'I', 'H', '•', '1.', '🔗'].map(function (t, i) {
            return h('span', { key: i, style: { fontWeight: t === 'B' ? 700 : 400, fontStyle: t === 'I' ? 'italic' : 'normal' } }, t);
          })),
          h('div', {
            key: 'body',
            style: { flex: 1, minHeight: 0, padding: 10, display: 'flex', alignItems: 'flex-start' },
          }, boundChip),
        ]));
      }
      if (!src.connectionId || !src.table || !field) {
        return wrapCell(comp, h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Unbound rich text editor'));
      }
      return h(RichTextEditorCell, { key: comp.id, comp: comp, ctx: ctx });
    }

    function RichTextEditorCell(props) {
      var comp = props.comp; var ctx = props.ctx;
      var parts = qualifiedSplit(comp.source);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var rowId = cjRowIdFn(ctx, conn, schema ? schema + '.' + table : table);
      var field = comp.field;
      var placeholder = comp.placeholder || '';
      var toolbar = comp.toolbar
        || ['bold', 'italic', 'headings', 'bulletList', 'orderedList', 'link'];
      var title = comp.title || '';
      var cid = comp.id || '';
      var changeActions = triggersForEvent(comp.triggers, 'onChange');

      var st = React.useState({ html: '', loading: true, error: null, rowId: null });
      var s = st[0]; var setS = st[1];

      React.useEffect(function () {
        if (ctx.canvasMode) {
          setS({ html: '', loading: false, error: null, rowId: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + '?limit=1')
          .then(function (r) { return r.ok ? r.json() : []; })
          .then(function (rows) {
            if (cancelled) return;
            var row = (rows && rows[0]) || {};
            setS({
              html: row[field] || '', loading: false, error: null,
              rowId: rowId(row),
            });
          })
          .catch(function (e) {
            if (!cancelled) setS({
              html: '', loading: false, error: String(e), rowId: null,
            });
          });
        return function () { cancelled = true; };
      }, []);

      function onEditorChange(html) {
        if (ctx.canvasMode) return;
        // Debounce-ish: fire PATCH on every change; the user's network
        // tab gets noisy but it matches the Python emitter's behavior.
        // A v2 should debounce inside Conjure.RichTextEditor.
        if (s.rowId != null) {
          var body = {}; body[field] = html;
          fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(s.rowId), {
            method: 'PATCH',
            headers: {
              'Content-Type': 'application/json',
              'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
            },
            body: JSON.stringify(body),
          });
        }
        if (changeActions.length) {
          var caller = {
            kind: 'richTextEditor', id: cid,
            element: document.getElementById('cj-cmp-' + cid),
            cell: document.getElementById('cj-cmp-' + cid),
            value: html,
          };
          runActions(changeActions, caller, ctx, null);
        }
      }

      var inner;
      if (s.loading) {
        inner = h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Loading…');
      } else if (s.error) {
        inner = h('div', { style: { padding: 12, color: '#b00' } }, s.error);
      } else if (!window.Conjure || !window.Conjure.RichTextEditor) {
        inner = h('div', {
          style: { padding: 12, color: 'var(--brand-text-secondary)' },
        }, 'Rich text editor not loaded.');
      } else {
        inner = h('div', {
          style: { height: '100%', display: 'flex', flexDirection: 'column' },
        }, [
          title
            ? h('h4', {
                key: 'title',
                style: { margin: '0 0 8px 0', fontSize: 13, fontWeight: 600 },
              }, title)
            : null,
          h('div', {
            key: 'editor',
            style: { flex: 1, minHeight: 0 },
          }, h(window.Conjure.RichTextEditor, {
            value: s.html,
            placeholder: placeholder,
            toolbar: toolbar,
            readOnly: ctx.canvasMode,
            onChange: onEditorChange,
          })),
        ]);
      }
      return wrapCell(comp, inner);
    }

    // ── modal ────────────────────────────────────────────────────────────
    //
    // Modals are top-level siblings to sections. State lives in a single
    // App-level hook (set up by useModalState below). Open/close events
    // are dispatched via custom DOM events, same contract as the Python
    // renderer used. Each modal renders null when closed so child
    // components unmount cleanly.

    function useModalState(wf, ctx) {
      var st = React.useState({});
      var modalState = st[0]; var setModalState = st[1];
      React.useEffect(function () {
        function onOpen(e) {
          var id = (e && e.detail && e.detail.id) || null;
          var openCtx = (e && e.detail && e.detail.context) || null;
          if (!id) return;
          setModalState(function (s) {
            var n = Object.assign({}, s);
            n[id] = { open: true, context: openCtx };
            return n;
          });
          // Fire onOpen triggers on next tick so the panel is in the DOM
          // when the action body runs.
          if (ctx.canvasMode) return;
          setTimeout(function () {
            var modal = (wf.modals || []).find(function (m) { return m.id === id; });
            if (!modal) return;
            var actions = triggersForEvent(modal.triggers, 'onOpen');
            if (!actions.length) return;
            var caller = {
              kind: 'modal', id: id,
              element: document.getElementById('cj-mdl-' + id + '-panel'),
              panel: document.getElementById('cj-mdl-' + id + '-panel'),
              backdrop: document.getElementById('cj-mdl-' + id),
            };
            runActions(actions, caller, ctx, e);
          }, 0);
        }
        function onClose(e) {
          var id = (e && e.detail && e.detail.id) || null;
          if (!id) return;
          var commit = function () {
            setModalState(function (s) {
              var n = Object.assign({}, s);
              n[id] = { open: false, context: null };
              return n;
            });
          };
          if (ctx.canvasMode) { commit(); return; }
          var panelEl = document.getElementById('cj-mdl-' + id + '-panel');
          var backdropEl = document.getElementById('cj-mdl-' + id);
          var modal = (wf.modals || []).find(function (m) { return m.id === id; });
          var actions = modal ? triggersForEvent(modal.triggers, 'onClose') : [];
          if (!actions.length) { commit(); return; }
          // Run actions, await any promises, then commit close. Mirrors
          // Python's two-phase close that enables exit animations.
          var caller = {
            kind: 'modal', id: id,
            element: panelEl, panel: panelEl, backdrop: backdropEl,
          };
          var promises = actions.map(function (a) {
            try {
              if (a.type === 'runAction') {
                var fn = ctx.actions && ctx.actions[a.actionId];
                if (typeof fn === 'function') {
                  var p = fn(e, makeActionCtx(caller, ctx));
                  return p && typeof p.then === 'function'
                    ? p.catch(function (err) { console.error(err); })
                    : Promise.resolve();
                }
              }
              invokeAction(a, caller, ctx, e);
            } catch (err) { console.error(err); }
            return Promise.resolve();
          });
          Promise.all(promises).then(commit, commit);
        }
        window.addEventListener('cj-open-modal', onOpen);
        window.addEventListener('cj-close-modal', onClose);
        return function () {
          window.removeEventListener('cj-open-modal', onOpen);
          window.removeEventListener('cj-close-modal', onClose);
        };
      }, []);
      return modalState;
    }

    function renderModal(modal, modalState, ctx) {
      var mid = modal.id || '';
      var st = modalState[mid];
      if (!st || !st.open) return null;
      var cols = parseInt(modal.gridCols, 10) || 12;
      var rows = parseInt(modal.gridRows, 10) || 12;
      var title = modal.title || '';
      var showX = modal.showCloseX !== false;
      var blockBg = modal.blockBackground !== false;
      var pw = modal.previewWidth || 1000;
      var ph = modal.previewHeight || 640;
      var backdropColor = blockBg ? 'rgba(0,0,0,0.4)' : 'transparent';

      function close() {
        window.dispatchEvent(new CustomEvent('cj-close-modal', {
          detail: { id: mid },
        }));
      }

      // Mark modal scope for children so a Detail's built-in Submit/Cancel/
      // Delete buttons close THIS modal on completion (rather than
      // history.back(), the detail-as-route behavior — a no-op for an
      // event-opened modal). Mirrors ctx.enclosing_modal_id in the .py emitter.
      var modalCtx = Object.assign({}, ctx, { enclosingModalId: mid });
      var children = (modal.components || []).map(function (c) {
        return renderComponent(c, modalCtx);
      });

      return h('div', {
        key: mid,
        id: 'cj-mdl-' + mid,
        'data-cj-id': mid,
        'data-cj-kind': 'modal',
        onClick: function (e) { if (e.target === e.currentTarget) close(); },
        style: {
          position: 'fixed', inset: 0, zIndex: 1000,
          background: backdropColor,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          padding: 24,
        },
      }, h('div', {
        id: 'cj-mdl-' + mid + '-panel',
        className: 'cj-modal',
        style: {
          width: pw, height: ph,
          maxWidth: 'calc(100vw - 48px)',
          maxHeight: 'calc(100vh - 48px)',
          background: 'var(--cj-modal-bg, var(--brand-bg))',
          borderRadius: 'var(--cj-modal-radius, var(--brand-radius, 8px))',
          display: 'flex', flexDirection: 'column',
          padding: 16, overflow: 'hidden',
        },
      }, [
        h('div', {
          key: 'header',
          style: {
            display: 'flex', alignItems: 'center', justifyContent: 'space-between',
            marginBottom: 12, flexShrink: 0,
          },
        }, [
          h('h3', {
            key: 't',
            style: {
              margin: 0, fontSize: 16, fontWeight: 600,
              color: 'var(--brand-text)',
            },
          }, title),
          showX
            ? h('button', {
                key: 'x',
                onClick: close,
                style: {
                  background: 'transparent', border: 'none', cursor: 'pointer',
                  fontSize: 20, color: 'var(--brand-text)',
                  lineHeight: 1, padding: 0,
                },
              }, '×')
            : null,
        ]),
        h('div', {
          key: 'inner',
          id: 'cj-modal-' + mid + '-inner',
          style: {
            flex: 1, display: 'grid',
            gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
            gridTemplateRows: 'repeat(' + rows + ', 1fr)',
            gap: 0, minHeight: 0, overflow: 'auto',
          },
        }, children),
      ]));
    }

    // ── image ────────────────────────────────────────────────────────────
    //
    // Decorative mode (src set) renders <img>. Input mode (source + field)
    // fetches the row's URL and opens openMediaPicker on click. Empty src
    // renders a labeled placeholder.

    function renderImage(comp, ctx) {
      var src = comp.source;
      var field = comp.field || '';
      var alt = comp.alt || '';

      if (src && field) {
        return h(InputImage, {
          key: comp.id, comp: comp, src: src, field: field, alt: alt,
          canvasMode: ctx.canvasMode, ctx: ctx,
        });
      }

      var srcUrl = comp.src || '';
      if (srcUrl) {
        return wrapCell(comp, h('img', {
          src: srcUrl, alt: alt,
          style: { width: '100%', height: '100%', objectFit: 'contain' },
        }));
      }

      return wrapCell(comp, h('div', {
        style: {
          height: '100%',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          border: '1px dashed var(--brand-text-secondary)',
          color: 'var(--brand-text-secondary)',
        },
      }, 'Image'));
    }

    function InputImage(props) {
      var comp = props.comp;
      var parts = qualifiedSplit(props.src);
      var conn = parts[0], schema = parts[1], table = parts[2];
      var rowId = cjRowIdFn(props.ctx, conn, schema ? schema + '.' + table : table);
      var stateHook = React.useState({ url: '', loading: true, rowId: null });
      var s = stateHook[0]; var setS = stateHook[1];
      React.useEffect(function () {
        if (props.canvasMode) {
          setS({ url: '', loading: false, rowId: null });
          return undefined;
        }
        var cancelled = false;
        fetch('/data/' + conn + '/' + schema + '/' + table + '?limit=1')
          .then(function (r) { return r.ok ? r.json() : []; })
          .then(function (rows) {
            if (cancelled) return;
            var row = (rows && rows[0]) || {};
            setS({ url: row[props.field] || '', loading: false, rowId: rowId(row) });
          });
        return function () { cancelled = true; };
      }, []);

      function onClick() {
        if (props.canvasMode) return;
        if (!window.Conjure || !window.Conjure.openMediaPicker) return;
        window.Conjure.openMediaPicker({}).then(function (url) {
          if (!url || !s.rowId) return;
          fetch('/data/' + conn + '/' + schema + '/' + table + '/' + encodeURIComponent(s.rowId), {
            method: 'PATCH',
            headers: {
              'Content-Type': 'application/json',
              'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
            },
            body: JSON.stringify((function () {
              var b = {}; b[props.field] = url; return b;
            })()),
          });
          setS({ url: url, loading: false, rowId: s.rowId });
        });
      }

      var inner = s.url
        ? h('img', {
            src: s.url, alt: props.alt, onClick: onClick,
            style: {
              width: '100%', height: '100%',
              objectFit: 'contain',
              cursor: props.canvasMode ? 'default' : 'pointer',
            },
          })
        : h('div', {
            onClick: onClick,
            style: {
              border: '1px dashed var(--brand-text-secondary)',
              height: '100%',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              cursor: props.canvasMode ? 'default' : 'pointer',
              color: 'var(--brand-text-secondary)',
            },
          }, props.canvasMode ? 'Image input' : 'Click to upload');

      return wrapCell(comp, inner);
    }

    // ── Dispatch ─────────────────────────────────────────────────────────
    //
    // Maps wireframe component `kind` → renderer function. Every kind
    // covered by Pydantic's COVERED_KINDS in wireframe.py belongs here;
    // unsupported kinds fall through to a placeholder so an early port can
    // still see the rest of the page.

    var RENDERERS = {
      text:         renderText,
      divider:      renderDivider,
      verticalLine: renderVerticalLine,
      button:       renderButton,
      iconButton:   renderIconButton,
      input:        renderInput,
      checkbox:     renderCheckbox,
      blockText:    renderBlockText,
      image:        renderImage,
      kpi:            renderKpi,
      tabs:           renderTabs,
      bottomTabs:     renderBottomTabs,
      table:          renderTable,
      detail:         renderDetail,
      aiPanel:        renderAiPanel,
      login:          renderLogin,
      logout:         renderLogout,
      sso:            renderSso,
      filterBar:      renderFilterBar,
      cardGrid:       renderCardGrid,
      kanban:         renderKanban,
      chart:          renderChart,
      richTextEditor: renderRichTextEditor,
      // Modal handled at page level (renderPage iterates wf.modals).
      // All 21 component kinds covered.
    };

    function renderComponent(comp, ctx) {
      var renderer = RENDERERS[comp.kind];
      if (!renderer) {
        return wrapCell(comp, h('div', {
          style: {
            padding: 8, fontSize: 11,
            color: 'var(--brand-text-secondary)',
            fontStyle: 'italic',
          },
        }, 'Renderer not yet ported: ' + comp.kind));
      }
      return renderer(comp, ctx);
    }

    // ── Page-level rendering ─────────────────────────────────────────────

    function renderSection(section, sectionIdx, ctx) {
      // Mirrors _emit_section in wireframe_render.py:
      //   non-scrollable → flex:1, grid-template-rows: repeat(N, 1fr)
      //   scrollable     → flex: 0 0 auto, grid-auto-rows: minmax(40px, auto)
      // The flex value gives the grid its height inside the page's column
      // flex layout. Without it, `1fr` rows collapse to content sizing and
      // the layout reads completely wrong for sparse sections.
      // Column count comes from the tree being rendered (24 desktop,
      // 12 tablet, 4 mobile) — same section idiom at every breakpoint,
      // only the grid width differs. Explicit section.gridCols still wins.
      var cols = section.gridCols || (ctx && ctx.treeCols) || 24;
      var rows = section.gridRows || 24;
      var scrollable = !!section.scrollable;
      var components = section.components || [];
      // Detail widgets add section-local hubs; detail-derived entries win
      // on collision so emptyBehavior is 'none' inside the detail pane
      // regardless of any FilterBar selector's setting. Mirrors
      // _emit_section_hubbed in wireframe_render.py.
      var detailHubs = detailHubsForSection(section);
      if (Object.keys(detailHubs).length) {
        ctx = Object.assign({}, ctx, {
          recordHubs: Object.assign({}, ctx.recordHubs || {}, detailHubs),
        });
      }
      var children = components.map(function (c) { return renderComponent(c, ctx); });
      var style;
      if (scrollable) {
        style = {
          flex: '0 0 auto',
          display: 'grid',
          gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
          gridAutoRows: 'minmax(40px, auto)',
          gap: 0,
          padding: 12,
          minHeight: 0,
          containerType: 'inline-size',
        };
      } else {
        style = {
          flex: 1,
          display: 'grid',
          gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
          gridTemplateRows: 'repeat(' + rows + ', 1fr)',
          gap: 0,
          padding: 12,
          minHeight: 0,
          containerType: 'inline-size',
        };
      }
      return h('div', {
        key: section.id || ('section-' + sectionIdx),
        id: 'cj-sec-' + (section.id || ''),
        'data-cj-section-id': section.id,
        style: style,
      }, children);
    }

    // Public entry point. Renders a wireframe doc into a React element
    // tree. `opts.canvasMode` switches to the canvas-friendly variant
    // (selection-on-click instead of navigate/submit, no data fetches,
    // inline-edit-aware text widgets).
    // Page-trigger lifecycle: onLoad / onReady / onUnload / onEmbedNavigate
    // / timer. Mirrors _emit_page_trigger_effect in wireframe_render.py.
    function usePageTriggers(wf, ctx, pageId) {
      var triggers = (wf && wf.pageTriggers) || {};

      function caller() { return { kind: 'page', id: pageId, trigger: null }; }

      // onLoad — fires once on mount.
      var onLoadActs = normalizeActions(triggers.onLoad);
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!onLoadActs.length) return undefined;
        var c = caller(); c.trigger = 'onLoad';
        runActions(onLoadActs, c, ctx, null);
        return undefined;
      }, []);

      // onReady — same as onLoad for v1; reserved for "all initial data
      // loaded" signal once it exists.
      var onReadyActs = normalizeActions(triggers.onReady);
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!onReadyActs.length) return undefined;
        var c = caller(); c.trigger = 'onReady';
        runActions(onReadyActs, c, ctx, null);
        return undefined;
      }, []);

      // onUnload — cleanup hook.
      var onUnloadActs = normalizeActions(triggers.onUnload);
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!onUnloadActs.length) return undefined;
        return function () {
          var c = caller(); c.trigger = 'onUnload';
          runActions(onUnloadActs, c, ctx, null);
        };
      }, []);

      // onEmbedNavigate — listens for a custom event.
      var onEmbedActs = normalizeActions(triggers.onEmbedNavigate);
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!onEmbedActs.length) return undefined;
        function handler(event) {
          var c = caller(); c.trigger = 'onEmbedNavigate';
          runActions(onEmbedActs, c, ctx, event);
        }
        window.addEventListener('cj-embed-navigate', handler);
        return function () { window.removeEventListener('cj-embed-navigate', handler); };
      }, []);

      // timer — fires periodically until unmount.
      var timer = triggers.timer;
      React.useEffect(function () {
        if (ctx.canvasMode) return undefined;
        if (!timer) return undefined;
        var acts = normalizeActions(timer.actions);
        if (!acts.length) return undefined;
        var iv = setInterval(function () {
          var c = caller(); c.trigger = 'timer';
          runActions(acts, c, ctx, null);
        }, parseInt(timer.intervalMs, 10) || 5000);
        return function () { clearInterval(iv); };
      }, []);
    }

    // ── Breakpoint tree pick ─────────────────────────────────────────────
    //
    // Independent trees per breakpoint: wf.layout is the desktop/base tree;
    // wf.breakpoints.mobile / .tablet are complete authored trees or null.
    // Exactly one tree renders at a time. An unauthored breakpoint renders
    // the desktop tree — on narrow screens the iframe shell's safety-net
    // CSS auto-stacks it. While an AUTHORED non-desktop tree is mounted,
    // <body> carries data-cj-authored-bp, which gates that safety net OFF
    // so the authored 4/12-col grid renders exactly as designed. Mirrors
    // render_page + _cjUseViewport in wireframe_render.py — keep in sync.

    var TREE_COLS = { desktop: 24, tablet: 12, mobile: 4 };

    function treeFor(wf, vp) {
      var bps = (wf && wf.breakpoints) || {};
      if (vp !== 'desktop' && bps[vp] && typeof bps[vp] === 'object') {
        // Authored non-desktop tree: rendered on its own column count.
        return { sections: bps[vp].layout || [], authored: true,
                 cols: TREE_COLS[vp] || TREE_COLS.desktop };
      }
      // Fallback: the DESKTOP tree mounts even at a narrow viewport (no
      // authored tree to switch to). It was authored on the 24-col grid, so
      // its section cols MUST stay desktop — the shell safety net (gated on
      // by the absent data-cj-authored-bp attr) collapses it to one column.
      // Keying cols off `vp` here would render the desktop tree on a 4-col
      // grid and overflow its col:9 cells into implicit tracks.
      return { sections: (wf && wf.layout) || [], authored: false,
               cols: TREE_COLS.desktop };
    }

    function pickViewportFromWindow() {
      if (window.__CONJURE_VIEWPORT__) return window.__CONJURE_VIEWPORT__;
      try {
        if (window.matchMedia('(max-width: 767px)').matches) return 'mobile';
        if (window.matchMedia('(max-width: 1023px)').matches) return 'tablet';
      } catch (e) { /* matchMedia unavailable -> desktop */ }
      return 'desktop';
    }

    // Current breakpoint. opts.viewport (canvas/preview) wins for
    // determinism; otherwise matchMedia with a live re-pick when the
    // window crosses a boundary.
    function useViewport(opts) {
      var forced = (opts && opts.viewport) || null;
      var st = React.useState(forced || pickViewportFromWindow);
      React.useEffect(function () {
        if (forced || window.__CONJURE_VIEWPORT__ || !window.matchMedia) return undefined;
        var qs = [window.matchMedia('(max-width: 767px)'),
                  window.matchMedia('(max-width: 1023px)')];
        function onCh() { st[1](pickViewportFromWindow()); }
        qs.forEach(function (q) {
          q.addEventListener ? q.addEventListener('change', onCh) : q.addListener(onCh);
        });
        return function () {
          qs.forEach(function (q) {
            q.removeEventListener ? q.removeEventListener('change', onCh) : q.removeListener(onCh);
          });
        };
      }, [forced]);
      return forced || st[0];
    }
    // Page root component — owns the modal state hook and the page
    // lifecycle hooks. The renderPage entry point hands back this
    // component so the consumer can mount it anywhere in their React
    // tree (canvas tree for the design surface; iframe root for the
    // live runtime).
    function isDetailSection(s) {
      if (!s) return false;
      if (s.key_field) return true;
      return (s.components || []).some(function (c) { return c && c.kind === 'detail'; });
    }
    // Pick the active section index from the URL sub-route — mirrors
    // wireframe_render.py. Empty -> the default section; "<name>/..." -> the
    // section named <name>; an unmatched non-empty segment (the row-click's
    // <table>/<id>) -> the detail-style section.
    function pickActiveSection(sections, subRoute) {
      var seg = (subRoute || '').split('/')[0];
      var i;
      if (seg) {
        for (i = 0; i < sections.length; i++) { if (sections[i] && sections[i].name === seg) return i; }
        for (i = 0; i < sections.length; i++) { if (isDetailSection(sections[i])) return i; }
      }
      for (i = 0; i < sections.length; i++) { if (sections[i] && sections[i].default) return i; }
      return sections.length ? 0 : -1;
    }

    // Every record-emit FilterBar field on the page maps its bound table
    // ('schema.table') to { empty: emptyBehavior }. These are the page's
    // hub entities. Mirrors _collect_record_hubs in wireframe_render.py.
    function collectRecordHubs(wf) {
      var hubs = {};
      function walk(comps) {
        (comps || []).forEach(function (c) {
          if (!c) return;
          if (c.kind === 'filterBar' && c.source && c.source.connectionId && c.source.table) {
            var parts = qualifiedSplit(c.source);
            var qualified = parts[1] + '.' + parts[2];
            (c.fields || []).forEach(function (f) {
              if (f && typeof f === 'object' && f.emit === 'record' && f.type === 'dropdown') {
                if (!hubs[qualified]) hubs[qualified] = { empty: f.emptyBehavior || 'all' };
              }
            });
          }
          (c.tabs || []).forEach(function (tab) { walk((tab || {}).components); });
          if (c.headerStrip) walk(c.headerStrip.components);
          if (c.rowTemplate) walk(c.rowTemplate.components);
          if (c.layout && c.layout.components) walk(c.layout.components);
        });
      }
      eachTreeSections(wf, function (sec) { walk((sec || {}).components); });
      (wf.modals || []).forEach(function (m) { walk((m || {}).components); });
      return hubs;
    }

    // Hub entries derived from the Detail widgets inside ONE section. A
    // data widget sitting next to a Detail bound to parent table P is a
    // related-records view when the catalog has a to_one join to P — it
    // must narrow to the Detail's current record, never show the whole
    // table. Registering P as a hub reuses the record-emit scoping path
    // wholesale (same selection store the Detail itself reads, same join
    // matching, same row filter). Scoped to the section so widgets
    // elsewhere on the page keep FilterBar-hub behavior only. empty is
    // 'none': with no parent record on screen there is nothing meaningful
    // to list. Mirrors _detail_hubs_for_section in wireframe_render.py.
    function detailHubsForSection(section) {
      var hubs = {};
      function walk(comps) {
        (comps || []).forEach(function (c) {
          if (!c) return;
          if (c.kind === 'detail' && c.source && c.source.connectionId && c.source.table) {
            var parts = qualifiedSplit(c.source);
            var qualified = parts[1] + '.' + parts[2];
            if (!hubs[qualified]) hubs[qualified] = { empty: 'none', src: 'detail' };
          }
          (c.tabs || []).forEach(function (tab) { walk((tab || {}).components); });
          if (c.headerStrip) walk(c.headerStrip.components);
          if (c.rowTemplate) walk(c.rowTemplate.components);
          if (c.layout && c.layout.components) walk(c.layout.components);
        });
      }
      walk((section || {}).components);
      return hubs;
    }

    // Every table bound by any component on the page, keyed by BARE table
    // name (the segment row-click routes use: '<table>/<id>'). The parent
    // SPA injects this as __CONJURE_URL_TABLES__ so the iframe shell can
    // rehydrate a route id back into a Conjure.selection on cold loads —
    // deep links / refresh / back-forward. First binding wins on a rare
    // bare-name collision across schemas.
    function collectSourceTables(wf) {
      var tables = {};
      function add(src) {
        if (!src || !src.connectionId || !src.table) return;
        var parts = qualifiedSplit(src);
        if (!parts[0] || !parts[1] || !parts[2]) return;
        if (!tables[parts[2]]) {
          tables[parts[2]] = {
            conn: parts[0], schema: parts[1], table: parts[2],
            qualified: parts[1] + '.' + parts[2],
          };
        }
      }
      function walk(comps) {
        (comps || []).forEach(function (c) {
          if (!c) return;
          add(c.source);
          add(c.columnsSource);
          (c.tabs || []).forEach(function (tab) { walk((tab || {}).components); });
          if (c.headerStrip) walk(c.headerStrip.components);
          if (c.rowTemplate) walk(c.rowTemplate.components);
          if (c.layout && c.layout.components) walk(c.layout.components);
        });
      }
      eachTreeSections(wf, function (sec) { walk((sec || {}).components); });
      (wf.modals || []).forEach(function (m) { walk((m || {}).components); });
      return tables;
    }

    function PageRoot(props) {
      var wf = props.wf || {};
      var opts = props.opts || {};
      // Compile + register every aiPanel's function body before the first
      // render so renderAiPanel can call window.AiPanel_<id> synchronously.
      // useMemo with [wf] keeps it idempotent across re-renders and re-runs
      // when the wireframe doc changes (canvas edits, regen). Mirrors the
      // Python preamble splicing done in router.py / wireframe_render.py.
      // Canvas reads use a stripped wireframe (comp.code removed, _hasCode
      // boolean only), so compile is a no-op there and the explicit
      // aiPanelIds opt feeds the renderer instead.
      var registeredIds = React.useMemo(function () {
        var fromCode = compileAndRegisterAiPanels(wf);
        var explicit = opts.aiPanelIds;
        if (explicit && explicit.forEach) {
          explicit.forEach(function (id) { fromCode.add(id); });
        }
        return fromCode;
      }, [wf]);
      // Breakpoint tree pick — opts.viewport (canvas/preview) wins over
      // matchMedia. treeFor falls back to the desktop tree when the
      // breakpoint isn't authored.
      var vp = useViewport(opts);
      var tree = treeFor(wf, vp);
      var allSecs = tree.sections;
      var bpAuthored = tree.authored;
      // Gate the shell safety-net CSS off while an authored non-desktop
      // tree is mounted — its 4/12-col grid must render exactly as
      // designed. Fallback (unauthored) trees never set the attribute, so
      // they keep the auto-stack behavior. Skipped in canvasMode: the
      // design surface lives in the parent SPA document.
      React.useEffect(function () {
        if (opts.canvasMode) return undefined;
        if (bpAuthored) { document.body.setAttribute('data-cj-authored-bp', ''); }
        else { document.body.removeAttribute('data-cj-authored-bp'); }
        return function () { document.body.removeAttribute('data-cj-authored-bp'); };
      }, [bpAuthored, opts.canvasMode]);
      var ctx = {
        canvasMode: !!opts.canvasMode,
        schemaCatalog: opts.schemaCatalog || null,
        // Hub entities selected by record-emit filter fields — the
        // scope resolver (scopeDefsFor) joins widget tables to these.
        // Per-tree: only the mounted tree's FilterBars are live selectors.
        recordHubs: collectRecordHubs({ layout: allSecs, modals: wf.modals }),
        aiPanelIds: registeredIds,
        // Section grid width for the tree ACTUALLY mounted (desktop cols
        // when falling back, even at a narrow viewport — see treeFor).
        treeCols: tree.cols || TREE_COLS.desktop,
        // Compiled custom-action registry (id → AsyncFunction). Empty in
        // canvasMode — actions are never fired during authoring anyway,
        // and skipping compilation avoids surfacing author syntax errors
        // while they're still typing.
        actions: opts.canvasMode ? {} : buildActionRegistry(wf),
        // Cell-context map propagated into row-template + detail-inner
        // renderers (ported later). Empty at page level.
        parentSource: null,
      };
      var pageId = opts.pageId || (wf && wf.id) || '__page__';
      usePageTriggers(wf, ctx, pageId);
      var modalState = useModalState(wf, ctx);
      // Live/preview renders ONE section at a time (within-page routing, keyed
      // off opts.subRoute); canvas authoring keeps all sections visible so the
      // designer can see and edit them. Mirrors wireframe_render.py's App.
      var sections;
      if (ctx.canvasMode) {
        sections = allSecs.map(function (s, i) { return renderSection(s, i, ctx); });
      } else {
        var __activeIdx = pickActiveSection(allSecs, opts.subRoute);
        sections = __activeIdx >= 0 ? [renderSection(allSecs[__activeIdx], __activeIdx, ctx)] : [];
      }
      var modals = (wf.modals || []).map(function (m) {
        return renderModal(m, modalState, ctx);
      });
      // Outer page container — flex column with explicit height so the
      // flex:1 sections inside get a defined height to divide via
      // grid-template-rows: repeat(N, 1fr). Mirrors _emit_App in
      // wireframe_render.py: live (non-canvas) uses 100vh because the
      // iframe body has no defined height; canvas mode uses 100% so the
      // designer's content area governs sizing.
      var anyScrollable = allSecs.some(function (s) {
        return s && s.scrollable;
      });
      var heightVal = ctx.canvasMode ? '100%' : '100vh';
      // Sections are wrapped in a fragment keyed by the viewport so
      // crossing a breakpoint REMOUNTS the tree (components re-fetch; hub
      // selection lives in the Conjure selection store and survives).
      var children = [h(React.Fragment, { key: vp }, sections)].concat(modals);
      return h('div', {
        className: 'cj-page',
        style: {
          height: anyScrollable ? undefined : heightVal,
          minHeight: anyScrollable ? heightVal : undefined,
          display: 'flex', flexDirection: 'column', margin: 0,
          background: 'var(--cj-page-bg, var(--brand-bg))',
        },
      }, children);
    }

    function renderPage(wf, opts) {
      // Wrap so the consumer mounts a real React component (with hooks)
      // instead of a static tree. Same API shape as before from the
      // caller's perspective: pass the result to ReactDOM.createRoot().render().
      return h(PageRoot, { wf: wf, opts: opts || {} });
    }

    // ── Public API ───────────────────────────────────────────────────────

    window.Conjure = window.Conjure || {};
    window.Conjure.render = {
      // Entry point used by the canvas (canvasMode=true) and the iframe
      // shell (canvasMode=false). Same code path.
      renderPage: renderPage,
      // Per-component rendering, useful when the canvas wants to wrap a
      // single cell in editing chrome.
      renderComponent: renderComponent,
      // Hub tables (record-emit filter targets) for a wireframe doc. The
      // parent SPA calls this to inject __CONJURE_URL_HUBS__ into the
      // iframe shell for selection deep-links — computed parent-side so
      // neither render path needs a registration hook.
      collectRecordHubs: collectRecordHubs,
      // Bare-table-name → source map, injected as __CONJURE_URL_TABLES__
      // for route-id → selection rehydration in the shell.
      collectSourceTables: collectSourceTables,
      // Internals exposed for the parity test harness and future
      // canvas chrome positioning.
      _helpers: {
        gridStyle: gridStyle,
        qualifiedSplit: qualifiedSplit,
        brandDefaultBg: brandDefaultBg,
        bgExpr: bgExpr,
        wrapCell: wrapCell,
        emitIconSvg: emitIconSvg,
        normalizeActions: normalizeActions,
        triggersForEvent: triggersForEvent,
        buildActionRegistry: buildActionRegistry,
        invokeAction: invokeAction,
        runActions: runActions,
        makeActionCtx: makeActionCtx,
      },
      _renderers: RENDERERS,
      _iconPaths: ICON_PATHS,
      // Bumped when the renderer's public API contract changes; the
      // parity-test harness asserts this matches the Python emitter's
      // expected version so we don't silently mismatch protocols.
      _version: 1,
    };
  }

  if (typeof React !== 'undefined' && React.createElement) {
    init();
  } else {
    // Vendor React script may load after this file due to `defer` ordering
    // quirks; wait for DOMContentLoaded then verify.
    document.addEventListener('DOMContentLoaded', function () {
      if (typeof React === 'undefined' || !React.createElement) {
        console.error('Conjure.render: React not loaded; renderer disabled.');
        return;
      }
      init();
    });
  }
})();
