# Changelog

## Unreleased

- Claude Code gets its own client label, `claude-code`, and Codex behind OpenAI's connector
  (`openai-mcp/1.0.0 (Codex)`) is counted as `codex` (#33). Your series move: part of `claude`
  becomes `claude-code` and part of `chatgpt` becomes `codex`. Servers that pass their own
  `clients` are not affected.
- `MCPTALLY_LOG_UNKNOWN_CLIENTS=1` logs the names of clients counted as `other`, so you know which
  marker to add (#36). Off by default, and only to your own log: nothing is added to what is
  exported.

## 0.3.0

- Recognise Windsurf, VS Code, Zed, Gemini CLI and Goose MCP client markers.

## 0.2.1

- `Tally.attach()` raises `TypeError` for a server that is not the SDK's `MCPServer`. With the
  standalone `fastmcp` package it used to attach silently and then fail every tool call.

## 0.2.0

- Two more client markers in `DEFAULT_CLIENTS`: `mistral` (Mistral's connector client sends
  `MistralAI-MCPClient/1.0`) and `codex` (`codex-mcp-client/<version>`). Both were seen in the
  logs of a production server; without them they were exported as `other`.
- **Security:** the tool name is chosen by the caller and was exported as sent, so a call to a
  tool the server does not have could put arbitrary text in the telemetry and create unbounded
  metric series (#10). A name that is not one of the server's tools is now exported as `other`.
- A non-string value (or a non-mapping result) from `describe()` becomes `other` for that
  dimension; it no longer drops `mcptally.client` and the other dimensions of the call (#11).
- Collector: `transform/allowlist` uses `error_mode: propagate`, so a failing statement drops the
  batch visibly instead of passing spans on unfiltered.
- `mcp>=2.3,<3`: the SDK's middleware API is provisional.
- README: securing the collector and the example stack, and the limits of the client label (#12).
- **Breaking:** `Tally.middleware()` is replaced by `tally.attach(server)`, which needs the
  server to know its tools. Replace `MCPServer(..., middleware=[tally.middleware()])` with
  `server = MCPServer(...)` and `tally.attach(server)`.

## 0.1.4

- `mcptally.__version__` reported 0.1.2 in 0.1.3; it now matches the package version, and a
  test keeps the two equal.

## 0.1.3

- PyPI classifiers for the supported Python versions, the licence and `py.typed`, so the
  "Python" badge in the README shows the versions.
- `CONTRIBUTING.md` and issue templates.

## 0.1.2

- README: dashboard screenshot, badges, example alert rules and a list of users (`USERS.md`).
- Example alert rules (`examples/alerts.yml`) with promtool unit tests. They only fire above
  a minimum number of calls in the window.
- Collector config and docs use the connector name `span_metrics` (the alias `spanmetrics`
  is deprecated and logged a warning). The metrics are identical.
- A dashboard in the format grafana.com accepts (`grafana-com/mcptally.json`).
- CI runs the tests against the newest dependencies once a week; Dependabot, `SECURITY.md`.
- Project links on PyPI.

## 0.1.1

- Ship `py.typed` and type `Tally.middleware()` as the SDK's `ServerMiddleware`, so type
  checkers accept `MCPServer(middleware=[tally.middleware()])`.

## 0.1.0

- First release: `Tally` middleware and allowlist exporter for the MCP Python SDK, an
  OpenTelemetry Collector config with a second allowlist layer, a Grafana dashboard and a
  local example stack.
