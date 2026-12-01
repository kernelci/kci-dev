#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from kcidev.api import KciDevError

STATUS_CHOICES = ("all", "pass", "fail", "inconclusive")

MAX_LAB_DAYS = 7
MAX_HARDWARE_RESULTS = 100
MAX_TREE_HISTORY_SIZE = 100
MAX_TREE_AGE_HOURS = 720


def checked_status(status):
    normalised = status.strip().lower()
    if normalised not in STATUS_CHOICES:
        raise KciDevError(
            f"Unknown status {status!r}: expected one of {', '.join(STATUS_CHOICES)}"
        )
    return normalised


def check_page_bounds(limit, offset):
    if limit < 0:
        raise KciDevError(f"Invalid limit {limit}: must be zero or greater")
    if offset < 0:
        raise KciDevError(f"Invalid offset {offset}: must be zero or greater")


def checked_filters(filters):
    for entry in filters or []:
        if "=" not in entry:
            raise KciDevError(
                f"Invalid filter {entry!r}: expected 'field=value', "
                "for example 'state=done'"
            )
    return list(filters or [])


def check_page_args(status, limit, offset):
    """Validate paging arguments before any request is made.

    The tools fetch a whole result set and page it in memory, so
    validating inside the pager would mean an expensive request for
    input that was never usable, and a request failure would mask the
    real complaint.
    """
    check_page_bounds(limit, offset)
    if status:
        checked_status(status)


def check_hardware_args(name, status, limit, offset):
    if not name.strip():
        raise KciDevError("Hardware name must not be empty; use list_hardware")
    check_page_args(status, limit, offset)
    if limit > MAX_HARDWARE_RESULTS:
        raise KciDevError(
            f"Invalid limit {limit}: must be at most {MAX_HARDWARE_RESULTS}"
        )


def check_tree_report_args(history_size, max_age_in_hours, min_age_in_hours):
    if not 2 <= history_size <= MAX_TREE_HISTORY_SIZE:
        raise KciDevError(
            f"Invalid history_size {history_size}: must be between 2 and "
            f"{MAX_TREE_HISTORY_SIZE}"
        )
    if not 1 <= max_age_in_hours <= MAX_TREE_AGE_HOURS:
        raise KciDevError(
            f"Invalid max_age_in_hours {max_age_in_hours}: must be between "
            f"1 and {MAX_TREE_AGE_HOURS}"
        )
    if not 0 <= min_age_in_hours < max_age_in_hours:
        raise KciDevError(
            f"Invalid min_age_in_hours {min_age_in_hours}: must be zero or "
            "greater and less than max_age_in_hours"
        )


def checked_days(days, maximum=MAX_LAB_DAYS):
    if days < 1:
        raise KciDevError(f"Invalid days {days}: must be one or greater")
    if days > maximum:
        raise KciDevError(
            f"Invalid days {days}: must be at most {maximum}. Wider windows "
            "time out in the dashboard metrics aggregation"
        )
    return days
