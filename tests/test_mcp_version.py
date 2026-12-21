import importlib.metadata
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from packaging.specifiers import SpecifierSet

from kcidev.libs.mcp_version import (
    MCP_REQUIREMENT,
    MCP_REQUIREMENT_TEXT,
    is_supported_mcp_version,
    mcp_problem,
    require_supported_mcp,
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
        ("", False),
    ],
)
def test_supported_mcp_versions(version, supported):
    assert is_supported_mcp_version(version) is supported


def test_requirement_matches_pyproject():
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    with pyproject.open("rb") as f:
        declared = tomllib.load(f)["tool"]["poetry"]["dependencies"]["mcp"]
    assert declared["version"].startswith("^")
    major, minor = (int(part) for part in declared["version"][1:].split("."))
    assert MCP_REQUIREMENT == SpecifierSet(f">={major}.{minor},<{major + 1}")
    assert SpecifierSet(MCP_REQUIREMENT_TEXT) == MCP_REQUIREMENT


def _installed(monkeypatch, version, findable=True):
    def fake_version(name):
        assert name == "mcp"
        if version is None:
            raise importlib.metadata.PackageNotFoundError(name)
        return version

    monkeypatch.setattr("importlib.metadata.version", fake_version)
    monkeypatch.setattr(
        "importlib.util.find_spec", lambda name: object() if findable else None
    )


@pytest.mark.parametrize(
    "version,findable,expected",
    [
        ("2.3.0", True, None),
        (None, False, "MCP support is not installed"),
        (None, True, "has no version metadata, but kci-dev needs mcp >=2.2,<3"),
        ("2.1.1", True, "version 2.1.1, but kci-dev needs mcp >=2.2,<3"),
        ("unknown", True, "version unknown, but kci-dev needs mcp >=2.2,<3"),
    ],
)
def test_mcp_problem(monkeypatch, version, findable, expected):
    _installed(monkeypatch, version, findable)
    problem = mcp_problem()
    if expected is None:
        assert problem is None
        require_supported_mcp()
    else:
        assert expected in problem
        with pytest.raises(ImportError, match=expected):
            require_supported_mcp()
