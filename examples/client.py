"""Send generated traffic to the example server, as different clients.

Run: uv run python examples/client.py [minutes]   (default: 1 call burst, then done)
With minutes, it keeps sending with a slow wave in the rate, so the dashboard has
something to show. The tool arguments are made up.
"""

import asyncio
import math
import random
import sys
import time

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

URL = "http://localhost:8000/mcp"
CLIENTS = [  # (User-Agent, weight)
    ("Claude-User/1.0", 45),
    ("openai-mcp/1.0.0", 30),
    ("Cursor/1.2", 12),
    ("python-httpx/0.28", 8),
    ("SomethingNew/0.3", 5),
]
QUERIES = [
    "milk",
    "8711200432394",
    "cheapest oat milk this week",
    "bread",
    "5449000000996",
    "organic eggs free range",
    "tea",
]


async def one_call(user_agent: str) -> None:
    http = httpx2.AsyncClient(headers={"user-agent": user_agent})
    async with Client(streamable_http_client(URL, http_client=http)) as client:
        if random.random() < 0.3:
            missing = "-missing" if random.random() < 0.12 else ""
            await client.call_tool("fetch", {"id": f"item-{random.randint(1, 99)}{missing}"})
        else:
            await client.call_tool("search", {"query": random.choice(QUERIES)})


async def main(minutes: float) -> None:
    agents = [ua for ua, _ in CLIENTS]
    weights = [w for _, w in CLIENTS]
    start = time.monotonic()
    sent = 0
    while True:
        elapsed = time.monotonic() - start
        if minutes and elapsed > minutes * 60:
            break
        # A slow wave between ~0.5 and ~4 calls per second.
        rate = 2.25 + 1.75 * math.sin(elapsed / 90)
        await one_call(random.choices(agents, weights)[0])
        sent += 1
        if not minutes:
            break
        await asyncio.sleep(max(0.05, random.expovariate(rate)))
    print(f"sent {sent} tool calls")


asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 0))
