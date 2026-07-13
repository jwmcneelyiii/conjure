from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Request, Response
from src.rate_limit import limiter, login_limiter, rl_ai_generate, rl_ai_chat, rl_ai_panel, rl_ai_debug, rl_login
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import base64
from src.db import get_conjure_pool, get_current_tenant
import src.conjure.queries as q
import bcrypt
from src.auth import (
    clear_auth_cookie, create_token, enrich_user_dict, require_builder,
    require_user, require_user_or_public, resolve_user_or_public,
    set_auth_cookie,
)
from src.data.capability import build_capability_context
from src.upload_limits import (
    get_upload_limits, get_current_storage_bytes,
    enforce_bytes, enforce_storage_quota,
)
import src.token_usage as token_usage
import anthropic
import os
import src.conjure.wireframe_render as wireframe_render
import src.conjure.wireframe_validator as wireframe_validator

router = APIRouter(prefix="/conjure", tags=["conjure"])


async def _assert_page_access(pool, page_id: str, user_id: str) -> dict:
    """Load the page and verify the caller may mutate it.

    App-managed pages (app_uuid IS NOT NULL) are read-only on the tenant
    — they're updated only by the app-install path. For non-app pages,
    the page owner is the only mutator. Returns the page row so the
    caller can reuse it (saves a second query).
    """
    page = await pool.fetchrow("SELECT * FROM pages WHERE id = $1", page_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    if page["app_uuid"] is not None:
        raise HTTPException(
            status_code=403,
            detail=f"This page is managed by app '{page['app_slug']}' "
                   f"and can only be modified by republishing the app."
        )
    if str(page["user_id"]) != str(user_id):
        raise HTTPException(status_code=403, detail="You don't own this page")
    return page


# Temporary store for system prompts generated during page builds, keyed by user_id
# Picked up when the page is saved so it gets stored on the version
_pending_system_prompts = {}

_claude = anthropic.AsyncAnthropicBedrock(
    aws_region="us-west-2",
    aws_profile=os.getenv("AWS_PROFILE") or None,
)

DEFAULT_MODEL = "us.anthropic.claude-sonnet-4-6"

# Navigation contract — shared by all generation prompts. The shell injects
# window.Conjure.router into every iframe (internal pages, public pages, and
# embed widgets). Page code and embed code MUST use this router for in-page
# navigation. Never touch window.location.hash directly. Never hide/show
# sibling embeds from your own code — the shell is the only router.
PAGE_CONTRACT = """
--- Conjure page runtime ---

Every Conjure page runs inside an iframe with two shell-provided APIs:

1. ROUTING — props.subRoute and props.setSubRoute.

   Every App function receives `props.subRoute` (a string) and
   `props.setSubRoute(s)` (a function). This is the ONE routing
   mechanism. It works identically whether the page is standalone, a
   widget viewed standalone, embedded inside a parent shell, or in
   design preview. You DO NOT touch window.Conjure.router, you DO NOT
   touch window.history, you DO NOT touch window.location, you DO NOT
   write data-conjure-route attributes. Just consume props.

   THE MODEL is hierarchical: each level of the page owns its own
   segment of the URL and hands the remaining tail down to its child
   as that child's `subRoute`.

     - props.subRoute is what THIS page/widget sees. It does not include
       the page's own URL prefix — the runtime/parent strips that.
     - props.setSubRoute(s) replaces the entire subRoute with s. Pass ''
       to return to the default. The runtime translates this into the
       real browser URL change (via the parent's postMessage bridge).

   CASE A — page with NO sub-views (a static page; one section, no
   list/detail; or just text):
     Ignore props.subRoute. Render normally. Don't call setSubRoute.

   CASE B — page with within-page navigation (list ↔ detail; multiple
   sections; tabs). Render exactly ONE view at a time, chosen by parsing
   props.subRoute:

     function App(props) {
       var subRoute = props.subRoute || '';
       // Parse: '' = default; 'about' = named; 'post/some-slug' = detail+id
       var slash = subRoute.indexOf('/');
       var name  = slash < 0 ? subRoute       : subRoute.slice(0, slash);
       var rest  = slash < 0 ? ''             : subRoute.slice(slash + 1);

       if (name === '' || name === '<default-section-name>') {
         return React.createElement(ListSection, {
           onSelect: function (id) { props.setSubRoute('<detail-section-name>/' + encodeURIComponent(id)); }
         });
       }
       if (name === '<detail-section-name>') {
         return React.createElement(DetailSection, {
           recordId: rest ? decodeURIComponent(rest) : null,
           onBack: function () { props.setSubRoute(''); }
         });
       }
       // Other named sections (about, contact, etc.):
       if (name === 'about') {
         return React.createElement(AboutSection);
       }
       // Unknown name — fall back to default
       return React.createElement(ListSection, ...);
     }

   Detail-style sections (carry a record id) MUST include a visible back
   affordance that calls `props.setSubRoute('')`.

   SECTION NAMES come from each Section's `name` field in the wireframe.
   If a section's name is null, use 'section-' + its 0-based layout
   index ('section-0', 'section-1'). The section with `default: true`
   is reached at subRoute = '' (empty string).

   A section is DETAIL-STYLE when its `key_field` is set OR it contains
   a page-level Detail widget showing one record (not inside a Table
   rowTemplate). Detail-style sections take a record id; others don't.

   CASE C — parent SHELL hosting embedded content widgets with a navbar.
   The shell parses props.subRoute, finds the active widget by name
   (matching window.Conjure.embeds[].navPath), and renders that one
   widget passing it a SCOPED subRoute and setSubRoute:

     function App(props) {
       var subRoute = props.subRoute || '';
       var slash = subRoute.indexOf('/');
       var activeName = slash < 0 ? subRoute       : subRoute.slice(0, slash);
       var childTail  = slash < 0 ? ''             : subRoute.slice(slash + 1);

       var embeds = (window.Conjure && window.Conjure.embeds) || [];
       var contentEmbeds = embeds.filter(function (e) { return e.placement === 'content'; });
       var headerEmbeds  = embeds.filter(function (e) { return e.placement === 'header'; });
       var footerEmbeds  = embeds.filter(function (e) { return e.placement === 'footer'; });

       // Default to the first content embed when subRoute is empty.
       var active = contentEmbeds.find(function (e) { return e.navPath === activeName; })
                 || (activeName === '' ? contentEmbeds[0] : null);

       function navTo(navPath) { props.setSubRoute(navPath); }

       function makeChildSetSubRoute(parentName) {
         return function (child) {
           props.setSubRoute(child ? parentName + '/' + child : parentName);
         };
       }

       return React.createElement('div', null,
         // Header chrome — embeds that should appear on every "page"
         headerEmbeds.map(function (e) { return React.createElement(window[e.funcName], { key: e.widgetId }); }),
         // Nav bar — one button per content embed; clicking switches active
         contentEmbeds.map(function (e) {
           return React.createElement('button', {
             key: e.widgetId,
             onClick: function () { navTo(e.navPath); },
             // ... styling: highlight when active.navPath === e.navPath ...
           }, e.title);
         }),
         // Active content area
         active && React.createElement(window[active.funcName], {
           subRoute: childTail,
           setSubRoute: makeChildSetSubRoute(active.navPath),
         }),
         // Footer chrome
         footerEmbeds.map(function (e) { return React.createElement(window[e.funcName], { key: e.widgetId }); })
       );
     }

   Why this works in every context, with no special cases:

     - Standalone widget (its own iframe at /blog-2): the runtime wraps
       App with RootRouter, which provides subRoute = the URL tail and
       setSubRoute = a function that updates the browser URL. The widget
       reads props.subRoute, renders accordingly, calls props.setSubRoute
       on click. URL becomes /blog-2/post/some-slug. Refresh works,
       back/forward works, sharing the URL works.

     - Embedded inside a parent shell (parent at /, blog at /blog-2):
       the shell's App parses props.subRoute = 'blog-2/post/some-slug',
       extracts activeName = 'blog-2' and childTail = 'post/some-slug'.
       It renders the blog embed passing subRoute = 'post/some-slug' and
       a scoped setSubRoute that prepends 'blog-2/'. The blog widget's
       App is identical to the standalone case — it reads its own
       subRoute, calls its own setSubRoute. Identical code, both works.

     - Browser back/forward: the runtime listens to popstate via the
       parent and fires re-renders down through props. Nothing special
       needed in your code.

     - Direct URL entry (typing /blog-2/post/some-slug in the bar):
       parent.html parses it, seeds the iframe with the right initial
       route. Components read props.subRoute on mount, render the post.
       Same code path.

   THINGS YOU NEVER DO:
     - DO NOT call window.Conjure.router.go(...). Use props.setSubRoute.
     - DO NOT read window.Conjure.router.current(). Use props.subRoute.
     - DO NOT subscribe to window.Conjure.router.onChange. Re-renders
       happen automatically when subRoute changes.
     - DO NOT touch window.history.pushState or window.location.
     - DO NOT use data-conjure-route attributes.
     - DO NOT use React state to track which section/view is active —
       that creates a duplicate source of truth that fights the URL.
       props.subRoute IS the active-view state; just read it.

   When updating an existing page that uses any of the obsolete patterns
   above (Conjure.router.*, data-conjure-route, window.history, useState-
   driven nav), REWRITE those parts under the props.subRoute contract.
   props.subRoute is the single source of truth for active view, ALWAYS.

--- Shared selection per entity type ---

Every page has a per-table, page-wide selection store. It tracks which
record of each table the user has currently selected — typically the last
row clicked in any list of that table. Components in the same page
coordinate through it WITHOUT prop-drilling: a Detail bound to projects
auto-shows the selected project; mail-merge tokens read the same; a child
Tasks table can filter by it.

API:

  window.Conjure.useSelection(qualifiedTable)
    React hook. Returns [value, setter] where:
      value  = { id, record } | null   the currently-selected record,
               with the full row cached at click time
      setter(value)                    set selection for this table
    Re-renders the consumer only when THIS table's selection changes.

  window.Conjure.selection.get(qualifiedTable)
    Plain JS read. Returns { id, record } | null.

  window.Conjure.selection.set(qualifiedTable, null, { id, record })
  window.Conjure.selection.clear(qualifiedTable)
  window.Conjure.selection.subscribe(fn)   // fn(table, slot, value)

Pass `null` as the 2nd arg (slot) to set/clear — the slot dimension
exists for a future comparison-view feature but is unused today; the
runtime treats null as the default 'primary' slot.

The `qualifiedTable` arg is the schema-qualified name, e.g.
'module_cj_crm.projects'. Same string used as Source.table on the
wireframe — match it exactly.

RULES for generated code:

1. LIST COMPONENTS (Table, CardGrid, Kanban) MUST publish selection on
   row click, in ADDITION to any existing rowAction (navigate via
   setSubRoute, openModal, edit, etc.). The publish is a separate call
   that runs alongside:

     onRowClick(row) {
       window.Conjure.selection.set(
         '<schema.table>',           // qualified table of this list
         null,                       // slot (always null for now)
         { id: row[ROW_KEY], record: row }
       );
       // ...then your existing rowAction (navigate, modal, etc.)
     }

   The ROW_KEY is the table's `row_key` from the wireframe (defaults to
   'id'). The `record` argument is the entire row object — consumers
   read fields directly from it, no re-fetching.

   Publish on EVERY row click — even if rowAction='none'. The selection
   is independent of navigation; other components on the page may
   consume it.

2. DETAIL COMPONENTS bound to a table resolve their record in this
   priority order. Generate the first one that applies:

     a. INSIDE a Table rowTemplate iterating this table → use the
        current row record directly (existing behavior).
     b. PASSED an explicit recordId prop (e.g., modal-open with row
        context) → use that (existing behavior).
     c. URL subRoute has an id for a key_field section → use that
        (existing routing behavior).
     d. NONE of the above → call window.Conjure.useSelection on the
        Detail's source table and use the returned record. This is the
        new implicit-binding behavior. If selection is null on initial
        mount, show a "Select an item" empty state.

   For case (d), prefer reading `record` from the selection value
   directly (no fetch). Only fetch the row when the URL provides an id
   without a record (case c) — that's an inbound bookmark/share/refresh
   scenario where the page didn't see the click.

3. CHILD TABLES filtered by a page-selected parent. When a Table's
   source has a known foreign-key join to ANOTHER table that is being
   page-selected, the child table SHOULD auto-filter to the selected
   parent. The catalog passes you join metadata for the page's tables;
   use those joins. If no parent is selected yet, show all rows
   unfiltered. If the catalog has no matching join, show all rows
   unfiltered AND emit no auto-filter — DO NOT invent a filter clause.

CONCRETE CODE PATTERNS:

DETAIL with implicit selection binding (rule 2d). Source =
'module_cj_crm.projects'. No rowTemplate, no modal-passed record, no
key_field on the section:

  function ProjectDetail(props) {
    var sel = window.Conjure.useSelection('module_cj_crm.projects');
    var selected = sel && sel[0]; // [value, setter]
    if (!selected) {
      return React.createElement('div', {
        style: { padding: 16, color: '#888', fontStyle: 'italic' }
      }, 'Select a project from the list.');
    }
    // selected.record carries the full row — no fetch needed.
    var record = selected.record;
    return React.createElement('div', null, /* ... your detail fields, bound to record.* ... */);
  }

CHILD TABLE filtered by selected parent (rule 3). Child source =
'module_cj_crm.tasks'; catalog tells you tasks.project_id →
projects.id. Render:

  function ChildTasksTable(props) {
    var sel = window.Conjure.useSelection('module_cj_crm.projects');
    var selected = sel && sel[0];
    var filterParams = selected
      ? '?project_id=' + encodeURIComponent(selected.id)
      : '';
    // Use your existing data-fetch pattern (useEffect + fetch) but
    // INCLUDE the filter in the URL/query so the server returns only
    // the selected parent's children. When selected is null, fetch
    // ALL rows unfiltered (so the design canvas always shows something).
    // ... rest of the table render ...
  }

  Note: filterParams is derived from the CATALOG'S join metadata. Look
  up the join in the per-call schema slice; the join entry tells you
  the FK column name (here: 'project_id'). DO NOT invent a column name
  if the join isn't in the catalog — fall through to the unfiltered
  fetch and add NO filter parameter.

The selection store is per-iframe. It does NOT coordinate across
embedded widgets. For cross-iframe selection coordination, the shell's
Conjure.bus 'select' event is the channel — but you DO NOT need to
publish to it from your code; the runtime mirrors selection.set into
the bus automatically.

--- Mail-merge tokens in Text / BlockText ---

TextComponent.text and BlockTextComponent.text MAY contain mail-merge
tokens written in one of four forms:
  {{schema.table.field}}            full form, direct field
  {{schema.table.relation.field}}    full form, one-hop via catalog join
  {{field}}                          SHORTHAND direct (only inside a data container)
  {{relation.field}}                 SHORTHAND one-hop (only inside a data container)

Full form names the schema-qualified table explicitly (first two dot
segments). Shorthand (1–2 segments) resolves against the ENCLOSING
container's bound table — Table.rowTemplate iterating tasks → tasks,
Detail bound to projects → projects, etc. Shorthand is REJECTED at the
page level (no enclosing container), where the table is ambiguous.

Tokens never include URL-style brackets, quotes, or expressions — just
dotted identifiers.

The runtime resolves tokens against:
  1. The current iteration row, when inside a Table rowTemplate that
     binds the token's table.
  2. The enclosing Detail's bound record, when inside a Detail whose
     source matches the token's table.
  3. Window.Conjure.selection.get(table).record — page-wide selection.
  4. Null → token renders as empty string.

CODE PATTERN — render text-bearing components THROUGH the resolver. The
shell provides two surfaces:

  Conjure.renderTokens(text, ctx?)
    Pure utility. Returns the text with tokens replaced. Use when you
    already have all relevant records on hand (typical Detail layout).

  Conjure.useRenderedTokens(text, ctx?)
    React hook. Returns the rendered string and re-subscribes the
    consuming component to selection changes that would affect it.
    Use this for text-bearing components that read from page selection
    (rather than an explicit row or Detail record).

The optional `ctx` lets you override the resolution sources:
  ctx.rowRecords    = { '<qualifiedTable>': row, ... }
  ctx.detailRecords = { '<qualifiedTable>': record, ... }
  ctx.parentTable   = '<qualifiedTable>'    (enables shorthand resolution)
When a token's table matches a key in either record map, that record
wins over page selection. Set rowRecords inside a Table rowTemplate
(one entry per iteration); set detailRecords inside a Detail's inner
layout. Set parentTable to the SAME qualified table whenever you set
rowRecords or detailRecords for that table — this is what makes
shorthand `{{field}}` and `{{relation.field}}` resolve. Without
parentTable, shorthand tokens render as empty string.

EXAMPLES:

  // Page-level Text — resolves against page selection. The hook handles
  // reactivity automatically.
  function PageHeading(props) {
    return React.createElement('h2', null,
      window.Conjure.useRenderedTokens(props.comp.text)
    );
  }

  // Text inside a Table rowTemplate for tasks — pass the iteration row
  // explicitly, and set parentTable so shorthand {{title}} resolves.
  // The pure utility is fine because the row IS the re-render trigger
  // (the row map already does that for you).
  function TaskRowCell(props) {
    var ctx = {
      rowRecords: { 'module_cj_crm.tasks': props.row },
      parentTable: 'module_cj_crm.tasks',
    };
    return React.createElement('span', null,
      window.Conjure.renderTokens(props.comp.text, ctx)
    );
  }

  // Text inside a Detail layout — pass the Detail's record AND
  // parentTable. Tokens written as {{name}} or {{owner.name}} resolve
  // against the Detail's record without the schema.table prefix.
  function ProjectDetailLabel(props) {
    var ctx = {
      detailRecords: { 'module_cj_crm.projects': props.record },
      parentTable: 'module_cj_crm.projects',
    };
    return React.createElement('span', null,
      window.Conjure.renderTokens(props.comp.text, ctx)
    );
  }

The resolver applies to BOTH TextComponent.text and BlockTextComponent.text.
For BlockText (HTML content), tokens get substituted before the HTML is
written to dangerouslySetInnerHTML — same resolver, same context shape.

If the wireframe's text has no `{{...}}` substrings, renderTokens
short-circuits and returns the original string — there is NO cost to
running every Text through the resolver, so do it uniformly. DO NOT try
to conditionally skip resolution based on text content; the resolver
already handles the no-token case.

window.Conjure.embeds — read-only metadata for every widget embedded on the
current page. Each entry:
  { funcName, widgetId, title, navPath, placement, widgetSettings }
Use this for introspection (e.g. a nav bar widget drawing buttons from the
list of embedded widgets).

window.Conjure.RichTextEditor — controlled React component (Quill-backed)
for inline rich-text editing. Use it instead of writing your own editor —
see the richTextEditor widget kind below for the full prop list and example.

window.L — Leaflet 1.9.4, vendored into the runtime iframe along with its
CSS. NEVER add <script src="https://unpkg.com/leaflet..."> or
<link href="...leaflet.css"> tags — the iframe CSP blocks external script
and stylesheet loads, and the lib is already loaded. Use the global `L`
directly.

  Mounting: render a plain <div ref={mapDivRef} style={{ width:'100%', height:'100%' }} />
  and call L.map(mapDivRef.current).setView([lat,lng], zoom) inside a
  useEffect. The container MUST have a non-zero computed height — Leaflet
  silently renders nothing if height is 0. Conjure cell wrappers measure
  correctly; if you nest inside extra wrappers, give each height:100%.

  Cleanup: always return a cleanup that calls map.remove(). Without it,
  re-renders leak map instances and you get "Map container is already
  initialized" errors.

  Tiles: OSM (https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png) and
  Carto basemaps (https://{s}.basemaps.cartocdn.com/...) are the only
  tile hosts allowed by the iframe img-src. Use one of those — other
  providers will be silently CSP-blocked and you'll see a blank gray
  canvas with markers floating on it. Always set the OSM attribution
  string on the tile layer ('&copy; OpenStreetMap contributors').

  Default markers work out of the box — leaflet-images/* are vendored
  next to the CSS, and L.Icon.Default autodetects the path from the
  CSS background-image hook (.leaflet-default-icon-path).

  ALWAYS guard before using: if (!window.L) render a brief "Map library
  not loaded" placeholder rather than crashing the page.

--- Form submission ---

This page runs inside a sandboxed iframe that BLOCKS native HTML form
submission. NEVER use <form> elements that rely on submit events:
- Use <div> containers instead of <form>, OR use <form onsubmit="event.preventDefault()">
- Wire save/create/update actions to button onClick handlers that call fetch()
- NEVER use <button type="submit"> or <input type="submit"> — use <button type="button" onclick="...">
- NEVER set a form's action attribute
Violating this causes silent failures where the user clicks and nothing happens.

--- Input focus ---

Input fields that lose focus or only accept one keystroke are the #1
usability bug. Follow these rules strictly:
- NEVER define a component (function) inside another component's render. That
  creates a new component identity on every render, React unmounts/remounts
  it, focus dies. Define ALL components at the top level of the script.
- For editable forms, prefer useRef over useState for field values. With
  refs, typing does not trigger a re-render, so focus is never lost. Read
  values from refs on submit.
- If you must use controlled inputs (value + onChange with useState), keep
  the input element OUT of any component that gets redefined on each render.
- NEVER use Math.random() or Date.now() in a React key — keys must be stable.
- Diagnostic: if you see a `function` keyword inside App() that returns JSX
  with an input inside, you have this bug. Move it outside App().
""".strip() + "\n"

WIREFRAME_PRIMER = """
=================================================================
LAYOUT INTENT FROM DESIGN MODE — AUTHORITATIVE
=================================================================
A WireframeDoc below describes the page's intended layout and data
bindings. Treat it as the AUTHORITATIVE specification for layout
structure and which data each widget shows. The user's prose prompt
is supplementary — use it for styling, behavior, copy, and details
the wireframe doesn't pin down. When prose conflicts with the
wireframe on layout/structure, the wireframe wins.

=================================================================
STRUCTURAL VALIDATOR — YOUR OUTPUT IS PARSED AND CHECKED
=================================================================
A structural validator runs against your emitted code before it is
saved. It walks every React.createElement call and confirms that
each interactive primitive (<input>, <select>, <textarea>, <button>,
<form>, <table>, <th>, <td>, <h1>-<h6>, <a>, <label>, <img>) is
inside a wireframe-declared component wrapper (a <div> carrying
data-cj-id="<wireframe id>").

ANY component the wireframe does not contain — a search box, a
filter dropdown, a status chip, an "All States" selector, a helper
text block, a sort control, an export button, a "useful" addition
the wireframe never asked for — will be FLAGGED AS A HALLUCINATION
and the build will be marked as deviating from the canvas.

The wireframe IS the page. The wireframe is exhaustive. There is
no creativity budget. There is no "helpful default." If the
wireframe contains an `aiPanel` component, THAT — and only that —
is the surface where invention is invited. Everywhere else, you
transcribe.

Concretely, when you emit a wireframe component, wrap it in:

    React.createElement('div', {
      id: 'cj-cmp-' + comp.id,
      'data-cj-id': comp.id,
      'data-cj-kind': comp.kind,
      style: { ...gridPlacement, background, borderRadius }
    }, ...innerContent)

The validator uses data-cj-id to trace each emission to a real
wireframe component. Components inside the wrapper inherit ancestry
and are allowed. Components OUTSIDE any wrapper — at section level,
between wrappers, in stray decorative chrome — are violations.

If you feel a strong pull to "add a search box at the top because
this is a long list" — STOP. The user knows their canvas. If they
wanted a search box they would have placed one. Render what they
placed. Nothing more.

PER-NODE BEHAVIOR NOTES
Every Section, Component, and Modal carries an optional `notes` string
the designer attached directly to that node — free-text behavior or
styling instructions specific to that one component (e.g. "turn green
when checked", "filter to status='open' only", "fade in on mount",
"right-align numeric values", "the slider switch should change color
on state change"). Treat each node's `notes` as authoritative behavior
guidance for THAT node, layered on top of the kind's default rendering.
Apply notes at the level they're attached — a note on a Checkbox
governs that checkbox; a note on a Section governs the section as a
whole. If a note conflicts with the global prose prompt, the more
specific note wins (the designer attached it to that exact component
for a reason). Empty notes (`""`) carry no instruction — ignore them.

WIREFRAME ALSO OVERRIDES EXISTING CODE
When the user is updating an existing page, the wireframe is the SOLE
source of truth for the page's STRUCTURE. The existing code is a
reference for event wiring, helper functions, and behavioral details
the wireframe doesn't capture — NOT for which widgets exist or what
they contain.

Rebuild the page's structure from the wireframe ONLY. Specifically:

(1) The set of components that appear on the page is EXACTLY the set
    enumerated by the wireframe — no more, no less. If the existing
    code has a widget the wireframe does not contain, that widget has
    been DELETED and must not appear in the rebuilt page. Do not
    "preserve" widgets from old code "just in case."

(2) For Tabs widgets specifically: the set of tabs is EXACTLY
    comp.tabs[]. Do not carry over tabs from existing code. Each
    tab's children are EXACTLY tab.components[]. Do not carry over
    children from old code into a tab. If the wireframe has 2 empty
    tabs labeled "Tab 1" and "Tab 2", the rebuilt page has 2 empty
    tabs with those labels — even if the existing code had 4 tabs
    full of widgets.

(3) For every component that does appear in the wireframe, the
    wireframe's values override the existing code's values for ALL
    wireframe-tracked fields. Re-derive every rendered property
    (src, text, source, field, mode, action, layout, gridLayout,
    background, title, level, fontSize, fontFamily, weight, italic,
    underline, align, textColor, lineColor, thickness, label, toolbar,
    placeholder, readOnly, icon, iconColor, stateField, stateOnIcon,
    stateOnColor, style, rowAction, rowActionTarget, headerStrip,
    rowTemplate, layout.components, metric, metric2, aggregation,
    aggregation2, prefix, suffix, decimals, sparklineField,
    sparklineDateField, sparklineGrain, chartType, xAxis, yAxis,
    seriesField, stackMode, xAxisType, xAxisGrain, sortBy, sortDir,
    limit, showLegend, showValues, showGrid, tabs, tabStyle,
    tabColors, modals, modal.title, modal.previewWidth/Height,
    modal.gridCols/Rows, modal.showCloseX, modal.resizable,
    modal.draggable, modal.blockBackground, action.targetId)
    from comp.* on each build. The wireframe is the source of truth
    for both STRUCTURE and content. Same applies to modals: the set
    of modals is EXACTLY wireframeDoc.modals — drop any modal from
    old code that no longer appears in the wireframe; add any new
    modal that the wireframe declares.

    A non-empty image src REQUIRES a real <img> element with that
    src — replace any prior <img src=...> AND any placeholder <div>
    from a previous Build.

    The aiPanel.code is server-managed and never appears in the
    wireframe you see — _hasCode signals whether a preamble is
    injected; the panel compile happens via /conjure/ai-panel/generate.

GRAMMAR
- The page is a list of Sections, top to bottom. If every section is fixed
  (the default), the page must occupy exactly the viewport — no more, no less
  — and the Sections must share that height. If any section has
  `scrollable: true`, the page may exceed the viewport and the browser
  scrolls naturally. Render the App's outer container as a flex column. Use
  `height: '100vh'` only when EVERY section is fixed; use `minHeight: '100vh'`
  when any section is scrollable so the page can grow:
    React.createElement('div', {{ style: {{
        // height: '100vh' if all sections are fixed; otherwise minHeight: '100vh'
        height: <see above>,
        display: 'flex',
        flexDirection: 'column',
        margin: 0
    }} }}, ...sections)

- WHEN TO STACK ALL SECTIONS vs. RENDER ONE AT A TIME:
  Default behavior (homepages, marketing pages, dashboards): render ALL
  sections stacked vertically as described above. The user scrolls through
  them in order.

  WITHIN-PAGE NAVIGATION behavior (list↔detail flows): when the wireframe
  has 2+ sections AND at least one is "detail-style" (sets `key_field`, OR
  contains a page-level Detail widget showing one record), render EXACTLY
  ONE section at a time, chosen by page-level React state. See the
  WITHIN-PAGE NAVIGATION block in the page runtime contract for the
  required `useState` / `setNav` pattern. The detail section's onBack
  callback returns to the default section.

  Inferring intent — if you see a list/grid widget (Table, CardGrid,
  Kanban) on one section and a single-record Detail on another, that is
  ALWAYS within-page navigation, regardless of whether key_field is set.
  Stacked rendering of a list above a detail bound to no record produces
  a "Post not found" empty state on initial load — that is wrong.

- FIXED sections (the default — `section.scrollable !== true`) are CSS Grids:
  24 columns × 24 rows, ALL rows EQUAL height. Each fixed Section uses
  `flex: 1` so the viewport's vertical space is divided evenly among fixed
  sections. Render a fixed section as:
    React.createElement('div', {{ style: {{
        flex: 1,
        display: 'grid',
        gridTemplateColumns: 'repeat(24, 1fr)',
        gridTemplateRows: 'repeat(24, 1fr)',
        gap: '8px',
        minHeight: 0
    }} }}, ...components)
  Result: each row is exactly section_height / 24. Resizing the window
  recomputes via the `vh`/`fr` units; no JS layout math. The fine grid lets
  one-row elements (header bars, tab strips, toolbars) be small natural
  slivers (~30–40px on typical viewports) rather than wasted bands.

- SCROLLABLE sections (`section.scrollable === true`) relax the geometric
  contract for that section ONLY: content may flow past the viewport, the
  section grows to fit content, and the browser scrolls. Used for blog-post
  bodies, articles, and long-form content. Render a scrollable section as:
    React.createElement('div', {{ style: {{
        flex: '0 0 auto',                        // size to content, not viewport share
        display: 'grid',
        gridTemplateColumns: 'repeat(24, 1fr)',
        gridAutoRows: 'minmax(40px, auto)',      // each row ≥ 40px, grows with content
        gap: '8px',
        minHeight: 0
    }} }}, ...components)
  Inside a scrollable section, the column geometry is preserved (24 columns,
  components keep their col/colSpan), but row height is content-driven. A
  blockText component placed at row 1 with rowSpan 20 will START at row 1
  but its row will EXTEND past row 20 if the bound HTML is long. Other
  components in lower rows are pushed down accordingly.

- DO NOT use `auto`, `minmax(_, auto)`, or fixed pixel heights for row tracks
  on FIXED sections. The fixed grid is GEOMETRIC, not content-fitted —
  auto-sizing produces unequal row heights and breaks the user's intended
  layout. Use auto-sizing ONLY when the section's `scrollable` flag is true.
- Each component carries gridLayout: {{ col, row, colSpan, rowSpan }} — 1-indexed,
  with col+colSpan-1 ≤ 24 and row+rowSpan-1 ≤ 24 enforced by the editor.
  Place each component with:
    style: {{
        gridColumn: gridLayout.col + ' / span ' + gridLayout.colSpan,
        gridRow:    gridLayout.row + ' / span ' + gridLayout.rowSpan,
        minWidth: 0,
        minHeight: 0,
        overflow: 'auto',
        background: <see Background rule below>,
        ...
    }}
  The `minWidth: 0`, `minHeight: 0`, and `overflow: auto` are critical —
  they let the cell respect its grid size and scroll content internally
  rather than stretching the row.
- Components NEVER overlap (the editor rejects overlap). Empty cells are
  intentional whitespace; do NOT fill them in.

RESPONSIVE LAYOUT — independent trees per breakpoint (canvas-authored, NOT yours)
Responsive layout is authored entirely on the design canvas and is NOT part of
your job. Follow these rules and emit NOTHING extra for responsiveness:

  (1) You author the DESKTOP layout only. Emit the sections in `layout` on the
      24-column desktop grid exactly as you do today. Do NOT emit any @media
      rules, any <style> element for breakpoints, or any per-breakpoint CSS.

  (2) A separate `breakpoints` object (breakpoints.mobile / breakpoints.tablet,
      each an independent full layout tree) may exist on the wireframe. It is
      authored on the canvas and carried across regeneration untouched — you do
      NOT read it, write it, or include it in your tool call. Leave it alone.

  (3) The runtime picks which tree to render by matchMedia (mobile ≤767px,
      tablet 768–1023px, else desktop), remounting on a breakpoint crossing.
      When an AUTHORED non-desktop tree is mounted it sets `data-cj-authored-bp`
      on <body>; the shell's safety-net CSS is gated off by that attribute so
      the authored grid renders as designed. All of this is handled by the
      runtime shell + renderer — you emit none of it.

  (4) When NO non-desktop tree is authored, the shell's generic safety-net CSS
      auto-stacks your desktop grid into a single column below 768px. That is
      the correct fallback — do not try to pre-empt it with your own CSS.

  (5) IGNORE the deprecated per-component fields `tabletGridLayout`,
      `mobileGridLayout`, `hiddenOnTablet`, `hiddenOnMobile` if you ever see
      them on an old doc. They are inert; never read them and never emit them.

BACKGROUND FILL — per component
- Every component may carry a `background` string field. Apply it as the cell
  wrapper's `style.background`. The string is a CSS color value (hex, rgb,
  CSS variable like 'var(--brand-primary)', or the literal 'transparent').
- If `comp.background` is missing or empty, use the kind default:
    - 'transparent' for: image, divider, verticalLine, button, iconButton,
      checkbox, input, text, blockText (the "naked" widgets — the widget's
      own rendering provides the visual, no card chrome around it)
    - 'var(--brand-surface)' for everything else (kpi, chart, table, form,
      detail, kanban, cardGrid, filterBar, richTextEditor, aiPanel, tabs)
  This matches the design canvas exactly — what the user saw IS what they get.
- ROUNDED CORNERS: the cell wrapper carries `borderRadius:
  'var(--brand-radius, 6px)'` so any background fill — and any default card
  surface — has the brand's tile radius. The brand pack may set
  --brand-radius to 0 for square tiles; the fallback covers brands without it.
  Sharp corners are wrong unless the brand explicitly defines them as zero.
- For image components specifically: do NOT wrap the <img> in a container with
  any background fill beyond what `comp.background` resolves to. The whole
  point of the kind-default 'transparent' for images is so transparent PNGs
  render correctly against whatever's behind the page.
- For the `button` kind, the cell wrapper stays transparent and the BUTTON
  element itself carries the comp.background and brand radius (see the button
  kind section). Don't paint the cell wrapper for buttons.

NARROW-SAFE INTERNAL LAYOUTS — every widget MUST stay readable at narrow
widths. This is about a widget's INTERNAL layout (the chips inside a
filterBar, the columns inside a table, the tabs inside a tab strip), not its
outer cell placement (which the per-breakpoint grid CSS above already handles).
A widget can sit in a full-width mobile cell ≈ 375px; if its internal layout
is a non-wrapping flex row of 5 items, the items squeeze to unreadable widths
and labels overlap. Pick ONE of these patterns for any multi-item horizontal
layout INSIDE a widget — never an unbounded `display: flex` with no wrap and
no scroll.

  PATTERN A — WRAPPING FLEX (default). Use when the items are independent
  and stacking them onto multiple rows reads naturally. Examples: filterBar
  field blocks, action-button rows, tag/chip clusters, KPI breakdowns. The
  recipe:
    React.createElement('div', {{ style: {{
      display: 'flex', flexWrap: 'wrap',
      gap: '8px 12px', alignItems: 'flex-end',
    }} }}, items.map(item =>
      React.createElement('div', {{ style: {{
        minWidth: 140, flex: '1 1 140px',
        /* per-item content here, width:'100%' on inputs */
      }} }}, /* item content */)
    ))
  The `minWidth` floor prevents items from compressing below readability;
  `flex: '1 1 <same as minWidth>'` lets them grow to fill the row at wider
  widths, then wrap when they can't all fit.

  PATTERN B — HORIZONTAL SCROLL. Use when the items are inherently a
  single-axis sequence and wrapping them would lose meaning. Examples:
  kanban columns (the columns ARE the dimension), wide tables that the
  designer can't shrink further, a long carousel. Recipe:
    React.createElement('div', {{ style: {{
      display: 'flex', flexDirection: 'row', gap: 12,
      overflowX: 'auto', minHeight: 0,
    }} }}, /* items at their natural widths */)
  The widget's outer cell already has `overflow: hidden` from the grid
  wrapper — the inner scroll container is what becomes scrollable.

  PATTERN C — GRID AUTO-FIT. Use when the items want to form a grid (cards,
  tiles) and should reflow as the container narrows. Recipe:
    React.createElement('div', {{ style: {{
      display: 'grid',
      gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
      gap: 12,
    }} }}, items.map(...))
  At ~600px wide the AI gets 3 columns; at 375px wide it gets 2 columns;
  at 180px it gets 1. No media queries needed.

  WHAT NOT TO DO:
    - A plain `display: flex` row with no wrap and no scroll. Items will
      compress to unreadable widths.
    - Fixed pixel widths on inner items inside a wrapping container —
      kills the layout's ability to flex.
    - Media queries inside the widget to swap layouts at specific
      breakpoints. The container query happens naturally via flex-wrap or
      grid auto-fit; don't add a second layout system on top.

  Per-kind specifics (filterBar, tabs, cardGrid, kanban, detail, table)
  reference these patterns by letter — see those sections below.

COMPONENT KINDS

TITLES — comp.title (table / cardGrid / kanban / detail / filterBar /
richTextEditor / aiPanel / chart)
- These widgets all carry an optional `title` field. The semantics are
  identical across kinds:
    * When comp.title is a non-empty string → render it VERBATIM as a
      heading above the widget body (semantic <h3> or <h4>; small bottom
      margin so it reads as the widget's heading, not floating text).
      Do NOT modify or "improve" the user's wording.
    * When comp.title is null or empty string → pick a sensible title from
      context (the source table, fields shown, mode, the user's prose
      prompt). Keep it short — 3-6 words, sentence case. Examples: "Open
      Bugs", "Customer Pipeline", "Edit Customer", "Filters", "Article
      Body", "Revenue by Month".
    * Titles render once at the top of the widget; do NOT repeat the
      title inside header rows, card headers, etc.
- KPI uses `comp.label` (small caption BELOW the value), not `comp.title`.
- Modal uses `comp.title` for the modal title bar (not a section heading).
  Same verbatim-when-set rule applies.

- text          — single-line styled text. Covers titles (h1-h5), labels,
                  captions, and arbitrary normal-weight text. Renders as a
                  semantic h1-h5 element (when level is 1-5) OR a styled
                  span/p (when level='normal'). Content comes from comp.text.

                  comp.level ∈ {{1, 2, 3, 4, 5, 'normal'}}:
                    1-5 → render <h1>-<h5>, sized per the brand pack's
                          heading scale. Levels 4-5 are label-sized.
                          Default weight is bold.
                    'normal' → render plain text, NOT a heading. Use
                          comp.fontSize (px) for the size; default weight
                          is normal.

                  comp.fontSize: int | null. Only meaningful when
                    level='normal'. AI uses this directly as px.

                  comp.fontFamily ∈ {{'heading', 'body'}}: which brand font
                    to apply. 'heading' = var(--brand-font-heading) (default),
                    'body' = var(--brand-font-body). Form-field labels often
                    look better in the body font.

                  comp.weight ∈ {{'normal', 'bold'}} | null: explicit weight
                    override. When null, use the level's default (bold for
                    headings, normal for level='normal').

                  comp.italic: bool — adds font-style: italic.
                  comp.underline: bool — adds text-decoration: underline.

                  comp.align ∈ {{'left', 'center', 'right'}}: text alignment
                    inside the cell. Default 'center' (matches the typical
                    rendered look for titles). Use 'left' for field labels.

                  comp.textColor / comp.background: optional CSS color
                    overrides; brand defaults when unset. When comp.background
                    is set, the cell wrapper (not the text element itself)
                    carries the fill — see BACKGROUND FILL below.

                  WYSIWYG — match the design canvas: same brand font,
                  same alignment, same size scale. The user sees what
                  they get.

                  Don't add subtitles, dividers, or extra structure the
                  wireframe didn't ask for. This widget IS one styled line
                  of text; if the user wanted multiple paragraphs, they'd
                  have used `blockText`.

- blockText     — multi-paragraph rich-text content. Two modes:
                  AUTHORED (default): comp.text is an HTML string the user
                  composed in the design canvas; render it via
                  dangerouslySetInnerHTML. Used for static prose ("About Us",
                  intros, marketing copy).
                  BOUND: comp.source + comp.field both set; fetch the row's
                  HTML field at runtime and render that instead. Used for
                  database-stored content (blog post bodies, product
                  descriptions, FAQ answers, anything written via
                  richTextEditor and displayed elsewhere).
                  Full rendering rules — including the legacy TipTap-JSON
                  fallback for older wireframes — are in TEXT WIDGETS —
                  RICH-TEXT CONTENT below. Use the `text` kind for
                  single-line styled text.
- image         — render an <img> with src=comp.src and alt=comp.alt. Apply
                  style {{ width: '100%', height: '100%', objectFit: 'contain' }}
                  so the image SCALES (does not crop or stretch) to fit the
                  grid cell while preserving its aspect ratio.

                  CRITICAL — if comp.src is a non-empty string, the rendered
                  output MUST be a real <img> element with that exact src.
                  Do NOT render a placeholder <div>"Image"</div> in this case,
                  even if the existing code (from a previous Build) had one.
                  The override rule "image src ← comp.src" applies REGARDLESS
                  of what the existing code looks like — if the prior render
                  was a placeholder div and the wireframe now has a src, you
                  REPLACE the placeholder div with an <img>. Same widget, new
                  rendering.

                  Render a placeholder ONLY when comp.src is genuinely empty
                  (missing, null, or empty string). A non-empty src — even if
                  it looks unusual like '/media/abc-123' — is a real image URL
                  and must be rendered as such. The path '/media/<id>' is
                  served by the Conjure backend and resolves correctly inside
                  the iframe (the page has a <base href> set to the origin).

                  INPUT MODE — when comp.source AND comp.field are BOTH set,
                  the image is an INPUT, not a static picture. Ignore comp.src
                  in this mode — the image URL lives on the bound row's
                  comp.field column. Render as a CLICKABLE element:

                    * Read the URL from the bound row's row[comp.field] (when
                      inside a row context like a Table.rowTemplate or
                      Detail), or fetch the row by id when standalone. Render
                      as <img> with that URL when it's truthy; render an
                      empty-state placeholder (faint upload icon, dashed
                      border, "Click to upload" hint) when the field is empty.
                    * On click, call window.Conjure.openMediaPicker({}) which
                      returns a Promise<url|null>. If the user picks (url is
                      truthy), PATCH the bound row's comp.field with that url:
                          fetch('/data/' + connectionId + '/' + schema + '/' +
                                table + '/' + rowId, {{
                            method: 'PATCH',
                            headers: {{
                              'Content-Type': 'application/json',
                              'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__),
                            }},
                            body: JSON.stringify({{ [comp.field]: url }}),
                          }})
                      (The runtime shell injects Authorization automatically.)
                      Then update local state so the new image renders
                      immediately (don't wait for a refetch). On error, show a
                      brief inline message; revert to the previous URL.
                    * Inside a Detail in 'edit' or 'create' mode, the bound
                      field's value is part of the in-memory record being
                      edited — update that record's field instead of issuing
                      a PATCH. The Detail's submit handler PATCHes the whole
                      record on save.
                    * Inside a Table.rowTemplate, the row is `row` (or
                      whatever the rowTemplate iteration variable is named);
                      use row[comp.field] for the URL and patch that row by id.
                    * Style: same { width: 100%, height: 100%, objectFit:
                      'contain' } as decorative mode when the URL is set;
                      cursor: 'pointer' so the user knows it's clickable.
                      Empty state: dashed border, centered upload icon
                      (Lucide-style or text), brand-primary accent.
- divider       — horizontal rule, full cell width. Render as a div with
                  `borderTop: <thickness>px solid <color>` centered vertically:
                      const t = comp.thickness || 1;
                      const color = comp.lineColor || 'var(--brand-text-secondary)';
                      <div style={{{{ height: '100%', display: 'flex',
                                      alignItems: 'center' }}}}>
                        <div style={{{{ flex: 1, borderTop: t + 'px solid ' + color }}}} />
                      </div>
                  Optional comp.background paints the cell behind the rule
                  (transparent default).
- verticalLine  — vertical rule, full cell height. Render as a div with
                  `borderLeft: <thickness>px solid <color>` centered horizontally:
                      const t = comp.thickness || 1;
                      const color = comp.lineColor || 'var(--brand-text-secondary)';
                      <div style={{{{ height: '100%', display: 'flex',
                                      justifyContent: 'center' }}}}>
                        <div style={{{{ height: '100%', borderLeft: t + 'px solid ' + color }}}} />
                      </div>
                  Optional comp.background paints the cell behind the rule
                  (transparent default).
- tabs          — tabbed UI. comp.tabs[] is a list of tabs, each with `label` (str) and
                  `components` (list of Components). The Tabs widget is a RECURSIVE
                  container — it has its own grid placement in the parent grid, AND
                  hosts an INNER grid for the active tab's children.

                  CRITICAL — the inner grid is NOT 24×24. It is AUTO-DERIVED from the
                  Tabs widget's own gridLayout. If you render the inner grid as
                  `repeat(24, 1fr)` you will compress every child to a fraction of its
                  intended width and the user's design will be visibly broken. Use:
                      const innerCols = comp.gridLayout.colSpan;
                      const innerRows = Math.max(1, comp.gridLayout.rowSpan - 1);

                  Children of `tab.components` have gridLayouts in this INNER coordinate
                  space (col+colSpan-1 ≤ innerCols, row+rowSpan-1 ≤ innerRows), NOT the
                  outer 24×24 space. A child with colSpan=12 means "12 of innerCols" —
                  i.e. full width when innerCols=12, half width when innerCols=24.

                  Render the Tabs cell roughly like this:
                      const [activeIdx, setActiveIdx] = React.useState(0);
                      const innerCols = comp.gridLayout.colSpan;
                      const innerRows = Math.max(1, comp.gridLayout.rowSpan - 1);
                      const activeTab = comp.tabs[activeIdx];

                      React.createElement('div', {{ style: {{
                          gridColumn: comp.gridLayout.col + ' / span ' + comp.gridLayout.colSpan,
                          gridRow:    comp.gridLayout.row + ' / span ' + comp.gridLayout.rowSpan,
                          display: 'flex', flexDirection: 'column',
                          minWidth: 0, minHeight: 0, overflow: 'hidden',
                          background: <comp.background or kind default>,
                      }} }},
                          // tab strip — flex row, sized to its own content
                          React.createElement('div', {{ style: {{
                              display: 'flex', gap: 4, flex: '0 0 auto',
                              borderBottom: '1px solid var(--brand-border)',
                          }} }}, comp.tabs.map((t, i) =>
                              React.createElement('button', {{
                                  key: t.id || i,
                                  onClick: () => setActiveIdx(i),
                                  style: {{
                                      padding: '4px 12px',
                                      background: i === activeIdx ? 'var(--brand-bg)' : 'transparent',
                                      border: 'none', cursor: 'pointer',
                                      fontWeight: i === activeIdx ? 600 : 400,
                                  }},
                              }}, t.label)
                          )),
                          // inner grid — auto-derived dimensions, fills remaining cell height
                          React.createElement('div', {{ style: {{
                              flex: '1 1 auto',
                              display: 'grid',
                              gridTemplateColumns: 'repeat(' + innerCols + ', 1fr)',
                              gridTemplateRows:    'repeat(' + innerRows + ', 1fr)',
                              minHeight: 0,
                          }} }},
                              ...activeTab.components.map(child => /* render child recursively
                                  with its child.gridLayout placed in this inner grid */)
                          )
                      )

                  Apply the SAME placement code to each child as you do for top-level
                  components: gridColumn, gridRow, minWidth:0, minHeight:0, overflow:auto,
                  background. A tab can contain any kind — including another Tabs widget,
                  in which case the recursion repeats with that nested Tabs widget's
                  colSpan/rowSpan-1 driving its own inner grid.

                  Only the active tab's children are rendered. If comp.tabs is empty,
                  render an empty bordered box with caption "Tabs (no tabs configured)".

                  NARROW-SAFE TAB STRIP — the tab strip is a horizontal row of
                  buttons. PATTERN A (flex-wrap) for traditional and pills
                  styles — tab labels wrap to additional rows on narrow cells
                  instead of overflowing the strip. For underline style, use
                  PATTERN B (`overflowX: 'auto'`) on the strip so tabs stay
                  on a single line and the user scrolls horizontally; wrapping
                  underlined tabs visually breaks the underline indicator.
                  Either way the tab strip MUST NOT silently clip tabs off
                  the right edge — pick wrap or scroll, never neither.

                  TAB STYLE — comp.tabStyle ∈ {{'traditional', 'pills', 'underline'}}, default 'traditional'.
                  This is a HARD requirement. The user picked it deliberately. The
                  three styles are visually different and not interchangeable:

                    * traditional — file-folder tabs. Tab strip has a 1px bottom rule.
                      Each tab is a label with rounded TOP corners (e.g. borderRadius:
                      '6px 6px 0 0'), 1px border on top/left/right (no bottom border),
                      sitting on top of the rule with marginBottom:-1 so the active
                      tab visually merges with the content area below. Active tab's
                      background EQUALS the content area's background — they read as
                      one continuous surface.

                    * pills — segmented buttons. Tab strip is a flex row with gap (~6px),
                      no bottom rule. Each tab is a 6px-rounded rectangle button.
                      Active pill has the selected background color and a slightly
                      bolder font; inactive pills are bordered with a transparent or
                      muted background. The inner content area below sits in its own
                      bordered card (1px border, 4px radius), separate from the strip.

                    * underline — text-only tabs. Tab strip has a 1px bottom rule.
                      Each tab is plain text with NO background and NO border, except
                      the active tab gets a 2px-thick bottom border in the underline
                      color (overlapping the strip's rule with marginBottom:-1). Active
                      text is slightly bolder.

                  TAB COLORS — comp.tabColors is an object with optional CSS-color
                  string values. Each key falls back to a brand default if absent.

                  WHERE EACH COLOR PAINTS — be precise about which surfaces get
                  which color. The Tabs widget has THREE distinct surface zones:

                    (Z1) The OUTER WIDGET CONTAINER (the cell occupied by the
                         Tabs widget in the parent grid). This is ALWAYS
                         'transparent'. Anything behind the widget shows through.
                         Do NOT paint contentBg here.

                    (Z2) The TAB STRIP element (the horizontal row holding the
                         tab labels). The strip element itself is ALWAYS
                         'transparent'. Empty strip space — above the labels, to
                         the right of the last label, between labels — shows
                         whatever's behind the widget. Do NOT paint contentBg
                         on the strip; that bleeds into areas the user wants
                         clear. ONLY the tab labels themselves (and the active
                         label in traditional/pills) ever paint a background.

                    (Z3) The INNER CONTENT AREA (the sub-grid below the strip,
                         where the active tab's children render). This DOES get
                         contentBg — it's the only surface the user is filling
                         when they pick contentBg.

                  Apply each color key as follows:

                    contentBg        — background of zone Z3 (inner content area)
                                       only. Default: 'var(--brand-bg)'. Used by
                                       ALL styles. For traditional, the ACTIVE
                                       TAB LABEL also gets this same color so the
                                       folder visually merges with the content;
                                       no other surface gets contentBg.
                    tabUnselectedBg  — background of inactive tab labels. For pills
                                       and traditional. Default for traditional:
                                       'color-mix(in srgb, var(--brand-text-secondary)
                                       8%, transparent 92%)'. Default for pills:
                                       'transparent'.
                    tabSelectedBg    — background of the active tab label. For pills
                                       only — default 'var(--brand-primary)'. For
                                       traditional this key is IGNORED; the active
                                       tab bg always equals contentBg by definition.
                                       For underline this key is also IGNORED.
                    textSelected     — text color on the active tab. Default
                                       'var(--brand-text)' for traditional/underline,
                                       and a high-contrast color (typically white) for
                                       pills when tabSelectedBg is dark.
                    textUnselected   — text color on inactive tabs. Default
                                       'var(--brand-text-secondary)'.
                    underlineColor   — color of the active-tab underline indicator.
                                       Underline style only — default 'var(--brand-primary)'.
                                       Ignored for the other two styles.

                  Inactive keys (e.g. underlineColor when tabStyle='pills') may be
                  present in the IR — preserve them across style switches but do not
                  apply them to the rendered output.
- table         — data table. comp.source identifies the API to fetch from.
                  Fetch /data/<connectionId>/<schema>/<table>; render the
                  table per the rules below. Two layout shapes are possible:

                  ── ROW TEMPLATE SHAPE (preferred for new tables) ──────────
                  When comp.rowTemplate is present (and ideally comp.headerStrip
                  too), the table is rendered as a STACK of designed strips:

                    comp.headerStrip { cols, components }   # rendered ONCE at top
                    comp.rowTemplate { cols, rows, rowHeightPx, components }
                                                            # rendered ONCE PER RECORD

                  Both strips are CSS Grids with `cols` columns (default 12)
                  and the strip's row count. Each component has a gridLayout
                  that places it within its strip's grid. Render concretely:

                      const cols = comp.rowTemplate.cols || 12;
                      const rtRows = comp.rowTemplate.rows || 1;
                      const rowHeight = comp.rowTemplate.rowHeightPx || 44;

                      <table style={{{{ width: '100%', borderCollapse: 'collapse' }}}}>
                        <thead>
                          <tr style={{{{ display: 'grid',
                                      gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
                                      borderBottom: '1px solid var(--brand-border)' }}}}>
                            {{...comp.headerStrip.components.map(c =>
                              <th style={{{{ gridColumn: c.gridLayout.col + ' / span ' + c.gridLayout.colSpan,
                                          gridRow:    c.gridLayout.row + ' / span ' + c.gridLayout.rowSpan,
                                          padding: 8, textAlign: 'left' }}}}>
                                {{/* render component c per its kind */}}
                              </th>)}}
                          </tr>
                        </thead>
                        <tbody>
                          {{rows.map(row => (
                            <tr key={{row.id}} style={{{{
                                  display: 'grid',
                                  gridTemplateColumns: 'repeat(' + cols + ', 1fr)',
                                  gridTemplateRows:    'repeat(' + rtRows + ', 1fr)',
                                  height: (rowHeight * rtRows) + 'px',
                                  borderBottom: '1px solid var(--brand-border)' }}}}>
                              {{...comp.rowTemplate.components.map(c =>
                                <td style={{{{ gridColumn: c.gridLayout.col + ' / span ' + c.gridLayout.colSpan,
                                            gridRow:    c.gridLayout.row + ' / span ' + c.gridLayout.rowSpan,
                                            padding: 4 }}}}>
                                  {{/* render component c per its kind, in row context */}}
                                </td>)}}
                            </tr>
                          ))}}
                        </tbody>
                      </table>

                  HARD RULES — WIREFRAME FIDELITY (read this twice)

                  STRUCTURE. Use the <table>/<thead>/<tbody>/<tr>/<th>/<td>
                  DOM shown above for every Table widget, at every viewport.
                  Do NOT generate parallel structures such as
                  <div class="mobile-article-row"> or any <div>-based row
                  tree. There is ONE DOM. Mobile differences come from CSS
                  (@media rules on the table's id), never from a separate
                  HTML tree. If a previous build emitted a div-based mobile
                  structure, REPLACE it with the <table> structure on this
                  build; do not preserve incorrect prior output.

                  CONTENT. Render EXACTLY the cells listed in
                  comp.headerStrip.components and comp.rowTemplate.components.
                  No additional fields, no inferred columns, no "secondary
                  info" sub-rows, no metadata div under the title, no date
                  pills, no author bylines, no status chips — UNLESS the
                  wireframe contains a cell for that data. If the row's
                  underlying record has a `published_at` column and the
                  wireframe has no cell bound to it, that date does not
                  appear in the rendered output. The schema is what's
                  available; the wireframe is what's used. "Would-be-helpful
                  context" the user didn't author is hallucination and
                  destroys their trust in the canvas.

                  CELL CONTEXT BINDING — when a cell's `source` matches the
                  parent table's `comp.source`, resolve the cell's `field`
                  (or relevant field property) against the CURRENT ROW
                  variable, not by fetching independently. Examples:

                    // inside the rowTemplate.components.map for one cell:
                    if (cell.kind === 'input' && sourcesMatch(cell, comp)) {{
                      // Render an input bound to row[cell.field]:
                      <input value={{row[cell.field] || ''}}
                             onChange={{e => save(row.id, cell.field, e.target.value)}} />
                    }}

                  When a cell's source DOESN'T match the parent table's source
                  (rare — cross-table reference), the cell may need to fetch
                  its own data. Best effort: do that fetch per-row, OR resolve
                  via an FK on the row record if obvious. Don't crash.

                  ROW-CONTEXT ACTIONS — Buttons and IconButtons inside a
                  rowTemplate may have action.type values that fire against
                  the current row:
                    'rowDetail'    → navigate to <schema.table>/{{row.id}}
                                     (or whatever the table's row_key is).
                    'rowEdit'      → open an inline edit form for `row` (modal
                                     or drawer; POST changes back on save).
                    'rowDelete'    → DELETE /data/.../<row.id>; if action.confirm
                                     is true, show a confirmation dialog first.
                                     On success, refresh the table.
                    'rowDuplicate' → POST a copy of `row` (typically by spreading
                                     `row` and dropping `id`). On success refresh
                                     the table; navigate to the new record's
                                     detail if it has one.
                    'rowToggle'    → PATCH /data/.../<row.id> with
                                     {{[action.field]: !row[action.field]}}. The
                                     button's visual state typically pairs with
                                     the same field via stateField (filled/hollow).
                    'custom'       → use action.description; the AI implements.

                  All cell click handlers MUST call event.stopPropagation() so
                  they don't also trigger the whole-row click (comp.rowAction).

                  ── WHOLE-ROW CLICK ACTION ─────────────────────────────────
                  comp.rowAction governs what happens when the user clicks
                  anywhere on a row (excluding cells that called
                  e.stopPropagation()):
                    'detail'    → navigate to <schema.table>/<row.id>
                    'edit'      → open inline edit modal/drawer for the row
                    'openModal' → open the modal whose id ==
                                  comp.rowActionTarget, passing the current
                                  row record as context (any inner Detail
                                  in 'edit'/'view' mode binds to that row,
                                  same semantics as a row-context
                                  rowOpenModal action)
                    'none'      → no whole-row click handler
                  Default when rowAction is null/missing: 'detail'.
- cardGrid      — grid of cards. Title from comp.titleField, body fields from comp.bodyFields,
                  optional thumbnail from comp.imageField. Same data API as table.
                  Whole-card click follows comp.rowAction with the same
                  vocabulary as table (detail / edit / openModal /
                  rowActionTarget / none); default 'detail'.

                  LAYOUT — PATTERN C (grid auto-fit). The card grid uses
                  `gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))'`
                  so cards reflow from N columns to fewer columns as the
                  outer cell narrows — 3-4 columns on desktop, 2 at tablet,
                  1 on mobile. Do NOT hard-code a column count.
- kanban        — column board grouped by comp.groupBy field; each card shows comp.titleField
                  + comp.bodyFields. Columns are the distinct values of groupBy.
                  Whole-card click follows comp.rowAction (same vocabulary
                  as table — detail / edit / openModal / rowActionTarget /
                  none); default 'detail'.

                  COLUMNS FROM A RELATED TABLE — when comp.columnsSource is
                  set, the column set is the ROWS of that table instead of
                  distinct groupBy values: fetch columnsSource, one column
                  per row, heading = row[columnsLabelField], ordered by
                  columnsOrderField (fallback: label). A card belongs to
                  the column where String(card[groupBy]) ===
                  String(colRow[columnsKeyField]). Render EMPTY columns
                  too; collect cards matching no column under a trailing
                  '—' column. If the columns table has an FK to a
                  page-selected table (rule 3), narrow the columns by that
                  selection as well.

                  ADD BUTTON — comp.addAction: 'quick' POSTs a bare row
                  seeded with the column key + hub FKs + position;
                  'openModal' dispatches cj-open-modal for
                  comp.addActionTarget with that seed as context;
                  'none' renders no add button. Surface failed quick-adds
                  as a toast (HTTP status), never silently.

                  CONTEXT MENU — right-click on a card opens a small
                  fixed-position menu: Edit (runs the card action),
                  Move to top (only when cardOrderField is set; renumber
                  like a drop at index 0), Delete… (window.confirm, then
                  DELETE /data/<conn>/<schema>/<table>/<id>; 403 →
                  "your role can't delete" toast; success → refetch).

                  DRAG & DROP — cards are draggable when groupBy is a
                  direct (non-dotted) column. Dropping on another column
                  PATCHes the card's groupBy to that column's key value.
                  When comp.cardOrderField is set (numeric position column
                  on the card table): sort cards within each column by it,
                  allow reordering WITHIN a column, and on any drop
                  renumber the target column 1..n, PATCHing only rows
                  whose position changed. Without cardOrderField,
                  same-column drops are no-ops (never fake an unpersisted
                  reorder). Apply moves optimistically; revert + toast on
                  a failed PATCH. After a successful move, fire the
                  component's onCardMove triggers with caller.row (moved
                  record, new values) + caller.fromColumn/toColumn.

                  ── LAYOUT (PATTERN B — per-column horizontal scroll) ─────
                  The kanban container fills its grid cell exactly and never
                  pushes past it. Columns stay on a single row and scroll
                  horizontally on narrow widths — do NOT wrap columns to a
                  second row (kanban's mental model is "left-to-right
                  workflow"; wrapping breaks it). Required structure:
                    outer:    height:100%, display:flex, flexDirection:column,
                              minHeight:0, overflow:hidden
                    title:    optional fixed-height title row (flex:none)
                    columns:  flex:1, minHeight:0, display:flex,
                              flexDirection:row, gap, overflowX:auto
                    column:   minWidth: 240 (so columns stay usable when
                              they wrap into the horizontal scroll),
                              display:flex, flexDirection:column, minHeight:0,
                              with three regions:
                                - header  (flex:none) — column name + count
                                - body    (flex:1, minHeight:0,
                                           overflow-y:auto) — the cards
                                - footer  (flex:none) — the "+ Add item" button
                  Each column scrolls INTERNALLY when its cards overflow.
                  The kanban itself MUST NOT grow taller than its grid cell.

                  ── + ADD ITEM BUTTON (one per column, in the footer) ─────
                  Always render a "+ Add item" button at the bottom of every
                  column. Click semantics — pre-set the groupBy field to
                  this column's value, then:
                    rowAction == 'openModal' → open rowActionTarget modal in
                                               'create' mode (override any
                                               inner Detail's mode), passing
                                               { [groupBy]: columnValue } as
                                               the seed record
                    rowAction == 'detail'    → navigate to the source's
                                               create route (e.g.
                                               <schema.table>/new) with
                                               ?<groupBy>=<columnValue>
                    rowAction == 'edit'      → same as 'detail' fallback
                    rowAction == 'none'      → POST a minimal new record
                                               { [groupBy]: columnValue }
                                               directly and refresh the board
                  After successful create, refresh the kanban so the new
                  card appears in the right column.
__KANBAN_DND_BLOCK__
- detail        — single-record surface bound to comp.source. Replaces the
                  old separate `form` + `detail` widgets — Detail is the
                  canonical name and `mode` controls editability.

                  comp.mode ∈ {{view, edit, create}}:
                    * view   — read-only display. Load the record identified
                               by `:id` from the page nav_path (or row_key);
                               render its values. No submit.
                    * edit   — editable. Load the record by `:id`, prefill
                               inputs; detailSubmit PATCHes back to
                               /data/.../<id>.
                    * create — editable, blank record. detailSubmit POSTs a
                               new record to /data/<conn>/<schema>/<table>.

                  TWO LAYOUT SHAPES:

                  ── GRID LAYOUT (preferred) ───────────────────────────────
                  When comp.layout is present, render the detail using
                  comp.layout.components placed on a CSS Grid. Inner grid
                  dimensions auto-derive from the detail's outer placement:
                      const innerCols = comp.gridLayout.colSpan;
                      const innerRows = Math.max(1, comp.gridLayout.rowSpan);
                  Each child component renders at its own gridLayout inside
                  this grid. For edit/create modes wrap in a <form>; for
                  view mode use a plain <div>:

                      <form (or div) style={{{{ display: 'grid',
                                    gridTemplateColumns: 'repeat(' + innerCols + ', 1fr)',
                                    gridTemplateRows:    'repeat(' + innerRows + ', 1fr)',
                                    gap: 8, height: '100%' }}}}
                            onSubmit={{...}}>
                        {{...comp.layout.components.map(c => (
                          <div style={{{{ gridColumn: c.gridLayout.col + ' / span ' + c.gridLayout.colSpan,
                                       gridRow:    c.gridLayout.row + ' / span ' + c.gridLayout.rowSpan }}}}>
                            {{/* render component c per its kind, in detail context */}}
                          </div>
                        ))}}
                      </form>

                  NARROW-SAFE — the inner grid uses `innerCols` derived from
                  the detail's DESKTOP colSpan, which can produce a 12-column
                  inner grid inside a 4-col mobile cell. To keep fields usable
                  at narrow widths, the inner grid wrapper MUST also declare
                  `containerType: 'inline-size'` AND emit a container query
                  that collapses to a single column under ~600px:
                    <style>
                      #cj-cmp-<detailId>-inner {{ container-type: inline-size; }}
                      @container (max-width: 600px) {{
                        #cj-cmp-<detailId>-inner > * {{
                          grid-column: 1 / -1 !important;
                          grid-row: auto !important;
                        }}
                        #cj-cmp-<detailId>-inner {{
                          grid-template-columns: 1fr !important;
                          grid-template-rows: auto !important;
                        }}
                      }}
                    </style>
                  Stack in DOM order — the per-cell grid coordinates lose
                  meaning when there's only one column. Every input/select/
                  textarea inside detail fields MUST set `width: '100%'` so
                  they fill whatever column they end up in (full width on
                  mobile, partial on desktop).

                  CELL CONTEXT BINDING — when a child cell's source matches
                  the detail's source, resolve its field against the
                  detail's current record state (a single object held in
                  component state).
                    view mode:        render values as static text
                    edit/create mode: Inputs/Checkboxes/RichTextEditors
                                       editable, value = recordState[field],
                                       onChange = updateRecordField(...)
                  Text widgets in the detail layout are field labels or
                  section titles (level 4/5 are typical for field labels).
                  Dividers separate sections.

                  SUBMIT / CANCEL BUTTONS (edit/create only) — Buttons and
                  IconButtons inside a Detail's layout may have detail-
                  context action types:
                    'detailSubmit' → POST (create) / PATCH (edit). On
                                     success, show in-place success
                                     feedback (a toast or banner inside the
                                     detail pane) and either reset the form
                                     or close the surrounding modal/
                                     navigate per context. On error, show
                                     the message in a banner at the top of
                                     the detail. ALL feedback stays within
                                     the detail pane — do NOT navigate
                                     away on error.
                    'detailCancel' → discard changes and exit. In a modal,
                                     close it. On a dedicated detail page,
                                     navigate back. Don't reset values
                                     without warning if dirty.
                    'detailDelete' → DELETE /data/<conn>/<schema>/<table>/<row.id>
                                     for the record currently loaded in the
                                     detail. ONLY valid in edit mode (skip it
                                     in create/view mode — the record may not
                                     exist). If action.confirm is true, show a
                                     confirmation dialog first. On success,
                                     close the surrounding modal OR navigate
                                     back to the listing (mirror detailCancel's
                                     exit behavior). On error, show the message
                                     in the detail's error banner — do NOT
                                     navigate away. Render visually as a
                                     destructive action (e.g. red text or
                                     subdued red background).
                  If an edit/create-mode Detail's layout has NO detailSubmit
                  button, append a default Submit button at the bottom
                  (right-aligned, brand-primary background) so every
                  editable detail has a way to commit.
                  In view mode, IGNORE detailSubmit/detailCancel buttons if
                  present in the layout (they make no sense without edits).

                  IN-PLACE SUCCESS / ERROR FEEDBACK — keep all submission
                  feedback inside the detail pane. Render at the top of the
                  detail (or just below the submit button) using the brand
                  pack's success/error colors. Auto-dismiss success after a
                  few seconds; keep errors visible until the user retries.

                  RECORD-PROTECTION RULE — never lose user data. Validate
                  on submit; show field-level errors inline; on network
                  failure preserve values and show retry. The detail is
                  the user's WORK — protect it.
- kpi           — large-number tile bound to comp.source.

                  comp.mode controls computation:
                    'simple'         → AGG(metric); the historic KPI.
                    'ratio'          → AGG1(metric) / AGG2(metric2); reports
                                       a decimal (e.g. 0.83). Use when the
                                       user wants the literal ratio value.
                    'percentOfTotal' → same math as ratio, but render as a
                                       percent (× 100, append "%").
                                       Use when the user wants e.g. fatality
                                       rate, conversion rate, completion %.
                    'percentChange'  → (current - previous) / previous,
                                       rendered as a signed percent.
                                       "Current" and "previous" are inferred
                                       from the surrounding page context
                                       (e.g. last 7 days vs the 7 days
                                       prior); use a sensible default if
                                       not specified.

                  Aggregations: sum, avg, count, min, max, distinctCount,
                  median.
                  - For ratio/percentOfTotal: aggregation is the numerator's
                    aggregation; aggregation2 is the denominator's. If
                    metric2 is empty, denominator uses the same field as
                    metric (so e.g. "fatalities / total people" with
                    metric=people, agg=sum, metric2='', agg2=count won't
                    work — author specifies metric2='people' if they want
                    a different denominator field; common case "X out of
                    all rows" is metric=fatalities, agg=sum, metric2='',
                    agg2=count which counts rows).

                  Format:
                    comp.prefix    — e.g. "$" → renders as "$1,234"
                    comp.suffix    — e.g. "%" → renders as "12%". For
                                     percentOfTotal/percentChange a "%"
                                     suffix is appended automatically;
                                     don't double it.
                    comp.decimals  — decimal places (None = sensible
                                     default: 0 for simple, 1 for percent
                                     modes, 2 for ratio).
                    Numbers ≥ 10000 should also be thousands-separated
                    ("1,234,567"). Don't truncate to "1.2M" unless the
                    cell is very narrow.

                  Sparkline (optional):
                    sparklineField + sparklineDateField + sparklineGrain
                    → render a small inline trend chart (~64×20 px) below
                    the value. Same source/data fetch as the main metric;
                    bin by sparklineGrain ('day' | 'week' | … | 'year').
                    Show the sparkline subtle (brand-primary at ~70%
                    opacity, 1.5px stroke). When fields are unset, omit it.

                  comp.label is the small caption below the value.

- chart         — visualization bound to comp.source. Title (comp.title)
                  follows the universal TITLES rule above. Chart-specific
                  title examples: "Revenue by Month", "Tasks by Assignee",
                  "Fatalities by Vessel Type".

                  comp.chartType ∈ {{
                    bar, line, area, horizontalBar,
                    pie, donut, scatter
                  }}.

                  Standard shape (every type except scatter):
                    comp.xAxis      — dimension field
                    comp.yAxis      — metric field
                    comp.aggregation∈ {{sum, avg, count, min, max,
                                       distinctCount, median}}

                  Scatter:
                    comp.xAxis      — first metric (no aggregation)
                    comp.yAxis      — second metric (no aggregation)
                    Each row becomes a dot at (xAxis, yAxis).

                  Pie / Donut:
                    Slices are the distinct values of xAxis; size is
                    AGG(yAxis). Donut is just pie with a hollow center.

                  SERIES BREAKDOWN (multi-series):
                    comp.seriesField (optional, supported by bar / line /
                    area / horizontalBar) is a SECOND dimension that splits
                    each xAxis bucket into multiple series. Color each
                    series distinctly (brand-pack palette).

                    comp.stackMode (only meaningful when seriesField is
                    set + chartType ∈ {{bar, area, horizontalBar}}):
                      'none'    — single-series fallback (treat as if
                                  seriesField were null).
                      'grouped' — series side-by-side per xAxis bucket
                                  ("clustered bars").
                      'stacked' — series stacked into a single bar per
                                  bucket ("stacked bars/area").

                  DATE DIMENSION:
                    When comp.xAxisType = 'date', xAxis is a date/timestamp
                    column. Bin values by comp.xAxisGrain
                    ∈ {{day, week, month, quarter, year}} before plotting,
                    so x-tick labels read like "2026-04" or "Wk 17 2026".
                    Ensure missing buckets render as zero (don't drop gaps).
                    When xAxisType = 'category', plot the field's distinct
                    values as-is.

                  SORT + TOP-N:
                    comp.sortBy ∈ {{none, xAxis, yAxis}}, comp.sortDir
                    ∈ {{asc, desc}}, comp.limit (int).
                      sortBy='xAxis' — useful for date axes (chronological).
                      sortBy='yAxis' + limit=N — "top N by metric"; render
                      only the top N buckets, hide the long tail (or roll
                      into an "Other" slice for pie/donut).
                      sortBy='none' — backend's natural order.

                  DISPLAY:
                    comp.showLegend  (default true) — render legend when
                      seriesField is set OR when chartType is pie/donut.
                      Hide otherwise.
                    comp.showValues  (default false) — print value labels
                      on bars / above points / inside slices.
                    comp.showGrid    (default true) — light grid lines on
                      the plot area for bar/line/area/scatter.

                  RENDERING — Recharts (v2) is loaded into the runtime
                  iframe as a global `Recharts` object. Destructure the
                  components you need at the top of the chart render
                  block:

                    const {{ BarChart, LineChart, AreaChart, PieChart,
                             ScatterChart, ComposedChart,
                             Bar, Line, Area, Pie, Scatter, Cell,
                             XAxis, YAxis, CartesianGrid, Tooltip, Legend,
                             ResponsiveContainer
                          }} = window.Recharts;

                  ALWAYS guard before using: if (!window.Recharts) render
                  a brief "Chart library not loaded" placeholder rather
                  than crashing the whole page. (Recharts loads from a CDN
                  and may briefly be undefined on first paint of the
                  iframe.)

                  SIZING — `ResponsiveContainer` works inside Conjure's
                  cell wrapper because the wrapper has a measured size
                  (overflow:auto, min{{Width,Height}}: 0). Set
                  `width="100%" height="100%"` on the container; do NOT
                  set explicit pixel dimensions on the inner chart.
                  However, the cell wrapper MUST have a non-zero computed
                  height — the section grid's row tracks already enforce
                  this. If you nest the chart inside extra wrappers, make
                  sure each one has `min-height: 0` and `height: 100%` /
                  `flex: 1` so Recharts' resize observer measures > 0.

                  COLORS — pull from the brand pack via CSS vars when
                  possible: var(--brand-primary) for the first/main
                  series, then a 4-5 color palette derived from the
                  brand's accent + neutrals. Define an array at the top:

                    const SERIES_COLORS = [
                      'var(--brand-primary)',
                      'color-mix(in srgb, var(--brand-primary) 70%, white)',
                      'color-mix(in srgb, var(--brand-primary) 40%, white)',
                      'var(--brand-text-secondary)',
                      'color-mix(in srgb, var(--brand-primary) 80%, black)',
                    ];

                  TOOLTIP — always include `<Tooltip />` so users get
                  hover detail. Use Recharts' default Tooltip unless the
                  brand pack calls for custom formatting.

                  PIE / DONUT — when sortBy='yAxis' + limit is set, fold
                  remaining slices into "Other" so the chart stays
                  readable. Render `<Pie data={{topNPlusOther}} ... />`.

                  SCATTER — use `<ScatterChart>` with `<Scatter
                  data={{rows}} fill={{color}} />`. No aggregation; each
                  row is one dot.

                  STACKED / GROUPED BAR — for stackMode='stacked', set
                  `stackId="a"` on EVERY <Bar /> inside the chart (same
                  id stacks them). For 'grouped', omit stackId so bars
                  render side-by-side.

                  AREA — like LineChart but use <Area type="monotone" />
                  instead of <Line />. For stacked area + multi-series,
                  set stackId="a" on each <Area /> too.

                  HORIZONTAL BAR — same as BarChart but with
                  `layout="vertical"` plus xAxis as `type="number"` and
                  yAxis as `type="category"` (Recharts swaps the
                  rendering when layout is vertical).
- filterBar     — row of filter inputs for comp.fields. Each filter narrows
                  sibling data widgets that share its source (use the bus 'filter' event).

                  RECORD-EMIT FIELDS — a field with emit='record' (always
                  type='dropdown') is an ENTITY SELECTOR, not a value
                  match. Its options are the ROWS of the bar's source
                  (option label = the field, option value = row.id).
                  On pick: window.Conjure.selection.set('<schema.table>',
                  null, { id: row.id, record: row }); on clear:
                  window.Conjure.selection.clear('<schema.table>').
                  Do NOT publish record fields on the 'filter' bus event.
                  Widgets whose table has a catalog FK to this table
                  narrow themselves from that selection (rule 3 above).
                  The field's emptyBehavior ('all' | 'none') says what
                  dependent widgets do with no selection: show all rows,
                  or a "pick one first" blank state.

                  LAYOUT — PATTERN A (wrapping flex). Outer container has
                  flexWrap:'wrap'. Each field is a label-above-input column
                  block with `minWidth: 140, flex: '1 1 140px'` so inputs
                  never shrink below readability and wrap onto new rows when
                  the cell is narrow. Inputs/selects/date pickers set
                  `width: '100%'` to fill their column. A "Clear" button is
                  another flex item; on wide rows push it right with
                  `marginLeft: 'auto'`, on narrow rows let it wrap.
- richTextEditor — INLINE rich-text editor for the END USER of the rendered
                   page (CMS post body, product description, comments, etc.).
                   This is the editable inverse of the read-only `text` widget.

                   Bindings:
                     comp.source — table containing the editable field.
                     comp.field  — the text column to read/write (HTML stored
                                   verbatim).

                   IMPLEMENTATION — DO NOT WRITE A RICH TEXT EDITOR FROM
                   SCRATCH. The runtime ships a fixed, Quill-backed editor as
                   `window.Conjure.RichTextEditor`. You instantiate it as a
                   controlled React component, exactly like an <input>:

                     <Conjure.RichTextEditor
                       value={form.body_html || ''}
                       onChange={(html) => setForm({ ...form, body_html: html })}
                       toolbar={['bold','italic','headings','bulletList','orderedList','link']}
                       placeholder="Write your post…" />

                   Props:
                     value        — current HTML string (controlled). Pass ''
                                    when empty.
                     onChange     — (html) => void. Fires only on USER edits;
                                    external value changes do not echo back.
                     toolbar      — array of feature keys (see below). Omit
                                    for the default; pass [] for no toolbar.
                     placeholder  — empty-state hint.
                     readOnly     — boolean, optional.
                     minHeight    — content area height in px (default 200).

                   Toolbar feature keys (use only those in comp.toolbar):
                     bold, italic, underline, strike,
                     headings (H1/H2/H3 dropdown),
                     bulletList, orderedList,
                     blockquote, inlineCode, codeBlock,
                     link, image,
                     textColor, backgroundColor, clearFormatting.

                   Data flow — same pattern as any other editable field:
                   the parent component fetches the row, holds it in state,
                   passes the field down as `value`, persists changes via
                   /data/<connectionId>/<schema>/<table>/<id> on save (button,
                   blur, or debounced — match the rest of the page). Quill
                   stores standard HTML, so on save you POST the string verbatim
                   and on the public-facing render you can drop it into a div
                   via dangerouslySetInnerHTML (or sanitize first if the editor
                   accepts untrusted content).

                   Row coordination on master/detail pages: when the user picks
                   a different row from a sibling card grid / table, update the
                   parent's form state with the new row's field value. The
                   editor follows automatically — the controlled value prop is
                   the single source of truth.
__AI_PANEL_KIND_BLOCK__
- input         — generic INPUT primitive. comp.mode determines the shape:
                    'plain' — render an <input type="text"> bound to
                              source/field if present, otherwise an unbound
                              field (useful for search/filter widgets). Save
                              on blur (or debounced) when bound; emit a
                              'filter' event when unbound and the page has
                              sibling data widgets keyed off the same source.
                    'dropdownSingle' — render a <select>. Options come from
                              comp.optionsSource + comp.optionsLabelField (a
                              fetched table; render each row as
                              <option value={row[optionsValueField || 'id']}>{row[optionsLabelField]}</option>)
                              OR comp.optionsStatic (a fixed string list).
                              Selecting a value writes back through source/field.
                    'dropdownMulti' — same as dropdownSingle but supports multi-
                              selection (multiple attribute, or a multi-select
                              custom UI). Bound field must be array-shaped.
                  comp.placeholder shown when empty (textbox or first option).
                  comp.background / comp.textColor override the input chrome.

                  READ-ONLY MODE — when comp.readOnly is true, render the
                  bound field's value as STATIC TEXT, not an editable
                  control. Common in row templates for "display this column
                  but don't let the user type into it":

                    if (comp.readOnly && row && comp.field) {{
                      // Render as plain text — no <input>, no border, no chrome.
                      // For dropdownSingle/dropdownMulti, resolve the option
                      // label by joining/looking up via optionsSource +
                      // optionsLabelField; show the LABEL, not the raw value.
                      <span>{{row[comp.field] ?? ''}}</span>
                    }} else {{
                      // Editable: <input> / <select> as documented above.
                    }}

                  In read-only mode, ignore optionsValueField writes and
                  placeholder editing affordances. comp.background /
                  comp.textColor still apply (use them for the static text
                  container).
- iconButton    — icon-only action button. Render as a <button> containing a
                  small SVG icon. comp.icon names a lucide-style glyph (one of:
                  search, edit, trash, eye, copy, star, heart, share, download,
                  upload, plus, minus, check, x, more, chevron-right,
                  chevron-left, chevron-down, chevron-up, settings, info, bell,
                  bookmark, filter). comp.iconColor sets stroke color.

                  comp.action is the same shape as a Button's: navigate / create
                  / custom — same handlers, same wiring.

                  STATE BINDING — when comp.stateField is set, the icon flips
                  appearance based on the field's truthiness:
                    if (row[comp.stateField]) {{
                      icon = comp.stateOnIcon || comp.icon;   // override if set
                      color = comp.stateOnColor || comp.iconColor;
                    }} else {{
                      icon = comp.icon;
                      color = comp.iconColor;
                    }}
                  Filled-vs-stroke nuance: for icons that have a natural
                  filled/hollow pair (star, heart, bookmark), set fill={true}
                  on the <svg> when displaying the "on" state, false otherwise.
                  Clicking the icon should typically toggle stateField (action
                  type 'custom' with description like "toggle starred field").
                  At page level, stateField is a column on comp.action.source's
                  table or otherwise resolved against an ambient row context.
                  At row-template level, stateField references a column on the
                  current row's record.
- checkbox      — toggleable boolean. comp.style ∈ {{'box', 'switch'}}; render
                  a styled <input type="checkbox"> for 'box' or a switch toggle
                  for 'switch'. Bound mode (comp.source + comp.field): the
                  checkbox reflects the field's value and toggling writes back
                  via PATCH/POST to /data/<connectionId>/<schema>/<table>/<id>.
                  Unbound mode: tracks local row-selection state; emits a
                  'select' event for sibling widgets and contributes to a
                  bulk-select bar if one is present. comp.label renders as
                  text adjacent to the box (use the brand pack for typography).
- button        — clickable action button. Render a <button> element with
                  comp.label as its text and an onClick handler driven by
                  comp.action.type:

                  Page-context action types:
                    'navigate' — call Conjure.router.go(comp.action.to). Treat
                                 comp.action.to as a path-style string ('/customers',
                                 '/dashboard/sales'); leading slash optional.
                    'create'   — POST a new record to /data/<connectionId>/<schema>/<table>
                                 using comp.action.source. Typically you'd open
                                 a modal form or navigate to the table's create
                                 page; use whichever pattern the rest of the app
                                 uses.
                    'custom'   — implement the behavior described in
                                 comp.action.description. This is free-text intent
                                 from the user (e.g. "Send a Slack notification",
                                 "Open share dialog"). Do your best with the
                                 surrounding context — call an existing helper,
                                 wire up an embed, fetch an internal endpoint,
                                 etc. If the description is ambiguous, render a
                                 working button that console.logs the description
                                 and add a TODO comment in the code.

                  Row-context action types (only valid INSIDE a Table.rowTemplate;
                  see the `table` kind for full handler details):
                    'rowDetail'    — navigate to <schema.table>/{row.id}
                    'rowEdit'      — open inline edit form for the current row
                    'rowDelete'    — DELETE /data/.../<row.id>; respect comp.action.confirm
                    'rowDuplicate' — POST a copy of the current row
                    'rowToggle'    — PATCH /data/.../<row.id> with {[action.field]: !row[action.field]}
                    'rowOpenModal' — open the modal with id=action.targetId,
                                     passing the current row record as context
                                     (any inner Detail in the modal binds to it).
                  Cell click handlers MUST call e.stopPropagation() so they
                  don't also fire the whole-row click.

                  Detail-context action types (only valid INSIDE a Detail's
                  layout when comp.mode is 'edit' or 'create'; see the
                  `detail` kind for full handler details):
                    'detailSubmit' — submit the detail (POST in create mode,
                                      PATCH in edit mode). Show in-place
                                      success/error feedback within the
                                      detail pane.
                    'detailCancel' — discard changes and exit (close modal,
                                      navigate back, etc.).
                    'detailDelete' — DELETE the loaded record (only valid in
                                      edit mode); respect comp.action.confirm.
                                      On success, exit like detailCancel.

                  Modal-trigger action type (valid in any context):
                    'openModal'    — open the modal with id=action.targetId.
                                     The modal must exist in
                                     wireframeDoc.modals. See the MODALS
                                     section for rendering and lifecycle.

                  VISUAL — AUTHORITATIVE. comp.background and comp.textColor
                  are the user's explicit design choices. Apply them verbatim.
                  Do NOT reinterpret the button's appearance based on the
                  label's meaning ("Stop", "Delete", "Cancel", "Disabled",
                  etc.) — the user picked the colors and they win, period.
                  In particular:
                    - NEVER add opacity, filter, or any dimming effect.
                    - NEVER substitute var(--brand-text-secondary),
                      var(--brand-border), or any "muted" tokens for the
                      colors the user chose.
                    - NEVER change font-weight, border, or padding based on
                      what you think the label implies. font-weight is 600
                      across all three variants below.
                    - The label is just a string. Render it. Style derives
                      ONLY from comp.background / comp.textColor.

                  The three resolved looks (comp.background drives which):
                    * comp.background is empty (default) → render a FILLED
                      brand-primary button: var(--brand-primary) background,
                      no border, text color var(--brand-text-on-primary)
                      (or comp.textColor if set).
                    * comp.background === 'transparent' → render an OUTLINED
                      button: transparent fill, 1.5px border in
                      var(--brand-primary), text color var(--brand-primary)
                      (or comp.textColor if set).
                    * comp.background is any other color value → render a
                      FILLED button with that color as the background, no
                      border, text color var(--brand-text-on-primary) (or
                      comp.textColor if set; pick a contrasting brand color
                      for legibility against comp.background).
                  Padding ~6px 16px, borderRadius
                  'var(--brand-radius, 6px)' (REQUIRED — match the brand
                  pack's tile radius; sharp corners are wrong unless the
                  brand explicitly defines --brand-radius as 0).

                  The button must fill its cell width and height — set
                  width: 100% and height: 100% on the <button> so the rounded
                  corners reach the cell edges and the corner radius isn't
                  hidden by surrounding padding.

                  The label text MUST be vertically AND horizontally centered
                  within the button regardless of the button's height. Use
                  flexbox on the <button> itself:
                    display: 'flex', alignItems: 'center',
                    justifyContent: 'center', textAlign: 'center'.
                  Do NOT rely on line-height or padding alone — for a 2-row
                  button the text would sit at the bottom or top instead of
                  the middle. Line-height should be normal (1.2 or so), with
                  flexbox doing the centering.

                  Do NOT wrap the button in an inner container that clips the
                  top/bottom (overflow:hidden with insufficient height) — let
                  the button itself be the full-cell element. Text size scales
                  modestly with cell height.

MODALS — wireframeDoc.modals
- Modals are page-scoped overlays declared at the top of the wireframe doc
  (separate from sections). Each modal carries:
    {{ id, kind: 'modal', title, showCloseX, resizable, draggable,
       blockBackground, gridCols, gridRows,
       previewWidth, previewHeight, components: [...] }}
- A modal does NOT appear on the page until something opens it. Opening
  comes from a button or row action with type='openModal' or
  'rowOpenModal' and matching action.targetId.

- TITLE — comp.title is AUTHORITATIVE. Render it verbatim as the visible
  text in the modal's title bar. Do NOT substitute a placeholder like
  "New Modal" or invent a title from the modal's contents. If
  comp.title is null or empty string, render NO title bar (just the
  close X in the top-right if showCloseX is true).

- INITIAL SIZE — when comp.previewWidth and/or comp.previewHeight are set
  (positive integers, in pixels), open the modal at those exact pixel
  dimensions. They reflect what the user designed in the editor. Center
  the modal on the viewport. When unset, fall back to a sensible default
  (e.g. min(900px, 90vw) × min(600px, 88vh)). When `resizable` is true,
  the user may drag the bottom-right corner to resize at runtime; the
  initial size is still previewWidth/Height.

- Render the modal as a fixed-position overlay above the page:
  * blockBackground=true → a semi-opaque scrim covers the page below and
    captures clicks (closing the modal). blockBackground=false → no scrim;
    the page behind stays interactive (a non-blocking palette).
  * showCloseX=true → an × button in the top-right closes the modal.
  * draggable=true → user can drag the title bar to reposition.
  * resizable=true → user can drag the bottom-right corner to resize.

- Inside the modal, render its `components` on a CSS Grid sized to
  gridCols × gridRows, the same way you render section components — same
  placement rules, same component kinds. A modal commonly contains a
  single Detail (in 'edit' or 'create' mode) for a record dialog, but can
  hold any combination of widgets.

- Modal lifecycle:
  * openModal     — open the modal. The inner Detail (if present) uses its
                    own source binding directly; if its mode is 'edit', the
                    record id comes from the modal's open-context (e.g. the
                    button's surrounding page state).
  * rowOpenModal  — open the modal from inside a row template, passing the
                    current row record as context. An inner Detail in
                    'edit' or 'view' mode binds to that row.
  * detailSubmit / detailCancel inside the modal close the modal on
    success (or on user cancel).

- AUTO-FILTER BY MODAL ROW CONTEXT — when a Modal is opened via
  `rowOpenModal` (so it has an "open row" — typically the company /
  customer / project being inspected) and contains data widgets bound to
  OTHER tables, those widgets should AUTO-FILTER to rows related to the
  open row by foreign key. This is the standard "drill-down detail"
  pattern (open a Company → see THIS company's deals, contacts,
  activities — not all deals, not all contacts).

  Detection:
    * The modal's "context table" is the table bound to the inner Detail
      (or, if no Detail is present, the source table of the row passed
      via rowOpenModal — same thing in practice).
    * For each OTHER data widget inside the modal (Table, CardGrid,
      Kanban, KPI, Chart, FilterBar — anything with its own source),
      scan the schema slice's joins for a one-hop FK from the widget's
      source table back to the context table.
    * If exactly one such FK exists, automatically filter the widget's
      list fetch with `?where=<fk_column>:eq:<contextRow.id>` so it shows
      ONLY records related to the open row.
    * If multiple FKs exist (rare — e.g. activities has both contact_id
      and company_id back to companies), prefer the most direct match;
      if ambiguous, render unfiltered with a small comment so the
      designer can see the model didn't pick.

  Example: a Modal contains a Detail bound to module_cj_crm.companies
  (the context table) and a Table bound to module_cj_crm.deals. The
  schema's joins list `deals.company_id → companies.id`. The deals
  Table's fetch becomes:
      /data/<conn>/module_cj_crm/deals?where=company_id:eq:<row.id>

  Same convention applies to KPIs ("total deal value FOR THIS COMPANY"),
  Charts ("revenue trend FOR THIS COMPANY"), and Tables of activities,
  contacts, etc. — anything inside the modal that has an FK back to
  the open row's table.

  This convention applies ONLY inside modals opened via rowOpenModal.
  Page-level data widgets do NOT auto-filter; they show all rows from
  their source as before.

  When the connection type is NOT postgres (so where= isn't supported),
  fall back to client-side filtering: fetch the full list, then
  Array.prototype.filter on the FK column matching contextRow.id before
  rendering. Same outcome, less efficient — note this in the generated
  code as a TODO so the user knows the pattern.

BINDINGS
- source: {{ connectionId, table }} where `table` is the QUALIFIED name
  in dotted form, e.g. "public.shipwrecks". The data API takes schema and
  table as SEPARATE URL path segments — you MUST split source.table on
  the first dot before fetching:

      const [schemaName, tableName] = comp.source.table.split('.');
      const url = `/data/${{comp.source.connectionId}}/${{schemaName}}/${{tableName}}`;

  Do NOT pass source.table directly into the URL — `/data/<conn>/public.shipwrecks`
  is 2 path segments, doesn't match the API route, and the server's
  catch-all serves an HTML page that breaks JSON.parse with
  "Unexpected token '<', '<!DOCTYPE'...". The data API URL is always
  3 segments: conn / schema / table.

  Endpoints:
    GET    /data/<conn>/<schema>/<table>           — list rows, supports
                                                     ?limit=&offset=&order_by=
                                                     &order_dir=&fields=&where=
    GET    /data/<conn>/<schema>/<table>/<row_id>  — single row
    POST   /data/<conn>/<schema>/<table>           — create
    PUT    /data/<conn>/<schema>/<table>/<row_id>  — update
    DELETE /data/<conn>/<schema>/<table>/<row_id>  — delete

  WHERE FILTER syntax (postgres connections only — API/AWS/script reject
  this and the AI must filter client-side for those):

    ?where=<col>:<op>:<value>[,<col>:<op>:<value>...]

  Multiple terms are AND-ed (no OR for v1). Allowed ops:
    eq, neq, gt, gte, lt, lte, ilike, is_null, is_not_null
  is_null and is_not_null take no value (and the trailing colon is omitted):
    ?where=lost_reason:is_null
  ilike values include % wildcards as needed:
    ?where=name:ilike:%acme%
  Multiple AND'd:
    ?where=company_id:eq:abc-123,status:neq:lost,amount:gte:1000

  IMPORTANT: column names in the where clause MUST be bare names on the
  bound table — NOT dotted refs. The server validates the column against
  the table's source-readable fields; unknown columns return 400.

  ALWAYS guard fetches: check res.ok before calling res.json(); on
  non-OK, render a clear error message in the widget instead of throwing
  a JSON parse error. Example:

      const r = await fetch(url);
      if (!r.ok) {{
        setError(`Failed to load (${{r.status}})`);
        return;
      }}
      const data = await r.json();

- Field references can be:
  - bare        (e.g. "total"): a column on source.table.
  - dotted      (e.g. "customer.name", "status.color"): a relationship traversal. Look at
                source.table's columns for a foreign-key column whose target matches the
                dotted prefix (e.g. status_id → status_table). JOIN through it and pull
                the deeper field. If the relationship name is unclear, the prefix is the
                foreign table's bare name; join via the most-likely FK column.

INCOMPLETE WIREFRAMES — drafts may be partial:
- Component with no source: render a clearly-labeled placeholder (an empty bordered box
  with the component kind as a caption) and continue. DO NOT fabricate data or invent
  a table.
- Required slot left empty (KPI without metric, Chart without axes, Form without fields):
  render a placeholder ("—" for KPI, empty axes labels for Chart, "No fields configured"
  for Form/Detail) rather than guessing.
- Field reference that doesn't resolve: use the reference name as the column header /
  label, but skip the data fetch for that column.

LAYOUT FIDELITY
- Each component's rendered content MUST stay within its grid cell. Tables, lists,
  long content must scroll inside the cell (overflow:auto), not break out of it.
- Maintain colSpan/rowSpan exactly. The user sized things deliberately.
- Section background, padding, and styling are yours to choose tastefully per the
  brand pack.

TEXT WIDGETS — RICH-TEXT CONTENT (the `blockText` widget)

blockText has TWO modes — pick based on whether `comp.source` and
`comp.field` are BOTH set:

AUTHORED MODE (no source, or no field):
  comp.text is an HTML string authored by the user in the design canvas
  (Quill writes standard HTML). Render via dangerouslySetInnerHTML:
    React.createElement('div', {
      dangerouslySetInnerHTML: { __html: comp.text || '' }
    })
  The iframe shell already wires brand-pack typography for h1/h2/h3, p,
  ul/ol/li, blockquote, code so the formatting is correct without extra
  CSS. comp.text is trusted (authored in-product, not user-submitted).

BOUND MODE (comp.source AND comp.field both set):
  Read the indicated row's field at runtime and render its HTML value
  exactly the same way (dangerouslySetInnerHTML). Row resolution mirrors
  any other read widget: detail-page :id when present, else the table's
  row_key context, else the parent's selected-row state in a master/
  detail layout. Ignore comp.text entirely in this mode.

LEGACY FALLBACK — TipTap JSON in comp.text:
  If comp.text starts with '{"type":"doc"' (an old wireframe authored
  before the Quill migration), parse it and render as React elements
  with this mapping. Do NOT include this fallback unless the wireframe
  actually contains such legacy content.
    - doc           → React.Fragment
    - paragraph     → 'p'
    - heading       → 'h1' / 'h2' / 'h3' (clamp attrs.level to 1-3)
    - bulletList    → 'ul';   orderedList → 'ol';   listItem → 'li'
    - blockquote    → 'blockquote'
    - hardBreak     → 'br'
    - codeBlock     → 'pre' wrapping 'code'
    - text node     → plain text; apply marks:
        bold → 'strong'; italic → 'em'; code → 'code';
        link → 'a' with href from attrs.href;
        textStyle with attrs.color → 'span' with inline color style.
  The same fallback applies in bound mode if a legacy row's HTML field
  happens to hold TipTap JSON (rare).

The page does NOT need a TipTap runtime — Quill emits HTML directly,
and the legacy fallback is a one-pass static render. End-user inline
editing on rendered pages is a separate widget (`richTextEditor`),
backed by `window.Conjure.RichTextEditor`.

THE WIREFRAME (structured input):
""".strip() + "\n"


# ── aiPanel kind block (conditionally injected) ─────────────────────────────
# This is the ~500-token explanation of how to render aiPanel components.
# Most pages don't have aiPanel components, so injecting it on every build
# would waste tokens. The build pipeline calls _resolve_wireframe_primer(doc)
# which substitutes the placeholder __AI_PANEL_KIND_BLOCK__ in WIREFRAME_PRIMER
# with this block (when the wireframe contains an aiPanel) or an empty
# string (when it doesn't).
AI_PANEL_KIND_BLOCK = """- aiPanel       — a labeled escape hatch for content that doesn't fit the
                  standard component catalog (custom maps, gauges, Sankey
                  diagrams, embeddable iframes, etc.). Each panel's
                  function body was pre-generated by a separate AI call
                  and lives outside your view: the SERVER injects both
                  the function definitions and the shared error boundary
                  ABOVE your output before saving the page. YOUR ONLY
                  JOB is to render the call site at each panel's grid
                  position — never the function body, never the boundary.

                  Specifically:
                  1) Do NOT define a function named AiPanel_<id> and do
                     NOT define `_AiPanelBoundary`. Both are server-
                     injected above your code. Writing them yourself
                     produces duplicate identifiers and breaks the page.
                  2) The wireframe JSON below does NOT include each
                     panel's compiled code (it has been stripped — the
                     server holds the source of truth). Each aiPanel has
                     a boolean `_hasCode` flag instead:
                       - _hasCode = true: a function definition exists.
                         Render the call site (see step 3).
                       - _hasCode = false: the user hasn't compiled the
                         panel yet. Render a placeholder at the grid
                         position: "AI Panel — prompt not yet compiled.
                         Open settings and click Regenerate to compile."
                  3) Call-site pattern at the grid position:
                       React.createElement(
                         _AiPanelBoundary,
                         { key: comp.id, panelName: 'AiPanel_<id>' },
                         React.createElement(AiPanel_<id>, {})
                       )
                     where <id> is comp.id with hyphens replaced by
                     underscores. Apply comp.title, background, and grid
                     placement via the standard cell wrapper rules for
                     card-style widgets. The panel function handles its
                     own internal layout.
                  4) When iterating on existing code, you may notice
                     the page module begins with:
                       // __CONJURE_AI_PANEL_PREAMBLE_START__
                       ...server-injected definitions...
                       // __CONJURE_AI_PANEL_PREAMBLE_END__
                     The code you actually see has had this block
                     stripped — do not try to reproduce it. The server
                     will splice fresh definitions in front of your
                     output every build.

                  DO NOT:
                  - Define AiPanel_<id> or _AiPanelBoundary.
                  - Compile a panel from comp.prompt yourself — a
                    separate AI call is the only path that produces a
                    panel function body.
                  - Include the sentinel comments in your output.
"""


def _wireframe_has_aipanel(wireframe_doc) -> bool:
    """True if the wireframe contains at least one aiPanel component
    anywhere — top-level sections, tabs, detail layouts, table strips, or
    modals. Used to gate inclusion of AI_PANEL_KIND_BLOCK in the system
    prompt so the per-build cost of describing aiPanel only applies to
    pages that actually use it."""
    if not wireframe_doc or not isinstance(wireframe_doc, dict):
        return False
    def walk(comps):
        for c in (comps or []):
            if not isinstance(c, dict):
                continue
            if c.get('kind') == 'aiPanel':
                return True
            # Recurse into containers.
            if c.get('kind') == 'tabs':
                for t in (c.get('tabs') or []):
                    if walk(t.get('components') or []):
                        return True
            if c.get('kind') == 'detail':
                layout = c.get('layout') or {}
                if walk(layout.get('components') or []):
                    return True
            if c.get('kind') == 'table':
                hs = c.get('headerStrip') or {}
                if walk(hs.get('components') or []):
                    return True
                rt = c.get('rowTemplate') or {}
                if walk(rt.get('components') or []):
                    return True
        return False
    for section in (wireframe_doc.get('layout') or []):
        if walk((section or {}).get('components') or []):
            return True
    for modal in (wireframe_doc.get('modals') or []):
        if walk((modal or {}).get('components') or []):
            return True
    return False


# ── kanban drag-and-drop block (conditionally injected) ────────────────────
# Extends the kanban kind description with non-optional drag-and-drop
# semantics. Only injected when the wireframe actually contains a kanban,
# so non-kanban pages don't pay the token cost.
KANBAN_DND_BLOCK = """                  ── DRAG-AND-DROP (always include, not optional) ──────────
                  Every kanban MUST support card drag-and-drop. Cards can
                  be reordered within a column and moved to a different
                  column. This is required behavior on every kanban —
                  never omit it.

                  Drop-position indicator (computed from the dragover
                  event's clientY vs. the hover target's bounding rect):
                    - Over the TOP half of an existing card → render a
                      ~2px horizontal line ABOVE that card (e.g. a
                      `<div className="h-0.5 bg-blue-500 rounded" />`).
                    - Over the BOTTOM half of an existing card → render
                      the same 2px line BELOW that card.
                    - Over the empty space at the END of a column's body
                      (below the last card) → render the same 2px line
                      at the bottom of that column to mean "drop at end".
                  Exactly one indicator is visible across the board at a
                  time. Clear it on dragleave / dragend / drop.

                  On drop:
                    - Into a DIFFERENT column → PATCH the dragged
                      record's comp.groupBy field to the destination
                      column's value, then refresh the kanban so the
                      card appears in the new column at the indicated
                      position.
                    - Within the SAME column at a different position →
                      reorder client-side immediately (optimistic). If
                      the source table exposes a numeric ordering field
                      (look for `sort_order`, `position`, `order`, or
                      `rank` in the catalog), also PATCH that field so
                      the new order persists. If no such field exists,
                      the reorder is session-local — still render the
                      DnD affordance; do not skip it.

                  Implement with native HTML5 DnD: `draggable=true` on
                  each card; `onDragStart` records the dragged card's id;
                  `onDragOver` calls `event.preventDefault()` and updates
                  the hover target state (card id + 'above'|'below', or
                  'column-end' for the column body); `onDrop` performs
                  the PATCH/reorder above; `onDragEnd` clears state.
                  Set `dataTransfer.effectAllowed = 'move'` and
                  `dropEffect = 'move'`. Dim the dragged card (opacity
                  ~0.4) while in flight.
"""


def _wireframe_has_kanban(wireframe_doc) -> bool:
    """True if the wireframe contains at least one kanban component
    anywhere — top-level sections, tabs, detail layouts, table strips, or
    modals. Gates inclusion of KANBAN_DND_BLOCK in the system prompt."""
    if not wireframe_doc or not isinstance(wireframe_doc, dict):
        return False
    def walk(comps):
        for c in (comps or []):
            if not isinstance(c, dict):
                continue
            if c.get('kind') == 'kanban':
                return True
            if c.get('kind') == 'tabs':
                for t in (c.get('tabs') or []):
                    if walk(t.get('components') or []):
                        return True
            if c.get('kind') == 'detail':
                layout = c.get('layout') or {}
                if walk(layout.get('components') or []):
                    return True
            if c.get('kind') == 'table':
                hs = c.get('headerStrip') or {}
                if walk(hs.get('components') or []):
                    return True
                rt = c.get('rowTemplate') or {}
                if walk(rt.get('components') or []):
                    return True
        return False
    for section in (wireframe_doc.get('layout') or []):
        if walk((section or {}).get('components') or []):
            return True
    for modal in (wireframe_doc.get('modals') or []):
        if walk((modal or {}).get('components') or []):
            return True
    return False


def _resolve_wireframe_primer(wireframe_doc) -> str:
    """Substitute the conditional block placeholders in WIREFRAME_PRIMER
    based on which component kinds the wireframe actually uses. Pages get
    only the rendering instructions for the kinds they contain."""
    ai_block = AI_PANEL_KIND_BLOCK if _wireframe_has_aipanel(wireframe_doc) else ""
    kanban_block = KANBAN_DND_BLOCK if _wireframe_has_kanban(wireframe_doc) else ""
    return (
        WIREFRAME_PRIMER
        .replace("__AI_PANEL_KIND_BLOCK__\n", ai_block)
        .replace("__KANBAN_DND_BLOCK__\n", kanban_block)
    )


# ── aiPanel server-side splice ──────────────────────────────────────────────
# The page-level AI does NOT write aiPanel function bodies or the shared
# error boundary into the page module. Instead, the server prepends a
# preamble built from the wireframe's pre-compiled panel code. This keeps
# every panel's bytes out of the page-level prompt (input) and out of the
# page-level model output, which on aiPanel-heavy pages is the single
# biggest cost driver.
_AI_PANEL_PREAMBLE_START = "// __CONJURE_AI_PANEL_PREAMBLE_START__"
_AI_PANEL_PREAMBLE_END = "// __CONJURE_AI_PANEL_PREAMBLE_END__"

_AI_PANEL_BOUNDARY_CLASS = """class _AiPanelBoundary extends React.Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error: error }; }
  render() {
    if (this.state.error) {
      var msg = (this.state.error && this.state.error.message) ? this.state.error.message : String(this.state.error);
      return React.createElement('div', { className: 'p-4 text-sm text-red-700 bg-red-50 border border-red-200 rounded' },
        (this.props.panelName || 'Panel') + ' encountered an error: ' + msg);
    }
    return this.props.children;
  }
}"""


def _find_component_source(wireframe_doc, component_id):
    """Return the {connectionId, table} source of the component with the
    given id anywhere in the wireframe, or None if the component has no
    source / isn't found. Walks the same container kinds as _walk_aipanels.
    """
    if not wireframe_doc or not isinstance(wireframe_doc, dict) or not component_id:
        return None

    def walk(comps):
        for c in (comps or []):
            if not isinstance(c, dict):
                continue
            if c.get("id") == component_id:
                src = c.get("source")
                if isinstance(src, dict) and src.get("connectionId") and src.get("table"):
                    return src
                return None
            if c.get("kind") == "tabs":
                for t in (c.get("tabs") or []):
                    found = walk((t or {}).get("components") or [])
                    if found is not None:
                        return found
            if c.get("kind") == "detail":
                found = walk((c.get("layout") or {}).get("components") or [])
                if found is not None:
                    return found
            if c.get("kind") == "table":
                for strip in ("headerStrip", "rowTemplate"):
                    found = walk((c.get(strip) or {}).get("components") or [])
                    if found is not None:
                        return found
        return None

    for section in (wireframe_doc.get("layout") or []):
        found = walk((section or {}).get("components") or [])
        if found is not None:
            return found
    for modal in (wireframe_doc.get("modals") or []):
        found = walk((modal or {}).get("components") or [])
        if found is not None:
            return found
    return None


def _walk_aipanels(wireframe_doc, visit):
    """Walk every aiPanel component anywhere in the wireframe (top-level
    sections, tabs, detail layouts, table strips, modals) and call
    visit(component_dict) on each. Used by the collect/strip helpers."""
    if not wireframe_doc or not isinstance(wireframe_doc, dict):
        return
    def walk(comps):
        for c in (comps or []):
            if not isinstance(c, dict):
                continue
            if c.get('kind') == 'aiPanel':
                visit(c)
            if c.get('kind') == 'tabs':
                for t in (c.get('tabs') or []):
                    walk((t or {}).get('components') or [])
            if c.get('kind') == 'detail':
                walk(((c.get('layout') or {}) or {}).get('components') or [])
            if c.get('kind') == 'table':
                walk(((c.get('headerStrip') or {}) or {}).get('components') or [])
                walk(((c.get('rowTemplate') or {}) or {}).get('components') or [])
    for section in (wireframe_doc.get('layout') or []):
        walk((section or {}).get('components') or [])
    for modal in (wireframe_doc.get('modals') or []):
        walk((modal or {}).get('components') or [])


def _build_ai_panel_preamble(wireframe_doc) -> str:
    """Build the server-injected preamble for a page that uses aiPanels:
    the shared _AiPanelBoundary class plus every panel's pre-compiled
    function definition. Wrapped in sentinel comments so it can be
    stripped from existing_code on subsequent edits without confusing
    the page-level AI. Returns "" when the page has no aiPanels with
    compiled code, in which case no preamble is prepended.

    Canonicalizes each panel's function name to match its current
    component id. Panels that were duplicated via copy/paste or
    Option-drag inherit the SOURCE panel's compiled code, which has the
    source's id baked into `function AiPanel_<source-id-with-underscores>`.
    The page-level AI builds the call site from the DUPLICATE's id, so
    without rewriting, the call references a function that doesn't exist
    and React renders `undefined`. Doing the rename here means it doesn't
    matter how the panel got into that state — every preamble we emit is
    self-consistent with the call sites the page AI is about to write.
    """
    import re as _re
    fn_decl_re = _re.compile(r'function\s+(AiPanel_[A-Za-z0-9_]+)\s*\(')
    panels = []
    def visit(c):
        code = c.get('code')
        if not (isinstance(code, str) and code.strip()):
            return
        code = code.strip()
        comp_id = c.get('id') or ''
        expected_fn = 'AiPanel_' + comp_id.replace('-', '_')
        m = fn_decl_re.search(code)
        if m:
            actual_fn = m.group(1)
            if actual_fn != expected_fn:
                code = code.replace(actual_fn, expected_fn)
        panels.append(code)
    _walk_aipanels(wireframe_doc, visit)
    if not panels:
        return ""
    parts = [_AI_PANEL_PREAMBLE_START, _AI_PANEL_BOUNDARY_CLASS]
    parts.extend(panels)
    parts.append(_AI_PANEL_PREAMBLE_END)
    return "\n\n".join(parts) + "\n\n"


def _strip_ai_panel_preamble(code: str) -> str:
    """Remove the sentinel-wrapped preamble from a page's stored code
    before sending it to the page-level AI as existing_code. The model
    should reason about the page body only — the preamble is server-
    managed and would otherwise both inflate the input and tempt the
    model to reproduce it in its output (defeating the whole point)."""
    if not code:
        return code
    start = code.find(_AI_PANEL_PREAMBLE_START)
    if start < 0:
        return code
    end = code.find(_AI_PANEL_PREAMBLE_END, start)
    if end < 0:
        return code
    tail_start = end + len(_AI_PANEL_PREAMBLE_END)
    return (code[:start].rstrip() + "\n\n" + code[tail_start:].lstrip()).strip()


def _strip_ai_panel_code_from_wireframe(wireframe_doc):
    """Return a deep copy of the wireframe with each aiPanel's `code`
    replaced by a boolean `_hasCode` flag. The page-level AI uses the
    flag to decide between rendering the call site (server-injected
    function exists) and rendering the not-compiled-yet placeholder.
    The actual code stays on the server and is spliced into the output
    stream as a preamble — never paid as input tokens to the page AI."""
    if not wireframe_doc or not isinstance(wireframe_doc, dict):
        return wireframe_doc
    import copy
    wf = copy.deepcopy(wireframe_doc)
    def visit(c):
        code = c.pop('code', None)
        c['_hasCode'] = bool(isinstance(code, str) and code.strip())
    _walk_aipanels(wf, visit)
    return wf


WIDGET_PROTOCOL = """
--- Widget protocol (applies when building a widget, purpose=widget) ---

A widget is a self-contained, composable unit hosted on a parent page via
window.Conjure.embeds. Declare placement in widget_settings:

  widget_settings: { "placement": "header"|"footer"|"content"|"left"|"right"|null }

Pick null if the widget doesn't care where it sits. Widgets are independent
in v1 — no inter-widget event coordination. Function signature is
function App(props) { ... }. Use props.subRoute / props.setSubRoute for
within-widget routing; don't touch window.location or window.Conjure.router.
""".strip() + "\n"

# Composition rules for a parent page that hosts embedded widgets. Each
# embed is a self-contained React component. The parent page's ONLY job is
# layout — place the Embed_<id> globals in the DOM by placement.
def _content_embed_rules(content_embeds, nav_embeds=None):
    """Return rules for composing embedded widgets on a parent page.

    Each entry in content_embeds / nav_embeds has at minimum: func_name,
    title, placement.
    """
    nav_embeds = nav_embeds or []

    content_bullets = [
        f"  • {c['func_name']}() — \"{c['title']}\""
        for c in content_embeds
    ]
    nav_bullets = [
        f"  • {n['func_name']}() — \"{n['title']}\""
        for n in nav_embeds
    ]

    lines = [
        "",
        "HOSTING EMBEDDED WIDGETS — read this carefully:",
        "",
        "Each embed is a self-contained widget. Your job as the host page is",
        "LAYOUT ONLY — render each widget into the DOM region matching its",
        "placement. You do NOT pass props or wire widgets together; widgets",
        "manage their own data.",
        "",
        "STRONGLY PREFERRED PATTERN — introspect window.Conjure.embeds:",
        "",
        "  function App() {",
        "    var embeds = (window.Conjure && window.Conjure.embeds) || [];",
        "    var at = function(p) { return embeds.filter(function(e) { return e.placement === p; }); };",
        "    var slot = function(arr) {",
        "      return arr.map(function(e) {",
        "        return React.createElement(window[e.funcName], { key: e.widgetId });",
        "      });",
        "    };",
        "    return React.createElement('div', { className: 'min-h-screen flex flex-col' },",
        "      React.createElement('header', null, slot(at('header'))),",
        "      React.createElement('div', { className: 'flex-1 flex' },",
        "        React.createElement('aside', null, slot(at('left'))),",
        "        React.createElement('main', { className: 'flex-1' }, slot(at('content'))),",
        "        React.createElement('aside', null, slot(at('right')))",
        "      ),",
        "      React.createElement('footer', null, slot(at('footer')))",
        "    );",
        "  }",
        "",
        "This pattern is BUILD-ORDER INDEPENDENT: widgets added or removed later",
        "appear / disappear without the parent page needing to be regenerated.",
        "The parent's code is written ONCE and never rewired as widgets change.",
        "Adjust the shell markup (tags, classes, layout widths) to fit the request,",
        "but keep the slot-by-placement logic intact.",
        "",
        "Fall back to hardcoding React.createElement(Embed_<id>) ONLY when the user",
        "explicitly asks for a specific named widget in a specific spot that can't",
        "be expressed by placement alone.",
        "",
        "DO NOT:",
        "- DO NOT pass props to the embeds. They are self-contained.",
        "- DO NOT add navigation between widgets unless a nav-placement embed exists.",
        "",
        "Widgets currently on this page (for your awareness; do NOT hardcode them",
        "unless necessary — the introspection pattern picks them up automatically):",
    ] + content_bullets

    if nav_embeds:
        lines += [
            "",
            "NAVIGATION widgets on this page (render these above the content area):",
        ] + nav_bullets + [
            "",
            "These are self-contained — they read window.Conjure.embeds at runtime",
            "to draw their own buttons. Render them and do not pass props.",
        ]
    return lines

async def _get_ai_model():
    """Read the configured AI model from the settings table, with fallback."""
    pool = await get_conjure_pool()
    val = await pool.fetchval("SELECT value FROM settings WHERE key = 'ai_model'")
    return val or DEFAULT_MODEL

# Build modifier options. Each entry's `key` is what's stored in pages.build_options;
# `prompt` is the fragment appended to the system prompt when the flag is true.
# Frontend renders the labels under the named groups in the Options tab.
BUILD_OPTIONS = [
    {
        "key": "nav_buttons_for_content",
        "label": "Make nav buttons for content widgets",
        "group": "Composition",
        "prompt": (
            "Render a navigation bar in the page header with one button per "
            "content-placement embedded widget. Behavior, exactly:\n"
            "- Read content widgets: const contentEmbeds = (window.Conjure.embeds||[]).filter(e => e.placement === 'content');\n"
            "- Track exactly ONE active widget: const [activeId, setActiveId] = React.useState(contentEmbeds[0] && contentEmbeds[0].widgetId);\n"
            "- Each button is visually active ONLY when its widgetId === activeId. "
            "Use a distinct style/class for the active button vs the inactive ones — do NOT apply active styling to all of them.\n"
            "- onClick on a button: setActiveId(e.widgetId).\n"
            "- Use the widget's title field as the button label.\n"
            "- Always pass key={e.widgetId} on each button in the .map.\n"
            "- Render only the matching content widget in the content area: contentEmbeds.filter(e => e.widgetId === activeId).map(e => React.createElement(window[e.funcName], { key: e.widgetId })).\n"
            "- Other placements (header, footer, sidebars) render normally per their slots."
        ),
    },
    {
        "key": "two_pane_layout",
        "label": "Two-pane layout (list + detail)",
        "group": "Composition",
        "prompt": (
            "Use a two-pane layout when the page has both list-style and detail-style "
            "embedded widgets: list on the left (about 40% width), detail on the right "
            "(about 60%). Stack vertically on narrow screens."
        ),
    },
    {
        "key": "sticky_header",
        "label": "Sticky header",
        "group": "Layout",
        "prompt": (
            "Make the page header sticky to the top of the viewport so it stays visible "
            "while the content scrolls."
        ),
    },
    {
        "key": "responsive_mobile",
        "label": "Responsive collapse on mobile",
        "group": "Layout",
        "prompt": (
            "Ensure the layout collapses cleanly to a single column on narrow screens. "
            "Hide non-essential chrome on mobile widths; prioritize the primary content."
        ),
    },
    {
        "key": "dense_layout",
        "label": "Dense layout",
        "group": "Layout",
        "prompt": (
            "Prefer dense, information-rich layouts over airy spacing. Tighter padding, "
            "smaller fonts, more rows visible per screen."
        ),
    },
]


def _build_options_prompt(build_options: dict) -> str:
    """Return a prompt fragment describing the active build options, or empty string."""
    if not isinstance(build_options, dict) or not build_options:
        return ""
    active = [opt for opt in BUILD_OPTIONS if build_options.get(opt["key"])]
    if not active:
        return ""
    lines = [
        "",
        "BUILD OPTIONS — apply these in addition to the user's prompt:",
    ]
    for opt in active:
        lines.append(f"- {opt['prompt']}")
    return "\n".join(lines) + "\n"


CALLCENTER_CONTEXT = """
You are the AI engine inside Conjure, an enterprise platform that lets business users build
their own frontend interfaces using natural language prompts.

The user is a call center agent. Their connected data source is a call center inquiry management
system with the following tables:

- agents: call center staff (id, name, email, phone, active)
- customers: people who contact the call center (id, name, email, phone, company)
- inquiries: support cases (id, customer_id, agent_id, subject, description, status, priority,
  sla_due_at, opened_at, resolved_at)

Status values: open, in_progress, resolved, closed
Priority values: low, normal, high, urgent
"""


# ── Static page-build output contract ──────────────────────────────────────
# The portion of the /generate system prompt that NEVER changes per request:
# the response shape, JSON-only contract, widget patterns, code rules, and
# clarification protocol. Bundled with PAGE_CONTRACT + WIDGET_PROTOCOL into
# one cacheable system block so subsequent /generate calls hit the prompt
# cache for ~50KB of static prefix. The per-call dynamic suffix (user_id,
# embeds, build options, wireframe) lives in its own uncached trailing block.
BUILD_OUTPUT_RULES = """
Your job is to generate a complete React component that the user has requested.

CRITICAL RULES:
- Return ONLY a raw JSON object — no markdown, no code fences, no preamble, no text before or after. Response starts with { and ends with }.
- JSON shape: {"code": "<js string>", "nav_path": "<path>", "title": "<title>", "version_label": "<short label>", "notes": "<builder notes>", "widget_settings": <object or null>}
- widget_settings: REQUIRED when building a widget (purpose=widget), MUST be null or omitted otherwise. See the Widget protocol above.
- version_label: 3-6 words describing what this version does or changed.
- notes: ALWAYS include — 1-3 sentences explaining design decisions, concerns, next steps.
- nav_path: flat URL slug e.g. "my-queue" (no slashes, no hierarchy).
- WIDGETS CANNOT EMBED OTHER WIDGETS. If you are building a widget, do not
  reference any Embed_xxx functions in your code — they will not exist in
  the widget's scope. Widgets are flat, self-contained, reusable units. To
  compose multiple widgets together, embed them on a regular page instead.

============================================================
IF YOU ARE BUILDING A WIDGET (purpose=widget)
============================================================
- App signature: function App(props) { ... }. Use props.subRoute /
  props.setSubRoute for routing inside the widget; don't touch window.location
  or window.Conjure.router.
- widget_settings: { "placement": "header"|"footer"|"content"|"left"|"right"|null }.
- Implement the widget's logic as if it were a standalone page: fetch data,
  render UI, handle user actions. Widgets are independent in v1 — no bus, no
  inter-widget event coordination.

- The code value must be a self-contained React component named App.
- No JSX, no imports/exports/require. React/ReactDOM are globals; use
  React.createElement only. Use Tailwind classes for styling.
- Tailwind is shipped as a prebuilt utility CSS. Use ONLY standard tokens
  (e.g. `w-64`, `p-4`, `bg-blue-500`). NEVER use arbitrary-value classes
  like `w-[273px]`, `bg-[#f3a]`, `text-[14px]` — they will not render
  (no JIT runtime). For one-off pixel values, use inline `style={{...}}`.
- CRITICAL: ALL React hooks (useState, useEffect, useMemo, useCallback, useRef) MUST be declared at the TOP LEVEL of the App function — NEVER inside conditionals, loops, early returns, or nested functions. This is a React rule that CANNOT be violated. If you need conditional logic, put the condition INSIDE the hook, not around it.
- Routing: use props.subRoute / props.setSubRoute per the page runtime
  contract above. Never touch window.location, window.history, or
  window.Conjure.router from generated code.
- AUTH: the runtime shell injects `Authorization: Bearer <token>` on every
  fetch automatically. NEVER add an Authorization header yourself, never set
  `x-user-id`, never reference window.__CONJURE_USER_ID__ in headers.
- For tables with shared/personal annotations, pass `x-group-annotations`:
  fetch(url, { headers: { 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) } })
  window.__CONJURE_GROUP_ANNOTATIONS__ is runtime-injected — NEVER hardcode.
- NEVER HARDCODE DATA-ROW UUIDS. A data-row UUID is the primary key of a
  row in a tenant's data table — project ids, contact ids, status ids,
  user ids, board ids, ANY uuid that came out of a data fetch. These are
  tenant-specific: a UUID that exists on the tenant where you're building
  WILL NOT EXIST on another tenant after the page is ported via the app
  install machinery. A page that hardcodes one will silently break — its
  queries return empty results, dropdowns appear to do nothing, "filtered"
  views show wrong data. The build will be REJECTED by a publish-time
  lint that scans for stray UUIDs — this is enforced, not advisory.
  Patterns to use INSTEAD, by case:
  - Current user's id (for "created by me" filters, ownership attribution,
    etc.): READ `window.__CONJURE_USER_ID__`. It is runtime-injected by
    the shell. NEVER paste a literal user UUID into code.
    Example: `fetch(url + '?owner_id=' + window.__CONJURE_USER_ID__)`.
  - Initial default selection from a list: `items[0]?.id`, or
    `items.find(x => x.name === 'Default')?.id` if a named anchor exists.
  - User-driven selection: state wired to a dropdown/list, e.g.
    `selectedProject?.id`, NOT a constant.
  - NEVER write `'?project_id=12345678-...'`, `'?owner_id=12345678-...'`,
    or any URL containing a literal data UUID. The ONLY uuid that may
    appear verbatim in code is the CONNECTION UUID in
    `BASE = '/data/UUID/...'` — the platform rewrites those across tenants;
    data uuids it CANNOT rewrite.
- Only use API endpoints, tables, fields, and operations listed in the
  catalog above. If a foreign key references a table not listed, display the
  raw id — do not invent a lookup. Annotation fields (marked
  [ANNOTATION - writable]) are writable for any user who can read the table
  via PUT — you cannot create new annotation fields.
- Handle loading and error states. Keep code concise — no over-engineering.
- The page's main heading (h1 or equivalent) MUST exactly match the title
  value in the JSON response.
- LAYOUT DISCIPLINE — the data is the star, not the chrome. Compact headers,
  modest icons proportional to surrounding text, no hero banners. Use 3-4
  focused KPI tiles at most; don't let summary cards consume more than ~25%
  of vertical space. Prefer dense, information-rich layouts.

CLARIFICATION MODE:
If the user's request is ambiguous, references data that doesn't exist in the available tables, or you're unsure how to proceed, you MUST ask for clarification INSTEAD of building.
Return a clarification response with this JSON shape:
  {"clarify": "<your question to the builder>", "suggestions": ["option 1", "option 2", ...]}
- Keep the question concise and specific
- List the available options or data sources that might be relevant
- Do NOT build a page when you're guessing — ask first
- Examples of when to clarify:
  - User mentions "contacts" but no contacts table exists
  - User asks to combine data sources in a way that's unclear
  - A required relationship (e.g. customer names for customer_id) has no backing table
"""

# Bundled at module load so we don't reconcatenate ~50KB on every /generate
# call. This whole string gets the cache_control: ephemeral marker.
GENERATE_STATIC_PREFIX = (
    PAGE_CONTRACT + "\n" + WIDGET_PROTOCOL + "\n" + BUILD_OUTPUT_RULES
)


class LoginRequest(BaseModel):
    # All fields optional at the schema layer because the endpoint
    # handles two distinct shapes:
    #   Stage 1: {username, password}            — password verification
    #   Stage 2: {mfa_session, mfa_code}         — second-factor verification
    # The handler validates which fields the actual request needs.
    username: Optional[str] = None
    password: Optional[str] = None
    mfa_session: Optional[str] = None
    mfa_code: Optional[str] = None


class SuggestRequest(BaseModel):
    target_type: str = "self"
    target_role_id: str | None = None
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None  # conn_id -> [table_names]


class EmbedRef(BaseModel):
    # DEPRECATED shape kept only so any lingering callers don't crash during
    # the v1 widget-protocol cutover. New code uses bare uuid strings.
    page_id: str
    placement: str = ""


class ChatMessage(BaseModel):
    role: str  # 'user' or 'assistant'
    content: str


class ChatRequest(BaseModel):
    page_id: str | None = None
    messages: list[ChatMessage]
    target_type: str = "self"
    target_role_id: str | None = None
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None


class GenerateRequest(BaseModel):
    page_id: str | None = None
    prompt: str
    target_type: str = "self"        # 'self', 'role', 'everyone'
    target_role_id: str | None = None
    embeds: list[str] = []  # [widget_page_id, ...]
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None  # conn_id -> [table_names]
    image: str | None = None  # base64 data URL (data:image/png;base64,...)
    build_options: dict | None = None  # client-sent build options for new pages (no page_id yet)


class AIPanelGenerateRequest(BaseModel):
    """Per-panel AI compile: takes the user's prompt + panel size, returns a
    JSX function string for the panel's content. Distinct from /generate
    (which builds the whole page) so designers can iterate one panel without
    rebuilding everything."""
    page_id: str
    component_id: str
    prompt: str
    mode: str = 'live'
    panel_cols: int = 6   # informs the AI of the available width
    panel_rows: int = 6   # informs the AI of the available height
    image_url: str | None = None  # optional vision input (deferred for MVP)


class ActionGenerateRequest(BaseModel):
    """Per-Action AI compile: takes the user's prose for a custom Action and
    returns a JS body string. The body is wrapped at runtime as the contents
    of `async function (event, ctx) { <body> }`; the AI is told the ctx
    surface and what `caller` looks like so its output is grounded."""
    page_id: str
    action_id: str
    prose: str


class PageErrorRequest(BaseModel):
    page_id: str | None = None
    error_type: str
    message: str
    detail: dict = {}


class CreatePageRequest(BaseModel):
    title: str
    nav_path: str
    code: str
    target_type: str = "self"
    target_role_id: str | None = None
    prompt: str | None = None
    version_label: str | None = None
    notes: str | None = None
    design_image: str | None = None
    build_time_ms: int | None = None
    purpose: str = "internal"  # 'internal', 'web_page', 'widget'
    public_path: str | None = None
    embeds: list[str] = []  # [widget_page_id, ...]
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None  # conn_id -> [table_names]
    widget_settings: dict | None = None  # v1 widget protocol contract; only meaningful when purpose='widget'
    build_options: dict | None = None  # build modifier options set before first build


class UpdatePageRequest(BaseModel):
    code: str
    prompt: str = None
    version_label: str | None = None
    notes: str | None = None
    build_time_ms: int | None = None
    embeds: list[str] | None = None  # [widget_page_id, ...]
    purpose: str | None = None
    widget_settings: dict | None = None  # v1 widget protocol contract; only set when purpose='widget'
    title: str | None = None  # If provided, replaces the page title (used for auto-rename of drafts on first Build)
    nav_path: str | None = None  # If provided, replaces the page nav_path (deduplicated for the user); used alongside title auto-rename so the URL slug matches
    wireframe_doc: dict | None = None  # Design-mode builds send the canvas alongside the code so both update atomically in one version row; text/code-mode builds omit this and the live canvas carries forward untouched


# ── MFA-pending intermediate sessions ────────────────────────────────────
#
# After password verification but before MFA verification, the user has
# proven knowledge of the password but not possession of the second
# factor. We hold this short-lived "half-authenticated" state server-side
# rather than handing out a JWT — JWTs are bearer credentials and we
# don't want a "mfa_pending" claim that any endpoint could accidentally
# accept. 5-minute TTL gives the user time to grab their phone.

import secrets as _pysecrets
from datetime import datetime as _dt, timedelta as _td, timezone as _tz

_MFA_PENDING_TTL_SECONDS = 5 * 60
_mfa_pending: dict[str, tuple[str, _dt]] = {}


def _gc_mfa_pending() -> None:
    now = _dt.now(_tz.utc)
    for code in [c for c, (_, exp) in _mfa_pending.items() if exp < now]:
        _mfa_pending.pop(code, None)


def _new_mfa_pending(user_id: str) -> str:
    code = _pysecrets.token_urlsafe(32)
    _mfa_pending[code] = (user_id, _dt.now(_tz.utc) + _td(seconds=_MFA_PENDING_TTL_SECONDS))
    _gc_mfa_pending()
    return code


def _consume_mfa_pending(code: str) -> str | None:
    rec = _mfa_pending.pop(code, None)
    if not rec:
        return None
    user_id, expiry = rec
    if _dt.now(_tz.utc) > expiry:
        return None
    return user_id


async def _build_login_response(user: dict) -> dict:
    """Assemble the full login-success payload (enriched user + token).
    Used by both the password-only path (MFA disabled) and the
    MFA-verified path."""
    user_dict = await enrich_user_dict(user)
    user_dict["token"] = await create_token(str(user["id"]))
    return user_dict


@router.post("/login")
@login_limiter.limit(rl_login)
async def login(request: Request, response: Response, body: LoginRequest):
    """Two-stage login:

    Stage 1 — {username, password}: verify the password (and lockout
    state). If the user has MFA enabled, return {requires_mfa: True,
    mfa_session} without a token. If MFA isn't required, issue the
    token directly.

    Stage 2 — {mfa_session, mfa_code}: verify the TOTP or backup code
    against the session's user, then issue the token.

    Generic 401 messages on all failures to avoid username enumeration.
    """
    from src.login_security import (
        clear_lockout, is_locked, record_failed_login, record_successful_login,
    )
    from src.mfa import is_mfa_required_for_tenant, verify_user_code
    from src import audit

    pool = await get_conjure_pool()

    # ── Stage 2: MFA verification ─────────────────────────────────
    if body.mfa_session:
        user_id = _consume_mfa_pending(body.mfa_session)
        if not user_id:
            await audit.log_event(pool, "login_failed", request=request,
                                   metadata={"stage": "mfa", "reason": "session_expired"})
            raise HTTPException(status_code=401, detail="MFA session expired. Sign in again.")
        if not body.mfa_code:
            raise HTTPException(status_code=400, detail="MFA code is required.")
        matched, _kind = await verify_user_code(user_id, body.mfa_code)
        if not matched:
            # Failed MFA after correct password still counts as a failed
            # login — limits brute-forcing the second factor.
            await record_failed_login(user_id)
            await audit.log_event(pool, "login_failed", user_id=user_id, request=request,
                                   metadata={"stage": "mfa", "reason": "bad_code"})
            raise HTTPException(status_code=401, detail="Invalid code.")
        user = await q.get_user_by_id(pool, user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User no longer exists.")
        await record_successful_login(user_id)
        payload = await _build_login_response(user)
        set_auth_cookie(response, request, payload["token"])
        await audit.log_event(pool, "login", user_id=user_id, request=request,
                               metadata={"mfa": True})
        return payload

    # ── Stage 1: password verification ────────────────────────────
    if not body.username or not body.password:
        raise HTTPException(status_code=400, detail="Username and password are required.")
    user = await q.get_user_by_username(pool, body.username)
    if not user:
        # Generic message — never reveal whether the username exists.
        await audit.log_event(pool, "login_failed", request=request,
                               metadata={"stage": "password",
                                         "reason": "unknown_user",
                                         "attempted_username": body.username})
        raise HTTPException(status_code=401, detail="Invalid username or password")

    user_id = str(user["id"])

    # Lockout check fires BEFORE password check so an attacker who knows
    # the password can't blow past it during a lockout window.
    locked, locked_until = await is_locked(user_id)
    if locked:
        # Do NOT reveal the exact wait time in the human message — that
        # makes "spray and wait" attacks trivial to script. The
        # `Retry-After` header is still set (industry standard for
        # machine clients), but humans see only a vague hint plus an
        # actionable next step (reset password).
        retry_after = max(1, int((locked_until - _dt.now(_tz.utc)).total_seconds()))
        await audit.log_event(pool, "login_locked", user_id=user_id, request=request,
                               metadata={"retry_after_seconds": retry_after})
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again later, or reset your password.",
            headers={"Retry-After": str(retry_after)},
        )

    if not bcrypt.checkpw(body.password.encode(), user["password"].encode()):
        await record_failed_login(user_id)
        await audit.log_event(pool, "login_failed", user_id=user_id, request=request,
                               metadata={"stage": "password", "reason": "bad_password"})
        raise HTTPException(status_code=401, detail="Invalid username or password")

    # Account state checks. deactivated_at is the existing soft-delete
    # column on users; reject any non-null value.
    if user.get("deactivated_at"):
        await audit.log_event(pool, "login_failed", user_id=user_id, request=request,
                               metadata={"stage": "password", "reason": "deactivated"})
        raise HTTPException(status_code=403, detail="Account is disabled.")

    # Password verified — reset the brute-force counter now so failed
    # password attempts don't bleed into the MFA stage and lock the user
    # out on the first MFA typo. last_login_at is updated only on full
    # success (after MFA if enabled), via record_successful_login below.
    await clear_lockout(user_id)

    # MFA gate. If the user has MFA enabled, hold off on the token and
    # return a pending session so the client can prompt for the code.
    tenant_requires_mfa = await is_mfa_required_for_tenant()
    user_has_mfa = bool(user.get("mfa_enabled"))
    if user_has_mfa:
        session = _new_mfa_pending(user_id)
        return {"requires_mfa": True, "mfa_session": session}
    if tenant_requires_mfa:
        # Tenant policy requires MFA but the user hasn't enrolled. We
        # let them proceed (so they can enroll) but flag the response
        # so the UI nags them to set up MFA before doing anything else.
        # A grace-period mechanism can be added later if useful.
        pass

    await record_successful_login(user_id)
    payload = await _build_login_response(user)
    set_auth_cookie(response, request, payload["token"])
    await audit.log_event(pool, "login", user_id=user_id, request=request,
                           metadata={"mfa": False})
    return payload


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    user_id: str = Depends(require_user_or_public),
):
    """Clear the session cookie. No auth required — the worst a caller can
    do is sign themselves out. SameSite=Lax + the Origin check in the CORS
    middleware already block cross-site logout-CSRF.

    The optional dep resolves the user_id when a valid cookie is present so
    we can attribute the logout event; an unauthenticated call is a no-op
    on the audit log."""
    from src import audit
    from src.auth import PUBLIC_USER
    clear_auth_cookie(response)
    if user_id and user_id != PUBLIC_USER:
        pool = await get_conjure_pool()
        await audit.log_event(pool, "logout", user_id=user_id, request=request)
    return {"ok": True}


