"""Deterministic wireframe-version changelog.

Compares two WireframeDoc dicts (previous version → new version) and produces
a human-readable (label, notes) pair for the page_versions row. Pure Python,
no AI — deterministic builds stay instant and free, and the changelog states
what actually changed rather than what a model claims it did
(project_deterministic_renderer / Jim's call on item 6, 2026-07-06).

Matching is by component id across the whole document (a component dragged
between sections/containers counts as moved-container, not remove+add).
`old=None` (first design version) yields an inventory instead of a diff.

Callers: queries.update_page_code / queries.save_design fill label/notes
from here ONLY when the caller didn't supply them — explicit user labels and
AI-path notes always win.
"""

from typing import Optional


# ── Component flattening ────────────────────────────────────────────────────


def _walk_components(comps: list, container: str, out: dict) -> None:
    for c in comps or []:
        if not isinstance(c, dict) or not c.get('id'):
            continue
        out[c['id']] = {'comp': c, 'container': container}
        kind = c.get('kind')
        if kind == 'tabs' or kind == 'bottomTabs':
            for i, t in enumerate(c.get('tabs') or []):
                t_label = (t or {}).get('label') or f'tab {i + 1}'
                _walk_components((t or {}).get('components') or [],
                                 f"{container} › {t_label}", out)
        elif kind == 'detail':
            _walk_components(((c.get('layout') or {}).get('components')) or [],
                             container, out)
        elif kind == 'table':
            _walk_components(((c.get('headerStrip') or {}).get('components')) or [],
                             container, out)
            _walk_components(((c.get('rowTemplate') or {}).get('components')) or [],
                             container, out)


def _trees(wf: dict):
    """(key_prefix, tree_name, sections) for the desktop tree plus each
    authored breakpoint tree. The prefix disambiguates flat keys so the same
    component id in two trees diffs independently (trees are independent —
    a derived mobile tree keeps desktop ids on purpose)."""
    yield '', 'desktop', (wf or {}).get('layout') or []
    bps = (wf or {}).get('breakpoints') or {}
    if isinstance(bps, dict):
        for vp in ('mobile', 'tablet'):
            tree = bps.get(vp)
            if isinstance(tree, dict):
                yield f'{vp}:', vp, tree.get('layout') or []


def _flatten(wf: dict) -> dict:
    """prefixed-id -> {'comp': dict, 'container': str, 'tree': str} for every
    component in every tree, plus the global modals (tree='desktop')."""
    out: dict = {}
    for prefix, tree_name, sections in _trees(wf):
        sub: dict = {}
        for s in sections:
            if not isinstance(s, dict):
                continue
            label = s.get('title') or s.get('name') or 'section'
            if tree_name != 'desktop':
                label = f'{tree_name} · {label}'
            _walk_components(s.get('components') or [], label, sub)
        for cid, entry in sub.items():
            entry['tree'] = tree_name
            out[prefix + cid] = entry
    for m in (wf or {}).get('modals') or []:
        if not isinstance(m, dict):
            continue
        label = f"modal {(m.get('title') or '').strip() or m.get('id', '')}".strip()
        sub = {}
        _walk_components(m.get('components') or [], label, sub)
        for cid, entry in sub.items():
            entry['tree'] = 'desktop'
            out[cid] = entry
    return out


_KIND_NAMES = {
    'kpi': 'KPI', 'aiPanel': 'AI Panel', 'filterBar': 'Filter Bar',
    'cardGrid': 'Card Grid', 'blockText': 'Block Text',
    'iconButton': 'Icon Button', 'richTextEditor': 'Rich Text',
    'verticalLine': 'Divider', 'bottomTabs': 'Tabs',
}


def _bare_table(src: dict) -> str:
    src = src or {}
    if src.get('kind') == 'mcp_tool':
        return src.get('tool') or 'mcp tool'
    if src.get('kind') == 'mcp_resource':
        return 'mcp resource'
    t = src.get('table') or ''
    return t.split('.')[-1] if t else ''


