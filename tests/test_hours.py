"""The night hours, in Stockholm time (A5, A21)."""
import calendar

import pytest

from climate import config, hours


def utc(*parts):
    return float(calendar.timegm(parts))


# A5: the hours are constants in the code, next to the humidity target
def test_night_hours_are_18_to_9():
    assert (config.NIGHT_START_HOUR, config.NIGHT_END_HOUR) == (18, 9)
    assert (config.TARGET_LOW, config.TARGET_HIGH, config.UPPER_LIMIT) == (40, 45, 50)


# A5
@pytest.mark.parametrize("at,night", [
    (utc(2026, 11, 16, 16, 59, 59), False),   # winter: Stockholm is one hour ahead. 17:59:59
    (utc(2026, 11, 16, 17, 0, 0), True),      # 18:00
    (utc(2026, 11, 16, 23, 30, 0), True),     # 00:30
    (utc(2026, 11, 17, 7, 59, 59), True),     # 08:59:59
    (utc(2026, 11, 17, 8, 0, 0), False),      # 09:00
    (utc(2026, 11, 17, 12, 0, 0), False),     # 13:00
    (utc(2026, 7, 6, 15, 59, 59), False),     # summer: two hours ahead. 17:59:59
    (utc(2026, 7, 6, 16, 0, 0), True),        # 18:00
    (utc(2026, 7, 7, 6, 59, 59), True),       # 08:59:59
    (utc(2026, 7, 7, 7, 0, 0), False),        # 09:00
])
def test_night_is_from_18_to_9_in_stockholm_winter_and_summer(at, night):
    assert hours.is_night(at) is night


# A21
def test_next_night_start_is_the_next_18_o_clock():
    assert hours.next_night_start(utc(2026, 11, 16, 11, 0, 0)) == utc(2026, 11, 16, 17, 0, 0)
    assert hours.next_night_start(utc(2026, 11, 16, 17, 0, 0)) == utc(2026, 11, 17, 17, 0, 0)   # at 18:00: tomorrow's
    assert hours.next_night_start(utc(2026, 7, 6, 10, 0, 0)) == utc(2026, 7, 6, 16, 0, 0)
    assert hours.next_night_start(utc(2026, 10, 24, 20, 0, 0)) == utc(2026, 10, 25, 17, 0, 0)   # over the change to winter time
    assert hours.next_night_start(utc(2026, 3, 28, 20, 0, 0)) == utc(2026, 3, 29, 16, 0, 0)     # over the change to summer time


def test_night_periods_are_cut_to_the_span_and_follow_the_clock_change():
    # A day's chart ending Monday 21:40 in winter: the end of Sunday's night, and Monday evening so far
    end = utc(2026, 11, 16, 20, 40, 0)
    assert hours.night_periods(end - 86400, end) == [[end - 86400, utc(2026, 11, 16, 8, 0, 0)],
                                                     [utc(2026, 11, 16, 17, 0, 0), end]]
    # Over the change to winter time the night is one hour longer, and still one period
    assert hours.night_periods(utc(2026, 10, 24, 12, 0, 0), utc(2026, 10, 25, 12, 0, 0)) == [
        [utc(2026, 10, 24, 16, 0, 0), utc(2026, 10, 25, 8, 0, 0)]]
    assert hours.night_periods(utc(2026, 11, 16, 9, 0, 0), utc(2026, 11, 16, 16, 0, 0)) == []   # daytime only


def test_stockholm_offset_matches_the_time_zone_database_every_hour_for_three_years():
    zoneinfo = pytest.importorskip("zoneinfo")
    from datetime import datetime
    try:
        stockholm = zoneinfo.ZoneInfo("Europe/Stockholm")
    except zoneinfo.ZoneInfoNotFoundError:
        pytest.skip("no time-zone database on this machine")
    at = utc(2026, 1, 1, 0, 0, 0)
    while at < utc(2029, 1, 1, 0, 0, 0):
        assert hours.stockholm_offset(at) == datetime.fromtimestamp(at, stockholm).utcoffset().total_seconds(), at
        at += 3600
