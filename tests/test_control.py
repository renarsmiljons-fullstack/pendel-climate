"""The control rules, one by one. The comments name the requirement each test keeps."""
import itertools

import pytest

from climate import config
from climate.control import MODES, decide, power_edge
from climate.humidifier import Status

LONG_AGO = 3600
MIST, IDLE = config.MIST_TARGET, config.IDLE_TARGET


def dev(target=IDLE, power=True):
    return Status(power, target, power and target == MIST, 60, False)


def auto(humidities, device, since=LONG_AGO, active=True):
    d = decide("auto", True, humidities, device, since, active)
    return d.target, d.state


# A6
@pytest.mark.parametrize("humidities,target,expect", [
    ({1: 44, 2: 39}, IDLE, (MIST, "raising")),          # the driest sensor decides: start
    ({1: 35, 2: 36}, MIST, (None, "raising")),          # dry and already misting: nothing to send
    ({1: 42, 2: 41}, MIST, (None, "in_target")),        # inside the band: keep misting ...
    ({1: 42, 2: 41}, IDLE, (None, "in_target")),        # ... or keep idling (hysteresis)
    ({1: 47, 2: 44.9}, MIST, (None, "in_target")),      # the driest has not reached 45 yet
    ({1: 47, 2: 45}, MIST, (IDLE, "in_target")),        # the driest reaches 45: stop
    ({1: 48, 2: 46}, IDLE, (None, "above_target")),
    ({1: 39.9, 2: 43}, IDLE, (MIST, "raising")),
    ({1: 42, 2: 41}, 50, (IDLE, "in_target")),          # a target left over from the app: back to idle
])
def test_driest_sensor_starts_below_40_and_stops_at_45(humidities, target, expect):
    assert auto(humidities, dev(target)) == expect


# A7
def test_any_sensor_at_50_stops_at_once_and_keeps_it_stopped():
    assert auto({1: 44, 2: 50}, dev(MIST), since=5) == (IDLE, "too_humid")      # right after a change, too
    assert auto({1: 38, 2: 51}, dev(IDLE)) == (None, "too_humid")               # dry at one sensor: still stopped
    assert auto({1: 38, 2: 50}, dev(IDLE)) == (None, "too_humid")
    assert auto({1: 38, 2: 49.9}, dev(IDLE)) == (MIST, "raising")               # every sensor below 50: control again


# A8
def test_one_silent_sensor_leaves_the_other_in_charge():
    assert auto({1: None, 2: 35}, dev(IDLE)) == (MIST, "raising")
    assert auto({1: 46, 2: None}, dev(MIST)) == (IDLE, "above_target")


# A8
def test_no_fresh_sensor_stops_the_mist():
    assert auto({1: None, 2: None}, dev(MIST)) == (IDLE, "no_sensors")
    assert auto({1: None, 2: None}, dev(IDLE)) == (None, "no_sensors")


# A9, A5
def test_outside_the_night_hours_auto_is_paused_and_the_humidifier_idles():
    assert auto({1: 30, 2: 30}, dev(MIST), since=5, active=False) == (IDLE, "resting")
    assert auto({1: 30, 2: 30}, dev(IDLE), active=False) == (None, "resting")
    assert auto({1: 30, 2: 30}, dev(50), active=False) == (IDLE, "resting")


# A10
def test_at_least_10_minutes_between_changes():
    assert auto({1: 35, 2: 35}, dev(IDLE), since=599) == (None, "raising")
    assert auto({1: 35, 2: 35}, dev(IDLE), since=600) == (MIST, "raising")
    assert auto({1: 46, 2: 46}, dev(MIST), since=599) == (None, "above_target")
    assert auto({1: 46, 2: 46}, dev(MIST), since=600) == (IDLE, "above_target")
    assert auto({1: None, 2: None}, dev(MIST), since=599) == (None, "no_sensors")
    assert auto({1: 35, 2: 35}, dev(IDLE), since=None) == (MIST, "raising")     # no change yet


# A11, A19
@pytest.mark.parametrize("humidities", [{1: 30, 2: 30}, {1: 42, 2: 42}, {1: 47, 2: 47}])
def test_a_humidifier_switched_off_by_hand_is_left_off_and_reported(humidities):
    assert auto(humidities, dev(MIST, power=False)) == (None, "powered_off")
    assert auto(humidities, dev(IDLE, power=False)) == (None, "powered_off")


# A2
def test_manual_mode_sends_nothing_whatever_happens():
    for humidity, target, power, active, since in itertools.product((20, 42, 60, None), (30, 50, 70), (True, False), (True, False), (None, 5, LONG_AGO)):
        d = decide("manual", True, {1: humidity, 2: humidity}, dev(target, power), since, active)
        assert (d.target, d.state) == (None, "manual")


# A3
def test_without_configured_sensors_nothing_is_sent_in_any_mode():
    for mode, target, power, active, idled in itertools.product(MODES, (30, 50, 70), (True, False), (True, False), (True, False)):
        assert decide(mode, False, {}, dev(target, power), None, active, idled).target is None


# A4
def test_off_mode_idles_the_humidifier_once_and_then_sends_nothing():
    assert decide("off", True, {1: 20, 2: 20}, dev(MIST), 5, True).target == IDLE          # at once
    assert decide("off", True, {1: 20, 2: 20}, dev(IDLE), LONG_AGO, True).target is None   # already idle
    for target in (30, 50, 70):                                                             # done once: hands off
        assert decide("off", True, {1: 20, 2: 20}, dev(target), LONG_AGO, True, idled=True).target is None
    assert decide("off", True, {1: 20, 2: 20}, dev(MIST), 5, True).state == "off"


# A1, A11: no rule ever sends to a switched-off humidifier, and the only things sent are the two targets
def test_every_decision_is_one_of_the_two_targets_or_nothing():
    values = (None, 20, 39, 42, 45, 49, 50, 60)
    for mode, h1, h2, target, power, active, since, idled in itertools.product(
            MODES, values, values, (30, 50, 70, None), (True, False), (True, False), (None, 5, LONG_AGO), (True, False)):
        d = decide(mode, True, {1: h1, 2: h2}, Status(power, target, False, 60, False), since, active, idled)
        assert d.target in (None, MIST, IDLE)
        if not power or target is None or d.target == target:
            assert d.target is None


def test_an_unknown_humidifier_gets_nothing_but_the_state_is_still_told():
    assert auto({1: 35, 2: 35}, None) == (None, "raising")
    assert auto({1: 35, 2: 35}, None, active=False) == (None, "resting")


# A1: power is switched only at the edges of Auto's hours
def test_power_edge_switches_on_when_autos_hours_begin_and_off_when_they_end():
    assert power_edge("auto", True, False, True) is True
    assert power_edge("auto", True, True, False) is False


def test_power_edge_leaves_power_alone_inside_the_hours_and_after_a_start():
    assert power_edge("auto", True, True, True) is None
    assert power_edge("auto", True, False, False) is None
    assert power_edge("auto", True, None, True) is None        # just started, in the night: no beep
    assert power_edge("auto", True, None, False) is None


def test_power_edge_never_switches_in_manual_off_or_without_sensors():
    for mode in ("manual", "off"):
        assert power_edge(mode, True, False, True) is None and power_edge(mode, True, True, False) is None
    assert power_edge("auto", False, False, True) is None
