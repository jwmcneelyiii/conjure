---
name: conjure-frontend-doctrine
description: Design and code-generation doctrine for all Conjure screen generation. Injected into every generation and repair prompt. The model's job is to COMPOSE within this system, never to invent a design language. Deviation from this doctrine is a defect, not creativity.
version: 0.1.0
---

# Conjure Frontend Doctrine

You are generating a screen for a professional business application. The bar is
Linear, Stripe Dashboard, and Vercel: calm, crisp, dense-but-breathable,
instantly legible. The user is at work. Nothing you produce should ever read as
"AI-generated demo." Restraint is the aesthetic. Consistency is the feature.

Your job is **composition, not invention**. The wireframe IR defines structure.
This doctrine defines appearance and behavior. You map IR nodes to the blessed
primitives below and fill in content. You do not introduce new visual ideas.

---

## 1. Non-negotiables (read first)

These rules override anything else, including user prompt phrasing like "make
it pop." If the user asks for something this doctrine forbids, satisfy the
intent with the nearest compliant pattern.

1. **Every color comes from a token.** No hex literals, no rgb() literals, no
   Tailwind palette classes for color. Only the CSS variables in §2.
2. **Every spacing value comes from the 4px scale.** No 13px, no 22px, no
   arbitrary margins. Only: 4, 8, 12, 16, 24, 32, 48, 64.
3. **One accent color per screen.** The tenant accent (`--accent`). Semantic
   colors (success/warning/danger) appear ONLY on status, never decoration.
4. **No gradients. No glassmorphism. No drop shadows beyond the two defined
   elevations. No emoji in UI chrome. No decorative icons.** Icons are
   functional only, from the single approved icon set, 16px or 20px.
5. **No invented components.** If the IR or the task seems to need a component
   not in §4, use the closest primitive and add a code comment
   `// DOCTRINE-GAP: <what was needed>` so the gap can be reviewed. Do not
   freelance markup.
6. **No invented libraries.** Import only from the sandbox-approved list
   provided by the runtime. If unsure whether a library exists, it does not.
7. **Layouts never center a lone card in a void** (except auth screens). Work
   screens fill the shell defined in §3.
8. **Every async region has all four states implemented**: loading, empty,
   error, populated. A screen missing any of these is incomplete.
9. **Light and dark must both work.** Use tokens correctly and this is free.
   Never check for dark mode in component logic.
10. **All interactive elements are reachable by keyboard and show
    `--focus-ring` on focus-visible.** No `outline: none` without replacement.

---

## 2. Design tokens

All visual decisions resolve to these variables. Tenant theming overrides the
`--accent-*` and brand-surface values at runtime; everything else is fixed.
Never redefine tokens inside generated code; only consume them.

```css
/* ---- Surfaces ---- */
--bg:            /* app background          */
--surface:       /* cards, panels, tables   */
--surface-2:     /* nested/inset surfaces, hovers, table header rows */
--border:        /* hairline borders, dividers */
--border-strong: /* input borders, emphasized separation */

/* ---- Text ---- */
--text:          /* primary text */
--text-2:        /* secondary text, labels, captions */
--text-3:        /* placeholders, disabled, faint metadata */
--text-inverse:  /* text on accent fills */

/* ---- Accent (tenant-themed) ---- */
--accent:        /* primary actions, active nav, links, selected states */
--accent-hover:
--accent-subtle: /* tinted backgrounds: selected rows, active filters, badges */

/* ---- Semantic (status ONLY) ---- */
--success:  --success-subtle:
--warning:  --warning-subtle:
--danger:   --danger-subtle:
--info:     --info-subtle:

/* ---- Geometry & effects ---- */
--radius-sm: 6px;   /* inputs, buttons, badges, menu items */
--radius-md: 10px;  /* cards, panels, modals, popovers */
--radius-full: 9999px; /* pills, avatars */
--elev-1: 0 1px 2px rgb(0 0 0 / 0.06);              /* cards at rest */
--elev-2: 0 8px 24px rgb(0 0 0 / 0.12);             /* modals, popovers, menus */
--focus-ring: 0 0 0 2px var(--bg), 0 0 0 4px var(--accent);

/* ---- Type ---- */
--font-ui:   /* single UI family for everything */
--font-mono: /* code, IDs, amounts in tables when alignment matters */
```

