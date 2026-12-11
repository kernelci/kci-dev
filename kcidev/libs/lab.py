"""Lab-level reports built from KernelCI Maestro nodes.

A lab is a Maestro runtime, the ``data.runtime`` field of job and test nodes
(for example ``lava-collabora`` or ``lava-kci-qualcomm``). Maestro filters by
lab and time on the server, but requires a time range and times out on deep
offsets, so the range is fetched in windows that shrink on timeouts.

Definitions used by the report:

- Lab job: the topmost ``job`` node of the lab. Its children (``setup``, test
  suites) and their tests belong to it.
- Jobs and boots are counted when the job finished (``updated``); tests when
  their result was posted (``created``). Jobs can wait in a lab queue for days,
  so the submission time is not used.
- Boot: the ``setup/login`` test of the job; else the result of a
  ``baseline*`` job; else the job has no boot step (n/a).
- Build: the ``kbuild`` node above the job. Builds do not run in labs, so these
  are the builds the lab booted or tested.
- Log: the first known log artifact on the node or its parents.
"""

import collections
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

from kcidev.libs.common import kci_log
from kcidev.libs.maestro_common import (
    MaestroApiError,
    maestro_count_nodes,
    maestro_get_node,
    maestro_get_nodes,
)

MAESTRO_API_DEFAULT = "https://api.kernelci.org/"
LOG_KEYS = (
    "lava_log",
    "lava_logs",
    "test_log",
    "log",
    "build_kselftest_log",
    "job_txt",
)
STATUSES = ("pass", "fail", "inconclusive")
BOOT_STATUSES = STATUSES + ("running",)
PAGE_SIZE = 1000
# Offsets deeper than this time out on Maestro, so split the window instead.
MAX_OFFSET = 8000
WINDOW = timedelta(days=1)
MIN_WINDOW = timedelta(minutes=15)
# A job that finished in the range may have logged in shortly before it.
LOGIN_LOOKBACK = timedelta(days=1)
# Runtimes left out of --all-labs reports: k8s-all is a build and test
# service, not a board lab, and produces about 50k jobs a day.
ALL_LABS_EXCLUDE = ("k8s-all",)
# Below this many tests, download them all for an exact per-group breakdown.
AUTO_FULL_LIMIT = 20000
PARENT_WORKERS = 8
REQUEST_TIMEOUT = 180
RETRYABLE_STATUS = (500, 502, 503, 504)


def _iso(dt):
    """Format an aware datetime the way Maestro stores timestamps (naive UTC)."""
    return dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat()


def _parse_ts(value):
    if not value:
        return None
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _status(result):
    """Map a raw Maestro result onto the kci-dev pass/fail/inconclusive buckets."""
    return result if result in ("pass", "fail") else "inconclusive"


def slim_node(node):
    """Keep only the node fields the report needs, to bound memory use."""
    data = node.get("data") or {}
    revision = data.get("kernel_revision") or {}
    artifacts = node.get("artifacts") or {}
    return {
        "id": node["id"],
        "kind": node.get("kind"),
        "name": node.get("name"),
        "group": node.get("group"),
        "path": node.get("path") or [],
        "parent": node.get("parent"),
        "state": node.get("state"),
        "result": node.get("result"),
        "created": node.get("created"),
        "updated": node.get("updated"),
        "timeout": node.get("timeout"),
        "runtime": data.get("runtime"),
        "platform": data.get("platform"),
        "arch": data.get("arch"),
        "config": data.get("config_full"),
        "tree": revision.get("tree"),
        "branch": revision.get("branch"),
        "commit": revision.get("commit"),
        "error_code": data.get("error_code"),
        "error_msg": data.get("error_msg"),
        "log": next((artifacts[k] for k in LOG_KEYS if artifacts.get(k)), None),
    }


def is_setup_test(node):
    return node["kind"] == "test" and "setup" in node["path"][:-1]


def _retryable(exc):
    """True if a Maestro error is a server timeout that a smaller query may avoid."""
    cause = exc.__cause__
    if isinstance(cause, requests.exceptions.HTTPError):
        return getattr(cause.response, "status_code", None) in RETRYABLE_STATUS
    return isinstance(cause, requests.exceptions.Timeout)


