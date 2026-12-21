import json
from unittest.mock import Mock

import pytest

pytest.importorskip("mcp", exc_type=ModuleNotFoundError)

import anyio
import anyio.to_thread
import requests
from mcp.client import Client

from kcidev.api import KernelCIClient
from kcidev.libs import dashboard
from kcidev.mcp import create_server

CFG = {
    "default_instance": "test",
    "test": {
        "api": "https://api.example.org/",
        "pipeline": "https://pipeline.example.org/",
        "token": "secret",
    },
}


def _list_tools(server):
    async def run():
        async with Client(server) as session:
            result = await session.list_tools()
            return {t.name: t for t in result.tools}

    return anyio.run(run)


def _call_tool(server, name, arguments):
    async def run():
        async with Client(server) as session:
            return await session.call_tool(name, arguments)

    return anyio.run(run)


def test_dashboard_tools_registered_without_config():
    tools = _list_tools(create_server())
    assert "list_trees" in tools
    assert "get_summary" in tools
    assert "get_build" in tools
    assert "get_node" not in tools
    assert "retry_job" not in tools
    assert "trigger_checkout" not in tools
    assert "trigger_patchset" not in tools


def test_maestro_tools_registered_with_full_config():
    tools = _list_tools(create_server(CFG, "test"))
    assert "get_node" in tools
    assert "list_nodes" in tools
    assert "retry_job" in tools
    assert "trigger_checkout" in tools
    assert "trigger_patchset" in tools


def test_maestro_tools_registered_with_default_instance():
    tools = _list_tools(create_server(CFG))
    assert "get_node" in tools
    assert "list_nodes" in tools
    assert "retry_job" in tools
    assert "trigger_checkout" in tools
    assert "trigger_patchset" in tools


def test_action_tools_not_registered_without_token():
    cfg = {"test": {"api": "https://api.example.org/"}}
    tools = _list_tools(create_server(cfg, "test"))
    assert "get_node" in tools
    assert "retry_job" not in tools
    assert "trigger_checkout" not in tools
    assert "trigger_patchset" not in tools


def test_action_tools_not_registered_without_pipeline_token():
    cfg = {
        "test": {
            "api": "https://api.example.org/",
            "pipeline": "https://pipeline.example.org/",
        }
    }
    tools = _list_tools(create_server(cfg, "test"))
    assert "get_node" in tools
    assert "retry_job" not in tools
    assert "trigger_checkout" not in tools
    assert "trigger_patchset" not in tools


@pytest.mark.parametrize(
    "cfg, instance",
    [
        (None, None),
        ({"test": {"api": "https://api.example.org/"}}, "test"),
        (CFG, "test"),
    ],
)
def test_tool_annotations(cfg, instance):
    tools = _list_tools(create_server(cfg, instance))
    action_tools = {"retry_job", "trigger_checkout", "trigger_patchset"}
    for name, tool in tools.items():
        annotations = tool.model_dump(by_alias=True, exclude_none=True)["annotations"]
        assert annotations["readOnlyHint"] is (name not in action_tools), name
        assert annotations["destructiveHint"] is False, name
        assert annotations["openWorldHint"] is True, name


def test_call_tool_success(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"id": "maestro:b1"}
    monkeypatch.setattr(dashboard.kcidev_session, "get", Mock(return_value=response))

    result = _call_tool(create_server(), "get_build", {"build_id": "maestro:b1"})
    assert result.is_error is False
    assert "maestro:b1" in result.content[0].text


def test_list_trees_schema_preserves_defaults():
    schema = _list_tools(create_server())["list_trees"].input_schema

    assert schema["properties"]["origin"]["default"] == "maestro"
    assert schema["properties"]["days"]["default"] == 7
    assert not schema.get("required")


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ({}, ("maestro", 7)),
        ({"origin": "redhat", "days": 3}, ("redhat", 3)),
    ],
)
def test_list_trees_protocol_applies_defaults(monkeypatch, arguments, expected):
    get_trees = Mock(return_value=[{"tree_name": "mainline"}])
    monkeypatch.setattr(KernelCIClient, "get_tree_list", get_trees)

    result = _call_tool(create_server(), "list_trees", arguments)

    assert result.is_error is False
    assert [json.loads(item.text) for item in result.content] == [
        {"tree_name": "mainline"}
    ]
    get_trees.assert_called_once_with(*expected)


def test_list_trees_protocol_rejects_invalid_type(monkeypatch):
    get_trees = Mock()
    monkeypatch.setattr(KernelCIClient, "get_tree_list", get_trees)

    result = _call_tool(create_server(), "list_trees", {"days": "invalid"})

    assert result.is_error is True
    get_trees.assert_not_called()


def test_servers_keep_independent_dashboard_endpoints(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"id": "maestro:b1"}
    get = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)
    first_cfg = {"dashboard_api": "https://one.example/api"}
    second_cfg = {"dashboard_api": "https://two.example/api"}

    first = create_server(first_cfg)
    second = create_server(second_cfg)
    _call_tool(first, "get_build", {"build_id": "maestro:b1"})
    _call_tool(second, "get_build", {"build_id": "maestro:b1"})
    _call_tool(first, "get_build", {"build_id": "maestro:b1"})

    urls = [call.args[0] for call in get.call_args_list]
    assert urls[0].startswith("https://one.example/api/")
    assert urls[1].startswith("https://two.example/api/")
    assert urls[2].startswith("https://one.example/api/")


