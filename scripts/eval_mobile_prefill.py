"""Mobile pre-fill quality eval.

Standalone script that takes a real page's desktop wireframe, asks Claude
to propose a 4-col mobile arrangement (populating each component's
mobileGridLayout + hiddenOnMobile), and writes a side-by-side HTML
preview so a human can judge whether AI pre-fill is good enough to ship
as the canvas's "click mobile view → 80% already right" experience.

Run:
    poetry run python scripts/eval_mobile_prefill.py --page-id <uuid>
    open eval_output.html

DB connection uses the existing tenant config from tenants.json (DEFAULT_TENANT
defaults to 'dev'). Claude calls use AnthropicBedrock with the same model
the production build path uses.
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

# Make `src.` imports work when running this file directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import anthropic
from src.db import get_conjure_pool


MODEL = "us.anthropic.claude-sonnet-4-6"

# Per-kind background colors so the preview is visually scannable.
KIND_COLORS = {
    'text':            '#dbeafe',  # blue-100
    'blockText':       '#bfdbfe',  # blue-200
    'image':           '#fef3c7',  # amber-100
    'divider':         '#e5e7eb',  # gray-200
    'verticalLine':    '#e5e7eb',
    'tabs':            '#fde68a',  # amber-200
    'table':           '#bbf7d0',  # green-200
    'cardGrid':        '#86efac',  # green-300
    'kanban':          '#a7f3d0',  # emerald-200
    'detail':          '#c7d2fe',  # indigo-200
    'kpi':             '#fbcfe8',  # pink-200
    'chart':           '#f5d0fe',  # fuchsia-200
    'filterBar':       '#fed7aa',  # orange-200
    'richTextEditor':  '#ddd6fe',  # violet-200
    'aiPanel':         '#e9d5ff',  # purple-200
    'input':           '#bae6fd',  # sky-200
    'checkbox':        '#bae6fd',
    'iconButton':      '#fef08a',  # yellow-200
    'button':          '#fde047',  # yellow-300
}


# ── DB ──────────────────────────────────────────────────────────────────────

async def fetch_wireframe(page_id: str) -> dict:
    pool = await get_conjure_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT title, wireframe_doc FROM pages WHERE id = $1",
            page_id,
        )
    if not row:
        sys.exit(f"page {page_id} not found")
    if not row['wireframe_doc']:
        sys.exit(f"page {page_id} has no wireframe_doc (prose-only page?)")
    doc = row['wireframe_doc']
    if isinstance(doc, str):
        doc = json.loads(doc)
    return {'title': row['title'] or '(untitled)', 'doc': doc}


# ── Component walking ──────────────────────────────────────────────────────

def flatten_components(doc: dict) -> list[dict]:
    """Return every component in the doc with a stable path label so the
    preview can identify it. We only show top-level section components in
    the HTML preview; nested Tab/Detail/Modal children are passed to the AI
    so it can hide/reposition them, but they don't show in the side-by-side."""
    out = []
    for section in doc.get('layout', []):
        for comp in section.get('components', []):
            out.append(comp)
    return out


# ── Prompt + Claude call ───────────────────────────────────────────────────

SYSTEM = """\
You are designing the mobile-viewport layout for a Conjure page. The
desktop layout is fixed (24-column × 24-row grid). Your job is to decide,
for each component on the page, where it sits on a 4-column phone-width
grid (and whether to hide it on mobile entirely).

You will be given the page's WireframeDoc as JSON. Return your decisions
via the `emit_mobile_layout` tool. ONE decision object per top-level
component in every section. For modal contents, tab contents, table row
templates, and detail layouts, also include decisions for their children
when they have a `gridLayout`.

MOBILE GRID
- 4 columns wide. Rows auto-size, but think of it as roughly 20-40 rows of
  vertical scroll for a typical phone page.
- `mobileGridLayout.col` is 1..4. `mobileGridLayout.colSpan` is 1..4.
  `col + colSpan - 1 ≤ 4`.
- `mobileGridLayout.row` is 1..N (no hard cap; place components in reading
  order with their row values increasing top-to-bottom).
- Most data widgets (table, chart, detail, cardGrid, kpi, filterBar) should
  be FULL WIDTH on mobile (`col: 1, colSpan: 4`) — phones don't have room
  for side-by-side. KPIs may pair up (colSpan: 2 each) when there are 2-4
  of them and they are simple number tiles.

DECISIONS
- `hiddenOnMobile: true` for decorative elements that would be noise on a
  phone: footers, vertical lines, dividers used purely as visual separators
  between desktop side-by-side widgets, secondary nav strips. Don't hide
  anything that carries data or a primary action.
- `hiddenOnMobile: false` (default) for everything else. The component
  still appears in mobile reading order at its mobileGridLayout position.
- READING ORDER on mobile: top of page first, then most-important data
  widget (table/chart that's the page's reason to exist), then secondary
  widgets, then footer/decorative. Header strips with title+actions:
  stack the title above the actions; place title at row 1, actions below.
  Side-by-side desktop widgets (e.g. chart + cards) become vertical: pick
  the more important one to appear first.

OUTPUT
- Call `emit_mobile_layout` with `decisions: [{id, mobileGridLayout, hiddenOnMobile}, ...]`.
- Cover every component you can see in the wireframe.
- Do NOT modify anything else about the wireframe. You are not redesigning
  the page; you are choosing where existing components sit on a narrower grid.
"""

