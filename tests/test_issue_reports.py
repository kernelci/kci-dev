import copy
import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from kcidev import KciDevError, KernelCIClient, run_command
from kcidev.libs import dashboard

API = "https://reports.example.org/api/"
COMMIT = "a" * 40
CHECKOUT = {
    "origin": "maestro",
    "giturl": "https://example.org/linux.git",
    "branch": "master",
    "commit": COMMIT,
    "tree": "mainline",
}
ISSUE = "maestro:known"
INCIDENT = {
    "issue_version": 0,
    "git_commit_hash": COMMIT,
    "git_repository_url": CHECKOUT["giturl"],
    "git_repository_branch": "master",
    "tree_name": "mainline",
}


@pytest.fixture
def report_api(monkeypatch):
    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard._dashboard_api)
    state = {"overrides": {}, "calls": []}
    state["extras"] = {
        "issues": {
            ISSUE: {
                "first_incident": copy.deepcopy(INCIDENT),
                "versions": {
                    str(version): {"trees": [{"tree_name": "mainline"}]}
                    for version in (0, 1)
                },
            }
        }
    }
    state["summary"] = {
        "summary": {
            kind: {"issues": [{"id": ISSUE, "version": version}]}
            for kind, version in (("builds", 0), ("boots", 0), ("tests", 1))
        }
    }

    def request(url, **kwargs):
        parsed = urlparse(url)
        assert url.startswith(API), url
        path = parsed.path.removeprefix("/api/")
        query = parse_qs(parsed.query)
        state["calls"].append((path, query, kwargs.get("json")))
        if path in state["overrides"]:
            payload = state["overrides"][path]
        elif path == "tree":
            payload = [
                {
                    key: value
                    for key, value in INCIDENT.items()
                    if key != "issue_version"
                }
            ]
        elif path.endswith("/summary"):
            payload = state["summary"]
        elif path == "issue/extras/":
            payload = state["extras"]
        elif path == f"issue/{ISSUE}":
            payload = {
                "id": ISSUE,
                "version": int(query["version"][0]),
                "comment": "Known failure",
            }
        elif path.startswith(f"tree/{COMMIT}/"):
            kind = path.rsplit("/", 1)[1]
            payload = {
                kind: [
                    {"id": f"{kind}-pass", "status": "PASS"},
                    {"id": f"{kind}-known", "status": "FAIL"},
                    {"id": f"{kind}-untracked", "status": "ERROR"},
                ]
            }
        elif path.endswith("/issues"):
            assert "-pass/" not in path
            payload = [] if "-untracked/" in path else [{"id": ISSUE, "version": 0}]
        else:
            raise AssertionError(f"Unexpected request: {url}")
        if isinstance(payload, Exception):
            raise payload
        response = Mock(status_code=200)
        response.json.return_value = copy.deepcopy(payload)
        return response

    monkeypatch.setattr(dashboard.kcidev_session, "get", request)
    monkeypatch.setattr(dashboard.kcidev_session, "post", request)
    return state


def client():
    return KernelCIClient(dashboard_api=API)


@pytest.mark.parametrize("kind", ["all", "builds", "boots"])
def test_missing_report_preserves_result_and_checkout_metadata(report_api, kind):
    records = client().get_missing_issues(**CHECKOUT, kind=kind, arch="arm64")
    kinds = ["builds", "boots"] if kind == "all" else [kind]
    assert records == [
        {
            "type": "build" if entry == "builds" else "boot",
            "tree": "mainline",
            "giturl": CHECKOUT["giturl"],
            "branch": "master",
            "commit": COMMIT,
            "id": f"{entry}-untracked",
            "status": "ERROR",
            "dashboard": f"https://reports.example.org/{'build' if entry == 'builds' else 'test'}/{entry}-untracked",
        }
        for entry in kinds
    ]
    for path, query, _ in report_api["calls"]:
        if path.startswith("tree/"):
            assert query["filter_architecture"] == ["arm64"]
            assert query["filter_tree_name"] == ["mainline"]


@pytest.mark.parametrize("status", ["FAIL", "ERROR", "MISS", "SKIP", None])
def test_missing_report_preserves_nonpassing_status(report_api, status):
    report_api["overrides"][f"tree/{COMMIT}/builds"] = {
        "builds": [{"id": "builds-untracked", "status": status}]
    }
    assert client().get_missing_issues(**CHECKOUT, kind="builds")[0]["status"] == status


@pytest.mark.parametrize("method", ["get_missing_issues", "get_new_issues"])
def test_reports_resolve_tree_using_the_clients_endpoint(report_api, method):
    args = {key: value for key, value in CHECKOUT.items() if key != "tree"}
    assert getattr(client(), method)(**args)
    assert report_api["calls"][0][0] == "tree"


