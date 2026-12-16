#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from functools import wraps

import click
import requests
from mcp.server.mcpserver.exceptions import ToolError

from kcidev.api import KciDevError


class ToolExecutionError(ToolError):
    """Raised when a KernelCI API call behind an MCP tool fails.

    The SDK passes the message of a ToolError on to the client and withholds
    the message of any other exception.
    """


def tool_errors(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except KciDevError as e:
            raise ToolExecutionError(str(e)) from e
        except click.ClickException as e:
            raise ToolExecutionError(e.format_message()) from e
        except click.Abort as e:
            raise ToolExecutionError("KernelCI API request failed") from e
        except SystemExit as e:
            raise ToolExecutionError("KernelCI API request failed") from e
        except requests.exceptions.RequestException as e:
            raise ToolExecutionError(str(e)) from e

    return wrapper
