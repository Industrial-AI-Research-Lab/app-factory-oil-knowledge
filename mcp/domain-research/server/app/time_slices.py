from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

TimeSlices = Literal["none", "quarter", "month"]
Window = tuple[date | None, date | None]

QUARTER_DAYS = 92
MIN_QUARTER_SPLIT_DAYS = 120
# Each window is one paid search per query; past this many a long period gets
# wider windows instead of more of them.
MAX_TIME_SLICES = 16


def _near_equal(start: date, end: date, count: int) -> list[Window]:
    base, longer = divmod((end - start).days + 1, count)
    windows: list[Window] = []
    first = start
    for index in range(count):
        last = first + timedelta(days=base + (index < longer) - 1)
        windows.append((first, last))
        first = last + timedelta(days=1)
    return windows


def _quarters(start: date, end: date) -> list[Window]:
    days = (end - start).days + 1
    if days < MIN_QUARTER_SPLIT_DAYS:
        return [(start, end)]
    return _near_equal(start, end, min(-(-days // QUARTER_DAYS), MAX_TIME_SLICES))


def _months(start: date, end: date) -> list[Window]:
    windows: list[Window] = []
    first = start
    while first <= end:
        following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        last = min(end, following - timedelta(days=1))
        windows.append((first, last))
        first = following
    if len(windows) > MAX_TIME_SLICES:
        return _near_equal(start, end, MAX_TIME_SLICES)
    return windows


def time_windows(
    start: date | None, end: date | None, mode: TimeSlices
) -> list[Window]:
    if mode == "none" or start is None or end is None:
        return [(start, end)]
    return _quarters(start, end) if mode == "quarter" else _months(start, end)