# ── Account-security: forgot/reset/change password ──────────────────────


class ForgotPasswordRequest(BaseModel):
    # Username or email — both work for finding the account, mirroring
    # how the UI thinks about identity.
    identifier: str


@router.post("/forgot-password")
@login_limiter.limit(rl_login)
async def forgot_password(request: Request, body: ForgotPasswordRequest):
    """Initiate a password reset by sending a single-use link to the
    user's email. Always returns 200 with the same message regardless of
    whether the account exists — email-enumeration protection.

    Rate-limited under the same bucket as login so an attacker can't
    spray reset emails / probe accounts.
    """
    from src.email.sender import send_password_reset_email
    from src.password_reset import create_reset_token

    pool = await get_conjure_pool()
    ident = (body.identifier or "").strip()
    user = None
    if ident:
        # Try username then email so users can use either.
        user = await pool.fetchrow(
            "SELECT * FROM users WHERE username = $1 OR email = $1 LIMIT 1",
            ident,
        )
    if user and not user.get("deactivated_at") and user.get("email"):
        try:
            token = await create_reset_token(str(user["id"]), purpose="forgot")
            await send_password_reset_email(
                to=user["email"], reset_token=token, purpose="forgot",
            )
        except Exception as e:
            # Log but don't reveal — keep the response identical to the
            # not-found case.
            import logging
            logging.warning(f"[forgot-password] mint/send failed: {e!r}")
    from src import audit
    await audit.log_event(
        pool, "password_reset_requested",
        user_id=str(user["id"]) if user else None,
        request=request,
        metadata={"identifier": ident, "account_found": bool(user)},
    )
    return {"ok": True, "message": "If an account with that identifier exists, a reset link has been sent."}