@pytest.mark.parametrize("method", ["get_missing_issues", "get_new_issues"])
@pytest.mark.parametrize("field", ["giturl", "branch", "commit"])
def test_reports_reject_incomplete_checkout_before_requests(report_api, method, field):
    with pytest.raises(KciDevError, match="giturl, branch and commit"):
        getattr(client(), method)(**{**CHECKOUT, field: ""})
    assert report_api["calls"] == []


def test_missing_rejects_unknown_kind_before_requests(report_api):
    with pytest.raises(KciDevError, match="kind"):
        client().get_missing_issues(**CHECKOUT, kind="tests")
    assert report_api["calls"] == []


@pytest.mark.parametrize(
    "error",
    [
        {"error": "No issues found for this build: database unavailable"},
        {"error": "No issues were found because the query failed"},
        requests.ConnectionError("offline"),
    ],
)
def test_failed_issue_lookup_is_not_an_untracked_failure(report_api, error):
    report_api["overrides"]["build/builds-untracked/issues"] = error
    with pytest.raises(KciDevError):
        client().get_missing_issues(**CHECKOUT, kind="builds")


@pytest.mark.parametrize(
    "message",
    [
        "No issues found for this build",
        "No issues were found for this build",
    ],
)
def test_missing_accepts_known_empty_responses(report_api, message):
    report_api["overrides"]["build/builds-untracked/issues"] = {"error": message}
    assert len(client().get_missing_issues(**CHECKOUT, kind="builds")) == 1


@pytest.mark.parametrize("payload", [{}, {"issues": []}])
def test_missing_rejects_invalid_issue_evidence(report_api, payload):
    report_api["overrides"]["build/builds-untracked/issues"] = payload
    with pytest.raises(KciDevError, match="issue list"):
        client().get_missing_issues(**CHECKOUT, kind="builds")


@pytest.mark.parametrize("payload", [None, False, "not a list"])
def test_missing_rejects_invalid_json_evidence(report_api, payload):
    report_api["overrides"]["build/builds-untracked/issues"] = payload
    with pytest.raises(KciDevError, match="JSON object or array"):
        client().get_missing_issues(**CHECKOUT, kind="builds")


@pytest.mark.parametrize(
    "payload", [{}, {"builds": {}}, {"builds": [{"id": "broken"}]}]
)
def test_missing_rejects_malformed_results(report_api, payload):
    report_api["overrides"][f"tree/{COMMIT}/builds"] = payload
    with pytest.raises(KciDevError):
        client().get_missing_issues(**CHECKOUT, kind="builds")


@pytest.mark.parametrize("method", ["get_missing_issues", "get_new_issues"])
def test_missing_tree_requires_explicit_selection(report_api, method):
    report_api["overrides"]["tree"] = []
    args = {key: value for key, value in CHECKOUT.items() if key != "tree"}
    with pytest.raises(KciDevError, match="Provide tree"):
        getattr(client(), method)(**args)


def test_ambiguous_tree_requires_explicit_selection(report_api):
    report_api["overrides"]["tree"] = [
        {**INCIDENT, "tree_name": name} for name in ("mainline", "mirror")
    ]
    args = {key: value for key, value in CHECKOUT.items() if key != "tree"}
    with pytest.raises(KciDevError, match="Provide tree"):
        client().get_new_issues(**args)


def test_reports_do_not_print_on_success(report_api, capsys):
    client().get_missing_issues(**CHECKOUT)
    client().get_new_issues(**CHECKOUT)
    assert capsys.readouterr().out == ""


def test_checkout_report_contains_all_versions_and_new_subset(report_api):
    report = client().get_checkout_issues(**CHECKOUT)
    assert [issue["version"] for issue in report["issues"]] == [0, 1]
    assert [issue["version"] for issue in report["new_issues"]] == [0]


@pytest.mark.parametrize("method", ["get_missing_issues", "get_new_issues"])
def test_empty_reports_return_lists(report_api, method):
    report_api["overrides"][f"tree/{COMMIT}/builds"] = {"builds": []}
    report_api["overrides"][f"tree/{COMMIT}/boots"] = {"boots": []}
    report_api["summary"] = {
        "summary": {kind: {"issues": []} for kind in ("builds", "boots", "tests")}
    }
    assert getattr(client(), method)(**CHECKOUT) == []
    assert not any(path.startswith("issue/") for path, _, _ in report_api["calls"])


@pytest.mark.parametrize("payload", [{}, {"issues": []}, {"issues": {ISSUE: []}}])
def test_new_report_rejects_malformed_metadata(report_api, payload):
    report_api["extras"] = payload
    with pytest.raises(KciDevError, match="metadata"):
        client().get_new_issues(**CHECKOUT)