def test_call_tool_failure_is_tool_error_not_crash(monkeypatch):
    monkeypatch.setattr(
        dashboard.kcidev_session,
        "get",
        Mock(side_effect=requests.exceptions.ConnectionError("no route")),
    )

    result = _call_tool(create_server(), "get_build", {"build_id": "maestro:b1"})
    assert result.is_error is True


def test_get_node_missing_returns_clean_tool_error(monkeypatch):
    from kcidev.libs import maestro_common

    response = Mock(status_code=200)
    response.json.return_value = None
    monkeypatch.setattr(
        maestro_common.kcidev_session, "get", Mock(return_value=response)
    )

    result = _call_tool(create_server(CFG, "test"), "get_node", {"node_id": "0" * 24})
    assert result.is_error is True
    assert "not found" in result.content[0].text


def test_server_reports_kcidev_version():
    from kcidev.libs.common import kcidev_version

    async def run():
        async with Client(create_server()) as session:
            return session.server_info

    info = anyio.run(run)
    assert info.name == "kci-dev"
    assert info.version == kcidev_version


def test_retry_job_calls_pipeline_with_token(monkeypatch):
    from kcidev.libs import maestro_common

    response = Mock(status_code=200)
    response.json.return_value = {"message": "OK"}
    post = Mock(return_value=response)
    monkeypatch.setattr(maestro_common.kcidev_session, "post", post)

    result = _call_tool(create_server(CFG, "test"), "retry_job", {"node_id": "n1"})
    assert result.is_error is False
    assert post.call_args[0][0] == "https://pipeline.example.org/api/jobretry"
    assert post.call_args.kwargs["headers"]["Authorization"] == "secret"


def test_retry_job_failure_returns_tool_error(monkeypatch):
    from kcidev.libs import maestro_common

    monkeypatch.setattr(
        maestro_common.kcidev_session,
        "post",
        Mock(side_effect=requests.exceptions.ConnectionError("no route")),
    )
    result = _call_tool(create_server(CFG, "test"), "retry_job", {"node_id": "n1"})
    assert result.is_error is True
    assert "retry failed" in result.content[0].text


def test_list_nodes_projects_fields(monkeypatch):
    from kcidev.libs import maestro_common

    response = Mock(status_code=200)
    response.json.return_value = [
        {"id": "n1", "name": "checkout", "state": "done", "commit_message": "huge"}
    ]
    monkeypatch.setattr(
        maestro_common.kcidev_session, "get", Mock(return_value=response)
    )
    result = _call_tool(
        create_server(CFG, "test"),
        "list_nodes",
        {"fields": ["id", "state"]},
    )
    assert result.is_error is False
    assert '"commit_message"' not in result.content[0].text
    assert '"n1"' in result.content[0].text


def _http_error_response(monkeypatch, status, payload):
    from kcidev.libs import maestro_common

    response = Mock(status_code=status, url="https://api.example.org/latest/node/x")
    response.json.return_value = payload
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(
        response=response
    )
    monkeypatch.setattr(
        maestro_common.kcidev_session, "get", Mock(return_value=response)
    )
    return response


def test_get_node_http_error_keeps_api_detail(monkeypatch):
    _http_error_response(monkeypatch, 404, {"detail": "Node not found"})
    result = _call_tool(create_server(CFG, "test"), "get_node", {"node_id": "0" * 24})
    assert result.is_error is True
    assert "404" in result.content[0].text


def test_list_nodes_http_error_keeps_api_detail(monkeypatch):
    _http_error_response(monkeypatch, 422, {"detail": "bad filter"})
    result = _call_tool(create_server(CFG, "test"), "list_nodes", {})
    assert result.is_error is True
    assert "422" in result.content[0].text


def _no_http(monkeypatch):
    from kcidev.libs import maestro_common

    get = Mock()
    monkeypatch.setattr(maestro_common.kcidev_session, "get", get)
    return get


def test_list_nodes_rejects_negative_limit(monkeypatch):
    get = _no_http(monkeypatch)
    result = _call_tool(create_server(CFG, "test"), "list_nodes", {"limit": -1})
    assert result.is_error is True
    get.assert_not_called()


def test_list_nodes_rejects_negative_offset(monkeypatch):
    get = _no_http(monkeypatch)
    result = _call_tool(create_server(CFG, "test"), "list_nodes", {"offset": -1})
    assert result.is_error is True
    get.assert_not_called()


def test_list_nodes_rejects_filter_without_equals(monkeypatch):
    get = _no_http(monkeypatch)
    result = _call_tool(
        create_server(CFG, "test"), "list_nodes", {"filters": ["state done"]}
    )
    assert result.is_error is True
    assert "state done" in result.content[0].text
    get.assert_not_called()


def test_a_slow_tool_does_not_block_a_concurrent_one(monkeypatch):
    import threading

    started = threading.Event()
    release = threading.Event()

    def fake_get(url, *args, **kwargs):
        response = Mock(status_code=200)
        if "build/" in url:
            release.set()
            response.json.return_value = {"id": "maestro:b1"}
        else:
            started.set()
            response.json.return_value = [{"released": release.wait(timeout=10)}]
        return response

    monkeypatch.setattr(dashboard.kcidev_session, "get", Mock(side_effect=fake_get))

    server = create_server()
    outcome = {}

    async def run():
        async with Client(server) as session:

            async def slow():
                outcome["slow"] = await session.call_tool("list_trees", {"days": 1})

            async with anyio.create_task_group() as tg:
                tg.start_soon(slow)
                await anyio.to_thread.run_sync(started.wait)
                await session.call_tool("get_build", {"build_id": "maestro:b1"})

    anyio.run(run)
    assert json.loads(outcome["slow"].content[0].text) == {"released": True}
