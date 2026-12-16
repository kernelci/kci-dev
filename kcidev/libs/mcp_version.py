#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import importlib.metadata
import importlib.util

from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion

MCP_REQUIREMENT_TEXT = ">=2.2,<3"
MCP_REQUIREMENT = SpecifierSet(MCP_REQUIREMENT_TEXT)

_INSTALL = "install with: pip install 'kci-dev[mcp]'"


def installed_mcp_version():
    try:
        return importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None


def is_supported_mcp_version(version):
    try:
        return MCP_REQUIREMENT.contains(version, prereleases=True)
    except InvalidVersion:
        return False


def mcp_problem():
    version = installed_mcp_version()
    if version is None:
        if importlib.util.find_spec("mcp") is None:
            return f"MCP support is not installed, {_INSTALL}"
        return (
            "The installed mcp package has no version metadata, but kci-dev"
            f" needs mcp {MCP_REQUIREMENT_TEXT}, {_INSTALL}"
        )
    if not is_supported_mcp_version(version):
        return (
            f"The installed mcp package is version {version}, but kci-dev needs"
            f" mcp {MCP_REQUIREMENT_TEXT}, {_INSTALL}"
        )
    return None


def require_supported_mcp():
    problem = mcp_problem()
    if problem:
        raise ImportError(problem)
