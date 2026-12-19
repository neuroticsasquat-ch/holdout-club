"""Floating dates: holidays and events whose date moves each year.

A challenge's start and end are each a rule: an anchor plus an offset in days, such as
{"anchor": "thanksgiving", "offset": 1} for Black Friday or {"anchor": "date:12-24", "offset": 0}.
The app works out the real date for any year.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date, timedelta


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The nth `weekday` (Mon=0) of a month; n=-1 means the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = date(year, month, calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def easter(year: int) -> date:
    """Western (Gregorian) Easter Sunday, by the anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 (the algorithm's published letter names)
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


MON, TUE, WED, THU, FRI, SAT, SUN = range(7)

# key: (label, function of year). Order is the order people see in the picker.
ANCHORS: dict[str, tuple[str, Callable[[int], date]]] = {
    "mlk_day": (
        "Martin Luther King Jr. Day (3rd Monday in January)",
        lambda y: nth_weekday(y, 1, MON, 3),
    ),
    "super_bowl": (
        "Super Bowl Sunday (2nd Sunday in February)",
        lambda y: nth_weekday(y, 2, SUN, 2),
    ),
    "presidents_day": (
        "Presidents' Day (3rd Monday in February)",
        lambda y: nth_weekday(y, 2, MON, 3),
    ),
    "mardi_gras": ("Mardi Gras", lambda y: easter(y) - timedelta(days=47)),
    "ash_wednesday": ("Ash Wednesday", lambda y: easter(y) - timedelta(days=46)),
    "good_friday": ("Good Friday", lambda y: easter(y) - timedelta(days=2)),
    "easter": ("Easter", easter),
    "mothers_day": ("Mother's Day (2nd Sunday in May)", lambda y: nth_weekday(y, 5, SUN, 2)),
    "memorial_day": ("Memorial Day (last Monday in May)", lambda y: nth_weekday(y, 5, MON, -1)),
    "fathers_day": ("Father's Day (3rd Sunday in June)", lambda y: nth_weekday(y, 6, SUN, 3)),
    "labor_day": ("Labor Day (1st Monday in September)", lambda y: nth_weekday(y, 9, MON, 1)),
    "thanksgiving": (
        "Thanksgiving (4th Thursday in November)",
        lambda y: nth_weekday(y, 11, THU, 4),
    ),
    "black_friday": ("Black Friday", lambda y: nth_weekday(y, 11, THU, 4) + timedelta(days=1)),
}
DATE_RE = re.compile(r"^date:(\d{2})-(\d{2})$")


def anchor_list() -> list[dict]:
    return [{"key": k, "label": v[0]} for k, v in ANCHORS.items()]


def valid_anchor(anchor: str) -> bool:
    if anchor in ANCHORS:
        return True
    m = DATE_RE.match(anchor)
    if not m:
        return False
    month, day = int(m.group(1)), int(m.group(2))
    # Feb 29 is allowed and falls back to Feb 28 in other years.
    return 1 <= month <= 12 and 1 <= day <= (
        29 if month == 2 else calendar.monthrange(2001, month)[1]
    )


def resolve(anchor: str, offset: int, year: int) -> date:
    if anchor in ANCHORS:
        base = ANCHORS[anchor][1](year)
    else:
        m = DATE_RE.match(anchor)
        if not m:
            raise ValueError(f"Unknown date: {anchor}")
        month, day = int(m.group(1)), int(m.group(2))
        if month == 2 and day == 29 and not calendar.isleap(year):
            day = 28
        base = date(year, month, day)
    return base + timedelta(days=offset)


def window(
    start_anchor: str, start_offset: int, end_anchor: str, end_offset: int, year: int
) -> tuple[date, date]:
    """The start and end for the season that starts in `year`. An end that falls before the
    start (like Dec 20 to Jan 6) is taken from the next year."""
    start = resolve(start_anchor, start_offset, year)
    end = resolve(end_anchor, end_offset, year)
    if end < start:
        end = resolve(end_anchor, end_offset, year + 1)
    return start, end


def describe(anchor: str, offset: int) -> str:
    if anchor in ANCHORS:
        name = ANCHORS[anchor][0].split(" (")[0]
    else:
        m = DATE_RE.match(anchor)
        name = date(2000, int(m.group(1)), int(m.group(2))).strftime("%b %-d") if m else anchor
    if offset == 0:
        return name
    n = abs(offset)
    return f"{n} day{'s' if n != 1 else ''} {'after' if offset > 0 else 'before'} {name}"