class _WindowTooLarge(Exception):
    pass


class MaestroLabSource:
    """Fetch the nodes of one lab from the Maestro API.

    ``filters`` are extra 'field=value' filters (for example a tree or a
    platform) applied to every node query. With ``lab`` None the queries
    cover every lab.
    """

    def __init__(self, api_url, lab, filters=(), progress=True):
        self.api_url = api_url
        self.lab = lab
        self.filters = list(filters)
        self.progress = progress

    def _note(self, message):
        logging.info(message)
        if self.progress:
            kci_log(message)

    def _query(self, filters, field, start, end):
        return [
            *([f"data.runtime={self.lab}"] if self.lab else []),
            *self.filters,
            *filters,
            f"{field}__gte={_iso(start)}",
            f"{field}__lt={_iso(end)}",
        ]

    def nodes(self, filters, field, start, end):
        """Yield the nodes matching ``filters`` with ``field`` in [start, end)."""
        t = start
        while t < end:
            yield from self._window(filters, field, t, min(t + WINDOW, end))
            t += WINDOW

    def _window(self, filters, field, start, end):
        query = self._query(filters, field, start, end)
        nodes, offset = [], 0
        try:
            while True:
                if offset >= MAX_OFFSET:
                    raise _WindowTooLarge
                page = maestro_get_nodes(
                    self.api_url, PAGE_SIZE, offset, query, True, REQUEST_TIMEOUT
                )
                nodes.extend(page)
                if len(page) < PAGE_SIZE:
                    break
                offset += PAGE_SIZE
        except (MaestroApiError, _WindowTooLarge) as exc:
            if isinstance(exc, MaestroApiError) and not _retryable(exc):
                raise
            if end - start <= MIN_WINDOW:
                raise MaestroApiError(
                    f"Too many nodes or server timeouts between {_iso(start)} and "
                    f"{_iso(end)}; narrow the query with --tree, --branch or "
                    "--platform"
                ) from exc
            mid = start + (end - start) / 2
            logging.info(f"Splitting window {_iso(start)} - {_iso(end)}")
            yield from self._window(filters, field, start, mid)
            yield from self._window(filters, field, mid, end)
            return
        self._note(f"  {' '.join(filters)} {_iso(start)[:16]}: {len(nodes)} nodes")
        yield from nodes

    def count(self, filters, field, start, end):
        """Count nodes matching ``filters`` with ``field`` in [start, end)."""
        total, t = 0, start
        while t < end:
            window_end = min(t + WINDOW, end)
            total += maestro_count_nodes(
                self.api_url,
                self._query(filters, field, t, window_end),
                REQUEST_TIMEOUT,
            )
            t = window_end
        return total

    def runtimes(self, start, end):
        """Return the labs (runtimes) of the jobs that finished in [start, end).

        Asks for one job per query whose lab is not among those found so
        far, which is far cheaper than paging through every job.
        """
        found = []
        t = start
        while t < end:
            self._runtimes_window(found, t, min(t + WINDOW, end))
            t += WINDOW
        return sorted(found)

    def _runtimes_window(self, found, start, end):
        try:
            while True:
                exclude = [f"data.runtime__nin={','.join(found)}"] if found else []
                query = self._query(["kind=job", *exclude], "updated", start, end)
                page = maestro_get_nodes(
                    self.api_url, 1, 0, query, True, REQUEST_TIMEOUT
                )
                runtime = page[0]["data"].get("runtime") if page else None
                if not runtime or runtime in found:
                    return
                found.append(runtime)
                self._note(f"  found lab {runtime}")
        except MaestroApiError as exc:
            if not _retryable(exc) or end - start <= MIN_WINDOW:
                raise
            mid = start + (end - start) / 2
            self._runtimes_window(found, start, mid)
            self._runtimes_window(found, mid, end)

    def _node_or_none(self, node_id):
        try:
            return maestro_get_node(self.api_url, node_id)
        except Exception as exc:
            logging.warning(f"Could not fetch node {node_id}: {exc}")
            return None

    def lookup(self, node_ids):
        """Fetch nodes by id, skipping ids that cannot be fetched."""
        with ThreadPoolExecutor(PARENT_WORKERS) as pool:
            return [n for n in pool.map(self._node_or_none, node_ids) if n]


