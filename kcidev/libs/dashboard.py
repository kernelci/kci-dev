import json
import logging
import re
import time
import urllib
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlparse

import requests

from kcidev.libs.common import *

DASHBOARD_API_DEFAULT = "https://dashboard.kernelci.org/api/"
_dashboard_api = DASHBOARD_API_DEFAULT
_dashboard_api_override = ContextVar("dashboard_api_override", default=None)


def normalize_dashboard_api(url):
    """Return a dashboard API base URL with the required trailing slash."""
    return url if url.endswith("/") else url + "/"


def set_dashboard_api(url):
    global _dashboard_api
    _dashboard_api = normalize_dashboard_api(url)


def get_dashboard_api():
    return _dashboard_api_override.get() or _dashboard_api


def get_dashboard_url():
    parsed = urlparse(get_dashboard_api())
    return f"{parsed.scheme}://{parsed.netloc}"


def configure_dashboard_api(cfg, instance):
    if not cfg:
        return
    icfg = cfg.get(instance) if instance else None
    if not isinstance(icfg, dict):
        icfg = {}
    url = icfg.get("dashboard_api") or cfg.get("dashboard_api")
    if url:
        set_dashboard_api(url)


def resolve_dashboard_api(cfg=None, instance=None, override=None):
    """Resolve a client dashboard URL without changing CLI global state."""
    icfg = (cfg or {}).get(instance) if instance else None
    if not isinstance(icfg, dict):
        icfg = {}
    url = override or icfg.get("dashboard_api") or (cfg or {}).get("dashboard_api")
    return normalize_dashboard_api(url or DASHBOARD_API_DEFAULT)


@contextmanager
def dashboard_api_url(url):
    """Use ``url`` for dashboard calls in the current execution context."""
    token = _dashboard_api_override.set(url)
    try:
        yield
    finally:
        _dashboard_api_override.reset(token)


def _dashboard_request(func):
    @wraps(func)
    def wrapper(
        endpoint, params, use_json, body=None, max_retries=3, error_verbose=True
    ):
        base_url = urllib.parse.urljoin(get_dashboard_api(), endpoint)
        url = "{}?{}".format(base_url, urllib.parse.urlencode(params))
        retries = 0

        # Status codes that should trigger a retry
        RETRY_STATUS_CODES = [429, 500, 502, 503, 504, 507]

        logging.info(f"Dashboard API request: {func.__name__} to {endpoint}")
        logging.debug(f"Full URL: {url}")
        if body:
            logging.debug(f"Request body: {json.dumps(body, indent=2)}")

        while retries <= max_retries:
            try:
                logging.debug(f"Attempt {retries + 1}/{max_retries + 1} for {endpoint}")
                r = func(url, params, use_json, body)

                logging.debug(f"Response status code: {r.status_code}")

                if r.status_code in RETRY_STATUS_CODES:
                    retries += 1
                    if retries <= max_retries:
                        logging.warning(
                            f"Retrying request due to status {r.status_code} (attempt {retries}/{max_retries})"
                        )
                        # Delay before retrying, to prevent hammering the server with exponential backoff
                        time.sleep(2**retries)
                        continue
                    else:
                        logging.error(
                            f"Failed after {max_retries} retries with status {r.status_code}"
                        )
                        kci_err(f"Failed after {max_retries} retries with 500 error.")
                        raise click.Abort()

                r.raise_for_status()

                data = r.json()
                logging.debug(f"Response data size: {len(json.dumps(data))} bytes")

                if not isinstance(data, (dict, list)):
                    raise click.ClickException(
                        "Expected a JSON object or array from the dashboard"
                    )
                if isinstance(data, dict) and "error" in data:
                    explained = _explain_dashboard_error(str(data.get("error")))
                    if error_verbose:
                        logging.error(f"API returned error: {data.get('error')}")
                        if use_json:
                            kci_msg(data)
                        else:
                            kci_msg("API error: " + explained)
                    raise click.ClickException(explained)

                logging.info(f"Successfully completed {func.__name__} request")
                return data

            except requests.exceptions.RequestException as e:
                logging.error(f"Request exception for {endpoint}: {str(e)}")
                kci_err(f"Failed to fetch from {get_dashboard_api()}: {str(e)}.")
                raise click.Abort()

        logging.error("Unexpected failure in API request - exhausted all attempts")
        kci_err("Unexpected failure in API request")
        raise click.Abort()

    return wrapper


@_dashboard_request
def dashboard_api_post(endpoint, params, use_json, body, max_retries=3):
    return kcidev_session.post(endpoint, json=body, timeout=HTTP_TIMEOUT)


