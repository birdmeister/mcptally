"""What leaves the process, and what never does.

The spans come from a REAL tool call through the MCP SDK client and the
streamable HTTP transport, not from a hand-made span: the redaction has to hold
around what the SDK middleware actually produces.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx2
import pytest
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, Status, StatusCode

from mcptally import OTHER, Tally, ToolCall
from mcptally.core import CLIENT_ATTRIBUTE, MAX_UNKNOWN_CLIENTS, TOOL_CALL, redact

SECRET = "VERYSECRETSEARCHTERM"


def describe(call: ToolCall) -> dict[str, str]:
    query = str(call.arguments.get("query", ""))
    return {
        "category": "barcode" if query.isdigit() else "text",
        "region": "eu",
    }


TALLY = Tally(
    "test-server",
    dimensions={"category": {"barcode", "text"}, "region": {"eu", "us"}},
    describe=describe,
)


def _server(tally: Tally = TALLY) -> MCPServer:
    server = MCPServer("test")
    tally.attach(server)

    @server.tool()
    def search(query: str) -> str:
        return f"results for {query}"

    @server.tool()
    def broken(query: str) -> str:
        raise ValueError(f"cannot handle {query}")

    return server


async def _call(
    tool: str, args: dict[str, Any], *, user_agent: str = "pytest", tally: Tally = TALLY
) -> Any:
    server = _server(tally)
    app = server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    http = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="https://mcp.example.com",
        headers={"user-agent": user_agent},
    )
    async with server.session_manager.run():
        transport = streamable_http_client("https://mcp.example.com/mcp", http_client=http)
        async with Client(transport) as client:
            if tool == "__list__":
                return await client.list_tools()
            return await client.call_tool(tool, args)


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    """Everything that would leave the process, after the allowlist."""
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(TALLY.exporter(memory)))
    # Not the global provider: that can be set only once per process.
    monkeypatch.setattr("mcp.shared._otel._tracer", provider.get_tracer("mcp-python-sdk"))
    return memory


def _everything_in(span: ReadableSpan) -> str:
    return json.dumps(
        [
            span.name,
            dict(span.attributes or {}),
            [(e.name, dict(e.attributes or {})) for e in span.events],
            span.status.description,
            str(span.resource.attributes),
        ],
        default=str,
    )


class TestARealCall:
    async def test_only_the_allowlist_and_never_an_argument(
        self, spans: InMemorySpanExporter
    ) -> None:
        await _call("search", {"query": SECRET})
        [span] = spans.get_finished_spans()
        assert set(span.attributes) <= TALLY.allowed_attributes
        assert SECRET not in _everything_in(span)
        assert not span.events

    async def test_the_attributes(self, spans: InMemorySpanExporter) -> None:
        await _call("search", {"query": "8711200432394"}, user_agent="Claude-User")
        [span] = spans.get_finished_spans()
        attrs = span.attributes
        assert span.name == "tools/call search"
        assert attrs["gen_ai.tool.name"] == "search"
        assert attrs["gen_ai.operation.name"] == "execute_tool"
        assert attrs["network.transport"] == "tcp"
        assert attrs[CLIENT_ATTRIBUTE] == "claude"
        assert attrs["mcptally.category"] == "barcode"
        assert attrs["mcptally.region"] == "eu"
        assert "mcp.protocol.version" in attrs

    async def test_an_unknown_tool_name_is_other_and_never_exported(
        self, spans: InMemorySpanExporter
    ) -> None:
        hostile = f"{SECRET} jan@example.com"
        result = await _call(hostile, {"query": "x"})
        assert result.is_error
        [span] = spans.get_finished_spans()
        assert span.name == "tools/call other"
        assert span.attributes["gen_ai.tool.name"] == OTHER
        assert hostile not in _everything_in(span)
        assert SECRET not in _everything_in(span)

    async def test_a_failing_tool_lookup_fails_closed(
        self, spans: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = MCPServer.list_tools

        async def boom(self: MCPServer) -> Any:
            # Only the middleware's lookup, inside a tools/call span, fails.
            span = trace.get_current_span()
            if getattr(span, "name", "").startswith(TOOL_CALL):
                raise RuntimeError("no tools for you")
            return await real(self)

        monkeypatch.setattr(MCPServer, "list_tools", boom)
        await _call("search", {"query": "x"})
        [span] = spans.get_finished_spans()
        assert span.attributes["gen_ai.tool.name"] == OTHER

    async def test_an_unknown_client_is_other(self, spans: InMemorySpanExporter) -> None:
        await _call("search", {"query": "milk"}, user_agent="SomethingNew/1.0")
        [span] = spans.get_finished_spans()
        assert span.attributes[CLIENT_ATTRIBUTE] == OTHER

    @pytest.mark.parametrize(
        ("user_agent", "label"),
        [
            ("MistralAI-MCPClient/1.0", "mistral"),
            ("codex-mcp-client/0.177.4", "codex"),
        ],
    )
    async def test_a_known_client_gets_its_own_label(
        self, spans: InMemorySpanExporter, user_agent: str, label: str
    ) -> None:
        await _call("search", {"query": "milk"}, user_agent=user_agent)
        [span] = spans.get_finished_spans()
        assert span.attributes[CLIENT_ATTRIBUTE] == label

    async def test_an_exception_keeps_its_type_not_its_message(
        self, spans: InMemorySpanExporter
    ) -> None:
        result = await _call("broken", {"query": SECRET})
        assert result.is_error
        [span] = spans.get_finished_spans()
        assert span.status.status_code == StatusCode.ERROR
        assert span.status.description is None
        assert "error.type" in span.attributes
        assert SECRET not in _everything_in(span)

    async def test_listing_tools_is_not_usage(self, spans: InMemorySpanExporter) -> None:
        await _call("__list__", {})
        assert spans.get_finished_spans() == ()


class TestClosedSets:
    @pytest.mark.parametrize(
        ("user_agent", "label"),
        [
            ("Windsurf/1.0", "windsurf"),
            ("Zed/0.180.0", "zed"),
            ("goose/1.0", "goose"),
            ("optimized-client", OTHER),
            ("authorized", OTHER),
        ],
    )
    def test_recognises_more_mcp_clients_from_headers(self, user_agent: str, label: str) -> None:
        call = ToolCall("search", headers={"user-agent": user_agent})
        assert TALLY.client_label(call) == label

    @pytest.mark.parametrize(
        ("user_agent", "label"),
        [
            ("Claude-User", "claude"),
            ("claude-code/2.1.353 (sdk-cli)", "claude-code"),
            ("claude-code/2.1.346 (claude-vscode, agent-sdk/0.3.346)", "claude-code"),
            ("openai-mcp/1.0.0", "chatgpt"),
            ("openai-mcp/1.0.0 (Codex)", "codex"),
            ("codex-mcp-client/0.179.0", "codex"),
        ],
    )
    def test_a_coding_agent_is_not_the_chat_assistant(self, user_agent: str, label: str) -> None:
        call = ToolCall("search", headers={"user-agent": user_agent})
        assert TALLY.client_label(call) == label

    @pytest.mark.parametrize(
        ("client_info_name", "label"),
        [
            ("windsurf-client", "windsurf"),
            ("Visual Studio Code", "vscode"),
            ("Zed", "zed"),
            ("gemini-cli-mcp-client", "gemini"),
            ("goose", "goose"),
            ("zed-optimizer", OTHER),
        ],
    )
    def test_recognises_more_mcp_clients_from_client_info(
        self, client_info_name: str, label: str
    ) -> None:
        call = ToolCall("search", client_info_name=client_info_name)
        assert TALLY.client_label(call) == label

    def test_a_value_outside_its_set_becomes_other(self) -> None:
        tally = Tally(
            "s",
            dimensions={"category": {"a"}},
            describe=lambda call: {"category": call.arguments["query"]},
        )
        attrs = tally.attributes_for(ToolCall("search", {"query": SECRET}))
        assert attrs["mcptally.category"] == OTHER

    def test_an_undeclared_dimension_never_reaches_the_span(self) -> None:
        tally = Tally("s", describe=lambda call: {"leak": SECRET})
        assert tally.attributes_for(ToolCall("search")) == {CLIENT_ATTRIBUTE: OTHER}

    def test_a_failing_describe_costs_the_dimensions_not_the_call(self) -> None:
        def boom(call: ToolCall) -> dict[str, str]:
            raise RuntimeError(SECRET)

        tally = Tally("s", dimensions={"category": {"a"}}, describe=boom)
        assert tally.attributes_for(ToolCall("search"))["mcptally.category"] == OTHER

    def test_a_non_string_value_becomes_other(self) -> None:
        tally = Tally("s", dimensions={"n": {"1"}}, describe=lambda call: {"n": 1})
        assert tally.attributes_for(ToolCall("search"))["mcptally.n"] == OTHER

    def test_an_unhashable_value_becomes_other_and_keeps_the_rest(self) -> None:
        tally = Tally(
            "s", dimensions={"n": {"a"}, "m": {"b"}}, describe=lambda c: {"n": ["a"], "m": "b"}
        )
        attrs = tally.attributes_for(ToolCall("search"))
        assert attrs["mcptally.n"] == OTHER
        assert attrs["mcptally.m"] == "b"
        assert CLIENT_ATTRIBUTE in attrs

    def test_describe_returning_a_non_mapping_becomes_other(self) -> None:
        tally = Tally("s", dimensions={"n": {"a"}}, describe=lambda call: ["a"])  # type: ignore[arg-type,return-value]
        assert tally.attributes_for(ToolCall("search"))["mcptally.n"] == OTHER

    @pytest.mark.parametrize(
        "dimensions",
        [
            {"Bad Name": {"a"}},
            {"client": {"a"}},
            {"ok": {"has space"}},
            {"ok": {str(i) for i in range(200)}},
            {f"d{i}": {"a"} for i in range(9)},
        ],
    )
    def test_declarations_are_bounded(self, dimensions: dict[str, set[str]]) -> None:
        with pytest.raises(ValueError):
            Tally("s", dimensions=dimensions)


def _raw_span(attributes: dict[str, Any], kind: SpanKind = SpanKind.SERVER) -> ReadableSpan:
    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(memory))
    with provider.get_tracer("t").start_as_current_span("tools/call search", kind=kind) as span:
        span.set_attributes(attributes)
        span.add_event("exception", {"exception.message": SECRET})
        span.set_status(Status(StatusCode.ERROR, SECRET))
    [raw] = memory.get_finished_spans()
    return raw


class TestUnknownClientLog:
    @pytest.fixture
    def on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MCPTALLY_LOG_UNKNOWN_CLIENTS", "1")

    @staticmethod
    def _log(tally: Tally, user_agent: str = "", client_info_name: str = "") -> None:
        tally._log_unknown_client(
            ToolCall("search", {}, {"user-agent": user_agent}, client_info_name)
        )

    async def test_off_by_default(
        self,
        spans: InMemorySpanExporter,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("MCPTALLY_LOG_UNKNOWN_CLIENTS", raising=False)
        await _call("search", {"query": "x"}, user_agent="my-agent/1.0", tally=Tally("s"))
        assert spans.get_finished_spans()
        assert "my-agent" not in caplog.text

    async def test_a_real_call_is_logged_once_and_not_exported(
        self, spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture, on: None
    ) -> None:
        tally = Tally("s")
        for _ in range(2):
            await _call(
                "search",
                {"query": SECRET},
                user_agent="my-agent/1.0 (jan@example.com)",
                tally=tally,
            )
        [message] = [m for m in caplog.messages if "unknown client" in m]
        assert 'User-Agent "my-agent/1.0"' in message
        assert "jan" not in caplog.text
        assert SECRET not in message
        exported = spans.get_finished_spans()
        assert len(exported) == 2
        assert all("my-agent" not in _everything_in(span) for span in exported)

    async def test_a_known_client_is_not_logged(
        self, spans: InMemorySpanExporter, caplog: pytest.LogCaptureFixture, on: None
    ) -> None:
        await _call("search", {"query": "x"}, user_agent="Claude-User/1.0", tally=Tally("s"))
        assert spans.get_finished_spans()
        assert "unknown client" not in caplog.text

    @pytest.mark.parametrize(
        ("name", "logged"),
        [
            ("My Agent", "My Agent"),
            ("@org/client", "@org/client"),
            ("", ""),
            ("jan@example.com", "?"),
            ("a\nFAKE LOG LINE", "?"),
            ("a\n", "?"),
            ('a" (first seen)', "?"),
            ("\x1b[31mred", "?"),
            ("x" * 65, "?"),
        ],
    )
    def test_a_name_is_logged_only_if_it_is_safe(
        self, caplog: pytest.LogCaptureFixture, on: None, name: str, logged: str
    ) -> None:
        self._log(Tally("s"), "agent/1", name)
        assert caplog.messages == [
            f'mcptally: unknown client, User-Agent "agent/1", clientInfo.name "{logged}" '
            "(first seen)"
        ]

    def test_a_client_that_rotates_its_name_cannot_flood_the_log(
        self, caplog: pytest.LogCaptureFixture, on: None
    ) -> None:
        tally = Tally("s")
        for i in range(MAX_UNKNOWN_CLIENTS + 50):
            self._log(tally, f"agent-{i}/1")
        assert len(caplog.messages) == MAX_UNKNOWN_CLIENTS + 1
        assert "no more" in caplog.messages[-1]


class TestRedaction:
    LEAKS = {
        "mcp.method.name": "tools/call",
        "gen_ai.tool.name": "search",
        "tool.arguments": SECRET,
        "client.address": "203.0.113.9",
        "user_agent.original": "Mozilla/5.0",
        "mcp.session.id": "abc",
        "jsonrpc.request.id": "7",
        "mcptally.undeclared": SECRET,
    }

    def test_a_leaked_attribute_does_not_get_through(self) -> None:
        clean = redact(_raw_span(self.LEAKS), TALLY.allowed_attributes)
        assert clean is not None
        assert set(clean.attributes) == {"mcp.method.name", "gen_ai.tool.name"}
        assert SECRET not in _everything_in(clean)

    def test_anything_but_a_tools_call_server_span_is_dropped(self) -> None:
        allowed = TALLY.allowed_attributes
        assert redact(_raw_span({"mcp.method.name": "initialize"}), allowed) is None
        client_span = _raw_span({"mcp.method.name": "tools/call"}, SpanKind.CLIENT)
        assert redact(client_span, allowed) is None


class _Failing(SpanExporter):
    def export(self, spans: Any) -> SpanExportResult:
        raise ConnectionError("collector gone")

    def shutdown(self) -> None:
        pass


class _Slow(SpanExporter):
    def export(self, spans: Any) -> SpanExportResult:
        time.sleep(2)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


class TestExportNeverReachesTheServer:
    def test_a_failing_collector_is_a_failed_export_not_an_exception(self) -> None:
        exporter = TALLY.exporter(_Failing())
        raw = _raw_span({"mcp.method.name": "tools/call", "gen_ai.tool.name": "search"})
        assert exporter.export([raw]) == SpanExportResult.FAILURE

    async def test_a_slow_collector_does_not_slow_the_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tally = Tally("s")
        monkeypatch.setattr("opentelemetry.trace.set_tracer_provider", lambda p: None)
        assert tally.start(exporter=_Slow())
        monkeypatch.setattr(
            "mcp.shared._otel._tracer", tally._provider.get_tracer("mcp-python-sdk")
        )
        begin = time.monotonic()
        await _call("search", {"query": "milk"}, tally=tally)
        assert time.monotonic() - begin < 1.5
        tally.stop()


class TestStart:
    def test_off_without_an_endpoint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
        assert Tally("s").start() is False

    def test_joins_an_existing_provider_instead_of_replacing_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A global provider can be set only once: replacing an app's own would send
        nothing anywhere while start() said it was on."""
        existing = TracerProvider()
        monkeypatch.setattr("opentelemetry.trace.get_tracer_provider", lambda: existing)

        def refuse(provider: Any) -> None:
            raise AssertionError("must not replace the app's provider")

        monkeypatch.setattr("opentelemetry.trace.set_tracer_provider", refuse)
        memory = InMemorySpanExporter()
        tally = Tally("s")
        assert tally.start(exporter=memory)
        with existing.get_tracer("mcp-python-sdk").start_as_current_span(
            "tools/call search", kind=SpanKind.SERVER
        ) as span:
            span.set_attributes({"mcp.method.name": "tools/call", "gen_ai.tool.name": "search"})
        tally.stop()
        [exported] = memory.get_finished_spans()
        assert exported.attributes["gen_ai.tool.name"] == "search"

    def test_off_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
        monkeypatch.setenv("MCPTALLY", "off")
        assert Tally("s").start() is False


def test_attach_rejects_a_server_that_is_not_the_sdks():
    class NotTheSdk:
        middleware: list[Any] = []

    with pytest.raises(TypeError, match="MCPServer"):
        Tally("t").attach(NotTheSdk())  # type: ignore[arg-type]
    assert NotTheSdk.middleware == []