def collect_lab_nodes(source, start, end, full=None):
    """Fetch what a lab report needs from ``source``.

    Returns ``(nodes, test_counts, test_totals)``:

    - ``nodes``: slim nodes by id: lab jobs, boot (setup) tests, failed tests,
      and the parents needed to attribute them to jobs and builds.
    - ``test_counts``: a Counter of ``(tree, branch, platform, status)`` for
      the tests that are not kept in ``nodes``, or None if the tests were not
      all downloaded (``full`` False, or None and the lab has many tests).
    - ``test_totals``: lab-wide test pass/fail/inconclusive counts from the
      count endpoint, or None when ``test_counts`` is set.
    """
    nodes = {}

    def keep(node):
        node = slim_node(node)
        nodes[node["id"]] = node

    source._note(f"Fetching jobs of lab {source.lab}")
    for node in source.nodes(["kind=job"], "updated", start, end):
        keep(node)
    source._note("Fetching boot results")
    logins = ["kind=test", "name=login"]
    for node in source.nodes(logins, "created", start, end):
        keep(node)
    # A job submitted before the range may have logged in before it too.
    # Keep only earlier logins that look like they belong to such a job, so
    # that their parents need not be fetched.
    earlier_jobs = {
        (n["name"], n["platform"], n["commit"])
        for n in nodes.values()
        if n["kind"] == "job" and n["created"] < _iso(start)
    }
    for node in source.nodes(logins, "created", start - LOGIN_LOOKBACK, start):
        node = slim_node(node)
        if (node["group"], node["platform"], node["commit"]) in earlier_jobs:
            nodes[node["id"]] = node

    tests = ["kind=test", "path__ne=setup"]
    test_totals = None
    if not full:
        source._note("Counting test results")
        total = source.count(tests, "created", start, end)
        if full is None:
            full = total <= AUTO_FULL_LIMIT
        if not full:
            passed = source.count(tests + ["result=pass"], "created", start, end)
            failed = source.count(tests + ["result=fail"], "created", start, end)
            test_totals = {
                "pass": passed,
                "fail": failed,
                "inconclusive": total - passed - failed,
            }

    test_counts = None
    if full:
        source._note("Fetching all test results")
        test_counts = collections.Counter()
        # Pages can overlap when results arrive while paging.
        seen = set()
        for node in source.nodes(tests, "created", start, end):
            if node["id"] in seen:
                continue
            seen.add(node["id"])
            node = slim_node(node)
            if node["result"] == "fail":
                nodes[node["id"]] = node
            else:
                key = (node["tree"], node["branch"], node["platform"])
                test_counts[key + (_status(node["result"]),)] += 1
    else:
        source._note("Fetching failed tests")
        for node in source.nodes(tests + ["result=fail"], "created", start, end):
            keep(node)

    resolve_parents(source, nodes)
    return nodes, test_counts, test_totals


def resolve_parents(source, nodes):
    """Fetch missing parents until each lab node reaches a non-lab ancestor.

    Results near the start of the range can belong to jobs outside it, and
    the build above each job is never a lab node, so both are fetched by id.
    """
    pending = {
        n["parent"] for n in nodes.values() if n["parent"] and n["parent"] not in nodes
    }
    if pending:
        source._note(f"Fetching {len(pending)} parent nodes")
    while pending:
        fetched = [slim_node(n) for n in source.lookup(sorted(pending))]
        for node in fetched:
            nodes[node["id"]] = node
        pending = {
            n["parent"]
            for n in fetched
            if n["runtime"] == source.lab and n["parent"] and n["parent"] not in nodes
        }


def _test_name(node, job):
    """Dotted test name relative to the lab job, e.g. 'baseline.setup.login'."""
    parts = node["path"][max(len(job["path"]) - 1, 0) :] if job else node["path"]
    names = [p for i, p in enumerate(parts) if i == 0 or p != parts[i - 1]]
    return ".".join(names) or node["name"]


