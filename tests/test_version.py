import re
from pathlib import Path

import mcptally


def test_version_matches_pyproject():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    match = re.search(r'^version = "([^"]+)"', text, re.MULTILINE)
    assert match
    assert mcptally.__version__ == match.group(1)
