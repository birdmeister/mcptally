"""The two dashboard files: one for provisioning and import, one for grafana.com."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = json.loads((ROOT / "dashboards" / "mcptally.json").read_text())
SHARED = json.loads((ROOT / "grafana-com" / "mcptally.json").read_text())

spec = importlib.util.spec_from_file_location(
    "make_grafana_com_dashboard", ROOT / "scripts" / "make_grafana_com_dashboard.py"
)
assert spec and spec.loader
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)


def test_the_grafana_com_file_is_up_to_date() -> None:
    expected = generator.render()
    assert (ROOT / "grafana-com" / "mcptally.json").read_text() == expected, (
        "run: uv run python scripts/make_grafana_com_dashboard.py"
    )


def test_grafana_com_wants_inputs_and_requires() -> None:
    """Without these grafana.com answers "Old dashboard JSON format"."""
    assert [i["name"] for i in SHARED["__inputs"]] == ["DS_PROMETHEUS"]
    assert SHARED["__requires"]
    assert all(r["version"] for r in SHARED["__requires"])
    assert SHARED["id"] is None


def test_the_shared_file_has_no_dashboard_variable_for_the_datasource() -> None:
    text = json.dumps(SHARED)
    assert "${datasource}" not in text
    assert [v["name"] for v in SHARED["templating"]["list"]] == ["service"]


def test_the_source_still_uses_the_variable_and_has_no_inputs() -> None:
    """dashboards/ is provisioned by the example stack, which has no `DS_PROMETHEUS`."""
    assert "__inputs" not in SOURCE
    assert "${datasource}" in json.dumps(SOURCE)


def test_both_have_the_same_panels() -> None:
    assert [p["title"] for p in SHARED["panels"]] == [p["title"] for p in SOURCE["panels"]]


def test_the_provisioned_folder_holds_only_the_source() -> None:
    """The example mounts dashboards/: a second file with the same uid would clash."""
    assert [p.name for p in (ROOT / "dashboards").iterdir()] == ["mcptally.json"]