def _comp_label(c: dict) -> str:
    """'Kanban (orders)' / 'Text “Quarterly Rev…”' / 'Button (Save)'."""
    kind = c.get('kind') or 'component'
    name = _KIND_NAMES.get(kind, kind[:1].upper() + kind[1:])
    hint = _bare_table(c.get('source'))
    if not hint:
        for k in ('title', 'label', 'field'):
            if c.get(k):
                hint = str(c[k])
                break
        else:
            if isinstance(c.get('text'), str) and c['text'].strip():
                t = c['text'].strip()
                hint = f'“{t[:24]}…”' if len(t) > 25 else f'“{t}”'
    return f'{name} ({hint})' if hint else name


def _layout_key(c: dict, prop: str):
    gl = c.get(prop) or {}
    return (gl.get('col'), gl.get('row'), gl.get('colSpan'), gl.get('rowSpan'))


# Per-component scalar props whose change we count as an "edit" without
# naming each one (keeps notes readable). Everything not otherwise
# classified below lands here via a full-dict comparison. '_hasCode' is the
# server-side aiPanel strip marker — never a real edit. The deprecated
# override fields (tablet/mobileGridLayout, hiddenOn*) stay listed so the
# canvas's one-time strip-on-save doesn't read as phantom edits.
_CLASSIFIED = {'id', 'kind', 'source', 'gridLayout', 'tabletGridLayout',
               'mobileGridLayout', 'hiddenOnTablet', 'hiddenOnMobile',
               'prompt', 'code', '_hasCode'}


# ── Diff ────────────────────────────────────────────────────────────────────


