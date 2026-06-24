"""Tiny MCP client that exercises the volcano server's full surface.

Run the server first in one terminal:
    poetry run python mcp-servers/volcano/server.py

Then run this client in another:
    poetry run python mcp-servers/volcano/client_demo.py

This is the same protocol Conjure will speak as a client. The connection
lifecycle here (open transport → open session → initialize → discover →
call) is exactly what the Conjure MCP data connection type will do.
"""

from __future__ import annotations

import asyncio
import json

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


SERVER_URL = "http://127.0.0.1:8901/mcp"


def banner(title: str) -> None:
    print(f"\n{'=' * 8} {title} {'=' * (60 - len(title))}")


async def main() -> None:
    # streamablehttp_client opens the HTTP+SSE transport. It yields a (read,
    # write, _) tuple — two async streams the ClientSession uses to push and
    # pull JSON-RPC messages. The third value is a get_session_id callable
    # used by some Streamable HTTP features; we don't need it here.
    async with streamablehttp_client(SERVER_URL) as (read, write, _):
        # ClientSession is the JSON-RPC layer on top of the transport. It
        # frames requests, matches responses, and exposes typed methods like
        # list_tools, call_tool, read_resource, get_prompt.
        async with ClientSession(read, write) as session:

            # The MCP handshake: client and server exchange protocol version
            # and capability advertisements. Nothing else can happen until
            # this completes. This is the moment we discover *what kind* of
            # server we connected to.
            init = await session.initialize()
            banner("Handshake")
            print(f"Server name:     {init.serverInfo.name}")
            print(f"Server version:  {init.serverInfo.version}")
            print(f"Protocol:        {init.protocolVersion}")
            print(f"Capabilities:    {init.capabilities.model_dump(exclude_none=True)}")

            # ----- Discovery (this is the "introspection" step for Conjure) -----

            banner("Tools (model-callable functions)")
            tools = await session.list_tools()
            for t in tools.tools:
                print(f"  • {t.name}({', '.join(t.inputSchema.get('properties', {}).keys())})")
                print(f"      {t.description.splitlines()[0] if t.description else ''}")

            banner("Resources (app-selectable context)")
            resources = await session.list_resources()
            for r in resources.resources:
                print(f"  • {r.uri}  — {r.name}")

            # Templated resources (URIs with {placeholders}) are listed
            # separately from concrete resources. Our region essay is one.
            templates = await session.list_resource_templates()
            for tmpl in templates.resourceTemplates:
                print(f"  • {tmpl.uriTemplate}  — {tmpl.name} (templated)")

            banner("Prompts (user-invoked templates)")
            prompts = await session.list_prompts()
            for p in prompts.prompts:
                args = ", ".join(a.name for a in (p.arguments or []))
                print(f"  • {p.name}({args})")
                print(f"      {p.description or ''}")

            # ----- Calling each primitive ---------------------------------------

            banner("call_tool: lookup_term('VEI')")
            result = await session.call_tool("lookup_term", {"term": "VEI"})
            # Tool results are a list of content blocks (text, image, etc.).
            # For text tools the first block's .text is the answer.
            print(result.content[0].text)

            banner("call_tool: search_volcanoes(region='ring_of_fire', min_vei=5)")
            result = await session.call_tool(
                "search_volcanoes",
                {"region": "ring_of_fire", "min_vei": 5},
            )
            # Our search tool returns a list[dict]; the SDK serializes that
            # as JSON in a text block. Parse it back for pretty printing.
            print(json.dumps(json.loads(result.content[0].text), indent=2))

            banner("read_resource: volcano://reference/vei-scale")
            res = await session.read_resource("volcano://reference/vei-scale")
            # Resource reads return a list of contents (one resource can
            # have multiple parts, e.g. text + image). Show the first.
            print(res.contents[0].text[:400] + "\n...")

            banner("read_resource: volcano://region/east_african_rift  (templated)")
            res = await session.read_resource("volcano://region/east_african_rift")
            print(res.contents[0].text[:400] + "\n...")

            banner("get_prompt: explain_volcano(name='Kilauea')")
            pr = await session.get_prompt("explain_volcano", {"name": "Kilauea"})
            # A prompt result is a list of messages ready to seed a
            # conversation. The client (or the LLM host) would feed these
            # straight into the next model call.
            for msg in pr.messages:
                print(f"[{msg.role}] {msg.content.text}")


if __name__ == "__main__":
    asyncio.run(main())
