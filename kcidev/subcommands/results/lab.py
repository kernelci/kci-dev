from datetime import timedelta

import click
from tabulate import tabulate

from kcidev.libs.common import kci_msg, kci_msg_bold, kci_msg_json, kci_warning
from kcidev.libs.dashboard import get_dashboard_url, resolve_time_range
from kcidev.libs.lab import (
    MAESTRO_API_DEFAULT,
    discover_labs,
    fetch_all_lab_reports,
    fetch_lab_report,
)
from kcidev.subcommands.results.options import (
    results_display_options,
    time_range_options,
)
from kcidev.subcommands.results.parser import format_colored_summary


def _maestro_api_url(ctx, api_url):
    """--api-url, else the api of the --instance given, else production."""
    if api_url:
        return api_url
    obj = ctx.find_root().obj or {}
    instance = obj.get("INSTANCE")
    if instance:
        api = ((obj.get("CFG") or {}).get(instance) or {}).get("api")
        if not api:
            raise click.UsageError(f"Instance {instance} has no Maestro api URL")
        return api
    return MAESTRO_API_DEFAULT


def _counts(counts, statuses=("pass", "fail", "inconclusive")):
    if counts is None:
        return "n/a"
    if any(counts[s] is None for s in statuses):
        return "-/" + click.style(str(counts["fail"]), fg="red") + "/-"
    return format_colored_summary(*(counts[s] for s in statuses))


def _short(text, width=70):
    """Shorten in the middle: test names differ mostly at the end."""
    if len(text) <= width:
        return text
    head = (width - 3) // 2
    return text[:head] + "..." + text[-(width - 3 - head) :]


def _rate(counts):
    if counts is None or any(v is None for v in counts.values()):
        return "-"
    total = counts["pass"] + counts["fail"] + counts["inconclusive"]
    return f"{100 * counts['pass'] / total:.1f}%" if total else "-"


def _group_rows(groups, key):
    return [
        [
            *key(g),
            g["builds"],
            g["jobs"],
            _counts(g["boots"]),
            g["boots"]["running"] if g["boots"] else "-",
            _rate(g["boots"]),
            _counts(g["tests"]),
        ]
        for g in groups
    ]


GROUP_HEADERS = ["builds", "jobs", "boots p/f/i", "running", "boot pass", "tests p/f/i"]


def print_lab_report(report):
    summary = report["summary"]
    start = report["range"]["start"][:16].replace("T", " ")
    end = report["range"]["end"][:16].replace("T", " ")
    kci_msg_bold(f"Lab: {report['lab']}   {start} -> {end} (UTC)")
    kci_msg("Jobs and boots by job finish time, tests by result time.\n")

    outcomes = ", ".join(f"{k} {v}" for k, v in summary["job_outcomes"].items())
    boots = summary["boots"]
    boot_counts = {s: boots[s] for s in ("pass", "fail", "inconclusive")}
    rows = [
        ["Lab jobs", f"{summary['jobs']}" + (f" ({outcomes})" if outcomes else "")],
        ["Builds used", summary["builds"]],
        ["Branches / platforms", f"{summary['branches']} / {summary['platforms']}"],
        [
            "Boots p/f/i",
            f"{_counts(boot_counts)}  running {boots['running']}, "
            f"no boot step {boots['n/a']}, pass rate {_rate(boot_counts)}",
        ],
        [
            "Tests p/f/i",
            f"{_counts(summary['tests'])}  pass rate {_rate(summary['tests'])}",
        ],
        [
            "Failures",
            f"{summary['failures']} ({summary['failures_with_log']} with a log)",
        ],
    ]
    kci_msg(tabulate(rows, tablefmt="plain"))

    kci_msg_bold(f"\nBranches tested ({len(report['branches'])})")
    rows = _group_rows(report["branches"], lambda g: [g["tree"], g["branch"]])
    kci_msg(tabulate(rows, headers=["tree", "branch", *GROUP_HEADERS]))

    kci_msg_bold(f"\nPlatforms ({len(report['platforms'])})")
    rows = _group_rows(report["platforms"], lambda g: [g["platform"]])
    kci_msg(tabulate(rows, headers=["platform", *GROUP_HEADERS]))
    if not report["tests_complete"]:
        kci_msg(
            "Test pass/inconclusive counts per branch and platform need --full "
            "(downloads every test result, slow for busy labs)."
        )

    if report["incomplete_reasons"]:
        kci_msg_bold("\nJobs that did not complete (top 10 reasons)")
        rows = [
            [r["outcome"], r["error_code"], _short(r["error_msg"]), r["jobs"]]
            for r in report["incomplete_reasons"]
        ]
        kci_msg(tabulate(rows, headers=["outcome", "error_code", "error_msg", "jobs"]))

    if report["top_failing_tests"]:
        kci_msg_bold("\nMost failing tests (top 10)")
        rows = [
            [
                t["kind"],
                _short(t["path"]),
                t["failures"],
                t["platforms"],
                t["branches"],
                t["log_url"] or "",
            ]
            for t in report["top_failing_tests"]
        ]
        kci_msg(
            tabulate(
                rows,
                headers=[
                    "kind",
                    "test",
                    "failures",
                    "platforms",
                    "branches",
                    "example log",
                ],
            )
        )

    failures = report["failures"]
    shown = f"showing {len(failures)} of {summary['failures']}, boots first"
    if len(failures) < summary["failures"]:
        shown += ", use --max-failures to change"
    kci_msg_bold(f"\nFailures ({shown})")
    rows = [
        [
            f["kind"],
            f"{f['tree']}/{f['branch']}",
            f["platform"],
            _short(f["path"]),
            (f["time"] or "")[:16].replace("T", " "),
            f["log_url"] or f["dashboard_url"],
        ]
        for f in failures
    ]
    if rows:
        kci_msg(
            tabulate(
                rows, headers=["kind", "tree/branch", "platform", "test", "time", "log"]
            )
        )


