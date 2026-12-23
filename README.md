# mcptally

[![PyPI](https://img.shields.io/pypi/v/mcptally)](https://pypi.org/project/mcptally/)
[![Python](https://img.shields.io/pypi/pyversions/mcptally)](https://pypi.org/project/mcptally/)
[![CI](https://github.com/birdmeister/mcptally/actions/workflows/ci.yml/badge.svg)](https://github.com/birdmeister/mcptally/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Privacy-first usage metrics for MCP servers, on OpenTelemetry, Prometheus and Grafana.

mcptally counts the tool calls of your [MCP](https://modelcontextprotocol.io) server: per tool,
per client (Claude, ChatGPT, Cursor, scripts, ...) and per dimension you declare yourself, with
error rates and latency. It never exports arguments, results, error messages, IP addresses or
user agents.

It is a thin layer over what you may already run: the MCP Python SDK emits an OpenTelemetry span
per message, mcptally labels and filters those spans, an OpenTelemetry Collector turns them into
Prometheus metrics, and a Grafana dashboard shows them. No new database, no SaaS.

![The mcptally Grafana dashboard: calls, errors, latency and clients per tool](https://raw.githubusercontent.com/birdmeister/mcptally/main/docs/dashboard.png)

*The dashboard in [`dashboards/mcptally.json`](dashboards/mcptally.json), fed by
[`examples/server.py`](examples/server.py) with generated traffic from
[`examples/client.py`](examples/client.py).*

## Why

- **Know who uses your server.** A stateless HTTP server rarely sees the `initialize` handshake in
  the same request as the tool call, so mcptally reads the client from the `User-Agent` and
  `Signature-Agent` headers too.
- **Know what is asked, without storing it.** You classify a call into a closed set of
  categories. The arguments are read to classify, never exported.
- **Two layers of allowlisting.** The exporter in your process drops everything outside the
  allowlist; the collector config does it again. A bug in one layer is not a leak.

## Why not just export the SDK's spans?

The MCP SDK's spans are a good start, but exporting them as they are sends more than usage:
the exception message in the span status and the exception event (which can contain what the
user typed), the JSON-RPC request id, and the tool name exactly as the caller wrote it, even
for a tool that does not exist. mcptally keeps the counts and drops the rest: only `tools/call`
spans, only allowlisted attributes, and every value from a closed set. If all you want to know
is who calls which tool, how often, how fast and how often it fails, that is all you need to
export.

## Quick start

Requires the MCP Python SDK 2.3 or later (`mcp.server.mcpserver.MCPServer`) and an HTTP
transport.

```bash
pip install "mcptally[mcp]"
```

```python
from mcp.server.mcpserver import MCPServer
from mcptally import Tally, ToolCall


def describe(call: ToolCall) -> dict[str, str]:
    query = str(call.arguments.get("query", ""))
    return {"category": "barcode" if query.isdigit() else "text"}


tally = Tally(
    "my-mcp-server",
    dimensions={"category": {"barcode", "text"}},
    describe=describe,
)
server = MCPServer("my-server")
tally.attach(server)

# ... your tools ...

tally.start(version="1.4.0")  # needs OTEL_EXPORTER_OTLP_ENDPOINT, e.g. http://otel-collector:4318
```

Then run the collector with [`collector/config.yml`](collector/config.yml), let Prometheus scrape
it on port 8889, and import [`dashboards/mcptally.json`](dashboards/mcptally.json) into Grafana,
or import dashboard ID `26208` from
[grafana.com](https://grafana.com/grafana/dashboards/26208-mcp-usage-mcptally/).
([`grafana-com/mcptally.json`](grafana-com/mcptally.json) is the grafana.com variant;
`scripts/make_grafana_com_dashboard.py` regenerates it.)

### Try it locally

```bash
docker compose -f examples/docker-compose.yml up -d
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 uv run python examples/server.py
uv run python examples/client.py 15   # 15 minutes of generated traffic, as different clients
```

Open Grafana on <http://localhost:3000> and pick the dashboard "MCP usage (mcptally)". Metrics
appear after about 30 seconds. `examples/client.py` without an argument sends a single call.

### Alerts

[`examples/alerts.yml`](examples/alerts.yml) has example Prometheus rules: error rate, p95
latency and a missing collector. The first two only fire above a minimum number of calls in
the window, because a percentage over a handful of calls is not a percentage. They have unit
tests with `promtool` (`tests/alerts_test.yml`).

## What is exported

Only `tools/call` server spans, and on them only:

| Attribute | Source |
| --- | --- |
| `mcp.method.name`, `mcp.protocol.version`, `gen_ai.operation.name` | MCP SDK |
| `gen_ai.tool.name` | MCP SDK: the name of a tool your server has, else `other` (the caller chooses the name, so an unknown one is never exported) |
| `error.type` | MCP SDK: `tool_error`, a JSON-RPC code or an exception type, never its message |
| `network.transport` | mcptally |
| `mcptally.client` | mcptally: a label from the client rules, else `other` |
| `mcptally.<dimension>` | your `describe()`, a value from the declared set, else `other` |

Resource attributes: `service.name`, `service.version`, `deployment.environment.name`.

Never exported: arguments, results, error messages, exception events, IP addresses, user agents,
session ids, JSON-RPC request ids, and spans of other methods (`initialize`, `tools/list`, ...).

Declarations are bounded to keep metrics cheap: at most 8 dimensions of at most 100 values each,
values of letters, digits, `_`, `.` and `-`.

## Configuration

| Setting | Effect |
| --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Where spans go (OTLP over HTTP). Without it, `start()` does nothing |
| `MCPTALLY=off` | Disable export |
| `MCPTALLY_LOG_UNKNOWN_CLIENTS=1` | Log the names of clients counted as `other`, see [below](#which-clients-are-other). Default off |
| `DEPLOYMENT_ENVIRONMENT` | `deployment.environment.name`, default `production` |
| `Tally(clients=...)` | Your own `(marker, label)` rules; the first marker found in the User-Agent, Signature-Agent or clientInfo name wins |

`start()` joining an existing tracer provider uses that provider's resource, so `service_name`,
`version` and `environment` are then ignored.

A new dimension also needs a line under `connectors.span_metrics.dimensions` in the collector
config, or it will not become a Prometheus label.

`start()` installs a global tracer provider, or, if your application already set an SDK tracer
provider, adds its exporter to that one. `stop()` flushes mcptally's export and never shuts down
your own provider.

### Which clients are `other`?

With `MCPTALLY_LOG_UNKNOWN_CLIENTS=1`, mcptally logs the name of each client that no rule
matches, so you know which marker to add:

```
mcptally: unknown client, User-Agent "my-agent/1.0", clientInfo.name "my-agent" (first seen)
```

This goes to the `mcptally` logger only, never to the span or the metrics, and only while export
is on. Each client is logged once per process, up to 100. Of the User-Agent only the first part is
logged, and a name longer than 64 characters or with unusual characters is logged as `?`.

**It writes text chosen by the caller to your own logs.** Even a short name can identify a person
or a project, and if you ship your logs elsewhere, it goes with them. Turn it on to find a
marker, then turn it off again.

## Running it in production

- **The collector's OTLP receiver has no authentication.** Anyone who can reach port 4318 can
  inject spans, and so metrics. Keep it on a private network, put it behind a reverse proxy
  with TLS, or add an auth extension (for example `bearertokenauth`) and send the header from
  the app with `OTEL_EXPORTER_OTLP_HEADERS`.
- **`examples/docker-compose.yml` is for trying it out.** Its ports are bound to `127.0.0.1`
  and Grafana runs with anonymous Admin. Do not expose it as is.
- **`mcptally.client` is a statistic, not an identity.** It comes from the User-Agent, which
  the client chooses. Do not base access decisions on it.

## Limits

- Python SDK only, version 2.3 or later: `MCPServer` from the `mcp` package. The standalone
  `fastmcp` package has its own middleware API and is not supported; `attach()` raises
  `TypeError` for it. The SDK marks its middleware API as provisional, so a
  minor SDK release may need a mcptally update.
- Telemetry never breaks a call: a failing `describe()`, exporter or collector costs the metric,
  not the request. Export runs in a background thread.
- History is as long as your Prometheus retention.

## Development

```bash
uv sync
uv run pytest        # the collector and alert tests need Docker, and are skipped without it
uv run ruff check . && uv run ruff format --check .
```

## Contributing

Issues and pull requests are welcome (in English), especially client markers for MCP clients that are not
in `DEFAULT_CLIENTS` yet and reports from setups other than the example. See
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Used by

See [`USERS.md`](USERS.md). Using it? Add yourself with a pull request.

## License

MIT
