from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import base64
from src.db import get_conjure_pool, get_current_tenant
import src.conjure.queries as q
import bcrypt
from src.auth import create_token, require_user
from src.data.capability import build_capability_context
import anthropic
import os

router = APIRouter(prefix="/conjure", tags=["conjure"])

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
ROUTER_CONTRACT = """
--- Navigation Contract: window.Conjure.router ---
The shell injects a router into the iframe BEFORE your code runs. Use it for
ALL in-page navigation. Do NOT touch window.location.hash. Do NOT manage view
visibility yourself with useState — the router does it.

THE STANDARD CONVENTION (use this AUTOMATICALLY for any widget that has a
clear primary table — see the WIDGET NAVIGATION CONTRACT section below for
the full rules):
  - List/grid/table view of <table>: each row clicks via
      data-conjure-route="<table>/" + row.id
  - Detail/edit view of <table>: nav_path = "<table>/:id", load via
      Conjure.router.params().id inside an onChange subscription.
  - "New record" button: data-conjure-route="<table>/new"
This means a list widget and a detail widget for the same table snap together
automatically when embedded on the same page. Build order doesn't matter.
The user never specifies routes.

API:
  Conjure.router.go(name)        navigate to a route, e.g. "about", "store",
                                 or parameterized: "whiteboard/abc-123-uuid"
  Conjure.router.current()       returns the current route string
  Conjure.router.params()        returns {} of params from a parameterized route
  Conjure.router.onChange(fn)    subscribe; fn(route, params) called on changes.
                                 Returns an unsubscribe function.
  Conjure.router.register(name, el)
                                 register a DOM element to be shown only when
                                 its route is active. Supports ":param" segments
                                 in the name, e.g. "whiteboard/:id".

Declarative click triggers — preferred for static navigation. ANY element with
a data-conjure-route attribute navigates on click automatically. No JavaScript:
  React.createElement('a',  { 'data-conjure-route': 'services' }, 'Services')
  React.createElement('button', { 'data-conjure-route': 'whiteboard/' + row.id }, 'Open')

Parameterized routes — for list→detail patterns (gallery → editor, etc.):
  // In an editor widget that should appear when route matches "whiteboard/<id>":
  React.useEffect(function() {
    var rootEl = document.getElementById('my-editor-root');
    Conjure.router.register('whiteboard/:id', rootEl);
    var unsub = Conjure.router.onChange(function(route, params) {
      if (params.id) loadBoard(params.id);
    });
    return unsub;
  }, []);

Default visibility: when no route is active (initial page load), the shell
automatically shows ALL non-parameterized views and hides parameterized ones
(like "projects/:id"). Once a user navigates to a route, only that route's
view is shown. You do NOT need to set a special route name like 'home' — just
render the embeds and the shell handles the rest.

window.Conjure.embeds — read-only array of embed metadata for the current page.
Each entry: { funcName, title, navPath, placement }. The `title` field is the
human-readable widget title — USE THIS for nav button labels, never funcName.
A navigation widget reads this list at runtime to draw its own buttons.
Example minimal nav widget:

  function App() {
    var embeds = (window.Conjure && window.Conjure.embeds) || [];
    var landing = embeds.filter(function(e) {
      return e.placement === 'content' && e.navPath && e.navPath.indexOf(':') === -1;
    });
    var [active, setActive] = React.useState(window.Conjure.router.current());
    React.useEffect(function() {
      return window.Conjure.router.onChange(function(r) { setActive(r); });
    }, []);
    return React.createElement('nav', { className: 'flex gap-2 p-3' },
      landing.map(function(e) {
        var isActive = active === e.navPath || (active === '' && e === landing[0]);
        return React.createElement('a', {
          key: e.navPath,
          'data-conjure-route': e.navPath,
          className: 'px-3 py-2 rounded cursor-pointer'
        }, e.title);
      })
    );
  }

A navigation widget should filter to placement === 'content' and exclude
parameterized routes (containing ':') so detail views aren't shown as tabs.

When to use what:
- Static menus / multi-page sites: use data-conjure-route on links + register
  each content embed (or each in-page section) with a route name.
- List → detail navigation (gallery to editor): use data-conjure-route with a
  parameterized value on the list items, register the detail view with the
  ":param" pattern, and load data inside onChange.
- A single-page widget with no navigation: ignore the router entirely.
""".strip() + "\n"

