"""Decides what to tell the humidifier. Pure: no clock, no network, no database.

The humidifier's humidity target starts and stops the mist: MIST_TARGET starts it and IDLE_TARGET
stops it. Power is switched only at the edges of Auto's hours (`power_edge`), because it beeps.

The rules, in order:
1. No sensors configured: send nothing, in any mode.
2. Mode "manual": send nothing. The humidifier is run from the phone app.
3. A humidifier that is switched off, or whose target is not known: send nothing.
4. Mode "off": stop the mist once, then send nothing.
5. Auto outside the night hours, with no 3-hour run on: paused. Stop the mist.
6. No fresh sensor: stop the mist.
7. Any fresh sensor at or above the ceiling: stop the mist at once.
8. The driest fresh sensor decides: mist below the target's low edge, stop at its high edge,
   and no change in between. That gap is the hysteresis.
9. At least the minimum interval between two changes made by rules 6 and 8. Rules 4, 5 and 7
   do not wait for it.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import config

MODES = ("auto", "manual", "off")


def power_edge(mode: str, configured: bool, active_before: bool | None, active_now: bool) -> bool | None:
    """Whether to switch the humidifier on (True) or off (False) now, or None: leave power alone.

    Auto switches it on when its hours begin (the night hours or a 3-hour run) and off when they end.
    Only at that edge: active_before None means the service has just started, which is no edge, so a
    restart in the night never switches power. Manual, Off and no sensors never switch power."""
    if mode != "auto" or not configured or active_before is None or active_before == active_now:
        return None
    return active_now


@dataclass(frozen=True)
class Decision:
    target: int | None    # the target to set on the humidifier, or None: send nothing
    state: str            # what the board shows: see STATES
    reason: str


# state: what it means on the board
STATES = {
    "in_target": "In target",
    "raising": "Raising humidity",
    "above_target": "Above target",
    "too_humid": "Too humid · stopped",
    "no_sensors": "No sensor readings",
    "resting": "Paused until the night hours",
    "powered_off": "Humidifier is switched off",
    "manual": "Manual",
    "off": "Off",
}


def decide(mode: str, configured: bool, humidities: dict[int, float | None], device,
           seconds_since_change: float | None, active: bool, idled: bool = False) -> Decision:
    """configured: whether any sensor is set up.
    humidities: sensor id -> fresh reading, or None when that sensor has no fresh reading.
    device: the humidifier's last status (power, target), or None while it is not known.
    seconds_since_change: how long ago the service last changed the target.
    active: Auto is in charge now: the night hours, or a 3-hour run.
    idled: mode "off" has already stopped the mist once."""
    fresh = [v for v in humidities.values() if v is not None]
    if not configured:
        return Decision(None, {"manual": "manual", "off": "off"}.get(mode, "no_sensors"), "no sensors configured")
    if mode == "manual":
        return Decision(None, "manual", "manual mode")
    switched_on = device is not None and device.power
    settled = seconds_since_change is None or seconds_since_change >= config.MIN_CHANGE_SECONDS

    def to(target: int, state: str, reason: str, wait: bool = False) -> Decision:
        if not switched_on or device.target is None or device.target == target or (wait and not settled):
            return Decision(None, state, reason)
        return Decision(target, state, reason)

    if mode == "off":
        return Decision(None, "off", "control is off") if idled else to(config.IDLE_TARGET, "off", "control switched off on the board")
    if not active:
        return to(config.IDLE_TARGET, "resting" if fresh else "no_sensors", "outside the night hours")
    if not fresh:
        return to(config.IDLE_TARGET, "no_sensors", "no fresh sensor reading", wait=True)
    driest, wettest = min(fresh), max(fresh)
    if wettest >= config.UPPER_LIMIT:
        return to(config.IDLE_TARGET, "too_humid", f"a sensor reads {wettest:.0f} %")
    if device is not None and not device.power:
        return Decision(None, "powered_off", "switched off at the humidifier or in the app")
    state = "raising" if driest < config.TARGET_LOW else "above_target" if driest > config.TARGET_HIGH else "in_target"
    if driest < config.TARGET_LOW:
        want = config.MIST_TARGET
    elif driest >= config.TARGET_HIGH:
        want = config.IDLE_TARGET
    else:                 # inside the band: keep misting if it mists, and idle otherwise
        want = config.MIST_TARGET if device is not None and device.target == config.MIST_TARGET else config.IDLE_TARGET
    return to(want, state, f"driest sensor reads {driest:.0f} %", wait=True)
