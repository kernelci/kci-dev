import json
from unittest.mock import Mock
from urllib.parse import urlsplit

import click
import pytest
import requests
from click.testing import CliRunner

from kcidev.libs import dashboard


def test_dashboard_api_fetch_retries_retryable_status(monkeypatch):
    retry_response = Mock(status_code=504)
    success_response = Mock(status_code=200)
    success_response.json.return_value = {"ok": True}

    get = Mock(side_effect=[retry_response, success_response])
    sleep = Mock()

    monkeypatch.setattr(dashboard.kcidev_session, "get", get)
    monkeypatch.setattr(dashboard.time, "sleep", sleep)

    result = dashboard.dashboard_api_fetch("hardware/", {}, False, max_retries=1)

    assert result == {"ok": True}
    assert get.call_count == 2
    assert all(
        call.kwargs["timeout"] == dashboard.HTTP_TIMEOUT for call in get.call_args_list
    )
    sleep.assert_called_once_with(2)


def test_dashboard_api_post_uses_default_timeout(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"ok": True}
    post = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "post", post)

    dashboard.dashboard_api_post("issue/", {}, False, {"id": "issue"})

    assert post.call_args.kwargs["timeout"] == dashboard.HTTP_TIMEOUT


def test_dashboard_api_defaults_to_production():
    assert dashboard.get_dashboard_api() == "https://dashboard.kernelci.org/api/"
    assert dashboard.get_dashboard_url() == "https://dashboard.kernelci.org"


def test_set_dashboard_api_normalises_trailing_slash(monkeypatch):
    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)

    dashboard.set_dashboard_api("https://internal.example.com/api")

    assert dashboard.get_dashboard_api() == "https://internal.example.com/api/"
    assert dashboard.get_dashboard_url() == "https://internal.example.com"


def test_dashboard_api_fetch_uses_configured_url(monkeypatch):
    monkeypatch.setattr(
        dashboard, "_dashboard_api", "https://internal.example.com/api/"
    )
    response = Mock(status_code=200)
    response.json.return_value = {"ok": True}
    get = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)

    dashboard.dashboard_api_fetch("tree", {"origin": "maestro"}, False)

    url = get.call_args[0][0]
    assert url.startswith("https://internal.example.com/api/tree?")


def test_configure_dashboard_api_prefers_instance_over_top_level(monkeypatch):
    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    cfg = {
        "dashboard_api": "https://top-level.example.com/api/",
        "internal": {"dashboard_api": "https://instance.example.com/api/"},
    }

    dashboard.configure_dashboard_api(cfg, "internal")

    assert dashboard.get_dashboard_api() == "https://instance.example.com/api/"


def test_configure_dashboard_api_falls_back_to_top_level(monkeypatch):
    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    cfg = {
        "dashboard_api": "https://top-level.example.com/api/",
        "internal": {"api": "https://internal.example.com/"},
    }

    dashboard.configure_dashboard_api(cfg, "internal")

    assert dashboard.get_dashboard_api() == "https://top-level.example.com/api/"


def test_configure_dashboard_api_without_config_keeps_default(monkeypatch):
    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)

    dashboard.configure_dashboard_api(None, None)

    assert dashboard.get_dashboard_api() == dashboard.DASHBOARD_API_DEFAULT


def test_cli_sets_dashboard_api_from_settings(tmp_path, monkeypatch):
    from kcidev.main import get_cli

    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    settings = tmp_path / "kci-dev.toml"
    settings.write_text(
        'default_instance="internal"\n'
        "[internal]\n"
        'dashboard_api="https://internal.example.com/api/"\n'
    )

    runner = CliRunner()
    result = runner.invoke(
        get_cli(), ["--settings", str(settings), "results", "--help"]
    )

    assert result.exit_code == 0
    assert dashboard.get_dashboard_api() == "https://internal.example.com/api/"


