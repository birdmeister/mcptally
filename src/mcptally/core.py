"""Count MCP tool calls without exporting anything about the user.

The MCP Python SDK (>= 2) opens a SERVER span for every inbound message
(`mcp.server._otel.OpenTelemetryMiddleware`, following the OpenTelemetry MCP
semantic conventions). mcptally adds:

1. A middleware that puts a client label and your own dimensions on the span of
   each `tools/call`. Every value comes from a closed set you declare; anything
   else becomes `other`, and so does the name of a tool the server does not have
   (the caller chooses it). Arguments are read to classify a call, never stored.
2. An exporter that drops every span that is not a `tools/call`, and every
   attribute, event, link and status message outside the allowlist, before
   anything leaves the process.

The collector config in this repository applies the same allowlist a second
time: a bug in one layer must not become a leak.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import SpanKind, Status

if TYPE_CHECKING:  # the MCP SDK is an optional dependency
    from mcp.server.mcpserver import MCPServer

logger = logging.getLogger("mcptally")

OTHER = "other"
TOOL_CALL = "tools/call"
PREFIX = "mcptally."
CLIENT_ATTRIBUTE = PREFIX + "client"

# What the SDK puts on a tools/call span that is safe to keep. Not kept:
# jsonrpc.request.id, rpc.response.status_code, exception events and the status
# message, which can carry user input.
CORE_ATTRIBUTES = frozenset(
    {
        "mcp.method.name",
        "mcp.protocol.version",
        "gen_ai.tool.name",
        "gen_ai.operation.name",
        "error.type",
        "network.transport",
    }
)

# (marker, label): the first marker found in the User-Agent, Signature-Agent or
# clientInfo.name (lower-cased) wins. Order matters.
DEFAULT_CLIENTS: tuple[tuple[str, str], ...] = (
    # Coding agents first: their names contain those of the chat assistants
    # ("claude-code/2.1", "openai-mcp/1.0.0 (Codex)").
    ("claude-code", "claude-code"),
    ("codex", "codex"),
    ("claude", "claude"),
    ("anthropic", "claude"),
    ("chatgpt", "chatgpt"),
    ("openai", "chatgpt"),
    ("cursor", "cursor"),
    ("mistral", "mistral"),
    ("muse-personalagent", "muse"),
    ("muse.ai", "muse"),
    ("windsurf", "windsurf"),
    ("visual studio code", "vscode"),
    ("zed/", "zed"),
    ("gemini-cli", "gemini"),
    ("goose", "goose"),
    ("curl/", "script"),
    ("wget/", "script"),
    ("python-requests", "script"),
    ("python-httpx", "script"),
    ("go-http-client", "script"),
    ("node-fetch", "script"),
)

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_VALUE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
MAX_DIMENSIONS = 8
MAX_VALUES = 100

# What may appear in the local log of unknown clients. The caller chooses these
# names: no control characters or quotes, and an "@" only in front ("@org/client").
_LOGGABLE = re.compile(r"@?[A-Za-z0-9_.\-/ ]{1,64}")
MAX_UNKNOWN_CLIENTS = 100


@dataclass(frozen=True)
class ToolCall:
    """What `describe` gets to classify a call. Nothing here is exported."""

    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    client_info_name: str = ""


def _validated_dimensions(
    dimensions: Mapping[str, Iterable[str]],
) -> dict[str, frozenset[str]]:
    if len(dimensions) > MAX_DIMENSIONS:
        raise ValueError(f"at most {MAX_DIMENSIONS} dimensions")
    result: dict[str, frozenset[str]] = {}
    for name, values in dimensions.items():
        if not _NAME.match(name) or name == "client":
            raise ValueError(f"invalid dimension name {name!r}")
        allowed = frozenset(values) | {OTHER}
        if len(allowed) > MAX_VALUES:
            raise ValueError(f"dimension {name!r}: at most {MAX_VALUES} values")
        bad = [v for v in allowed if not isinstance(v, str) or not _VALUE.match(v)]
        if bad:
            raise ValueError(f"dimension {name!r}: invalid values {bad!r}")
        result[name] = allowed
    return result


class Tally:
    """Declare what you count; attach the middleware; call `start`.

    `dimensions` maps a name to its closed set of values. `describe` returns a
    value per dimension for a call; a value outside its set, an unknown
    dimension or an exception in `describe` never reaches the span.
    """

    def __init__(
        self,
        service_name: str,
        *,
        dimensions: Mapping[str, Iterable[str]] | None = None,
        describe: Callable[[ToolCall], Mapping[str, str]] | None = None,
        clients: Sequence[tuple[str, str]] = DEFAULT_CLIENTS,
    ) -> None:
        self.service_name = service_name
        self.dimensions = _validated_dimensions(dimensions or {})
        self.describe = describe
        self.clients = tuple((m.lower(), label) for m, label in clients)
        labels = {label for _, label in self.clients} | {OTHER}
        bad = [label for label in labels if not _VALUE.match(label)]
        if bad:
            raise ValueError(f"invalid client labels {bad!r}")
        self.client_labels = frozenset(labels)
        self._provider: Any = None
        self._unknown_clients: set[tuple[str, str]] = set()

    @property
    def allowed_attributes(self) -> frozenset[str]:
        return CORE_ATTRIBUTES | {CLIENT_ATTRIBUTE} | {PREFIX + name for name in self.dimensions}

    def client_label(self, call: ToolCall) -> str:
        seen = " ".join(
            (
                call.headers.get("user-agent", ""),
                call.headers.get("signature-agent", ""),
                call.client_info_name,
            )
        ).lower()
        for marker, label in self.clients:
            if marker in seen:
                return label
        if call.client_info_name.strip().lower() == "zed" and "zed" in self.client_labels:
            return "zed"
        return OTHER

    def attributes_for(self, call: ToolCall) -> dict[str, str]:
        """The attributes for one call. Never raises."""
        attrs = {CLIENT_ATTRIBUTE: self.client_label(call)}
        described: Mapping[str, str] = {}
        if self.describe is not None:
            try:
                described = self.describe(call) or {}
                if not isinstance(described, Mapping):
                    raise TypeError(
                        f"describe() returned {type(described).__name__}, not a mapping"
                    )
            except Exception:
                described = {}
                logger.warning("mcptally: describe() failed", exc_info=False)
        for name, allowed in self.dimensions.items():
            value = described.get(name, OTHER)
            attrs[PREFIX + name] = value if isinstance(value, str) and value in allowed else OTHER
        return attrs

    def attach(self, server: MCPServer[Any]) -> None:
        """Add the middleware to an MCP SDK server: `tally.attach(server)`.

        It runs inside the SDK's OpenTelemetryMiddleware, which is first in the
        list. The server is asked for its tools: a `tools/call` for any other name
        is exported as `other`, because the caller chooses that name.

        Raises TypeError for any other server, such as the standalone `fastmcp`
        package: its middleware API differs and every tool call would fail."""
        from mcp.server.mcpserver import MCPServer

        if not isinstance(server, MCPServer):
            kind = f"{type(server).__module__}.{type(server).__qualname__}"
            raise TypeError(f"mcptally attaches to mcp.server.mcpserver.MCPServer, not {kind}")

        async def tally_middleware(ctx: Any, call_next: Any) -> Any:
            if getattr(ctx, "method", None) == TOOL_CALL:
                await self._annotate(ctx, server)
            return await call_next(ctx)

        server.middleware.append(tally_middleware)

    async def _annotate(self, ctx: Any, server: MCPServer[Any]) -> None:
        span = trace.get_current_span()
        if not span.is_recording():
            return
        params = ctx.params or {}
        tool = params.get("name")
        try:
            known = tool in {t.name for t in await server.list_tools()}
        except Exception:
            logger.warning("mcptally: listing tools failed", exc_info=False)
            known = False  # fail closed: an unverified name is not exported
        if not known:
            span.set_attribute("gen_ai.tool.name", OTHER)
        try:
            request = getattr(ctx, "request", None)
            headers = getattr(request, "headers", None) or {}
            call = ToolCall(
                tool=str(tool or ""),
                arguments=params.get("arguments") or {},
                headers={k.lower(): v for k, v in headers.items()},
                client_info_name=_client_info_name(ctx),
            )
            attrs = self.attributes_for(call)
            if request is not None:
                attrs["network.transport"] = "tcp"
            span.set_attributes(attrs)
            if attrs[CLIENT_ATTRIBUTE] == OTHER:
                self._log_unknown_client(call)
        except Exception:
            logger.warning("mcptally: annotate failed", exc_info=False)

    def _log_unknown_client(self, call: ToolCall) -> None:
        """Opt-in, local log only: which marker is missing from the client rules."""
        if os.environ.get("MCPTALLY_LOG_UNKNOWN_CLIENTS", "").lower() not in ("1", "on", "true"):
            return
        # The product only: the rest of a User-Agent can hold an email address.
        product = call.headers.get("user-agent", "").strip().partition(" ")[0]
        client = (_loggable(product), _loggable(call.client_info_name))
        if client in self._unknown_clients or len(self._unknown_clients) >= MAX_UNKNOWN_CLIENTS:
            return
        self._unknown_clients.add(client)
        # A warning, because Python shows nothing lower unless logging is configured.
        logger.warning(
            'mcptally: unknown client, User-Agent "%s", clientInfo.name "%s" (first seen)', *client
        )
        if len(self._unknown_clients) == MAX_UNKNOWN_CLIENTS:
            logger.warning(
                "mcptally: %d unknown clients logged, no more will be", MAX_UNKNOWN_CLIENTS
            )

    def exporter(self, inner: SpanExporter) -> AllowlistExporter:
        return AllowlistExporter(inner, self.allowed_attributes)

    def start(
        self,
        version: str = "unknown",
        *,
        exporter: SpanExporter | None = None,
        environment: str | None = None,
    ) -> bool:
        """Install the export. Without `exporter`, needs OTEL_EXPORTER_OTLP_ENDPOINT;
        MCPTALLY=off disables it. Returns whether it is on. Never raises."""
        if self._provider is not None:
            return True
        if os.environ.get("MCPTALLY", "on").lower() == "off":
            return False
        if exporter is None and not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
            return False
        try:
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            if exporter is None:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                    OTLPSpanExporter,
                )

                exporter = OTLPSpanExporter(timeout=5)
            resource = Resource.create(
                {
                    "service.name": self.service_name,
                    "service.version": version,
                    "deployment.environment.name": environment
                    or os.environ.get("DEPLOYMENT_ENVIRONMENT", "production"),
                }
            )
            processor = BatchSpanProcessor(self.exporter(exporter))
            current = trace.get_tracer_provider()
            if isinstance(current, TracerProvider):
                # The app has its own tracing: join it. A global provider can be set
                # only once, so setting ours would silently send nothing anywhere.
                logger.info("mcptally: joining the app's tracer provider; its resource is used")
                current.add_span_processor(processor)
                self._provider = processor
                return True
            provider = TracerProvider(resource=resource)
            provider.add_span_processor(processor)
            trace.set_tracer_provider(provider)
            self._provider = provider
            return True
        except Exception:
            logger.warning("mcptally: start failed", exc_info=False)
            return False

    def stop(self) -> None:
        """Flush and stop our export. Never shuts down an app's own provider."""
        if self._provider is not None:
            try:
                self._provider.shutdown()
            except Exception:
                logger.warning("mcptally: stop failed", exc_info=False)
            self._provider = None


