import json
from copy import deepcopy
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("mcp")

import anyio
from mcp.shared.memory import create_connected_server_and_client_session

from kcidev.api import KernelCIClient
from kcidev.libs import dashboard
from kcidev.mcp import create_server, tools_dashboard
from kcidev.mcp.errors import ToolExecutionError

API = "https://dashboard.example.test/api"
TREE = {"giturl": "https://git.example.test/linux.git", "branch": "next"}
HARDWARE = ("get_hardware_builds", "get_hardware_boots", "get_hardware_tests")
TOOLS = ("get_tree_report", *HARDWARE)


def mcp_request(server, method, *args):
    async def request():
        async with create_connected_server_and_client_session(
            server._mcp_server
        ) as session:
            return await getattr(session, method)(*args)

    return anyio.run(request)


@pytest.fixture
def http(monkeypatch):
    def forbid_network(*args, **kwargs):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr("requests.sessions.Session.request", forbid_network)
    response = Mock(status_code=200)
    get = Mock(return_value=response)
    post = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)
    monkeypatch.setattr(dashboard.kcidev_session, "post", post)
    return response, get, post


@pytest.fixture
def report():
    history = {
        "board": {
            "defconfig": {
                "arm64/gcc": {
                    "boot": [
                        {"id": "latest", "status": "FAIL"},
                        {"id": "earlier", "status": "PASS"},
                    ]
                }
            }
        }
    }
    return {
        "commit_hash": "a" * 40,
        "origin": "maestro",
        "build_status_summary": {"PASS": 4},
        "boot_status_summary": {"FAIL": 1},
        "test_status_summary": {},
        "possible_regressions": history,
        "fixed_regressions": {},
        "unstable_tests": {},
        "issues": {"builds": []},
    }


def test_reports_registered_read_only_without_credentials():
    tools = {
        tool.name: tool for tool in mcp_request(create_server(), "list_tools").tools
    }
    for name in TOOLS:
        assert tools[name].annotations.readOnlyHint is True
        required = tools[name].inputSchema["required"]
        assert required == (["giturl", "branch"] if name == TOOLS[0] else ["name"])


@pytest.mark.parametrize("name", TOOLS)
def test_reports_use_the_bound_client(monkeypatch, name):
    calls = []

    def fetch(self, *args, **kwargs):
        calls.append((self, args, kwargs))
        return {} if name == "get_tree_report" else []

    monkeypatch.setattr(KernelCIClient, name, fetch)
    first = create_server({"dashboard_api": API})
    second = create_server({"dashboard_api": "https://other.example.test/api"})
    arguments = TREE if name == "get_tree_report" else {"name": "board"}
    for server in (first, second, first):
        result = mcp_request(server, "call_tool", name, arguments)
        assert result.isError is False
    assert calls[0][0] is calls[2][0]
    assert calls[0][0] is not calls[1][0]


@pytest.mark.parametrize("custom", [False, True])
def test_tree_report_preserves_data_and_forwards_filters(http, report, custom):
    response, get, post = http
    response.json.return_value = report
    original = deepcopy(report)
    args = dict(TREE)
    if custom:
        args.update(
            origin="test-origin",
            test_path=["boot", "ltp.%"],
            history_size=4,
            max_age_in_hours=48,
            min_age_in_hours=2,
        )
    result = mcp_request(
        create_server({"dashboard_api": API}), "call_tool", "get_tree_report", args
    )
    assert result.isError is False
    assert json.loads(result.content[0].text) == original
    assert report == original
    get.assert_called_once()
    post.assert_not_called()
    url = urlsplit(get.call_args.args[0])
    assert f"{url.scheme}://{url.netloc}{url.path}" == API + "/tree-report"
    query = parse_qs(url.query)
    assert query == {
        "git_url": [TREE["giturl"]],
        "git_branch": [TREE["branch"]],
        "origin": ["test-origin" if custom else "maestro"],
        "group_size": ["4" if custom else "10"],
        "max_age_in_hours": ["48" if custom else "24"],
        "min_age_in_hours": ["2" if custom else "0"],
        **({"path": ["boot", "ltp.%"]} if custom else {}),
    }


@pytest.mark.parametrize("name", HARDWARE)
def test_hardware_filters_pages_and_preserves_results(http, name):
    response, get, post = http
    key = name.removeprefix("get_hardware_")
    rows = [
        {"id": "pass", "status": "PASS", "lab": "lab-a"},
        {"id": "fail-1", "status": "FAIL", "lab": "lab-a"},
        {"id": "fail-2", "status": "FAIL", "misc": {"runtime": "lab-a"}},
        {"id": "other-lab", "status": "FAIL", "lab": "lab-b"},
    ]
    response.json.return_value = {key: rows}
    original = deepcopy(rows)
    result = mcp_request(
        create_server({"dashboard_api": API}),
        "call_tool",
        name,
        {
            "name": "vendor,board/rev 1",
            "origin": "test-origin",
            "status": "FAIL",
            "lab": "LAB-A",
            "limit": 1,
            "offset": 1,
            "fields": ["id", "status", "absent"],
        },
    )
    assert result.isError is False
    assert json.loads(result.content[0].text) == {
        key: [{"id": "fail-2", "status": "FAIL"}],
        "total": 4,
        "matched": 2,
        "limit": 1,
        "offset": 1,
    }
    assert rows == original
    get.assert_not_called()
    post.assert_called_once()
    url = urlsplit(post.call_args.args[0])
    assert f"{url.scheme}://{url.netloc}{url.path}" == (
        API + "/hardware/vendor%2Cboard%2Frev+1/" + key
    )
    assert url.query == ""
    body = post.call_args.kwargs["json"]
    assert body["origin"] == "test-origin"
    assert body["selectedCommits"] == {}
    assert body["filter"] == {}
    assert int(body["endTimestampInSeconds"]) - int(
        body["startTimestampInSeconds"]
    ) == (7 * 24 * 60 * 60)


