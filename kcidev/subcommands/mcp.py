#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import contextlib
import sys

import click

from kcidev.libs.common import *
from kcidev.libs.mcp_version import (
    installed_mcp_version,
    is_supported_mcp_version,
    unsupported_mcp_version_message,
)


@click.command(
    help="""Run an MCP (Model Context Protocol) server exposing KernelCI.

EXPERIMENTAL: tool names, parameters and response formats may change
between releases. Please report any issues at:

\b
https://github.com/kernelci/kci-dev/issues

Read-only dashboard query tools are always available. Maestro node
lookup tools are enabled when the configured instance has an 'api' URL,
and job retry/checkout trigger tools when it also has a 'pipeline' URL
and a token.

Requires the mcp extra: pip install kci-dev[mcp]

\b
Examples:
    kci-dev mcp
    kci-dev --instance production mcp
    kci-dev mcp --transport http --port 8000
"""
)
@click.option(
    "--transport",
    type=click.Choice(["stdio", "http"]),
    default="stdio",
    help="MCP transport: stdio for local agents, http for a hosted server",
)
@click.option("--host", default="127.0.0.1", help="Bind address for http transport")
@click.option("--port", default=8000, type=int, help="Port for http transport")
@click.option(
    "--log-file",
    type=click.Path(dir_okay=False),
    help="Append JSON analytics to this file (default: stderr)",
)
@click.pass_context
def mcp(ctx, transport, host, port, log_file):
    try:
        from kcidev.mcp import create_server
        from kcidev.mcp.analytics import analytics_logging, log_event
    except ImportError as exc:
        kci_err(_import_failure_message(exc))
        raise click.Abort()

    cfg = ctx.obj.get("CFG") or {}
    instance = ctx.obj.get("INSTANCE") or cfg.get("default_instance")
    if instance and instance not in cfg:
        kci_err(f"Instance {instance} not found in config")
        raise click.Abort()
    server = create_server(
        cfg, instance, lifespan=_stdout_to_stderr if transport == "stdio" else None
    )

    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(analytics_logging(log_file))
        except OSError as exc:
            raise click.ClickException(f"Cannot open analytics log: {exc}") from exc
        log_event("server_start", transport=transport, instance=instance)
        try:
            if transport == "stdio":
                server.run(transport="stdio")
            else:
                with contextlib.redirect_stdout(sys.stderr):
                    server.run(transport="streamable-http", host=host, port=port)
        finally:
            log_event("server_stop", transport=transport, instance=instance)


@contextlib.asynccontextmanager
async def _stdout_to_stderr(server):
    """Send stray prints to stderr while the stdio transport owns stdout.

    The transport picks up sys.stdout when it starts, so this has to run as
    the server lifespan, which begins after that, and not around server.run().
    """
    with contextlib.redirect_stdout(sys.stderr):
        yield {}


def _import_failure_message(exc):
    version = installed_mcp_version()
    if version is None:
        return "MCP support is not installed, install with: pip install 'kci-dev[mcp]'"
    if not is_supported_mcp_version(version):
        return unsupported_mcp_version_message(version)
    return f"MCP support could not be loaded with mcp {version}: {exc}"
