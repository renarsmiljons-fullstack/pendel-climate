"""The night hours, in Stockholm time. Pure: every function takes the Unix time it is asked about.

Stockholm's offset is calculated here (the EU rule: summer time from the last Sunday of March to
the last Sunday of October, changing at 01:00 UTC), so the service needs no time-zone database.
"""
from __future__ import annotations

import calendar
import time

from . import config


def stockholm_offset(at: float) -> int:
    """How many seconds Stockholm is ahead of UTC at that moment."""
    year = time.gmtime(at).tm_year

    def last_sunday(month: int) -> int:        # March and October both have 31 days
        last_day = calendar.timegm((year, month, 31, 1, 0, 0))
        return last_day - (time.gmtime(last_day).tm_wday + 1) % 7 * 86400

    return 7200 if last_sunday(3) <= at < last_sunday(10) else 3600


def is_night(at: float) -> bool:
    """Whether Auto controls at that moment: from NIGHT_START_HOUR until NIGHT_END_HOUR the next morning."""
    hour = time.gmtime(at + stockholm_offset(at)).tm_hour
    return hour >= config.NIGHT_START_HOUR or hour < config.NIGHT_END_HOUR


def next_night_start(at: float) -> float:
    """The next time the night hours begin, after that moment."""
    local = at + stockholm_offset(at)
    start = local // 86400 * 86400 + config.NIGHT_START_HOUR * 3600
    if start <= local:
        start += 86400
    return start - stockholm_offset(start - stockholm_offset(at))
