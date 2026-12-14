"""Write grafana-com/mcptally.json: dashboards/mcptally.json in the format grafana.com
accepts ("export for sharing externally": an `__inputs` block and `__requires`, and
the datasource as an input instead of a dashboard variable).

    uv run python scripts/make_grafana_com_dashboard.py

dashboards/mcptally.json stays the source: it works in the example stack (provisioned,
datasource variable) and when imported into your own Grafana. A test fails when the
grafana-com file is out of date.
"""

import copy
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "dashboards" / "mcptally.json"
TARGET = ROOT / "grafana-com" / "mcptally.json"
INPUT = "DS_PROMETHEUS"
GRAFANA = "13.4.0"
PANELS = {"bargauge": "Bar gauge", "piechart": "Pie chart", "timeseries": "Time series"}


def _swap(node: Any) -> Any:
    if isinstance(node, dict):
        if node.get("uid") == "${datasource}":
            return {**node, "uid": "${" + INPUT + "}"}
        return {key: _swap(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_swap(item) for item in node]
    return node


def shared(source: dict[str, Any]) -> dict[str, Any]:
    dash = _swap(copy.deepcopy(source))
    variables = dash["templating"]["list"]
    dash["templating"]["list"] = [v for v in variables if v["name"] != "datasource"]
    used = {panel["type"] for panel in dash["panels"]}
    unknown = used - PANELS.keys()
    if unknown:
        raise SystemExit(f"add {sorted(unknown)} to PANELS")
    requires = [
        {"type": "grafana", "id": "grafana", "name": "Grafana", "version": GRAFANA},
        {"type": "datasource", "id": "prometheus", "name": "Prometheus", "version": "1.0.0"},
        # Never an empty version: Grafana writes one for core panels, but an empty one
        # has been reported to make grafana.com reject the upload.
        *({"type": "panel", "id": i, "name": PANELS[i], "version": GRAFANA} for i in sorted(used)),
    ]
    head = {
        "__inputs": [
            {
                "name": INPUT,
                "label": "Prometheus",
                "description": "The Prometheus that scrapes the OpenTelemetry Collector",
                "type": "datasource",
                "pluginId": "prometheus",
                "pluginName": "Prometheus",
            }
        ],
        "__elements": {},
        "__requires": requires,
    }
    return {**head, **dash, "id": None}


def render() -> str:
    return json.dumps(shared(json.loads(SOURCE.read_text())), indent=2) + "\n"


if __name__ == "__main__":
    TARGET.write_text(render())
    print(f"wrote {TARGET.relative_to(ROOT)}")
