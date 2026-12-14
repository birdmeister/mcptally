"""Send a few tool calls to the example server. Run: uv run python examples/client.py"""

import asyncio

from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    async with Client(streamable_http_client("http://localhost:8000/mcp")) as client:
        for query in ["milk", "8711200432394", "cheapest oat milk this week", "bread"]:
            await client.call_tool("search", {"query": query})
        await client.call_tool("fail", {"query": "anything"})
    print("sent 5 tool calls")


asyncio.run(main())