def _normalize_error(message):
    message = " ".join((message or "").split())
    return re.sub(r"\d+ seconds", "N seconds", message)[:160]


class _Group:
    def __init__(self):
        self.jobs = 0
        self.builds = set()
        self.boots = collections.Counter()
        self.tests = collections.Counter()

    def to_dict(self, key, tests_complete):
        boots = {s: self.boots[s] for s in BOOT_STATUSES}
        if not any(boots.values()) and self.boots["n/a"]:
            boots = None
        tests = {s: self.tests[s] for s in STATUSES}
        if not tests_complete:
            tests = {"pass": None, "fail": self.tests["fail"], "inconclusive": None}
        return {
            **key,
            "jobs": self.jobs,
            "builds": len(self.builds),
            "boots": boots,
            "tests": tests,
        }


def build_lab_report(
    nodes,
    lab,
    start,
    end,
    *,
    test_counts=None,
    test_totals=None,
    max_failures=20,
    now=None,
    dashboard_url="https://dashboard.kernelci.org",
):
    """Aggregate slim nodes into a lab report dictionary (no network access).

    ``test_counts`` and ``test_totals`` are as returned by
    :func:`collect_lab_nodes`. ``max_failures`` limits the failure list (boot
    failures first, then the most recent); None or 0 lists them all.
    """
    now = now or datetime.now(timezone.utc)
    tests_complete = test_counts is not None

    def in_range(value):
        ts = _parse_ts(value)
        return ts is not None and start <= ts < end

    top_cache = {}

    def top_job(node):
        """Topmost lab job above (or equal to) a lab node."""
        chain, top = [], None
        while (
            node is not None
            and node["runtime"] == lab
            and node["kind"] in ("job", "test")
        ):
            if node["id"] in top_cache:
                top = top_cache[node["id"]] or top
                break
            chain.append(node["id"])
            if node["kind"] == "job":
                top = node
            node = nodes.get(node["parent"])
        for node_id in chain:
            top_cache[node_id] = top
        return top

    def build_of(job):
        node = nodes.get(job["parent"])
        while node is not None and node["kind"] != "kbuild":
            node = nodes.get(node["parent"])
        return node["id"] if node else job["parent"]

    def log_url(node):
        while node is not None:
            if node["log"]:
                return node["log"]
            node = nodes.get(node["parent"])
        return None

    def is_stuck(job):
        timeout = _parse_ts(job["timeout"])
        return timeout is not None and timeout < now

    lab_nodes = [n for n in nodes.values() if n["runtime"] == lab]
    jobs = {}
    for node in lab_nodes:
        if node["kind"] == "job":
            job = top_job(node)
            if job is not None:
                jobs[job["id"]] = job
    # Jobs that finished in the range, and jobs still without a result.
    jobs = {
        job_id: job
        for job_id, job in jobs.items()
        if in_range(job["updated"])
        or (job["result"] is None and in_range(job["created"]))
    }

    logins = {}
    for node in lab_nodes:
        if node["kind"] == "test" and node["name"] == "login" and is_setup_test(node):
            job = top_job(node)
            if job is not None and node["created"] >= logins.get(job["id"], {}).get(
                "created", ""
            ):
                logins[job["id"]] = node
    has_boot_step = bool(logins)

    def boot(job):
        """Return ``(status, node holding the result)`` of a job's boot."""
        login = logins.get(job["id"])
        if login is not None:
            return _status(login["result"]), login
        if job["result"] is None:
            return "running", job
        if job["name"].startswith("baseline"):
            return _status(job["result"]), job
        if job["result"] == "incomplete" and has_boot_step:
            return "inconclusive", job
        return "n/a", job

    builds = {}
    branches = collections.defaultdict(_Group)
    platforms = collections.defaultdict(_Group)
    job_outcomes = collections.Counter()
    reasons = collections.Counter()
    failures = []

    def groups(node, job):
        """The branch and platform groups a result counts in."""
        tree, branch = node["tree"] or job["tree"], node["branch"] or job["branch"]
        return branches[(tree, branch)], platforms[node["platform"] or job["platform"]]

    def failure(kind, node, job, when):
        return {
            "kind": kind,
            "tree": node["tree"] or job["tree"],
            "branch": node["branch"] or job["branch"],
            "commit": node["commit"] or job["commit"],
            "platform": node["platform"] or job["platform"],
            "arch": node["arch"] or job["arch"],
            "config": node["config"] or job["config"],
            "job": job["name"],
            "path": _test_name(node, job),
            "time": when,
            "log_url": log_url(node),
            "id": node["id"],
            "dashboard_url": f"{dashboard_url}/test/maestro:{node['id']}",
        }

    for job in jobs.values():
        if job["result"] is None:
            outcome = "stuck" if is_stuck(job) else "running"
        else:
            outcome = job["result"]
        job_outcomes[outcome] += 1
        if outcome in ("incomplete", "stuck"):
            reason = (
                outcome,
                job["error_code"] or "-",
                _normalize_error(job["error_msg"]) or "-",
            )
            reasons[reason] += 1
        build = build_of(job)
        builds[build] = nodes.get(build)
        status, node = boot(job)
        for group in groups(node, job):
            group.jobs += 1
            group.builds.add(build)
            group.boots[status] += 1
        if status == "fail":
            when = node["created"] if node is not job else job["updated"]
            failures.append(failure("boot", node, job, when))

    for node in lab_nodes:
        if (
            node["kind"] != "test"
            or is_setup_test(node)
            or not in_range(node["created"])
        ):
            continue
        job = top_job(node) or node
        status = _status(node["result"])
        for group in groups(node, job):
            group.tests[status] += 1
        if status == "fail":
            failures.append(failure("test", node, job, node["created"]))

    for (tree, branch, platform, status), count in (test_counts or {}).items():
        branches[(tree, branch)].tests[status] += count
        platforms[platform].tests[status] += count

    def ordered(groups_by_key, to_key):
        rows = [
            group.to_dict(to_key(key), tests_complete)
            for key, group in groups_by_key.items()
        ]
        return sorted(
            rows,
            key=lambda r: (
                -r["jobs"],
                -(r["tests"]["fail"] or 0),
                str(list(r.values())[0]),
            ),
        )

    boots = collections.Counter()
    tests = collections.Counter()
    for group in platforms.values():
        boots.update(group.boots)
        tests.update(group.tests)
    if not tests_complete:
        tests = dict(
            test_totals or {"pass": None, "fail": tests["fail"], "inconclusive": None}
        )
    else:
        tests = {s: tests[s] for s in STATUSES}

    build_status = collections.Counter(
        _status(node["result"]) if node else "unknown" for node in builds.values()
    )
    # Boot failures first, then the most recent.
    failures.sort(key=lambda f: f["time"] or "", reverse=True)
    failures.sort(key=lambda f: f["kind"] != "boot")
    shown = failures[:max_failures] if max_failures else failures

    by_test = collections.defaultdict(list)
    for f in failures:
        by_test[(f["kind"], f["path"])].append(f)
    top_failing = [
        {
            "kind": kind,
            "path": path,
            "failures": len(fails),
            "platforms": len({f["platform"] for f in fails}),
            "branches": len({(f["tree"], f["branch"]) for f in fails}),
            "last_time": max(f["time"] or "" for f in fails),
            "log_url": next((f["log_url"] for f in fails if f["log_url"]), None),
        }
        for (kind, path), fails in sorted(
            by_test.items(), key=lambda item: (-len(item[1]), item[0])
        )[:10]
    ]

    return {
        "lab": lab,
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "generated": now.isoformat(),
        "tests_complete": tests_complete,
        "summary": {
            "jobs": len(jobs),
            "job_outcomes": dict(job_outcomes.most_common()),
            "builds": len(builds),
            "build_status": dict(build_status),
            "branches": len(branches),
            "platforms": len(platforms),
            "boots": {s: boots[s] for s in BOOT_STATUSES + ("n/a",)},
            "tests": tests,
            "failures": len(failures),
            "failures_with_log": sum(1 for f in failures if f["log_url"]),
        },
        "branches": ordered(branches, lambda k: {"tree": k[0], "branch": k[1]}),
        "platforms": ordered(platforms, lambda k: {"platform": k}),
        "incomplete_reasons": [
            {"outcome": o, "error_code": c, "error_msg": m, "jobs": n}
            for (o, c, m), n in reasons.most_common(10)
        ],
        "top_failing_tests": top_failing,
        "failures": shown,
    }