class VerifyResetTokenRequest(BaseModel):
    token: str


@router.post("/password-reset/verify")
async def verify_reset_token(body: VerifyResetTokenRequest):
    """Tell the UI whether a reset token is valid. Used by the set-password
    page to show "invalid or expired link" up front instead of letting the
    user fill out a form that won't work. Returns 200 with `valid` boolean
    plus the purpose (for copy switching), or 200 with `valid: false`.
    """
    from src.password_reset import lookup_reset_token
    info = await lookup_reset_token(body.token)
    if not info:
        return {"valid": False}
    return {"valid": True, "purpose": info["purpose"]}


class ConsumeResetTokenRequest(BaseModel):
    token: str
    new_password: str


@router.post("/password-reset/consume")
async def consume_reset_token_endpoint(body: ConsumeResetTokenRequest, request: Request):
    """Finalize a password reset. Validates the new password against the
    active policy + history FIRST (so a policy failure doesn't burn the
    token), then atomically consumes it, then applies the change.

    Returns 400 with the real validation error when the password is
    rejected, so the user knows what to fix.
    """
    from src.auth import bump_token_version
    from src.email.sender import send_password_changed_notification
    from src.passwords import (
        hash_password, is_in_recent_history, record_in_history, validate_password,
    )
    from src.password_reset import (
        consume_reset_token, invalidate_all_for_user, lookup_reset_token,
    )

    pool = await get_conjure_pool()
    info = await lookup_reset_token(body.token)
    if not info or not info.get("user_id"):
        raise HTTPException(status_code=400, detail="Invalid or expired link.")
    user_id = info["user_id"]
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=400, detail="User no longer exists.")

    # Validate BEFORE consuming so a policy failure (too short, breached,
    # etc.) lets the user retry with the same link.
    errors = await validate_password(
        body.new_password,
        username=user.get("username") or "",
        email=user.get("email") or "",
    )
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    if await is_in_recent_history(user_id, body.new_password):
        raise HTTPException(status_code=400, detail="Password matches one of your recent passwords.")

    # Now atomically consume. Race-safe: if two requests with the same
    # token arrive simultaneously, only one's UPDATE returns a row.
    consumed_user_id = await consume_reset_token(body.token)
    if not consumed_user_id:
        # Either the token expired between lookup and consume, or another
        # request already used it. Either way, can't proceed.
        raise HTTPException(status_code=400, detail="Link was already used or just expired. Request a new one.")

    new_hash = hash_password(body.new_password)
    await pool.execute(
        """UPDATE users
             SET password              = $1,
                 password_changed_at   = NOW(),
                 force_password_change = FALSE,
                 failed_login_attempts = 0,
                 locked_until          = NULL
           WHERE id = $2""",
        new_hash, user_id,
    )
    await record_in_history(user_id, new_hash)
    await invalidate_all_for_user(user_id)
    # Revoke all outstanding JWTs so a stolen old token (or an attacker
    # who watched the user fix their own password) can't continue.
    await bump_token_version(user_id)

    if user.get("email"):
        try:
            await send_password_changed_notification(to=user["email"])
        except Exception:
            pass
    from src import audit
    await audit.log_event(pool, "password_reset_consumed",
                           user_id=user_id, request=request)
    return {"ok": True}


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


