"""Tripwire: AST-walk emitted page code and confirm every component traces
to a wireframe id.

The deterministic renderer is correct by construction. This validator is
defense-in-depth — it ALSO runs on AI-emitted fallback code. Two purposes:

1. On deterministic emissions, it's a smoke alarm: if a future renderer
   change introduces a stray `<input>` not tied to a wireframe component,
   the validator catches it before the page ships.

2. On AI-emitted fallback code (prose-only pages, uncovered kinds), it
   enforces the contract: any `<input>`, `<select>`, `<table>`, `<button>`,
   etc. that doesn't trace to a wireframe component id is REJECTED. The
   router auto-retries; persistent failures surface to the canvas.

How it works:
  - Parse the JS with esprima (pure-Python ES2019 parser).
  - Walk every CallExpression for React.createElement(<tag>, props, ...).
  - For each created element, examine `props['data-cj-id']` (set by the
    deterministic renderer's _wrap_cell) and `props.id` (set as
    'cj-cmp-<id>' or 'cj-sec-<id>').
  - For interactive HTML primitives (input, select, textarea, button,
    table, h1-h6, etc.), require an ancestor createElement chain that
    carries a known wireframe id. The ancestry check ensures e.g. a
    <button> emitted inside a wireframe-declared Detail or Table cell is
    OK (it's part of the cell's rendering), but a free-floating
    <button> at section level is NOT.

Limitations:
  - Esprima's traversal walks the AST node tree; for accurate ancestry we
    track createElement nesting explicitly during a recursive descent.
  - We don't try to interpret runtime conditionals — if the AI emits
    `condition ? React.createElement('input') : React.createElement('div')`,
    both branches are checked and both must be traceable. This is
    intentional; conditional hallucinations still hallucinate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import esprima


# HTML primitives that REQUIRE a wireframe-declared ancestor. If the
# emitted code creates one of these without an ancestor carrying a
# wireframe id (or section id), it's a hallucination.
_INTERACTIVE_PRIMITIVES: set[str] = {
    'input', 'select', 'textarea', 'button', 'form',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'a', 'label', 'img',
}

# Tags that are structural / wrappers. Allowed freely — they hold layout.
_STRUCTURAL_TAGS: set[str] = {
    'div', 'span', 'p', 'ul', 'ol', 'li',
    'nav', 'header', 'footer', 'main', 'section', 'article',
    'style', 'script',  # style block is the responsive CSS
}

# Known runtime APIs whose React calls don't need to trace to a wireframe
# id — they're library primitives. Mostly Conjure.* and Recharts.* used
# inside aiPanel preambles.
_RUNTIME_COMPONENT_PREFIXES: tuple[str, ...] = (
    'window.Conjure.',
    'Conjure.',
    '_AiPanelBoundary',
    'AiPanel_',  # spliced panel function calls
)


@dataclass
class Violation:
    """One concrete deviation from the wireframe."""
    kind: str               # 'stray_element', 'unknown_id', 'parse_error'
    tag: Optional[str]      # the HTML tag name, when relevant
    detail: str             # human-readable explanation
    location: Optional[dict] = None  # esprima loc dict if known

    def __str__(self) -> str:
        loc = ''
        if self.location:
            start = self.location.get('start') or {}
            loc = f" at line {start.get('line', '?')}"
        return f"{self.kind}: {self.detail}{loc}"


@dataclass
class ValidationResult:
    violations: list[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations

    def summary(self) -> str:
        if self.ok:
            return "ok"
        return "; ".join(str(v) for v in self.violations)


def collect_wireframe_ids(wf: dict) -> set[str]:
    """Walk the WireframeDoc and return every component id + section id +
    modal id. Used as the allowlist for emitted createElement calls."""
    ids: set[str] = set()
    if not isinstance(wf, dict):
        return ids

    def walk(comps: list) -> None:
        for c in comps or []:
            if not isinstance(c, dict):
                continue
            cid = c.get('id')
            if cid:
                ids.add(cid)
            kind = c.get('kind')
            if kind == 'tabs':
                for t in c.get('tabs') or []:
                    # The tab itself has an id — used as the data-cj-id on
                    # the tab button. Include it in the manifest.
                    tid = (t or {}).get('id')
                    if tid:
                        ids.add(tid)
                    walk((t or {}).get('components') or [])
            elif kind == 'detail':
                walk(((c.get('layout') or {}) or {}).get('components') or [])
            elif kind == 'table':
                walk(((c.get('headerStrip') or {}) or {}).get('components') or [])
                walk(((c.get('rowTemplate') or {}) or {}).get('components') or [])

    for s in wf.get('layout') or []:
        sid = (s or {}).get('id')
        if sid:
            ids.add(sid)
        walk((s or {}).get('components') or [])
    for m in wf.get('modals') or []:
        mid = (m or {}).get('id')
        if mid:
            ids.add(mid)
        walk((m or {}).get('components') or [])
    return ids


def validate_emitted_code(code: str, wf: dict) -> ValidationResult:
    """Parse the JS and confirm every React.createElement traces to a
    wireframe id or to a known runtime API. Returns a ValidationResult."""
    result = ValidationResult()
    known_ids = collect_wireframe_ids(wf)

    try:
        tree = esprima.parseScript(code, options={'loc': True, 'tolerant': True})
    except Exception as exc:
        result.violations.append(Violation(
            kind='parse_error',
            tag=None,
            detail=f"esprima failed to parse the emitted code: {exc}",
        ))
        return result

    walker = _Walker(known_ids, result)
    walker.visit(tree)
    return result


# ── Internal AST walker ─────────────────────────────────────────────────────


class _Walker:
    """Walks the JS AST tracking the stack of enclosing React.createElement
    calls so we can answer 'does this element have a wireframe-declared
    ancestor?'"""

    def __init__(self, known_ids: set[str], result: ValidationResult):
        self.known_ids = known_ids
        self.result = result
        # Stack of (tag, has_declared_ancestor) tuples — push on
        # createElement entry, pop on exit.
        self.stack: list[tuple[str, bool]] = []

    def visit(self, node: Any) -> None:
        if node is None or isinstance(node, (str, int, float, bool)):
            return
        if isinstance(node, list):
            for item in node:
                self.visit(item)
            return

        # esprima nodes are objects with attributes; convert to dict-like
        # via getattr.
        ntype = getattr(node, 'type', None)
        if ntype is None:
            return

        if ntype == 'CallExpression' and self._is_create_element(node):
            self._visit_create_element(node)
            return

        # Default: recurse into all child nodes.
        for attr in dir(node):
            if attr.startswith('_'):
                continue
            try:
                child = getattr(node, attr)
            except Exception:
                continue
            if callable(child):
                continue
            self.visit(child)

    def _is_create_element(self, call_node: Any) -> bool:
        callee = getattr(call_node, 'callee', None)
        if callee is None:
            return False
        if getattr(callee, 'type', None) != 'MemberExpression':
            return False
        obj = getattr(callee, 'object', None)
        prop = getattr(callee, 'property', None)
        if obj is None or prop is None:
            return False
        return (
            getattr(obj, 'type', None) == 'Identifier'
            and getattr(obj, 'name', None) == 'React'
            and getattr(prop, 'type', None) == 'Identifier'
            and getattr(prop, 'name', None) == 'createElement'
        )

    def _visit_create_element(self, call_node: Any) -> None:
        args = getattr(call_node, 'arguments', None) or []
        if not args:
            return
        tag_arg = args[0]
        tag_name = self._extract_tag(tag_arg)

        # The element's own declared id (data-cj-id) or section/modal id.
        props_arg = args[1] if len(args) > 1 else None
        own_id = self._extract_declared_id(props_arg)

        has_declared_ancestor = any(ancestor_decl for _, ancestor_decl in self.stack)
        self_declared = own_id is not None and own_id in self.known_ids

        # Check: if this is an interactive primitive (input, button, etc.),
        # it must be inside a declared ancestor OR be a runtime component
        # call (like AiPanel_*).
        if tag_name in _INTERACTIVE_PRIMITIVES:
            if not (self_declared or has_declared_ancestor):
                self.result.violations.append(Violation(
                    kind='stray_element',
                    tag=tag_name,
                    detail=(
                        f"<{tag_name}> rendered without a wireframe-declared "
                        f"ancestor — this is a hallucination. The wireframe "
                        f"does not contain a component that would render this."
                    ),
                    location=self._loc(call_node),
                ))

        # If an own_id is declared but not known, that's a hard error: the
        # emitter wrote an id we don't recognize.
        if own_id is not None and own_id not in self.known_ids:
            self.result.violations.append(Violation(
                kind='unknown_id',
                tag=tag_name,
                detail=(
                    f"createElement attached data-cj-id={own_id!r} but no "
                    f"wireframe component declares that id."
                ),
                location=self._loc(call_node),
            ))

        # Recurse into children with this element on the stack.
        self.stack.append((tag_name or '?', self_declared or has_declared_ancestor))
        try:
            # Children are arguments[2:] plus anything nested in props
            # (e.g. style objects don't contain createElement, but
            # callbacks/inner functions might).
            for child in args[1:]:
                self.visit(child)
        finally:
            self.stack.pop()

    def _extract_tag(self, arg: Any) -> Optional[str]:
        """The first arg to createElement: a string literal tag name, a
        member expression like window.Conjure.RichTextEditor, or an
        identifier like AiPanel_xxx. Returns the bare tag name when it's a
        string literal; None otherwise (the caller treats None as 'not a
        primitive HTML tag' and skips primitive checks)."""
        if arg is None:
            return None
        if getattr(arg, 'type', None) == 'Literal':
            value = getattr(arg, 'value', None)
            if isinstance(value, str):
                return value
        return None  # MemberExpression / Identifier → component, not primitive

    def _extract_declared_id(self, props_arg: Any) -> Optional[str]:
        """Pull the 'data-cj-id' string value out of the props object literal
        if present. The deterministic renderer always sets this on every
        wireframe-declared component AND on section/modal wrappers."""
        if props_arg is None:
            return None
        if getattr(props_arg, 'type', None) != 'ObjectExpression':
            return None
        for prop in getattr(props_arg, 'properties', None) or []:
            key = getattr(prop, 'key', None)
            value = getattr(prop, 'value', None)
            if key is None or value is None:
                continue
            key_name = None
            if getattr(key, 'type', None) == 'Identifier':
                key_name = getattr(key, 'name', None)
            elif getattr(key, 'type', None) == 'Literal':
                key_name = getattr(key, 'value', None)
            if key_name == 'data-cj-id':
                if getattr(value, 'type', None) == 'Literal':
                    v = getattr(value, 'value', None)
                    if isinstance(v, str):
                        return v
        # Note: we don't fall back to `id` for declaration matching. The
        # renderer also sets ids like 'cj-cmp-<id>-inner' on derived
        # container-query wrappers, which would falsely look like an
        # unknown wireframe id. `data-cj-id` is the canonical marker —
        # set explicitly only on real wireframe-component wrappers.
        return None

    def _loc(self, node: Any) -> Optional[dict]:
        loc = getattr(node, 'loc', None)
        if loc is None:
            return None
        try:
            return {
                'start': {
                    'line': getattr(loc.start, 'line', None),
                    'column': getattr(loc.start, 'column', None),
                }
            }
        except Exception:
            return None