def lab_report_filters(tree=None, branch=None, platform=None, arch=None):
    """Return Maestro 'field=value' filters for the optional report filters."""
    fields = (
        ("data.kernel_revision.tree", tree),
        ("data.kernel_revision.branch", branch),
        ("data.platform", platform),
        ("data.arch", arch),
    )
    return [f"{field}={value}" for field, value in fields if value]


def fetch_lab_report(
    api_url,
    lab,
    start,
    end,
    *,
    tree=None,
    branch=None,
    platform=None,
    arch=None,
    full=None,
    max_failures=20,
    progress=True,
    dashboard_url="https://dashboard.kernelci.org",
):
    """Fetch and aggregate the report of ``lab`` for [start, end)."""
    source = MaestroLabSource(
        api_url or MAESTRO_API_DEFAULT,
        lab,
        lab_report_filters(tree, branch, platform, arch),
        progress,
    )
    nodes, test_counts, test_totals = collect_lab_nodes(source, start, end, full)
    return build_lab_report(
        nodes,
        lab,
        start,
        end,
        test_counts=test_counts,
        test_totals=test_totals,
        max_failures=max_failures,
        dashboard_url=dashboard_url,
    )


def discover_labs(
    api_url,
    start,
    end,
    *,
    tree=None,
    branch=None,
    platform=None,
    arch=None,
    count=False,
    progress=True,
):
    """List the labs with jobs that finished in [start, end).

    Returns ``[{"lab": name, "jobs": count or None}]``, sorted by name, or by
    job count when ``count`` is set.
    """
    filters = lab_report_filters(tree, branch, platform, arch)
    source = MaestroLabSource(api_url or MAESTRO_API_DEFAULT, None, filters, progress)
    source._note("Looking for labs")
    labs = [{"lab": name, "jobs": None} for name in source.runtimes(start, end)]
    if count:
        for entry in labs:
            source._note(f"  counting jobs of {entry['lab']}")
            entry["jobs"] = MaestroLabSource(
                source.api_url, entry["lab"], filters, False
            ).count(["kind=job"], "updated", start, end)
        labs.sort(key=lambda entry: (-entry["jobs"], entry["lab"]))
    return labs


