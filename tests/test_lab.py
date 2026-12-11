import importlib
import json
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import Mock

import click
import pytest
import requests
from click.testing import CliRunner

from kcidev import KciDevError, KernelCIClient
from kcidev.libs import lab as lab_lib
from kcidev.libs.dashboard import resolve_time_range
from kcidev.libs.maestro_common import MaestroApiError
from kcidev.subcommands.results import results

UTC = timezone.utc
NOW = datetime(2026, 11, 20, tzinfo=UTC)
# The package exports the click command as "lab", hiding the module
lab_cmd = importlib.import_module("kcidev.subcommands.results.lab")

LAB = "lab-boards"
EDGE_LAB = "lab-edge"
JOBS_ONLY_LAB = "lab-jobs-only"
# Runtime of builds, left out of --all-labs reports
BUILD_LAB = "k8s-all"


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def report_of(raw, lab, start, end, **kwargs):
    nodes = {n["id"]: lab_lib.slim_node(n) for n in raw}
    return lab_lib.build_lab_report(nodes, lab, start, end, now=NOW, **kwargs)


def by(rows, key, value):
    return next(r for r in rows if r[key] == value)


def log_of(node_id):
    return f"https://files.example/{node_id}/log.txt.gz"


class FakeMaestro:
    """Serve nodes like /latest/nodes/fast, /latest/count and /latest/node."""

    def __init__(self, nodes, fail_offsets_above=None):
        self.nodes = {n["id"]: n for n in nodes}
        self.fail_offsets_above = fail_offsets_above
        self.queries = []

    @staticmethod
    def _field(node, key):
        value = node
        for part in key.split("."):
            value = (value or {}).get(part)
        return value

    def _match(self, node, filters):
        for item in filters:
            key, value = item.split("=", 1)
            key, _, op = key.partition("__")
            actual = self._field(node, key)
            if op == "gte" and not (actual or "") >= value:
                return False
            if op == "lt" and not (actual or "") < value:
                return False
            if op == "ne":
                if (value in actual) if isinstance(actual, list) else actual == value:
                    return False
            if op == "nin" and actual in value.split(","):
                return False
            if not op and actual != value:
                return False
        return True

    def get_nodes(self, url, limit, offset, filters, paginate, timeout=30):
        self.queries.append(list(filters))
        if self.fail_offsets_above is not None and offset > self.fail_offsets_above:
            error = requests.exceptions.HTTPError(response=Mock(status_code=504))
            raise MaestroApiError("timeout") from error
        found = [n for n in self.nodes.values() if self._match(n, filters)]
        return found[offset : offset + limit]

    def count(self, url, filters, timeout=120):
        return sum(1 for n in self.nodes.values() if self._match(n, filters))

    def get_node(self, url, node_id):
        if node_id not in self.nodes:
            raise MaestroApiError(f"Node {node_id} not found")
        return self.nodes[node_id]

    def install(self, monkeypatch):
        monkeypatch.setattr(lab_lib, "maestro_get_nodes", self.get_nodes)
        monkeypatch.setattr(lab_lib, "maestro_count_nodes", self.count)
        monkeypatch.setattr(lab_lib, "maestro_get_node", self.get_node)
        return self


def kbuild(node_id, result="pass"):
    return {
        "id": node_id,
        "kind": "kbuild",
        "name": "kbuild-gcc-14-arm64",
        "path": ["checkout", "kbuild-gcc-14-arm64"],
        "parent": None,
        "result": result,
        "data": {"runtime": BUILD_LAB},
        "created": "2026-11-09T10:00:00",
        "updated": "2026-11-09T11:00:00",
    }