@pytest.mark.parametrize("command", ["compare", "gate"])
@pytest.mark.parametrize("latest", [False, True], ids=["explicit", "latest"])
@pytest.mark.parametrize(
    "settings_text, instance, expected_api",
    [
        pytest.param(
            'dashboard_api="https://top-level.example.com/api"\n',
            None,
            "https://top-level.example.com/api/",
            id="top-level",
        ),
        pytest.param(
            'default_instance="internal"\n'
            'dashboard_api="https://top-level.example.com/api/"\n'
            "[internal]\n"
            'dashboard_api="https://internal.example.com/api"\n',
            None,
            "https://internal.example.com/api/",
            id="default-instance",
        ),
        pytest.param(
            'default_instance="internal"\n'
            'dashboard_api="https://top-level.example.com/api/"\n'
            "[internal]\n"
            'dashboard_api="https://internal.example.com/api/"\n'
            "[staging]\n"
            'dashboard_api="https://staging.example.com/api"\n',
            "staging",
            "https://staging.example.com/api/",
            id="explicit-instance",
        ),
        pytest.param(
            "[staging]\n" 'dashboard_api="https://staging.example.com/api/"\n',
            "staging",
            "https://staging.example.com/api/",
            id="explicit-instance-without-default",
        ),
        pytest.param(
            'default_instance="internal"\n'
            'dashboard_api="https://top-level.example.com/api/"\n'
            "[internal]\n"
            'dashboard_api="https://internal.example.com/api/"\n'
            "[staging]\n"
            'api="https://maestro.example.com/"\n',
            "staging",
            "https://top-level.example.com/api/",
            id="instance-falls-back-to-top-level",
        ),
        pytest.param("", None, dashboard.DASHBOARD_API_DEFAULT, id="production"),
    ],
)
def test_compare_and_gate_use_dashboard_settings(
    tmp_path, monkeypatch, command, latest, settings_text, instance, expected_api
):
    from kcidev.main import get_cli

    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    settings = tmp_path / "kci-dev.toml"
    settings.write_text(settings_text)
    giturl = "https://git.example.com/linux.git"
    responses = {
        "/api/tree": [
            {
                "git_repository_url": giturl,
                "git_repository_branch": "main",
                "git_commit_hash": "head",
            }
        ],
        "/api/tree/head/commits": [
            {"git_commit_hash": "head"},
            {"git_commit_hash": "base"},
        ],
        "/api/tree-report": {},
    }
    for commit, status in [("base", "PASS"), ("head", "FAIL")]:
        responses[f"/api/tree/{commit}/builds"] = {
            "builds": [{"id": f"build-{commit}", "status": status}]
        }
        for kind in ("boots", "tests"):
            responses[f"/api/tree/{commit}/{kind}"] = {kind: []}

    def fetch(url, **kwargs):
        response = Mock(status_code=200)
        response.json.return_value = responses[urlsplit(url).path]
        return response

    get = Mock(side_effect=fetch)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)
    args = ["--settings", str(settings)]
    if instance:
        args.extend(["--instance", instance])
    args.extend(
        ["results", command, "--giturl", giturl, "--branch", "main", "--format", "json"]
    )
    if not latest:
        args.extend(
            ["base", "head"]
            if command == "compare"
            else ["--base", "base", "--head", "head"]
        )

    result = CliRunner().invoke(get_cli(), args)

    assert result.exit_code == 1, result.output
    report = json.loads(result.stdout)
    assert report["base"] == "base"
    assert report["head"] == "head"
    assert report["counts"]["regression"] == 1
    assert report["incomplete"] is False
    urls = [call.args[0] for call in get.call_args_list]
    assert len(urls) == (9 if latest else 7)
    assert all(url.startswith(expected_api) for url in urls), urls


def test_kernelci_client_sets_dashboard_api_from_config(monkeypatch):
    from kcidev.api import KernelCIClient

    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    cfg = {
        "default_instance": "internal",
        "internal": {"dashboard_api": "https://internal.example.com/api/"},
    }

    client = KernelCIClient(cfg=cfg)

    assert client.dashboard_api == "https://internal.example.com/api/"
    assert dashboard.get_dashboard_api() == dashboard.DASHBOARD_API_DEFAULT


def test_kernelci_client_dashboard_api_argument_wins(monkeypatch):
    from kcidev.api import KernelCIClient

    monkeypatch.setattr(dashboard, "_dashboard_api", dashboard.DASHBOARD_API_DEFAULT)
    cfg = {
        "default_instance": "internal",
        "internal": {"dashboard_api": "https://instance.example.com/api/"},
    }

    client = KernelCIClient(cfg=cfg, dashboard_api="https://override.example.com/api/")

    assert client.dashboard_api == "https://override.example.com/api/"
    assert dashboard.get_dashboard_api() == dashboard.DASHBOARD_API_DEFAULT