@pytest.mark.parametrize("name", HARDWARE)
@pytest.mark.parametrize("limit,offset", [(20, 0), (0, 0), (100, 0), (20, 1000)])
def test_hardware_page_boundaries(http, name, limit, offset):
    response, _, _ = http
    key = name.removeprefix("get_hardware_")
    rows = [{"id": str(i), "status": "PASS"} for i in range(105)]
    response.json.return_value = {key: rows}
    result = getattr(tools_dashboard, name)("board", limit=limit, offset=offset)
    assert result == {
        key: rows[offset : offset + limit],
        "total": 105,
        "matched": 105,
        "limit": limit,
        "offset": offset,
    }


@pytest.mark.parametrize("name", HARDWARE)
def test_hardware_empty_results(http, name):
    response, _, _ = http
    key = name.removeprefix("get_hardware_")
    response.json.return_value = {key: []}
    result = getattr(tools_dashboard, name)("board")
    assert result[key] == []
    assert result["total"] == result["matched"] == 0


@pytest.mark.parametrize("name", HARDWARE)
def test_hardware_reports_available_labs_when_filter_matches_nothing(http, name):
    response, _, _ = http
    key = name.removeprefix("get_hardware_")
    response.json.return_value = {
        key: [
            {"id": "pass", "status": "PASS", "lab": "lab-a"},
            {"id": "error", "status": "ERROR", "lab": "lab-b"},
        ]
    }
    tool = getattr(tools_dashboard, name)
    result = tool("board", status="inconclusive", lab="lab-a")
    assert result[key] == []
    assert result["total"] == 2
    assert result["matched"] == 0
    assert result["labs_present"] == ["lab-a", "lab-b"]
    result = tool("board", status="inconclusive", lab="lab-b")
    assert [row["id"] for row in result[key]] == ["error"]
    assert "labs_present" not in result


@pytest.mark.parametrize("history_size,max_age,min_age", [(2, 1, 0), (100, 720, 719)])
def test_tree_report_accepts_query_boundaries(
    http, report, history_size, max_age, min_age
):
    response, get, _ = http
    response.json.return_value = report
    assert (
        tools_dashboard.get_tree_report(
            **TREE,
            history_size=history_size,
            max_age_in_hours=max_age,
            min_age_in_hours=min_age,
        )
        == report
    )
    get.assert_called_once()


@pytest.mark.parametrize("name", HARDWARE)
@pytest.mark.parametrize(
    "bad_args",
    [{"name": " "}, {"status": "bad"}, {"limit": -1}, {"limit": 101}, {"offset": -1}],
)
def test_hardware_rejects_invalid_input_before_requests(http, name, bad_args):
    _, get, post = http
    with pytest.raises(ToolExecutionError):
        getattr(tools_dashboard, name)(**{"name": "board", **bad_args})
    get.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize(
    "bad_args",
    [
        {"history_size": 1},
        {"history_size": 101},
        {"max_age_in_hours": 0},
        {"max_age_in_hours": 721},
        {"min_age_in_hours": -1},
        {"min_age_in_hours": 24},
        {"min_age_in_hours": 25},
    ],
)
def test_tree_report_rejects_invalid_input_before_requests(http, bad_args):
    _, get, post = http
    with pytest.raises(ToolExecutionError):
        tools_dashboard.get_tree_report(**TREE, **bad_args)
    get.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize("name", TOOLS)
def test_reports_propagate_api_errors_through_mcp(http, name):
    response, _, _ = http
    response.json.return_value = {"error": "Report unavailable"}
    result = mcp_request(
        create_server({"dashboard_api": API}),
        "call_tool",
        name,
        TREE if name == "get_tree_report" else {"name": "board"},
    )
    assert result.isError is True
    assert "Report unavailable" in result.content[0].text


@pytest.mark.parametrize("name", TOOLS)
def test_reports_reject_invalid_arguments_through_mcp(http, name):
    _, get, post = http
    arguments = (
        {**TREE, "history_size": 1}
        if name == "get_tree_report"
        else {"name": "board", "limit": 101}
    )
    result = mcp_request(
        create_server({"dashboard_api": API}), "call_tool", name, arguments
    )
    assert result.isError is True
    get.assert_not_called()
    post.assert_not_called()