def node(kind, name, parent, result="pass", *, node_id=None, log=False, **fields):
    """A Maestro node below ``parent`` (a node dict) in the shape of the API.

    Lab nodes inherit the lab, platform, kernel revision and creation time
    of a lab parent; ``fields`` override them. Ids default to the parent id
    and the name, and ``log`` adds a log artifact.
    """
    inherited = parent["data"] if parent and parent["kind"] != "kbuild" else {}
    revision = inherited.get("kernel_revision", {})
    fields = {
        "runtime": inherited.get("runtime", LAB),
        "platform": inherited.get("platform", "board-a"),
        "arch": inherited.get("arch", "arm64"),
        "tree": revision.get("tree", "mainline"),
        "branch": revision.get("branch", "master"),
        "commit": revision.get("commit", "c0ffee"),
        "created": parent["updated"] if inherited else "2026-11-09T12:00:00",
        **fields,
    }
    created = fields.pop("created")
    updated = fields.pop("updated", created)
    node_id = node_id or f"{parent['id']}.{name}"
    timeout = datetime.fromisoformat(created) + timedelta(hours=6)
    return {
        "id": node_id,
        "kind": kind,
        "name": name,
        "group": parent["group"] if inherited else name,
        "path": [*(parent["path"] if parent else ["checkout"]), name],
        "parent": parent["id"] if parent else None,
        "state": "running" if result is None else "done",
        "result": result,
        "created": created,
        "updated": updated,
        "timeout": timeout.isoformat(),
        "data": {
            "runtime": fields.pop("runtime"),
            "platform": fields.pop("platform"),
            "arch": fields.pop("arch"),
            "kernel_revision": {
                "tree": fields.pop("tree"),
                "branch": fields.pop("branch"),
                "commit": fields.pop("commit"),
            },
            **fields,
        },
        "artifacts": {"lava_log": log_of(node_id)} if log else {},
    }


def job(parent, name, result="pass", **fields):
    return node("job", name, parent, result, **fields)


def lab_test(parent, name, result="pass", **fields):
    return node("test", name, parent, result, **fields)


def setup(parent, login="pass", **fields):
    """The setup step of a lab job with its login (boot) and kernelmsg tests."""
    step = job(parent, "setup", login, **fields)
    return [step, lab_test(step, "login", login), lab_test(step, "kernelmsg")]


def suite(parent, results, **fields):
    """The test suite step of a lab job with tests given as {name: result}."""
    step = job(
        parent,
        parent["name"],
        "fail" if "fail" in results.values() else "pass",
        **fields,
    )
    return [step, *(lab_test(step, name, result) for name, result in results.items())]


def lab_nodes():
    """A board lab: five jobs of one build, with boots, tests and failures.

    Jobs: alpha and beta fail tests on board-a; a second alpha does not
    boot on board-b and is incomplete; a third alpha on board-c never
    finished; gamma passes on board-d. board-a has 5 failed, 4 passed and 4
    skipped tests.
    """
    build = kbuild("build")
    alpha = job(
        build,
        "kselftest-alpha",
        "fail",
        node_id="alpha",
        updated="2026-11-09T13:00:00",
        log=True,
    )
    beta = job(
        build,
        "kselftest-beta",
        "fail",
        node_id="beta",
        updated="2026-11-09T13:30:00",
        log=True,
    )
    unbooted = job(
        build,
        "kselftest-alpha",
        "incomplete",
        node_id="unbooted",
        platform="board-b",
        updated="2026-11-09T13:45:00",
        error_code="Job",
        error_msg="auto-login-action timed out after 209 seconds",
        log=True,
    )
    stuck = job(
        build,
        "kselftest-alpha",
        None,
        node_id="stuck",
        platform="board-c",
        updated="2026-11-09T12:05:00",
    )
    gamma = job(
        build,
        "kselftest-gamma",
        node_id="gamma",
        platform="board-d",
        updated="2026-11-09T15:30:00",
        log=True,
    )
    return [
        alpha,
        *setup(alpha, created="2026-11-09T12:10:00"),
        *suite(
            alpha,
            {"t-fail-1": "fail", "t-pass-1": "pass", "t-skip-1": "skip"},
            created="2026-11-09T12:50:00",
        ),
        beta,
        *setup(beta, created="2026-11-09T13:00:00"),
        *suite(
            beta,
            {
                **{f"t-fail-{i}": "fail" for i in range(2, 6)},
                **{f"t-pass-{i}": "pass" for i in range(2, 5)},
                **{f"t-skip-{i}": "skip" for i in range(2, 5)},
            },
            created="2026-11-09T13:20:00",
        ),
        unbooted,
        *setup(unbooted, "fail", created="2026-11-09T13:30:00"),
        stuck,
        gamma,
        *setup(gamma, created="2026-11-09T15:00:00"),
    ]


