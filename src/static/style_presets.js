// Conjure style presets — platform catalog + compiler.
//
// A style preset is a page-level "theme": pure data (slots of CSS
// declarations) compiled deterministically to one stylesheet that is
// injected alongside the brand CSS vars. Presets skin, they never
// restructure — the slot → selector map below is CLOSED.
//
// Design contract (see also wireframe_render.js / wireframe_render.py):
//
//   * Presets reference brand TOKENS ($primary, $surface, $contrast, …),
//     never tenant colors, so the same preset re-skins under any
//     tenant's branding. An "immersive" preset may pin its own palette
//     (steampunk brass is brass on every tenant).
//   * The renderers emit their DEFAULT values through var(--cj-*, <old
//     default>) indirections and stable cj-* class names. With no
//     preset stylesheet present every var falls back to today's exact
//     look — a page without a preset renders pixel-identical to before
//     this system existed.
//   * Author-explicit component values (comp.background, comp.textColor,
//     …) are emitted as plain inline styles with no var indirection, so
//     they always beat the preset. Preset styles replace defaults only.
//   * Custom properties inherit and re-resolve, which is what lets a
//     preset recolor text inside a header/row/card scope (or on :hover)
//     even though the text element's color is an inline var() reference.
//
// Storage: a page stores only a preset NAME (wireframe_doc.stylePreset);
// the tenant default lives in branding.default_style_preset. The catalog
// itself ships with the platform — that is what keeps pages portable
// across tenants.
//
// Loaded by: the designer SPA (canvas preview + settings drawer picker),
// the built-page shell (public.html), and the admin Style > Presets tab.