_NOT_FOUND_HINTS = (
    (
        "No results available for this tree/branch/commit",
        "The dashboard has no checkout recorded for that tree, branch and "
        "commit together. List the ones it knows with 'kci-dev results "
        "trees' (or the list_trees tool) and use a commit from there.",
    ),
    (
        "Tree checkout not found",
        "The dashboard has no checkout recorded for that tree, branch and "
        "commit together. List the ones it knows with 'kci-dev results "
        "trees' (or the list_trees tool) and use a commit from there.",
    ),
)


def _explain_dashboard_error(message):
    """Append guidance to the dashboard errors that mean "look elsewhere"."""
    for marker, hint in _NOT_FOUND_HINTS:
        if marker in message:
            return f"{message}. {hint}"
    return message


@_dashboard_request
def dashboard_api_fetch(endpoint, params, use_json, max_retries=3, error_verbose=True):
    return kcidev_session.get(endpoint, timeout=HTTP_TIMEOUT)


def dashboard_fetch_summary(origin, giturl, branch, commit, arch, use_json):
    endpoint = f"tree/{commit}/summary"
    params = {
        "origin": origin,
        "git_url": giturl,
        "git_branch": branch,
    }
    if arch is not None:
        params["filter_architecture"] = arch

    logging.info(f"Fetching summary for commit {commit} on {branch} branch")
    logging.debug(f"Parameters: origin={origin}, git_url={giturl}, arch={arch}")
    return dashboard_api_fetch(endpoint, params, use_json)


def dashboard_fetch_commits_history(origin, giturl, branch, commit, use_json):
    """Fetch commit history data from /commits endpoint"""
    endpoint = f"tree/{commit}/commits"
    params = {
        "origin": origin,
        "git_url": giturl,
        "git_branch": branch,
    }

    logging.info(f"Fetching commit history for commit {commit} on {branch} branch")
    logging.debug(f"Parameters: origin={origin}, git_url={giturl}")
    return dashboard_api_fetch(endpoint, params, use_json)


def dashboard_fetch_builds(
    origin,
    giturl,
    branch,
    commit,
    arch,
    tree,
    start_date,
    end_date,
    use_json,
    error_verbose=True,
):
    endpoint = f"tree/{commit}/builds"
    params = {
        "origin": origin,
        "git_url": giturl,
        "git_branch": branch,
    }
    if arch is not None:
        params["filter_architecture"] = arch
    if tree is not None:
        params["filter_tree_name"] = tree
    if start_date is not None:
        params["filter_start_date"] = start_date
    if end_date is not None:
        params["filter_end_date"] = end_date

    logging.info(f"Fetching builds for commit {commit} on {branch} branch")
    logging.debug(
        f"Filters: arch={arch}, tree={tree}, start_date={start_date}, end_date={end_date}"
    )
    return dashboard_api_fetch(endpoint, params, use_json, error_verbose=error_verbose)


def dashboard_fetch_boots(
    origin,
    giturl,
    branch,
    commit,
    arch,
    tree,
    start_date,
    end_date,
    use_json,
    boot_origin,
    error_verbose=True,
):
    endpoint = f"tree/{commit}/boots"
    params = {
        "origin": origin,
        "git_url": giturl,
        "git_branch": branch,
    }
    if arch is not None:
        params["filter_architecture"] = arch
    if tree is not None:
        params["filter_tree_name"] = tree
    if start_date is not None:
        params["filter_start_date"] = start_date
    if end_date is not None:
        params["filter_end_date"] = end_date
    if boot_origin:
        params["filter_boot.origin"] = boot_origin

    logging.info(f"Fetching boots for commit {commit} on {branch} branch")
    logging.debug(
        f"Filters: arch={arch}, tree={tree}, start_date={start_date}, end_date={end_date}"
    )
    return dashboard_api_fetch(endpoint, params, use_json, error_verbose=error_verbose)


def dashboard_fetch_tests(
    origin, giturl, branch, commit, arch, tree, start_date, end_date, use_json
):
    endpoint = f"tree/{commit}/tests"
    params = {
        "origin": origin,
        "git_url": giturl,
        "git_branch": branch,
    }
    if arch is not None:
        params["filter_architecture"] = arch
    if tree is not None:
        params["filter_tree_name"] = tree
    if start_date is not None:
        params["filter_start_date"] = start_date
    if end_date is not None:
        params["filter_end_date"] = end_date

    logging.info(f"Fetching tests for commit {commit} on {branch} branch")
    logging.debug(
        f"Filters: arch={arch}, tree={tree}, start_date={start_date}, end_date={end_date}"
    )
    return dashboard_api_fetch(endpoint, params, use_json)


def dashboard_fetch_test(test_id, use_json):
    endpoint = f"test/{test_id}"
    logging.info(f"Fetching test details for test ID: {test_id}")
    return dashboard_api_fetch(endpoint, {}, use_json)


