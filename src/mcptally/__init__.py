"""Privacy-first usage metrics for MCP servers, on OpenTelemetry and Grafana.

Counts tool calls per tool, client and your own closed-set dimensions. Never
exports arguments, results, error messages, IP addresses or user agents.
"""

from mcptally.core import (
    DEFAULT_CLIENTS,
    OTHER,
    AllowlistExporter,
    Tally,
    ToolCall,
)

__all__ = ["DEFAULT_CLIENTS", "OTHER", "AllowlistExporter", "Tally", "ToolCall"]
__version__ = "0.3.0"