def diff_wireframes(old: Optional[dict], new: dict) -> dict:
    """Structured change set between two wireframe docs. Categories hold
    display-ready strings; counters hold ints. See summarize() for rendering.
    """
    d = {
        'initial': old is None,
        'added': [], 'removed': [], 'rebound': [], 'container_moved': [],
        'prompts': [], 'sections': [], 'modals': [], 'actions': [],
        'page': [],
        # Per-tree reposition counts: gridLayout changes within that tree.
        'moved_desktop': 0, 'moved_tablet': 0, 'moved_mobile': 0,
        'edited': 0,
    }
    new = new or {}

    if old is None:
        # First design version — inventory, not a diff.
        flat = _flatten(new)
        d['inventory'] = [_comp_label(e['comp']) for e in flat.values()]
        d['section_count'] = len(new.get('layout') or [])
        d['modal_count'] = len(new.get('modals') or [])
        return d

    old_flat = _flatten(old)
    new_flat = _flatten(new)

    def _tree_label(entry: dict) -> str:
        label = _comp_label(entry['comp'])
        tree = entry.get('tree') or 'desktop'
        return f'{label} ({tree})' if tree != 'desktop' else label

    # A tree authored/removed wholesale reports as ONE fragment (below), not
    # a flood of per-component adds/removes.
    old_tree_names = {name for _, name, _ in _trees(old)}
    new_tree_names = {name for _, name, _ in _trees(new)}
    fresh_trees = new_tree_names - old_tree_names
    gone_trees = old_tree_names - new_tree_names

    for cid, entry in new_flat.items():
        if cid not in old_flat and entry.get('tree') not in fresh_trees:
            d['added'].append(_tree_label(entry))
    for cid, entry in old_flat.items():
        if cid not in new_flat and entry.get('tree') not in gone_trees:
            d['removed'].append(_tree_label(entry))

    for cid, ne in new_flat.items():
        oe = old_flat.get(cid)
        if not oe:
            continue
        oc, nc = oe['comp'], ne['comp']
        label = _comp_label(nc)

        if (oc.get('source') or None) != (nc.get('source') or None):
            # Label from the OLD component so the arrow reads as a change:
            # 'Table (orders) → suppliers', not 'Table (suppliers) → suppliers'.
            tgt = _bare_table(nc.get('source')) or 'unbound'
            d['rebound'].append(f'{_tree_label(oe)} → {tgt}')
        if oe['container'] != ne['container']:
            d['container_moved'].append(f'{label} → {ne["container"]}')

        if _layout_key(oc, 'gridLayout') != _layout_key(nc, 'gridLayout'):
            d[f'moved_{ne.get("tree") or "desktop"}'] += 1

        # aiPanel prompt changes carry the new prompt into the notes — this
        # is the "versions lose any prompts" capture fix, not generation.
        if nc.get('kind') == 'aiPanel' and (oc.get('prompt') or '') != (nc.get('prompt') or ''):
            p = (nc.get('prompt') or '').strip()
            p_short = f'{p[:80]}…' if len(p) > 80 else p
            d['prompts'].append(f'{label} prompt: “{p_short}”')

        # Anything else = one generic edit per component (props, styling,
        # row templates, tab labels, actions wiring…).
        o_rest = {k: v for k, v in oc.items() if k not in _CLASSIFIED}
        n_rest = {k: v for k, v in nc.items() if k not in _CLASSIFIED}
        if o_rest != n_rest:
            d['edited'] += 1

    # Breakpoint trees appearing/disappearing wholesale — one fragment (the
    # per-component adds/removes for these trees were suppressed above).
    for vp in ('mobile', 'tablet'):
        if vp in fresh_trees:
            d['sections'].insert(0, f'authored {vp} layout')
        elif vp in gone_trees:
            d['sections'].insert(0, f'removed {vp} layout')

    # Sections — matched by id, per tree.
    old_tree_secs = {name: secs for _, name, secs in _trees(old)}
    for _, tree_name, sections_new in _trees(new):
        prefix = '' if tree_name == 'desktop' else f'{tree_name} '
        old_secs = {s['id']: s for s in old_tree_secs.get(tree_name) or []
                    if isinstance(s, dict) and s.get('id')}
        new_secs = {s['id']: s for s in sections_new
                    if isinstance(s, dict) and s.get('id')}
        if tree_name != 'desktop' and tree_name not in old_tree_names:
            continue  # whole tree is new — covered by the fragment above
        for sid, s in new_secs.items():
            nm = s.get('title') or s.get('name') or 'section'
            if sid not in old_secs:
                d['sections'].append(f'added {prefix}section “{nm}”')
                continue
            os_ = old_secs[sid]
            for prop, word in (('name', 'renamed'), ('key_field', 'key field'),
                               ('default', 'default'), ('scrollable', 'scrollable')):
                if (os_.get(prop) or None) != (s.get(prop) or None):
                    d['sections'].append(f'{prefix}section “{nm}” {word} changed')
        for sid, s in old_secs.items():
            if sid not in new_secs:
                nm = s.get('title') or s.get('name') or 'section'
                d['sections'].append(f'removed {prefix}section “{nm}”')

    # Modals — presence + title only (their components diff above).
    old_mods = {m['id']: m for m in old.get('modals') or [] if isinstance(m, dict) and m.get('id')}
    new_mods = {m['id']: m for m in new.get('modals') or [] if isinstance(m, dict) and m.get('id')}
    for mid, m in new_mods.items():
        if mid not in old_mods:
            d['modals'].append(f'added modal “{m.get("title") or mid}”')
    for mid, m in old_mods.items():
        if mid not in new_mods:
            d['modals'].append(f'removed modal “{m.get("title") or mid}”')

    # Custom actions — prose changes carry the new prose (prompt capture).
    old_acts = {a['id']: a for a in old.get('actions') or [] if isinstance(a, dict) and a.get('id')}
    new_acts = {a['id']: a for a in new.get('actions') or [] if isinstance(a, dict) and a.get('id')}
    for aid, a in new_acts.items():
        nm = a.get('name') or aid
        if aid not in old_acts:
            d['actions'].append(f'added action “{nm}”')
            continue
        oa = old_acts[aid]
        if (oa.get('prose') or '') != (a.get('prose') or ''):
            p = (a.get('prose') or '').strip()
            p_short = f'{p[:80]}…' if len(p) > 80 else p
            d['prompts'].append(f'action “{nm}” prose: “{p_short}”')
        elif (oa.get('body') or '') != (a.get('body') or ''):
            d['actions'].append(f'action “{nm}” regenerated')
        elif (oa.get('name') or '') != (a.get('name') or ''):
            d['actions'].append(f'action renamed to “{nm}”')
    for aid, a in old_acts.items():
        if aid not in new_acts:
            d['actions'].append(f'removed action “{a.get("name") or aid}”')

    # Page-level knobs.
    if (old.get('stylePreset') or None) != (new.get('stylePreset') or None):
        d['page'].append(f'style preset → {new.get("stylePreset") or "default"}')
    if (old.get('brand') or None) != (new.get('brand') or None):
        d['page'].append('brand changed')
    if (old.get('pageTriggers') or {}) != (new.get('pageTriggers') or {}):
        d['page'].append('page triggers changed')

    return d


