from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from kcidev.libs.mcp_version import (
    MCP_LIMIT,
    MCP_MINIMUM,
    MCP_REQUIREMENT,
    is_supported_mcp_version,
)


@pytest.mark.parametrize(
    "version,supported",
    [
        ("2.2.0", True),
        ("2.2", True),
        ("2.3.0", True),
        ("2.3.0rc1", True),
        ("2.2.1.post1", True),
        ("2.2.0+arch1", True),
        ("2.99.0", True),
        ("2.2.0rc1", False),
        ("2.2.0.dev0", False),
        ("2.1.1", False),
        ("2.0.0", False),
        ("1.30.0", False),
        ("3.0.0", False),
        ("3.0.0a1", False),
        ("unknown", False),
    ],
)
def test_supported_mcp_versions(version, supported):
    assert is_supported_mcp_version(version) is supported


def test_requirement_matches_pyproject():
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    with pyproject.open("rb") as f:
        declared = tomllib.load(f)["tool"]["poetry"]["dependencies"]["mcp"]
    major, minor = (int(part) for part in declared["version"].lstrip("^").split("."))
    assert declared["version"].startswith("^")
    assert MCP_MINIMUM == (major, minor, 0)
    assert MCP_LIMIT == (major + 1, 0, 0)
    assert MCP_REQUIREMENT == f">={major}.{minor},<{major + 1}"
