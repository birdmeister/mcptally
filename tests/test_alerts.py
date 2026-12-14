"""examples/alerts.yml: promtool checks the rules and runs the unit tests in
tests/alerts_test.yml (Docker, the image of examples/docker-compose.yml)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
IMAGE = yaml.safe_load((ROOT / "examples/docker-compose.yml").read_text())["services"][
    "prometheus"
]["image"]


def _docker_ok() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


def _promtool(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "docker", "run", "--rm", "--entrypoint", "promtool",
            "-v", f"{ROOT / 'examples/alerts.yml'}:/rules/alerts.yml:ro",
            "-v", f"{ROOT / 'tests/alerts_test.yml'}:/rules/alerts_test.yml:ro",
            IMAGE, *args,
        ],
        capture_output=True, text=True, check=False,
    )  # fmt: skip


@pytest.mark.skipif(not _docker_ok(), reason="needs Docker for promtool")
def test_the_rules_are_valid() -> None:
    result = _promtool("check", "rules", "/rules/alerts.yml")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not _docker_ok(), reason="needs Docker for promtool")
def test_the_rules_behave_as_documented() -> None:
    result = _promtool("test", "rules", "/rules/alerts_test.yml")
    assert result.returncode == 0, result.stdout + result.stderr


def test_every_rule_has_a_unit_test() -> None:
    rules = yaml.safe_load((ROOT / "examples/alerts.yml").read_text())["groups"][0]["rules"]
    tested = yaml.safe_load((ROOT / "tests/alerts_test.yml").read_text())["tests"]
    names = {case["alertname"] for t in tested for case in t["alert_rule_test"]}
    assert {r["alert"] for r in rules} <= names
