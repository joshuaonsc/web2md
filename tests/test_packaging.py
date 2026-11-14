"""The two places that declare the server's MCP SDK requirement agree, and keep
it on version 1 (server.py imports modules that version 2 removed)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _mcp_spec(text):
    (spec,) = re.findall(r"^\W*(mcp[<>=!~][^\"'\s\]]*)", text, re.M)
    return spec


def test_mcp_requirement_is_the_same_everywhere_and_stays_on_version_1():
    requirements = _mcp_spec((REPO / "requirements-server.txt").read_text())
    pyproject = _mcp_spec(
        (REPO / "pyproject.toml").read_text().replace('server = ["', "\n"))
    assert requirements == pyproject
    assert requirements.endswith(",<2")