def edge_lab_nodes():
    """A lab on 2026-11-12 with results of a job that finished the day before.

    Two baseline builds boot on three boards (pass, fail, and incomplete
    without a login); an ltp job finished on 2026-11-11 but posted 6 passed
    tests on 2026-11-12.
    """
    day = dict(runtime=EDGE_LAB, created="2026-11-12T00:00:00")
    riscv, arm64, ltp_build = (
        kbuild("riscv-build"),
        kbuild("arm64-build"),
        kbuild("ltp-build"),
    )
    passed = job(
        riscv,
        "baseline-riscv",
        node_id="passed",
        arch="riscv",
        platform="board-r",
        log=True,
        **day,
    )
    failed = job(
        arm64,
        "baseline-arm64",
        "fail",
        node_id="failed",
        platform="board-x",
        updated="2026-11-12T13:33:00",
        log=True,
        **day,
    )
    incomplete = job(
        arm64,
        "baseline-arm64",
        "incomplete",
        node_id="incomplete",
        platform="board-y",
        updated="2026-11-12T01:04:00",
        error_msg="bootloader error",
        log=True,
        **day,
    )
    ltp = job(
        ltp_build,
        "ltp",
        node_id="ltp",
        platform="board-z",
        created="2026-11-11T22:00:00",
        updated="2026-11-11T23:00:00",
        runtime=EDGE_LAB,
        log=True,
    )
    tests = {f"fsx{i}": "pass" for i in range(6)}
    return [
        riscv,
        arm64,
        ltp_build,
        passed,
        *setup(passed),
        failed,
        *setup(failed, "fail", created="2026-11-12T13:33:00"),
        incomplete,
        ltp,
        *suite(
            ltp, tests, created="2026-11-12T00:00:00", updated="2026-11-12T00:05:00"
        ),
    ]


def jobs_only_lab_nodes():
    """A lab whose jobs post no setup step: baseline jobs tell the boot."""
    day = dict(runtime=JOBS_ONLY_LAB, created="2026-11-12T00:00:00")
    return [
        job(
            kbuild("b1"),
            "kselftest-arm64",
            node_id="kselftest",
            updated="2026-11-12T01:04:00",
            log=True,
            **day,
        ),
        job(
            kbuild("b2"),
            "baseline-arm64",
            "fail",
            node_id="baseline-fail",
            updated="2026-11-12T04:27:00",
            log=True,
            **day,
        ),
        job(
            kbuild("b3"),
            "baseline-arm",
            "incomplete",
            node_id="baseline-incomplete",
            arch="arm",
            updated="2026-11-12T06:01:00",
            error_code="node_timeout",
            error_msg="Node timed-out",
            **day,
        ),
    ]


def build_lab_nodes():
    """The build runtime: four kselftest build jobs, one with 3 of 6 failing."""
    day = dict(
        runtime=BUILD_LAB,
        platform="kubernetes",
        arch="x86_64",
        created="2026-11-12T10:00:00",
        updated="2026-11-12T11:00:00",
    )
    jobs = [
        job(
            kbuild(f"b{i}"),
            f"kbuild-{i}-kselftest",
            node_id=f"kselftest-{i}",
            log=True,
            **day,
        )
        for i in range(4)
    ]
    results = {
        f"build.kselftest.{name}": r
        for name, r in [
            ("a", "fail"),
            ("b", "fail"),
            ("c", "fail"),
            ("d", "pass"),
            ("e", "pass"),
            ("f", "pass"),
        ]
    }
    return [
        *jobs,
        *(
            lab_test(jobs[0], name, r, created="2026-11-12T10:05:00")
            for name, r in results.items()
        ),
    ]


# Time range options