def print_lab_comparison(result):
    start = result["range"]["start"][:16].replace("T", " ")
    end = result["range"]["end"][:16].replace("T", " ")
    kci_msg_bold(f"All labs   {start} -> {end} (UTC)")
    rows = []
    for report in result["labs"]:
        summary = report["summary"]
        boots = {s: summary["boots"][s] for s in ("pass", "fail", "inconclusive")}
        if not any(boots.values()) and summary["boots"]["n/a"]:
            boots = None
        reasons = report["incomplete_reasons"]
        rows.append(
            [
                report["lab"],
                summary["jobs"],
                summary["platforms"],
                summary["branches"],
                _counts(boots),
                _rate(boots),
                _counts(summary["tests"]),
                _rate(summary["tests"]),
                summary["failures"],
                (
                    _short(f"{reasons[0]['error_code']}: {reasons[0]['error_msg']}", 50)
                    + f" ({reasons[0]['jobs']})"
                    if reasons
                    else "-"
                ),
            ]
        )
    headers = [
        "lab",
        "jobs",
        "platforms",
        "branches",
        "boots p/f/i",
        "boot pass",
        "tests p/f/i",
        "test pass",
        "failures",
        "top reason jobs did not complete",
    ]
    kci_msg(tabulate(rows, headers=headers))
    if result["skipped"]:
        kci_msg(
            f"Skipped: {', '.join(result['skipped'])}. "
            "To report a skipped lab, use --name <lab>."
        )


