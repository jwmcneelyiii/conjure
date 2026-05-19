# AI Token Trim Plan

A staged plan to reduce per-call AI token consumption and to make the
500K-token tenant cap behave realistically against actual API spend.
Drafted 2026-05-18 after diagnosing that "a few simple page builds"
exhausted the cap — root causes: bloated cached prefix, uncached
`/chat` and `/ai-panel/generate`, cap math that counts cache_read
tokens at full value (they cost ~10%), and dead bus/event prose
shipped in every prompt despite v1 having parked the bus.

This plan assumes the embed feature **stays** — embeds are still used
for public websites via `window.Conjure.embeds` introspection. What
goes is the bus / `emits` / `consumes` / event-vocabulary machinery
that v1 doesn't use.

## Goals (in priority order)

1. **Reduce real tokens billed by Anthropic.** Fewer input tokens
   sent on every call → lower dollar cost, smaller cap consumption.
2. **Make caching actually work where it currently doesn't.**
   `/chat` and `/ai-panel/generate` send 15-25K tokens of static
   system prompt with no `cache_control`. Adding cache blocks turns
   subsequent calls into cheap cache reads.
3. **Make the cap math reflect actual cost.** Cache reads cost ~10%
   of normal input but currently count at full weight against the
   cap. Reweighting (or zeroing) cache_read in the cap SQL multiplies
   the effective budget 3-5× without touching prompts at all.
4. **Sharpen the prompts.** Cutting dead bus prose isn't just about
   tokens — it stops the AI thinking it needs to wire
   `bus.publish('select', …)` into row clicks. Code quality benefit
   alongside the token win.

## Scope guardrails

- **Keep embeds working as they are today.** `window.Conjure.embeds`
  metadata, slot-by-placement layouts, `placement` in widget_settings,
  the per-page embed listing in the dynamic suffix, `embed_banner`,
  and the BUILD_OPTIONS that read `window.Conjure.embeds`
  (`nav_buttons_for_content`, `two_pane_layout`) all stay.
- **Cut bus / event coordination prose only.** `window.Conjure.bus`,
  the `select/filter/upsert` vocabulary, `contexts/emits/consumes`
  in widget_settings, widget code patterns using `bus.publish`/
  `bus.subscribe`, contract summaries in the embed listing — all go.
- **No backwards-compat scaffolding.** widget_settings rows that
  already have a `contexts` array from the bus era keep working
  in the DB; the runtime ignores extra keys. No migration needed,
  no shims for old prompts.
- **Don't start servers, don't commit, don't push.** Jim runs his
  own uvicorn and his own commits.

## Reference: current state

- `GENERATE_STATIC_PREFIX` (cached on `/generate`): ~6,335 tokens
  (PAGE_CONTRACT ~2,946 + WIDGET_PROTOCOL ~703 + BUILD_OUTPUT_RULES
  ~2,684).
- `WIREFRAME_PRIMER` (inserted into dynamic_suffix when amending):
  ~7,300 chars ≈ ~1,800 tokens.
- `AI_PANEL_SYSTEM_PROMPT`: ~973 tokens. Not cached today.
- `capability_context` (dynamic per page): ~5-15K tokens depending
  on tenant catalog size.
- `/chat` system prompt: ~20-30K tokens fully uncached, resent
  every turn.
