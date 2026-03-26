from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from src.db import get_conjure_pool
import src.conjure.queries as q
import anthropic
import os

router = APIRouter(prefix="/conjure", tags=["conjure"])

_claude = anthropic.AsyncAnthropicBedrock(
    aws_region="us-west-2",
    aws_profile=os.getenv("AWS_PROFILE", "conjure"),
)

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


class GenerateRequest(BaseModel):
    user_id: str
    page_id: str | None = None
    prompt: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    email: str = None


class CreatePageRequest(BaseModel):
    user_id: str
    title: str
    nav_path: str
    code: str


class UpdatePageRequest(BaseModel):
    code: str
    prompt: str = None


@router.post("/login")
async def login(body: LoginRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_username(pool, body.username)
    if not user or user["password"] != body.password:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return dict(user)


@router.post("/suggest")
async def suggest(body: SuggestRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    async def stream():
        async with _claude.messages.stream(
            model="us.anthropic.claude-opus-4-6-v1",
            max_tokens=1024,
            system=CALLCENTER_CONTEXT,
            messages=[{
                "role": "user",
                "content": (
                    f"The user '{user['username']}' has just logged in for the first time. "
                    "Greet them briefly by name, then suggest exactly 4 things they might want to build "
                    "as a call center agent — one sentence each, phrased as actions "
                    "(e.g. 'View my open inquiries and their current status'). "
                    "Format as a short greeting paragraph followed by a numbered list. "
                    "Keep the whole response under 150 words."
                )
            }]
        ) as stream:
            async for text in stream.text_stream:
                yield text

    return StreamingResponse(stream(), media_type="text/plain")


@router.post("/generate")
async def generate(body: GenerateRequest):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, body.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    existing_code = None
    if body.page_id:
        page = await q.get_page_by_id(pool, body.page_id)
        if page:
            existing_code = page["code"]

    context = CALLCENTER_CONTEXT + """

Your job is to generate a complete React component as JSX that the user has requested.

CRITICAL RULES:
- Return ONLY a raw JSON object — absolutely no markdown, no code fences, no preamble, no explanation, no text before or after the JSON
- Your entire response must start with { and end with } — nothing else
- JSON shape: {"code": "<jsx string>", "nav_path": "<path>", "title": "<title>"}
- nav_path uses slash notation e.g. "inquiries/my-queue" or "reports/sla"
- The code value must be a self-contained React component
- DO NOT use JSX syntax — the environment has no transpiler
- DO NOT use `export default`, `import`, `require`, or `exports`
- Use React.createElement() for all rendering
- Define the component as: function App() { ... }
- React and ReactDOM are available as globals — do not import them
- Use React.useState, React.useEffect, etc.
- Use Tailwind CSS classes for all styling
- Fetch data from the API using fetch() with absolute URLs: http://127.0.0.1:8000/callcenter/*
- Example: fetch('http://127.0.0.1:8000/callcenter/inquiries')
- Handle loading and error states
- Make it look professional and production-quality
- The component MUST be named App
- Keep code concise — avoid over-engineering, do not add unnecessary features
- Avoid deeply nested helper functions; keep the component focused on the requested feature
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

    messages.append({"role": "user", "content": body.prompt})

    async def stream():
        async with _claude.messages.stream(
            model="us.anthropic.claude-opus-4-6-v1",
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
    user = await q.create_user(pool, body.username, body.password, body.email)
    return dict(user)


@router.get("/users/{user_id}")
async def get_user(user_id: str):
    pool = await get_conjure_pool()
    user = await q.get_user_by_id(pool, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return dict(user)


@router.post("/pages")
async def create_page(body: CreatePageRequest):
    pool = await get_conjure_pool()
    page = await q.create_page(pool, body.user_id, body.title, body.nav_path, body.code)
    return dict(page)


@router.get("/users/{user_id}/pages")
async def get_pages(user_id: str):
    pool = await get_conjure_pool()
    pages = await q.get_pages_for_user(pool, user_id)
    return [dict(p) for p in pages]


@router.put("/pages/{page_id}")
async def update_page(page_id: str, body: UpdatePageRequest):
    pool = await get_conjure_pool()
    page = await q.update_page_code(pool, page_id, body.code, body.prompt)
    return dict(page)


class SetLandingPageRequest(BaseModel):
    user_id: str


@router.post("/pages/{page_id}/landing")
async def set_landing_page(page_id: str, body: SetLandingPageRequest):
    pool = await get_conjure_pool()
    user = await q.set_landing_page(pool, body.user_id, page_id)
    return dict(user)


@router.delete("/pages/{page_id}")
async def delete_page(page_id: str):
    pool = await get_conjure_pool()
    await q.delete_page(pool, page_id)
    return {"deleted": page_id}


class UpdatePageMetaRequest(BaseModel):
    title: str
    nav_path: str


@router.patch("/pages/{page_id}/meta")
async def update_page_meta(page_id: str, body: UpdatePageMetaRequest):
    pool = await get_conjure_pool()
    page = await q.update_page_meta(pool, page_id, body.title, body.nav_path)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return dict(page)


@router.get("/pages/{page_id}/versions")
async def get_versions(page_id: str):
    pool = await get_conjure_pool()
    versions = await q.get_page_versions(pool, page_id)
    return [dict(v) for v in versions]