@pytest.mark.parametrize(
    "kwargs,start,end",
    [
        ({"last_week": True}, utc(2026, 11, 16), utc(2026, 11, 23)),
        ({"days": 2}, utc(2026, 11, 23, 8), utc(2026, 11, 25, 8)),
        ({}, utc(2026, 11, 18, 8), utc(2026, 11, 25, 8)),
        (
            {"start_date": "2026-11-01", "end_date": "2026-11-15"},
            utc(2026, 11, 1),
            utc(2026, 11, 16),
        ),
        (
            {"start_date": "2026-11-01", "end_date": "2026-11-15T12:00:00Z"},
            utc(2026, 11, 1),
            utc(2026, 11, 15, 12),
        ),
    ],
)
def test_resolve_time_range(kwargs, start, end):
    now = utc(2026, 11, 25, 8)  # a Wednesday
    assert resolve_time_range(**kwargs, inclusive_end_date=True, now=now) == (
        start,
        end,
    )


def test_resolve_time_range_keeps_exclusive_end_by_default():
    assert resolve_time_range(start_date="2026-11-01", end_date="2026-11-15") == (
        utc(2026, 11, 1),
        utc(2026, 11, 15),
    )


def test_last_week_on_a_monday_is_the_week_before():
    start, end = resolve_time_range(last_week=True, now=utc(2026, 11, 23, 0, 30))
    assert (start, end) == (utc(2026, 11, 16), utc(2026, 11, 23))


@pytest.mark.parametrize(
    "kwargs,message",
    [
        ({"last_week": True, "days": 3}, "--last-week"),
        (
            {"last_week": True, "start_date": "2026-11-01", "end_date": "2026-11-02"},
            "--last-week",
        ),
        ({"start_date": "2026-11-01"}, "used together"),
        ({"start_date": "2026-11-05", "end_date": "2026-11-01"}, "later than"),
    ],
)
def test_resolve_time_range_errors(kwargs, message):
    with pytest.raises(click.UsageError, match=message):
        resolve_time_range(**kwargs)


# Aggregation

WEEK = (utc(2026, 11, 9), utc(2026, 11, 16))


def test_lab_report():
    report = report_of(lab_nodes(), LAB, *WEEK)
    summary = report["summary"]
    assert summary["jobs"] == 5
    assert summary["job_outcomes"] == {
        "fail": 2,
        "pass": 1,
        "incomplete": 1,
        "stuck": 1,
    }
    assert summary["boots"] == {
        "pass": 3,
        "fail": 1,
        "inconclusive": 0,
        "running": 1,
        "n/a": 0,
    }
    assert summary["failures"] == summary["failures_with_log"] == 6
    assert not report["tests_complete"]

    branch = by(report["branches"], "branch", "master")
    assert (branch["tree"], branch["jobs"], branch["builds"]) == ("mainline", 5, 1)
    assert branch["tests"] == {"pass": None, "fail": 5, "inconclusive": None}

    assert by(report["platforms"], "platform", "board-b")["boots"]["fail"] == 1
    boot = by(report["failures"], "kind", "boot")
    assert boot["platform"] == "board-b"
    assert boot["path"] == "kselftest-alpha.setup.login"
    assert boot["log_url"] == log_of("unbooted")

    failed = by(report["failures"], "id", "alpha.kselftest-alpha.t-fail-1")
    assert failed["path"] == "kselftest-alpha.t-fail-1"
    assert failed["log_url"] == log_of("alpha")

    assert report["incomplete_reasons"] == [
        {
            "outcome": "incomplete",
            "error_code": "Job",
            "error_msg": "auto-login-action timed out after N seconds",
            "jobs": 1,
        },
        {"outcome": "stuck", "error_code": "-", "error_msg": "-", "jobs": 1},
    ]


def test_running_job_before_timeout_is_not_stuck():
    raw = lab_nodes()
    report = report_of(raw, LAB, *WEEK)
    assert report["summary"]["job_outcomes"]["stuck"] == 1
    by(raw, "id", "stuck")["timeout"] = "2026-11-21T00:00:00"
    report = report_of(raw, LAB, *WEEK)
    assert report["summary"]["job_outcomes"]["running"] == 1
    assert "stuck" not in report["summary"]["job_outcomes"]