def dashboard_fetch_build(build_id, use_json):
    endpoint = f"build/{build_id}"
    logging.info(f"Fetching build details for build ID: {build_id}")
    return dashboard_api_fetch(endpoint, {}, use_json)


def dashboard_fetch_tree_list(origin, use_json, days=7):
    params = {
        "origin": origin,
        "interval_in_days": days,
    }
    logging.info(f"Fetching tree list for origin: {origin}")
    return dashboard_api_fetch("tree", params, use_json)


def dashboard_fetch_metrics(use_json, start_days_ago=7, end_days_ago=0):
    """Fetch global KernelCI metrics, including per-lab result counts."""
    params = {
        "start_days_ago": start_days_ago,
        "end_days_ago": end_days_ago,
    }
    logging.info(
        f"Fetching metrics for days {start_days_ago} to {end_days_ago} days ago"
    )
    return dashboard_api_fetch("metrics/", params, use_json)


def dashboard_fetch_hardware_list(origin, use_json):
    # TODO: add date filter
    now = datetime.today()
    last_week = now - timedelta(days=7)
    params = {
        "origin": origin,
        "endTimestampInSeconds": str(int(now.timestamp())),
        "startTimestampInSeconds": str(int(last_week.timestamp())),
    }
    logging.info(f"Fetching hardware list for origin: {origin}")
    logging.debug(
        f"Date range: {last_week.strftime('%Y-%m-%d')} to {now.strftime('%Y-%m-%d')}"
    )
    return dashboard_api_fetch("hardware/", params, use_json)


def _create_hardware_request_body(origin):
    now = datetime.today()
    last_week = now - timedelta(days=7)
    body = {
        "origin": origin,
        "endTimestampInSeconds": str(int(now.timestamp())),
        "startTimestampInSeconds": str(int(last_week.timestamp())),
        "selectedCommits": {},
        "filter": {},
    }
    return body


def dashboard_fetch_hardware_summary(name, origin, use_json):
    # TODO: add extra filters: Commits, date, filter, origin
    body = _create_hardware_request_body(origin)
    logging.info(f"Fetching hardware summary for: {name} (origin: {origin})")
    return dashboard_api_post(
        f"hardware/{urllib.parse.quote_plus(name)}/summary", {}, use_json, body
    )


def dashboard_fetch_hardware_boots(name, origin, use_json):
    body = _create_hardware_request_body(origin)
    logging.info(f"Fetching hardware boots for: {name} (origin: {origin})")
    return dashboard_api_post(
        f"hardware/{urllib.parse.quote_plus(name)}/boots", {}, use_json, body
    )


def dashboard_fetch_hardware_builds(name, origin, use_json):
    body = _create_hardware_request_body(origin)
    logging.info(f"Fetching hardware builds for: {name} (origin: {origin})")
    return dashboard_api_post(
        f"hardware/{urllib.parse.quote_plus(name)}/builds", {}, use_json, body
    )


def dashboard_fetch_hardware_tests(name, origin, use_json):
    body = _create_hardware_request_body(origin)
    logging.info(f"Fetching hardware tests for: {name} (origin: {origin})")
    return dashboard_api_post(
        f"hardware/{urllib.parse.quote_plus(name)}/tests", {}, use_json, body
    )


def dashboard_fetch_build_issues(build_id, use_json, error_verbose):
    endpoint = f"build/{build_id}/issues"
    logging.info(f"Fetching build issues for build ID: {build_id}")
    return dashboard_api_fetch(endpoint, {}, use_json, error_verbose=error_verbose)


def dashboard_fetch_boot_issues(test_id, use_json, error_verbose):
    endpoint = f"test/{test_id}/issues"
    logging.info(f"Fetching test issues for test ID: {test_id}")
    return dashboard_api_fetch(endpoint, {}, use_json, error_verbose=error_verbose)


def _parse_issue_date(value, option):
    """Parse a UTC calendar date or a timezone-aware ISO 8601 timestamp."""
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        if not re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ]", value):
            raise ValueError
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed
    except ValueError as exc:
        raise click.BadParameter(
            "Expected YYYY-MM-DD or an ISO 8601 timestamp with a timezone "
            "(Z or an explicit UTC offset).",
            param_hint=option,
        ) from exc