MOBILE_TOOL = {
    "name": "emit_mobile_layout",
    "description": "Emit per-component mobile placement decisions.",
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["decisions"],
        "properties": {
            "decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["id", "hiddenOnMobile"],
                    "properties": {
                        "id": {"type": "string"},
                        "hiddenOnMobile": {"type": "boolean"},
                        "mobileGridLayout": {
                            "type": ["object", "null"],
                            "additionalProperties": False,
                            "required": ["col", "row", "colSpan", "rowSpan"],
                            "properties": {
                                "col": {"type": "integer", "minimum": 1, "maximum": 4},
                                "row": {"type": "integer", "minimum": 1},
                                "colSpan": {"type": "integer", "minimum": 1, "maximum": 4},
                                "rowSpan": {"type": "integer", "minimum": 1},
                            },
                        },
                    },
                },
            },
        },
    },
}


async def call_claude(doc: dict) -> list[dict]:
    client = anthropic.AsyncAnthropicBedrock(
        aws_region="us-west-2",
        aws_profile=os.getenv("AWS_PROFILE") or None,
    )
    msg = await client.messages.create(
        model=MODEL,
        max_tokens=8000,
        system=SYSTEM,
        tools=[MOBILE_TOOL],
        tool_choice={"type": "tool", "name": "emit_mobile_layout"},
        messages=[{
            "role": "user",
            "content": (
                "Here is the page's WireframeDoc. Emit mobile placement "
                "decisions for every component you can see.\n\n"
                + json.dumps(doc, indent=2)
            ),
        }],
    )
    for block in (msg.content or []):
        if getattr(block, "type", None) == "tool_use":
            return block.input.get("decisions", [])
    sys.exit("Claude did not call emit_mobile_layout. Re-run.")


# ── HTML render ────────────────────────────────────────────────────────────

def label_for(comp: dict) -> str:
    title = comp.get('title') or comp.get('text') or comp.get('label')
    if title:
        title = (title[:32] + '…') if len(title) > 33 else title
        return f"{comp.get('kind', '?')}: {title}"
    return f"{comp.get('kind', '?')}: {comp.get('id', '?')}"


def render_box(comp: dict, gl: dict, faded: bool = False) -> str:
    color = KIND_COLORS.get(comp.get('kind'), '#e5e7eb')
    label = label_for(comp)
    style = (
        f"grid-column: {gl['col']} / span {gl['colSpan']};"
        f"grid-row: {gl['row']} / span {gl['rowSpan']};"
        f"background: {color};"
        f"border: 1px solid #6b7280;"
        f"border-radius: 4px;"
        f"padding: 4px 6px;"
        f"font: 11px/1.2 system-ui, sans-serif;"
        f"overflow: hidden;"
        f"opacity: {'0.25' if faded else '1'};"
    )
    return f'<div style="{style}">{label}</div>'