def test_failures_list_boots_first_then_newest():
    report = report_of(lab_nodes(), LAB, *WEEK, max_failures=3)
    assert report["summary"]["failures"] == 6
    failures = report["failures"]
    assert [f["kind"] for f in failures] == ["boot", "test", "test"]
    assert failures[1]["time"] >= failures[2]["time"]
    assert failures[1]["job"] == "kselftest-beta"


def test_top_failing_tests():
    raw = lab_nodes()
    # The same test fails on a second board
    other = job(kbuild("build"), "kselftest-alpha", "fail", node_id="other")
    raw += [other, *suite(other, {"t-fail-1": "fail"}, platform="board-e")]
    report = report_of(raw, LAB, *WEEK)
    top = report["top_failing_tests"][0]
    assert top["path"] == "kselftest-alpha.t-fail-1"
    assert (top["failures"], top["platforms"], top["branches"]) == (2, 2, 1)
    assert top["log_url"] == log_of("alpha")


def test_range_excludes_jobs_finished_outside_it():
    report = report_of(lab_nodes(), LAB, utc(2026, 11, 9), utc(2026, 11, 9, 14))
    # gamma finished at 15:30. The stuck job has no result, so it counts
    # when created. Tests count by result time.
    assert report["summary"]["jobs"] == 4
    assert report["summary"]["failures"] == 6

    report = report_of(lab_nodes(), LAB, utc(2026, 11, 9), utc(2026, 11, 9, 13, 10))
    assert report["summary"]["failures"] == 1


def test_full_mode_merges_test_counts():
    counts = {
        ("mainline", "master", "board-a", "pass"): 10,
        ("mainline", "master", "board-a", "inconclusive"): 4,
    }
    # In full mode only failed and boot tests are kept as nodes.
    raw = [
        n
        for n in lab_nodes()
        if n["kind"] != "test" or n["result"] == "fail" or "setup" in n["path"]
    ]
    report = report_of(raw, LAB, *WEEK, test_counts=counts)
    assert report["tests_complete"]
    expected = {"pass": 10, "fail": 5, "inconclusive": 4}
    assert by(report["platforms"], "platform", "board-a")["tests"] == expected
    assert report["summary"]["tests"] == expected


def test_count_mode_uses_lab_totals():
    totals = {"pass": 100, "fail": 5, "inconclusive": 7}
    report = report_of(lab_nodes(), LAB, *WEEK, test_totals=totals)
    assert report["summary"]["tests"] == totals


def test_job_only_lab_boots_from_baseline_jobs():
    report = report_of(
        jobs_only_lab_nodes(), JOBS_ONLY_LAB, utc(2026, 11, 12), utc(2026, 11, 13)
    )
    assert report["summary"]["boots"] == {
        "pass": 0,
        "fail": 1,
        "inconclusive": 1,
        "running": 0,
        "n/a": 1,
    }
    failure = report["failures"][0]
    assert failure["kind"] == "boot"
    assert failure["log_url"] == log_of("baseline-fail")


def test_lab_without_boards_has_no_boots():
    report = report_of(
        build_lab_nodes(), BUILD_LAB, utc(2026, 11, 12), utc(2026, 11, 13)
    )
    assert report["summary"]["boots"]["n/a"] == report["summary"]["jobs"] == 4
    assert all(p["boots"] is None for p in report["platforms"])
    assert report["summary"]["failures"] == 3
    assert all(f["kind"] == "test" for f in report["failures"])


# Fetching


def test_collect_fetches_window_edge_parents(monkeypatch):
    FakeMaestro(edge_lab_nodes()).install(monkeypatch)
    source = lab_lib.MaestroLabSource("https://api", EDGE_LAB, progress=False)
    day = (utc(2026, 11, 12), utc(2026, 11, 13))

    nodes, counts, totals = lab_lib.collect_lab_nodes(source, *day)
    # The ltp job finished before the range, so it is only fetched by id.
    assert {"ltp", "ltp-build"} <= set(nodes)
    assert counts is not None and totals is None  # small lab: full mode
    report = lab_lib.build_lab_report(
        nodes, EDGE_LAB, *day, test_counts=counts, now=NOW
    )
    assert report["summary"]["tests"] == {"pass": 6, "fail": 0, "inconclusive": 0}
    assert by(report["platforms"], "platform", "board-z")["tests"]["pass"] == 6
    assert report["summary"]["jobs"] == 3
    assert report["summary"]["builds"] == 2
    assert report["summary"]["build_status"] == {"pass": 2}
    assert report["summary"]["boots"] == {
        "pass": 1,
        "fail": 1,
        "inconclusive": 1,
        "running": 0,
        "n/a": 0,
    }


