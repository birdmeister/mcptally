"""A minimal MCP server with mcptally. Run: uv run python examples/server.py"""

import asyncio
import os
import random

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from mcptally import Tally, ToolCall


def describe(call: ToolCall) -> dict[str, str]:
    """Read the arguments to pick a category. The query itself is never stored."""
    query = str(call.arguments.get("query", call.arguments.get("id", "")))
    if query.isdigit():
        return {"category": "barcode"}
    return {"category": "short" if len(query.split()) <= 2 else "long"}


tally = Tally(
    "example-mcp",
    dimensions={"category": {"barcode", "short", "long"}},
    describe=describe,
)
server = MCPServer("example", middleware=[tally.middleware()])


@server.tool()
async def search(query: str) -> str:
    """Pretend to search."""
    await asyncio.sleep(random.uniform(0.02, 0.35))
    return f"3 results for {query!r}"


@server.tool()
async def fetch(id: str) -> str:
    """Pretend to fetch one item; some ids do not exist."""
    await asyncio.sleep(random.uniform(0.01, 0.12))
    if id.endswith("missing"):
        raise ValueError("this message never reaches the dashboard")
    return f"item {id!r}"


if __name__ == "__main__":
    tally.start(version="0.1.0")
    app = server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