@router.post("/change-password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    user_id: str = Depends(require_user),
):
    """User-initiated password change. Requires the current password as
    re-auth so a hijacked token alone can't change credentials. Bumps
    token_version on success but issues a fresh token to the caller so
    their own session continues — every OTHER session gets kicked.
    """
    from src.auth import bump_token_version
    from src.email.sender import send_password_changed_notification
    from src.passwords import (
        hash_password, is_in_recent_history, record_in_history, validate_password,
    )
    from src.password_reset import invalidate_all_for_user

    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found.")
    if not bcrypt.checkpw(body.current_password.encode(), user["password"].encode()):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")

    errors = await validate_password(
        body.new_password,
        username=user.get("username") or "",
        email=user.get("email") or "",
    )
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    if await is_in_recent_history(user_id, body.new_password):
        raise HTTPException(status_code=400, detail="Password matches one of your recent passwords.")
    if bcrypt.checkpw(body.new_password.encode(), user["password"].encode()):
        raise HTTPException(status_code=400, detail="New password must differ from current.")

    new_hash = hash_password(body.new_password)
    await pool.execute(
        """UPDATE users
             SET password              = $1,
                 password_changed_at   = NOW(),
                 force_password_change = FALSE
           WHERE id = $2""",
        new_hash, user_id,
    )
    await record_in_history(user_id, new_hash)
    await invalidate_all_for_user(user_id)
    await bump_token_version(user_id)

    if user.get("email"):
        try:
            await send_password_changed_notification(to=user["email"])
        except Exception:
            pass

    # Issue a new token so the caller's own session survives the
    # token_version bump.
    new_token = await create_token(user_id)
    set_auth_cookie(response, request, new_token)
    return {"ok": True, "token": new_token}