def test_collect_keeps_logins_before_range_of_jobs_finished_in_it(monkeypatch):
    late = job(
        kbuild("build"),
        "baseline-arm64",
        node_id="late",
        runtime=EDGE_LAB,
        created="2026-11-11T20:00:00",
        updated="2026-11-12T02:00:00",
    )
    # Its login, and that of a job that is not in the range
    booted = setup(late, created="2026-11-11T21:00:00")
    other = job(kbuild("build"), "baseline-riscv", node_id="other", runtime=EDGE_LAB)
    other_boot = setup(other, created="2026-11-11T21:00:00")
    FakeMaestro([late, *booted, other, *other_boot]).install(monkeypatch)
    source = lab_lib.MaestroLabSource("https://api", EDGE_LAB, progress=False)
    nodes, _, _ = lab_lib.collect_lab_nodes(
        source, utc(2026, 11, 12), utc(2026, 11, 13)
    )
    assert booted[1]["id"] in nodes and other_boot[1]["id"] not in nodes
    report = lab_lib.build_lab_report(
        nodes, EDGE_LAB, utc(2026, 11, 12), utc(2026, 11, 13), now=NOW
    )
    assert report["summary"]["boots"]["pass"] == 1


def test_collect_count_mode_downloads_failed_tests_only(monkeypatch):
    maestro = FakeMaestro(lab_nodes()).install(monkeypatch)
    monkeypatch.setattr(lab_lib, "AUTO_FULL_LIMIT", 3)
    source = lab_lib.MaestroLabSource(
        "https://api", LAB, ["data.platform=board-a"], False
    )
    nodes, counts, totals = lab_lib.collect_lab_nodes(
        source, utc(2026, 11, 9), utc(2026, 11, 10)
    )
    assert counts is None
    assert totals == {"pass": 4, "fail": 5, "inconclusive": 4}
    tests = [n for n in nodes.values() if n["kind"] == "test"]
    assert all(n["result"] == "fail" or n["name"] == "login" for n in tests)
    assert all("data.platform=board-a" in q for q in maestro.queries)
    assert all(f"data.runtime={LAB}" in q for q in maestro.queries)


def test_windows_split_on_deep_offsets(monkeypatch):
    monkeypatch.setattr(lab_lib, "PAGE_SIZE", 2)
    monkeypatch.setattr(lab_lib, "MAX_OFFSET", 4)
    monkeypatch.setattr(lab_lib, "MIN_WINDOW", timedelta(seconds=1))
    jobs = [n for n in lab_nodes() if n["kind"] == "job"]
    maestro = FakeMaestro(jobs, fail_offsets_above=2).install(monkeypatch)
    source = lab_lib.MaestroLabSource("https://api", LAB, progress=False)
    nodes = list(
        source.nodes(["kind=job"], "updated", utc(2026, 11, 9), utc(2026, 11, 10))
    )
    assert sorted(n["id"] for n in nodes) == sorted(maestro.nodes)
    assert len(maestro.queries) > 3


def test_windows_do_not_split_on_client_errors(monkeypatch):
    def get_nodes(*args, **kwargs):
        error = requests.exceptions.HTTPError(response=Mock(status_code=400))
        raise MaestroApiError("bad request") from error

    monkeypatch.setattr(lab_lib, "maestro_get_nodes", get_nodes)
    source = lab_lib.MaestroLabSource("https://api", "x", progress=False)
    with pytest.raises(MaestroApiError, match="bad request"):
        list(source.nodes(["kind=job"], "updated", utc(2026, 11, 9), utc(2026, 11, 10)))


# CLI and library