def test_kernelci_clients_keep_independent_dashboard_endpoints(monkeypatch):
    from kcidev.api import KernelCIClient

    response = Mock(status_code=200)
    response.json.return_value = {"id": "build"}
    get = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)

    first = KernelCIClient(dashboard_api="https://one.example/api")
    second = KernelCIClient()
    third = KernelCIClient(dashboard_api="https://three.example/api")

    first.get_build("one")
    second.get_build("default")
    third.get_build("three")
    first.get_build("one-again")

    urls = [call.args[0] for call in get.call_args_list]
    assert urls[0].startswith("https://one.example/api/")
    assert urls[1].startswith(dashboard.DASHBOARD_API_DEFAULT)
    assert urls[2].startswith("https://three.example/api/")
    assert urls[3].startswith("https://one.example/api/")


def _error_response(monkeypatch, message):
    response = Mock(status_code=200)
    response.json.return_value = {"error": message}
    monkeypatch.setattr(dashboard.kcidev_session, "get", Mock(return_value=response))


def test_unknown_checkout_error_says_how_to_find_a_valid_one(monkeypatch):
    _error_response(monkeypatch, "No results available for this tree/branch/commit")

    with pytest.raises(click.ClickException) as excinfo:
        dashboard.dashboard_api_fetch("tree/deadbeef/tests", {}, False)

    message = excinfo.value.message
    assert "No results available" in message
    assert "results trees" in message


def test_other_dashboard_errors_are_passed_through_unchanged(monkeypatch):
    _error_response(monkeypatch, "Build not found")

    with pytest.raises(click.ClickException) as excinfo:
        dashboard.dashboard_api_fetch("build/x", {}, False)

    assert excinfo.value.message == "Build not found"


def test_not_found_with_error_body_uses_the_same_error(monkeypatch):
    response = Mock(status_code=404)
    response.json.return_value = {"error": "Build not found", "resource": "build"}
    response.raise_for_status.side_effect = requests.HTTPError("404")
    monkeypatch.setattr(dashboard.kcidev_session, "get", Mock(return_value=response))

    with pytest.raises(click.ClickException) as excinfo:
        dashboard.dashboard_api_fetch("build/x", {}, False)

    assert excinfo.value.message == "Build not found"


@pytest.mark.parametrize(
    "status, body",
    [
        (404, ValueError("not json")),
        (404, {"detail": "Not found."}),
        (400, {"error": "Invalid parameter"}),
    ],
)
def test_other_failures_still_abort(monkeypatch, status, body):
    response = Mock(status_code=status)
    if isinstance(body, Exception):
        response.json.side_effect = body
    else:
        response.json.return_value = body
    response.raise_for_status.side_effect = requests.HTTPError(str(status))
    monkeypatch.setattr(dashboard.kcidev_session, "get", Mock(return_value=response))

    with pytest.raises(click.Abort):
        dashboard.dashboard_api_fetch("no/such/route", {}, False)


def _issue_collection_get(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"issues": [{"id": "maestro:one"}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(dashboard.kcidev_session, "get", get)
    return get


def test_dashboard_fetch_issue_rejects_empty_id(monkeypatch):
    get = _issue_collection_get(monkeypatch)

    with pytest.raises(click.ClickException):
        dashboard.dashboard_fetch_issue("", False)

    get.assert_not_called()


def test_dashboard_fetch_issue_builds_rejects_empty_id(monkeypatch):
    get = _issue_collection_get(monkeypatch)

    with pytest.raises(click.ClickException):
        dashboard.dashboard_fetch_issue_builds(None, "", False)

    get.assert_not_called()


def test_dashboard_fetch_issue_tests_rejects_empty_id(monkeypatch):
    get = _issue_collection_get(monkeypatch)

    with pytest.raises(click.ClickException):
        dashboard.dashboard_fetch_issue_tests(None, "", False)

    get.assert_not_called()


def test_cli_issue_command_rejects_empty_id(monkeypatch):
    from kcidev.main import get_cli

    get = _issue_collection_get(monkeypatch)

    runner = CliRunner()
    result = runner.invoke(get_cli(), ["results", "issue", "--id", ""])

    assert result.exit_code != 0
    get.assert_not_called()