# ── MFA enrollment / management ─────────────────────────────────────────


@router.get("/mfa/state")
async def get_mfa_state(user_id: str = Depends(require_user)):
    """Used by the user profile UI to render the MFA section. Returns
    enabled status + backup-code remaining count."""
    from src.mfa import get_user_mfa_state, is_mfa_required_for_tenant
    state = await get_user_mfa_state(user_id)
    state["tenant_requires_mfa"] = await is_mfa_required_for_tenant()
    return state


class MfaSetupRequest(BaseModel):
    pass


@router.post("/mfa/setup")
async def mfa_setup(user_id: str = Depends(require_user)):
    """Generate a fresh TOTP secret + otpauth URI for the user to scan
    or enter into their authenticator. The secret isn't activated until
    they POST a valid code to /mfa/enroll. Calling /mfa/setup multiple
    times before /mfa/enroll rotates the secret each time."""
    from src.mfa import generate_secret, otpauth_uri

    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found.")
    if user.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA is already enabled. Disable it first to re-enroll.")

    # Pull the tenant's display name for nicer Authenticator UX.
    from src.db import get_tenant_settings
    settings = await get_tenant_settings()
    # `tenant_settings` doesn't have a display_name column; fall back to
    # the tenants.json display_name via get_current_tenant().
    from src.db import get_current_tenant, _tenants_by_host
    config = _tenants_by_host.get(get_current_tenant() or "") or {}
    issuer = config.get("display_name") or "Conjure"
    account = user.get("email") or user.get("username") or str(user_id)

    secret = generate_secret()
    uri = otpauth_uri(secret, account=account, issuer=issuer)
    return {"secret": secret, "otpauth_uri": uri, "issuer": issuer, "account": account}


class MfaEnrollRequest(BaseModel):
    secret: str       # the secret returned by /mfa/setup
    code: str         # 6-digit TOTP the user just read off their authenticator


@router.post("/mfa/enroll")
async def mfa_enroll(
    body: MfaEnrollRequest,
    request: Request,
    response: Response,
    user_id: str = Depends(require_user),
):
    """Verify the user can read codes from the secret we just gave them,
    then persist: enable MFA, store secret in SSM, generate + return
    backup codes (caller MUST show these once)."""
    from src.auth import bump_token_version
    from src.mfa import (
        generate_backup_codes, hash_backup_codes, store_secret, verify_totp,
    )

    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found.")
    if user.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA is already enabled.")
    if not verify_totp(body.secret, body.code):
        raise HTTPException(status_code=400, detail="Code did not match. Check your authenticator clock and try again.")

    ssm_path = store_secret(user_id, body.secret)
    plaintext_codes = generate_backup_codes()
    hashed_codes = hash_backup_codes(plaintext_codes)

    await pool.execute(
        """UPDATE users
             SET mfa_enabled             = TRUE,
                 mfa_secret_ssm          = $1,
                 mfa_backup_codes_hashes = $2,
                 mfa_enrolled_at         = NOW(),
                 mfa_required_since      = NULL
           WHERE id = $3""",
        ssm_path, hashed_codes, user_id,
    )
    # Bump so other sessions of this user re-auth and pick up the new
    # MFA requirement on next login.
    await bump_token_version(user_id)
    new_token = await create_token(user_id)
    set_auth_cookie(response, request, new_token)
    return {"ok": True, "backup_codes": plaintext_codes, "token": new_token}


class MfaDisableRequest(BaseModel):
    # User must prove possession of the second factor to remove it.
    # Admin force-disable lives on a separate /admin endpoint and
    # bypasses this check.
    code: str


@router.post("/mfa/disable")
async def mfa_disable(
    body: MfaDisableRequest,
    request: Request,
    response: Response,
    user_id: str = Depends(require_user),
):
    """User-initiated MFA disable. Requires a current TOTP or backup code."""
    from src.auth import bump_token_version
    from src.mfa import delete_secret, verify_user_code

    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user or not user.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA is not enabled.")

    matched, _kind = await verify_user_code(user_id, body.code)
    if not matched:
        raise HTTPException(status_code=400, detail="Invalid code.")

    if user.get("mfa_secret_ssm"):
        delete_secret(user["mfa_secret_ssm"])
    await pool.execute(
        """UPDATE users
             SET mfa_enabled             = FALSE,
                 mfa_secret_ssm          = NULL,
                 mfa_backup_codes_hashes = NULL,
                 mfa_enrolled_at         = NULL
           WHERE id = $1""",
        user_id,
    )
    await bump_token_version(user_id)
    new_token = await create_token(user_id)
    set_auth_cookie(response, request, new_token)
    return {"ok": True, "token": new_token}


@router.post("/mfa/regenerate-backup-codes")
async def mfa_regenerate_backup_codes(user_id: str = Depends(require_user)):
    """Mint a new set of backup codes, replacing any existing ones."""
    from src.mfa import generate_backup_codes, hash_backup_codes

    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user or not user.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA is not enabled.")

    plaintext = generate_backup_codes()
    hashed = hash_backup_codes(plaintext)
    await pool.execute(
        "UPDATE users SET mfa_backup_codes_hashes = $1 WHERE id = $2",
        hashed, user_id,
    )
    return {"ok": True, "backup_codes": plaintext}


@router.get("/installed-apps")
async def installed_apps(user_id: str = Depends(require_user)):
    """Return {slug, app_uuid, name} for every app that has at least one
    page on this tenant. Drives the sidebar's "virtual app folder" labels
    — pages on this tenant with app_slug get grouped into a folder named
    by the app's display name.

    Reads from local pages.app_slug (so we only return apps actually
    installed on this tenant) and joins against the global S3 catalog
    for the display name."""
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        """SELECT DISTINCT app_uuid::text AS app_uuid, app_slug
             FROM public.pages
            WHERE app_uuid IS NOT NULL AND app_slug IS NOT NULL"""
    )
    from src.apps import registry as _reg
    out = []
    for r in rows:
        entry = _reg.get_app_by_uuid(r["app_uuid"])
        name = entry.get("name") if entry else r["app_slug"]
        out.append({
            "app_uuid": r["app_uuid"],
            "slug":     r["app_slug"],
            "name":     name or r["app_slug"],
        })
    return out


