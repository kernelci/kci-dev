import importlib.metadata
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import click
import pytest

pytest.importorskip("mcp")

import anyio
import requests
from click.testing import CliRunner
from mcp.client import Client

from kcidev.api import KciDevError
from kcidev.mcp import create_server
from kcidev.mcp.errors import ToolExecutionError, tool_errors
from kcidev.subcommands import mcp


def test_tool_errors_passes_through_return_value():
    @tool_errors
    def ok():
        return {"a": 1}

    assert ok() == {"a": 1}


def test_tool_errors_converts_click_abort():
    @tool_errors
    def fail():
        raise click.Abort()

    with pytest.raises(ToolExecutionError):
        fail()


def test_tool_errors_converts_click_exception_with_message():
    @tool_errors
    def fail():
        raise click.ClickException("bad param")

    with pytest.raises(ToolExecutionError, match="bad param"):
        fail()


def test_tool_errors_converts_system_exit():
    @tool_errors
    def fail():
        raise SystemExit(2)

    with pytest.raises(ToolExecutionError):
        fail()


def test_tool_errors_converts_requests_error():
    @tool_errors
    def fail():
        raise requests.exceptions.ConnectionError("boom")

    with pytest.raises(ToolExecutionError, match="boom"):
        fail()


def test_tool_errors_preserves_signature():
    @tool_errors
    def f(x: int, y: str = "a"):
        return x

    import inspect

    assert list(inspect.signature(f).parameters) == ["x", "y"]


def test_tool_errors_converts_kcidev_error():
    from kcidev.api import KciDevError

    @tool_errors
    def fail():
        raise KciDevError("Dashboard build request failed: boom")

    with pytest.raises(ToolExecutionError, match="Dashboard build request failed"):
        fail()


def test_tool_errors_leaves_unexpected_errors_alone():
    @tool_errors
    def fail():
        raise KeyError("missing field")

    with pytest.raises(KeyError):
        fail()


def _call_failing_get_build(monkeypatch, error):
    monkeypatch.setattr("kcidev.api.KernelCIClient.get_build", Mock(side_effect=error))

    async def run():
        async with Client(create_server()) as session:
            return await session.call_tool("get_build", {"build_id": "maestro:b1"})

    return anyio.run(run)


@pytest.mark.parametrize(
    "error",
    [
        KciDevError("why it failed"),
        requests.exceptions.ConnectionError("why it failed"),
    ],
)
def test_client_sees_the_tool_error_message(monkeypatch, error):
    result = _call_failing_get_build(monkeypatch, error)
    assert result.is_error is True
    assert "why it failed" in result.content[0].text


def test_client_does_not_see_unexpected_error_details(monkeypatch):
    result = _call_failing_get_build(monkeypatch, KeyError("private detail"))
    assert result.is_error is True
    assert result.content[0].text == "Error executing tool get_build"


STRAY_OUTPUT_SERVER = """
import os
from kcidev.api import KernelCIClient
from kcidev.main import get_cli

def get_build(self, build_id):
    print("stray print", end="")
    os.write(1, b"stray write")
    return {"id": build_id}

KernelCIClient.get_build = get_build
get_cli()(["mcp"])
"""


def test_stdio_stdout_carries_only_protocol_messages(tmp_path):
    messages = [
        {
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        },
        {"method": "notifications/initialized"},
        {
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_build", "arguments": {"build_id": "maestro:b1"}},
        },
    ]
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PYTHONPATH": str(Path(__file__).parents[1]),
    }
    with subprocess.Popen(
        [sys.executable, "-c", STRAY_OUTPUT_SERVER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tmp_path,
        env=env,
        text=True,
    ) as process:
        timer = threading.Timer(60, process.kill)
        timer.start()
        try:
            for message in messages:
                process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            process.stdin.flush()
            lines = [process.stdout.readline() for _ in range(2)]
            rest, stderr = process.communicate()
        finally:
            timer.cancel()

    assert [json.loads(line)["id"] for line in lines] == [0, 1]
    assert rest == ""
    assert "stray print" in stderr
    assert "stray write" in stderr


@pytest.mark.parametrize(
    "installed,expected",
    [
        (None, "MCP support is not installed"),
        ("no metadata", "has no version metadata"),
        ("1.30.0", "version 1.30.0, but kci-dev needs mcp >=2.2,<3"),
        ("2.1.1", "version 2.1.1, but kci-dev needs mcp >=2.2,<3"),
        ("3.0.0", "version 3.0.0, but kci-dev needs mcp >=2.2,<3"),
        ("2.3.0", "could not be loaded with mcp 2.3.0: No module named 'broken'"),
    ],
)
def test_cli_explains_why_mcp_cannot_be_imported(monkeypatch, installed, expected):
    def version(name):
        assert name == "mcp"
        if installed in (None, "no metadata"):
            raise importlib.metadata.PackageNotFoundError(name)
        return installed

    class BrokenImport:
        def find_spec(self, name, path=None, target=None):
            if name == "kcidev.mcp":
                raise ModuleNotFoundError("No module named 'broken'")

    monkeypatch.setattr("importlib.metadata.version", version)
    if installed is None:
        monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    monkeypatch.delitem(sys.modules, "kcidev.mcp")
    monkeypatch.setattr(sys, "meta_path", [BrokenImport(), *sys.meta_path])

    result = CliRunner().invoke(mcp.mcp, [], obj={})
    assert result.exit_code == 1
    assert expected in result.output


def test_cli_refuses_an_importable_but_unsupported_mcp(monkeypatch):
    monkeypatch.setattr("importlib.metadata.version", Mock(return_value="2.1.1"))
    monkeypatch.delitem(sys.modules, "kcidev.mcp")

    result = CliRunner().invoke(mcp.mcp, ["--transport", "http"], obj={})
    assert result.exit_code == 1
    assert "version 2.1.1, but kci-dev needs mcp >=2.2,<3" in result.output


def test_python_callers_cannot_import_with_unsupported_mcp(monkeypatch):
    import importlib

    monkeypatch.setattr("importlib.metadata.version", Mock(return_value="2.1.1"))
    monkeypatch.delitem(sys.modules, "kcidev.mcp")

    with pytest.raises(ImportError, match="needs mcp >=2.2,<3"):
        importlib.import_module("kcidev.mcp")