@pytest.fixture
def board_lab(monkeypatch):
    # Relative ranges such as --days count back from NOW, not the real clock
    monkeypatch.setattr(
        lab_cmd, "resolve_time_range", partial(resolve_time_range, now=NOW)
    )
    return FakeMaestro([kbuild("build"), *lab_nodes()]).install(monkeypatch)


def test_cli_json(board_lab):
    result = CliRunner().invoke(
        results,
        [
            "lab",
            "--name",
            LAB,
            "--start-date",
            "2026-11-09",
            "--end-date",
            "2026-11-15",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["range"] == {
        "start": "2026-11-09T00:00:00+00:00",
        "end": "2026-11-16T00:00:00+00:00",
    }
    assert report["summary"]["jobs"] == 5
    assert report["summary"]["build_status"] == {"pass": 1}
    assert report["tests_complete"]


def test_cli_date_is_one_day(board_lab):
    result = CliRunner().invoke(
        results,
        ["lab", "--name", LAB, "--date", "2026-11-12", "--json"],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["range"] == {
        "start": "2026-11-12T00:00:00+00:00",
        "end": "2026-11-13T00:00:00+00:00",
    }


def test_cli_table(board_lab):
    result = CliRunner().invoke(
        results,
        ["lab", "--name", LAB, "--days", "14", "--max-failures", "1"],
    )
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert f"Lab: {LAB}" in out
    assert "Branches tested (1)" in out and "master" in out
    assert "Platforms (4)" in out and "board-b" in out
    assert "Failures (showing 1 of 6, boots first, use --max-failures to change)" in out
    assert "auto-login-action timed out" in out
    assert "Most failing tests (top 10)" in out


def test_cli_warns_on_unknown_lab(board_lab):
    result = CliRunner().invoke(
        results, ["lab", "--name", "lab-unknown", "--days", "1"]
    )
    assert result.exit_code == 0, result.output
    assert "No results for lab 'lab-unknown'" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["--last-week", "--days", "3"],
        ["--start-date", "2026-11-01"],
        ["--days", "0"],
        ["--date", "2026-11-01", "--days", "3"],
        ["--date", "2026-11-01", "--last-week"],
        ["--date", "2026-11-01", "--start-date", "2026-11-01"],
        ["--date", "2026-11-01T00:00:00Z"],
        ["--date", "2026-13-01"],
        [],
    ],
)
def test_cli_rejects_bad_options_without_request(board_lab, args):
    name = [] if not args else ["--name", LAB]
    result = CliRunner().invoke(results, ["lab", *name, *args])
    assert result.exit_code == 2, result.output
    assert not board_lab.queries


def test_client_lab_report(board_lab):
    report = KernelCIClient().get_lab_report(
        LAB, start_date="2026-11-09", end_date="2026-11-15"
    )
    assert report["summary"]["jobs"] == 5
    assert report["failures"][0]["dashboard_url"].startswith(
        "https://dashboard.kernelci.org/test/maestro:"
    )


def test_client_lab_report_range_error(board_lab):
    with pytest.raises(KciDevError, match="Invalid lab report range"):
        KernelCIClient().get_lab_report("lab", start_date="2026-11-09")


# All labs


@pytest.fixture
def many_labs(monkeypatch):
    raw = [
        kbuild("build"),
        *lab_nodes(),
        *edge_lab_nodes(),
        *jobs_only_lab_nodes(),
        *build_lab_nodes(),
    ]
    return FakeMaestro(raw).install(monkeypatch)


ALL_LABS = sorted([LAB, EDGE_LAB, JOBS_ONLY_LAB, BUILD_LAB])
REPORTED_LABS = sorted([LAB, EDGE_LAB, JOBS_ONLY_LAB])


def test_discover_labs(many_labs):
    labs = lab_lib.discover_labs(
        "https://api", utc(2026, 11, 9), utc(2026, 11, 13), progress=False
    )
    assert [entry["lab"] for entry in labs] == ALL_LABS
    assert all(entry["jobs"] is None for entry in labs)
    # One query per lab found plus one per day, not one per job.
    assert len(many_labs.queries) == len(ALL_LABS) + 4


def test_discover_labs_with_filter_and_counts(many_labs):
    labs = lab_lib.discover_labs(
        "https://api",
        utc(2026, 11, 9),
        utc(2026, 11, 13),
        arch="arm64",
        count=True,
        progress=False,
    )
    assert labs[0] == {"lab": LAB, "jobs": 11}
    assert BUILD_LAB not in [entry["lab"] for entry in labs]


def test_all_lab_reports_skip_exclude_and_errors(many_labs, monkeypatch):
    fetch = lab_lib.fetch_lab_report

    def fetch_or_fail(api_url, lab, *args, **kwargs):
        if lab == EDGE_LAB:
            raise MaestroApiError("server unavailable")
        return fetch(api_url, lab, *args, **kwargs)

    monkeypatch.setattr(lab_lib, "fetch_lab_report", fetch_or_fail)
    result = lab_lib.fetch_all_lab_reports(
        "https://api",
        utc(2026, 11, 9),
        utc(2026, 11, 13),
        exclude=[JOBS_ONLY_LAB],
        progress=False,
    )
    assert [r["lab"] for r in result["labs"]] == [LAB]
    assert result["skipped"] == sorted([BUILD_LAB, JOBS_ONLY_LAB])
    assert result["errors"] == [{"lab": EDGE_LAB, "error": "server unavailable"}]


ALL_RANGE = ["--start-date", "2026-11-09", "--end-date", "2026-11-12"]


def test_cli_all_labs_summary(many_labs):
    result = CliRunner().invoke(
        results, ["lab", "--all-labs", "--summary-only", *ALL_RANGE]
    )
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "All labs" in out
    for name in REPORTED_LABS:
        assert name in out
    assert f"Skipped: {BUILD_LAB}" in out
    assert "Branches tested" not in out


def test_cli_all_labs_full_and_json(many_labs):
    result = CliRunner().invoke(results, ["lab", "--all-labs", *ALL_RANGE])
    assert result.exit_code == 0, result.output
    assert result.stdout.count("Branches tested") == 3

    result = CliRunner().invoke(results, ["lab", "--all-labs", "--json", *ALL_RANGE])
    data = json.loads(result.stdout)
    assert [r["lab"] for r in data["labs"]] == REPORTED_LABS
    assert data["errors"] == []


def test_cli_all_labs_exit_code_on_errors(many_labs, monkeypatch):
    def fail(*args, **kwargs):
        raise MaestroApiError("server unavailable")

    monkeypatch.setattr(lab_lib, "fetch_lab_report", fail)
    result = CliRunner().invoke(results, ["lab", "--all-labs", *ALL_RANGE])
    assert result.exit_code == 1
    for name in REPORTED_LABS:
        assert f"Lab {name} failed: server unavailable" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["--name", "lab-a", "--all-labs"],
        ["--name", "lab-a", "--exclude", "lab-a"],
        ["--name", "lab-a", "--summary-only"],
    ],
)
def test_cli_all_labs_option_errors(many_labs, args):
    result = CliRunner().invoke(results, ["lab", *args, "--days", "1"])
    assert result.exit_code == 2, result.output
    assert not many_labs.queries


def test_cli_labs(many_labs):
    result = CliRunner().invoke(results, ["labs", *ALL_RANGE])
    assert result.exit_code == 0, result.output
    assert result.stdout.split() == ALL_LABS

    result = CliRunner().invoke(results, ["labs", "--count", "--json", *ALL_RANGE])
    data = json.loads(result.stdout)
    assert data["labs"][0] == {"lab": LAB, "jobs": 11}
    assert {entry["lab"] for entry in data["labs"]} == set(ALL_LABS)


def test_client_lab_names_and_all_reports(many_labs):
    client = KernelCIClient()
    names = client.get_lab_names(start_date="2026-11-09", end_date="2026-11-12")
    assert [entry["lab"] for entry in names] == ALL_LABS
    result = client.get_all_lab_reports(
        start_date="2026-11-09", end_date="2026-11-12", exclude=[EDGE_LAB]
    )
    assert [r["lab"] for r in result["labs"]] == [LAB, JOBS_ONLY_LAB]
