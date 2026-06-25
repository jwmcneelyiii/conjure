"""Runtime handler for MCP data connections.

Opens a Streamable HTTP MCP session, calls the requested tool or reads
the requested resource, parses the response into JSON-or-text, and
returns a dict the caller can serialize. Permission enforcement is the
caller's responsibility (the /data/mcp invoke route checks before calling).
"""

from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def _headers(config: dict) -> dict:
    headers = {}
    token = config.get("auth_token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _extract_text(block) -> str | None:
    """Pull the .text out of an MCP content block; None if not text-shaped."""
    text = getattr(block, "text", None)
    if isinstance(text, str):
        return text
    return None


def _maybe_parse_json(text: str) -> Any:
    """Tools that return structured data serialize JSON inside text content
    blocks. Try to parse; fall back to the original string."""
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


async def call_tool(config: dict, tool_name: str, inputs: dict | None) -> dict:
    """Open an MCP session and invoke a tool. Returns:
      {"result": <native Python value>, "is_error": bool}

    Prefers `structuredContent` (MCP's official structured output channel —
    FastMCP wraps the return as {"result": ...}). Falls back to text content
    blocks: a single block becomes the result (JSON-parsed if possible);
    multiple blocks become a list of parsed values.
    """
    async with streamablehttp_client(config["url"], headers=_headers(config)) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, inputs or {})

    is_error = bool(getattr(result, "isError", False))

    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and "result" in structured:
        return {"result": structured["result"], "is_error": is_error}
    if structured is not None:
        return {"result": structured, "is_error": is_error}

    if not result.content:
        return {"result": None, "is_error": is_error}
    texts = [t for t in (_extract_text(c) for c in result.content) if t is not None]
    if not texts:
        return {"result": None, "is_error": is_error}
    if len(texts) == 1:
        return {"result": _maybe_parse_json(texts[0]), "is_error": is_error}
    return {"result": [_maybe_parse_json(t) for t in texts], "is_error": is_error}


async def read_resource(config: dict, uri: str) -> dict:
    """Open an MCP session and read a resource. Resources are typically
    text/markdown content, so we return raw text plus the mime hint."""
    async with streamablehttp_client(config["url"], headers=_headers(config)) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.read_resource(uri)

    if not result.contents:
        return {"content": None, "mime_type": None}

    first = result.contents[0]
    return {
        "content": _extract_text(first),
        "mime_type": getattr(first, "mimeType", None) or "",
    }