@pytest.mark.parametrize("payload", [None, {}, {"issues": {}}])
def test_new_report_rejects_malformed_summary(report_api, payload):
    report_api["summary"] = {
        "summary": {kind: payload for kind in ("builds", "boots", "tests")}
    }
    with pytest.raises(KciDevError, match="summary"):
        client().get_new_issues(**CHECKOUT)


@pytest.mark.parametrize("version", [None, 1])
def test_new_report_rejects_wrong_detail_version(report_api, version):
    report_api["overrides"][f"issue/{ISSUE}"] = {"id": ISSUE, "version": version}
    with pytest.raises(KciDevError, match="version 0"):
        client().get_new_issues(**CHECKOUT)


def test_new_report_deduplicates_exact_versions_and_only_fetches_new_details(
    report_api,
):
    result = client().get_new_issues(**CHECKOUT, arch="arm64")
    assert result == [{"id": ISSUE, "version": 0, "comment": "Known failure"}]
    details = [
        query for path, query, _ in report_api["calls"] if path == f"issue/{ISSUE}"
    ]
    assert details == [{"version": ["0"]}]
    assert report_api["calls"][0][1]["filter_architecture"] == ["arm64"]


@pytest.mark.parametrize("field", list(INCIDENT))
def test_new_report_requires_the_same_first_incident_checkout_and_version(
    report_api, field
):
    report_api["extras"]["issues"][ISSUE]["first_incident"][field] = "different"
    assert client().get_new_issues(**CHECKOUT) == []
    assert not any(path == f"issue/{ISSUE}" for path, _, _ in report_api["calls"])


@pytest.mark.parametrize("method", ["get_missing_issues", "get_new_issues"])
def test_cli_and_python_reports_match(report_api, tmp_path, method):
    settings = tmp_path / "settings.toml"
    settings.write_text(
        f'default_instance = "staging"\n[staging]\ndashboard_api = "{API}"\n'
    )
    option = "--missing" if method == "get_missing_issues" else "--new"
    result = run_command(
        [
            "--settings",
            str(settings),
            "results",
            "issues",
            option,
            "--json",
            "--giturl",
            CHECKOUT["giturl"],
            "--branch",
            "master",
            "--commit",
            COMMIT,
            "--tree",
            "mainline",
        ]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == getattr(client(), method)(**CHECKOUT)


def mcp_request(server, method, *args):
    import anyio
    from mcp.shared.memory import create_connected_server_and_client_session

    async def request():
        async with create_connected_server_and_client_session(
            server._mcp_server
        ) as session:
            return await getattr(session, method)(*args)

    return anyio.run(request)


@pytest.mark.parametrize(
    "method,key", [("list_missing_issues", "results"), ("list_new_issues", "issues")]
)
def test_mcp_reports_are_registered_read_only_and_paginated(report_api, method, key):
    pytest.importorskip("mcp")
    from kcidev.mcp import create_server

    server = create_server({"dashboard_api": API})
    tool = next(
        tool for tool in mcp_request(server, "list_tools").tools if tool.name == method
    )
    assert tool.annotations.readOnlyHint is True
    args = {**CHECKOUT, "limit": 1, "fields": ["id"]}
    result = mcp_request(server, "call_tool", method, args)
    assert result.isError is False
    page = json.loads(result.content[0].text)
    assert page["total"] == (2 if key == "results" else 1)
    assert len(page[key]) == 1
    assert list(page[key][0]) == ["id"]
    result = mcp_request(server, "call_tool", method, {**args, "offset": 1})
    second = json.loads(result.content[0].text)[key]
    assert len(second) == (1 if key == "results" else 0)
    if second:
        assert second != page[key]


@pytest.mark.parametrize("method", ["list_missing_issues", "list_new_issues"])
def test_mcp_rejects_bad_pagination_without_queries(report_api, method):
    pytest.importorskip("mcp")
    from kcidev.mcp import create_server

    result = mcp_request(
        create_server({"dashboard_api": API}),
        "call_tool",
        method,
        {**CHECKOUT, "limit": -1},
    )
    assert result.isError is True
    assert report_api["calls"] == []


@pytest.mark.parametrize(
    "method,path",
    [
        ("list_missing_issues", "build/builds-untracked/issues"),
        ("list_new_issues", "issue/extras/"),
    ],
)
def test_mcp_failed_evidence_is_an_error(report_api, method, path):
    pytest.importorskip("mcp")
    from kcidev.mcp import create_server

    report_api["overrides"][path] = {"error": "No issues found: database unavailable"}
    result = mcp_request(
        create_server({"dashboard_api": API}), "call_tool", method, CHECKOUT
    )
    assert result.isError is True
    assert "database unavailable" in result.content[0].text
