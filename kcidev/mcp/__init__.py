#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from kcidev.libs.mcp_version import require_supported_mcp

require_supported_mcp()

from mcp.server.mcpserver import MCPServer

from kcidev.api import KernelCIClient
from kcidev.libs.common import kcidev_version
from kcidev.mcp import tools_dashboard, tools_maestro
from kcidev.mcp.analytics import log_tool_calls

SERVER_INSTRUCTIONS = """KernelCI MCP server (experimental: tools,
parameters and response formats may change between releases).

Query KernelCI build, boot and test results and known issues from the
web dashboard, inspect Maestro nodes, and, when a token is configured,
retry jobs or trigger custom checkouts. Start with list_trees to
discover tree, branch and commit values, then get_summary for an
overview of a commit's results.
"""


def create_server(cfg=None, instance=None, lifespan=None):
    client = KernelCIClient(cfg=cfg, instance=instance)
    server = MCPServer(
        "kci-dev",
        instructions=SERVER_INSTRUCTIONS,
        version=kcidev_version,
        lifespan=lifespan,
        middleware=[log_tool_calls(client.instance)],
    )
    tools_dashboard.register_tools(server, client)
    icfg = (cfg or {}).get(client.instance) or {}
    tools_maestro.register_tools(
        server, client, icfg.get("api"), icfg.get("pipeline"), icfg.get("token")
    )
    return server