# Rules for hosting content embeds. The shell auto-wraps each content embed
# in a router-registered HOC keyed on its widget nav_path, so the host page
# does NOT need to call Conjure.router.register itself. Each widget already
# follows the table-based navigation contract on its own — list widgets emit
# clicks, detail widgets listen for them. The host page just renders them.
def _content_embed_rules(content_embeds, nav_embeds=None):
    """Return rules for hosting content-placement embeds.

    nav_embeds is an optional list of embeds with placement='navigation'. If
    present, the host page should render them above the content area; the nav
    widgets themselves read window.Conjure.embeds at runtime to draw their
    buttons. If absent, the host page renders no nav bar at all — the gallery
    or list embeds drive navigation through their own clickable items.
    """
    nav_embeds = nav_embeds or []
    bullets = []
    for c in content_embeds:
        np = c.get("nav_path") or ""
        bullets.append(f"  • {c['func_name']}() — \"{c['title']}\" — route: {np}")
    nav_bullets = [
        f"  • {n['func_name']}() — \"{n['title']}\""
        for n in nav_embeds
    ]
    lines = [
        "",
        "HOSTING CONTENT EMBEDS — read this carefully:",
        "",
        "Each content embed is a self-contained widget that already knows how to",
        "navigate. List widgets emit clicks following the <table>/<id> convention.",
        "Detail widgets listen for those routes and load the matching record. The",
        "shell wires them together automatically based on their nav_paths. Your",
        "job as the host page is ALMOST NOTHING — just render every content embed",
        "into the DOM and let the shell handle visibility.",
        "",
        "DO:",
        "- Render every content embed into the DOM using React.createElement(Embed_xxx).",
        "- Render them ALL at the same time. The shell automatically shows all",
        "  non-parameterized embeds on initial load, and hides parameterized detail",
        "  views (like 'projects/:id') until navigated to. There is no need to",
        "  choose, no need to track 'which one is active', no need to conditionally",
        "  render. Just render them all and the shell handles the rest.",
        "- Wrap them in a single container div for layout.",
        "",
        "DO NOT:",
        "- DO NOT add a navigation bar with buttons for each embed UNLESS a",
        "  navigation-placement embed is listed below. The gallery's own tiles",
        "  already drive navigation; adding a hand-coded nav bar duplicates that.",
        "- DO NOT useState to track which embed is active.",
        "- DO NOT call Conjure.router.register — the shell does it automatically.",
        "- DO NOT useRef on the embed wrappers — not needed.",
        "- DO NOT touch window.location.hash.",
        "- DO NOT add onClick handlers anywhere for navigation purposes.",
        "- DO NOT call Conjure.router.go() on mount to 'activate' an embed.",
        "  The shell shows content embeds by default — no kick-start needed.",
        "",
        "Content embeds available on this page:",
    ] + bullets
    if nav_embeds:
        lines += [
            "",
            "NAVIGATION embeds on this page (render these above the content area):",
        ] + nav_bullets + [
            "",
            "These navigation widgets are self-contained — they read the embed list",
            "from window.Conjure.embeds at runtime and render their own buttons.",
            "Just render them with React.createElement in a slot above the content",
            "embeds. Do NOT pass them props. Do NOT build your own nav bar.",
        ]
    return lines

async def _get_ai_model():
    """Read the configured AI model from the settings table, with fallback."""
    pool = await get_conjure_pool()
    val = await pool.fetchval("SELECT value FROM settings WHERE key = 'ai_model'")
    return val or DEFAULT_MODEL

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


class LoginRequest(BaseModel):
    username: str
    password: str


class SuggestRequest(BaseModel):
    user_id: str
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
    user_id: str
    page_id: str | None = None
    messages: list[ChatMessage]
    target_type: str = "self"
    target_role_id: str | None = None
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None


class GenerateRequest(BaseModel):
    user_id: str
    page_id: str | None = None
    prompt: str
    target_type: str = "self"        # 'self', 'role', 'everyone'
    target_role_id: str | None = None
    embeds: list[str] = []  # [widget_page_id, ...]
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None  # conn_id -> [table_names]
    image: str | None = None  # base64 data URL (data:image/png;base64,...)


class CreateUserRequest(BaseModel):
    username: str
    password: str
    email: str = None


class PageErrorRequest(BaseModel):
    page_id: str | None = None
    user_id: str
    error_type: str
    message: str
    detail: dict = {}


class CreatePageRequest(BaseModel):
    user_id: str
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


class UpdatePageRequest(BaseModel):
    code: str
    prompt: str = None
    version_label: str | None = None
    notes: str | None = None
    build_time_ms: int | None = None
    embeds: list[str] | None = None  # [widget_page_id, ...]
    purpose: str | None = None


