"""Decides what to tell the humidifier. Pure: no clock, no network, no database.

The rules, in order:
1. Mode "manual": send nothing. The humidifier is run by hand.
2. Mode "off": switch it off, then send nothing.
3. Any fresh sensor at or above the ceiling: switch it off at once.
4. No fresh sensor: send nothing new. The humidifier keeps regulating itself against the
   ceiling set on the device, so a silent Pi or a dead battery never leaves it running unchecked.
5. Follow the primary sensor (the other one if the primary is quiet): on below the target's
   low edge, off at its high edge, and no change in between. That gap is the hysteresis.
6. Never switch more often than the minimum interval (rule 3 ignores this).
"""
from __future__ import annotations

from dataclasses import dataclass

from . import config

MODES = ("auto", "manual", "off")


@dataclass(frozen=True)
class Decision:
    power: bool | None    # True: switch on. False: switch off. None: leave it alone.
    state: str            # what the board shows: see STATES
    reason: str


# state: what it means on the board
STATES = {
    "in_target": "In target",
    "raising": "Raising humidity",
    "above_target": "Above target",
    "too_humid": "Too humid · off",
    "no_sensors": "No sensor readings",
    "manual": "Manual",
    "off": "Off",
}


def decide(mode: str, humidities: dict[int, float | None], primary: int, power: bool | None,
           seconds_since_switch: float | None) -> Decision:
    """humidities: sensor id -> fresh reading, or None when that sensor has no fresh reading.
    power: whether the humidifier is on, or None when it cannot be reached."""
    fresh = {k: v for k, v in humidities.items() if v is not None}
    if mode == "manual":
        return Decision(None, "manual", "manual mode")
    if mode == "off":
        return Decision(False if power is not False else None, "off", "switched off on the board")
    if fresh and max(fresh.values()) >= config.UPPER_LIMIT:
        return Decision(False if power is not False else None, "too_humid", f"a sensor reads {max(fresh.values()):.0f} %")
    if not fresh:
        return Decision(None, "no_sensors", "no fresh sensor reading")
    value = fresh.get(primary, next(iter(fresh.values())))
    settled = seconds_since_switch is None or seconds_since_switch >= config.MIN_SWITCH_SECONDS
    if value < config.TARGET_LOW:
        want = True
    elif value >= config.TARGET_HIGH:
        want = False
    else:
        want = None
    state = "raising" if value < config.TARGET_LOW else "above_target" if value > config.TARGET_HIGH else "in_target"
    if want is None or want == power or not settled:
        return Decision(None, state, "no change")
    return Decision(want, state, f"sensor reads {value:.0f} %")