def resolve_time_range(
    days=None,
    start_date=None,
    end_date=None,
    last_week=False,
    inclusive_end_date=False,
    now=None,
):
    """Return an aware UTC ``(start, end)`` pair for the time range options.

    Exactly one of ``days``, ``last_week`` or the ``start_date``/``end_date``
    pair may be used; with none of them the range is the last 7 days.
    ``last_week`` is the previous calendar week, Monday 00:00 to the next
    Monday 00:00 UTC. With ``inclusive_end_date`` a plain YYYY-MM-DD end date
    covers that whole day.
    """
    now = now or datetime.now(timezone.utc)
    explicit = start_date is not None or end_date is not None
    if explicit and (start_date is None or end_date is None):
        raise click.UsageError("--start-date and --end-date must be used together")
    if sum((explicit, days is not None, bool(last_week))) > 1:
        if last_week:
            raise click.UsageError(
                "--last-week cannot be combined with --days or a date range"
            )
        raise click.UsageError("An explicit date range cannot be combined with --days")
    if explicit:
        start = _parse_issue_date(start_date, "--start-date")
        end = _parse_issue_date(end_date, "--end-date")
        if inclusive_end_date and re.fullmatch(r"[0-9-]{10}", end_date):
            end += timedelta(days=1)
    elif last_week:
        this_monday = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        start, end = this_monday - timedelta(days=7), this_monday
    else:
        end = now
        start = end - timedelta(days=7 if days is None else days)
    if start > end:
        raise click.UsageError("The start date cannot be later than the end date")
    return start, end


def dashboard_fetch_issue_list(origin, days, use_json, start_date=None, end_date=None):
    start, end = resolve_time_range(days, start_date, end_date)

    # The issue endpoint uses Unix seconds, not the tree endpoint's date filters.
    # Strings also retain fractional seconds in the dashboard's str | int schema.
    params = {
        "startTimestampInSeconds": str(start.timestamp()),
        "endTimestampInSeconds": str(end.timestamp()),
    }
    if origin:
        params["filter_origin"] = origin
    logging.info(f"Fetching issue list for origin: {origin}")
    try:
        return dashboard_api_fetch("issue/", params, use_json, error_verbose=False)
    except click.ClickException as exc:
        if exc.message == "No issues found":
            return {"issues": [], "extras": {}}
        raise


def _require_issue_id(issue_id):
    if not issue_id or not issue_id.strip():
        raise click.ClickException("Issue id is required")


def dashboard_fetch_issue(issue_id, use_json, version=None):
    _require_issue_id(issue_id)
    logging.info(f"Fetching issue details for issue ID: {issue_id}")
    params = {"version": version} if version is not None else {}
    return dashboard_api_fetch(f"issue/{issue_id}", params, use_json)


def dashboard_fetch_issue_builds(
    origin, issue_id, use_json, error_verbose=True, version=None
):
    _require_issue_id(issue_id)
    logging.info(f"Fetching builds for issue ID: {issue_id}")
    params = {"filter_origin": origin} if origin else {}
    if version is not None:
        params["version"] = version
    return dashboard_api_fetch(
        f"issue/{issue_id}/builds", params, use_json, error_verbose=error_verbose
    )


def dashboard_fetch_issue_tests(
    origin, issue_id, use_json, error_verbose=True, version=None
):
    _require_issue_id(issue_id)
    logging.info(f"Fetching tests for issue ID: {issue_id}")
    params = {"filter_origin": origin} if origin else {}
    if version is not None:
        params["version"] = version
    return dashboard_api_fetch(
        f"issue/{issue_id}/tests", params, use_json, error_verbose=error_verbose
    )


def dashboard_fetch_issues_extra(issues, use_json):
    """Send POST request to "issues/extras/" endpoint
    Request body parameter "issues" should be a list containing sub-lists
    with issue ID and version.
    for example:
        [
            ['maestro:11568c8c555164d721a425c3ee264932a87e9113',1],
            ['maestro:2779a206c30e0ec91f19f1df949c1b9d65fe1238',1]
        ]
    """
    if not issues:
        return {"issues": {}}
    body = {"issues": issues}
    try:
        return dashboard_api_post(
            "issue/extras/", {}, use_json, body, error_verbose=False
        )
    except click.ClickException as exc:
        if exc.message in (
            "No extra details found",
            "No extra details found. Issue id has no incident or doesn't exist.",
        ):
            return {"issues": {}}
        raise


def dashboard_fetch_tree_report(
    origin,
    git_branch,
    git_url,
    use_json,
    test_path,
    history_size,
    max_age_in_hours,
    min_age_in_hours,
):
    """Get tree report"""
    params = [
        ("origin", origin),
        ("git_branch", git_branch),
        ("git_url", git_url),
        ("group_size", history_size),
        ("max_age_in_hours", max_age_in_hours),
        ("min_age_in_hours", min_age_in_hours),
    ]
    for path in test_path:
        params.append(("path", path))

    logging.info(f"Fetching tree report for origin: {origin}")
    return dashboard_api_fetch("tree-report", params, use_json)