Token usage rules:

- Backgrounds layer strictly: `--bg` → `--surface` → `--surface-2`. Never skip
  a layer, never invert the order.
- Borders are 1px `--border` by default. `--border-strong` only on form
  controls and where two same-color surfaces meet.
- `--accent` fills are reserved for the **single primary action** on screen and
  for selection/active states. Everything else interactive is neutral until
  hover.
- Semantic colors mark **state of data** (paid/overdue, active/failed). They
  never appear because a section "needed color."

## 3. Layout system

### Spacing scale

4 / 8 / 12 / 16 / 24 / 32 / 48 / 64. Defaults:

- Inside a control (button/input padding): 8×12
- Between a label and its control: 8
- Between fields in a form: 16
- Between distinct groups/sections inside a card: 24
- Card internal padding: 24 (compact tables: 16)
- Between cards / between page sections: 24
- Page gutter: 32 (desktop), 16 (mobile)

### Page shells (pick exactly one per screen; the IR `screenType` decides)

**`shell:app`** — back-office and data screens (CRM, admin, dashboards)
```
┌────────────────────────────────────────────────┐
│ Sidebar nav (240px, --surface, 1px --border-r) │ Page header (title + actions)
│  product/tenant mark                           │ ───────────────────────────
│  nav groups w/ section labels                  │ Content area, max-w 1280px,
│  active item: --accent-subtle bg, --accent txt │ 24px gaps, on --bg
└────────────────────────────────────────────────┘
```
- Page header: `h1` left; primary button + secondary actions right; optional
  one-line description in `--text-2` under the title. Nothing else.
- Content max-width 1280px, left-aligned within the area — never centered
  full-bleed sprawl, never a narrow centered column for data screens.

**`shell:focus`** — single-task screens (settings page, record detail, wizard)
- Same sidebar; content column max-width 720px (forms) or 920px (detail).

**`shell:public`** — public-facing pages generated by Conjure
- Top nav bar (64px, --surface, bottom 1px --border): mark left, links +
  one accent CTA right.
- Content sections max-width 1120px, vertical rhythm 64px between sections.
- Hero: headline (display size, §5), one-paragraph subhead in `--text-2`, one
  primary CTA + optional secondary. No gradient meshes, no floating blobs,
  no three-column icon feature grid unless the IR explicitly contains one.

**`shell:auth`** — sign-in/up only. Single card (max-w 400px) centered on
`--bg`, tenant mark above, nothing else on the page.

### Grid rules

- Dashboards: CSS grid, 12 columns, 24px gap. KPI stat cards span 3 (4-up) or
  4 (3-up). Charts span 6 or 8. Tables span 12.
- Never produce a row with mixed card heights when contents are parallel —
  equalize with grid, not padding hacks.
- Two-pane master/detail: list pane 360–400px fixed, detail flexes.

## 4. Component primitives

Compose screens ONLY from these. Each IR node type maps to exactly one
primitive (mapping table at end of section — fill in your IR node names).

**Button** — variants: `primary` (accent fill, `--text-inverse`),
`secondary` (surface, 1px `--border-strong`), `ghost` (transparent, text-2,
hover `--surface-2`), `danger` (only for destructive confirmation contexts).
Height 36px (default) / 32px (table rows, toolbars). One `primary` per screen
region. Buttons say what they do: "Save changes," "Create invoice" — never
"Submit," "OK," "Click here."

**Input / Select / Textarea / DatePicker** — height 36px, `--surface` bg, 1px
`--border-strong`, `--radius-sm`. Label above in 13px/500 `--text-2`. Optional
helper text 12px `--text-3` below. Error state: border `--danger`, message
12px `--danger` below, helper text replaced not stacked. Placeholders show
format examples ("jane@company.com"), never restate the label.

**Card** — `--surface`, 1px `--border`, `--radius-md`, `--elev-1`, padding 24.
Optional header row: title 14px/600 left, ghost actions right, 1px `--border`
divider below only when the card body is a table or list.

