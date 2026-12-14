import tomllib
from pathlib import Path

import mcptally


def test_version_matches_pyproject():
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert mcptally.__version__ == pyproject["project"]["version"]
