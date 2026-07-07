# Responsive AI — creating & editing device canvases with prose

Status: **Phases 1-2 done, Phase 3 (verify) pending** (2026-07-07). Supersedes the earlier
"reference-by-id breakpoint intent" sketch — that dialect is dropped in
favour of reusing the shipped desktop amend pipeline, parameterized by
viewport.

---

## The model (one rule)

**The AI prompt edits the canvas you're looking at.**

| Canvas in focus | Prompt edits | Seed given to the AI |
|---|---|---|
| Desktop | `doc.layout` (desktop tree) | current desktop tree |
| Tablet  | `doc.breakpoints.tablet.layout` | current tablet tree + desktop as reference |
| Mobile  | `doc.breakpoints.mobile.layout` | current mobile tree + desktop as reference |

No modes, no hidden cross-surface edits. Looking at the phone, ask for a
change, the phone changes. This is the vibe-code loop (current state +
prompt → new state) applied to whichever tree is mounted.

### Why this satisfies the foundational principle

`feedback_ai_emit_human_parity` / `feedback_ai_grid_is_human_grid`: the AI may
only emit what a human could author by hand on that surface. A human on the
mobile canvas has the **full palette** on a 4-col grid — so the AI gets the
**full intent language** too, just compiled against the device grid. Every
emit still flows intent → `compile_intent` → `assert_legal_layout` at the
device's column width, so illegal layouts stay *unrepresentable* and the
no-tweak guarantee carries over unchanged. The grid width **is** the
constraint; nothing else needs constraining.

---

## Auto-fill is a one-click AI first-fill (NOT deterministic)

A blank device canvas is worse than useless if the first fill is a lame
single-column stack — that's more work than starting from nothing. So
Auto-fill is **the AI device-prompt path with a canned request**, not a
mechanical restack:

> One click → `handleDesign("Build the {mobile|tablet} layout by adapting the
> desktop design … tasteful, {mobile}-first …")` on the current viewport.

Same route, same pipeline, same server-side `_device_intent_block` guidance as
a typed prompt — the only difference is the request is canned and there's no
typing. The goal is a *tasteful, mostly-done* start you tweak lightly (or not
at all), exactly like a human prompting "rebuild this for mobile."

It's gated to the **blank** device canvas (never overwrites authored work);
once there's content, the AI prompt is how you refine. The old deterministic
`deriveBreakpointTree` / `_restackComponents` helpers are **deleted** — there
is one mechanism now (AI on the canvas in focus), and Auto-fill is just its
zero-typing shortcut.

---

## Modals: one shared pool, per-device wiring (no schema change)

- A **modal definition** (fields, inner layout) is a global page asset —
  one shared pool (`doc.modals`).
- **Which modal a list opens, or whether it opens one at all,** lives on the
  component (`rowAction` + `rowActionTarget`, `wireframe.py:412`), and
  components live in per-device trees. So it's already per-device.

"Device-specific modal" = point this device's list at a different pool
member, or at none:

- desktop table → `rowActionTarget = ModalA` (rich)
- mobile table  → `rowActionTarget = ModalB` (simple), or
- mobile table  → `rowAction: 'none'` (no dialog on the phone), or
- mobile table  → `rowAction: 'detail'` (push a detail screen instead)

**Creating a modal on any canvas just adds it to the shared pool** — there's
nothing special about it. So a device prompt is free to add a device-tailored
dialog and wire that device's lists to it. The write-back **merges** any new
modal into the pool; a device edit never *rewrites* an existing shared modal
(id already present → left as-is), so ModalA stays safe when you're editing
mobile. No redirect, no toast, no "modals are desktop-only" rule.

---

## Implementation

### What's reused vs. new

| Reused as-is | New |
|---|---|
| Intent language + `emit_layout_intent` tool schema | grid dims parameterized (24 / 12 / 4) |
| `compile_intent` placement + `assert_legal_layout` | `page_cols`/`page_rows` params |
| Amend pipeline (existing doc → new intent) | seeded from device tree + desktop reference |
| Independent-tree renderers | — |
| Streaming route + retry-once | `viewport` param + carry-across write-back |
| System prompt (cached blocks) | one device block in the *user* message (keeps cache) |

### Phase 1 — viewport-aware backend (the core)

1. **`grid_spec.page_grid_for(viewport)`** → `(cols, rows)`: desktop `(24, 24)`
   fixed; tablet `(12, MAX_ROWS)`; mobile `(4, MAX_ROWS)`. Device grids are
   row-loose because a phone legitimately stacks tall and scrolls (mirrors the
   `GridLayout` schema: cols capped, rows loose for mobile/tablet).
2. **`compile_intent(intent, *, page_cols, page_rows)`** and
   **`assert_legal_layout(wf, *, page_cols, page_rows)`**: use the params for
   the section grid only. Container inner grids (table = 12-col, modal =
   12×12) are unchanged on every device.
3. **`generate_wireframe_from_prose(..., viewport, reference_wireframe)`**:
   threads viewport → grid dims; on device, adds a user-message block —
   *"You're arranging the {phone|tablet} on a {N}-column grid; here's the
   desktop layout for reference; re-flow, don't copy widths; bind only to
   existing data; do NOT create modals/global actions; you MAY re-point an
   existing list's row action."*
4. **Route** `POST /pages/{id}/wireframe-from-prose`: accept `viewport`
   (default `desktop`). Seed = desktop amend target (desktop) or current device
   tree (device). Write-back branches:
   - desktop → replace `doc.layout`, reattach breakpoints + stylePreset (today's behavior)
   - device → fold the fresh tree into `doc.breakpoints[vp].layout`, leaving
     desktop layout, other trees, actions, and stylePreset intact. Any NEW
     modal the AI emitted is **merged** into the shared pool (by id); existing
     shared modals are never rewritten by a device edit.

### Phase 2 — frontend wiring (`static/index.html`)

- `handleDesign`: stop forcing desktop; send `previewViewport`;
  `setWireframeDoc(data.wireframe_doc)` as today (route returns the whole doc).
- **Reverse the interim hide** — the AI button returns on device canvases,
  now meaningful.
- Auto-fill: rewired to fire `handleDesign(cannedPrompt)` (AI, not the deleted
  deterministic restack); gated to *empty device tree only*; disables while
  generating. No overwrite-confirm (only ever fires on blank).

### Phase 3 — verify

- Tests: device compile legality at 4-col / 12-col; a device prompt mutates
  only `doc.breakpoints[vp]`, never `doc.layout` / `modals`; reuse the
  existing no-coordinates schema test unchanged.
- Playwright sweep: prompt on the mobile canvas → mobile tree changes,
  desktop untouched.

---

## Known behaviors / follow-ups

- **Whole-tree regeneration.** The compiler re-emits the whole tree from
  amended intent (not a surgical patch) — same as desktop amend today.
- **Mobile-only components** become possible (a widget on the phone tree with
  no desktop twin). Coherent under human-parity.
- **Per-component `rowSpan` cap = 24** in the AI tool schema
  (`_GenIntentCell`, `wireframe_gen.py:268`). Fine for most kinds; a Detail
  with >24 stacked fields on mobile could overflow. Pre-existing on desktop,
  more likely to surface on mobile — relax per-viewport later if it bites.

Effort: ~3–4 focused days, Phase 1 the bulk.
