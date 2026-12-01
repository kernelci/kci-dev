import re
from functools import wraps

import click


def results_display_options(func):
    @click.option("--json", "use_json", is_flag=True, help="Displays results as json")
    @wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def common_options(func):
    @click.option(
        "--origin",
        help="Select KCIDB origin",
        default="maestro",
    )
    @click.option(
        "--giturl",
        help="Git URL of kernel tree ",
    )
    @click.option(
        "--branch",
        help="Branch to get results for",
    )
    @click.option(
        "--git-folder",
        help="Path of git repository folder",
        type=click.Path(exists=True, file_okay=False, dir_okay=True),
    )
    @click.option(
        "--commit",
        help="Commit or tag to get results for",
    )
    @click.option(
        "--latest",
        is_flag=True,
        help="Select latest results available",
    )
    @click.option("--arch", help="Filter by arch")
    @click.option("--tree", help="Filter by tree name")
    @results_display_options
    @wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def builds_and_tests_options(func):
    @click.option(
        "--download-logs",
        is_flag=True,
        help="Select desired results action",
    )
    @click.option(
        "--status",
        type=click.Choice(["all", "pass", "fail", "inconclusive"], case_sensitive=True),
        help="Status of test result",
        default="all",
    )
    @click.option(
        "--filter",
        type=click.File("r"),
        help="Pass filter file for builds, boot and tests results.",
    )
    @click.option(
        "--start-date",
        help="Filter results after this date (YYYY-MM-DD format)",
    )
    @click.option(
        "--end-date",
        help="Filter results before this date (YYYY-MM-DD format)",
    )
    @click.option(
        "--compiler",
        help="Filter by compiler (e.g., gcc, clang)",
    )
    @click.option(
        "--config",
        help="Filter by kernel configuration (e.g., defconfig, allmodconfig)",
    )
    @click.option(
        "--hardware",
        help="Filter by hardware platform name or compatible",
    )
    @click.option(
        "--test-path",
        help="Filter by test path (e.g., baseline.login)",
    )
    @click.option(
        "--git-branch",
        help="Filter by git branch name",
    )
    @click.option(
        "--compatible",
        help="Filter by device tree compatible string",
    )
    @click.option(
        "--min-duration",
        type=float,
        help="Filter tests with duration >= this value (in seconds)",
    )
    @click.option(
        "--max-duration",
        type=float,
        help="Filter tests with duration <= this value (in seconds)",
    )
    @click.option(
        "--count", is_flag=True, help="Display the number of matching results"
    )
    @wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def single_build_and_test_options(func):
    @click.option(
        "--id",
        "op_id",
        required=True,
        help="Pass an id filter to get specific results",
    )
    @click.option(
        "--download-logs",
        is_flag=True,
        help="Select desired results action",
    )
    @wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def time_range_options(func):
    """Add --days, --last-week, --date and --start-date/--end-date (resolve
    them with kcidev.libs.dashboard.resolve_time_range). --date D is passed on
    as --start-date D --end-date D, so it needs an inclusive end date."""

    @click.option(
        "--days",
        type=click.IntRange(min=1),
        help="Report the last N days up to now (default: 7)",
    )
    @click.option(
        "--last-week",
        is_flag=True,
        help="Report the previous calendar week, Monday to Sunday (UTC)",
    )
    @click.option(
        "--start-date",
        help="Range start: YYYY-MM-DD (UTC midnight) or timezone-aware ISO 8601; requires --end-date",
    )
    @click.option(
        "--end-date",
        help="Range end: YYYY-MM-DD (that whole day is included) or timezone-aware ISO 8601; requires --start-date",
    )
    @click.option(
        "--date",
        help="Report a single day: YYYY-MM-DD (UTC midnight to midnight)",
    )
    @wraps(func)
    def wrapper(*args, **kwargs):
        date = kwargs.pop("date")
        if date is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                raise click.BadParameter("Use YYYY-MM-DD", param_hint="--date")
            if (
                kwargs["days"] is not None
                or kwargs["last_week"]
                or kwargs["start_date"] is not None
                or kwargs["end_date"] is not None
            ):
                raise click.UsageError(
                    "--date cannot be combined with --days, --last-week or a date range"
                )
            kwargs["start_date"] = kwargs["end_date"] = date
        return func(*args, **kwargs)

    return wrapper