def fetch_all_lab_reports(
    api_url,
    start,
    end,
    *,
    exclude=(),
    tree=None,
    branch=None,
    platform=None,
    arch=None,
    full=None,
    max_failures=20,
    progress=True,
    dashboard_url="https://dashboard.kernelci.org",
):
    """Report every lab with jobs in [start, end), one lab at a time.

    Labs in ``ALL_LABS_EXCLUDE`` and ``exclude`` are skipped. A lab that
    cannot be fetched is listed in ``errors`` and does not stop the others.
    """
    filters = dict(tree=tree, branch=branch, platform=platform, arch=arch)
    names = [
        entry["lab"]
        for entry in discover_labs(api_url, start, end, progress=progress, **filters)
    ]
    skip = set(ALL_LABS_EXCLUDE) | set(exclude)
    result = {
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "generated": datetime.now(timezone.utc).isoformat(),
        "labs": [],
        "skipped": [name for name in names if name in skip],
        "errors": [],
    }
    todo = [name for name in names if name not in skip]
    for i, name in enumerate(todo, 1):
        if progress:
            kci_log(f"Lab {i}/{len(todo)}: {name}")
        try:
            result["labs"].append(
                fetch_lab_report(
                    api_url,
                    name,
                    start,
                    end,
                    full=full,
                    max_failures=max_failures,
                    progress=progress,
                    dashboard_url=dashboard_url,
                    **filters,
                )
            )
        except MaestroApiError as exc:
            logging.error(f"Lab {name} failed: {exc}")
            result["errors"].append({"lab": name, "error": exc.message})
    return result
