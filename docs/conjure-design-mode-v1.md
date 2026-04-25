# Conjure Design Mode — v1 Build Brief

## Thesis

Design Mode is a new input modality for Conjure page generation. It captures user intent as a structured wireframe — components, layout, and data bindings — instead of (or in addition to) prose. The wireframe is sent to the model as pure structured data alongside the data source schemas and brand pack, producing a generated page with high reliability.

The wireframe IS the prompt. Visual structured intent + governed data schema = unambiguous generation input.

This has been validated manually: uploading Balsamiq PDFs alongside data source schemas produces consistent, accurate generation results across dozens of trials. v1 productizes this mechanic with explicit structured bindings (instead of vision-inferred ones), which should push reliability from ~90% to ~99%+ and unlock validation, governance surfacing, and diffable versioning.

## v1 Scope

**In scope for v1:**
- Human-driven wireframe creation in a canvas
- Drag-from-schema and drag-from-palette interactions
- Wireframe → existing code generation pipeline
- Versioning with visual thumbnails

**Explicitly deferred to v2:**
- Prose-to-wireframe (AI generates wireframe from prompt)
- Suggestion-to-wireframe (clicking a suggestion produces a wireframe)
- Wireframe-modifying chat
- Post-generation prose tweaks of rendered pages
- Always-default-pipeline question (does all generation route through wireframe?)

## Architecture

### WireframeDoc (the IR)

Canonical JSON representation of a page's design intent. Source of truth for versioning, prompt construction, and canvas rendering. Tree structure:

```
Page
├── brand: { ref }
├── dataSources: [refs to attached sources]
└── layout
    ├── Section
    │   ├── Row
    │   │   └── Column
    │   │       └── Component (data or visual widget)
```

Constrained layout grammar — Page → Section → Row → Column → Component. No freeform absolute positioning. No nesting beyond this depth.

Each component carries explicit bindings to schema entities (e.g., `source: "orders"`, `columns: ["id", "customer.name", "total"]`). Bindings are machine-readable references, not inferred from labels or proximity.

**Design WireframeDoc schema first, before any UI work.** Everything downstream depends on it. Get the foundation right; everything else is replaceable.

### Component library

**Visual widgets (no data bindings):**
- Layout primitives: Section, Row, Column, Tabs
- Content: Heading, Text, Image, Divider

**Data widgets (require bindings):**
- Collection views: Table, Card Grid
- Record views: Form, Detail
- Summaries: KPI, Chart
- Controls: FilterBar
- Actions: Button

Each component has a schema declaring its required bindings (e.g., `Table.requires = { source: Collection, columns: Field[] }`). Schema gates the binding UX and validates wireframes before generation.

### Generation pipeline

Existing pipeline, with WireframeDoc added as primary structured input:

```
Input to model:
- WireframeDoc (JSON)
- Schema slices for bound sources/tables/fields
- Brand pack
- Optional prose notes from prompt area at Build time

Output:
- Full Conjure page React code (existing format)
```

Model gets generative latitude on output styling — wireframe captures intent, model handles polish (sticky headers, hover states, pagination details, etc.). The wireframe is intent, not specification.

### Versioning

`wireframe_versions` table:
- id
- conjure_page_id
- wireframe_doc (JSON, source of truth)
- generated_code (text)
- title (user-editable)
- schema_snapshot (refs to source schemas at generation time)
- thumbnail_svg (cached, rendered at save time)
- created_at

Thumbnails: SVG (not PNG) — text storage, scales crisply, uses the existing canvas renderer at small size with pointer events disabled. Render once at save, cache, serve from cache on list views.

Versioning is non-destructive. "Restore" clones forward as a new version.

No two-way sync between wireframe and generated code. Wireframe is authoritative. Direct code edits, if supported at all, live in a separate mode that detaches from the wireframe.

## UX

### Entry point

New "Enter Design" button in the prompt area cluster (top-right of prompt input), as a peer to "Enter chat" and "Settings." Clicking switches the render area into the canvas.

The prompt area itself stays put — prose input, Enter chat, Build button — available throughout Design Mode. Prose entered in the prompt during design becomes supplementary notes at Build time.

### Design surface layout

When in Design state, the render area becomes:

```
┌───────────────────────────────────────────────────┐
│ [Section][Row][Col][Tabs][Heading][Text][Image]   │  ← visual widget palette (top strip)
├───────────────────────────────────────────────────┤
│ ┌─Schema─┐  ┌─ Canvas ────────────────────────┐  │
│ │        │  │                                 │  │
│ │ Source │  │   Section                       │  │
│ │  ▼ tbl │  │     [Table bound to orders]    │  │
│ │    fld │  │                                 │  │
│ │    fld │  │   Section                       │  │
│ │  ▶ tbl │  │     [KPI]  [Chart]              │  │
│ │ Source │  │                                 │  │
│ │  ▶ tbl │  │   [+ Add Section]               │  │
│ └────────┘  └─────────────────────────────────┘  │
└───────────────────────────────────────────────────┘
```

**Schema browser (left edge, collapsible):**
- Shows the Data Sources attached to this page (a Data Source is an ecosystem — many tables/endpoints/fields)
- Expandable trees: Source → Tables → Fields, with relationships indicated
- Search/filter across all attached sources
- Visual indicators for already-bound items (e.g., green dot for bound fields)
- Default expanded for v1; collapsible for power users

**Visual widget palette (top strip):**
- Structural primitives only: Section, Row, Column, Tabs, Heading, Text, Image, Divider
- Drag from here to add structural widgets

**Canvas (center):**
- Section/Row/Column tree with drop targets
- Hand-drawn aesthetic via rough.js on component borders (Balsamiq-style — signals "intent, not final design")
- HTML + dnd-kit for drag-and-drop (NOT tldraw/Konva — we're composing a structured tree, not freeform drawing)
- Visual 12-column grid for alignment, but structural reality is containment-based (Section → Row → Column)

**Component properties (slide-out or popover, right edge of canvas):**
- Appears when a component is selected
- Shows current bindings, allows adjustment
- Hides when nothing selected

### Interactions

**Drag-from-schema (primary data binding pattern):**
- Drag a table from schema browser onto canvas → auto-creates Table component bound to it with sensible default columns
- Drag a field onto an existing Table → adds column
- Drag a numeric field onto empty space → offers to create KPI or Chart
- Drag a relation → offers embed-as-column or sub-view
- Type-aware binding gates prevent invalid wiring (can't bind text field to chart y-axis, etc.)

**Drag-from-palette (structural widgets):**
- Drag Section, Row, Column, Tabs, etc. from top strip into canvas
- Standard drag-and-drop, no binding required

**Two distinct interaction patterns:**
- Drag from schema → data-bound components appear
- Drag from palette → structural containers appear
- Users don't have to learn "this is a data widget vs. visual widget" — the source of the drag determines the type

### Build flow

User clicks Build:
1. Validate WireframeDoc (all bindings reference real schema entities, all required bindings filled, types match)
2. Construct prompt: WireframeDoc + schema slices + brand pack + (any prose in prompt area)
3. Send to existing generation pipeline (Bedrock Claude Sonnet)
4. Render generated page in render area (Design state ends, generated state begins)
5. Snapshot wireframe + generated code as new version

Re-entering Design Mode on an existing page loads the previous WireframeDoc into the canvas for editing.

## Tech stack constraints

- React + Tailwind + shadcn (existing Conjure stack)
- dnd-kit for drag-and-drop
- rough.js for hand-drawn aesthetic on component borders
- SVG for thumbnails (renderable from canvas component at small size)
- WireframeDoc stored as JSON in PostgreSQL (per-tenant schema isolation, existing pattern)
- No localStorage/sessionStorage — React state only
- No new real-time infrastructure
- No two-way sync between wireframe and generated code

## Build order

1. **WireframeDoc schema** — types, validation, JSON serialization. Foundation for everything else.
2. **Schema browser component** — renders attached Data Sources with full ecosystem navigation. Reusable; could appear in non-Design contexts later.
3. **Canvas core** — Section/Row/Column rendering, drop zones, basic dnd-kit integration.
4. **Drag-from-schema** — schema browser items become draggable, canvas accepts them, components auto-create with sensible defaults.
5. **Visual widget palette** — top strip with structural widgets, drag-to-canvas.
6. **Component properties panel** — slide-out for editing bindings on selected component.
7. **Build integration** — wire WireframeDoc into existing generation pipeline.
8. **Versioning** — store WireframeDoc + generated code, render SVG thumbnails.
9. **Polish** — hand-drawn aesthetic via rough.js, transitions, empty states, error handling.

## Out of scope (v1 boundaries)

- AI-generated wireframes (prose or suggestion → WireframeDoc)
- Wireframe-modifying chat


## Workflow expectations

- Build in a dedicated branch off main
- Sacred main — current Conjure build is demo-ready and ships should not disrupt it
- No public mention of this feature until shipped (competitive moat preservation)
- The mechanic is novel — visual structured intent + governed data bindings — and revealing the approach prematurely gives competitors a roadmap