@click.command(
    help="""Report what a lab tested over a time range, and how it went.

A lab is a Maestro runtime name, for example lava-collabora or
lava-kci-qualcomm. The report lists the branches tested, results per platform,
pass/fail/inconclusive counts for boots and tests, and failures with log links.

Jobs and boots count when the job finished, tests when their result was
posted. Builds do not run in labs: "builds" are the kernel builds the lab
booted or tested. A boot is the setup/login step of a job, or the result of a
baseline job; jobs without either have no boot step.

With --all-labs every lab that finished jobs in the range is reported, one
after another, after a table comparing them. k8s-all, a build and test
service with about 50k jobs a day, is skipped; report it with --name.

\b
Examples:
  kci-dev results lab --name lava-kci-qualcomm --last-week
  kci-dev results lab --all-labs --last-week
  kci-dev results lab --all-labs --days 1 --summary-only --exclude lava-collabora
  kci-dev results lab --name lava-collabora --days 3 --platform rk3399-rock-pi-4b
  kci-dev results lab --name lava-cip --date 2026-11-22
  kci-dev results lab --name lava-cip --start-date 2026-11-01 --end-date 2026-11-15
  kci-dev results lab --name lava-broonie --days 1 --full --json
"""
)
@click.option("--name", "lab", help="Lab (Maestro runtime) name")
@click.option(
    "--all-labs",
    is_flag=True,
    help="Report every lab with jobs in the range (see 'results labs')",
)
@click.option(
    "--exclude",
    multiple=True,
    help="With --all-labs, skip this lab (repeatable)",
)
@click.option(
    "--summary-only",
    is_flag=True,
    help="With --all-labs, print only the table comparing the labs",
)
@time_range_options
@click.option("--tree", help="Only results of this tree (e.g. mainline)")
@click.option("--branch", help="Only results of this branch (e.g. master)")
@click.option("--platform", help="Only results of this platform")
@click.option("--arch", help="Only results of this architecture")
@click.option(
    "--full/--no-full",
    default=None,
    help="Download every test result for exact test counts per branch and "
    "platform. By default this is done only for labs with few tests; "
    "otherwise only failed tests are downloaded and totals are counted.",
)
@click.option(
    "--max-failures",
    type=click.IntRange(min=0),
    default=20,
    show_default=True,
    help="Number of failures to list per lab, boots first (0 lists all)",
)
@click.option(
    "--api-url",
    help="Maestro API URL (default: api of --instance, else production)",
)
@results_display_options
@click.pass_context
def lab(
    ctx,
    lab,
    all_labs,
    exclude,
    summary_only,
    days,
    last_week,
    start_date,
    end_date,
    tree,
    branch,
    platform,
    arch,
    full,
    max_failures,
    api_url,
    use_json,
):
    if bool(lab) == all_labs:
        raise click.UsageError("Use either --name or --all-labs")
    if not all_labs and (exclude or summary_only):
        raise click.UsageError("--exclude and --summary-only need --all-labs")
    start, end = resolve_time_range(
        days, start_date, end_date, last_week, inclusive_end_date=True
    )
    if end - start > timedelta(days=31):
        kci_warning("Ranges over 31 days can take a long time to fetch")
    options = dict(
        tree=tree,
        branch=branch,
        platform=platform,
        arch=arch,
        full=full,
        max_failures=max_failures,
        dashboard_url=get_dashboard_url(),
    )
    api_url = _maestro_api_url(ctx, api_url)

    if all_labs:
        result = fetch_all_lab_reports(api_url, start, end, exclude=exclude, **options)
        if use_json:
            kci_msg_json(result)
        else:
            print_lab_comparison(result)
            if not summary_only:
                for report in result["labs"]:
                    kci_msg("\n" + "=" * 78)
                    print_lab_report(report)
        for error in result["errors"]:
            kci_warning(f"Lab {error['lab']} failed: {error['error']}")
        if not result["labs"] and not result["errors"]:
            kci_warning("No labs with jobs in this range; check the filters.")
        if result["errors"]:
            ctx.exit(1)
        return

    report = fetch_lab_report(api_url, lab, start, end, **options)
    if not report["summary"]["jobs"] and not report["summary"]["failures"]:
        kci_warning(
            f"No results for lab '{lab}' in this range. Lab names are Maestro "
            "runtime names; list them with 'kci-dev results labs'."
        )
    if use_json:
        kci_msg_json(report)
    else:
        print_lab_report(report)


@click.command(
    help="""List the labs that finished jobs in a time range.

The names are Maestro runtime names, as used by 'kci-dev results lab --name'.

\b
Examples:
  kci-dev results labs --last-week
  kci-dev results labs --days 1 --count
  kci-dev results labs --days 7 --tree mainline --json
"""
)
@time_range_options
@click.option("--tree", help="Only labs that tested this tree")
@click.option("--branch", help="Only labs that tested this branch")
@click.option("--platform", help="Only labs with this platform")
@click.option("--arch", help="Only labs that tested this architecture")
@click.option(
    "--count",
    is_flag=True,
    help="Also count the jobs of each lab (one query per lab and day)",
)
@click.option(
    "--api-url",
    help="Maestro API URL (default: api of --instance, else production)",
)
@results_display_options
@click.pass_context
def labs(
    ctx,
    days,
    last_week,
    start_date,
    end_date,
    tree,
    branch,
    platform,
    arch,
    count,
    api_url,
    use_json,
):
    start, end = resolve_time_range(
        days, start_date, end_date, last_week, inclusive_end_date=True
    )
    found = discover_labs(
        _maestro_api_url(ctx, api_url),
        start,
        end,
        tree=tree,
        branch=branch,
        platform=platform,
        arch=arch,
        count=count,
    )
    if use_json:
        kci_msg_json(
            {
                "range": {"start": start.isoformat(), "end": end.isoformat()},
                "labs": found,
            }
        )
        return
    if not found:
        kci_warning("No labs with jobs in this range; check the filters.")
        return
    if count:
        kci_msg(
            tabulate([[f["lab"], f["jobs"]] for f in found], headers=["lab", "jobs"])
        )
    else:
        for entry in found:
            kci_msg(entry["lab"])
