#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import importlib.metadata
import re

MCP_MINIMUM = (2, 2, 0)
MCP_LIMIT = (3, 0, 0)
MCP_REQUIREMENT = f">={MCP_MINIMUM[0]}.{MCP_MINIMUM[1]},<{MCP_LIMIT[0]}"

_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?(\.?(?:a|b|rc|dev)\d*)?")


def installed_mcp_version():
    try:
        return importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None


def is_supported_mcp_version(version):
    match = _VERSION.match(version)
    if match is None:
        return False
    release = (int(match[1]), int(match[2]), int(match[3] or 0))
    if match[4]:
        return MCP_MINIMUM < release < MCP_LIMIT
    return MCP_MINIMUM <= release < MCP_LIMIT


def unsupported_mcp_version_message(version):
    return (
        f"The installed mcp package is version {version}, but kci-dev needs"
        f" mcp {MCP_REQUIREMENT}, install with: pip install 'kci-dev[mcp]'"
    )


def require_supported_mcp():
    version = installed_mcp_version()
    if version is not None and not is_supported_mcp_version(version):
        raise ImportError(unsupported_mcp_version_message(version))
