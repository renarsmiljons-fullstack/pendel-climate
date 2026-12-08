"""Moisture in the air, calculated from a temperature and a relative humidity. Pure.

Relative humidity depends on temperature: the same air reads drier next to the radiator than by
the bed. These two values do not, so they show whether two places really differ in moisture:

- absolute humidity: grams of water vapour in a cubic metre of air
- dew point: the temperature at which that air starts to form condensation

Both use the Magnus formula with the constants the WMO recommends over water (-45 to 60 °C).
Nothing here is stored and nothing here is used for control: the humidifier follows relative humidity.
"""
from __future__ import annotations

import math

MAGNUS_A, MAGNUS_B = 17.62, 243.12   # for temperatures in °C


def saturation_pressure(temperature: float) -> float:
    """The vapour pressure of saturated air, in hPa."""
    return 6.112 * math.exp(MAGNUS_A * temperature / (MAGNUS_B + temperature))


def absolute_humidity(temperature: float, humidity: float) -> float:
    """Water vapour in g/m³, from °C and % relative humidity."""
    return 216.7 * humidity / 100 * saturation_pressure(temperature) / (273.15 + temperature)


def dew_point(temperature: float, humidity: float) -> float | None:
    """The dew point in °C, or None for air with no moisture at all."""
    if humidity <= 0:
        return None
    gamma = math.log(humidity / 100) + MAGNUS_A * temperature / (MAGNUS_B + temperature)
    return MAGNUS_B * gamma / (MAGNUS_A - gamma)


def derived(temperature: float | None, humidity: float | None) -> tuple[float | None, float | None]:
    """(absolute humidity, dew point), each rounded to one decimal, or None where it cannot be calculated."""
    if temperature is None or humidity is None:
        return None, None
    dew = dew_point(temperature, humidity)
    return round(absolute_humidity(temperature, humidity), 1), None if dew is None else round(dew, 1)