# ── Rendering ───────────────────────────────────────────────────────────────


def _fragments(d: dict) -> list[str]:
    """Ordered display fragments, most meaningful first."""
    frags: list[str] = []
    frags += [f'Added {x}' for x in d['added']]
    frags += [f'Removed {x}' for x in d['removed']]
    frags += [f'Rebound {x}' for x in d['rebound']]
    frags += list(d['prompts'])
    frags += [f'Moved {x}' for x in d['container_moved']]
    frags += d['sections'] + d['modals'] + d['actions'] + d['page']
    moved_bits = []
    if d['moved_desktop']:
        moved_bits.append(f'{d["moved_desktop"]} desktop')
    if d['moved_tablet']:
        moved_bits.append(f'{d["moved_tablet"]} tablet')
    if d['moved_mobile']:
        moved_bits.append(f'{d["moved_mobile"]} mobile')
    if moved_bits:
        frags.append('Layout: ' + ', '.join(moved_bits) + ' repositioned')
    if d['edited']:
        frags.append(f'{d["edited"]} component{"s" if d["edited"] != 1 else ""} edited')
    return frags


def summarize(d: dict, origin: str = 'Design canvas') -> tuple[str, str]:
    """(label, notes) for a page_versions row.

    `origin` prefixes the notes so a version honestly states how it was
    produced ('Design canvas build', 'Canvas save', …).
    """
    if d.get('initial'):
        inv = d.get('inventory') or []
        n_sec = d.get('section_count') or 0
        label = 'Initial design'
        if inv:
            label += f' — {inv[0]}'
            if len(inv) > 1:
                label += f' +{len(inv) - 1} more'
        lines = [f'{origin} — initial design.',
                 f'{n_sec} section{"s" if n_sec != 1 else ""}, '
                 f'{len(inv)} component{"s" if len(inv) != 1 else ""}.']
        lines += [f'  • {x}' for x in inv[:30]]
        if len(inv) > 30:
            lines.append(f'  • …and {len(inv) - 30} more')
        return label, '\n'.join(lines)

    frags = _fragments(d)
    if not frags:
        return 'No design changes', f'{origin} — rebuilt with no wireframe changes.'

    label = frags[0]
    used = 1
    for f in frags[1:]:
        if len(label) + len(f) + 3 > 90:
            break
        label += f' · {f}'
        used += 1
    if used < len(frags):
        label += f' · +{len(frags) - used} more'

    notes = '\n'.join([f'{origin}:'] + [f'  • {f}' for f in frags])
    return label, notes


def _normalize(wf: Optional[dict]) -> Optional[dict]:
    """Round-trip through the Pydantic model so both sides of the diff carry
    the same default keys. Version snapshots are often model-normalized while
    the live pages.wireframe_doc is the raw client shape — comparing them
    directly reads omitted-vs-default keys as phantom edits. Docs that don't
    validate (e.g. server-stripped aiPanel variants) pass through raw."""
    if not wf:
        return wf
    try:
        from .wireframe import WireframeDoc
        return WireframeDoc.model_validate(wf).model_dump()
    except Exception:
        return wf


def version_meta(old: Optional[dict], new: Optional[dict],
                 origin: str = 'Design canvas') -> tuple[Optional[str], Optional[str]]:
    """Convenience wrapper: (label, notes) or (None, None) when there's no
    new wireframe to describe (text/code-mode builds)."""
    if not new:
        return None, None
    try:
        return summarize(diff_wireframes(_normalize(old), _normalize(new)), origin=origin)
    except Exception:
        # A changelog must never block a save. Fall back to a bare origin
        # marker rather than raising out of the version-insert transaction.
        return origin, None
