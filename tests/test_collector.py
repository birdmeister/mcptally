"""The collector config is the second layer: a deliberately leaked attribute must
be gone after the collector.

Runs the REAL collector (Docker, the image of examples/docker-compose.yml) with
the processors of collector/config.yml and a file exporter instead of
span_metrics. Skipped without Docker.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx2
import pytest
import yaml

from mcptally.core import CLIENT_ATTRIBUTE, CORE_ATTRIBUTES

ROOT = Path(__file__).resolve().parents[1]
COLLECTOR = yaml.safe_load((ROOT / "collector/config.yml").read_text())
COMPOSE = yaml.safe_load((ROOT / "examples/docker-compose.yml").read_text())
LEAK = "VERYSECRETSEARCHTERM"


def _docker_ok() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def _kv(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "value": {"stringValue": value}}


def _span(span_id: str, method: str) -> dict[str, Any]:
    leaked = {
        "tool.arguments": LEAK,
        "client.address": "203.0.113.9",
        "http.client.ip": "203.0.113.9",
        "user_agent.original": "Mozilla/5.0",
        "mcp.session.id": "session-1",
        "jsonrpc.request.id": "7",
    }
    allowed = {
        "mcp.method.name": method,
        "gen_ai.tool.name": "search",
        "gen_ai.operation.name": "execute_tool",
        "mcp.protocol.version": "2025-11-25",
        "network.transport": "tcp",
        CLIENT_ATTRIBUTE: "claude",
        "mcptally.category": "text",
    }
    return {
        "traceId": "5b8efff798038103d269b633813fc60c",
        "spanId": span_id,
        "name": f"{method} search {LEAK}",
        "kind": 2,
        "startTimeUnixNano": "1700000000000000000",
        "endTimeUnixNano": "1700000000500000000",
        "attributes": [_kv(k, v) for k, v in {**allowed, **leaked}.items()],
        "events": [
            {
                "name": "exception",
                "timeUnixNano": "1700000000100000000",
                "attributes": [_kv("exception.message", LEAK)],
            }
        ],
        "status": {"code": 2, "message": LEAK},
    }


def _payload() -> dict[str, Any]:
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        _kv("service.name", "test-mcp"),
                        _kv("service.version", "1.0.0"),
                        _kv("deployment.environment.name", "test"),
                        _kv("host.name", "my-laptop"),
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "mcp-python-sdk", "attributes": [_kv("x", LEAK)]},
                        "spans": [
                            _span("eee19b7ec3c1b174", "tools/call"),
                            _span("eee19b7ec3c1b175", "initialize"),
                        ],
                    }
                ],
            }
        ]
    }


@pytest.mark.skipif(not _docker_ok(), reason="needs Docker for the real collector")
def test_a_leaked_attribute_is_gone_after_the_collector(tmp_path: Path) -> None:
    processors = ["filter/tool_calls_only", "transform/allowlist"]
    config = {
        "receivers": COLLECTOR["receivers"],
        "processors": {k: COLLECTOR["processors"][k] for k in processors},
        "exporters": {"file": {"path": "/out/spans.json"}},
        "service": {
            "pipelines": {
                "traces": {"receivers": ["otlp"], "processors": processors, "exporters": ["file"]}
            }
        },
    }
    (tmp_path / "config.yml").write_text(yaml.safe_dump(config))
    out = tmp_path / "out"
    out.mkdir()
    out.chmod(0o777)
    image = COMPOSE["services"]["otel-collector"]["image"]
    name = f"mcptally-test-{time.time_ns()}"
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", name, "--user", "0",
            "-p", "127.0.0.1::4318",
            "-v", f"{tmp_path / 'config.yml'}:/etc/otelcol/config.yml:ro",
            "-v", f"{out}:/out",
            image, "--config=/etc/otelcol/config.yml",
        ],
        check=True, capture_output=True,
    )  # fmt: skip
    try:
        port = (
            subprocess.run(
                ["docker", "port", name, "4318"], check=True, capture_output=True, text=True
            )
            .stdout.splitlines()[0]
            .split(":")[-1]
            .strip()
        )
        deadline = time.time() + 30
        while True:
            try:
                httpx2.post(
                    f"http://127.0.0.1:{port}/v1/traces", json=_payload(), timeout=3
                ).raise_for_status()
                break
            except httpx2.HTTPError:
                if time.time() > deadline:
                    raise
                time.sleep(0.5)
        spans = out / "spans.json"
        for _ in range(40):
            if spans.exists() and spans.stat().st_size:
                break
            time.sleep(0.25)
        raw = spans.read_text()
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)

    assert LEAK not in raw
    for forbidden in (
        "tool.arguments", "client.address", "http.client.ip", "user_agent.original",
        "mcp.session.id", "jsonrpc.request.id", "host.name", "203.0.113.9", "initialize",
    ):  # fmt: skip
        assert forbidden not in raw
    assert CLIENT_ATTRIBUTE in raw and "gen_ai.tool.name" in raw
    assert "mcptally.category" in raw


def test_spans_become_metrics_and_nothing_else() -> None:
    pipes = COLLECTOR["service"]["pipelines"]
    assert pipes["traces"]["exporters"] == ["span_metrics"]
    assert pipes["traces"]["processors"][-1] == "transform/allowlist"
    assert pipes["metrics"]["receivers"] == ["span_metrics"]


def test_every_metric_dimension_is_an_allowed_attribute() -> None:
    dims = {d["name"] for d in COLLECTOR["connectors"]["span_metrics"]["dimensions"]}
    for dim in dims:
        assert dim in CORE_ATTRIBUTES or dim.startswith("mcptally."), dim