@router.post("/login")
async def login(body: LoginRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_username(pool, body.username)
    if not user or not bcrypt.checkpw(body.password.encode(), user["password"].encode()):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    # Include roles so frontend knows can_build and can_publish_to
    from src.data.permissions import get_user_roles
    roles = await get_user_roles(str(user["id"]))
    user_dict = dict(user)
    user_dict["roles"] = roles
    user_dict["can_build"] = any(r.get("can_build", False) for r in roles)
    # Collect all role IDs and publishable role IDs
    user_dict["role_ids"] = [r.get("id") for r in roles if r.get("id")]
    user_dict["token"] = await create_token(str(user["id"]))
    return user_dict


@router.get("/me")
async def me(user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    from src.data.permissions import get_user_roles
    roles = await get_user_roles(user_id)
    user_dict = dict(user)
    user_dict["roles"] = roles
    user_dict["can_build"] = any(r.get("can_build", False) for r in roles)
    user_dict["role_ids"] = [r.get("id") for r in roles if r.get("id")]
    return user_dict


@router.get("/debug/capability-context")
async def debug_capability_context(user_id: str, target_type: str = "self", target_role_id: str = None):
    """Debug endpoint — returns the raw capability context string."""
    from fastapi.responses import PlainTextResponse
    ctx = await build_capability_context(user_id, target_type, target_role_id)
    return PlainTextResponse(ctx)


@router.post("/suggest")
async def suggest(body: SuggestRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    capability_context = await build_capability_context(body.user_id, body.target_type, body.target_role_id, body.connection_ids, body.selected_tables)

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
    existing_pages = await q.get_pages_for_user(pool, body.user_id)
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
        ) as stream:
            async for text in stream.text_stream:
                yield text

    return StreamingResponse(stream(), media_type="text/plain")


class DebugPromptRequest(BaseModel):
    user_id: str
    page_id: str | None = None
    target_type: str = "self"
    target_role_id: str | None = None
    connection_ids: list[str] | None = None
    selected_tables: dict[str, list[str]] | None = None

@router.post("/debug-prompt")
async def debug_prompt(body: DebugPromptRequest):
    """Return the full system prompt that would be sent to Claude, without generating."""
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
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
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_system = true AND name = 'Uploads'")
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
        capability_context = await build_capability_context(body.user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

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

    return {"system_prompt": capability_context + "\n" + ROUTER_CONTRACT + embed_debug, "existing_code": existing_code, "user_prompt": user_prompt, "ai_notes": ai_notes}


@router.post("/chat")
async def chat(body: ChatRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    effective_conn_ids = body.connection_ids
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

    # Auto-detect selected_tables for upload connections from existing code
    effective_selected_tables = body.selected_tables
    if not effective_selected_tables and existing_code:
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_system = true AND name = 'Uploads'")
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

    capability_context = await build_capability_context(body.user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

    system = capability_context + "\n" + ROUTER_CONTRACT + """

You are a page-building advisor inside Conjure, an enterprise platform where business users build frontend interfaces using natural language prompts.

Your role is to DISCUSS and ADVISE — never generate code. Help the user:
- Refine what they want to build before they execute
- Think through layout, responsiveness, and UX approaches
- Understand what's possible with their available data sources
- Consider edge cases (mobile, empty states, large datasets)
- Arrive at a clear, well-crafted prompt they can use to build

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

    if existing_code:
        system += f"\nThe user is editing an existing page. Here is the current code for context (do not reproduce it, just reference what it does):\n\n{existing_code[:5000]}"

    messages = [{"role": m.role, "content": m.content} for m in body.messages]
    ai_model = await _get_ai_model()

    async def stream():
        async with _claude.messages.stream(
            model=ai_model,
            max_tokens=2000,
            system=system,
            messages=messages
        ) as s:
            async for text in s.text_stream:
                yield text

    return StreamingResponse(stream(), media_type="text/plain")


@router.post("/generate")
async def generate(body: GenerateRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    effective_conn_ids = body.connection_ids
    if body.page_id:
        page = await q.get_page_by_id(pool, body.page_id)
        if page:
            existing_code = page["code"]
            # Use page's stored connection_ids if not overridden by request
            # None means "not specified" — fall back to stored. [] means "explicitly none".
            if effective_conn_ids is None and page.get("connection_ids"):
                import json as _json2
                stored = page["connection_ids"]
                if isinstance(stored, str):
                    stored = _json2.loads(stored)
                effective_conn_ids = stored

    # Auto-detect selected_tables for upload connections from existing code
    effective_selected_tables = body.selected_tables
    if not effective_selected_tables and existing_code:
        upload_conn = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_system = true AND name = 'Uploads'")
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

    capability_context = await build_capability_context(body.user_id, body.target_type, body.target_role_id, effective_conn_ids, effective_selected_tables, body.page_id)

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
        embed_lines = ["\n--- Embedded Components ---",
                       "The following page components are pre-loaded and available as global functions.",
                       "Render them using React.createElement(FunctionName) in the appropriate location.",
                       "Do NOT redefine these functions — they are already loaded.\n"]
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
                route_hint = f" — route: {nav_path}" if (placement == "content" and nav_path) else ""
                desc_hint = f" — {emb_page['description']}" if emb_page.get('description') else ""
                embed_lines.append(f"  {func_name}() — \"{emb_page['title']}\"{placement_hint}{route_hint}{desc_hint}")
                if placement == "content":
                    has_content_embeds = True
                    content_embeds.append({
                        "func_name": func_name,
                        "title": emb_page["title"],
                        "nav_path": nav_path,
                    })
                elif placement == "navigation":
                    nav_embeds_list.append({
                        "func_name": func_name,
                        "title": emb_page["title"],
                    })

        if has_content_embeds:
            embed_lines.extend(_content_embed_rules(content_embeds, nav_embeds_list))

        embed_context = "\n".join(embed_lines) + "\n"

    context = capability_context + "\n" + ROUTER_CONTRACT + f"""

The current user's ID is: {body.user_id}

Your job is to generate a complete React component that the user has requested.
{embed_context}
CRITICAL RULES:
- Return ONLY a raw JSON object — absolutely no markdown, no code fences, no preamble, no explanation, no text before or after the JSON
- Your entire response must start with {{ and end with }} — nothing else
- JSON shape: {{"code": "<js string>", "nav_path": "<path>", "title": "<title>", "version_label": "<short label>", "notes": "<builder notes>"}}
- version_label is a short (3-6 word) description of what this version does or changed, e.g. "Initial inquiry dashboard", "Added SLA countdown", "Sortable columns with filters"
- notes: ALWAYS include this field. Use it to communicate with the builder — explain your design decisions, flag any concerns or limitations, suggest next steps or improvements, or explain why something couldn't be done as requested. Keep it concise (1-3 sentences). This is your voice — use it.
- nav_path is a flat URL slug e.g. "my-queue" or "sla-report" (no slashes, no hierarchy)
- nav_path is ALSO the route name for this page when used as an embed.
- WIDGETS CANNOT EMBED OTHER WIDGETS. If you are building a widget (purpose=widget),
  do not reference any Embed_xxx functions in your code — they will not exist in
  the widget's scope. Widgets are flat, self-contained, reusable units. To compose
  multiple widgets together, embed them on a regular page instead.

============================================================
WIDGET NAVIGATION CONTRACT (read this carefully — it is automatic)
============================================================
Every widget operates on data. Identify the PRIMARY TABLE this widget is about:
- For a list / grid / table view: the table you are iterating over.
- For a detail / edit / form view: the table whose individual record this view
  represents (e.g. "project details" → primary table is `projects`).
- If the widget shows multiple tables (e.g. project + tasks), the primary
  table is the one whose id identifies what's being shown — i.e. the "subject"
  of the page, not the related data.

Once you have the primary table, apply the convention based on widget kind.
You do this AUTOMATICALLY. Do not ask the user. Do not invent route names.
Do not skip it. Other widgets in the system rely on this contract being
followed. The contract is grounded in the table name so widgets snap together
without needing to know about each other or be built in any particular order.

LIST / GRID / TABLE WIDGET (you're showing many records of <table>):
- Each row/tile/card MUST be clickable via data-conjure-route on its outermost
  element, with the route value being "<table>/" + row.id (substitute the
  real id field name from the row_key in the schema).
- Example for a `projects` list:
    React.createElement('div', {{
      'data-conjure-route': 'projects/' + project.id,
      className: 'tile-classes-here',
      ...
    }}, /* tile contents */)
- DO NOT add onClick handlers for navigation. The shell intercepts the click
  automatically via event delegation. Add onClick only for non-navigation
  interactions like inline edits, checkboxes, etc.
- If the widget has a "New <thing>" button, that button uses
  data-conjure-route="<table>/new" — same convention, "new" instead of an id.

DETAIL / EDIT / FORM WIDGET (you're showing one record of <table>):
- Set nav_path to "<table>/:id" (literally, with the colon — this is the
  route pattern the router will match against). Example: "projects/:id".
- In your code, subscribe to route changes inside a useEffect to load the
  current record:
    var [recordId, setRecordId] = React.useState(null);
    React.useEffect(function() {{
      function applyRoute() {{
        var p = window.Conjure && window.Conjure.router && window.Conjure.router.params();
        if (p && p.id) setRecordId(p.id);
      }}
      applyRoute();
      var unsub = window.Conjure.router.onChange(applyRoute);
      return unsub;
    }}, []);
    React.useEffect(function() {{
      if (!recordId || recordId === 'new') return;
      // fetch the record by id, populate state
    }}, [recordId]);
- Handle recordId === 'new' as a "create new record" mode if appropriate.
- After successfully creating a new record, navigate to its detail view:
    window.Conjure.router.go('<table>/' + newRecord.id);

NEITHER LIST NOR DETAIL (single-purpose widget like a chart, calendar, etc.):
- No navigation contract applies. Pick any meaningful nav_path.

This contract means: a list widget for `projects` and a detail widget for
`projects` will automatically wire together when embedded on the same parent
page. They never need to know about each other. The user never specifies
routes. The build order does not matter.
- The code value must be a self-contained React component
- DO NOT use JSX syntax — the environment has no transpiler
- DO NOT use `export default`, `import`, `require`, or `exports`
- Use React.createElement() for all rendering
- Define the component as: function App() {{ ... }}
- React and ReactDOM are available as globals — do not import them
- Use React.useState, React.useEffect, etc.
- CRITICAL: ALL React hooks (useState, useEffect, useMemo, useCallback, useRef) MUST be declared at the TOP LEVEL of the App function — NEVER inside conditionals, loops, early returns, or nested functions. This is a React rule that CANNOT be violated. If you need conditional logic, put the condition INSIDE the hook, not around it.
- Use Tailwind CSS classes for all styling
- Fetch data from the data proxy URLs listed above
- EVERY fetch request MUST include these headers:
  {{ 'x-user-id': window.__CONJURE_USER_ID__, 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }}
- window.__CONJURE_USER_ID__ and window.__CONJURE_GROUP_ANNOTATIONS__ are global variables injected at runtime — NEVER hardcode values
- Example: fetch(url, {{ headers: {{ 'x-user-id': window.__CONJURE_USER_ID__, 'x-group-annotations': String(window.__CONJURE_GROUP_ANNOTATIONS__) }} }})
- IN-PAGE NAVIGATION: use window.Conjure.router (documented above). Never touch
  window.location.hash. Never use useState to manage which "page" or "section"
  is visible — register views with Conjure.router.register and let the shell
  handle visibility. Use data-conjure-route on links/buttons for click triggers.
- Only use API endpoints and operations that the user's role permits (listed above)
- Only display fields that are visible to the user's role
- Handle loading and error states
- Make it look professional and production-quality
- LAYOUT DISCIPLINE — the data is the star, not the chrome:
  - Headers should be compact and functional, not hero banners. Avoid tall header sections that push content below the fold.
  - Avoid oversized graphics, decorative icons, or illustrations that dominate the screen. Icons should be modest and proportional to surrounding text.
  - Summary tiles / KPI cards: use sparingly. Prefer 3-4 focused tiles over a wall of cards. Don't let tiles consume more than ~25% of vertical space.
  - Prefer dense, information-rich layouts over airy spacing. Tables, lists, and data views should be the primary content.
  - Reserve large visual elements for cases where the user explicitly asks for them.
- The component MUST be named App
- The main heading of the page (h1 or equivalent) MUST exactly match the title value in the JSON response
- Keep code concise — avoid over-engineering, do not add unnecessary features
- Avoid deeply nested helper functions; keep the component focused on the requested feature
- Annotation fields (marked [ANNOTATION - writable] in the field list above) are writable by any user who can read the table. Use PUT to update them.
- You CANNOT create new annotation fields. Only use fields that already exist in the catalog above.
- If data doesn't exist in the available tables and fields, do not invent a workaround — only use what is listed.
- You MUST NOT invent, assume, or fabricate any API endpoints, tables, or data beyond what is explicitly listed above. If a foreign key references a table not listed, display the raw ID — do not guess or create a lookup.

CLARIFICATION MODE:
If the user's request is ambiguous, references data that doesn't exist in the available tables, or you're unsure how to proceed, you MUST ask for clarification INSTEAD of building.
Return a clarification response with this JSON shape:
  {{"clarify": "<your question to the builder>", "suggestions": ["option 1", "option 2", ...]}}
- Keep the question concise and specific
- List the available options or data sources that might be relevant
- Do NOT build a page when you're guessing — ask first
- Examples of when to clarify:
  - User mentions "contacts" but no contacts table exists
  - User asks to combine data sources in a way that's unclear
  - A required relationship (e.g. customer names for customer_id) has no backing table
"""

    messages = []
    if existing_code:
        messages.append({
            "role": "user",
            "content": f"Here is the current code for this page:\n\n{existing_code}"
        })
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
    _pending_system_prompts[f"{get_current_tenant()}:{body.user_id}"] = context
    ai_model = await _get_ai_model()

    async def stream():
        async with _claude.messages.stream(
            model=ai_model,
            max_tokens=32000,
            system=context,
            messages=messages
        ) as s:
            async for text in s.text_stream:
                yield text

    return StreamingResponse(stream(), media_type="text/plain")


@router.post("/users")
async def create_user(body: CreateUserRequest):
    pool = await get_conjure_pool()
    hashed = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()
    user = await q.create_user(pool, body.username, hashed, body.email)
    return dict(user)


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
async def create_annotation_field(body: CreateAnnotationFieldRequest):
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
async def delete_annotation_field(body: DeleteAnnotationFieldRequest):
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
async def available_connections(user_id: str):
    """Return connections the user has access to, for the data source picker."""
    import json as _json
    from src.data.permissions import get_user_roles
    pool = await get_conjure_pool()
    roles = await get_user_roles(user_id)
    if not roles:
        return []
    role_names = [r["name"] for r in roles]

    # Ensure the Uploads catalog matches what's actually in the database
    await _sync_uploads_catalog(pool)

    connections = await pool.fetch("SELECT id, name, conn_type, catalog, is_system FROM connections")
    result = []
    for conn in connections:
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = _json.loads(catalog)
        if not catalog or not catalog.get("schemas"):
            continue
        # Collect accessible table names
        table_names = []
        table_descriptions = []
        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                perms = table.get("permissions", {})
                if any(perms.get(rn, {}).get("read") for rn in role_names):
                    table_names.append(table["name"])
                    if table.get("description"):
                        table_descriptions.append({"name": table["name"], "description": table["description"]})
        if table_names:
            result.append({
                "id": str(conn["id"]),
                "name": conn["name"],
                "conn_type": conn["conn_type"],
                "is_upload_store": bool(conn["is_system"]),
                "table_count": len(table_names),
                "tables": table_names,
                "table_descriptions": table_descriptions,
            })
    return result


async def _sync_uploads_catalog(pool):
    """Ensure the Uploads connection catalog reflects what actually exists in the uploads schema."""
    import json as _json

    conn_row = await pool.fetchrow("SELECT id, catalog FROM connections WHERE is_system = true AND name = 'Uploads'")
    if not conn_row:
        return

    # What tables actually exist in the uploads schema right now?
    live_tables = await pool.fetch(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'uploads' AND table_type = 'BASE TABLE'"
    )
    live_names = {r["table_name"] for r in live_tables}

    if not live_names:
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
async def available_tables(user_id: str):
    """Return tables the user's roles can read, for the Add Field picker."""
    import json as _json
    from src.data.permissions import get_user_roles
    pool = await get_conjure_pool()
    roles = await get_user_roles(user_id)
    if not roles:
        return []
    role_names = [r["name"] for r in roles]
    connections = await pool.fetch("SELECT id, name, conn_type, catalog FROM connections")
    result = []
    for conn in connections:
        catalog = conn["catalog"]
        if isinstance(catalog, str):
            catalog = _json.loads(catalog)
        if not catalog or not catalog.get("schemas"):
            continue
        for schema in catalog.get("schemas", []):
            for table in schema.get("tables", []):
                perms = table.get("permissions", {})
                can_read = any(perms.get(rn, {}).get("read") for rn in role_names)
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
async def report_page_error(body: PageErrorRequest):
    pool = await get_conjure_pool()
    error = await q.create_page_error(pool, body.page_id, body.user_id,
                                       body.error_type, body.message, body.detail)
    return dict(error)


@router.get("/users/{user_id}")
async def get_user(user_id: str):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(user)


class UpdateNavOrderRequest(BaseModel):
    nav_order: list


@router.put("/users/{user_id}/nav-order")
async def update_nav_order(user_id: str, body: UpdateNavOrderRequest):
    """Legacy endpoint — kept for compatibility."""
    pool = await get_conjure_pool()
    import json as _json
    row = await pool.fetchrow(
        "UPDATE users SET nav_order = $1::jsonb WHERE id = $2 RETURNING id, nav_order",
        _json.dumps(body.nav_order), user_id
    )


class UpdateNavTreeRequest(BaseModel):
    nav_tree: list


@router.put("/users/{user_id}/nav-tree")
async def update_nav_tree(user_id: str, body: UpdateNavTreeRequest):
    pool = await get_conjure_pool()
    import json as _json
    row = await pool.fetchrow(
        "UPDATE users SET nav_tree = $1::jsonb WHERE id = $2 RETURNING id, nav_tree",
        _json.dumps(body.nav_tree), user_id
    )
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(row)


@router.post("/pages")
async def create_page(body: CreatePageRequest):
    # Widgets cannot embed other widgets — they're meant to be flat reusable units.
    if body.purpose == 'widget' and body.embeds:
        raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    pool = await get_conjure_pool()
    system_prompt = _pending_system_prompts.pop(f"{get_current_tenant()}:{body.user_id}", None)
    page = await q.create_page(pool, body.user_id, body.title, body.nav_path, body.code,
                                body.target_type, body.target_role_id, body.prompt, body.version_label, body.notes,
                                body.design_image, system_prompt, body.build_time_ms)
    # Auto-detect connection_ids from generated code if not explicitly provided
    import json as _json
    conn_ids = body.connection_ids
    if not conn_ids and body.code:
        all_conns = await pool.fetch("SELECT id FROM connections")
        conn_ids = [str(c["id"]) for c in all_conns if str(c["id"]) in body.code]
    # Save purpose and embeds, return fresh page data
    page = await pool.fetchrow(
        "UPDATE pages SET purpose = $1, embeds = $2::jsonb, public_path = $3, connection_ids = $4::jsonb WHERE id = $5 RETURNING *",
        body.purpose, _json.dumps(body.embeds or []), body.public_path,
        _json.dumps(conn_ids) if conn_ids else None, page["id"]
    )
    return dict(page)


@router.get("/users/{user_id}/pages")
async def get_pages(user_id: str):
    pool = await get_conjure_pool()
    # Get user's role IDs for published page lookup
    from src.data.permissions import get_user_roles
    roles = await get_user_roles(user_id)
    role_ids = [r["id"] for r in roles if r.get("id")]
    pages = await q.get_pages_for_user(pool, user_id, role_ids if role_ids else None)
    return [dict(p) for p in pages]


@router.put("/pages/{page_id}")
async def update_page(page_id: str, body: UpdatePageRequest):
    pool = await get_conjure_pool()
    import json as _json
    embeds = body.embeds if body.embeds is not None else []
    # Widgets cannot embed other widgets. Check the page's effective purpose
    # (the request may be changing it, otherwise use the stored value).
    if embeds:
        effective_purpose = body.purpose if body.purpose is not None else \
            await pool.fetchval("SELECT purpose FROM pages WHERE id = $1", page_id)
        if effective_purpose == 'widget':
            raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    # Pull stashed system prompt from the generate call
    existing_page = await q.get_page_by_id(pool, page_id)
    system_prompt = _pending_system_prompts.pop(f"{get_current_tenant()}:{existing_page['user_id']}", None) if existing_page else None
    page = await q.update_page_code(pool, page_id, body.code, body.prompt, body.version_label, body.notes, system_prompt, body.build_time_ms)
    set_parts = ["embeds = $1::jsonb"]
    params = [_json.dumps(embeds)]
    if body.purpose is not None:
        set_parts.append(f"purpose = ${len(params) + 1}")
        params.append(body.purpose)
    params.append(page_id)
    page = await pool.fetchrow(
        f"UPDATE pages SET {', '.join(set_parts)} WHERE id = ${len(params)} RETURNING *",
        *params
    )
    return dict(page)


class SetConnectionIdsRequest(BaseModel):
    connection_ids: list[str]


@router.post("/pages/{page_id}/available-media/{media_id}")
async def attach_available_media(page_id: str, media_id: str, user_id: str = Depends(require_user)):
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
async def detach_available_media(page_id: str, media_id: str, user_id: str = Depends(require_user)):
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


@router.post("/pages/{page_id}/set-connection-ids")
async def set_connection_ids(page_id: str, body: SetConnectionIdsRequest):
    pool = await get_conjure_pool()
    import json as _json
    await pool.execute(
        "UPDATE pages SET connection_ids = $1::jsonb WHERE id = $2",
        _json.dumps(body.connection_ids), page_id
    )
    return {"status": "ok"}


@router.post("/pages/backfill-connection-ids")
async def backfill_connection_ids():
    """Scan all pages with no connection_ids and auto-detect from their code."""
    pool = await get_conjure_pool()
    import json as _json
    pages = await pool.fetch("SELECT id, code FROM pages WHERE connection_ids IS NULL AND code IS NOT NULL")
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
async def set_embeds(page_id: str, body: SetEmbedsRequest):
    pool = await get_conjure_pool()
    import json as _json
    # Widgets cannot embed other widgets — they're meant to be flat reusable units.
    # Reject any attempt to set non-empty embeds on a widget page.
    if body.embeds:
        purpose = await pool.fetchval("SELECT purpose FROM pages WHERE id = $1", page_id)
        if purpose == 'widget':
            raise HTTPException(status_code=400, detail="Widgets cannot embed other widgets. Embed widgets on a regular page instead.")
    await pool.execute(
        "UPDATE pages SET embeds = $1::jsonb WHERE id = $2",
        _json.dumps(body.embeds), page_id
    )
    return {"status": "ok"}


class SetPurposeRequest(BaseModel):
    purpose: str


@router.post("/pages/{page_id}/set-purpose")
async def set_purpose(page_id: str, body: SetPurposeRequest):
    pool = await get_conjure_pool()
    if body.purpose not in ('internal', 'web_page', 'widget'):
        raise HTTPException(status_code=400, detail="Invalid purpose")
    # Auto-set target to Public role for web_page and widget
    if body.purpose in ('web_page', 'widget'):
        public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
        if public_role:
            await pool.execute(
                "UPDATE pages SET purpose = $1, target_type = 'role', target_role_id = $2 WHERE id = $3",
                body.purpose, public_role["id"], page_id
            )
        else:
            await pool.execute("UPDATE pages SET purpose = $1 WHERE id = $2", body.purpose, page_id)
    else:
        await pool.execute("UPDATE pages SET purpose = $1 WHERE id = $2", body.purpose, page_id)
    return {"status": "ok", "purpose": body.purpose}


class SetLandingPageRequest(BaseModel):
    user_id: str


@router.post("/pages/{page_id}/landing")
async def set_landing_page(page_id: str, body: SetLandingPageRequest):
    pool = await get_conjure_pool()
    user = await q.set_landing_page(pool, body.user_id, page_id)
    return dict(user)


class ClonePageRequest(BaseModel):
    user_id: str


@router.post("/pages/{page_id}/clone")
async def clone_page(page_id: str, body: ClonePageRequest):
    pool = await get_conjure_pool()
    page = await q.clone_page(pool, page_id, body.user_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


@router.delete("/pages/{page_id}")
async def delete_page(page_id: str, user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT user_id FROM pages WHERE id = $1", page_id)
    if not row:
        return {"deleted": page_id}
    if str(row["user_id"]) != str(user_id):
        raise HTTPException(status_code=403, detail="Only the page owner can delete this page")
    await q.delete_page(pool, page_id)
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


@router.patch("/pages/{page_id}/meta")
async def update_page_meta(page_id: str, body: UpdatePageMetaRequest):
    pool = await get_conjure_pool()
    sets = []
    params = []
    if body.title is not None:
        sets.append(f"title = ${len(params)+1}")
        params.append(body.title)
    if body.nav_path is not None:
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
async def get_public_page(path: str = "", host: str = ""):
    """Get a public page by its nav_path, with embed codes. No auth required."""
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

    cols = "id, title, nav_path, code, purpose, embeds, public_path, favicon_media_id, published_version_id"
    if website_id:
        if not path:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL) AND target_role_id = $1 AND (website_id = $2 OR website_id IS NULL) ORDER BY website_id NULLS LAST LIMIT 1",
                public_role["id"], website_id
            )
        else:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND public_path = $1 AND target_role_id = $2 AND (website_id = $3 OR website_id IS NULL) ORDER BY website_id NULLS LAST LIMIT 1",
                path, public_role["id"], website_id
            )
    else:
        if not path:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND (public_path = '' OR public_path IS NULL) AND target_role_id = $1",
                public_role["id"]
            )
        else:
            page = await pool.fetchrow(
                f"SELECT {cols} FROM pages WHERE purpose = 'web_page' AND public_path = $1 AND target_role_id = $2",
                path, public_role["id"]
            )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")

    result = dict(page)
    # If a published version is pinned, serve that version's code instead of latest
    if page["published_version_id"]:
        pub_ver = await pool.fetchrow("SELECT code FROM page_versions WHERE id = $1", page["published_version_id"])
        if pub_ver:
            result["code"] = pub_ver["code"]
    result.pop("published_version_id", None)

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
            "SELECT id, title, code, nav_path, widget_settings FROM pages WHERE id = $1",
            widget_id
        )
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
    return result


@router.get("/websites")
async def list_websites():
    """List all websites for the builder UI website selector."""
    pool = await get_conjure_pool()
    rows = await pool.fetch("SELECT id, domain, name FROM websites ORDER BY name")
    return [dict(r) for r in rows]


@router.get("/public-pages")
async def list_public_pages(host: str = ""):
    """List all public pages (title + path). No auth required. Used by AI for navigation links."""
    pool = await get_conjure_pool()
    public_role = await pool.fetchrow("SELECT id FROM roles WHERE name = 'Public' AND is_system = true")
    if not public_role:
        return []
    website_id = None
    if host:
        website_row = await pool.fetchrow("SELECT id FROM websites WHERE domain = $1", host)
        if website_row:
            website_id = website_row["id"]
    if website_id:
        pages = await pool.fetch(
            "SELECT id, title, nav_path, public_path, purpose FROM pages WHERE purpose = 'web_page' AND target_role_id = $1 AND (website_id = $2 OR website_id IS NULL) ORDER BY public_path",
            public_role["id"], website_id
        )
    else:
        pages = await pool.fetch(
            "SELECT id, title, nav_path, public_path, purpose FROM pages WHERE purpose = 'web_page' AND target_role_id = $1 ORDER BY public_path",
            public_role["id"]
        )
    return [dict(p) for p in pages]


# ── Media (accessible to any authenticated user) ────────────────────────────

@router.get("/media")
async def list_media(user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    rows = await pool.fetch("SELECT id, name, mime_type, size_bytes, created_at FROM media WHERE deleted_at IS NULL ORDER BY created_at DESC")
    return [dict(r) for r in rows]


@router.post("/media")
async def upload_media(user_id: str = Depends(require_user), file: UploadFile = File(...)):
    content = await file.read()
    if len(content) > 2_000_000:
        raise HTTPException(status_code=400, detail="File too large (max 2MB)")
    mime = file.content_type or "image/png"
    data_url = f"data:{mime};base64,{base64.b64encode(content).decode()}"
    name = file.filename or "upload"
    pool = await get_conjure_pool()
    row = await pool.fetchrow(
        "INSERT INTO media (name, mime_type, data_url, size_bytes) VALUES ($1, $2, $3, $4) RETURNING id, name, mime_type, size_bytes, created_at",
        name, mime, data_url, len(content)
    )
    return dict(row)


@router.delete("/media/{media_id}")
async def delete_media(media_id: str, user_id: str = Depends(require_user)):
    pool = await get_conjure_pool()
    deleted = await pool.fetchval(
        "UPDATE media SET deleted_at = now() WHERE id = $1 AND deleted_at IS NULL RETURNING id",
        media_id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Media not found")
    return {"deleted": str(deleted)}


class PublishPageRequest(BaseModel):
    role_id: str
    user_id: str
    group_annotations: bool = False


@router.post("/pages/{page_id}/publish")
async def publish_page(page_id: str, body: PublishPageRequest):
    pool = await get_conjure_pool()
    # Verify user has permission to publish to this role
    from src.data.permissions import get_user_roles
    import json as _json
    roles = await get_user_roles(body.user_id)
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
                            str(conn["id"]), s["name"], t["name"], body.user_id
                        )

    return dict(page)


@router.post("/pages/{page_id}/unpublish")
async def unpublish_page(page_id: str):
    pool = await get_conjure_pool()
    page = await q.unpublish_page(pool, page_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


@router.get("/pages/{page_id}/versions")
async def get_versions(page_id: str):
    pool = await get_conjure_pool()
    versions = await q.get_page_versions(pool, page_id)
    return [dict(v) for v in versions]


class SetPublishedVersionRequest(BaseModel):
    version_id: Optional[str] = None  # None = clear pin, serve latest


@router.post("/pages/{page_id}/set-published-version")
async def set_published_version(page_id: str, body: SetPublishedVersionRequest):
    pool = await get_conjure_pool()
    page = await q.set_published_version(pool, page_id, body.version_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page or version not found")
    return dict(page)


class RestoreVersionRequest(BaseModel):
    version_id: str


@router.post("/pages/{page_id}/restore")
async def restore_version(page_id: str, body: RestoreVersionRequest):
    pool = await get_conjure_pool()
    page = await q.restore_version(pool, page_id, body.version_id)
    if not page:
        raise HTTPException(status_code=404, detail="Version not found")
    return dict(page)
