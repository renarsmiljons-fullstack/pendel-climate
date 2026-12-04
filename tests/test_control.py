"""The control rules, one by one."""
import pytest

from climate.control import decide

LONG_AGO = 3600


@pytest.mark.parametrize("humidity,power,expect_power,expect_state", [
    (35, False, True, "raising"),          # dry: on
    (35, True, None, "raising"),           # dry and already on: nothing to send
    (42, True, None, "in_target"),         # inside the band: leave it as it is (hysteresis)
    (42, False, None, "in_target"),
    (45, True, False, "in_target"),        # high edge: off
    (47, False, None, "above_target"),
    (39.9, False, True, "raising"),
])
def test_follows_the_primary_sensor_with_hysteresis(humidity, power, expect_power, expect_state):
    d = decide("auto", {1: humidity, 2: humidity - 2}, 1, power, LONG_AGO)
    assert (d.power, d.state) == (expect_power, expect_state)


def test_any_sensor_at_the_ceiling_switches_off_even_right_after_a_switch():
    d = decide("auto", {1: 44, 2: 50}, 1, True, 5)
    assert (d.power, d.state) == (False, "too_humid")


def test_does_not_switch_again_too_soon():
    assert decide("auto", {1: 35, 2: 35}, 1, False, 60).power is None
    assert decide("auto", {1: 35, 2: 35}, 1, False, 600).power is True


def test_other_sensor_takes_over_when_the_primary_is_quiet():
    assert decide("auto", {1: None, 2: 35}, 1, False, LONG_AGO).power is True


def test_no_fresh_sensor_sends_nothing():
    d = decide("auto", {1: None, 2: None}, 1, True, LONG_AGO)
    assert (d.power, d.state) == (None, "no_sensors")


def test_unreachable_humidifier_gets_the_command_it_needs_when_it_returns():
    assert decide("auto", {1: 35, 2: 35}, 1, None, LONG_AGO).power is True


def test_manual_mode_sends_nothing_and_off_mode_switches_off_once():
    assert decide("manual", {1: 20, 2: 20}, 1, False, LONG_AGO).power is None
    assert decide("manual", {1: 60, 2: 60}, 1, True, LONG_AGO).power is None
    assert decide("off", {1: 20, 2: 20}, 1, True, 5).power is False
    assert decide("off", {1: 20, 2: 20}, 1, False, LONG_AGO).power is None