(function () {
  'use strict';

  // ── shared texture data-URIs (self-contained, no asset pipeline) ────
  var WOOD = "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='400' height='400'><filter id='w'><feTurbulence type='fractalNoise' baseFrequency='0.011 0.09' numOctaves='4' seed='7'/><feColorMatrix values='0 0 0 0 0.16  0 0 0 0 0.09  0 0 0 0 0.04  0 0 0 0.55 0'/></filter><rect width='400' height='400' filter='url(%23w)'/></svg>\")";
  // Paper grain for Ink & Wash — warm fibrous noise at low alpha.
  var PAPER = "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='300'><filter id='p'><feTurbulence type='fractalNoise' baseFrequency='0.55' numOctaves='3' seed='4'/><feColorMatrix values='0 0 0 0 0.45  0 0 0 0 0.40  0 0 0 0 0.30  0 0 0 0.06 0'/></filter><rect width='300' height='300' filter='url(%23p)'/></svg>\")";
  // The classic hand-drawn CSS trick: wildly uneven corner radii read as
  // sketched-with-a-pen. Two variants so adjacent elements don't look
  // stamped from one die.
  var SKETCH_A = '255px 15px 225px 15px / 15px 225px 15px 255px';
  var SKETCH_B = '15px 225px 15px 255px / 255px 15px 225px 15px';
  // Frost grain: neutral cool-gray noise (not white — white vanishes on
  // light tenants) at an alpha that reads as texture, not dirt.
  var FROST = "url(\"data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='220' height='220'><filter id='f'><feTurbulence type='fractalNoise' baseFrequency='0.65' numOctaves='3' seed='11'/><feColorMatrix values='0 0 0 0 0.55  0 0 0 0 0.58  0 0 0 0 0.63  0 0 0 0.09 0'/></filter><rect width='220' height='220' filter='url(%23f)'/></svg>\")";

  // Real glass edges catch LIGHT — white on every tenant, never a brand
  // color — and they catch it DIRECTIONALLY: one implied light source at
  // top-left. Three cooperating pieces:
  //   1. an interior bloom gradient (light entering the pane at top-left,
  //      faint answering glint at bottom-right) layered over frost grain;
  //   2. asymmetric inset rim highlights — blazing top, medium left,
  //      subtle bottom-right, with a faint white hairline everywhere else;
  //   3. depth = drop shadow + a wide soft brand-colored ambient glow
  //      (the only place tenant color appears on the pane itself).
  var GLASS_PANEL = {
    background:
      FROST + ', ' +
      'linear-gradient(135deg, color-mix(in srgb, white 22%, transparent), transparent 38%, transparent 72%, color-mix(in srgb, white 9%, transparent)), ' +
      '$glass-tint',
    backdropFilter: 'blur(30px) saturate(1.7) brightness(1.05)',
    border: '1px solid color-mix(in srgb, white 22%, transparent)',
    borderRadius: '12px',
    boxShadow:
      '0 16px 40px $shadow, ' +
      '0 0 44px color-mix(in srgb, $primary 13%, transparent), ' +
      'inset 0 1.5px 0 color-mix(in srgb, white 70%, transparent), ' +
      'inset 1.5px 0 0 color-mix(in srgb, white 30%, transparent), ' +
      'inset -1px -1px 0 color-mix(in srgb, white 22%, transparent)',
  };

  // ── slot → selector map (CLOSED vocabulary) ─────────────────────────
  //
  // `vars` lists props that are ALSO emitted as --cj-* custom properties
  // because the renderers reference them from inline styles (inline
  // beats stylesheet, so those props only reach the element through the
  // var). The compiler always emits both the direct declaration and the
  // custom property — whichever route the element supports wins.
  //
  // Emission follows THIS key order (not the preset's), so cascade ties
  // resolve predictably: odd/even < hover < selected.
  var SLOTS = {
    page:         { sel: '.cj-page',
                    vars: { background: '--cj-page-bg', color: '--cj-text-color' } },
    widget:       { sel: '.cj-kind-table, .cj-kind-cardGrid, .cj-kind-kanban, .cj-kind-detail, .cj-kind-chart, .cj-kind-filterBar',
                    vars: { background: '--cj-widget-bg', borderRadius: '--cj-widget-radius' } },
    widgetTitle:  { sel: '.cj-widget-title', vars: {} },
    kpi:          { sel: '.cj-kind-kpi',
                    vars: { background: '--cj-widget-bg', borderRadius: '--cj-widget-radius' } },
    kpiValue:     { sel: '.cj-kpi-value', vars: { color: '--cj-kpi-value-color' } },
    kpiLabel:     { sel: '.cj-kpi-label', vars: { color: '--cj-kpi-label-color' } },
    tableHeader:  { sel: '.cj-thead',
                    vars: { background: '--cj-thead-bg', borderBottom: '--cj-thead-border',
                            color: '--cj-text-color' } },
    row:          { sel: '.cj-row',
                    vars: { borderBottom: '--cj-row-border', color: '--cj-text-color' } },
    rowOdd:       { sel: '.cj-row:nth-child(odd)', vars: { color: '--cj-text-color' } },
    rowEven:      { sel: '.cj-row:nth-child(even)', vars: { color: '--cj-text-color' } },
    rowHover:     { sel: '.cj-row:hover', vars: { color: '--cj-text-color' } },
    rowSelected:  { sel: '.cj-row.cj-selected, .cj-row.cj-selected:hover',
                    vars: { color: '--cj-text-color' } },
    tabStrip:     { sel: '.cj-tabstrip', vars: { borderBottom: '--cj-tabstrip-border' } },
    tab:          { sel: '.cj-tab',
                    vars: { background: '--cj-tab-bg', color: '--cj-tab-text',
                            border: '--cj-tab-border' } },
    tabSelected:  { sel: '.cj-tab.cj-selected',
                    vars: { background: '--cj-tab-sel-bg', color: '--cj-tab-sel-text',
                            border: '--cj-tab-border', marginBottom: '--cj-tab-overlap' } },
    tabContent:   { sel: '.cj-tab-content',
                    vars: { background: '--cj-tab-content-bg', border: '--cj-tab-content-border',
                            borderRadius: '--cj-tab-content-radius' } },
    card:         { sel: '.cj-card',
                    vars: { background: '--cj-card-bg', border: '--cj-card-border',
                            borderRadius: '--cj-card-radius', color: '--cj-text-color' } },
    cardSub:      { sel: '.cj-card-sub', vars: { color: '--cj-card-sub-color' } },
    cardHover:    { sel: '.cj-card:hover',
                    vars: { background: '--cj-card-bg', border: '--cj-card-border',
                            color: '--cj-text-color' } },
    cardSelected: { sel: '.cj-card.cj-selected, .cj-card.cj-selected:hover',
                    vars: { background: '--cj-card-bg', border: '--cj-card-border',
                            color: '--cj-text-color' } },
    input:        { sel: '.cj-input',
                    vars: { background: '--cj-input-bg', color: '--cj-input-text',
                            border: '--cj-input-border', borderRadius: '--cj-input-radius' } },
    inputFocus:   { sel: '.cj-input:focus',
                    vars: { background: '--cj-input-bg', color: '--cj-input-text',
                            border: '--cj-input-border' } },
    button:       { sel: '.cj-btn',
                    vars: { background: '--cj-btn-bg', color: '--cj-btn-text',
                            border: '--cj-btn-border', borderRadius: '--cj-btn-radius' } },
    buttonHover:  { sel: '.cj-btn:hover',
                    vars: { background: '--cj-btn-bg', color: '--cj-btn-text',
                            border: '--cj-btn-border' } },
    modal:        { sel: '.cj-modal',
                    vars: { background: '--cj-modal-bg', borderRadius: '--cj-modal-radius' } },
    // Pane nested on a panel (Detail layout child). The renderers give
    // these a transparent inline fill so they blend with the panel;
    // preset widget chrome (border, shadow) applies as usual. A preset
    // whose chrome IS a fill effect (glass frost) neutralizes it here.
    // Double-class selector (0,2,0) so these declarations beat the
    // .cj-kind-* widget rules (0,1,0) regardless of emission order.
    panelChild:   { sel: '.cj-cmp.cj-panel-child',
                    vars: { background: '--cj-panel-child-bg' } },
  };

  // ── the catalog ──────────────────────────────────────────────────────
  //
  // cls: 'adaptive'  — fully derived from brand tokens.
  //      'immersive' — pins its own palette; brand shows through only
  //                    where the preset chooses.
  // rootVars: page-scope custom properties (fonts, etc.) consumed by the
  //           renderers' inline var() indirections.
  var PRESETS = [
    {
      name: 'classic', title: 'Classic', cls: 'adaptive',
      description: "Conjure's original look, codified: flat surfaces, hairline row borders.",
      slots: {
        page:        { background: '$bg' },
        widget:      { background: '$surface', borderRadius: '$radius' },
        kpi:         { background: '$surface', borderRadius: '$radius' },
        kpiLabel:    { color: '$text-secondary' },
        tableHeader: { borderBottom: '1px solid $border' },
        row:         { borderBottom: '1px solid $border' },
        rowHover:    { background: 'color-mix(in srgb, $contrast 4%, transparent)' },
        rowSelected: { background: 'color-mix(in srgb, $primary 14%, transparent)' },
        card:        { background: '$surface', border: '1px solid $border', borderRadius: '$radius' },
        cardHover:   { background: 'color-mix(in srgb, $contrast 8%, $surface)' },
        cardSelected:{ background: 'color-mix(in srgb, $primary 14%, $surface)' },
        button:      { background: '$primary', color: '$text-on-primary', borderRadius: '$radius' },
        buttonHover: { filter: 'brightness(1.1)' },
        // Classic widgets are background-only — with the blended-fill
        // default a nested pane would vanish into the Detail panel.
        // Same recipe as classic cards: hairline border + a faint tonal
        // step so it still reads as a panel.
        panelChild: {
          background: 'color-mix(in srgb, $contrast 4%, transparent)',
          border: '1px solid $border',
        },
      },
    },

    {
      name: 'professional', title: 'Professional', cls: 'adaptive',
      description: 'High-contrast readable: crisp borders, subtle zebra, accent-underlined headers.',
      slots: {
        page:        { background: '$bg' },
        widget: {
          background: '$surface', borderRadius: '$radius',
          border: '1px solid $border', boxShadow: '0 1px 3px $shadow',
        },
        kpi: {
          background: '$surface', borderRadius: '$radius',
          border: '1px solid $border', boxShadow: '0 1px 3px $shadow',
          borderLeft: '3px solid $primary',
        },
        kpiLabel:    { color: '$text-secondary', textTransform: 'uppercase', letterSpacing: '.06em', fontWeight: '600' },
        tableHeader: {
          // Mixed over $surface (not transparent): the header is sticky,
          // so its fill must occlude the rows scrolling beneath it.
          background: 'color-mix(in srgb, $contrast 5%, $surface)',
          borderBottom: '2px solid $primary',
          textTransform: 'uppercase', letterSpacing: '.07em',
        },
        rowEven:     { background: 'color-mix(in srgb, $contrast 3%, transparent)' },
        row:         { borderBottom: '1px solid $border' },
        rowHover:    { background: 'color-mix(in srgb, $primary 10%, transparent)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 16%, transparent)',
          boxShadow: 'inset 3px 0 0 $primary',
        },
        card:        { background: '$surface', border: '1px solid $border', borderRadius: '$radius', boxShadow: '0 1px 3px $shadow' },
        cardHover:   { boxShadow: '0 4px 12px $shadow', background: 'color-mix(in srgb, $primary 6%, $surface)' },
        cardSelected:{ border: '1px solid $primary', boxShadow: 'inset 3px 0 0 $primary, 0 1px 3px $shadow' },
        input:       { background: '$bg', border: '1px solid $border', borderRadius: '$radius', color: '$text' },
        inputFocus:  { border: '1px solid $primary', boxShadow: '0 0 0 3px color-mix(in srgb, $primary 20%, transparent)', outline: 'none' },
        // Folder-tab contract: no strip border — the pane's top border IS
        // the line; the active tab overlaps it (z-index above the pane)
        // with the pane's own background so it blends seamlessly.
        tabStrip:    { borderBottom: 'none' },
        tab:         { color: '$text-secondary', border: '1px solid $border' },
        tabSelected: { color: '$text', background: '$surface', position: 'relative', zIndex: '1' },
        tabContent:  { background: '$surface', border: '1px solid $border', borderRadius: '0 6px 6px 6px', boxShadow: '0 1px 3px $shadow' },
        button:      { background: '$primary', color: '$text-on-primary', borderRadius: '$radius', boxShadow: '0 1px 2px $shadow' },
        buttonHover: { filter: 'brightness(1.12)', boxShadow: '0 3px 8px $shadow' },
      },
    },

    // Swiss / International Typographic Style: rules, not boxes. Ornament
    // ~zero, uppercase micro-type, hard top rules dividing fields, square
    // everything. Color appears only where it MEANS something (selection,
    // primary action) — which is why any tenant palette survives it. Type
    // is mood-locked to the grotesque stack (Swiss without Helvetica isn't
    // Swiss); brand colors still flow.
    {
      name: 'swiss', title: 'Swiss', cls: 'adaptive',
      description: 'International Typographic Style: hard rules, uppercase micro-type, zero ornament. Color only where it means something.',
      rootVars: {
        '--cj-font-heading': "'Helvetica Neue', Helvetica, Arial, system-ui, sans-serif",
        '--cj-font-body': "'Helvetica Neue', Helvetica, Arial, system-ui, sans-serif",
      },
      slots: {
        page:        { background: '$bg' },
        widget: {
          background: '$surface', borderRadius: '0',
          borderTop: '2px solid $contrast', boxShadow: 'none',
        },
        widgetTitle: { textTransform: 'uppercase', letterSpacing: '.1em', fontSize: '12px', color: '$text' },
        kpi: {
          background: '$surface', borderRadius: '0',
          borderTop: '2px solid $contrast', boxShadow: 'none',
        },
        kpiLabel:    { textTransform: 'uppercase', letterSpacing: '.12em', color: '$text-secondary' },
        kpiValue:    { letterSpacing: '-0.02em' },
        tableHeader: {
          background: '$surface', borderBottom: '2px solid $contrast',
          textTransform: 'uppercase', letterSpacing: '.08em', color: '$text',
        },
        row:         { borderBottom: '1px solid color-mix(in srgb, $contrast 18%, transparent)' },
        rowHover:    { background: 'color-mix(in srgb, $contrast 4%, transparent)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 10%, transparent)',
          boxShadow: 'inset 2px 0 0 $primary',
        },
        card:        { background: '$surface', borderTop: '2px solid $contrast', borderRadius: '0' },
        cardSub:     { color: '$text-secondary' },
        cardHover:   { background: 'color-mix(in srgb, $contrast 4%, $surface)' },
        cardSelected:{ borderTop: '2px solid $primary', background: 'color-mix(in srgb, $primary 8%, $surface)' },
        input:       { background: '$surface', border: '1px solid $contrast', borderRadius: '0', color: '$text' },
        inputFocus:  { border: '1px solid $primary', outline: 'none' },
        tabStrip:    { borderBottom: 'none' },
        tab:         { background: 'transparent', color: '$text-secondary', border: 'none', textTransform: 'uppercase', letterSpacing: '.08em' },
        tabSelected: { background: '$surface', color: '$text', position: 'relative', zIndex: '1' },
        tabContent:  { background: '$surface', borderTop: '2px solid $contrast', borderRadius: '0' },
        button: {
          background: '$primary', color: '$text-on-primary', borderRadius: '0',
          textTransform: 'uppercase', letterSpacing: '.1em', boxShadow: 'none',
        },
        buttonHover: { filter: 'brightness(1.08)' },
        modal:       { background: '$surface', borderRadius: '0', borderTop: '3px solid $contrast' },
      },
    },

    {
      name: 'midnight', title: 'Midnight', cls: 'adaptive',
      description: 'Dark dashboard aesthetic: hairline borders, glow accents, tabular numerals. Accents follow your brand; the mood stays dark.',
      palette: {
        'mid-surface': '#111118', 'mid-surface-2': '#0e0e14',
        'mid-border': 'rgba(255,255,255,.08)',
        'mid-text': '#ededf0', 'mid-text-dim': '#8a8f98',
      },
      slots: {
        page: {
          background:
            'radial-gradient(900px 600px at 80% -10%, color-mix(in srgb, $primary 16%, transparent), transparent 60%), ' +
            'linear-gradient(180deg, #0d0d13, #08080c)',
          color: '$mid-text',
        },
        widget: {
          background: 'linear-gradient(180deg, $mid-surface, $mid-surface-2)',
          border: '1px solid $mid-border', borderRadius: '10px',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,.04), 0 4px 24px rgba(0,0,0,.4)',
        },
        widgetTitle: { color: '$mid-text', letterSpacing: '-0.01em' },
        kpi: {
          background: 'linear-gradient(180deg, $mid-surface, $mid-surface-2)',
          border: '1px solid $mid-border', borderRadius: '10px',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,.04), 0 4px 24px rgba(0,0,0,.4)',
        },
        kpiLabel:    { color: '$mid-text-dim', textTransform: 'uppercase', letterSpacing: '.06em', fontWeight: '500' },
        kpiValue:    { color: '#f4f4f6', fontVariantNumeric: 'tabular-nums', letterSpacing: '-0.01em' },
        tableHeader: { background: '$mid-surface', borderBottom: '1px solid $mid-border', color: '$mid-text-dim' },
        row:         { borderBottom: '1px solid rgba(255,255,255,.05)', color: '$mid-text' },
        rowHover:    { background: 'rgba(255,255,255,.035)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 15%, transparent)',
          boxShadow: 'inset 2px 0 0 $primary',
        },
        card:        { background: '$mid-surface', border: '1px solid $mid-border', borderRadius: '10px', color: '$mid-text' },
        cardSub:     { color: '$mid-text-dim' },
        cardHover: {
          boxShadow: '0 0 0 1px color-mix(in srgb, $primary 45%, transparent), 0 4px 20px color-mix(in srgb, $primary 14%, transparent)',
        },
        cardSelected: {
          background: 'color-mix(in srgb, $primary 12%, $mid-surface)',
          boxShadow: '0 0 0 1px $primary',
        },
        input: {
          background: '#0b0b10', border: '1px solid $mid-border',
          borderRadius: '8px', color: '$mid-text',
        },
        inputFocus: {
          border: '1px solid color-mix(in srgb, $primary 70%, transparent)',
          boxShadow: '0 0 0 3px color-mix(in srgb, $primary 20%, transparent)',
          outline: 'none',
        },
        tabStrip:    { borderBottom: 'none' },
        tab:         { background: 'transparent', color: '$mid-text-dim', border: '1px solid $mid-border' },
        tabSelected: { background: '$mid-surface', color: '$mid-text', position: 'relative', zIndex: '1' },
        tabContent: {
          background: 'linear-gradient(180deg, $mid-surface, $mid-surface-2)',
          border: '1px solid $mid-border', borderRadius: '0 10px 10px 10px',
        },
        button: {
          background: 'color-mix(in srgb, $primary 88%, black)',
          color: '$text-on-primary', borderRadius: '8px',
          border: '1px solid color-mix(in srgb, $primary 55%, black)',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,.16)',
        },
        buttonHover: { filter: 'brightness(1.18)' },
        modal: {
          background: 'linear-gradient(180deg, $mid-surface, $mid-surface-2)',
          border: '1px solid $mid-border', borderRadius: '12px',
        },
      },
    },

    // Dark Luxe: Midnight's richer sibling. Where Midnight is restrained
    // (hairlines, tabular numerals), Luxe is glow-forward: deep elevation
    // scale on near-black, ONE luminous accent — the tenant primary —
    // used as light, not paint. Mood-locked dark; accents adapt.
    {
      name: 'luxe', title: 'Dark Luxe', cls: 'adaptive',
      description: 'Deep near-black elevation with one glowing accent — your brand color as light. Dashboard-grade drama.',
      palette: {
        'lux-bg': '#08080a', 'lux-s1': '#101013', 'lux-s2': '#17171c',
        'lux-border': 'rgba(255,255,255,.06)',
        'lux-text': '#f2f2f4', 'lux-dim': '#9a9aa3',
      },
      slots: {
        page: {
          background: 'radial-gradient(1200px 800px at 50% -20%, color-mix(in srgb, $primary 14%, transparent), transparent 60%), $lux-bg',
          color: '$lux-text',
        },
        widget: {
          background: 'linear-gradient(180deg, $lux-s2, $lux-s1)',
          border: '1px solid $lux-border', borderRadius: '14px',
          boxShadow: '0 20px 50px rgba(0,0,0,.6), inset 0 1px 0 rgba(255,255,255,.05)',
        },
        widgetTitle: { color: '$lux-text', letterSpacing: '.02em' },
        kpi: {
          background: 'linear-gradient(180deg, $lux-s2, $lux-s1)',
          border: '1px solid $lux-border', borderRadius: '14px',
          boxShadow: '0 20px 50px rgba(0,0,0,.6), inset 0 1px 0 rgba(255,255,255,.05)',
        },
        kpiLabel: { color: '$lux-dim', textTransform: 'uppercase', letterSpacing: '.14em' },
        kpiValue: {
          color: 'color-mix(in srgb, $primary 65%, white)',
          textShadow: '0 0 24px color-mix(in srgb, $primary 55%, transparent)',
          letterSpacing: '-0.01em',
        },
        tableHeader: {
          background: '$lux-s2', color: '$lux-dim',
          textTransform: 'uppercase', letterSpacing: '.08em',
          borderBottom: '1px solid color-mix(in srgb, $primary 35%, transparent)',
        },
        row:         { borderBottom: '1px solid $lux-border', color: '$lux-text' },
        rowHover:    { background: 'color-mix(in srgb, $primary 8%, transparent)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 18%, transparent)',
          boxShadow: 'inset 2px 0 0 $primary, 0 0 18px color-mix(in srgb, $primary 25%, transparent)',
        },
        card:        { background: '$lux-s2', border: '1px solid $lux-border', borderRadius: '14px', color: '$lux-text' },
        cardSub:     { color: '$lux-dim' },
        cardHover: {
          boxShadow: '0 0 0 1px color-mix(in srgb, $primary 55%, transparent), 0 8px 30px color-mix(in srgb, $primary 18%, transparent)',
          transform: 'translateY(-2px)',
        },
        cardSelected: {
          background: 'color-mix(in srgb, $primary 14%, $lux-s2)',
          boxShadow: '0 0 0 1px $primary, 0 0 24px color-mix(in srgb, $primary 30%, transparent)',
        },
        input:       { background: '$lux-bg', border: '1px solid $lux-border', borderRadius: '10px', color: '$lux-text' },
        inputFocus: {
          border: '1px solid color-mix(in srgb, $primary 75%, transparent)',
          boxShadow: '0 0 0 3px color-mix(in srgb, $primary 22%, transparent), 0 0 16px color-mix(in srgb, $primary 25%, transparent)',
          outline: 'none',
        },
        tabStrip:    { borderBottom: 'none' },
        tab:         { background: 'transparent', color: '$lux-dim', border: '1px solid $lux-border' },
        tabSelected: { background: '$lux-s2', color: '$lux-text', position: 'relative', zIndex: '1' },
        tabContent: {
          background: 'linear-gradient(180deg, $lux-s2, $lux-s1)',
          border: '1px solid $lux-border', borderRadius: '0 14px 14px 14px',
        },
        button: {
          background: 'linear-gradient(135deg, color-mix(in srgb, $primary 90%, white), $primary)',
          color: '$text-on-primary', borderRadius: '10px',
          boxShadow: '0 6px 24px color-mix(in srgb, $primary 40%, transparent), inset 0 1px 0 rgba(255,255,255,.25)',
        },
        buttonHover: { filter: 'brightness(1.12)', boxShadow: '0 8px 32px color-mix(in srgb, $primary 55%, transparent), inset 0 1px 0 rgba(255,255,255,.3)' },
        modal: {
          background: 'linear-gradient(180deg, $lux-s2, $lux-s1)',
          border: '1px solid $lux-border', borderRadius: '16px',
          boxShadow: '0 30px 80px rgba(0,0,0,.8), 0 0 40px color-mix(in srgb, $primary 18%, transparent)',
        },
      },
    },

    {
      name: 'glass', title: 'Glass', cls: 'adaptive',
      description: 'Frosted translucent panels over an aurora backdrop, with luminescent edges.',
      slots: {
        page: {
          background:
            'radial-gradient(1100px 700px at 12% 8%, color-mix(in srgb, $primary 18%, transparent), transparent 60%), ' +
            'radial-gradient(900px 650px at 88% 92%, color-mix(in srgb, $secondary 15%, transparent), transparent 58%), ' +
            'radial-gradient(700px 500px at 70% 25%, color-mix(in srgb, $secondary 7%, transparent), transparent 55%), ' +
            'radial-gradient(560px 420px at 35% 72%, color-mix(in srgb, $primary 8%, transparent), transparent 60%), $bg',
        },
        widget: GLASS_PANEL,
        kpi:    GLASS_PANEL,
        kpiLabel:    { color: '$text-secondary' },
        kpiValue: {
          background: 'linear-gradient(120deg, $text, color-mix(in srgb, $primary 55%, $text))',
          backgroundClip: 'text', webkitBackgroundClip: 'text', color: 'transparent',
        },
        // Sticky-header glass: tinted (not fully transparent) + its own
        // backdrop blur, so rows scrolling beneath frost out instead of
        // ghosting through.
        tableHeader: {
          background: 'color-mix(in srgb, $contrast 7%, $glass-tint)',
          backdropFilter: 'blur(16px) saturate(1.5)',
          letterSpacing: '.04em',
        },
        row:         { borderBottom: '1px solid color-mix(in srgb, $contrast 8%, transparent)' },
        rowHover:    { background: 'color-mix(in srgb, $contrast 9%, transparent)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 26%, transparent)',
          boxShadow: 'inset 0 0 0 1px color-mix(in srgb, $primary 55%, transparent), 0 0 14px color-mix(in srgb, $primary 35%, transparent)',
        },
        card: {
          background: 'color-mix(in srgb, $contrast 6%, transparent)',
          border: '1px solid color-mix(in srgb, $contrast 12%, transparent)',
          borderRadius: '10px',
        },
        cardSub:     { color: '$text-secondary' },
        cardHover:   { background: 'color-mix(in srgb, $contrast 11%, transparent)', transform: 'translateY(-2px)' },
        cardSelected:{
          background: 'color-mix(in srgb, $primary 24%, transparent)',
          boxShadow: 'inset 0 0 0 1px color-mix(in srgb, $primary 55%, transparent)',
        },
        input: {
          background: 'color-mix(in srgb, $contrast 7%, transparent)',
          border: '1px solid color-mix(in srgb, white 32%, color-mix(in srgb, $contrast 10%, transparent))',
          borderRadius: '8px', color: '$text',
          backdropFilter: 'blur(8px)',
        },
        inputFocus: {
          background: 'color-mix(in srgb, $contrast 11%, transparent)',
          border: '1px solid color-mix(in srgb, white 55%, color-mix(in srgb, $primary 30%, transparent))',
          boxShadow: '0 0 0 3px color-mix(in srgb, $primary 28%, transparent), inset 0 1px 0 color-mix(in srgb, white 30%, transparent)',
          outline: 'none',
        },
        tabStrip:    { borderBottom: 'none' },
        // Inactive tabs draw their OWN underline (only as wide as the
        // tab); the selected tab clears it. That's what lets the pane's
        // top edge go borderless — see tabContent below.
        tab: {
          background: 'color-mix(in srgb, $contrast 6%, transparent)',
          color: '$text-secondary',
          border: '1px solid color-mix(in srgb, white 20%, transparent)',
          boxShadow: '0 1px 0 color-mix(in srgb, white 22%, transparent)',
        },
        // The open tab and the body must be pixel-identical glass, so
        // both use the EXACT same background formula: frost + tint (the
        // pane's usual diagonal sheen is omitted here — a gradient
        // restarts in each element's own box, so it can never cross the
        // seam without a visible jump; frost is phaseless noise, so its
        // seam discontinuity is imperceptible).
        tabSelected: {
          background: FROST + ', $glass-tint',
          color: '$text',
          border: '1px solid color-mix(in srgb, white 42%, transparent)',
          backdropFilter: 'blur(30px) saturate(1.7) brightness(1.05)',
          boxShadow: 'none',
          position: 'relative', zIndex: '1',
        },
        // The tab pane is GLASS_PANEL with its top edge OPEN (no top
        // border, no inset top light-catch — inset shadows can't be
        // interrupted under the open tab) and the sheen dropped to match
        // the tab exactly. Side/bottom catches + ambient glow stay.
        tabContent: Object.assign({}, GLASS_PANEL, {
          background: FROST + ', $glass-tint',
          borderRadius: '0 12px 12px 12px',
          borderTop: 'none',
          boxShadow:
            '0 16px 40px $shadow, ' +
            '0 0 44px color-mix(in srgb, $primary 13%, transparent), ' +
            'inset 1.5px 0 0 color-mix(in srgb, white 24%, transparent), ' +
            'inset -1px -1px 0 color-mix(in srgb, white 20%, transparent)',
        }),
        button: {
          background: 'linear-gradient(135deg, $primary, $secondary)',
          color: '$text-on-primary', borderRadius: '8px',
          boxShadow: '0 4px 16px color-mix(in srgb, $primary 45%, transparent)',
        },
        buttonHover: { filter: 'brightness(1.12)', boxShadow: '0 6px 22px color-mix(in srgb, $primary 60%, transparent)' },
        modal: GLASS_PANEL,
        // Glass chrome IS the fill (frost blur + brightness) — a nested
        // pane keeping it reads as a second frosted card floating on the
        // panel. Instead, panel children get the same treatment as cards
        // sitting on a glass widget (the card slot): a subtle contrast
        // tint + hairline border, no frost, no glow. Still reads as a
        // panel, but one that belongs to the glass it sits on.
        panelChild: {
          background: 'color-mix(in srgb, $contrast 6%, transparent)',
          border: '1px solid color-mix(in srgb, $contrast 12%, transparent)',
          backdropFilter: 'none',
          boxShadow: 'none',
        },
      },
    },

    // Claymorphism: puffy, friendly, consumer-facing. The pastel trick:
    // every surface is the tenant primary mixed heavily toward white, so
    // the whole page is a tonal family of the brand color. Dual shadows
    // (soft outer drop + inner top-left highlight + inner bottom-right
    // shade) make everything read as squishy clay. Mood-locked light.
    {
      name: 'clay', title: 'Claymorphism', cls: 'adaptive',
      description: 'Puffy pastel clay derived from your brand color — big radii, soft dual shadows. The friendly one.',
      palette: { 'clay-text': '#3f3d56', 'clay-dim': '#7b7994' },
      slots: {
        page: { background: 'color-mix(in srgb, $primary 10%, white)', color: '$clay-text' },
        widget: {
          background: 'color-mix(in srgb, $primary 16%, white)',
          border: 'none', borderRadius: '26px',
          boxShadow: '10px 10px 24px color-mix(in srgb, $primary 30%, rgba(0,0,0,.10)), inset -8px -8px 16px color-mix(in srgb, $primary 22%, transparent), inset 8px 8px 16px rgba(255,255,255,.75)',
        },
        widgetTitle: { color: '$clay-text', fontWeight: '700' },
        kpi: {
          background: 'color-mix(in srgb, $primary 16%, white)',
          border: 'none', borderRadius: '26px',
          boxShadow: '10px 10px 24px color-mix(in srgb, $primary 30%, rgba(0,0,0,.10)), inset -8px -8px 16px color-mix(in srgb, $primary 22%, transparent), inset 8px 8px 16px rgba(255,255,255,.75)',
        },
        kpiLabel: { color: '$clay-dim', fontWeight: '600' },
        kpiValue: { color: 'color-mix(in srgb, $primary 70%, $clay-text)', fontWeight: '800' },
        tableHeader: {
          background: 'color-mix(in srgb, $primary 26%, white)',
          color: '$clay-text', fontWeight: '700',
          borderBottom: 'none', borderRadius: '16px',
        },
        row:         { borderBottom: 'none', borderRadius: '14px', color: '$clay-text' },
        rowEven:     { background: 'color-mix(in srgb, $primary 7%, transparent)' },
        rowHover:    { background: 'color-mix(in srgb, $primary 20%, white)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 32%, white)',
          boxShadow: 'inset 4px 4px 8px color-mix(in srgb, $primary 26%, transparent), inset -4px -4px 8px rgba(255,255,255,.6)',
        },
        card: {
          background: 'color-mix(in srgb, $primary 13%, white)',
          border: 'none', borderRadius: '22px', color: '$clay-text',
          boxShadow: '8px 8px 18px color-mix(in srgb, $primary 28%, rgba(0,0,0,.08)), inset -6px -6px 12px color-mix(in srgb, $primary 18%, transparent), inset 6px 6px 12px rgba(255,255,255,.7)',
        },
        cardSub:     { color: '$clay-dim' },
        cardHover:   { transform: 'translateY(-3px)', boxShadow: '12px 14px 26px color-mix(in srgb, $primary 32%, rgba(0,0,0,.10)), inset -6px -6px 12px color-mix(in srgb, $primary 18%, transparent), inset 6px 6px 12px rgba(255,255,255,.7)' },
        cardSelected:{ background: 'color-mix(in srgb, $primary 28%, white)' },
        input: {
          background: 'color-mix(in srgb, $primary 8%, white)',
          border: 'none', borderRadius: '16px', color: '$clay-text',
          boxShadow: 'inset 4px 4px 8px color-mix(in srgb, $primary 20%, rgba(0,0,0,.06)), inset -4px -4px 8px rgba(255,255,255,.8)',
        },
        inputFocus: {
          boxShadow: 'inset 4px 4px 8px color-mix(in srgb, $primary 20%, rgba(0,0,0,.06)), inset -4px -4px 8px rgba(255,255,255,.8), 0 0 0 3px color-mix(in srgb, $primary 40%, white)',
          outline: 'none',
        },
        tabStrip:    { borderBottom: 'none' },
        tab:         { background: 'color-mix(in srgb, $primary 10%, white)', color: '$clay-dim', border: 'none' },
        tabSelected: { background: 'color-mix(in srgb, $primary 18%, white)', color: '$clay-text', position: 'relative', zIndex: '1' },
        tabContent: {
          background: 'color-mix(in srgb, $primary 16%, white)',
          border: 'none', borderRadius: '0 26px 26px 26px',
          boxShadow: '10px 10px 24px color-mix(in srgb, $primary 30%, rgba(0,0,0,.10)), inset -8px -8px 16px color-mix(in srgb, $primary 22%, transparent), inset 8px 8px 16px rgba(255,255,255,.75)',
        },
        button: {
          background: 'color-mix(in srgb, $primary 55%, white)',
          color: 'color-mix(in srgb, $primary 75%, black)',
          borderRadius: '18px', fontWeight: '700',
          boxShadow: '6px 6px 14px color-mix(in srgb, $primary 35%, rgba(0,0,0,.12)), inset -4px -4px 8px color-mix(in srgb, $primary 30%, transparent), inset 4px 4px 8px rgba(255,255,255,.7)',
        },
        buttonHover: { transform: 'translateY(-2px)', filter: 'saturate(1.15)' },
        modal: {
          background: 'color-mix(in srgb, $primary 14%, white)',
          borderRadius: '28px',
          boxShadow: '14px 16px 40px color-mix(in srgb, $primary 35%, rgba(0,0,0,.18)), inset -8px -8px 16px color-mix(in srgb, $primary 20%, transparent), inset 8px 8px 16px rgba(255,255,255,.75)',
        },
      },
    },

    {
      name: 'brutalist', title: 'Neo-Brutalist', cls: 'adaptive',
      description: 'Chunky borders, hard offset shadows, flat brand-color accents. Goes white-on-dark tenants, black-on-light.',
      slots: {
        page:        { background: '$bg' },
        widget: {
          background: '$surface',
          border: '3px solid $contrast', borderRadius: '2px',
          boxShadow: '6px 6px 0 $contrast',
        },
        widgetTitle: { fontWeight: '800', textTransform: 'uppercase', letterSpacing: '.04em' },
        kpi: {
          background: '$surface',
          border: '3px solid $contrast', borderRadius: '2px',
          boxShadow: '5px 5px 0 $contrast',
        },
        kpiLabel:    { fontWeight: '700', textTransform: 'uppercase', letterSpacing: '.06em', color: '$text-secondary' },
        kpiValue:    { fontWeight: '800' },
        tableHeader: { background: '$contrast', color: '$bg', textTransform: 'uppercase', letterSpacing: '.06em' },
        row:         { borderBottom: '2px solid $contrast' },
        rowHover:    { background: 'color-mix(in srgb, $primary 22%, transparent)' },
        rowSelected: { background: '$primary', color: '$text-on-primary' },
        card: {
          background: '$surface',
          border: '3px solid $contrast', borderRadius: '2px',
          boxShadow: '5px 5px 0 $contrast',
        },
        cardSub:     { color: '$text-secondary' },
        cardHover:   { transform: 'translate(-2px, -2px)', boxShadow: '7px 7px 0 $contrast' },
        cardSelected:{ background: 'color-mix(in srgb, $primary 30%, $surface)', boxShadow: '5px 5px 0 $primary' },
        input:       { background: '$surface', border: '2px solid $contrast', borderRadius: '2px', color: '$text' },
        inputFocus:  { boxShadow: '3px 3px 0 $primary', outline: 'none' },
        tabStrip:    { borderBottom: 'none' },
        tab:         { background: '$surface', color: '$text', border: '3px solid $contrast', textTransform: 'uppercase', letterSpacing: '.04em' },
        // Blends into the pane (folder contract); -3px notch cuts through
        // the pane's 3px border.
        tabSelected: { background: '$surface', color: '$text', position: 'relative', zIndex: '1', marginBottom: '-3px' },
        tabContent:  { background: '$surface', border: '3px solid $contrast', borderRadius: '0', boxShadow: '6px 6px 0 $contrast' },
        button: {
          background: '$primary', color: '$text-on-primary',
          border: '3px solid $contrast', borderRadius: '2px',
          boxShadow: '4px 4px 0 $contrast',
          fontWeight: '800', textTransform: 'uppercase', letterSpacing: '.05em',
        },
        buttonHover: { transform: 'translate(-2px, -2px)', boxShadow: '6px 6px 0 $contrast' },
        modal:       { background: '$surface', border: '3px solid $contrast', borderRadius: '2px', boxShadow: '10px 10px 0 $contrast' },
      },
    },

    // Ink & Wash: the differentiator. Hand-drawn borders via the uneven-
    // radius trick (two variants so elements don't look die-stamped),
    // paper-grain background, dashed hand-ruled rows, handwriting fonts
    // via @import, and ONE saturated wash — the tenant primary — bleeding
    // through headers and selections like watercolor. Own paper/ink
    // palette (immersive) with a brand-adaptive wash.
    {
      name: 'ink', title: 'Ink & Wash', cls: 'immersive',
      description: 'Hand-drawn sketch aesthetic: paper grain, pen-ruled rows, handwriting type, your brand color as a watercolor wash.',
      imports: [
        'https://fonts.googleapis.com/css2?family=Caveat:wght@500;700&family=Kalam:wght@300;400;700&display=swap',
      ],
      palette: {
        paper: '#f7f2e7', 'paper-dark': '#efe6d3',
        ink: '#2b2b2b', 'ink-soft': '#55524a',
      },
      rootVars: {
        '--cj-font-heading': "'Caveat', cursive",
        '--cj-font-body': "'Kalam', cursive",
      },
      slots: {
        page: {
          background: PAPER + ', linear-gradient(180deg, $paper, $paper-dark)',
          color: '$ink',
        },
        widget: {
          background: '$paper', border: '2px solid $ink',
          borderRadius: SKETCH_A,
          boxShadow: '3px 4px 0 rgba(43,43,43,.18)',
        },
        widgetTitle: { color: '$ink', fontSize: '18px' },
        kpi: {
          background: '$paper', border: '2px solid $ink',
          borderRadius: SKETCH_B,
          boxShadow: '3px 4px 0 rgba(43,43,43,.18)',
        },
        kpiLabel: { color: '$ink-soft' },
        kpiValue: { color: '$ink' },
        tableHeader: {
          background: 'color-mix(in srgb, $primary 16%, $paper)',
          borderBottom: '2px solid $ink', color: '$ink',
        },
        row:         { borderBottom: '1px dashed color-mix(in srgb, $ink 45%, transparent)', color: '$ink' },
        rowHover:    { background: 'color-mix(in srgb, $primary 10%, $paper)' },
        rowSelected: {
          background: 'color-mix(in srgb, $primary 26%, $paper)',
          boxShadow: 'inset 3px 0 0 $ink',
        },
        card: {
          background: '$paper', border: '2px solid $ink',
          borderRadius: SKETCH_B, color: '$ink',
          boxShadow: '2px 3px 0 rgba(43,43,43,.15)',
        },
        cardSub:     { color: '$ink-soft' },
        cardHover:   { transform: 'rotate(-0.4deg) translateY(-2px)', boxShadow: '4px 6px 0 rgba(43,43,43,.2)' },
        cardSelected:{ background: 'color-mix(in srgb, $primary 24%, $paper)' },
        input: {
          background: 'white', border: '2px solid $ink',
          borderRadius: SKETCH_B, color: '$ink',
          fontFamily: "'Kalam', cursive",
        },
        inputFocus:  { boxShadow: '2px 3px 0 color-mix(in srgb, $primary 60%, transparent)', outline: 'none' },
        tabStrip:    { borderBottom: 'none' },
        tab: {
          background: 'transparent', color: '$ink-soft',
          border: '2px solid color-mix(in srgb, $ink 55%, transparent)',
        },
        tabSelected: {
          background: '$paper', color: '$ink', border: '2px solid $ink',
          position: 'relative', zIndex: '1', marginBottom: '-2px',
        },
        tabContent: {
          background: '$paper', border: '2px solid $ink',
          borderRadius: '0 15px 225px 15px / 0 225px 15px 255px',
          boxShadow: '3px 4px 0 rgba(43,43,43,.18)',
        },
        button: {
          background: 'color-mix(in srgb, $primary 75%, $paper)',
          color: '$ink', border: '2px solid $ink',
          borderRadius: SKETCH_A, fontWeight: '700',
          boxShadow: '2px 3px 0 $ink',
        },
        buttonHover: { transform: 'translate(-1px, -1px)', boxShadow: '3px 4px 0 $ink' },
        modal: {
          background: '$paper', border: '2px solid $ink',
          borderRadius: SKETCH_A,
          boxShadow: '6px 8px 0 rgba(43,43,43,.25)',
        },
      },
    },

    {
      name: 'steampunk', title: 'Steampunk', cls: 'immersive',
      description: 'Brass, walnut, and parchment. Shamelessly skeuomorphic; overrides brand colors.',
      palette: {
        brass: '#c9a227', 'brass-light': '#ecd489', 'brass-dark': '#7a5f1a',
        walnut: '#4a2f1b', 'walnut-dark': '#241407',
        parchment: '#e9dcc3', 'parchment-dark': '#d9c8a6',
        ink: '#2b1d12', copper: '#b87333',
        leather: '#3b2416', 'leather-dark': '#241509',
      },
      rootVars: {
        '--cj-font-heading': "Georgia, 'Times New Roman', serif",
        '--cj-font-body': "Georgia, 'Times New Roman', serif",
      },
      slots: {
        page: {
          background: WOOD + ', linear-gradient(160deg, $walnut, $walnut-dark)',
          color: '$parchment',
        },
        widget: {
          background: 'linear-gradient(175deg, $leather, $leather-dark)',
          border: '3px double $brass', borderRadius: '10px',
          boxShadow: '0 10px 28px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.08)',
        },
        widgetTitle: { color: '$brass-light', letterSpacing: '.08em', textShadow: '0 1px 2px rgba(0,0,0,.7)' },
        kpi: {
          background: 'radial-gradient(ellipse at 50% 28%, $parchment, $parchment-dark 85%)',
          border: '3px double $brass',
          borderRadius: '50% 50% 8px 8px / 24% 24% 8px 8px',
          boxShadow: '0 8px 22px rgba(0,0,0,.5), inset 0 -3px 8px rgba(0,0,0,.18)',
        },
        kpiLabel:  { color: '$ink', fontVariant: 'small-caps', letterSpacing: '.1em', fontWeight: '700' },
        kpiValue:  { color: '$ink', textShadow: '0 1px 0 rgba(255,255,255,.5)' },
        tableHeader: {
          background: 'linear-gradient(180deg, $brass-light, $brass 48%, $brass-dark)',
          boxShadow: 'inset 0 -2px 0 $brass-dark, inset 0 1px 0 rgba(255,255,255,.5)',
          color: '$ink', textTransform: 'uppercase', letterSpacing: '.09em',
          textShadow: '0 1px 0 rgba(255,255,255,.35)',
        },
        rowOdd:  { background: '$parchment', color: '$ink' },
        rowEven: { background: '$parchment-dark', color: '$ink' },
        row:     { borderBottom: '1px solid color-mix(in srgb, $ink 22%, transparent)' },
        rowHover:    { background: 'color-mix(in srgb, $copper 28%, $parchment)' },
        rowSelected: {
          background: 'color-mix(in srgb, $copper 45%, $parchment)',
          boxShadow: 'inset 4px 0 0 $copper',
        },
        card: {
          background: 'radial-gradient(ellipse at 50% 0%, $parchment, $parchment-dark)',
          border: '2px solid $brass', borderRadius: '8px',
          color: '$ink',
          boxShadow: '0 6px 16px rgba(0,0,0,.45)',
        },
        cardSub:     { color: 'color-mix(in srgb, $ink 70%, $parchment)' },
        cardHover:   { boxShadow: '0 10px 24px rgba(0,0,0,.55)', transform: 'translateY(-2px)' },
        cardSelected:{ border: '2px solid $copper', boxShadow: 'inset 0 0 0 2px color-mix(in srgb, $copper 55%, transparent), 0 6px 16px rgba(0,0,0,.5)' },
        input: {
          background: '$parchment', border: '1px solid $brass-dark',
          borderRadius: '6px', color: '$ink',
          fontFamily: "Georgia, 'Times New Roman', serif",
          boxShadow: 'inset 0 1px 3px rgba(0,0,0,.15)',
        },
        inputFocus: {
          border: '1px solid $copper',
          boxShadow: 'inset 0 1px 3px rgba(0,0,0,.15), 0 0 0 3px color-mix(in srgb, $copper 30%, transparent)',
          outline: 'none',
        },
        tabStrip:    { borderBottom: 'none' },
        tab: {
          background: 'color-mix(in srgb, $leather 80%, $brass)',
          color: '$parchment', border: '1px solid $brass-dark',
        },
        // Blends into the leather pane; -3px notch cuts the double brass
        // border under the open tab.
        tabSelected: {
          background: '$leather', color: '$brass-light',
          border: '1px solid $brass',
          position: 'relative', zIndex: '1', marginBottom: '-3px',
        },
        tabContent: {
          background: 'linear-gradient(175deg, $leather, $leather-dark)',
          border: '3px double $brass', borderRadius: '0 10px 10px 10px',
          boxShadow: '0 10px 28px rgba(0,0,0,.55)',
        },
        button: {
          background: 'linear-gradient(180deg, $brass-light, $brass 55%, $brass-dark)',
          color: '$ink', fontWeight: '700', letterSpacing: '.05em',
          border: '1px solid $brass-dark', borderRadius: '8px',
          boxShadow: 'inset 0 1px 0 rgba(255,255,255,.55), 0 3px 6px rgba(0,0,0,.5)',
          textShadow: '0 1px 0 rgba(255,255,255,.3)',
        },
        buttonHover: { filter: 'brightness(1.08)', boxShadow: 'inset 0 1px 0 rgba(255,255,255,.6), 0 5px 10px rgba(0,0,0,.55)' },
        modal: {
          background: 'linear-gradient(175deg, $leather, $leather-dark)',
          border: '3px double $brass', borderRadius: '10px',
          boxShadow: '0 14px 40px rgba(0,0,0,.65)',
        },
      },
    },
  ];

  // ── compiler ─────────────────────────────────────────────────────────

  function luminance(color) {
    // Hex only; anything unparseable is treated as dark (safe default —
    // matches the platform's dark default branding).
    if (typeof color !== 'string') return 0;
    var m = color.trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (!m) return 0;
    var n = m[1];
    if (n.length === 3) n = n[0] + n[0] + n[1] + n[1] + n[2] + n[2];
    var r = parseInt(n.substr(0, 2), 16) / 255;
    var g = parseInt(n.substr(2, 2), 16) / 255;
    var b = parseInt(n.substr(4, 2), 16) / 255;
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }

  // Derived brand tokens the presets rely on. Computed from the raw
  // branding record (color_* fields) because dark/light awareness needs
  // real luminance, not CSS. Scoped to `scope` when given (custom
  // properties inherit) so admin thumbnails can carry their own copy.
  function derivedTokensCss(branding, scope) {
    var b = branding || {};
    var bg = b.color_background || '#0f172a';
    var surface = b.color_surface || '#1e293b';
    var primary = b.color_primary || '#2563eb';
    var isDark = luminance(bg) < 0.5;
    return (scope || ':root') + ' {\n' +
      '  --brand-contrast: ' + (isDark ? '#ffffff' : '#000000') + ';\n' +
      '  --brand-shadow: ' + (isDark ? 'rgba(0,0,0,.45)' : 'rgba(15,23,42,.14)') + ';\n' +
      '  --brand-glass-tint: color-mix(in srgb, ' + surface + ' ' + (isDark ? 34 : 50) + '%, transparent);\n' +
      '  --brand-text-on-primary: ' + (luminance(primary) > 0.55 ? '#111827' : '#ffffff') + ';\n' +
      '}';
  }

  function resolveTokens(value, palette) {
    return String(value).replace(/\$([a-z][a-z0-9-]*)/gi, function (_, name) {
      if (palette && Object.prototype.hasOwnProperty.call(palette, name)) {
        return palette[name];
      }
      return 'var(--brand-' + name + ')';
    });
  }

  function kebab(prop) {
    if (prop === 'webkitBackgroundClip') return '-webkit-background-clip';
    return prop.replace(/[A-Z]/g, function (m) { return '-' + m.toLowerCase(); });
  }

  function compilePreset(preset, scope) {
    var out = [];
    // Font @imports (Ink & Wash etc). Emitted first — @import must
    // precede all other rules in a stylesheet. The shells' CSP already
    // allows fonts.googleapis.com / fonts.gstatic.com (brand fonts use
    // the same origins).
    if (preset.imports) {
      preset.imports.forEach(function (u) {
        out.push("@import url('" + u + "');");
      });
    }
    if (preset.rootVars) {
      var rv = Object.keys(preset.rootVars).map(function (k) {
        return '  ' + k + ': ' + resolveTokens(preset.rootVars[k], preset.palette) + ';';
      });
      out.push((scope || ':root') + ' {\n' + rv.join('\n') + '\n}');
    }
    // Iterate SLOTS (canonical order), not the preset's key order — see
    // the cascade note on SLOTS.
    Object.keys(SLOTS).forEach(function (slot) {
      var props = preset.slots[slot];
      if (!props) return;
      var spec = SLOTS[slot];
      var scoped = spec.sel.split(',').map(function (s) {
        return (scope ? scope + ' ' : '') + s.trim();
      }).join(', ');
      var decls = [];
      Object.keys(props).forEach(function (p) {
        var v = resolveTokens(props[p], preset.palette);
        decls.push('  ' + kebab(p) + ': ' + v + ';');
        if (spec.vars[p]) decls.push('  ' + spec.vars[p] + ': ' + v + ';');
      });
      out.push(scoped + ' {\n' + decls.join('\n') + '\n}');
    });
    return out.join('\n\n');
  }

  // ── public API ───────────────────────────────────────────────────────

  function get(name) {
    for (var i = 0; i < PRESETS.length; i++) {
      if (PRESETS[i].name === name) return PRESETS[i];
    }
    return null;
  }

  // Full stylesheet for a preset name under a tenant branding record.
  // Returns '' for null / 'none' / unknown names — unknown degrades to
  // plain rendering rather than erroring (portability fallback).
  function cssFor(name, branding, scope) {
    if (!name || name === 'none') return '';
    var preset = get(name);
    if (!preset) return '';
    // compilePreset puts @imports first; they must also precede the
    // derived-tokens rule, so compile first and splice.
    var compiled = compilePreset(preset, scope);
    var parts = compiled.split('\n\n');
    var imports = [], rest = [];
    parts.forEach(function (p) {
      (p.indexOf('@import') === 0 ? imports : rest).push(p);
    });
    return (imports.length ? imports.join('\n') + '\n\n' : '')
      + derivedTokensCss(branding, scope) + '\n\n' + rest.join('\n\n');
  }

  // Inject (or replace) the preset stylesheet in a document. Used by the
  // designer canvas and admin preview; built pages embed cssFor() output
  // directly in the composed HTML instead.
  function applyTo(doc, name, branding) {
    var el = doc.getElementById('cj-style-preset');
    var css = cssFor(name, branding);
    if (!css) {
      if (el) el.remove();
      return;
    }
    if (!el) {
      el = doc.createElement('style');
      el.id = 'cj-style-preset';
      doc.head.appendChild(el);
    }
    el.textContent = css;
  }

  function list() {
    return PRESETS.map(function (p) {
      return { name: p.name, title: p.title, cls: p.cls, description: p.description };
    });
  }

  var api = {
    PRESETS: PRESETS,
    SLOTS: SLOTS,
    list: list,
    get: get,
    cssFor: cssFor,
    applyTo: applyTo,
    compilePreset: compilePreset,
    derivedTokensCss: derivedTokensCss,
    _resolveTokens: resolveTokens,
  };

  if (typeof window !== 'undefined') {
    window.ConjureStylePresets = api;
    window.Conjure = window.Conjure || {};
    window.Conjure.applyStylePreset = function (name, branding) {
      applyTo(document, name, branding);
    };
  }
})();
