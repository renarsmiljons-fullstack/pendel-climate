"""Absolute humidity and dew point: the formulas, and where the board reads them."""
import asyncio
import inspect

import pytest

from climate import config, control, psychro
from climate.sensors import Reading
from climate.service import Service
from climate.store import Store
from conftest import NIGHT, SENSORS, make, run


# Values from published psychrometric tables
@pytest.mark.parametrize("temperature,humidity,absolute,dew", [
    (20.0, 50.0, 8.6, 9.3),
    (25.0, 60.0, 13.8, 16.7),
    (22.0, 40.0, 7.8, 7.8),
    (18.0, 45.0, 6.9, 5.9),
    (0.0, 100.0, 4.8, 0.0),
    (-5.0, 80.0, 2.7, -7.9),
])
def test_formulas_match_the_tables(temperature, humidity, absolute, dew):
    assert psychro.absolute_humidity(temperature, humidity) == pytest.approx(absolute, abs=0.1)
    assert psychro.dew_point(temperature, humidity) == pytest.approx(dew, abs=0.1)
    assert psychro.derived(temperature, humidity) == (pytest.approx(absolute, abs=0.1), pytest.approx(dew, abs=0.1))


def test_saturated_air_has_its_dew_point_at_its_own_temperature():
    for temperature in (-10.0, 0.0, 15.0, 22.5, 30.0):
        assert psychro.dew_point(temperature, 100.0) == pytest.approx(temperature, abs=1e-9)


# The reason these values exist: the same air reads drier by the radiator, but holds the same moisture
def test_the_same_air_at_two_temperatures_has_one_dew_point_and_two_relative_humidities():
    by_the_bed = (20.0, 45.0)
    vapour = by_the_bed[1] / 100 * psychro.saturation_pressure(by_the_bed[0])
    by_the_radiator = (23.0, 100 * vapour / psychro.saturation_pressure(23.0))
    assert by_the_radiator[1] == pytest.approx(37.5, abs=0.3)                       # 7 points "drier"
    assert psychro.dew_point(*by_the_radiator) == pytest.approx(psychro.dew_point(*by_the_bed), abs=1e-9)
    assert psychro.absolute_humidity(*by_the_radiator) == pytest.approx(psychro.absolute_humidity(*by_the_bed), abs=0.1)


def test_values_that_cannot_be_calculated_are_none():
    assert psychro.derived(None, 40.0) == (None, None) and psychro.derived(20.0, None) == (None, None)
    assert psychro.derived(20.0, 0.0) == (0.0, None)


def service_with(readings, at=NIGHT):
    service = Service(config.Config(sensors=SENSORS, humidifier_host=None), Store(":memory:"), None, None, clock=lambda: at)
    for r in readings:
        service.store.add(r)
    return service


def test_each_sensor_shows_its_absolute_humidity_and_dew_point():
    snap = service_with([Reading(1, NIGHT - 60, 45.0, 20.0, 90, 45), Reading(2, NIGHT - 60, 37.5, 23.0, 90, 38)]).snapshot()
    one, two = snap["sensors"]
    assert (one["absolute_humidity"], one["dew_point"]) == (7.8, 7.7)
    assert (two["absolute_humidity"], two["dew_point"]) == (7.7, 7.7)
    # 7.5 points apart in relative humidity, and yet the same moisture: the difference says so
    assert snap["difference"] == {"humidity": 7.5, "temperature": -3.0, "absolute_humidity": 0.1, "dew_point": 0.0}


def test_the_difference_needs_two_fresh_sensors():
    old = NIGHT - config.FRESH_SECONDS - 1
    assert service_with([Reading(1, NIGHT - 60, 45.0, 20.0, 90, 45)]).snapshot()["difference"] is None
    snap = service_with([Reading(1, NIGHT - 60, 45.0, 20.0, 90, 45), Reading(2, old, 40.0, 21.0, 90, 40)]).snapshot()
    assert snap["difference"] is None and snap["sensors"][1]["dew_point"] is not None   # the old reading still shows
    assert service_with([]).snapshot()["sensors"][0]["absolute_humidity"] is None


def test_history_has_temperature_absolute_humidity_and_dew_point_for_every_chart_point():
    store = Store(":memory:")
    for minutes_ago, humidity, temperature in ((70, 40.0, 20.0), (65, 42.0, 20.4), (5, 45.0, 21.0)):
        store.add(Reading(1, NIGHT - minutes_ago * 60, humidity, temperature, 90, round(humidity)))
    hist = store.history(1, NIGHT, "24h")
    for name in ("temperature", "absolute_humidity", "dew_point"):
        assert len(hist[name]) == len(hist["points"]) == 96
        assert [v is None for v in hist[name]] == [v is None for v in hist["points"]]     # the same gaps
    filled = [(p, t, a, d) for p, t, a, d in zip(hist["points"], hist["temperature"], hist["absolute_humidity"], hist["dew_point"]) if p is not None]
    assert filled == [(41.0, 20.2, 7.2, 6.5), (45.0, 21.0, 8.2, 8.6)]
    for r in ("7d", "30d"):
        assert len(store.history(1, NIGHT, r)["dew_point"]) == len(store.history(1, NIGHT, r)["points"])


def test_an_average_on_a_half_tenth_is_the_same_on_every_machine():
    # 0.1 + 0.2 style sums differ between SQLite versions in the last bit, and 20.35 sits on a rounding edge
    store = Store(":memory:")
    values = [20.3, 20.4] * 3 + [20.1, 20.6, 20.2, 20.5, 20.3, 20.4]          # 12 readings, average 20.35 exactly
    for i, temperature in enumerate(values):
        store.add(Reading(1, NIGHT - 3000 + i * 60, 40.0, temperature, 90, 40))
    hist = store.history(1, NIGHT, "7d")
    assert [t for t in hist["temperature"] if t is not None] == [round(4884 / 240, 1)] == [20.4]


def test_nothing_derived_is_stored():
    store = Store(":memory:")
    columns = [row[1] for row in store._db.execute("PRAGMA table_info(readings)")]
    assert columns == ["sensor", "at", "humidity", "temperature", "battery", "raw_humidity"]


def test_control_still_follows_relative_humidity_only():
    assert "temperature" not in inspect.signature(control.decide).parameters
    assert "psychro" not in inspect.getsource(control)
    # A warm room and a cold room at the same relative humidity get the same treatment
    sent = []
    for warm in (15.0, 26.0):
        service, room, t = make(NIGHT)

        async def read(warm=warm, t=t):
            return [Reading(i, t[0], 38.0, warm, 90, 38) for i in (1, 2)]

        service.sensors.read = read
        run(service, t, 1)
        sent.append(room.sent)
    assert sent == [[config.MIST_TARGET], [config.MIST_TARGET]]