def render_html(page_title: str, doc: dict, decisions: list[dict]) -> str:
    dmap = {d['id']: d for d in decisions}
    components = flatten_components(doc)

    # Desktop panel — 24 cols, 24 rows, fixed dimensions.
    desktop_boxes = []
    for comp in components:
        gl = comp.get('gridLayout') or {}
        if not gl:
            continue
        desktop_boxes.append(render_box(comp, gl))
    desktop_grid = (
        '<div style="display:grid;'
        'grid-template-columns:repeat(24,1fr);'
        'grid-template-rows:repeat(24,30px);'
        'gap:4px;'
        'width:1100px;'
        'background:#f9fafb;'
        'padding:8px;'
        'border:1px solid #d1d5db;">'
        + ''.join(desktop_boxes)
        + '</div>'
    )

    # Mobile panel — 4 cols, auto rows, phone-width.
    mobile_boxes = []
    hidden_boxes = []  # decorative-hidden, shown faded below the phone
    max_row = 1
    for comp in components:
        d = dmap.get(comp.get('id'))
        if not d:
            hidden_boxes.append(f'<div style="font:11px/1.4 monospace;color:#dc2626;">no decision: {comp.get("id")}</div>')
            continue
        if d.get('hiddenOnMobile'):
            hidden_boxes.append(render_box(comp, comp.get('gridLayout') or {'col': 1, 'row': 1, 'colSpan': 1, 'rowSpan': 1}, faded=True))
            continue
        gl = d.get('mobileGridLayout')
        if not gl:
            hidden_boxes.append(f'<div style="font:11px/1.4 monospace;color:#dc2626;">no mobile layout: {comp.get("id")}</div>')
            continue
        max_row = max(max_row, gl['row'] + gl['rowSpan'] - 1)
        mobile_boxes.append(render_box(comp, gl))

    mobile_grid = (
        '<div style="display:grid;'
        'grid-template-columns:repeat(4,1fr);'
        f'grid-template-rows:repeat({max_row},36px);'
        'gap:4px;'
        'width:375px;'
        'background:#f9fafb;'
        'padding:8px;'
        'border:1px solid #d1d5db;">'
        + ''.join(mobile_boxes)
        + '</div>'
    )

    hidden_block = ''
    if hidden_boxes:
        hidden_block = (
            '<div style="margin-top:16px;font:12px/1.5 system-ui;color:#6b7280;">'
            'Hidden on mobile / missing decisions:'
            '</div>'
            '<div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:6px;">'
            + ''.join(f'<div style="min-width:140px;height:36px;">{b}</div>' for b in hidden_boxes)
            + '</div>'
        )

    summary_rows = []
    for d in decisions:
        gl = d.get('mobileGridLayout')
        gl_str = f"col {gl['col']} / span {gl['colSpan']}, row {gl['row']} / span {gl['rowSpan']}" if gl else "—"
        summary_rows.append(
            f'<tr><td style="padding:4px 8px;font:11px monospace;">{d["id"]}</td>'
            f'<td style="padding:4px 8px;font:11px system-ui;">{"hidden" if d.get("hiddenOnMobile") else gl_str}</td></tr>'
        )

    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>Mobile pre-fill eval — {page_title}</title></head>
<body style="margin:0;padding:24px;font:14px system-ui,sans-serif;background:#fff;">
  <h1 style="margin:0 0 4px;font:600 20px system-ui;">Mobile pre-fill eval</h1>
  <div style="color:#6b7280;margin-bottom:24px;">Page: <code>{page_title}</code> · Model: <code>{MODEL}</code></div>

  <div style="display:flex;gap:32px;align-items:flex-start;flex-wrap:wrap;">
    <div>
      <div style="font:600 13px system-ui;margin-bottom:8px;color:#374151;">Desktop (24 × 24)</div>
      {desktop_grid}
    </div>
    <div>
      <div style="font:600 13px system-ui;margin-bottom:8px;color:#374151;">Mobile (4 cols, AI proposal)</div>
      {mobile_grid}
    </div>
  </div>

  {hidden_block}

  <h2 style="margin:32px 0 8px;font:600 16px system-ui;">All decisions</h2>
  <table style="border-collapse:collapse;border:1px solid #e5e7eb;">
    <thead><tr style="background:#f3f4f6;">
      <th style="text-align:left;padding:6px 8px;font:600 11px system-ui;">id</th>
      <th style="text-align:left;padding:6px 8px;font:600 11px system-ui;">mobile placement</th>
    </tr></thead>
    <tbody>{''.join(summary_rows)}</tbody>
  </table>
</body></html>"""


# ── Main ───────────────────────────────────────────────────────────────────

async def main():
    p = argparse.ArgumentParser()
    p.add_argument('--page-id', required=True)
    p.add_argument('--out', default='eval_output.html')
    args = p.parse_args()

    print(f"Fetching wireframe for page {args.page_id}…")
    page = await fetch_wireframe(args.page_id)
    print(f"  page title: {page['title']}")
    print(f"  components: {len(flatten_components(page['doc']))}")

    print(f"Asking Claude for mobile decisions…")
    decisions = await call_claude(page['doc'])
    print(f"  decisions returned: {len(decisions)}")

    print(f"Rendering side-by-side preview…")
    html = render_html(page['title'], page['doc'], decisions)
    Path(args.out).write_text(html)
    print(f"  wrote {args.out}")
    print(f"\nopen {args.out}")


if __name__ == '__main__':
    asyncio.run(main())