def _client_info_name(ctx: Any) -> str:
    try:
        params = ctx.session.client_params
        return str(params.client_info.name) if params else ""
    except Exception:
        return ""


def _loggable(name: str) -> str:
    """The name, or "?" if it is not safe to log."""
    return name if not name or _LOGGABLE.fullmatch(name) else "?"


def redact(span: ReadableSpan, allowed: frozenset[str]) -> ReadableSpan | None:
    """A copy of a tools/call SERVER span with only allowed attributes; `None`
    for anything else. Events, links and the status message are dropped."""
    attrs = {k: v for k, v in (span.attributes or {}).items() if k in allowed}
    if attrs.get("mcp.method.name") != TOOL_CALL or span.kind != SpanKind.SERVER:
        return None
    tool = attrs.get("gen_ai.tool.name")
    return ReadableSpan(
        name=f"{TOOL_CALL} {tool}" if tool else TOOL_CALL,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attrs,
        events=(),
        links=(),
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class AllowlistExporter(SpanExporter):
    """Wraps a SpanExporter: what `redact` refuses never leaves the process.
    An export failure never reaches the server."""

    def __init__(self, inner: SpanExporter, allowed: frozenset[str]) -> None:
        self._inner = inner
        self._allowed = allowed

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        clean = [s for s in (redact(s, self._allowed) for s in spans) if s is not None]
        if not clean:
            return SpanExportResult.SUCCESS
        try:
            return self._inner.export(clean)
        except Exception:
            logger.warning("mcptally: export failed", exc_info=False)
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)
