"""Check the Maestro API behaviours that lab reports rely on.

These tests query the live API, so they are skipped unless
KCIDEV_LIVE_TESTS=1. Nothing is pinned: the time range is the last few hours
and the lab is the runtime of a recent boot. KCIDEV_MAESTRO_URL selects
another API and KCIDEV_LIVE_LAB a lab.

    KCIDEV_LIVE_TESTS=1 pytest --import-mode importlib tests/test_lab_live.py
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

from kcidev.libs import lab as lab_lib
from kcidev.libs.maestro_common import (
    maestro_count_nodes,
    maestro_get_node,
    maestro_get_nodes,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("KCIDEV_LIVE_TESTS") != "1",
    reason="queries the live Maestro API; set KCIDEV_LIVE_TESTS=1",
)

API = os.environ.get("KCIDEV_MAESTRO_URL", lab_lib.MAESTRO_API_DEFAULT)
TIMEOUT = lab_lib.REQUEST_TIMEOUT
# Leave an hour for results to settle, and look back far enough to find boots
END = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
END -= timedelta(hours=1)
START = END - timedelta(hours=6)


def in_range(field):
    return [
        f"{field}__gte={lab_lib._iso(START)}",
        f"{field}__lt={lab_lib._iso(END)}",
    ]


def one(filters):
    nodes = maestro_get_nodes(API, 1, 0, filters, True, TIMEOUT)
    return nodes[0] if nodes else None


@pytest.fixture(scope="module")
def login():
    """A recent boot (setup/login test) of a board lab."""
    lab = os.environ.get("KCIDEV_LIVE_LAB")
    labs = (
        [f"data.runtime={lab}"]
        if lab
        else [f"data.runtime__nin={','.join(lab_lib.ALL_LABS_EXCLUDE)}"]
    )
    node = one(["kind=test", "name=login", *labs, *in_range("created")])
    if node is None:
        pytest.skip(f"no boots between {START} and {END}")
    return node


@pytest.fixture(scope="module")
def lab(login):
    return login["data"]["runtime"]


def test_node_has_the_fields_reports_read(login):
    slim = lab_lib.slim_node(login)
    for key in ("id", "kind", "name", "group", "parent", "state", "created"):
        assert slim[key], key
    for key in ("runtime", "platform", "arch", "tree", "branch", "commit"):
        assert slim[key], key
    assert isinstance(login["path"], list)
    for key in ("created", "updated", "timeout"):
        assert lab_lib._parse_ts(login[key]).tzinfo is not None, key


def test_login_is_a_setup_test_below_a_lab_job(login, lab):
    assert lab_lib.is_setup_test(lab_lib.slim_node(login))
    setup = maestro_get_node(API, login["parent"])
    assert (setup["kind"], setup["name"]) == ("job", "setup")
    # Walk up through the lab job to the build it boots
    node, seen_job = setup, False
    for _ in range(10):
        node = maestro_get_node(API, node["parent"])
        if node["kind"] != "job":
            break
        assert node["data"]["runtime"] == lab
        seen_job = True
    assert seen_job
    assert node["kind"] == "kbuild"
    assert node["data"]["runtime"] != lab


def test_node_by_id(login):
    assert maestro_get_node(API, login["id"])["id"] == login["id"]


def test_jobs_of_lab_in_range(lab):
    nodes = maestro_get_nodes(
        API,
        10,
        0,
        ["kind=job", f"data.runtime={lab}", *in_range("updated")],
        True,
        TIMEOUT,
    )
    assert nodes
    for node in nodes:
        assert node["kind"] == "job" and node["data"]["runtime"] == lab
        assert START <= lab_lib._parse_ts(node["updated"]) < END
        assert node["result"] in (None, "pass", "fail", "incomplete", "skip")


def test_count_and_path_ne_setup(lab):
    tests = ["kind=test", f"data.runtime={lab}", *in_range("created")]
    total = maestro_count_nodes(API, tests, TIMEOUT)
    outside_setup = maestro_count_nodes(API, [*tests, "path__ne=setup"], TIMEOUT)
    assert isinstance(total, int) and isinstance(outside_setup, int)
    logins = maestro_count_nodes(API, [*tests, "name=login"], TIMEOUT)
    assert logins > 0
    # path__ne=setup leaves out every test below a setup step
    assert outside_setup <= total - logins
    assert (
        maestro_count_nodes(API, [*tests, "name=login", "path__ne=setup"], TIMEOUT) == 0
    )


def test_runtime_nin_excludes_labs(lab):
    node = one(["kind=job", f"data.runtime__nin={lab}", *in_range("updated")])
    assert node is None or node["data"]["runtime"] != lab


def test_discover_finds_the_lab(lab):
    labs = lab_lib.MaestroLabSource(API, None, progress=False).runtimes(START, END)
    assert len(labs) == len(set(labs))
    assert lab in labs


def test_report_is_consistent(lab):
    report = lab_lib.fetch_lab_report(
        API, lab, END - timedelta(hours=2), END, max_failures=0, progress=False
    )
    summary = report["summary"]
    assert summary["jobs"] == sum(summary["job_outcomes"].values())
    assert summary["jobs"] == sum(summary["boots"].values())
    for rows in (report["branches"], report["platforms"]):
        assert sum(row["jobs"] for row in rows) == summary["jobs"]
    failures = report["failures"]
    assert len(failures) == summary["failures"] >= summary["failures_with_log"]
    boots = [f for f in failures if f["kind"] == "boot"]
    assert len(boots) == summary["boots"]["fail"]
    if report["tests_complete"]:
        tests = [f for f in failures if f["kind"] == "test"]
        assert len(tests) == summary["tests"]["fail"]