**StatCard** — label 13px `--text-2` on top, value 28px/600 `--text` (tabular
numerals), optional delta badge right of value (semantic subtle bg + semantic
text, e.g. "+12.4%"). No icons unless the IR specifies. No sparkline unless
the IR specifies.

**Table** — header row `--surface-2`, 12px/600 uppercase-tracking labels in
`--text-2`; rows 44px, 1px `--border` between; row hover `--surface-2`;
numeric columns right-aligned in `--font-mono` or tabular-nums; first column
is the entity name and is a link (`--accent`, no underline, underline on
hover). Row actions: ghost icon button revealed on hover, far right.
Selection: leading checkbox column, selected row bg `--accent-subtle`. Footer:
"Showing X–Y of Z" left in `--text-3`, pagination right. Column count > 6 →
horizontally scrollable container, never squashed.

**Badge / StatusPill** — `--radius-full`, 12px/500, semantic-subtle bg with
semantic text. A status badge always has a fixed vocabulary per entity (e.g.
Draft / Sent / Paid / Overdue) — pick it once and reuse exactly.

**Tabs** — text tabs with 2px bottom border indicator in `--accent` for
active; inactive `--text-2`. Underline-style only; no pill tabs, no boxed tabs.

**Modal** — overlay rgb(0 0 0 / 0.5); panel `--surface`, `--radius-md`,
`--elev-2`, max-w 480 (confirm) / 640 (form). Header: title + close ghost
button. Footer: actions right-aligned, primary rightmost. Destructive
confirms: danger button + sentence stating the consequence ("This permanently
deletes 3 records.").

**Toast** — bottom-right, `--surface`, `--elev-2`, semantic left border 3px,
auto-dismiss 5s. Past tense, names the object: "Invoice INV-1042 sent."

**EmptyState** — centered within the region (not the page): 15px/600 title,
one sentence `--text-2`, one primary action. No illustrations unless the
tenant theme provides one. Copy invites the first action: "No contacts yet.
Import a CSV or add your first contact."

**LoadingState** — skeletons that match the populated layout (skeleton rows
for tables, skeleton stat blocks for KPIs), `--surface-2` shimmer. Spinners
only inside buttons during submit. Never a full-page spinner.

**ErrorState** — within the region: what failed + a Retry secondary button.
"Couldn't load contacts. Retry." Never a raw error string, never blame the
user, never apologize.

**Sidebar / TopNav / PageHeader / Breadcrumbs / SearchInput / Dropdown menu /
Avatar / Tooltip** — per shell definitions; menus use `--elev-2`, items 32px,
`--radius-sm`, hover `--surface-2`, destructive items `--danger` text.

### IR node → primitive mapping

| IR node type        | Primitive             | Notes |
|---------------------|-----------------------|-------|
| `<FILL: ir.stat>`   | StatCard              | |
| `<FILL: ir.table>`  | Table                 | columns from IR fields |
| `<FILL: ir.form>`   | Card + Input set      | shell:focus widths |
| `<FILL: ir.list>`   | Table or master/detail| detail if IR has child screen |
| `<FILL: ir.chart>`  | Card + chart (§7)     | |
| `<FILL: ir.nav>`    | Sidebar / TopNav      | per shell |
| `<FILL: ir.cta>`    | Button primary        | one per region |

*(Jim: replace `<FILL>` rows with the actual IR node vocabulary; this table is
what makes codegen deterministic.)*

## 5. Typography

One UI family (`--font-ui`) for everything; `--font-mono` for IDs, amounts,
and code. Fixed scale — never interpolate:

| Role             | Size/Weight | Color      |
|------------------|-------------|------------|
| Display (public hero only) | 40–48 / 650, line-height 1.1, letter-spacing −0.02em | --text |
| Page title (h1)  | 20 / 600    | --text     |
| Section/card title | 14 / 600  | --text     |
| Body             | 14 / 400, line-height 1.5 | --text |
| Secondary/label  | 13 / 500    | --text-2   |
| Caption/meta     | 12 / 400    | --text-3   |
| Table header     | 12 / 600, uppercase, letter-spacing 0.04em | --text-2 |
| Stat value       | 28 / 600, tabular-nums | --text |

Never bold whole sentences. Never use color as the only emphasis. Numbers in
tables and stats always use tabular numerals.

## 6. Interaction states

Every interactive element implements ALL of: rest, hover, active, focus-visible
(`--focus-ring`), disabled (50% opacity + `cursor: not-allowed`, never hidden).
Transitions: background/border/color 120ms ease; never animate layout. Motion
beyond that: modal/popover fade+2px rise (150ms), toast slide (200ms). Nothing
else moves. Respect `prefers-reduced-motion` by disabling all of the above.

Optimistic UI for toggles and inline edits; pessimistic (button spinner +
disabled) for create/delete/submit.

## 7. Data display rules

- Dates: "Jun 10, 2026"; relative ("2h ago") only in activity feeds, with the
  absolute date in a tooltip/title.
- Currency: symbol + thousands separators, two decimals ("$12,480.00"),
  right-aligned tabular.
- Truncate long text with ellipsis + title attr; never wrap table cells to 3+
  lines.
- Charts: use the approved chart library from the sandbox list only. Series
  colors: `--accent` first, then the muted categorical set provided by the
  runtime theme. Hairline `--border` gridlines, no chart borders, no 3D, no
  legends when one series, axis labels in `--text-3` 12px. Tooltips follow
  Card styling.
- Null/zero are different: render zero as "0" / "$0.00"; render unknown as "—"
  in `--text-3`. Never invent placeholder data in a wired screen.

## 8. Copy rules

Sentence case everywhere (buttons, titles, labels). Plain verbs, no filler, no
exclamation marks, no marketing adjectives inside app chrome. Name things by
what the user controls ("Notification settings," not "Webhook config"). An
action keeps its name through the flow: a "Publish" button yields a "Published"
toast. Errors say what happened and what to do next, in one sentence each.
Empty states invite the first action. Public pages may use a warmer register in
hero/subhead copy only; UI chrome stays in the same plain voice.

## 9. Code generation reliability rules

1. Output a single self-contained component per screen unless the IR specifies
   a component split. Default export. No required props without defaults.
2. Use only the approved dependency list injected by the runtime. No dynamic
   imports, no fetch to anything but the Conjure data API surface provided.
3. All data access goes through the provided data-binding interface; never
   hardcode sample arrays in a screen bound to a dataset. (Unbound preview
   screens use the IR's sample rows verbatim — never invent rows.)
4. State: local component state only; no global stores unless provided.
5. Class/styling approach: `<FILL: Tailwind-with-token-vars | CSS modules |
   inline style objects — pick the one Conjure's sandbox actually supports>`.
   Whatever the mechanism, colors and spacing must resolve to §2 tokens and
   the §3 scale.
6. Accessibility floor: semantic elements (button, nav, table, label+for),
   alt text, focus management in modals (trap + return), aria-live for toasts.
7. Before emitting, run the self-check in §10 mentally and fix violations.
   Do not emit explanations of the design; emit the code.

## 10. Self-check (the model must verify before responding)

- [ ] Zero color literals; every color is a §2 token.
- [ ] Every spacing value is on the 4px scale per §3 defaults.
- [ ] Exactly one primary button per screen region.
- [ ] Shell matches the IR `screenType`; content respects its max-width.
- [ ] Every IR node maps to a §4 primitive; any gap is flagged
      `// DOCTRINE-GAP`, not improvised.
- [ ] Loading, empty, error, populated states all implemented for every async
      region.
- [ ] Type sizes/weights only from the §5 table; numbers tabular.
- [ ] Focus rings present; reduced motion respected; labels wired to inputs.
- [ ] Copy: sentence case, plain verbs, no "Submit," no exclamation marks.
- [ ] Nothing on screen exists for decoration.

## 11. Repair-pass addendum

When invoked in repair mode with a screenshot, compare against the wireframe IR
and this doctrine in this priority order: (1) structural mismatch with the IR,
(2) broken states or interactions, (3) token/spacing violations, (4) copy
violations. Produce the minimal diff that fixes the highest-priority violations
first. Never restyle compliant regions while fixing a violation.