- Cap math today: `SUM(input + output + cache_read + cache_write)`,
  all four weighted equally. See [src/token_usage.py:243-266](../src/token_usage.py#L243-L266).

## Order of execution

Do tiers top-down. Within a tier, items are independent — pick any
order. Each tier ends with a "validate" step that should produce
a visible improvement before moving on.

---

## TIER 0 — non-prompt fixes (do these FIRST)

These two are the single highest-ROI changes in the whole plan.
Neither touches a prompt; both are 1-3 line edits.

### T0-1. Reweight cache_read in the cap math

**Files**: [src/token_usage.py:60-61](../src/token_usage.py#L60-L61),
[src/token_usage.py:243-266](../src/token_usage.py#L243-L266)

**Change**: in both `_period_total_tenant` and `_period_total_user`
queries, multiply `cache_read_tokens` by 0.1 (or `* 0` to ignore).
In `record()`'s `delta` calc at L60-61, do the same so
threshold-alert math matches the cap math.

Rationale: cache reads cost 10% of input tokens at Anthropic. The
cap should reflect actual dollar cost, not raw token count. With
`* 0.1`, a 25K cache_read becomes 2.5K against the cap — which is
closer to the actual dollar reality.

Cache_write stays at 1× (it's billed at 1.25× input, but rounding
to 1 is fine — the conservatism here is cheap).

**Effort**: trivial. Three SQL spots, one Python spot.
**Effect**: effective tenant budget rises 3-5× immediately. No
prompts change. This makes everything else worth doing instead of
"we cut tokens but the user still hit the cap because cache_read
ate the budget."

### T0-2. Sanity-check the chat history payload

**File**: frontend caller of `/chat` (find in src/static/).
The body is `{ messages: [...full transcript...] }`. Confirm the
frontend isn't sending every message ever — if it is, every chat
turn re-bills the full transcript on top of the system prompt.

If conversations are short (<10 turns) in practice, skip this. If
the frontend does send full transcripts and they grow, decide on
a session-summary approach (out of scope for this plan).

---

## TIER A — add caching to the calls that don't have it

After TIER 0, cache_read tokens are nearly free against the cap.
That makes adding cache_control to `/chat` and `/ai-panel/generate`
hugely valuable: from turn 2+, the big system prefix is virtually
free.

### T A-1. Add cache_control to `/chat`

**File**: [src/conjure/router.py:3558-3613](../src/conjure/router.py#L3558-L3613)

**Change**: stop building `system` as a single concatenated string.
Mirror the three-block pattern from `/generate` at
[L3914-3918](../src/conjure/router.py#L3914-L3918):

```python
chat_static_prefix = CHAT_ADVISOR_BRIEF  # see T B-2 below; for now, use PAGE_CONTRACT + WIDGET_PROTOCOL + the chat-rules paragraph
system_blocks = [
    {"type": "text", "text": chat_static_prefix, "cache_control": {"type": "ephemeral"}},
    {"type": "text", "text": capability_context, "cache_control": {"type": "ephemeral"}},
    {"type": "text", "text": dynamic_suffix},  # wireframe + existing_code (see T A-2)
]
# pass system=system_blocks into messages.stream
```

If you haven't done T B-2 yet, `chat_static_prefix` is just the
existing concatenation of PAGE_CONTRACT + WIDGET_PROTOCOL +
chat-rules. The win is still real — you're caching it instead of
billing it fresh per turn.

**Effort**: trivial.

### T A-2. Move wireframe JSON out of the chat system prompt

**File**: [src/conjure/router.py:3589-3598](../src/conjure/router.py#L3589-L3598)

**Change**: the wireframe is appended to `system` today. Move it
into the user message (or into the uncached dynamic block-[2]).
Reason: the wireframe changes as the user iterates in design mode.
If it's in system, every wireframe edit busts the cache prefix.
Putting it outside system keeps the cache stable across iteration.

**Effort**: small.

### T A-3. Drop the 5K existing_code dump from `/chat`

**File**: [src/conjure/router.py:3600-3601](../src/conjure/router.py#L3600-L3601)

**Change**: delete the line that appends `existing_code[:5000]` to
the system prompt.

Rationale: the chat rules already say "do not generate code"; the
wireframe tells the advisor everything structural; the 5K snippet
was always a partial window for any real page. ~1,200 tokens off
every turn.

Risk: chat loses some ability to reference specific generated JS
when diagnosing. Mitigation: try without it first; if users
complain, add it back conditionally on a keyword like "code" or
"why isn't this working" in the user's message.

**Effort**: trivial.

### T A-4. Add cache_control to `/ai-panel/generate`

**File**: [src/conjure/router.py:4130-4143](../src/conjure/router.py#L4130-L4143)

**Change**: same three-block pattern as T A-1:
- block[0] = `AI_PANEL_SYSTEM_PROMPT` with `cache_control: ephemeral`
- block[1] = scoped capability_context (see T A-5) with `cache_control: ephemeral`
- block[2] = `panel_block` (the dynamic FUNCTION NAME + PANEL SIZE
  bit), uncached

**Effort**: trivial.

### T A-5. Scope aiPanel's capability context to the bound source

**Files**: [src/conjure/router.py:4087-4112](../src/conjure/router.py#L4087-L4112),
[src/data/capability.py:34](../src/data/capability.py#L34)

**Change**: today aiPanel calls
`build_capability_context(user_id, target_type, target_role_id,
conn_ids, None, body.page_id)` — note the `None` for
`selected_tables`. That dumps the entire page's schema slice for
compiling ONE panel.

Look up the wireframe component by `body.component_id`. If it has
a `source: {connectionId, table}`, pass
`selected_tables={connection_id: [table]}` to
`build_capability_context`. Catalog already supports this filter.

If the panel is unbound (no source), fall back to one-line-per-table
mode — a stripped capability_context that lists tables and their
allowed ops without field details. Easiest path: a new optional
`tables_only=True` kwarg on `build_capability_context` that suppresses
field/join enumeration.

Effect: a bound aiPanel call drops from ~15K input to ~3-5K.
Unbound drops to ~2K.

**Effort**: small.

### Tier A validation

Build a page on a test tenant. Open a panel, generate, regenerate.
Check `token_usage` rows — cache_read should now dominate cache_write
and input on every call after the first.

---

## TIER B — cut dead embed/bus prose from the cached prefix

After TIER A, the static prefix is cached cheaply on every
endpoint. But it's still 6.3K tokens, ~30% of which is dead bus
machinery. Cutting it shrinks cache_write on cold calls and
cache_read on warm ones — and sharpens the AI's output.

### T B-1. Drop `window.Conjure.bus` from PAGE_CONTRACT

**File**: [src/conjure/router.py:248-267](../src/conjure/router.py#L248-L267)

**Change**: delete the entire block from
`2. window.Conjure.bus — inter-widget event bus` through the
closing `should ignore it.` line. The `select/filter/upsert` event
vocabulary with payload shapes goes with it.

**KEEP**:
- The `window.Conjure.embeds` paragraph at
  [L268-272](../src/conjure/router.py#L268-L272). Embed introspection
  is still active.
- The `window.Conjure.RichTextEditor` paragraph at
  [L274-276](../src/conjure/router.py#L274-L276).

**Tokens**: ~250 off cached prefix.
**Effort**: trivial.

### T B-2. Trim WIDGET_PROTOCOL to `placement` only

**File**: [src/conjure/router.py:2109-2174](../src/conjure/router.py#L2109-L2174)

**Change**: replace the whole `WIDGET_PROTOCOL = """..."""` block
with:

```python
WIDGET_PROTOCOL = """
--- Widget protocol (applies when building a widget, purpose=widget) ---

A widget is a self-contained, composable unit hosted on a parent page
via window.Conjure.embeds. Declare placement in widget_settings:

  widget_settings: { "placement": "header"|"footer"|"content"|"left"|"right"|null }

Pick null if the widget doesn't care where it sits. Widgets are independent
in v1 — no inter-widget event coordination. Function signature is
function App(props) { ... }. Use props.subRoute / props.setSubRoute for
within-widget routing; don't touch window.location or window.Conjure.router.
""".strip() + "\n"
```

**Tokens**: ~600 off cached prefix.
**Effort**: small (prose only).

### T B-3. Strip widget code patterns from BUILD_OUTPUT_RULES

**File**: [src/conjure/router.py:2419-2503](../src/conjure/router.py#L2419-L2503)

**Change**: delete the entire `Common patterns:` section — every
LIST / DETAIL / FILTER / MASTER-DETAIL example uses
`bus.publish/subscribe`. Replace with a 3-line stub:

```
Widget implementation:
- Write the widget's logic as if it were a standalone page. Fetch data,
  render UI, handle user actions. No bus, no inter-widget coordination.
- Use props.subRoute / props.setSubRoute for routing inside the widget.
- Set widget_settings.placement so the host page knows where to put you.
```

**Tokens**: ~700-900 off cached prefix.
**Effort**: small.

### T B-4. Strip `contract_summary` from the per-page embed listing

**Files**: [src/conjure/router.py:2189-2208](../src/conjure/router.py#L2189-L2208)
(helpers in `_content_embed_rules`),
[src/conjure/router.py:3754-3781](../src/conjure/router.py#L3754-L3781)
(embed listing built in `/generate`).

**Change**:
- Delete `_event_name` and `_contract_summary` helpers in
  `_content_embed_rules`.
- The `content_bullets` line at
  [L2211-2212](../src/conjure/router.py#L2211-L2212) becomes:
  `f"  • {c['func_name']}() — \"{c['title']}\""`.
- In `/generate`'s dynamic_suffix at
  [L3754-3781](../src/conjure/router.py#L3754-L3781), delete the
  entire `ctxs = ws.get("contexts")` extraction block. The per-embed
  line becomes:
  `f"  {func_name}() — \"{emb_page['title']}\"{placement_hint}{desc_hint}"`.

**Tokens**: ~30-50 per embed in the dynamic suffix.
**Effort**: small.

### T B-5. Update the HOSTING EMBEDDED WIDGETS intro

**File**: [src/conjure/router.py:2222-2278](../src/conjure/router.py#L2222-L2278)

**Change**: the intro at [L2222-2228](../src/conjure/router.py#L2222-L2228)
mentions "let the bus coordinate events between them" and "The shell
injects props.bus into each widget." Replace with:

```
"Each embed is a self-contained widget. Your job as the host page is",
"LAYOUT ONLY — render each widget into the DOM region matching its",
"placement. You do NOT pass props, wire events between widgets, or",
"touch window.Conjure.bus.",
```

Then in the DO NOT list at [L2261-2263](../src/conjure/router.py#L2261-L2263),
drop the bus-specific bullets, keep "DO NOT pass props to the embeds"
and "DO NOT add navigation between widgets unless a nav-placement
embed exists."

In the embed_lines preamble at
[L3737-3739](../src/conjure/router.py#L3737-L3739), drop the
"The shell injects props.bus into each widget" line.

**Tokens**: ~70-100.
**Effort**: trivial.

### Tier B validation

Build a couple of widgets and a host page that uses them. Confirm
the generated code no longer contains `bus.publish` or
`bus.subscribe` calls. Confirm the embed listing in the prompt
(via `/debug-prompt`) no longer shows `contract: emits[...] consumes[...]`.

---

## TIER C — cut other dead weight in the cached prefix

After TIER B, you've trimmed the embed/bus dead weight. The next
tier targets duplicated and parked-feature material.

### T C-1. Cut "REWRITING EXISTING CODE" sub-block

**File**: [src/conjure/router.py:214-247](../src/conjure/router.py#L214-L247)

**Change**: delete the whole subsection from "REWRITING EXISTING
CODE — IMPORTANT." through "...The single source of truth for
active view is props.subRoute, ALWAYS."

Rationale: the "THINGS YOU NEVER DO" list directly above at
[L203-212](../src/conjure/router.py#L203-L212) already names the
same anti-patterns in 9 bullets. The wireframe-is-truth rule in
WIREFRAME_PRIMER already says "rebuild from wireframe, ignore old
structural code." Duplication.

**Tokens**: ~400 off cached prefix.
**Effort**: small.

### T C-2. Move FORM SUBMISSION + INPUT FOCUS rules into PAGE_CONTRACT

**Files**: [src/data/capability.py:277-296](../src/data/capability.py#L277-L296)
→ [src/conjure/router.py:296](../src/conjure/router.py#L296) (before the closing of PAGE_CONTRACT)

**Change**: cut the two `sections.append(...)` blocks from
capability.py (`FORM SUBMISSION RULE` and `INPUT FOCUS RULE`).
Paste their text into PAGE_CONTRACT before the closing triple-quote.

Rationale: these rules don't change per page. They belong in the
cacheable static prefix. Today they're recomputed in
`build_capability_context` and resent uncached per call.

**Tokens**: ~250 moved from uncached to cached.
**Effort**: small.

### T C-3. Compress branding USAGE RULES

**File**: [src/data/capability.py:317-330](../src/data/capability.py#L317-L330)

**Change**: replace the 11-bullet rules list with:

```python
brand_lines.append("\nUSAGE RULES:")
brand_lines.append("- Use the var(--brand-*) tokens for color, radius, and fonts — never hardcode.")
brand_lines.append("- var(--brand-primary) for primaries; var(--brand-text-on-primary) on primary-colored surfaces.")
brand_lines.append("- Tailwind utilities are fine for layout/spacing; only colors need the brand vars.")
brand_lines.append("- For hover states: color-mix(in srgb, var(--brand-primary) 80%, white 20%).")
```

The brand-pack variable definitions above (L304-316) stay as-is —
they're the actual color values the AI needs.

**Tokens**: ~300 off the per-call capability_context.
**Effort**: small.

### T C-4. Delete the contradictory x-user-id rule

**File**: [src/data/capability.py:274-275](../src/data/capability.py#L274-L275)

**Change**: delete both `sections.append(...)` calls
("IMPORTANT: All data API requests MUST include the header:
x-user-id..." and "The server enforces permissions...").

Rationale: contradicts BUILD_OUTPUT_RULES at
[router.py:2517](../src/conjure/router.py#L2517) which correctly
says "never set x-user-id, never reference window.__CONJURE_USER_ID__
in headers — the server derives identity from the bearer token."
The capability.py version is a stale leftover from before the
JWT cookie flow.

**Tokens**: ~30. Real win is eliminating a contradiction the AI
has to resolve every call.
**Effort**: trivial.

### T C-5. Replace per-table endpoint lines with one paragraph

**File**: [src/data/capability.py:184-196](../src/data/capability.py#L184-L196)

**Change**: drop the per-table `endpoint_lines` block that emits 5
URLs per table. Add one paragraph once at the top of
capability_context (before the connection loop):

```python
sections.append(
    "\nEndpoint shape: /data/<connectionId>/<schema>/<table> for list, "
    "/data/<connectionId>/<schema>/<table>/<id> for single row. "
    "Verbs allowed per the `Allowed:` line on each table below. "
    "List endpoints accept ?limit=&offset=&order_by=&order_dir=&fields=."
)
```

**Tokens**: ~30-50 per table. For a 20-table tenant, ~600-1,000
tokens off every call.
**Effort**: small.

### T C-6. Move person-reference resolution to capability.py

**File**: [src/conjure/router.py:278-295](../src/conjure/router.py#L278-L295)
→ [src/data/capability.py:99+](../src/data/capability.py#L99) (inside the connection loop or just after)

**Change**: cut the "Resolving person references" block from
PAGE_CONTRACT. Move it into `build_capability_context`, emit it
ONLY when a connection named `team_directory` (case-insensitive) is
present in the catalog.

Rationale: tenants without Team Directory don't need this advice;
it's currently shipped on every prompt for them. Conditional emit
saves ~150 tokens per call when not present, and the advice lands
right next to the Team Directory connection's catalog entry when it
IS present — better contextual placement.

**Tokens**: ~150 off cached prefix; conditionally re-added to
per-call capability_context only when relevant.
**Effort**: small-medium.

### Tier C validation

Run `/debug-prompt` on a typical page. Confirm the system prompt
is now meaningfully shorter and no longer contains the
"REWRITING EXISTING CODE" enumeration or duplicated form rules.

---

## TIER D — wireframe primer and tail rules (lower priority)

### T D-1. Collapse the WIREFRAME_PRIMER field-override enumeration

**File**: [src/conjure/router.py:347-437](../src/conjure/router.py#L347-L437)

**Change**: replace the 90-line `image src ← comp.src`,
`text content ← comp.text`, etc. enumeration with one paragraph:

```
For every component in the wireframe, the wireframe is the source of
truth for ALL of its tracked field values — re-derive every rendered
property (src, text, source, field, mode, action, layout, gridLayout,
background, etc.) from comp.* on each build; never preserve a value
from prior code that the wireframe overrides.
```

**Caution**: before deleting each `comp.X` line, verify the field
name is documented in the COMPONENT KINDS section that follows
([router.py:562+](../src/conjure/router.py#L562)). A few one-liners
might be the only place a specific field name appears for the AI
(e.g. `comp.stateOnIcon`, `comp.sparklineGrain`). Leave those
references as a compact bullet list at the end of the primer if
they aren't already in COMPONENT KINDS.

**Tokens**: ~500-700 off cached prefix.
**Effort**: medium. Highest risk in the plan.

**Validation**: build pages exercising the trimmed fields. Watch
for cases where the AI now ignores a wireframe override.

### T D-2. Compress BUILD_OUTPUT_RULES tail rules

**File**: [src/conjure/router.py:2504-2542](../src/conjure/router.py#L2504-L2542)

**Change**: each bullet here is load-bearing — don't slash, just
tighten. Suggested merges:
- JSX/imports/exports/React-globals → one bullet:
  "No JSX, no imports/exports/require. React/ReactDOM are globals;
  use React.createElement only."
- LAYOUT DISCIPLINE 5 bullets → 3 bullets (combine the
  oversized-graphics + KPI-tile bullets into one
  "no hero banners, modest icons, tight KPI tile counts").

KEEP the hooks-at-top-level rule verbatim — it has prevented
real bugs.

**Tokens**: ~150-200.
**Effort**: medium (judgment calls per bullet).

### T D-3. (Optional) Write a chat-specific brief

**File**: [src/conjure/router.py:3558](../src/conjure/router.py#L3558)
(new constant near the others)

**Change**: define `CHAT_ADVISOR_BRIEF` (~400-500 tokens) containing
just what the advisor needs:
- Component palette (one line per kind)
- Bindings model (source/field, one-hop dotted joins on reads,
  direct-only on writes)
- Within-page section / drill-down model
- "Advise, don't build — direct users to /generate to actually create."

Then `/chat`'s static block becomes `CHAT_ADVISOR_BRIEF` instead of
`PAGE_CONTRACT + WIDGET_PROTOCOL + chat-rules`.

**Tokens**: ~3,200 off chat's cached prefix.
**Effort**: medium. Highest risk in chat path. Skip unless A1
alone hasn't given you enough headroom.

### T D-4. Trivia

- AI_PANEL_SYSTEM_PROMPT fetch example at
  [router.py:4024-4031](../src/conjure/router.py#L4024-L4031):
  drop, duplicates capability_context. ~50 tokens.
- BUILD_OUTPUT_RULES top JSON-only rules at
  [router.py:2392-2403](../src/conjure/router.py#L2392-L2403):
  collapse 3 ways of saying "return JSON only" into one. ~50 tokens.

---

## Tally

| Tier | What it does | Tokens cut (cached) | Tokens cut (per-call dynamic) | Caching change |
|---|---|---|---|---|
| 0 | Cap math + sanity check | 0 | 0 | 3-5× effective budget |
| A | Caching on chat + aiPanel | 0 | ~6-15K on aiPanel per call | turns 2+ on /chat and aiPanel become cache reads |
| B | Drop bus dead weight | ~1,700 | ~30-50/embed | smaller cache_write |
| C | Other dead weight | ~750 | ~1,000 (tenant-dependent) | + ~250 cached now |
| D | Wireframe primer + tail | ~700-900 | 0 | smaller cache_write |
| **Total** | | **~3,400** | **~1-15K** | + cap math |

Starting state:
- `GENERATE_STATIC_PREFIX` cached prefix: ~6,335 tokens
- Per-call dynamic on `/generate`: ~5-15K capability + wireframe + suffix
- Per-call dynamic on `/chat`: ~25K uncached today
- Per-call dynamic on aiPanel: ~10-15K uncached today

After all tiers:
- `GENERATE_STATIC_PREFIX`: ~3,000 tokens (~50% cut)
- `/chat` per-turn against cap (with T0-1): ~1.5-4K instead of ~25K
- `/ai-panel/generate` against cap (with T0-1 + A5): ~2-4K instead of
  ~15K
- `/generate` against cap (cold): ~20-25K instead of ~36K
- `/generate` against cap (warm, with T0-1): ~5-8K instead of ~36K

Roughly, the user's 500K-cap experience should match what a
2-3M-cap tenant gets today.

## Suggested sequencing

If splitting into multiple commits:

1. **PR 1 — TIER 0** alone. One change to token_usage.py SQL +
   the delta calc. Ship and verify the cap rises proportionally.
2. **PR 2 — TIER A** (chat + aiPanel caching). Validates that
   subsequent turns are mostly cache_read.
3. **PR 3 — TIER B** (embed/bus prose deletion). Largest single
   prose deletion; needs the most prompt-output review.
4. **PR 4 — TIER C** (other dead weight). Mostly mechanical.
5. **PR 5 — TIER D** if needed. Save for if cap is still uncomfy.

If shipping as one PR: same order in commits within the PR.

## Risks and rollback notes

- **Bus deletion can't accidentally break old widgets.** The runtime
  still tolerates widget_settings rows with `contexts` keys; we just
  stop teaching new widgets to declare them. If you discover a
  runtime feature actually depends on the bus, the prompt change is
  reversible — re-add the deleted block to PAGE_CONTRACT.
- **WIREFRAME_PRIMER collapse (T D-1) is the riskiest item.** Cut
  last, validate with several real builds before locking it in.
- **Chat brief replacement (T D-3) is the second-riskiest.** Optional —
  T A-1 alone (just adding cache_control to chat) delivers most of
  the chat-spend reduction.
- **Cap reweight (T0-1) is the highest-leverage single change.**
  Even if you do nothing else, ship T0-1.

## Open questions for Jim

1. T0-1: cache_read at 0.1× (matches Anthropic pricing) or 0× (treat
   cache as free)? 0.1× is the dollar-accurate choice; 0× is simpler.
2. T A-3 / T D-3: how aggressive on chat trim? Recommended path:
   ship T A-1 first; only revisit if `/chat` is still meaningful
   against the cap.
3. T C-6: confirm Team Directory connection naming convention so the
   conditional emit matches reality. Is it always literally named
   "Team Directory" / "team_directory"?
4. Any tenants currently using the bus in production widgets that
   would regress if the AI stops generating bus calls? (Per memory
   `park_event_bus`, the answer is no — but worth confirming.)