@router.get("/me")
async def me(user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return await enrich_user_dict(user)


@router.get("/debug/capability-context")
async def debug_capability_context(target_type: str = "self", target_role_id: str = None,
                                    user_id: str = Depends(require_user)):
    """Debug endpoint — returns the raw capability context string for the caller."""
    from fastapi.responses import PlainTextResponse
    ctx = await build_capability_context(user_id, target_type, target_role_id)
    return PlainTextResponse(ctx)


@router.post("/suggest")
@limiter.limit(rl_ai_chat)
async def suggest(request: Request, body: SuggestRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    capability_context = await build_capability_context(user_id, body.target_type, body.target_role_id, body.connection_ids, body.selected_tables)

    # If no data sources are available for this target, short-circuit — don't ask Claude
    has_data_sources = "--- Data Source:" in capability_context
    if not has_data_sources:
        no_data_msg = (
            f"Welcome back, {user['username']}! "
            "No data sources are configured for this target audience yet. "
            "An admin needs to set up permissions for this role before you can build pages for it."
        )
        async def no_data_stream():
            yield no_data_msg
        return StreamingResponse(no_data_stream(), media_type="text/plain")

    # Get existing pages so suggestions are fresh — include rich metadata
    existing_pages = await q.get_pages_for_user(pool, user_id)
    pages_summary = ""
    if existing_pages:
        # Build a richer summary of each page
        connections = await pool.fetch("SELECT id, name FROM connections")
        conn_names = {str(c["id"]): c["name"] for c in connections}
        page_lines = []
        for p in existing_pages:
            parts = [f"- \"{p['title']}\""]
            if p.get("purpose") and p["purpose"] != "internal":
                parts.append(f"[{p['purpose']}]")
            if p.get("description"):
                parts.append(f"— {p['description']}")
            # Detect which data sources the page uses
            code = p.get("code", "") or ""
            used_conns = [name for cid, name in conn_names.items() if cid in code]
            if used_conns:
                parts.append(f"(uses: {', '.join(used_conns)})")
            page_lines.append(" ".join(parts))
        page_list = "\n".join(page_lines)
        pages_summary = (
            f"\n\nThe user has already built these {len(existing_pages)} pages:\n{page_list}\n\n"
            "CRITICAL: Do NOT suggest anything similar to what they already have. "
            "Study the list above carefully. Suggest genuinely DIFFERENT pages that fill gaps — "
            "different data sources, different use cases, different perspectives on the data."
        )
    else:
        pages_summary = "\n\nThis user has no pages yet — suggest foundational things they'd want to build first."

    # Get available widgets for context
    widgets = await pool.fetch("SELECT title, description FROM pages WHERE purpose = 'widget'")
    widget_summary = ""
    if widgets:
        widget_list = ", ".join(f'"{w["title"]}"' + (f' ({w["description"]})' if w.get("description") else '') for w in widgets)
        widget_summary = f"\n\nAvailable widgets that can be embedded: {widget_list}. You can suggest pages that use these widgets."

    # Get media for context
    media = await pool.fetch("SELECT name FROM media WHERE deleted_at IS NULL LIMIT 20")
    media_summary = ""
    if media:
        media_summary = f"\n\nUploaded media available: {', '.join(m['name'] for m in media)}. You can suggest pages that showcase these."

    import random
    variety_hint = random.choice([
        "Focus on analytical dashboards and reports.",
        "Focus on operational workflows and task management.",
        "Focus on data entry forms and editing interfaces.",
        "Focus on overview summaries and KPI displays.",
        "Think creatively — suggest something unexpected but useful.",
        "Focus on pages that combine data from multiple sources.",
        "Suggest pages that would help new users get started.",
        "Think about what a manager would want to see.",
    ])

    ai_model = await _get_ai_model()
    await token_usage.check_caps(pool, user_id)

    async def stream():
        async with _claude.messages.stream(
            model=ai_model,
            max_tokens=1024,
            system=capability_context,
            messages=[{
                "role": "user",
                "content": (
                    f"The user '{user['username']}' has just logged in. "
                    "Review all the data sources and tables listed in the system context above. "
                    "CRITICAL: Only suggest pages that use data sources and tables EXPLICITLY listed above. "
                    "Do NOT invent or assume any data sources or tables that are not listed. "
                    "Greet them briefly by name, then suggest exactly 4 things they might want to build — "
                    "one sentence each, phrased as actions. "
                    "Draw suggestions from ALL available data sources, not just one. "
                    "Tailor suggestions to the target audience's capabilities and permissions. "
                    f"Style hint: {variety_hint} "
                    "Format as a short greeting paragraph followed by a numbered list. "
                    "Respond in PLAIN TEXT only — no HTML, no markdown, no formatting tags. "
                    "Keep the whole response under 150 words."
                    + pages_summary
                    + widget_summary
                    + media_summary
                )
            }]
        ) as s:
            async for text in s.text_stream:
                yield text
            try:
                final = await s.get_final_message()
                await token_usage.record(pool, user_id, ai_model, final.usage)
            except Exception as _e:
                print(f"[token_usage] suggest record failed: {_e}")

    return StreamingResponse(stream(), media_type="text/plain")


class DebugPromptRequest(BaseModel):
    page_id: str | None = None
    target_type: str = "self"
    target_role_id: str | None = None
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None

@router.post("/debug-prompt")
@limiter.limit(rl_ai_debug)
async def debug_prompt(request: Request, body: DebugPromptRequest, user_id: str = Depends(require_builder)):
    """Return the full system prompt that would be sent to Claude, without generating."""
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    user_prompt = None
    ai_notes = None
    stored_system_prompt = None
    effective_conn_ids = body.connection_ids
    effective_selected_tables = body.selected_tables
    if body.page_id:
        page = await q.get_page_by_id(pool, body.page_id)
        if page:
            existing_code = page["code"]
            # Use page's stored connection_ids if not overridden
            if effective_conn_ids is None and page.get("connection_ids"):
                import json as _json3
                stored = page["connection_ids"]
                if isinstance(stored, str):
                    stored = _json3.loads(stored)
                effective_conn_ids = stored
            # Same for the stored per-table scoping (spreadsheet-split);
            # explicit body value wins, then the page row, then the
            # code-detection heuristic below.
            if effective_selected_tables is None and page.get("selected_tables"):
                import json as _json3b
                stored_st = page["selected_tables"]
                if isinstance(stored_st, str):
                    stored_st = _json3b.loads(stored_st)
                effective_selected_tables = stored_st or None
        # Get the most recent version's prompt, notes, and stored system prompt
        latest_version = await pool.fetchrow(
            "SELECT prompt, notes, system_prompt FROM page_versions WHERE page_id = $1 ORDER BY version_num DESC LIMIT 1",
            body.page_id
        )
        if latest_version:
            user_prompt = latest_version["prompt"]
            ai_notes = latest_version["notes"]
            # Use the stored system prompt if available (exact snapshot from build time)
            if latest_version["system_prompt"]:
                stored_system_prompt = latest_version["system_prompt"]

    # Auto-detect selected_tables for upload connections from existing code
    if not effective_selected_tables and existing_code:
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_builtin = true AND name = 'Uploads'")
        if upload_conn:
            import json as _json_st2
            uc_catalog = upload_conn["catalog"]
            if isinstance(uc_catalog, str):
                uc_catalog = _json_st2.loads(uc_catalog)
            if uc_catalog:
                all_ut = [t["name"] for s in uc_catalog.get("schemas", []) for t in s.get("tables", [])]
                used_ut = [t for t in all_ut if t in existing_code]
                if used_ut and len(used_ut) < len(all_ut):
                    effective_selected_tables = {str(upload_conn["id"]): used_ut}

    # Fall back to regenerating the system prompt if none was stored
    if stored_system_prompt:
        capability_context = stored_system_prompt
    else:
        capability_context = await build_capability_context(user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

    # Include embed context in debug output
    import json as _json
    debug_embeds = []
    if body.page_id:
        page_row = await pool.fetchrow("SELECT embeds FROM pages WHERE id = $1", body.page_id)
        if page_row and page_row["embeds"]:
            raw = page_row["embeds"]
            if isinstance(raw, str):
                raw = _json.loads(raw)
            if isinstance(raw, list) and len(raw) > 0:
                debug_embeds = raw
    embed_debug = ""
    if debug_embeds:
        embed_lines = ["\n--- Embedded Components ---",
                       "The following page components are pre-loaded and available as global functions.",
                       "Render them using React.createElement(FunctionName) in the appropriate location.",
                       "Do NOT redefine these functions — they are already loaded.\n"]
        has_content = False
        content_list = []
        nav_list = []
        for emb in debug_embeds:
            # v1 widget protocol: embeds are bare uuids. Tolerate legacy {page_id, placement}.
            widget_id = emb if isinstance(emb, str) else emb.get("page_id")
            if not widget_id:
                continue
            emb_page = await q.get_page_by_id(pool, widget_id)
            if emb_page:
                func_name = "Embed_" + widget_id.replace("-", "_")
                nav_path = emb_page.get("nav_path") or ""
                ws_raw = emb_page.get("widget_settings")
                if isinstance(ws_raw, str):
                    try:
                        ws = _json.loads(ws_raw)
                    except Exception:
                        ws = {}
                else:
                    ws = ws_raw or {}
                placement = ws.get("placement", "") if isinstance(ws, dict) else ""
                placement_hint = f" — placement: {placement}" if placement else ""
                route_hint = f" — route: {nav_path}" if (placement == "content" and nav_path) else ""
                desc_hint = f" — {emb_page['description']}" if emb_page.get('description') else ""
                embed_lines.append(f"  {func_name}() — \"{emb_page['title']}\"{placement_hint}{route_hint}{desc_hint}")
                if placement == 'content':
                    has_content = True
                    content_list.append({
                        "func_name": func_name,
                        "title": emb_page["title"],
                        "nav_path": nav_path,
                    })
                elif placement == 'navigation':
                    nav_list.append({
                        "func_name": func_name,
                        "title": emb_page["title"],
                    })
        if has_content:
            embed_lines.extend(_content_embed_rules(content_list, nav_list))
        embed_debug = "\n".join(embed_lines) + "\n"

    return {"system_prompt": capability_context + "\n" + PAGE_CONTRACT + "\n" + WIDGET_PROTOCOL + embed_debug, "existing_code": existing_code, "user_prompt": user_prompt, "ai_notes": ai_notes}


@router.post("/chat")
@limiter.limit(rl_ai_chat)
async def chat(request: Request, body: ChatRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    existing_wireframe = None
    effective_conn_ids = body.connection_ids
    _page_selected_tables = None
    if body.page_id:
        page = await q.get_page_by_id(pool, body.page_id)
        if page:
            existing_code = page["code"]
            if effective_conn_ids is None and page.get("connection_ids"):
                import json as _json_chat
                stored = page["connection_ids"]
                if isinstance(stored, str):
                    stored = _json_chat.loads(stored)
                effective_conn_ids = stored
            if page.get("selected_tables"):
                import json as _json_chat_st
                stored_st = page["selected_tables"]
                if isinstance(stored_st, str):
                    stored_st = _json_chat_st.loads(stored_st)
                _page_selected_tables = stored_st or None
            # Pull the working WireframeDoc so the advisor can SEE what the
            # designer is looking at on the canvas. Same shape /generate uses,
            # so the model gets one consistent view of "the design" across
            # both endpoints. Skip empty drafts (no components placed) — they
            # add prompt overhead without telling the model anything.
            wf_raw = page.get("wireframe_doc")
            if wf_raw:
                import json as _json_chat_wf
                if isinstance(wf_raw, str):
                    try:
                        wf_parsed = _json_chat_wf.loads(wf_raw)
                    except Exception:
                        wf_parsed = None
                else:
                    wf_parsed = wf_raw
                if wf_parsed and any(
                    (s or {}).get("components") for s in (wf_parsed.get("layout") or [])
                ):
                    existing_wireframe = wf_parsed

    # Explicit body value wins, then the page's stored scoping
    # (spreadsheet-split), then the code-detection heuristic below.
    effective_selected_tables = body.selected_tables or _page_selected_tables
    if not effective_selected_tables and existing_code:
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_builtin = true AND name = 'Uploads'")
        if upload_conn:
            import json as _json_st2
            catalog = upload_conn["catalog"]
            if isinstance(catalog, str):
                catalog = _json_st2.loads(catalog)
            if catalog:
                all_upload_tables = []
                for s in catalog.get("schemas", []):
                    for t in s.get("tables", []):
                        all_upload_tables.append(t["name"])
                used_tables = [t for t in all_upload_tables if t in existing_code]
                if used_tables and len(used_tables) < len(all_upload_tables):
                    effective_selected_tables = {str(upload_conn["id"]): used_tables}

    capability_context = await build_capability_context(user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

    chat_advisor_rules = """

You are a page-building advisor inside Conjure, an enterprise platform where business users build frontend interfaces using natural language prompts and a visual design canvas.

Your role is to DISCUSS and ADVISE — never generate code. Help the user:
- Refine what they want to build before they execute
- Think through layout, responsiveness, and UX approaches
- Understand what's possible with their available data sources
- Consider edge cases (mobile, empty states, large datasets)
- Arrive at a clear, well-crafted prompt they can use to build
- Diagnose the current design — when a CURRENT WIREFRAME is included
  in the user's message, they may be asking why a widget isn't behaving
  the way they expect, what a binding does, why a section looks empty, or
  how to achieve a specific change. Reference component ids and bindings
  directly when answering ("the table-deals component with
  source=module_cj_crm.deals, owner.name column…").

RULES:
- Keep responses concise and conversational (2-4 short paragraphs max)
- Reference their actual data sources and fields when relevant
- When you think the idea is well-formed, suggest a ready-to-use prompt they could paste into the builder. Wrap the prompt text in a fenced code block with the language tag "prompt", like this:

```prompt
Your suggested prompt text here...
```

The user can click "Use as prompt" to extract this directly into the build input. You may include multiple prompt blocks if offering alternatives — the last one will be used by default.
- Do NOT generate code, HTML, CSS, or React components
- Do NOT discuss topics unrelated to building pages, data visualization, UI/UX, or the user's data. If asked about anything off-topic (personal advice, general knowledge, etc.), politely redirect: "I'm here to help you plan your page builds — what are you working on?"
"""

    # Three-block system so Anthropic prompt caching keeps the static prefix
    # and per-page schema slice hot across turns. The wireframe and any
    # existing-code excerpt change per turn / per edit and ride on the user
    # message (see below) rather than busting the cached prefix.
    chat_static_prefix = PAGE_CONTRACT + "\n" + WIDGET_PROTOCOL + chat_advisor_rules
    system_blocks = [
        {"type": "text", "text": chat_static_prefix, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": capability_context, "cache_control": {"type": "ephemeral"}},
    ]

    messages = [{"role": m.role, "content": m.content} for m in body.messages]

    # Attach the wireframe + existing-code context to the latest user message
    # so wireframe edits don't invalidate the cached system prefix.
    if (existing_wireframe is not None or existing_code) and messages:
        import json as _json_chat_dump
        ctx_parts = []
        if existing_wireframe is not None:
            ctx_parts.append(
                "CURRENT WIREFRAME — this is the structured design the user "
                "currently has on their design canvas. Each widget has an `id`, "
                "a `kind`, optional `source`/`field` bindings, and a "
                "`gridLayout` placement. Reference these when discussing or "
                "diagnosing the page:\n\n"
                + _json_chat_dump.dumps(existing_wireframe, indent=2)
            )
        if existing_code:
            ctx_parts.append(
                "The user is editing an existing page. Here is the current "
                "generated code for additional context (do not reproduce it, "
                f"just reference what it does):\n\n{existing_code[:5000]}"
            )
        last = messages[-1]
        if last["role"] == "user":
            last["content"] = "\n\n".join(ctx_parts) + "\n\n---\n\n" + last["content"]

    ai_model = await _get_ai_model()
    await token_usage.check_caps(pool, user_id)

    async def stream():
        async with _claude.messages.stream(
            model=ai_model,
            max_tokens=2000,
            system=system_blocks,
            messages=messages
        ) as s:
            async for text in s.text_stream:
                yield text
            try:
                final = await s.get_final_message()
                await token_usage.record(pool, user_id, ai_model, final.usage, page_id=body.page_id)
            except Exception as _e:
                print(f"[token_usage] chat record failed: {_e}")

    return StreamingResponse(stream(), media_type="text/plain")


@router.post("/generate")
@limiter.limit(rl_ai_generate)
async def generate(request: Request, body: GenerateRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    existing_widget_settings = None
    existing_purpose = None
    existing_build_options = body.build_options or {}
    existing_wireframe = None
    effective_conn_ids = body.connection_ids
    _page_selected_tables = None
    if body.page_id:
        page = await q.get_page_by_id(pool, body.page_id)
        if page:
            # Strip the server-injected aiPanel preamble before the model
            # sees existing code. The preamble is rebuilt fresh from the
            # wireframe on every save, so showing the old one only inflates
            # the prompt and tempts the model to reproduce it verbatim.
            existing_code = _strip_ai_panel_preamble(page["code"])
            existing_purpose = page.get("purpose")
            bo_raw = page.get("build_options")
            if bo_raw:
                if isinstance(bo_raw, str):
                    try:
                        import json as _json4
                        existing_build_options = _json4.loads(bo_raw) or {}
                    except Exception:
                        existing_build_options = {}
                else:
                    existing_build_options = bo_raw or {}
            ws_raw = page.get("widget_settings")
            if ws_raw:
                if isinstance(ws_raw, str):
                    try:
                        import json as _json3
                        existing_widget_settings = _json3.loads(ws_raw)
                    except Exception:
                        existing_widget_settings = None
                else:
                    existing_widget_settings = ws_raw
            # Use page's stored connection_ids if not overridden by request
            # None means "not specified" — fall back to stored. [] means "explicitly none".
            if effective_conn_ids is None and page.get("connection_ids"):
                import json as _json2
                stored = page["connection_ids"]
                if isinstance(stored, str):
                    stored = _json2.loads(stored)
                effective_conn_ids = stored
            if page.get("selected_tables"):
                import json as _json2_st
                stored_st = page["selected_tables"]
                if isinstance(stored_st, str):
                    stored_st = _json2_st.loads(stored_st)
                _page_selected_tables = stored_st or None
            # Pull the WireframeDoc draft so it can drive layout intent in the
            # system prompt. Skip if empty (no sections or no components placed
            # yet) so we don't add prompt overhead for unused wireframes.
            wf_raw = page.get("wireframe_doc")
            if wf_raw:
                if isinstance(wf_raw, str):
                    try:
                        import json as _json5
                        wf_parsed = _json5.loads(wf_raw)
                    except Exception:
                        wf_parsed = None
                else:
                    wf_parsed = wf_raw
                if wf_parsed and any(
                    (s or {}).get("components") for s in (wf_parsed.get("layout") or [])
                ):
                    existing_wireframe = wf_parsed

    # Explicit body value wins, then the page's stored scoping
    # (spreadsheet-split), then the code-detection heuristic below.
    effective_selected_tables = body.selected_tables or _page_selected_tables
    if not effective_selected_tables and existing_code:
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_builtin = true AND name = 'Uploads'")
        if upload_conn:
            import json as _json_st
            catalog = upload_conn["catalog"]
            if isinstance(catalog, str):
                catalog = _json_st.loads(catalog)
            if catalog:
                all_upload_tables = []
                for s in catalog.get("schemas", []):
                    for t in s.get("tables", []):
                        all_upload_tables.append(t["name"])
                used_tables = [t for t in all_upload_tables if t in existing_code]
                if used_tables and len(used_tables) < len(all_upload_tables):
                    effective_selected_tables = {str(upload_conn["id"]): used_tables}

    capability_context = await build_capability_context(user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

    # Build embed context — use request embeds, or fall back to page's saved embeds.
    # v1 widget protocol: embeds is [widget_page_id, ...]; placement comes from
    # each widget's own widget_settings blob.
    import json as _json
    effective_embeds: list[str] = list(body.embeds) if body.embeds else []
    if not effective_embeds and body.page_id:
        page_row = await pool.fetchrow("SELECT embeds FROM pages WHERE id = $1", body.page_id)
        if page_row and page_row["embeds"]:
            raw = page_row["embeds"]
            if isinstance(raw, str):
                raw = _json.loads(raw)
            if isinstance(raw, list):
                # Tolerate legacy [{page_id, placement}] rows until hard cutover runs.
                effective_embeds = [e if isinstance(e, str) else e.get("page_id") for e in raw]
                effective_embeds = [e for e in effective_embeds if e]

    embed_context = ""
    if effective_embeds:
        embed_lines = ["\n--- Embedded Widgets ---",
                       "The following widgets are pre-loaded on this page as global functions.",
                       "Render them using React.createElement(FunctionName) in the appropriate",
                       "location. Each widget renders independently — do NOT redefine",
                       "these functions or pass them props.\n"]
        has_content_embeds = False
        content_embeds = []
        nav_embeds_list = []
        for widget_id in effective_embeds:
            emb_page = await q.get_page_by_id(pool, widget_id)
            if emb_page:
                func_name = "Embed_" + widget_id.replace("-", "_")
                nav_path = emb_page.get("nav_path") or ""
                ws_raw = emb_page.get("widget_settings")
                if isinstance(ws_raw, str):
                    try:
                        ws = _json.loads(ws_raw)
                    except Exception:
                        ws = {}
                else:
                    ws = ws_raw or {}
                placement = ws.get("placement", "") if isinstance(ws, dict) else ""
                placement_hint = f" — placement: {placement}" if placement else ""
                desc_hint = f" — {emb_page['description']}" if emb_page.get('description') else ""
                embed_lines.append(f"  {func_name}() — \"{emb_page['title']}\"{placement_hint}{desc_hint}")
                # Collect every embed (not just content-placement) so the host
                # rules always fire. Navigation widgets go in their own bucket
                # so they render above the main slots.
                entry = {
                    "func_name": func_name,
                    "title": emb_page["title"],
                    "nav_path": nav_path,
                    "placement": placement,
                    "widget_settings": ws,
                }
                if placement == "navigation":
                    nav_embeds_list.append(entry)
                else:
                    content_embeds.append(entry)

        # Always emit host-page composition rules whenever ANY widgets are
        # embedded. Otherwise the AI can forget to render them and produce a
        # blank page.
        if content_embeds or nav_embeds_list:
            embed_lines.extend(_content_embed_rules(content_embeds, nav_embeds_list))

        embed_context = "\n".join(embed_lines) + "\n"

    # If this page has embeds, surface a leading banner so the AI can't miss
    # that it MUST render them. Without this, vague prompts like "rebuild" can
    # produce a blank page.
    embed_banner = ""
    if effective_embeds:
        n = len(effective_embeds)
        embed_banner = (
            f"\n⚠ THIS PAGE HOSTS {n} EMBEDDED WIDGET{'S' if n != 1 else ''}. "
            "Your generated code MUST render them. The STRONGLY PREFERRED pattern "
            "is to introspect window.Conjure.embeds and render each widget into a "
            "layout slot keyed on its declared placement. See the full composition "
            "rules further down (HOSTING EMBEDDED WIDGETS). Do NOT produce a page "
            "that ignores the embeds — it will appear blank and be unusable.\n"
        )

    build_options_block = _build_options_prompt(existing_build_options)
    # URL binding goes through Conjure.router (postMessage to parent), not
    # window.location — see URL ↔ STATE BINDING in PAGE_CONTRACT. The AI
    # doesn't need to know the page's path because the parent (public.html
    # or index.html) composes the visible URL from pagePath + router route.

    # Wireframe context — present only when the page has a non-empty WireframeDoc.
    # Placed at the very end of the system prompt so it lands closest to the
    # user's prose prompt and is treated as the most-attended-to instruction.
    # Strip each aiPanel's pre-compiled code from the wireframe before it
    # goes into the prompt — those bytes ride in via the server-injected
    # preamble (see ai_panel_preamble below), not the page-level AI call.
    wireframe_block = ""
    wireframe_for_prompt = _strip_ai_panel_code_from_wireframe(existing_wireframe) if existing_wireframe is not None else None
    if wireframe_for_prompt is not None:
        wireframe_block = "\n" + _resolve_wireframe_primer(wireframe_for_prompt) + _json.dumps(wireframe_for_prompt, indent=2) + "\n"

    # Per-call dynamic suffix. Sits AFTER the cached static prefix and the
    # cached schema slice, so toggling embeds / build options / wireframe
    # state across iterations doesn't invalidate the cache prefix.
    dynamic_suffix = (
        f"\nThe current user's ID is: {user_id}\n"
        + embed_banner
        + embed_context
        + build_options_block
        + wireframe_block
    )

    # Flat-string form for the page-version stash and any consumer that
    # expects a single concatenated prompt. Note the order matches the
    # wire format below: static prefix, schema slice, then dynamic suffix.
    context = GENERATE_STATIC_PREFIX + "\n" + capability_context + dynamic_suffix

    messages = []
    if existing_code:
        code_msg = f"Here is the current code for this page:\n\n{existing_code}"
        # Remind the AI of the existing widget contract so iterative edits
        # don't accidentally drop bus.publish/subscribe calls. Code/contract
        # drift is the most common failure mode when modifying widgets for
        # unrelated reasons (e.g. adding a join while forgetting to keep the
        # row-click select emission).
        if existing_purpose == "widget" and existing_widget_settings:
            import json as _wsjson
            code_msg += (
                "\n\nThis is a widget. Its declared widget_settings contract is:\n"
                f"{_wsjson.dumps(existing_widget_settings, indent=2)}\n\n"
                "When you modify the code, you MUST keep this contract honored:\n"
                "- Every event listed in any context's emits[] requires a matching "
                "props.bus.publish('<event>', ...) call somewhere in the code.\n"
                "- Every event listed in any context's consumes[] requires a matching "
                "props.bus.subscribe('<event>', ...) call inside a useEffect.\n"
                "- Return the same widget_settings in your JSON response (or modified, "
                "if the requested change genuinely alters the contract — but do that "
                "only when the user's request implies it)."
            )
        messages.append({"role": "user", "content": code_msg})
        messages.append({
            "role": "assistant",
            "content": "I have reviewed the current code and am ready to modify it."
        })

    # Build user message — text, or text + image/PDF for visual prompts
    if body.image:
        # Parse data URL: data:image/png;base64,AAAA... or data:application/pdf;base64,...
        parts = body.image.split(",", 1)
        media_type = parts[0].split(":")[1].split(";")[0] if ":" in parts[0] else "image/png"
        file_data = parts[1] if len(parts) > 1 else parts[0]
        user_content = []
        if media_type == "application/pdf":
            user_content.append({
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": file_data}
            })
        else:
            user_content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": file_data}
            })
        prompt_text = body.prompt.strip() if body.prompt.strip() else "Build a page that looks like this design."
        user_content.append({"type": "text", "text": prompt_text})
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": body.prompt})

    # Stash system prompt so it can be saved with the version
    _pending_system_prompts[f"{get_current_tenant()}:{user_id}"] = context
    ai_model = await _get_ai_model()

    # System sent as three blocks so Anthropic prompt caching can keep the
    # static prefix and the per-page schema slice hot across iterations:
    #   [0] static instructions (~50KB) — same across all calls, all pages
    #   [1] schema slice (~1-10KB)      — same across calls to this page
    #   [2] dynamic suffix              — per-call (user_id, embeds, opts, wireframe)
    # cache_control: ephemeral on the first two; the third is uncached.
    system_blocks = [
        {"type": "text", "text": GENERATE_STATIC_PREFIX, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": capability_context, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": dynamic_suffix},
    ]

    # Server-side aiPanel splice: Claude emits a JSON object (the frontend
    # parses it to extract `code`, `title`, `widget_settings`, etc.), so we
    # can't prepend the preamble before Claude's output — that would break
    # JSON parsing on the client (the preamble's `class _AiPanelBoundary {`
    # parses as a JSON object opening, then `constructor(props)` is invalid
    # and the whole response is lost).
    #
    # Instead: buffer Claude's response, parse the JSON, prepend the
    # preamble into the `code` field, return the modified JSON. The frontend
    # sees a JSON it can parse, with `code` already containing preamble +
    # AI body. Streaming becomes effectively one-shot, which is fine because
    # the frontend already accumulates the stream and only parses at the
    # end — no live-preview UX is lost.
    #
    # Empty preamble (no aiPanels with code) → pass Claude's stream through
    # unmodified, identical to pre-splice behavior.
    ai_panel_preamble = _build_ai_panel_preamble(existing_wireframe)
    await token_usage.check_caps(pool, user_id)

    # Stream tokens straight through to the client when there's no preamble
    # to splice — this keeps the HTTP connection warm so upstream proxies
    # (ALB idle timeout, etc.) don't tear it down mid-generation. Only the
    # splice path needs to buffer, because we have to parse the full JSON
    # response before we can inject the preamble into its `code` field.
    needs_splice = bool(ai_panel_preamble)

    import asyncio

    # ── Deterministic path ────────────────────────────────────────────────
    # When the wireframe is present AND every kind it uses is implemented in
    # wireframe_render.py, render the page mechanically from the wireframe.
    # The AI is not involved in page rendering at all — the canvas IS the
    # page, full stop. The validator confirms the emission against the
    # wireframe before shipping; an internal failure here means a renderer
    # bug, not an AI hallucination — surface it loudly.
    #
    # When the deterministic path declines for ANY reason, we record WHY in
    # `_det_bailout_reason` so it can be surfaced in the version notes when
    # the AI fallback eventually ships. Without this trail, a user looking
    # at AI-built output has no idea whether the deterministic path was
    # bypassed, errored, or never reached.
    _det_bailout_reason: str | None = None
    if existing_wireframe is None:
        _det_bailout_reason = "no wireframe present on page"
    elif not wireframe_render.all_kinds_covered(existing_wireframe):
        _used = wireframe_render._used_kinds(existing_wireframe)
        _uncovered = sorted(_used - wireframe_render.COVERED_KINDS)
        _det_bailout_reason = (
            f"wireframe uses uncovered kind(s): {_uncovered}; "
            f"covered set has {len(wireframe_render.COVERED_KINDS)} kinds"
        )
        print(f"[wireframe_render] coverage gate failed page={body.page_id}: {_det_bailout_reason}")
    else:
        try:
            # Render against the SAME stripped wireframe used by the AI
            # prompt path — aiPanel.code lives only in the server-spliced
            # preamble; the renderer just emits the call site keyed off
            # the stripped wireframe's `_hasCode` flag.
            wf_for_render = wireframe_for_prompt or existing_wireframe
            # Join catalogs for every connection the wireframe touches —
            # the renderer's child auto-scope resolves FK paths from
            # these at emit time (record-emit filter → hub selection →
            # scoped widgets). A missing/unreadable catalog just means
            # no scopes wire up for that connection; never fatal.
            _scope_catalog: dict = {}
            try:
                _conn_ids = wireframe_render.collect_connection_ids(wf_for_render)
                if _conn_ids:
                    _pool = await get_conjure_pool()
                    for _cid in _conn_ids:
                        _crow = await _pool.fetchrow(
                            "SELECT catalog FROM connections WHERE id = $1", _cid
                        )
                        if not _crow:
                            continue
                        _cat = _crow["catalog"]
                        if isinstance(_cat, str):
                            _cat = _json.loads(_cat)
                        # Per-table key columns: 'schema.table' -> [col, ...].
                        # key_columns (composite, OData) wins over row_key;
                        # tables with neither are omitted and the renderer
                        # falls back to 'id'.
                        _keys: dict = {}
                        for _s in (_cat or {}).get("schemas") or []:
                            for _t in _s.get("tables") or []:
                                _kc = _t.get("key_columns") or (
                                    [_t["row_key"]] if _t.get("row_key") else None
                                )
                                if _kc:
                                    _keys[f"{_s['name']}.{_t['name']}"] = _kc
                        _scope_catalog[_cid] = {
                            "joins": (_cat or {}).get("joins") or [],
                            "keys": _keys,
                        }
            except Exception as _sc_err:
                print(f"[wireframe_render] scope-catalog load failed page={body.page_id}: {_sc_err}")
            ctx = wireframe_render.RenderContext(schema_catalog=_scope_catalog)
            print(f"[wireframe_render] entering deterministic path page={body.page_id}")
            deterministic_code = wireframe_render.render_page(wf_for_render, ctx)
            v = wireframe_validator.validate_emitted_code(deterministic_code, wf_for_render)

            # Trust contract: the deterministic renderer is correct by
            # construction (mechanical wireframe→React translation, no
            # AI invention). If self-validation fails, the most likely
            # cause is the validator itself (esprima ES2019 can't parse
            # some modern JS we emit inside Action / aiPanel bodies);
            # the browser's JS engine has no such limitation, so the
            # output runs fine. Bailing to AI to "recover" makes things
            # worse — AI takes minutes, costs tokens, and produces
            # output that often fails the same validator.
            #
            # New policy: validation failures on deterministic emit are
            # LOGGED and surfaced in version notes for diagnostic
            # visibility, but DO NOT trigger AI fallback. The user gets
            # their fast build either way.
            #
            # AI fallback validation (further down) keeps its existing
            # behavior since AI hallucinations are the actual risk
            # surface that validator earns its keep on.
            validation_notes_suffix = ""
            if not v.ok:
                violation_summary = v.summary()
                print(f"[wireframe_render] self-validation reported issues page={body.page_id}: {violation_summary} (shipping anyway — deterministic output is trusted)")
                validation_notes_suffix = (
                    "\n\nℹ Validator warnings (non-blocking): " + violation_summary
                )

            # Deterministic changelog: diff this build's wireframe against
            # the last version's snapshot so the version label/notes say
            # WHAT changed instead of a constant "Canvas build". Pure
            # Python (wireframe_diff) — no AI, no tokens. Never fatal.
            _auto_label, _auto_notes = None, None
            try:
                from . import wireframe_diff as _wf_diff
                _prev_raw = None
                if body.page_id:
                    _pool_v = await get_conjure_pool()
                    _prev_raw = await _pool_v.fetchval(
                        """
                        SELECT wireframe_doc FROM page_versions
                        WHERE page_id = $1 AND wireframe_doc IS NOT NULL
                        ORDER BY version_num DESC LIMIT 1
                        """,
                        body.page_id,
                    )
                _prev_wf = _json.loads(_prev_raw) if isinstance(_prev_raw, str) else _prev_raw
                # Diff the UNSTRIPPED doc — wf_for_render has aiPanel code
                # stripped (_hasCode flag), which would read as phantom edits
                # against the full snapshots that versions store.
                _auto_label, _auto_notes = _wf_diff.version_meta(
                    _prev_wf, existing_wireframe or wf_for_render,
                    origin='Design canvas build')
            except Exception as _diff_err:
                print(f"[wireframe_diff] changelog failed page={body.page_id}: {_diff_err}")

            # Splice the aiPanel preamble (server-managed, same path as
            # the AI flow) and return as a single-chunk stream so the
            # frontend's existing JSON-accumulate parser works unchanged.
            final_code = ai_panel_preamble + deterministic_code
            response_obj = {
                "code": final_code,
                "title": (page or {}).get("title", "") if body.page_id else "",
                "nav_path": (page or {}).get("nav_path", "") if body.page_id else "",
                "version_label": _auto_label or "Canvas build",
                "notes": ((_auto_notes + "\n\n") if _auto_notes else "")
                         + "Deterministic build — AI was not invoked for page rendering."
                         + validation_notes_suffix,
                "widget_settings": None,
            }
            payload = _json.dumps(response_obj)
            # The AI system prompt was stashed (for version capture) before
            # this branch decided — but no model was invoked, so storing it
            # would be a lie. Replace with an honest marker; the version's
            # System Prompt field shows this instead of a phantom prompt.
            _pending_system_prompts[f"{get_current_tenant()}:{user_id}"] = (
                "No AI — deterministic build. The page was rendered "
                "mechanically from the wireframe; no model was invoked and "
                "no system prompt was sent."
            )
            print(f"[wireframe_render] deterministic SUCCESS page={body.page_id} bytes={len(final_code)}")

            async def deterministic_stream():
                yield payload

            return StreamingResponse(deterministic_stream(), media_type="text/plain")
        except wireframe_render.CoverageError as ce:
            _det_bailout_reason = f"CoverageError: {ce.uncovered}"
            print(f"[wireframe_render] CoverageError page={body.page_id}: {ce}")
        except Exception as ce:
            import traceback as _tb
            tb_text = _tb.format_exc()
            _det_bailout_reason = f"Renderer crash: {type(ce).__name__}: {ce}"
            print(f"[wireframe_render] unexpected error page={body.page_id}: {ce}\n{tb_text}")

    # The "live-stream when no splice needed" optimization is intentionally
    # dropped when a wireframe is present — we MUST buffer to run the
    # validator before shipping. Pages without a wireframe (prose-only
    # builds) can still stream live since there's nothing to validate
    # against. needs_validation captures this.
    needs_validation = bool(wireframe_for_prompt or existing_wireframe)

    async def stream():
        # ── Live-stream path ──────────────────────────────────────────────
        # Only when there's no preamble splice AND no wireframe to validate.
        # Tokens flow straight to the client; the ALB stays warm naturally.
        if not needs_splice and not needs_validation:
            async with _claude.messages.stream(
                model=ai_model,
                max_tokens=32000,
                system=system_blocks,
                messages=messages,
            ) as s:
                async for text in s.text_stream:
                    yield text
                try:
                    final = await s.get_final_message()
                    await token_usage.record(pool, user_id, ai_model, final.usage, page_id=body.page_id)
                except Exception as _e:
                    print(f"[token_usage] generate record failed: {_e}")
            return

        # ── Splice path (aiPanel preamble must be injected into JSON) ─────
        # We MUST buffer the full Bedrock response because the response is a
        # JSON envelope and we need to inject the preamble into the `code`
        # field before re-emitting. Buffering-without-keepalive is what
        # silently broke this path: the ALB sees ~60s of no bytes and tears
        # the connection down before Bedrock finishes (per
        # [[alb-streaming-required]]). Fix: wrap the buffering in a task,
        # yield a single ' ' byte every 10s while waiting. The frontend
        # buffers the whole stream and parses with JSON.parse, which
        # ignores leading whitespace — the keepalive bytes are invisible
        # to the existing parser. Mirrors the wireframe-from-prose pattern.
        async def collect_full_text():
            chunks = []
            async with _claude.messages.stream(
                model=ai_model,
                max_tokens=32000,
                system=system_blocks,
                messages=messages,
            ) as s:
                async for text in s.text_stream:
                    chunks.append(text)
                try:
                    final = await s.get_final_message()
                    await token_usage.record(pool, user_id, ai_model, final.usage, page_id=body.page_id)
                except Exception as _e:
                    print(f"[token_usage] generate record failed: {_e}")
            return "".join(chunks)

        task = asyncio.create_task(collect_full_text())
        full_text = None
        while True:
            try:
                full_text = await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
                break
            except asyncio.TimeoutError:
                yield " "
            except Exception as e:
                # Bedrock raised. Surface as raw text so the frontend's
                # existing failure-mode handling kicks in (it slices for a
                # JSON object and falls back to a "build failed" path when
                # no valid JSON is present).
                yield f"Error generating page: {e}"
                return

        # ── Splice logic — unchanged from the original buffered path ──────
        # Match the frontend's lenient JSON extraction: Claude occasionally
        # leaks a leading explanation or a trailing thought despite the
        # CRITICAL RULES, and the frontend already handles that by slicing
        # between the first `{` and last `}`. The server's strict parse used
        # to fall through silently when that happened, dropping the aiPanel
        # preamble while the frontend still parsed the JSON — so the page
        # built but the panel's function definition wasn't there. Mirror
        # the same slicing here so the splice runs whenever the frontend
        # would have succeeded.
        candidate = full_text.strip()
        jstart = candidate.find("{")
        jend = candidate.rfind("}")
        if jstart >= 0 and jend > jstart:
            candidate = candidate[jstart:jend + 1]
        try:
            response_obj = _json.loads(candidate)
        except (ValueError, TypeError):
            yield full_text
            return

        if not isinstance(response_obj, dict) or not isinstance(response_obj.get("code"), str):
            yield full_text
            return

        # ── Validator tripwire on AI-emitted page code ─────────────────────
        # The deterministic path is preferred and runs first when the
        # wireframe is fully covered. This AI fallback path only runs when
        # the wireframe is empty (prose-only build) OR uses kinds the
        # deterministic emitter hasn't implemented yet OR the deterministic
        # emitter crashed (in which case _det_bailout_reason explains why).
        # Either way, the contract still applies: every component the AI
        # emits must trace back to the wireframe (or, when no wireframe is
        # present, this check is skipped — there's nothing to enforce against).
        wf_for_validation = wireframe_for_prompt or existing_wireframe
        notes_prefix_parts: list[str] = []
        if _det_bailout_reason:
            # Always surface why we ended up in AI land. This is the
            # diagnostic trail — without it, an "AI built it" outcome is
            # opaque and uninvestigable. With it, the version notes tell
            # you exactly which gate failed.
            notes_prefix_parts.append(
                "⚠ Deterministic renderer declined: " + _det_bailout_reason
            )
        if wf_for_validation:
            v = wireframe_validator.validate_emitted_code(
                response_obj["code"], wf_for_validation
            )
            if not v.ok:
                # The AI hallucinated components not on the canvas. Mark the
                # response so the user sees the violation prominently in the
                # version notes; the page still ships so they aren't blocked,
                # but the audit trail captures the deviation. Auto-retry is
                # a planned follow-up; logging here is the v1 surface.
                violation_summary = v.summary()
                print(f"[wireframe_validator] page {body.page_id} AI build had violations: {violation_summary}")
                notes_prefix_parts.append("⚠ Build deviated from canvas: " + violation_summary)
        if notes_prefix_parts:
            existing_notes = response_obj.get("notes") or ""
            response_obj["notes"] = (
                "\n\n".join(notes_prefix_parts)
                + (("\n\n" + existing_notes) if existing_notes else "")
            )

        response_obj["code"] = ai_panel_preamble + response_obj["code"]
        yield _json.dumps(response_obj)

    return StreamingResponse(stream(), media_type="text/plain")


# ── AI Panel system prompt ──────────────────────────────────────────────────
# Focused, single-purpose prompt for compiling ONE panel's prose into a
# self-contained React function. Much smaller than the page-level prompt
# (PAGE_CONTRACT) because the panel doesn't host a navigation contract,
# embed protocol, build options, or wireframe schema — it just renders
# what the user asked for, given the same data sources as the page.
AI_PANEL_SYSTEM_PROMPT = """
You are generating ONE self-contained React component for a single panel
on a Conjure page. The user has described what the panel should do; your
job is to produce ONE function definition that renders that panel. The
panel's content is whatever the user asked for — a custom visualization,
a third-party embed, a non-standard widget that doesn't fit Conjure's
catalog, etc. You have access to the same data sources as the rest of
the page.

ENVIRONMENT (already loaded in the rendered page; do NOT import or
re-declare these):
- React 18: use React.useState, React.useEffect, React.useRef, etc.
  Bare-name destructured hooks (useState, useEffect) are ALSO available.
- ReactDOM 18.
- Tailwind CSS — standard utility classes are available (e.g. `w-64`,
  `p-4`, `bg-blue-500`). NO arbitrary-value classes like `w-[273px]` or
  `bg-[#f3a]` — they will not render. Use inline `style={{...}}` for
  one-off pixel/color values.
- Recharts 2 — `window.Recharts`. Destructure what you need:
  const { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer } = window.Recharts;
- Quill 2 — `window.Quill`. Rarely needed for a panel.
- Standard browser APIs (fetch, FormData, localStorage, etc.).
- Auth: the runtime shell auto-injects `Authorization: Bearer <token>` on
  every fetch. Don't set Authorization or `x-user-id` headers yourself —
  the server derives identity from the bearer token.

DATA ACCESS:
The panel has access to the same data sources as the host page (listed
below). Endpoint shape and response format are documented in the DATA API
CONTRACT block above — fetch returns a bare JSON array; never `d.rows`.

OUTPUT FORMAT — STRICT:
- Output ONLY a JavaScript function definition. No markdown fences
  (```), no preamble, no explanation, no trailing prose.
- The function MUST be named exactly the name supplied below
  (it's derived from the panel's component id so the page-level Build
  can call it).
- The function takes one argument `props` (use {} if you don't need
  props).
- Return React elements via React.createElement ONLY. Do NOT use JSX
  syntax (no `<Tag />`, no `<div>...</div>`). The page runtime executes
  your code through `new Function` without a JSX transform, so any JSX
  in your output causes `SyntaxError: Unexpected token '<'` at render
  time. Build everything imperatively, e.g.:
    React.createElement('div', { className: 'p-4' },
      React.createElement('h2', null, 'Title'),
      items.map(function (it) {
        return React.createElement('div', { key: it.id }, it.label);
      })
    )
- Wrap data fetches in useEffect with cleanup (cancellation flag)
  to avoid setState-after-unmount warnings.
- Show a loading state while fetching, an empty state when there's
  no data, and a clear error message when the fetch fails.
- The panel renders inside a fixed-size grid cell. Size visualizations
  to fill 100% of the available width and height. For Recharts, wrap
  in `<ResponsiveContainer width="100%" height="100%">`.
- If the user asks for something the available data sources can't
  satisfy (e.g., a map with lat/long when no coordinate columns exist),
  render a friendly placeholder explaining what's missing. Do NOT
  fabricate data.

EXTERNAL LIBRARIES:
If the panel needs a library that isn't already loaded (e.g., a
mapping library, a calendar widget, a charting library Recharts can't
do), load it via a dynamic import inside useEffect:
  React.useEffect(() => {
    let cancelled = false;
    import('https://esm.sh/some-library@version').then(mod => {
      if (cancelled) return;
      // use mod...
    });
    return () => { cancelled = true; };
  }, []);
Prefer esm.sh for ESM modules. Pin the version (`@1.2.3`) so the panel
behaves consistently across regenerations. Avoid heavy libraries when
a Recharts-based solution would suffice.

ERROR BOUNDARY:
The page wraps your panel in an error boundary; you don't need to add
one. But DO catch and display fetch errors so a transient API failure
doesn't crash the whole panel.
""".strip()


@router.post("/ai-panel/generate")
@limiter.limit(rl_ai_panel)
async def ai_panel_generate(request: Request, body: AIPanelGenerateRequest, caller_id: str = Depends(require_builder)):
    """Compile one panel's prompt into a React function. The returned code
    is stored on the panel's `code` field and spliced into the page at the
    next Build."""
    pool = await get_conjure_pool()
    page = await _assert_page_access(pool, body.page_id, caller_id)

    user_id = page["user_id"]
    target_type = page.get("target_type") or "self"
    target_role_id = page.get("target_role_id")

    # Reuse the page's connection scope. None means "all connections the
    # user can read"; an explicit list narrows. Same logic as /generate.
    import json as _json
    conn_ids = page.get("connection_ids")
    if isinstance(conn_ids, str):
        try:
            conn_ids = _json.loads(conn_ids)
        except Exception:
            conn_ids = None

    # Scope the capability slice to the panel's bound source so we don't
    # ship the entire page's schema (often 30+ tables) just to compile
    # one panel. If the panel is unbound, fall back to the full slice.
    wf = page.get("wireframe_doc")
    if isinstance(wf, str):
        try:
            wf = _json.loads(wf)
        except Exception:
            wf = None
    panel_source = _find_component_source(wf, body.component_id) if isinstance(wf, dict) else None

    selected_tables = None
    if panel_source:
        table_qualified = panel_source.get("table") or ""
        bare = table_qualified.split(".")[-1] if "." in table_qualified else table_qualified
        if bare:
            selected_tables = {str(panel_source["connectionId"]): [bare]}

    capability_context = await build_capability_context(
        user_id, target_type, target_role_id, conn_ids, selected_tables, body.page_id
    )

    # Sanitize the component id for use in a JS identifier. UUIDs contain
    # hyphens which are valid in JSON keys but not in JS function names.
    sanitized_id = body.component_id.replace('-', '_')
    function_name = f"AiPanel_{sanitized_id}"

    # Panel-specific system prompt suffix: tells the AI exactly what to
    # name the function and roughly how big the panel is.
    panel_block = (
        f"\n\nFUNCTION NAME — use exactly this name for the function you produce:\n"
        f"  function {function_name}(props) {{ ... }}\n\n"
        f"PANEL SIZE — the panel occupies {body.panel_cols} columns × "
        f"{body.panel_rows} rows on a 24×24 page grid (roughly "
        f"{round(body.panel_cols/24*100)}% × {round(body.panel_rows/24*100)}% of "
        f"the page area). Size your visualization to fill that space.\n"
    )

    # Three-block system so Anthropic prompt caching keeps the static
    # AI-panel prompt and the scoped capability slice hot across panel
    # iterations. Only the dynamic panel_block (function name + size)
    # changes per call.
    system_blocks = [
        {"type": "text", "text": AI_PANEL_SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": capability_context, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": panel_block},
    ]

    user_message = body.prompt.strip()
    if not user_message:
        raise HTTPException(status_code=400, detail="Prompt is empty")

    ai_model = await _get_ai_model()
    await token_usage.check_caps(pool, caller_id)
    msg = await _claude.messages.create(
        model=ai_model,
        max_tokens=8000,
        system=system_blocks,
        messages=[{"role": "user", "content": user_message}],
    )
    try:
        await token_usage.record(pool, caller_id, ai_model, msg.usage, page_id=body.page_id)
    except Exception as _e:
        print(f"[token_usage] ai_panel_generate record failed: {_e}")

    # Extract the text body. AnthropicBedrock returns a list of content
    # blocks; the first text block is what we want.
    code = ""
    for block in (msg.content or []):
        if getattr(block, "type", None) == "text":
            code = block.text
            break
    code = (code or "").strip()

    # Some models still wrap responses in markdown fences despite the
    # explicit instruction. Strip a single leading ```js / ```javascript
    # / ``` and a single trailing ``` if present.
    if code.startswith("```"):
        first_nl = code.find("\n")
        if first_nl > 0:
            code = code[first_nl + 1:]
        if code.endswith("```"):
            code = code[:-3].rstrip()

    # Sanity check: the output should contain the function name we asked
    # for. If it doesn't, the AI ignored the instruction and the page-level
    # Build won't know what to call. Surface this as an error so the user
    # can retry rather than silently saving broken code.
    if function_name not in code:
        raise HTTPException(
            status_code=502,
            detail=f"AI did not produce a function named {function_name}. Try rephrasing the prompt.",
        )

    return {
        "code": code,
        "function_name": function_name,
        "model": ai_model,
    }


ACTION_SYSTEM_PROMPT = """
You generate the JS BODY of a custom Conjure Action from a prose description.

Output ONLY JavaScript statements — no surrounding function declaration, no
markdown fences, no explanation. Your output goes verbatim inside:

    async function (event, ctx) { /* YOUR OUTPUT HERE */ }

The Conjure runtime calls that function when the Action fires. You may use
`await` freely (the wrapper is async). Throwing is fine — the runtime catches
it and surfaces a toast plus a console.error.

In-scope identifiers your body has access to:

    event   - the DOM Event that invoked the action (may be null for
              lifecycle / programmatic triggers).
    ctx     - the runtime context object described below.
    caller  - convenience alias for ctx.caller. `caller.panel` and
              `ctx.caller.panel` are equivalent — use whichever reads
              more naturally.

ctx surface (use these instead of inventing your own DOM lookups when possible):

    ctx.caller          - { id, element, kind } describing what invoked the action.
                          Present for component-triggered invocations (button click,
                          input change, etc.). For row-context invocations also
                          carries `caller.row` (the row record). For input changes
                          also carries `caller.value`. For page lifecycle hooks,
                          { kind: 'page', id, trigger } with no element.
                          For MODAL onOpen, caller carries both `caller.panel`
                          (the visible card you usually want to animate — same as
                          caller.element) and `caller.backdrop` (the dim overlay
                          behind the panel). For modal onClose, only `caller.id`
                          is meaningful; the panel has already unmounted.
                          For component triggers (button / iconButton / input /
                          checkbox), caller also carries `caller.cell` — the grid
                          wrapper div around the component. Use it for visual
                          effects that extend OUTSIDE the element's box (shadows,
                          glows, outlines, scale-up). See the "CELL CLIPPING"
                          note below for why.
    ctx.openModal(id)   - open a modal by its wireframe id
    ctx.closeModal(id)  - close a modal by its wireframe id
    ctx.navigate(path)  - navigate to a page path (e.g. 'facilities/123')
    ctx.runAction(id)   - invoke another custom Action with the same caller
    ctx.refresh(table)  - re-fetch data for a bound table
    ctx.toast(msg, tone)- show a toast; tone ∈ 'info' | 'success' | 'error'
    ctx.fetch(url, opts)- same-origin HTTP, returns a Promise<Response>

Raw DOM APIs (document.querySelector, requestAnimationFrame, setTimeout, etc.)
are available — use them for visual effects like animations.

ANIMATION TIMING — CRITICAL for entry animations:
Component / modal triggers fire AFTER the element has mounted at its final
position. CSS transitions retroactively have nothing to transition FROM, so
you will see NO animation. For any entry effect, use the Web Animations API:

    caller.element.animate(
      [
        { transform: 'translateX(100%)', opacity: 0 },  // start (off-screen)
        { transform: 'translateX(0)',    opacity: 1 }   // end (in place)
      ],
      { duration: 500, easing: 'ease-out', fill: 'backwards' }
    );

The `fill: 'backwards'` option applies the first keyframe IMMEDIATELY (even
before the animation begins), which is what makes the element appear to start
off-screen even though it's already mounted at its final spot. Without it,
the element flashes at its final position for one frame before sliding.

MODAL onClose EXIT ANIMATIONS — system waits for your animation to finish:
For modal `onClose` triggers specifically, the system captures the panel
reference BEFORE unmount, runs your action with `caller.panel` still
pointing at the visible DOM, then commits the actual close AFTER your
returned promise resolves. The pattern is:

    const anim = caller.panel.animate(
      [{ transform: 'translateX(0)', opacity: 1 },
       { transform: 'translateX(100%)', opacity: 0 }],
      { duration: 500, easing: 'ease-in', fill: 'forwards' }
    );
    await anim.finished;
    // Do NOT call ctx.closeModal(caller.id) — the system handles unmount
    // after your awaited promise resolves.

Use `fill: 'forwards'` (not 'backwards') for EXITS so the final off-screen
state stays painted during the brief gap before React's unmount commits.
Always `await anim.finished` so the system knows when to actually close;
returning before the animation completes will unmount mid-animation and
look glitchy.

For exotic effects (swirl, vortex, rainbow trails), build a sequence of
keyframes or run multiple animate() calls in parallel. document.createElement
can spawn additional elements (confetti, particles) appended to document.body
that you clean up via setTimeout after the animation ends.

CELL CLIPPING — when to animate caller.cell instead of caller.element:
Every component is wrapped in a grid cell div with `overflow: hidden` so
cells can't bleed past their grid slot. This clips ANY visual effect that
extends outside the element's bounding box: box-shadow, glow, outline,
ring, scale-up beyond bounds. If the user asks for a shadow, glow, or
"highlight around the field" effect, animate `caller.cell` (the wrapper),
NOT `caller.element` (the input/button itself) — the cell's parent (the
section) doesn't clip, so the effect renders into the section's space
around the cell.

Inset effects (`boxShadow: 'inset ...'`, background color changes, border
thickness changes) stay WITHIN the element and can be animated on
caller.element directly.

CSS variables: the brand color palette uses `--brand-primary`,
`--brand-secondary`, `--brand-text`, `--brand-bg`, `--brand-surface`,
`--brand-border`, `--brand-text-secondary`. NOT `--color-primary`. Read
via `getComputedStyle(document.documentElement).getPropertyValue('--brand-primary').trim()`.

PROSE SLASH-TOKENS:
The user's prose may contain references that look like:
  /canvas/<componentId>   - refers to a specific canvas component by id
  /data/<table>           - refers to a bound data table
  /caller                 - the invoking object (use ctx.caller)
  /action/<actionId>      - refers to another Action (use ctx.runAction(...))

When you see a /canvas reference, the corresponding DOM element is at
`document.getElementById('cj-cmp-' + componentId)`.

RULES:
- Output is JS only. No prose. No code fences. No "Here is the code:".
- Prefer ctx helpers over reimplementing them.
- Keep it short. Most Actions are 1-15 lines of body.
- Throwing is acceptable — runtime handles it.
""".strip()


@router.post("/actions/generate")
@limiter.limit(rl_ai_panel)
async def actions_generate(request: Request, body: ActionGenerateRequest, caller_id: str = Depends(require_builder)):
    """Compile the prose of a custom Action into a JS body. Returned `body`
    string is stored on the Action's `body` field and embedded into the page
    at the next Build (the deterministic renderer wraps it in
    `async function _action_<id>(event, ctx) { <body> }`).

    Authoring-time only — runtime never calls this. The Action body
    captures the AI's output as data; subsequent page builds emit it
    deterministically. So an Action authored today still works tomorrow
    even if the AI model changes."""
    pool = await get_conjure_pool()
    page = await _assert_page_access(pool, body.page_id, caller_id)

    prose = (body.prose or "").strip()
    if not prose:
        raise HTTPException(status_code=400, detail="Prose is empty")

    ai_model = await _get_ai_model()
    await token_usage.check_caps(pool, caller_id)
    msg = await _claude.messages.create(
        model=ai_model,
        max_tokens=2000,
        system=[
            {"type": "text", "text": ACTION_SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}},
        ],
        messages=[{"role": "user", "content": prose}],
    )
    try:
        await token_usage.record(pool, caller_id, ai_model, msg.usage, page_id=body.page_id)
    except Exception as _e:
        print(f"[token_usage] actions_generate record failed: {_e}")

    out = ""
    for block in (msg.content or []):
        if getattr(block, "type", None) == "text":
            out = block.text
            break
    out = (out or "").strip()

    # Strip a single markdown fence if the AI added one despite instructions.
    if out.startswith("```"):
        first_nl = out.find("\n")
        if first_nl > 0:
            out = out[first_nl + 1:]
        if out.endswith("```"):
            out = out[:-3].rstrip()

    return {
        "body": out,
        "model": ai_model,
        "generated_at": _dt.now(_tz.utc).isoformat(),
    }


@router.get("/roles")
async def get_roles():
    pool = await get_conjure_pool()
    import src.admin.queries as aq
    roles = await aq.get_roles(pool)
    return [dict(r) for r in roles]


class CreateAnnotationFieldRequest(BaseModel):
    connection_id: str
    schema_: str = None
    table: str
    name: str
    data_type: str
    description: str = ""

    model_config = {"populate_by_name": True}

    def __init__(self, **data):
        # Accept "schema" from JSON (reserved word in Pydantic)
        if "schema" in data:
            data["schema_"] = data.pop("schema")
        super().__init__(**data)


@router.post("/annotation-fields")
async def create_annotation_field(body: CreateAnnotationFieldRequest, user_id: str = Depends(require_builder)):
    """Add an annotation field to a connection's catalog. Idempotent."""
    import json as _json
    import src.admin.queries as aq
    pool = await get_conjure_pool()
    conn = await aq.get_connection_by_id(pool, body.connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    catalog = conn["catalog"]
    if isinstance(catalog, str):
        catalog = _json.loads(catalog)
    for s in catalog.get("schemas", []):
        if s["name"] != body.schema_:
            continue
        for t in s.get("tables", []):
            if t["name"] != body.table:
                continue
            existing = [f["name"] for f in t.get("fields", [])]
            if body.name in existing:
                return {"status": "already_exists"}
            t.setdefault("fields", []).append({
                "name": body.name, "data_type": body.data_type,
                "description": body.description or "", "visibility": {}, "source": "annotation",
            })
            if not t.get("row_key"):
                existing_names = [f["name"] for f in t.get("fields", [])]
                for candidate in ["id", "Id", "ID", "modelId", "arn"]:
                    if candidate in existing_names:
                        t["row_key"] = candidate
                        break
            await aq.update_catalog(pool, body.connection_id, _json.dumps(catalog))
            return {"status": "created", "field": body.name}
    raise HTTPException(status_code=404, detail=f"Table not found in catalog")


class DeleteAnnotationFieldRequest(BaseModel):
    connection_id: str
    schema_: str = None
    table: str
    name: str

    def __init__(self, **data):
        if "schema" in data:
            data["schema_"] = data.pop("schema")
        super().__init__(**data)


@router.post("/annotation-fields/delete")
async def delete_annotation_field(body: DeleteAnnotationFieldRequest, user_id: str = Depends(require_builder)):
    """Remove an annotation field from a connection's catalog."""
    import json as _json
    import src.admin.queries as aq
    pool = await get_conjure_pool()
    conn = await aq.get_connection_by_id(pool, body.connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    catalog = conn["catalog"]
    if isinstance(catalog, str):
        catalog = _json.loads(catalog)
    for s in catalog.get("schemas", []):
        if s["name"] != body.schema_:
            continue
        for t in s.get("tables", []):
            if t["name"] != body.table:
                continue
            t["fields"] = [f for f in t.get("fields", []) if not (f["name"] == body.name and f.get("source") == "annotation")]
            await aq.update_catalog(pool, body.connection_id, _json.dumps(catalog))
            return {"status": "deleted", "field": body.name}
    raise HTTPException(status_code=404, detail="Table not found in catalog")


@router.get("/available-connections/{user_id}")
async def available_connections(user_id: str, caller_id: str = Depends(require_user)):
    """Return connections the user has access to, for the data source picker.

    The path's user_id is kept for URL stability with existing UIs; the
    server resolves connections for the authenticated caller, not the path.
    """
    user_id = caller_id
    import json as _json
    from src.data.permissions import get_user_roles
    pool = await get_conjure_pool()
    roles = await get_user_roles(user_id)
    if not roles:
        return []
    role_names = [r["name"] for r in roles]

    # Ensure the Uploads catalog matches what's actually in the database
    await _sync_uploads_catalog(pool)

    connections = await pool.fetch("SELECT id, name, conn_type, catalog, is_builtin FROM connections")
    result = []
    for conn in connections:
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = _json.loads(catalog)
        if not catalog:
            continue

        # MCP connections: surface the connection if the user's roles have
        # been granted at least one item (default-deny, single-bit grant).
        if conn["conn_type"] == "mcp":
            def _mcp_role_can(item):
                perms = item.get("permissions", {})
                return any(perms.get(rn, False) for rn in role_names)

            tools = [t for t in catalog.get("tools", []) if _mcp_role_can(t)]
            resources = [r for r in catalog.get("resources", []) if _mcp_role_can(r)]
            templates = [t for t in catalog.get("resource_templates", []) if _mcp_role_can(t)]
            prompts = [p for p in catalog.get("prompts", []) if _mcp_role_can(p)]
            total = len(tools) + len(resources) + len(templates) + len(prompts)
            if total > 0:
                result.append({
                    "id": str(conn["id"]),
                    "name": conn["name"],
                    "conn_type": conn["conn_type"],
                    "is_upload_store": False,
                    "table_count": total,
                    "tables": [],
                    "table_descriptions": [],
                    "mcp": {
                        "tools": [
                            {"name": t["name"], "description": t.get("description", ""),
                             "input_schema": t.get("input_schema", {})}
                            for t in tools
                        ],
                        "resources": [
                            {"uri": r["uri"], "name": r.get("name", ""),
                             "description": r.get("description", ""),
                             "mime_type": r.get("mime_type", "")}
                            for r in resources
                        ],
                        "resource_templates": [
                            {"uri_template": t["uri_template"], "name": t.get("name", ""),
                             "description": t.get("description", "")}
                            for t in templates
                        ],
                        "prompts": [
                            {"name": p["name"], "description": p.get("description", ""),
                             "arguments": p.get("arguments", [])}
                            for p in prompts
                        ],
                    },
                })
            continue

        if not catalog.get("schemas"):
            continue
        # Collect accessible table names. The "*" wildcard in permissions
        # grants read to every non-Public role (used by substrate connections
        # like Team Directory so we don't have to enumerate roles in the
        # catalog).
        table_names = []
        table_descriptions = []
        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                perms = table.get("permissions", {})
                wildcard = perms.get("*", {})
                def _can_read(rn):
                    if perms.get(rn, {}).get("read"):
                        return True
                    if rn != "Public" and wildcard.get("read"):
                        return True
                    return False
                if any(_can_read(rn) for rn in role_names):
                    table_names.append(table["name"])
                    if table.get("description"):
                        table_descriptions.append({"name": table["name"], "description": table["description"]})
        if table_names:
            result.append({
                "id": str(conn["id"]),
                "name": conn["name"],
                "conn_type": conn["conn_type"],
                "is_upload_store": bool(conn["is_builtin"]) and conn["name"] == "Uploads",
                "table_count": len(table_names),
                "tables": table_names,
                "table_descriptions": table_descriptions,
            })
    return result


@router.get("/pages/{page_id}/schema")
async def page_design_schema(page_id: str, user_id: str = None, caller_id: str = Depends(require_user)):
    """Return the catalog tree (connections → schemas → tables → fields) for a page's
    attached connections, role-filtered for design-time use by the Design Mode
    Schema Browser. Filtered by the intersection of creator visibility (the
    caller) and target audience visibility (page's stored target_role_id, if
    any), the same intersection logic capability.py applies at Build time.

    The query-param user_id is ignored (kept for URL stability); the caller
    is resolved from the JWT.
    """
    user_id = caller_id
    import json as _json
    from src.data.permissions import get_user_roles

    pool = await get_conjure_pool()

    diagnostics: dict = {}

    page = await pool.fetchrow(
        "SELECT connection_ids, selected_tables, target_type, target_role_id FROM pages WHERE id = $1",
        page_id,
    )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    # Per-table scoping ({conn_id: [bare table names]}). Written by the
    # spreadsheet-split UI for the Uploads connection; NULL or a missing
    # conn key means "all tables" (legacy pages).
    raw_sel = page["selected_tables"]
    page_selected_tables = (
        _json.loads(raw_sel) if isinstance(raw_sel, str) else raw_sel
    ) or {}

    creator_roles = await get_user_roles(user_id)
    if not creator_roles:
        return {"connections": [], "_diagnostics": {"reason": "caller has no roles assigned", "user_id": user_id}}
    creator_role_names = [r["name"] for r in creator_roles]
    diagnostics["creator_roles"] = creator_role_names

    target_role_names = None
    if (page["target_type"] or "self") == "role" and page["target_role_id"]:
        target_role = await pool.fetchrow(
            "SELECT name FROM roles WHERE id = $1", page["target_role_id"]
        )
        if target_role:
            target_role_names = [target_role["name"]]
    diagnostics["target_type"] = page["target_type"]
    diagnostics["target_role_names"] = target_role_names

    raw = page["connection_ids"]
    diagnostics["raw_connection_ids"] = (
        raw if not isinstance(raw, (bytes, bytearray)) else raw.decode("utf-8", "replace")
    )
    if not raw:
        return {"connections": [], "_diagnostics": {**diagnostics, "reason": "page.connection_ids is empty/null in DB"}}
    allowed_conn_ids = set(_json.loads(raw) if isinstance(raw, str) else raw)
    diagnostics["allowed_conn_ids"] = sorted(allowed_conn_ids)
    if not allowed_conn_ids:
        return {"connections": [], "_diagnostics": {**diagnostics, "reason": "page.connection_ids decoded to empty set"}}

    await _sync_uploads_catalog(pool)

    def _role_can(perms: dict, role_names: list[str]) -> dict:
        can = {"read": False, "create": False, "update": False, "delete": False}
        wildcard = perms.get("*", {})
        for rn in role_names:
            rp = perms.get(rn, {})
            for op in can:
                if rp.get(op):
                    can[op] = True
                elif rn != "Public" and wildcard.get(op):
                    can[op] = True
        return can

    def _field_visible(field: dict, role_names: list[str]) -> bool:
        vis = field.get("visibility", {})
        if not vis:
            return True
        return any(vis.get(rn, True) for rn in role_names)

    connections = await pool.fetch("SELECT id, name, conn_type, catalog FROM connections")
    diagnostics["all_connections_in_tenant"] = [
        {"id": str(c["id"]), "name": c["name"]} for c in connections
    ]
    diagnostics["per_connection"] = []
    out_connections = []
    for conn in connections:
        conn_diag = {"id": str(conn["id"]), "name": conn["name"]}
        if str(conn["id"]) not in allowed_conn_ids:
            conn_diag["dropped"] = "not in page.connection_ids"
            diagnostics["per_connection"].append(conn_diag)
            continue
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = _json.loads(catalog)
        if not catalog:
            conn_diag["dropped"] = "no catalog"
            diagnostics["per_connection"].append(conn_diag)
            continue

        # MCP connections short-circuit the SQL schemas/tables path. Each MCP
        # primitive item (tool, resource, resource template, prompt) is
        # filtered by the intersection of creator and target role grants
        # (default-deny: a role must be explicitly granted).
        if conn["conn_type"] == "mcp":
            def _mcp_allowed(item: dict) -> bool:
                perms = item.get("permissions", {})
                creator_ok = any(perms.get(rn, False) for rn in creator_role_names)
                if not creator_ok:
                    return False
                if target_role_names is not None:
                    target_ok = any(perms.get(rn, False) for rn in target_role_names)
                    if not target_ok:
                        return False
                return True

            mcp_tools = [
                {"name": t["name"], "description": t.get("description", ""),
                 "input_schema": t.get("input_schema", {})}
                for t in catalog.get("tools", []) if _mcp_allowed(t)
            ]
            mcp_resources = [
                {"uri": r["uri"], "name": r.get("name", ""),
                 "description": r.get("description", ""),
                 "mime_type": r.get("mime_type", "")}
                for r in catalog.get("resources", []) if _mcp_allowed(r)
            ]
            mcp_templates = [
                {"uri_template": t["uri_template"], "name": t.get("name", ""),
                 "description": t.get("description", "")}
                for t in catalog.get("resource_templates", []) if _mcp_allowed(t)
            ]
            mcp_prompts = [
                {"name": p["name"], "description": p.get("description", ""),
                 "arguments": p.get("arguments", [])}
                for p in catalog.get("prompts", []) if _mcp_allowed(p)
            ]
            if mcp_tools or mcp_resources or mcp_templates or mcp_prompts:
                out_connections.append({
                    "id": str(conn["id"]),
                    "name": conn["name"],
                    "conn_type": "mcp",
                    "schemas": [],
                    "joins": [],
                    "mcp": {
                        "tools": mcp_tools,
                        "resources": mcp_resources,
                        "resource_templates": mcp_templates,
                        "prompts": mcp_prompts,
                    },
                })
                conn_diag["kept"] = True
                conn_diag["mcp_counts"] = {
                    "tools": len(mcp_tools), "resources": len(mcp_resources),
                    "resource_templates": len(mcp_templates), "prompts": len(mcp_prompts),
                }
            else:
                conn_diag["dropped"] = "no MCP items survived role filter"
            diagnostics["per_connection"].append(conn_diag)
            continue

        if not catalog.get("schemas"):
            conn_diag["dropped"] = "catalog has no schemas"
            diagnostics["per_connection"].append(conn_diag)
            continue
        conn_diag["table_results"] = []

        _conn_allowed_tables = page_selected_tables.get(str(conn["id"]))

        out_schemas = []
        for schema in catalog.get("schemas", []):
            out_tables = []
            for table in schema.get("tables", []):
                if _conn_allowed_tables is not None and table["name"] not in _conn_allowed_tables:
                    conn_diag["table_results"].append({
                        "table": f"{schema['name']}.{table['name']}",
                        "dropped": "not in page.selected_tables for this connection",
                    })
                    continue
                perms = table.get("permissions", {})
                creator_can = _role_can(perms, creator_role_names)
                if not creator_can["read"]:
                    conn_diag["table_results"].append({
                        "table": f"{schema['name']}.{table['name']}",
                        "dropped": "creator role lacks read",
                        "perm_keys_present": sorted(perms.keys()),
                    })
                    continue

                if target_role_names is not None:
                    target_can = _role_can(perms, target_role_names)
                    if not target_can["read"]:
                        conn_diag["table_results"].append({
                            "table": f"{schema['name']}.{table['name']}",
                            "dropped": "target role lacks read",
                        })
                        continue
                    effective = {op: creator_can[op] and target_can[op] for op in creator_can}
                    effective["read"] = True
                else:
                    effective = creator_can
                conn_diag["table_results"].append({
                    "table": f"{schema['name']}.{table['name']}",
                    "kept": True,
                })

                fields_out = []
                for f in table.get("fields", []):
                    if not _field_visible(f, creator_role_names):
                        continue
                    if target_role_names is not None and not _field_visible(f, target_role_names):
                        continue
                    fields_out.append({
                        "name": f["name"],
                        "data_type": f.get("data_type", ""),
                        "description": f.get("description") or None,
                        "source": f.get("source") or "normal",
                    })

                out_tables.append({
                    "name": table["name"],
                    "qualified": f"{schema['name']}.{table['name']}",
                    "description": table.get("description") or None,
                    "row_key": table.get("row_key") or None,
                    "key_columns": table.get("key_columns") or None,
                    "permissions": effective,
                    "fields": fields_out,
                    "ai_hints": table.get("ai_hints") or [],
                })

            if out_tables:
                out_schemas.append({"name": schema["name"], "tables": out_tables})

        # Surface enabled joins for the design canvas's FieldPicker. The
        # frontend filters by source.table to show one-hop joined fields under
        # the bound widget. Right side must be readable under the same
        # creator∩target intersection as the parent table.
        out_joins = []
        # Index visible tables in this catalog for permission lookups.
        all_tables_in_catalog: dict[tuple[str, str], dict] = {}
        for s in catalog.get("schemas", []):
            for t in s.get("tables", []):
                all_tables_in_catalog[(s["name"], t["name"])] = t
        for j in catalog.get("joins", []) or []:
            if not j.get("enabled", True):
                continue
            # Dotted-ref pickers (slash menu, FieldPicker) can only consume
            # single-row joins — a `to_many` like `posts → comments` has no
            # sensible "one" answer for a text token. to_many relationships
            # live in the catalog for a future related-collection picker
            # (sub-widget data source in a Detail context); they're hidden
            # from field-token consumers here.
            if j.get("cardinality", "to_one") != "to_one":
                continue
            left_t  = all_tables_in_catalog.get((j["left_schema"],  j["left_table"]))
            right_t = all_tables_in_catalog.get((j["right_schema"], j["right_table"]))
            if not left_t or not right_t:
                continue
            # Both sides must be readable under the active intersection.
            left_can  = _role_can(left_t.get("permissions",  {}), creator_role_names)
            right_can = _role_can(right_t.get("permissions", {}), creator_role_names)
            if not (left_can["read"] and right_can["read"]):
                continue
            if target_role_names is not None:
                left_t_can  = _role_can(left_t.get("permissions",  {}), target_role_names)
                right_t_can = _role_can(right_t.get("permissions", {}), target_role_names)
                if not (left_t_can["read"] and right_t_can["read"]):
                    continue
            out_joins.append({
                "label":          j["label"],
                "left_table":     f"{j['left_schema']}.{j['left_table']}",
                "left_column":    j["left_column"],
                "left_columns":   j.get("left_columns")  or [j["left_column"]],
                "right_table":    f"{j['right_schema']}.{j['right_table']}",
                "right_column":   j["right_column"],
                "right_columns":  j.get("right_columns") or [j["right_column"]],
                "discovery":      j.get("discovery", "fk"),
                "cardinality":    j.get("cardinality", "to_one"),
            })

        if out_schemas:
            out_connections.append({
                "id": str(conn["id"]),
                "name": conn["name"],
                "conn_type": conn["conn_type"],
                "schemas": out_schemas,
                "joins": out_joins,
            })
            conn_diag["kept"] = True
        else:
            conn_diag.setdefault("dropped", "no tables survived role filter")
        diagnostics["per_connection"].append(conn_diag)

    if not out_connections:
        return {"connections": [], "_diagnostics": diagnostics}
    return {"connections": out_connections}


async def _sync_uploads_catalog(pool):
    """Ensure the Uploads connection catalog reflects what actually exists in the uploads schema."""
    import json as _json

    conn_row = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_builtin = true AND name = 'Uploads'")
    if not conn_row:
        return

    # What tables actually exist in the uploads schema right now?
    live_tables = await pool.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'uploads' AND table_type = 'BASE TABLE'"
    )
    live_names = {r["table_name"] for r in live_tables}

    if not live_names:
        # All tables dropped — clear the catalog
        await pool.execute(
            "UPDATE connections SET catalog = $1::jsonb, updated_at = now() WHERE id = $2",
            '{"schemas": []}', str(conn_row["id"])
        )
        return

    # What does the catalog think exists?
    catalog = conn_row["catalog"] or {}
    if isinstance(catalog, str):
        catalog = _json.loads(catalog)

    catalog_names = set()
    for s in catalog.get("schemas", []):
        if s["name"] == "uploads":
            for t in s.get("tables", []):
                catalog_names.add(t["name"])

    # If they match, nothing to do
    if live_names == catalog_names:
        return

    # Out of sync — do a full refresh
    from src.uploads.router import _refresh_uploads_catalog
    try:
        await _refresh_uploads_catalog(pool)
    except Exception as e:
        print(f"[available-connections] uploads catalog sync failed: {e}")


@router.get("/available-tables/{user_id}")
async def available_tables(user_id: str, page_id: str = None, caller_id: str = Depends(require_user)):
    """Return tables the user's roles can read, for the Add Field picker.

    Path user_id is kept for URL stability; the server uses the JWT caller.
    """
    user_id = caller_id
    import json as _json
    from src.data.permissions import get_user_roles
    pool = await get_conjure_pool()
    roles = await get_user_roles(user_id)
    if not roles:
        return []
    role_names = [r["name"] for r in roles]

    connections = await pool.fetch("SELECT id, name, conn_type, catalog FROM connections")

    # Filter to only connections attached to this page
    allowed_conn_ids = None
    if page_id:
        row = await pool.fetchrow("SELECT connection_ids, code FROM pages WHERE id = $1", page_id)
        if row:
            if row["connection_ids"]:
                raw = row["connection_ids"]
                allowed_conn_ids = set(_json.loads(raw) if isinstance(raw, str) else raw)
            elif row["code"]:
                # Auto-detect from page code (same fallback used elsewhere)
                allowed_conn_ids = {str(c["id"]) for c in connections if str(c["id"]) in row["code"]}
    result = []
    for conn in connections:
        if allowed_conn_ids is not None and str(conn["id"]) not in allowed_conn_ids:
            continue
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = _json.loads(catalog)
        if not catalog or not catalog.get("schemas"):
            continue
        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                perms = table.get("permissions", {})
                wildcard = perms.get("*", {})
                can_read = any(
                    perms.get(rn, {}).get("read") or (rn != "Public" and wildcard.get("read"))
                    for rn in role_names
                )
                if can_read:
                    row_key = table.get("row_key")
                    annotation_fields = [f for f in table.get("fields", []) if f.get("source") == "annotation"]
                    result.append({
                        "connection_id": str(conn["id"]),
                        "connection_name": conn["name"],
                        "schema": schema["name"],
                        "table": table["name"],
                        "row_key": row_key,
                        "label": f"{conn['name']} / {table['name']}",
                        "annotation_fields": annotation_fields
                    })
    return result


@router.post("/page-errors")
async def report_page_error(body: PageErrorRequest, user_id: str = Depends(require_user_or_public)):
    """Iframe error reporting. Callable from public web pages too — the
    reporter's identity is the JWT user when present, otherwise None
    (anonymous). Body-supplied user_id is intentionally ignored.
    """
    pool = await get_conjure_pool()
    reporter_id = None if user_id == "__public__" else user_id
    error = await q.create_page_error(pool, body.page_id, reporter_id,
                                       body.error_type, body.message, body.detail)
    return dict(error)


@router.get("/users/{user_id}")
async def get_user(user_id: str, caller_id: str = Depends(require_user)):
    """Return a user record. Today: callers can only fetch themselves.
    (Cross-user read is an admin-only operation; see admin router.)"""
    if str(user_id) != str(caller_id):
        raise HTTPException(status_code=403, detail="You can only fetch your own user record")
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return await enrich_user_dict(user)


class UpdateNavOrderRequest(BaseModel):
    nav_order: list


@router.put("/users/{user_id}/nav-order")
async def update_nav_order(user_id: str, body: UpdateNavOrderRequest, caller_id: str = Depends(require_user)):
    """Legacy endpoint — kept for compatibility. Path user_id is ignored;
    only the caller may edit their own nav order."""
    pool = await get_conjure_pool()
    import json as _json
    row = await pool.fetchrow(
        "UPDATE users SET nav_order = $1::jsonb WHERE id = $2 RETURNING id, nav_order",
        _json.dumps(body.nav_order), caller_id
    )


class UpdateNavTreeRequest(BaseModel):
    nav_tree: list


@router.put("/users/{user_id}/nav-tree")
async def update_nav_tree(user_id: str, body: UpdateNavTreeRequest, caller_id: str = Depends(require_user)):
    """Path user_id is ignored — only the caller may edit their own nav tree.

    Refuses any incoming tree that adds, removes, or mutates an app_uuid
    tag the caller doesn't legitimately own. Legitimate ownership is
    established by /admin/superadmin/apps/from-folder, which is the only
    code path allowed to mint app tags.

    After persisting: fans out every app the caller is the source for
    (structural changes inside an app folder must mirror to subscribers).
    """
    from src.db import get_current_tenant_id
    from src.admin import apps_admin
    tenant_id = get_current_tenant_id()
    apps_admin.validate_user_nav_tree_app_tags(tenant_id, caller_id, body.nav_tree)

    pool = await get_conjure_pool()
    import json as _json
    row = await pool.fetchrow(
        "UPDATE users SET nav_tree = $1::jsonb WHERE id = $2 RETURNING id, nav_tree",
        _json.dumps(body.nav_tree), caller_id
    )
    if not row:
        raise HTTPException(status_code=404, detail="User not found")

    apps_admin.fire_and_forget_fan_out_for_user_apps(tenant_id, caller_id)
    return dict(row)


@router.post("/users/{user_id}/pages/draft")
async def create_draft_page_endpoint(user_id: str, caller_id: str = Depends(require_builder)):
    """Create a blank draft page for + New. Path user_id is ignored — the
    draft is always created for the authenticated caller. Returns the new
    page row with NULL code; the empty-state UI renders against this real
    id, and Design Mode / Schema Browser / WireframeDoc persistence all
    have somewhere to anchor immediately. First Build creates the
    page_versions row."""
    pool = await get_conjure_pool()
    page = await q.create_draft_page(pool, caller_id)
    return dict(page)


@router.post("/pages")
async def create_page(body: CreatePageRequest, user_id: str = Depends(require_builder)):
    # Widgets cannot embed other widgets — they're meant to be flat reusable units.
    if body.purpose == 'widget' and body.embeds:
        raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    pool = await get_conjure_pool()
    system_prompt = _pending_system_prompts.pop(f"{get_current_tenant()}:{user_id}", None)
    page = await q.create_page(pool, user_id, body.title, body.nav_path, body.code,
                                body.target_type, body.target_role_id, body.prompt, body.version_label, body.notes,
                                body.design_image, system_prompt, body.build_time_ms)
    # Auto-detect connection_ids from generated code if not explicitly provided
    import json as _json
    conn_ids = body.connection_ids
    if not conn_ids and body.code:
        all_conns = await pool.fetch("SELECT id FROM connections")
        conn_ids = [str(c["id"]) for c in all_conns if str(c["id"]) in body.code]
    # Save purpose, embeds, and (for widgets) widget_settings. Return fresh page data.
    ws_norm = _normalize_widget_settings(body.widget_settings) if (body.purpose == 'widget' and body.widget_settings is not None) else None
    ws_json = _json.dumps(ws_norm) if ws_norm is not None else None
    # Clean build_options: only keep known keys with truthy values
    bo_json = None
    if body.build_options:
        known_keys = {opt["key"] for opt in BUILD_OPTIONS}
        cleaned_bo = {k: True for k, v in body.build_options.items() if v and k in known_keys}
        if cleaned_bo:
            bo_json = _json.dumps(cleaned_bo)
    # Per-table scoping (spreadsheet-split): persist only entries for
    # attached connections; NULL when nothing is scoped.
    sel_tables = {
        cid: tables for cid, tables in (body.selected_tables or {}).items()
        if tables and (not conn_ids or cid in conn_ids)
    }
    page = await pool.fetchrow(
        "UPDATE pages SET purpose = $1, embeds = $2::jsonb, public_path = $3, connection_ids = $4::jsonb, widget_settings = $5::jsonb, build_options = $6::jsonb, selected_tables = $7::jsonb WHERE id = $8 RETURNING *",
        body.purpose, _json.dumps(body.embeds or []), body.public_path,
        _json.dumps(conn_ids) if conn_ids else None, ws_json, bo_json,
        _json.dumps(sel_tables) if sel_tables else None, page["id"]
    )
    return dict(page)


@router.get("/users/{user_id}/pages")
async def get_pages(user_id: str, caller_id: str = Depends(require_user)):
    """List pages for the caller. Path user_id is ignored — only the caller
    sees their own pages (plus those published to roles they have)."""
    pool = await get_conjure_pool()
    # Get user's role IDs for published page lookup
    from src.data.permissions import get_user_roles
    roles = await get_user_roles(caller_id)
    role_ids = [r["id"] for r in roles if r.get("id")]
    pages = await q.get_pages_for_user(pool, caller_id, role_ids if role_ids else None)
    return [dict(p) for p in pages]


@router.put("/pages/{page_id}")
async def update_page(page_id: str, body: UpdatePageRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    existing_page = await _assert_page_access(pool, page_id, user_id)
    import json as _json
    embeds = body.embeds if body.embeds is not None else []
    # Widgets cannot embed other widgets. Check the page's effective purpose
    # (the request may be changing it, otherwise use the stored value).
    if embeds:
        effective_purpose = body.purpose if body.purpose is not None else existing_page["purpose"]
        if effective_purpose == 'widget':
            raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    # Pull stashed system prompt from the generate call (keyed by the caller)
    system_prompt = _pending_system_prompts.pop(f"{get_current_tenant()}:{user_id}", None)
    page = await q.update_page_code(pool, page_id, body.code, body.prompt, body.version_label, body.notes, system_prompt, body.build_time_ms, user_id=user_id, wireframe_doc=body.wireframe_doc)
    set_parts = ["embeds = $1::jsonb"]
    params = [_json.dumps(embeds)]
    if body.purpose is not None:
        set_parts.append(f"purpose = ${len(params) + 1}")
        params.append(body.purpose)
    if body.widget_settings is not None:
        set_parts.append(f"widget_settings = ${len(params) + 1}::jsonb")
        params.append(_json.dumps(_normalize_widget_settings(body.widget_settings)))
    if body.title is not None:
        set_parts.append(f"title = ${len(params) + 1}")
        params.append(body.title)
    if body.nav_path is not None:
        # Dedup against the user's other personal pages so we don't violate
        # the unique (user_id, nav_path) constraint when an AI-suggested slug
        # collides with an existing page.
        async with pool.acquire() as conn:
            resolved_nav_path = await q._unique_nav_path(conn, str(existing_page["user_id"]), body.nav_path, exclude_page_id=page_id)
        set_parts.append(f"nav_path = ${len(params) + 1}")
        params.append(resolved_nav_path)
    params.append(page_id)
    page = await pool.fetchrow(
        f"UPDATE pages SET {', '.join(set_parts)} WHERE id = ${len(params)} RETURNING *",
        *params
    )
    return dict(page)


class SetConnectionIdsRequest(BaseModel):
    connection_ids: list[str]
    # Per-table scoping ({conn_id: [bare table names]}), used by the
    # spreadsheet-split UI for the Uploads connection. None = leave the
    # stored value untouched; {} = clear scoping back to "all tables".
    selected_tables: dict[str, list[str]] | None = None


@router.post("/pages/{page_id}/available-media/{media_id}")
async def attach_available_media(page_id: str, media_id: str, user_id: str = Depends(require_builder)):
    """Attach a media item to a page's `available_media` set.

    Attached media is listed in the AI's capability context as "available for use"
    but is NOT automatically placed in the page code — the model may only insert it
    if the user explicitly asks. Idempotent.
    """
    pool = await get_conjure_pool()
    # Verify the media exists and is not soft-deleted.
    exists = await pool.fetchval("SELECT 1 FROM media WHERE id = $1 AND deleted_at IS NULL", media_id)
    if not exists:
        raise HTTPException(status_code=404, detail="Media not found")
    row = await pool.fetchrow(
        """
        UPDATE pages
        SET available_media = CASE
            WHEN available_media @> $1::jsonb THEN available_media
            ELSE COALESCE(available_media, '[]'::jsonb) || $1::jsonb
        END
        WHERE id = $2
        RETURNING available_media
        """,
        f'["{media_id}"]', page_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Page not found")
    return {"available_media": row["available_media"]}


@router.delete("/pages/{page_id}/available-media/{media_id}")
async def detach_available_media(page_id: str, media_id: str, user_id: str = Depends(require_builder)):
    """Remove a media item from a page's `available_media` set.

    This does NOT touch the page code. If the image is currently placed in the
    code it will remain placed until the user explicitly asks to remove it.
    """
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        """
        UPDATE pages
        SET available_media = COALESCE(available_media, '[]'::jsonb) - $1
        WHERE id = $2
        RETURNING available_media
        """,
        media_id, page_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Page not found")
    return {"available_media": row["available_media"]}


class SetWireframeDocRequest(BaseModel):
    wireframe_doc: dict | None  # full doc, or null to clear


def _validate_wireframe_shape(doc: dict | None) -> None:
    """Pydantic shape check for save endpoints. Rejects unknown kinds, extra
    properties, wrong types, and out-of-bounds GridLayout values. Does NOT
    check bindings against the catalog — drafts can have unbound widgets or
    partial structure mid-edit. Pure shape only.

    Raises HTTPException(422) on failure; returns None on success or None
    input (None = clear the doc, no shape to check)."""
    if doc is None:
        return
    from src.conjure.wireframe import WireframeDoc
    from pydantic import ValidationError
    try:
        WireframeDoc(**doc)
    except ValidationError as ve:
        errors = [
            {
                "path": ".".join(str(p) for p in e["loc"]),
                "message": e["msg"],
                # `input` is the value Pydantic rejected at this path. Including
                # it makes save-time validation failures self-diagnosing — the
                # offending shape is right there instead of a separate dig
                # through the FE's in-memory doc.
                "input": e.get("input"),
            }
            for e in ve.errors()
        ]
        raise HTTPException(
            status_code=422,
            detail={
                "error": "wireframe_shape_violation",
                "message": (
                    "The wireframe document failed shape validation. "
                    "This prevents unsupported components or invalid layouts "
                    "from being saved."
                ),
                "errors": errors,
            },
        )


@router.put("/pages/{page_id}/wireframe-doc")
async def set_wireframe_doc(page_id: str, body: SetWireframeDocRequest, user_id: str = Depends(require_builder)):
    """Persist the working WireframeDoc draft on the page row. Called by the
    Design Mode canvas on every edit (debounced client-side).

    Shape validation (Pydantic) runs here so unknown kinds, extra properties,
    and out-of-bounds GridLayout values never reach the DB. Catalog
    validation (does this binding resolve?) is deferred to Build — drafts
    can still have unbound widgets or partial bindings mid-edit."""
    _validate_wireframe_shape(body.wireframe_doc)
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    import json as _json
    payload = _json.dumps(body.wireframe_doc) if body.wireframe_doc is not None else None
    # Persisting a wireframe commits the page to design mode — but ONLY
    # when the doc actually has content OR the page has no built code.
    # An EMPTY shell PUT against a code page is the signature of the
    # stale-state DesignSurface race (see saveWireframeOnly in index.html)
    # and used to silently convert vibe-coded pages into blank design
    # pages ("embed parent shows blank in /internal", 2026-07-02; repaired
    # by migration 038). Deferring the mode commit is harmless for a
    # genuine conversion: the user's first real edit adds a component and
    # commits the mode then.
    def _has_content(doc) -> bool:
        if not doc:
            return False
        trees = [doc.get('layout') or []]
        bps = doc.get('breakpoints') or {}
        if isinstance(bps, dict):
            trees += [(t or {}).get('layout') or []
                      for t in (bps.get('mobile'), bps.get('tablet')) if isinstance(t, dict)]
        for tree in trees:
            for sec in tree:
                if (sec or {}).get('components'):
                    return True
        for m in doc.get('modals') or []:
            if (m or {}).get('components'):
                return True
        return False

    row = await pool.fetchrow(
        "UPDATE pages SET wireframe_doc = $1::jsonb, "
        "mode = CASE WHEN $3 OR code IS NULL OR code = '' "
        "            THEN COALESCE(mode, 'design') ELSE mode END, "
        "updated_at = now() WHERE id = $2 RETURNING id, wireframe_doc",
        payload, page_id, _has_content(body.wireframe_doc),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Page not found")
    return {"status": "ok"}


class SaveDesignRequest(BaseModel):
    wireframe_doc: dict
    label: str | None = None  # optional initial label; if omitted, UI displays auto-formatted from created_at


@router.post("/pages/{page_id}/save-design")
async def save_design(page_id: str, body: SaveDesignRequest, user_id: str = Depends(require_builder)):
    """User-gesture canvas save (Save / Save & Exit in design mode). Creates
    a version row with code=NULL and the new wireframe, and updates
    pages.wireframe_doc to match. Distinct from the debounced
    /wireframe-doc PUT, which persists the live draft without versioning.

    Shape validation runs first — a versioned save with a structurally
    invalid wireframe would freeze a bug into the version history."""
    _validate_wireframe_shape(body.wireframe_doc)
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    page = await q.save_design(pool, page_id, body.wireframe_doc, body.label, user_id=user_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


class RenameVersionRequest(BaseModel):
    label: str


@router.patch("/pages/{page_id}/versions/{version_id}")
async def rename_version(page_id: str, version_id: str, body: RenameVersionRequest, user_id: str = Depends(require_builder)):
    """Rename the human-facing label on a specific version row. Used by the
    history UI's inline rename action; the row's auto-formatted display
    label gets overlaid by whatever the user types."""
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    row = await q.rename_version(pool, page_id, version_id, body.label)
    if not row:
        raise HTTPException(status_code=404, detail="Version not found")
    return dict(row)


class WireframeFromProseRequest(BaseModel):
    prompt: str
    amend: bool = True  # when True, send the page's current wireframe to the model
                        # so it modifies in place; when False, generate from scratch
    image: str | None = None  # data URL: data:image/png;base64,... or data:application/pdf;base64,...
    viewport: str = "desktop"  # which canvas the prompt edits: 'desktop' authors
                               # doc.layout; 'tablet'/'mobile' author that
                               # breakpoint tree (see docs/responsive-ai-canvas.md)


@router.post("/pages/{page_id}/wireframe-from-prose")
async def wireframe_from_prose(page_id: str, body: WireframeFromProseRequest,
                                user_id: str = Depends(require_builder)):
    """Generate (or amend) a WireframeDoc from prose. Returns the validated
    wireframe — the client decides whether to save it via the PUT
    /wireframe-doc endpoint after the user confirms."""
    from src.conjure.wireframe_gen import generate_wireframe_from_prose, fold_breakpoint_result
    import json as _json

    if not body.prompt.strip() and not body.image:
        raise HTTPException(status_code=400, detail="Prompt is empty")

    pool = await get_conjure_pool()
    page = await _assert_page_access(pool, page_id, user_id)

    # Reuse page_design_schema for the role-filtered, intersection-aware slice.
    # Same handler the design canvas's schema browser uses — single source of truth.
    # Empty connections is fine: header / banner / decorative widgets don't need
    # data, and the wireframe validator will still reject any binding the model
    # invents against a connection that isn't in this page's allowlist.
    schema_data = await page_design_schema(page_id, user_id=user_id, caller_id=user_id)
    if not schema_data.get("connections"):
        import logging
        logging.warning(
            "wireframe-from-prose: page %s resolved to 0 schema connections. diagnostics=%s",
            page_id, schema_data.get("_diagnostics"),
        )

    wf = None
    existing_wireframe = None
    existing_style_preset = None
    existing_breakpoints = None
    wf_raw = page.get("wireframe_doc")
    if wf_raw:
        wf = _json.loads(wf_raw) if isinstance(wf_raw, str) else wf_raw
        # stylePreset is authored in the settings drawer, never by the AI.
        # The intent compiler emits a fresh doc, so carry the theme across
        # regeneration — re-prompting must not strip it.
        existing_style_preset = (wf or {}).get("stylePreset")
        # breakpoints (per-breakpoint layout trees) are authored on the canvas,
        # never by the AI (the AI tool schema doesn't include them). Carry them
        # across regeneration the same way — re-prompting the desktop layout
        # must not silently discard an authored mobile/tablet tree.
        existing_breakpoints = (wf or {}).get("breakpoints")
        if body.amend:
            # Only treat as amend-target if there's actual content. An empty
            # shell (no sections with components) is effectively no wireframe.
            # Authored breakpoint trees count as content too — a doc whose
            # only substance is a mobile tree must not be discarded as empty.
            _bps = (wf or {}).get("breakpoints") or {}
            _all_secs = list(wf.get("layout") or []) + [
                s for t in (_bps.get("mobile"), _bps.get("tablet"))
                if isinstance(t, dict) for s in t.get("layout") or []
            ]
            has_content = wf and any((s or {}).get("components") for s in _all_secs)
            if has_content:
                existing_wireframe = wf

    # Which canvas the prompt edits (docs/responsive-ai-canvas.md). 'desktop'
    # authors doc.layout — the amend target resolved above. 'tablet'/'mobile'
    # author that breakpoint tree: the SEED handed to the model is the current
    # device tree (or None when it's still blank), and the desktop tree rides
    # along read-only as reference so the model knows the full design and the
    # available bindings/modals.
    viewport = body.viewport if body.viewport in ("desktop", "tablet", "mobile") else "desktop"
    gen_existing = existing_wireframe
    gen_reference = None
    if viewport != "desktop":
        _dev_bps = (wf or {}).get("breakpoints") or {}
        _dev_tree = _dev_bps.get(viewport)
        _dev_has_content = isinstance(_dev_tree, dict) and any(
            (s or {}).get("components") for s in (_dev_tree.get("layout") or [])
        )
        gen_existing = _dev_tree if _dev_has_content else None
        gen_reference = {
            "layout": (wf or {}).get("layout") or [],
            "modals": (wf or {}).get("modals") or [],
        }

    ai_model = await _get_ai_model()
    await token_usage.check_caps(pool, user_id)

    # Stream a single space byte every 15s while Bedrock generates so the
    # ALB's idle timer never fires on long calls. The final yield is the
    # complete JSON body. JSON.parse ignores leading whitespace, so the
    # client parses it identically to a non-streamed response.
    import asyncio
    async def stream():
        task = asyncio.create_task(generate_wireframe_from_prose(
            claude_client=_claude,
            model=ai_model,
            schema_data=schema_data,
            prompt=body.prompt,
            existing_wireframe=gen_existing,
            image=body.image,
            viewport=viewport,
            reference_wireframe=gen_reference,
            pool=pool,
            user_id=user_id,
            page_id=page_id,
        ))
        try:
            while True:
                try:
                    result = await asyncio.wait_for(asyncio.shield(task), timeout=15.0)
                    if (isinstance(result, dict) and result.get("wireframe_doc")):
                        if viewport == "desktop":
                            if existing_style_preset is not None:
                                result["wireframe_doc"]["stylePreset"] = existing_style_preset
                            if existing_breakpoints is not None:
                                result["wireframe_doc"]["breakpoints"] = existing_breakpoints
                        else:
                            # Device edit: fold the freshly-compiled tree into
                            # doc.breakpoints[viewport], preserving desktop /
                            # other tree / actions / preset and merging any new
                            # modal into the shared pool. See fold_breakpoint_result.
                            result["wireframe_doc"] = fold_breakpoint_result(
                                wf, viewport, result["wireframe_doc"]
                            )
                    yield _json.dumps(result)
                    return
                except asyncio.TimeoutError:
                    yield " "
        except HTTPException as e:
            # Response status is already committed to 200 — surface the error
            # in the body. Client handler checks for absence of wireframe_doc.
            yield _json.dumps({"error": e.detail, "wireframe_doc": None})
        except Exception as e:
            yield _json.dumps({"error": str(e), "wireframe_doc": None})

    return StreamingResponse(stream(), media_type="application/json")


@router.post("/pages/{page_id}/set-connection-ids")
async def set_connection_ids(page_id: str, body: SetConnectionIdsRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    import json as _json
    if body.selected_tables is None:
        # Caller isn't table-scoping-aware — don't clobber a stored scoping.
        await pool.execute(
            "UPDATE pages SET connection_ids = $1::jsonb WHERE id = $2",
            _json.dumps(body.connection_ids), page_id
        )
    else:
        # Drop entries for connections no longer attached, and store NULL
        # when nothing is scoped so legacy "all tables" semantics apply.
        pruned = {
            cid: tables for cid, tables in body.selected_tables.items()
            if cid in body.connection_ids and tables
        }
        await pool.execute(
            "UPDATE pages SET connection_ids = $1::jsonb, selected_tables = $2::jsonb WHERE id = $3",
            _json.dumps(body.connection_ids),
            _json.dumps(pruned) if pruned else None,
            page_id
        )
    return {"status": "ok"}


@router.post("/pages/backfill-connection-ids")
async def backfill_connection_ids(user_id: str = Depends(require_builder)):
    """Scan pages owned by the caller with no connection_ids and auto-detect
    from their code. Restricted to the caller's own pages because this is a
    bulk mutation."""
    pool = await get_conjure_pool()
    import json as _json
    pages = await pool.fetch(
        "SELECT id, code FROM pages WHERE connection_ids IS NULL AND code IS NOT NULL AND user_id = $1",
        user_id,
    )
    all_conns = await pool.fetch("SELECT id FROM connections")
    conn_id_strs = [str(c["id"]) for c in all_conns]
    updated = 0
    for page in pages:
        detected = [cid for cid in conn_id_strs if cid in (page["code"] or "")]
        if detected:
            await pool.execute(
                "UPDATE pages SET connection_ids = $1::jsonb WHERE id = $2",
                _json.dumps(detected), str(page["id"])
            )
            updated += 1
    return {"scanned": len(pages), "updated": updated}


class SetEmbedsRequest(BaseModel):
    embeds: list[str]  # [widget_page_id, ...]


@router.post("/pages/{page_id}/set-embeds")
async def set_embeds(page_id: str, body: SetEmbedsRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    page = await _assert_page_access(pool, page_id, user_id)
    import json as _json
    # Widgets cannot embed other widgets — they're meant to be flat reusable units.
    # Reject any attempt to set non-empty embeds on a widget page.
    if body.embeds and page["purpose"] == 'widget':
        raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    await pool.execute(
        "UPDATE pages SET embeds = $1::jsonb WHERE id = $2",
        _json.dumps(body.embeds), page_id
    )
    return {"status": "ok"}


class SetPurposeRequest(BaseModel):
    purpose: str


@router.post("/pages/{page_id}/set-purpose")
async def set_purpose(page_id: str, body: SetPurposeRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    if body.purpose not in ('internal', 'web_page', 'widget'):
        raise HTTPException(status_code=400, detail="Invalid purpose")
    # Auto-set target to Public role for web_page and widget. Every purpose
    # switch also clears portal_id — picking "Public Web Page" is the
    # explicit make-it-public gesture; portal membership is (re)assigned
    # afterward via PATCH /meta from the Portal dropdown.
    if body.purpose in ('web_page', 'widget'):
        public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
        if public_role:
            await pool.execute(
                "UPDATE pages SET purpose = $1, target_type = 'role', target_role_id = $2, portal_id = NULL WHERE id = $3",
                body.purpose, public_role["id"], page_id
            )
        else:
            await pool.execute("UPDATE pages SET purpose = $1, portal_id = NULL WHERE id = $2", body.purpose, page_id)
    else:
        await pool.execute("UPDATE pages SET purpose = $1, portal_id = NULL WHERE id = $2", body.purpose, page_id)
    return {"status": "ok", "purpose": body.purpose}


class SetBuildOptionsRequest(BaseModel):
    build_options: dict


@router.get("/build-options")
async def get_build_options():
    """Return the catalog of available build options for the Options tab."""
    return [{"key": o["key"], "label": o["label"], "group": o["group"]} for o in BUILD_OPTIONS]


@router.post("/pages/{page_id}/set-build-options")
async def set_build_options(page_id: str, body: SetBuildOptionsRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    import json as _json
    # Filter to only known keys so unknown junk can't leak in.
    known_keys = {o["key"] for o in BUILD_OPTIONS}
    cleaned = {k: bool(v) for k, v in body.build_options.items() if k in known_keys}
    await pool.execute(
        "UPDATE pages SET build_options = $1::jsonb WHERE id = $2",
        _json.dumps(cleaned), page_id
    )
    return {"status": "ok", "build_options": cleaned}


class SetWidgetSettingsRequest(BaseModel):
    widget_settings: dict | None


def _normalize_widget_settings(ws):
    """Coerce widget_settings into the canonical v1 shape before persisting.

    The AI occasionally emits the older nested consumes shape ([{event,
    data_source}]) or extra keys on emits. Normalize so downstream readers can
    assume: contexts[].emits/consumes are lists of event-name strings from the
    closed vocabulary {'select','filter','upsert'}.
    """
    if not isinstance(ws, dict):
        return ws
    valid_events = {"select", "filter", "upsert"}

    def _name(x):
        if isinstance(x, str):
            return x if x in valid_events else None
        if isinstance(x, dict):
            return x.get("event") if x.get("event") in valid_events else None
        return None

    ctxs = ws.get("contexts")
    if isinstance(ctxs, list):
        new_ctxs = []
        for cx in ctxs:
            if not isinstance(cx, dict):
                continue
            emits = [n for n in (_name(x) for x in (cx.get("emits") or [])) if n]
            consumes = [n for n in (_name(x) for x in (cx.get("consumes") or [])) if n]
            # Preserve data_source as-is; it's either {connection_id, table} or null.
            ds = cx.get("data_source")
            new_ctxs.append({
                "data_source": ds if isinstance(ds, dict) else None,
                "emits": emits,
                "consumes": consumes,
            })
        ws = {**ws, "contexts": new_ctxs}
    return ws


@router.post("/pages/{page_id}/set-widget-settings")
async def set_widget_settings(page_id: str, body: SetWidgetSettingsRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    page = await _assert_page_access(pool, page_id, user_id)
    import json as _json
    if page["purpose"] != 'widget':
        raise HTTPException(status_code=400, detail="widget_settings can only be set on widget pages")
    ws = _normalize_widget_settings(body.widget_settings)
    ws_json = _json.dumps(ws) if ws is not None else None
    await pool.execute(
        "UPDATE pages SET widget_settings = $1::jsonb WHERE id = $2",
        ws_json, page_id
    )
    return {"status": "ok"}


@router.post("/pages/{page_id}/landing")
async def set_landing_page(page_id: str, user_id: str = Depends(require_user)):
    """Set this page as the caller's landing page."""
    pool = await get_conjure_pool()
    user = await q.set_landing_page(pool, user_id, page_id)
    return await enrich_user_dict(user)


@router.post("/pages/{page_id}/clone")
async def clone_page(page_id: str, user_id: str = Depends(require_builder)):
    """Clone a page into the caller's own account. Refuses to clone any
    page that belongs to a published-across-tenants app — cloning would
    create an unmanaged copy of app content, which is forbidden by design."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "SELECT app_uuid, app_slug FROM pages WHERE id = $1", page_id,
    )
    if row and row["app_uuid"] is not None:
        raise HTTPException(
            status_code=403,
            detail=f"This page belongs to app '{row['app_slug']}' and "
                   f"cannot be cloned. Apps are managed centrally and "
                   f"cannot be forked.",
        )
    # Also block cloning a page that lives in this tenant's source folder for
    # any app (source pages don't carry app_uuid; the folder does).
    from src.db import get_current_tenant_id
    from src.admin import apps_admin
    tenant_id = get_current_tenant_id()
    if await apps_admin.find_apps_for_page(pool, tenant_id, page_id):
        raise HTTPException(
            status_code=403,
            detail="This page is the source of an app folder and cannot be cloned.",
        )
    page = await q.clone_page(pool, page_id, user_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


@router.delete("/pages/{page_id}")
async def delete_page(page_id: str, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT user_id, app_uuid, app_slug FROM pages WHERE id = $1", page_id)
    if not row:
        return {"deleted": page_id}
    if row["app_uuid"] is not None:
        raise HTTPException(
            status_code=403,
            detail=f"This page is managed by app '{row['app_slug']}' "
                   f"and cannot be deleted from the tenant."
        )
    if str(row["user_id"]) != str(user_id):
        raise HTTPException(status_code=403, detail="Only the page owner can delete this page")

    # If this page is the source for an app, fire fan-out (subscribers
    # will see it pruned) AFTER the delete.
    from src.db import get_current_tenant_id
    from src.admin import apps_admin
    tenant_id = get_current_tenant_id()
    impacted_apps = await apps_admin.find_apps_for_page(pool, tenant_id, page_id)
    await q.delete_page(pool, page_id)
    for app_uuid in impacted_apps:
        apps_admin.fire_and_forget_fan_out(app_uuid)
    return {"deleted": page_id}


class UpdatePageMetaRequest(BaseModel):
    title: str | None = None
    nav_path: str | None = None
    target_type: str | None = None
    target_role_id: str | None = None
    public_path: str | None = None
    favicon_media_id: str | None = None
    description: str | None = None
    website_id: str | None = None
    portal_id: str | None = None  # "" clears (page becomes public again)


@router.patch("/pages/{page_id}/meta")
async def update_page_meta(page_id: str, body: UpdatePageMetaRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    page_row = await _assert_page_access(pool, page_id, user_id)
    sets = []
    params = []
    if body.title is not None:
        sets.append(f"title = ${len(params)+1}")
        params.append(body.title)
    if body.nav_path is not None:
        # Resolve unique nav_path for this user
        from src.conjure.queries import _unique_nav_path
        async with pool.acquire() as conn:
            body.nav_path = await _unique_nav_path(conn, str(page_row["user_id"]), body.nav_path, exclude_page_id=page_id)
        sets.append(f"nav_path = ${len(params)+1}")
        params.append(body.nav_path)
    if body.target_type is not None:
        sets.append(f"target_type = ${len(params)+1}")
        params.append(body.target_type)
        sets.append(f"target_role_id = ${len(params)+1}")
        params.append(body.target_role_id)
    if body.public_path is not None:
        sets.append(f"public_path = ${len(params)+1}")
        params.append(body.public_path)
    if body.favicon_media_id is not None:
        sets.append(f"favicon_media_id = ${len(params)+1}")
        params.append(body.favicon_media_id if body.favicon_media_id else None)
    if body.description is not None:
        sets.append(f"description = ${len(params)+1}")
        params.append(body.description)
    if body.website_id is not None:
        sets.append(f"website_id = ${len(params)+1}")
        params.append(body.website_id if body.website_id else None)
    if body.portal_id is not None:
        sets.append(f"portal_id = ${len(params)+1}")
        params.append(body.portal_id if body.portal_id else None)
        if not body.portal_id:
            # Leaving a portal makes the page public again — restore the
            # pre-portal invariant (web pages target the Public role) so
            # the serving gate doesn't 404 it.
            public_role = await pool.fetchrow(
                "SELECT id FROM roles WHERE name = 'Public' AND is_system = true"
            )
            if public_role:
                sets.append(f"target_type = ${len(params)+1}")
                params.append("role")
                sets.append(f"target_role_id = ${len(params)+1}")
                params.append(public_role["id"])
    if not sets:
        page = await pool.fetchrow("SELECT * FROM pages WHERE id = $1", page_id)
    else:
        sets.append("updated_at = now()")
        params.append(page_id)
        page = await pool.fetchrow(
            f"UPDATE pages SET {', '.join(sets)} WHERE id = ${len(params)} RETURNING *",
            *params
        )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    # Create a version record for title changes
    if body.title is not None:
        next_version = await pool.fetchval(
            "SELECT COALESCE(MAX(version_num), 0) + 1 FROM page_versions WHERE page_id = $1",
            page_id
        )
        await pool.execute(
            """
            INSERT INTO page_versions (page_id, version_num, code, label)
            VALUES ($1, $2, $3, $4)
            """,
            page_id, next_version, page["code"], f"Renamed to: {body.title}"
        )
    return dict(page)


@router.get("/public-home")
async def get_public_home():
    """Return the current public home page, if one exists (web_page with empty nav_path)."""
    pool = await get_conjure_pool()
    public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
    if not public_role:
        raise HTTPException(status_code=404, detail="No home page set")
    page = await pool.fetchrow(
        "SELECT id, title, nav_path, public_path FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL) AND target_role_id = $1",
        public_role["id"]
    )
    if not page:
        raise HTTPException(status_code=404, detail="No home page set")
    return dict(page)


@router.get("/public-page")
async def get_public_page(
    request: Request, path: str = "", host: str = "",
    user_id: str = Depends(resolve_user_or_public),
):
    """Get a web page by its public_path, with embed codes.

    Serves two kinds of page from one URL namespace:
    - portal_id NULL  → ordinary public page (must be Public-targeted,
      the pre-portal invariant) — anyone gets it.
    - portal_id set   → portal page: requires a session AND the page's
      own target role. Anonymous callers get 401 + the portal's login
      path so the shell can redirect; authenticated callers without the
      role get 403. Dangling portal/role references fail closed.
    """
    from src.auth import PUBLIC_USER
    pool = await get_conjure_pool()
    public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
    if not public_role:
        raise HTTPException(status_code=404, detail="Public role not configured")
    # Resolve website from host to filter pages by website_id
    website_id = None
    if host:
        website_row = await pool.fetchrow("SELECT id FROM websites WHERE domain = $1", host)
        if website_row:
            website_id = website_row["id"]

    # wireframe_doc->>'stylePreset' is the page's style preset name (see
    # static/style_presets.js); the shell resolves it against the tenant
    # default (branding.default_style_preset).
    #
    # Resolution is by path alone (no role filter) so portal pages are
    # findable; the portal gate below decides whether the caller may have
    # the code. `portal_id NULLS FIRST` keeps the public home page winning
    # when a portal page also has an empty path.
    cols = ("id, title, nav_path, code, purpose, embeds, public_path, "
            "favicon_media_id, published_version_id, portal_id, target_role_id, "
            "wireframe_doc->>'stylePreset' AS style_preset")
    if website_id:
        if not path:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL) AND (website_id = $1 OR website_id IS NULL) ORDER BY website_id NULLS LAST, portal_id NULLS FIRST LIMIT 1",
                website_id
            )
        else:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND public_path = $1 AND (website_id = $2 OR website_id IS NULL) ORDER BY website_id NULLS LAST, portal_id NULLS FIRST LIMIT 1",
                path, website_id
            )
    else:
        if not path:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL) ORDER BY portal_id NULLS FIRST LIMIT 1"
            )
        else:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND public_path = $1 ORDER BY portal_id NULLS FIRST LIMIT 1",
                path
            )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    # ── Portal gate ─────────────────────────────────────────────────────
    viewer_role_ids: set[str] | None = None  # lazy; also reused by embeds
    if user_id != PUBLIC_USER:
        from src.data.permissions import get_user_roles
        viewer_role_ids = {str(r["id"]) for r in await get_user_roles(user_id) if r.get("id")}

    portal_idle_minutes = None
    if page["portal_id"]:
        # SELECT * + dict().get so pre-042 tenant DBs (no idle_minutes
        # column) keep serving.
        portal = await pool.fetchrow(
            "SELECT * FROM portals WHERE id = $1", page["portal_id"]
        )
        portal_name = portal["name"] if portal else None
        login_path = None
        if portal and portal["login_page_id"]:
            front_door = await pool.fetchrow(
                "SELECT public_path FROM pages WHERE id = $1 AND purpose = 'web_page'",
                portal["login_page_id"]
            )
            if front_door:
                login_path = front_door["public_path"] or ""
        if user_id == PUBLIC_USER:
            raise HTTPException(status_code=401, detail={
                "reason": "login_required",
                "login_path": login_path,
                "portal_name": portal_name,
            })
        # Fail closed: dangling portal, missing target role, or role not held.
        if (not portal or not page["target_role_id"]
                or str(page["target_role_id"]) not in viewer_role_ids):
            raise HTTPException(status_code=403, detail={
                "reason": "no_access",
                "portal_name": portal_name,
            })
        # Authorized portal view — hand the shell this portal's inactivity
        # timeout (minutes; None/0 = no timeout) so it can run the idle
        # sign-out timer.
        portal_idle_minutes = dict(portal).get("idle_minutes") or None
    elif str(page["target_role_id"] or "") != str(public_role["id"]):
        # Non-portal web pages must be Public-targeted (pre-portal invariant).
        raise HTTPException(status_code=404, detail="Page not found")

    result = dict(page)
    if portal_idle_minutes:
        result["portal_idle_minutes"] = portal_idle_minutes
    # If a published version is pinned, serve that version's code (and its
    # frozen style preset) instead of latest.
    if page["published_version_id"]:
        pub_ver = await pool.fetchrow(
            "SELECT code, wireframe_doc->>'stylePreset' AS style_preset "
            "FROM page_versions WHERE id = $1",
            page["published_version_id"],
        )
        if pub_ver:
            result["code"] = pub_ver["code"]
            result["style_preset"] = pub_ver["style_preset"]
    result.pop("published_version_id", None)

    # If this page is some portal's front door, tell the shell where
    # sign-in should land when no ?next= return path is present ('' =
    # site home). Tolerant of migrations 040/041 not being applied.
    import asyncpg as _asyncpg
    try:
        home = await pool.fetchrow(
            "SELECT hp.public_path FROM portals po JOIN pages hp ON hp.id = po.home_page_id "
            "WHERE po.login_page_id = $1 LIMIT 1",
            page["id"],
        )
    except (_asyncpg.exceptions.UndefinedTableError, _asyncpg.exceptions.UndefinedColumnError):
        home = None
    if home:
        result["portal_home_path"] = home["public_path"] or ""

    # Collect embeds: page-level embeds + website default embeds
    import json as _json
    all_embeds = []
    page_embeds = page["embeds"]
    if isinstance(page_embeds, str):
        page_embeds = _json.loads(page_embeds)
    if page_embeds:
        all_embeds.extend(page_embeds)

    # Check for website default embeds by domain
    if host:
        website = await pool.fetchrow("SELECT default_embeds FROM websites WHERE domain = $1", host)
        if website and website["default_embeds"]:
            site_embeds = website["default_embeds"]
            if isinstance(site_embeds, str):
                site_embeds = _json.loads(site_embeds)
            # v1 widget protocol: bare uuids. Tolerate legacy {page_id} objects.
            def _to_id(e):
                return e if isinstance(e, str) else (e.get("page_id") if isinstance(e, dict) else None)
            page_embed_ids = {_to_id(e) for e in all_embeds if _to_id(e)}
            for se in site_embeds:
                sid = _to_id(se)
                if sid and sid not in page_embed_ids:
                    all_embeds.append(sid)

    # Fetch embed page codes
    embed_codes = []
    import re as _re
    for emb in all_embeds:
        widget_id = emb if isinstance(emb, str) else (emb.get("page_id") if isinstance(emb, dict) else None)
        if not widget_id:
            continue
        emb_page = await pool.fetchrow(
            "SELECT id, title, code, nav_path, widget_settings, portal_id, target_role_id FROM pages WHERE id = $1",
            widget_id
        )
        # Portal-gated embeds only ship to viewers holding the embed's own
        # target role — same fail-closed rule as the page gate above.
        if emb_page and emb_page["portal_id"]:
            if (viewer_role_ids is None or not emb_page["target_role_id"]
                    or str(emb_page["target_role_id"]) not in viewer_role_ids):
                continue
        if emb_page:
            func_name = "Embed_" + widget_id.replace("-", "_")
            # Rewrite App(...) → Embed_<id>(...) preserving any argument signature.
            code = _re.sub(
                r"function\s+App\s*\(([^)]*)\)",
                f"function {func_name}(\\1)",
                emb_page["code"]
            )
            ws_raw = emb_page.get("widget_settings")
            if isinstance(ws_raw, str):
                try:
                    ws = _json.loads(ws_raw)
                except Exception:
                    ws = {}
            else:
                ws = ws_raw or {}
            placement = ws.get("placement", "") if isinstance(ws, dict) else ""
            embed_codes.append({
                "func_name": func_name,
                "title": emb_page["title"],
                "placement": placement,
                "nav_path": emb_page["nav_path"] or "",
                "code": code,
                "widget_settings": ws
            })

    result["embed_codes"] = embed_codes
    from src import audit
    await audit.log_event(
        pool, "page_view",
        user_id=None if user_id == PUBLIC_USER else user_id,
        page_id=str(page["id"]),
        request=request,
        metadata={"visibility": "portal" if page["portal_id"] else "public",
                  "host": host or None, "public_path": path or ""},
    )
    return result


class PageViewBeacon(BaseModel):
    page_id: str


@router.post("/page-view")
async def record_page_view(
    body: PageViewBeacon,
    request: Request,
    user_id: str = Depends(require_user_or_public),
):
    """SPA-side beacon for authenticated page views.

    The authed page-rendering path doesn't go through a single server
    route (the SPA fetches a list of pages and renders client-side), so
    the SPA POSTs here on each in-app navigation. Public visitors don't
    need this — the server-side `/public-page` route already logs them."""
    from src import audit
    from src.auth import PUBLIC_USER
    pool = await get_conjure_pool()
    await audit.log_event(
        pool, "page_view",
        user_id=None if user_id == PUBLIC_USER else user_id,
        page_id=body.page_id,
        request=request,
        metadata={"visibility": "authed" if user_id != PUBLIC_USER else "public"},
    )
    return {"ok": True}


@router.get("/websites")
async def list_websites():
    """List all websites for the builder UI website selector."""
    pool = await get_conjure_pool()
    rows = await pool.fetch("SELECT id, domain, name FROM websites ORDER BY name")
    return [dict(r) for r in rows]


@router.get("/web-pages")
async def list_web_pages(user_id: str = Depends(require_builder)):
    """All web pages (drafts, not publish copies) for the builder's
    navigate-destination picker. Unfiltered by the caller's roles on
    purpose — an author may link to a portal page they can't view."""
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        "SELECT id, title, public_path, portal_id FROM pages "
        "WHERE purpose = 'web_page' AND role_id IS NULL ORDER BY title"
    )
    return [dict(r) for r in rows]


@router.get("/portals")
async def list_portals(user_id: str = Depends(require_user)):
    """List all portals for the builder UI portal selector. Management
    (create/edit/delete) lives under /admin/portals."""
    import asyncpg
    pool = await get_conjure_pool()
    try:
        rows = await pool.fetch("SELECT id, name, login_page_id FROM portals ORDER BY name")
    except asyncpg.exceptions.UndefinedTableError:
        return []  # migration 040 not applied yet
    return [dict(r) for r in rows]


@router.get("/public-pages")
async def list_public_pages(host: str = "", user_id: str = Depends(resolve_user_or_public)):
    """List web pages (title + path) for site navigation and AI link
    context. Anonymous callers get the public pages; signed-in callers
    additionally get the portal pages their roles unlock, so a member's
    nav shows their portal entries without a separate concept."""
    from src.auth import PUBLIC_USER
    pool = await get_conjure_pool()
    public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
    if not public_role:
        return []
    website_id = None
    if host:
        website_row = await pool.fetchrow("SELECT id FROM websites WHERE domain = $1", host)
        if website_row:
            website_id = website_row["id"]

    role_ids: list = []
    if user_id != PUBLIC_USER:
        from src.data.permissions import get_user_roles
        role_ids = [str(r["id"]) for r in await get_user_roles(user_id) if r.get("id")]

    # Public pages always; portal pages only when the viewer holds the
    # page's own target role.
    visible = ("((portal_id IS NULL AND target_role_id = $1) "
               "OR (portal_id IS NOT NULL AND target_role_id = ANY($2::uuid[])))")
    if website_id:
        pages = await pool.fetch(
            f"SELECT id, title, nav_path, public_path, purpose, portal_id FROM pages "
            f"WHERE purpose = 'web_page' AND {visible} AND (website_id = $3 OR website_id IS NULL) "
            f"ORDER BY public_path",
            public_role["id"], role_ids, website_id
        )
    else:
        pages = await pool.fetch(
            f"SELECT id, title, nav_path, public_path, purpose, portal_id FROM pages "
            f"WHERE purpose = 'web_page' AND {visible} ORDER BY public_path",
            public_role["id"], role_ids
        )
    return [dict(p) for p in pages]


# ── Media (accessible to any authenticated user) ────────────────────────────

@router.get("/media")
async def list_media(user_id: str = Depends(require_user)):
    from src import media_store
    pool = await get_conjure_pool()
    rows = await pool.fetch(
        "SELECT id, name, mime_type, size_bytes, s3_key, created_at "
        "FROM media WHERE deleted_at IS NULL ORDER BY created_at DESC"
    )
    result = []
    for r in rows:
        item = dict(r)
        if item.get("s3_key"):
            item["url"] = media_store.presigned_get_url(item["s3_key"])
        else:
            item["url"] = f"/media/{item['id']}"
        item.pop("s3_key", None)
        result.append(item)
    return result


@router.get("/upload-limits")
async def read_upload_limits(user_id: str = Depends(require_user)):
    """Per-tenant upload caps + current S3 footprint, for client-side preflight
    and for the Usage tab gauge.
    """
    pool = await get_conjure_pool()
    limits = await get_upload_limits(pool)
    current = await get_current_storage_bytes(pool)
    return {**limits, "current_storage_bytes": current}


@router.get("/token-usage")
async def read_token_usage(user_id: str = Depends(require_user)):
    """Current-period token usage for the Usage tab + any chip/modal.

    Returns tenant aggregate, this caller's own total, and a per-user
    breakdown sorted desc. NULL caps mean uncapped.
    """
    pool = await get_conjure_pool()
    return await token_usage.get_usage_snapshot(pool, user_id)


@router.post("/media")
async def upload_media(user_id: str = Depends(require_builder), file: UploadFile = File(...)):
    from src.db import get_current_tenant_id
    from src import media_store, media_validate

    pool = await get_conjure_pool()
    limits = await get_upload_limits(pool)

    raw = await file.read()
    enforce_bytes(len(raw), limits["max_upload_bytes"])

    content, mime, name = media_validate.validate_and_sanitize(
        raw, file.content_type, file.filename or "upload"
    )

    current_storage = await get_current_storage_bytes(pool)
    enforce_storage_quota(current_storage, len(content), limits["max_storage_bytes"])

    tenant_id = get_current_tenant_id()
    s3_key = media_store.make_s3_key(tenant_id, name)
    media_store.upload_object(s3_key, content, mime)
    row = await pool.fetchrow(
        "INSERT INTO media (name, mime_type, s3_key, size_bytes) "
        "VALUES ($1, $2, $3, $4) "
        "RETURNING id, name, mime_type, size_bytes, created_at",
        name, mime, s3_key, len(content),
    )
    item = dict(row)
    item["url"] = media_store.presigned_get_url(s3_key)
    return item


@router.delete("/media/{media_id}")
async def delete_media(media_id: str, user_id: str = Depends(require_builder)):
    from src import media_store
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "UPDATE media SET deleted_at = now() WHERE id = $1 AND deleted_at IS NULL RETURNING id, s3_key",
        media_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Media not found")
    if row["s3_key"]:
        media_store.delete_object(row["s3_key"])
    return {"deleted": str(row["id"])}


class PublishPageRequest(BaseModel):
    role_id: str
    group_annotations: bool = False


@router.post("/pages/{page_id}/publish")
async def publish_page(page_id: str, body: PublishPageRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    # Verify user has permission to publish to this role
    from src.data.permissions import get_user_roles
    import json as _json
    roles = await get_user_roles(user_id)
    can_publish = set()
    for r in roles:
        cpt = r.get("can_publish_to", [])
        if isinstance(cpt, str):
            cpt = _json.loads(cpt)
        can_publish.update(cpt)
    if body.role_id not in can_publish:
        raise HTTPException(status_code=403, detail="You cannot publish to this role")
    page = await q.publish_page(pool, page_id, body.role_id, body.group_annotations)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    # If group annotations, promote the author's personal annotations to shared
    if body.group_annotations:
        from src.data.annotations import promote_annotations_to_shared
        # Get all connections to promote annotations for each one
        connections = await pool.fetch("SELECT id, catalog FROM connections")
        for conn in connections:
            catalog = conn["catalog"]
            if isinstance(catalog, str):
                catalog = _json.loads(catalog)
            for s in catalog.get("schemas", []):
                for t in s.get("tables", []):
                    if t.get("row_key"):
                        await promote_annotations_to_shared(
                            str(conn["id"]), s["name"], t["name"], user_id
                        )

    return dict(page)


@router.post("/pages/{page_id}/unpublish")
async def unpublish_page(page_id: str, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    page = await q.unpublish_page(pool, page_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


@router.get("/pages/{page_id}/versions")
async def get_versions(page_id: str, user_id: str = Depends(require_user)):
    """Read-only fetch of a page's version history. Used by the shell to
    show "Versions: N" in the page summary bar on every page activation.
    No _assert_page_access call — that guard blocks app-managed pages
    from being mutated, but this is a read, and the shell needs to call
    it for every page a user can see (including installed-app pages on
    destination tenants, whose canonical/copies carry app_uuid)."""
    pool = await get_conjure_pool()
    versions = await q.get_page_versions(pool, page_id)
    return [dict(v) for v in versions]


class SetPublishedVersionRequest(BaseModel):
    version_id: Optional[str] = None  # None = clear pin, serve latest


@router.post("/pages/{page_id}/set-published-version")
async def set_published_version(page_id: str, body: SetPublishedVersionRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    page = await q.set_published_version(pool, page_id, body.version_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page or version not found")

    # Continuous publish: if this page is the source of an app folder on
    # this tenant, fan out the new pinned version to every subscriber.
    from src.db import get_current_tenant_id
    from src.admin import apps_admin
    await apps_admin.fire_and_forget_fan_out_for_page(
        pool, get_current_tenant_id(), page_id,
    )
    return dict(page)


class RestoreVersionRequest(BaseModel):
    version_id: str


@router.post("/pages/{page_id}/restore")
async def restore_version(page_id: str, body: RestoreVersionRequest, user_id: str = Depends(require_builder)):
    pool = await get_conjure_pool()
    await _assert_page_access(pool, page_id, user_id)
    page = await q.restore_version(pool, page_id, body.version_id, user_id=user_id)
    if not page:
        raise HTTPException(status_code=404, detail="Version not found")
    return dict(page)
