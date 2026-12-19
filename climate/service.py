"""The service: two loops that never wait for each other.

- The sensor loop reads the sensors every few minutes and stores the readings.
- The humidifier loop reads the humidifier's status, and changes its humidity target when
  climate/control.py says so. The humidifier can take half a minute to answer, or not answer at
  all. That never holds up the sensor loop or the answers to the board.

Before every change the humidifier loop reads what the humidifier is set to, so it never sends
the same change twice. It switches the humidifier on or off only at the edges of Auto's hours:
on when the night hours or a 3-hour run begin, off when they end. Switching power beeps.

Sensors and humidifier are passed in, so the same loops run with real devices on the Pi and with
simulated ones on a laptop and in the tests.
"""
from __future__ import annotations

import asyncio
import dataclasses
import time

from . import config, control, hours, psychro
from .store import Store


def _log(message: str) -> None:
    """One line in the service's journal (`journalctl --user -u pendel-climate`)."""
    print(message, flush=True)


class Service:
    def __init__(self, cfg: config.Config, store: Store, sensors, humidifier, clock=time.time, reset_radio=None):
        self.cfg, self.store, self.sensors, self.humidifier, self.clock = cfg, store, sensors, humidifier, clock
        self.reset_radio = reset_radio  # switches the Bluetooth radio off and on: async, returns True when it worked
        self.deaf_rounds = 0        # sensor rounds in a row that heard no sensor at all
        self.device = None          # the humidifier's last status, or None before its first answer
        self.silent_since = None    # when the first request of a row without an answer was sent
        self._unanswered = None     # a change whose answer was lost: (target, at, reason)
        self._active_before = None  # whether Auto was in charge at the last round. None: just started
        self._power_due = None      # a power switch still to make: (on, when its edge was)
        self._loop = self._wake = None

    # ---------- What was chosen on the board ----------

    def wake(self) -> None:
        """Look at the humidifier now instead of waiting (called from the API thread after a change on the board)."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    @property
    def mode(self) -> str:
        return self.store.get("mode", "auto")

    def set_mode(self, mode: str) -> None:
        if mode not in control.MODES:
            raise ValueError(mode)
        if mode == self.mode:
            return
        self.store.set("mode", mode)
        self.store.set("run_until", "0")     # leaving Auto ends a 3-hour run
        self.store.set("idled", "0")         # mode "off" stops the mist once, each time it is chosen

    def run_until(self, now: float) -> float | None:
        """When the 3-hour run ends, or None when no run is on. The night hours take a run over."""
        until = float(self.store.get("run_until", "0"))
        return until if self.mode == "auto" and now < until and not hours.is_night(now) else None

    def can_start_run(self, now: float) -> bool:
        return (self.mode == "auto" and bool(self.cfg.sensors) and self.humidifier is not None
                and not hours.is_night(now) and self.run_until(now) is None)

    def start_run(self) -> bool:
        now = self.clock()
        if not self.can_start_run(now):
            return False
        self.store.set("run_until", repr(now + config.RUN_SECONDS))   # stored, so a restart keeps the run
        return True

    def stop_run(self) -> None:
        self.store.set("run_until", "0")

    # ---------- Deciding ----------

    def fresh_humidities(self, now: float) -> dict[int, float | None]:
        out = {}
        for s in self.cfg.sensors:
            r = self.store.latest(s.id)
            out[s.id] = r.humidity if r and now - r.at <= config.FRESH_SECONDS else None
        return out

    def _decide(self, now: float, device) -> control.Decision:
        changed = float(self.store.get("changed_at", "0"))
        return control.decide(self.mode, bool(self.cfg.sensors), self.fresh_humidities(now), device,
                              now - changed if changed else None,
                              hours.is_night(now) or self.run_until(now) is not None,
                              self.store.get("idled", "0") == "1")

    def _changed(self, target: int, at: float, reason: str) -> None:
        self.store.set("changed_at", repr(at))
        self.store.set("changed_to", str(target))
        self.store.set("changed_why", reason)

    def _note_misting(self, misting: bool | None, now: float) -> None:
        """Keeps the history of misting on and off, with why: the service's own change, or someone else's."""
        last = self.store.last_switch()
        if misting is None or (last is not None and last["power"] == misting):
            return
        ours = (now - float(self.store.get("changed_at", "0")) <= config.SAMPLE_SECONDS
                and (self.store.get("changed_to", "") == str(config.MIST_TARGET)) == misting)
        self.store.add_switch(now, misting, self.store.get("changed_why", "") if ours else "changed at the humidifier")

    # ---------- The two kinds of round ----------

    async def read_sensors(self) -> None:
        """Reads the sensors and stores the readings. Never raises.

        Bluetooth off or busy: the readings go stale and control stops the mist. A round that hears
        no sensor at all is logged. After DEAF_ROUNDS such rounds in a row the radio is switched off
        and on, and again after each further DEAF_ROUNDS: a radio stuck in a scan hears nothing until then."""
        if self.sensors is None:
            return
        heard, error = 0, None
        try:
            async with asyncio.timeout(config.SCAN_SECONDS + 20):
                for reading in await self.sensors.read():
                    self.store.add(reading)
                    heard += 1
        except Exception as e:
            error = e
        if heard:
            if self.deaf_rounds:
                _log(f"Sensors heard again after {self.deaf_rounds} round(s) without any")
            self.deaf_rounds = 0
            return
        self.deaf_rounds += 1
        if self.deaf_rounds == 1 or self.deaf_rounds % config.DEAF_ROUNDS == 0:
            why = f": {type(error).__name__}: {error}" if error is not None else ""
            _log(f"No sensor heard, {self.deaf_rounds} round(s) in a row{why}")
        if self.reset_radio is not None and self.deaf_rounds % config.DEAF_ROUNDS == 0:
            try:
                ok = await self.reset_radio()
            except Exception:
                ok = False
            _log("Bluetooth reset" if ok else "Resetting Bluetooth failed")

    async def tend(self) -> tuple[bool, bool]:
        """One round with the humidifier: read its status, then send at most one change.
        Returns (it answered, a change was sent). Never raises."""
        if self.humidifier is None:
            return True, False
        asked = self.clock()
        status = await self.humidifier.status()
        now = self.clock()
        if status is None:
            if self.silent_since is None:
                self.silent_since = asked
            return False, False
        self.silent_since, self.device = None, status
        if self._unanswered and self._unanswered[0] == status.target:
            self._changed(*self._unanswered)        # the change arrived; only its answer was lost
        self._unanswered = None
        if self.mode == "off" and status.target == config.IDLE_TARGET:
            self.store.set("idled", "1")
        self._note_misting(status.misting, now)
        active = hours.is_night(now) or self.run_until(now) is not None
        edge = control.power_edge(self.mode, bool(self.cfg.sensors), self._active_before, active)
        self._active_before = active
        if edge is not None:
            self._power_due = (edge, now)
        if self._power_due is not None:
            on, since = self._power_due
            if self.mode != "auto" or now - since > config.POWER_EDGE_SECONDS or status.power == on:
                self._power_due = None      # done, given up on, or switched by hand already
            elif on:                        # on first: nothing else can be changed while it is off
                return True, await self._switch(status, True)
        decision = self._decide(now, status)
        if decision.target is None:
            if self._power_due is not None:  # off once the mist has been stopped
                return True, await self._switch(status, False)
            return True, False
        if await self.humidifier.set_target(decision.target):
            self._changed(decision.target, now, decision.reason)
            self.device = dataclasses.replace(status, target=decision.target)
            if self.mode == "off":
                self.store.set("idled", "1")
        else:
            self._unanswered = (decision.target, now, decision.reason)
        return True, True

    async def _switch(self, status, on: bool) -> bool:
        """Switches power once. A lost answer is retried after the next status read, until POWER_EDGE_SECONDS."""
        if await self.humidifier.set_power(on):
            self._power_due = None
            self.device = dataclasses.replace(status, power=on)
            _log(f"Humidifier switched {'on' if on else 'off'}: Auto's hours {'began' if on else 'ended'}")
        return True

    async def step(self) -> None:
        """One round of each kind, one after the other: for the simulator and the tests."""
        await self.read_sensors()
        await self.tend()

    async def leave_idle(self) -> None:
        """Called when the service stops. Nobody would then stop the mist at 45 %, so Auto stops it now.
        Manual and Off are left alone, as always."""
        if self.humidifier is None or self.mode != "auto" or not self.cfg.sensors:
            return
        status = await self.humidifier.status()
        if status is not None and status.power and status.target not in (None, config.IDLE_TARGET):
            if await self.humidifier.set_target(config.IDLE_TARGET):
                self._changed(config.IDLE_TARGET, self.clock(), "the service stopped")

    # ---------- The loops ----------

    async def _pause(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    async def _wait(self, seconds: float) -> None:
        """Waits, but not past a change on the board or a new sensor reading."""
        try:
            await asyncio.wait_for(self._wake.wait(), max(0.0, seconds))
        except asyncio.TimeoutError:
            pass

    async def _sensor_loop(self) -> None:
        last_prune = 0.0
        while True:
            started = time.monotonic()
            await self.read_sensors()
            self._wake.set()        # new readings: decide now
            try:
                if self.clock() - last_prune > 86400:
                    last_prune = self.clock()
                    self.store.prune(last_prune)
            except Exception:
                pass
            await self._pause(max(config.SAMPLE_SECONDS / 60, config.SAMPLE_SECONDS - (time.monotonic() - started)))

    async def _humidifier_loop(self) -> None:
        while self.humidifier is not None:
            self._wake.clear()
            started = time.monotonic()
            try:
                answered, sent = await self.tend()
            except Exception:
                answered = sent = False
            if not answered:        # one slow or lost answer is not a fault: try again, but not at once
                await self._pause(config.RETRY_SECONDS - (time.monotonic() - started))
            else:
                await self._wait(config.CONFIRM_SECONDS if sent else config.POLL_SECONDS)

    async def run(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        await asyncio.gather(self._sensor_loop(), self._humidifier_loop())

    # ---------- What the board reads ----------

    def snapshot(self, range_name: str = "24h") -> dict:
        """Everything the board's Bedroom view shows, as one JSON-ready answer."""
        now = self.clock()
        sensors, fresh = [], []
        for s in self.cfg.sensors:
            r = self.store.latest(s.id)
            absolute, dew = psychro.derived(r.temperature, r.humidity) if r else (None, None)
            sensors.append({
                "id": s.id, "name": s.name,
                "humidity": round(r.humidity) if r else None, "temperature": round(r.temperature, 1) if r else None,
                # moisture that does not depend on the temperature at the sensor: g/m³ and °C
                "absolute_humidity": absolute, "dew_point": dew,
                "battery": r.battery if r else None, "age_seconds": round(now - r.at) if r else None,
                "fresh": bool(r and now - r.at <= config.FRESH_SECONDS),
                "history": self.store.history(s.id, now, range_name),
            })
            if sensors[-1]["fresh"]:
                fresh.append(r)
        difference = None           # Sensor 1 minus Sensor 2, while both have a fresh reading
        if len(self.cfg.sensors) == 2 and len(fresh) == 2:
            a, b = fresh
            dew_a, dew_b = psychro.dew_point(a.temperature, a.humidity), psychro.dew_point(b.temperature, b.humidity)
            difference = {
                "humidity": round(a.humidity - b.humidity, 1), "temperature": round(a.temperature - b.temperature, 1),
                "absolute_humidity": round(psychro.absolute_humidity(a.temperature, a.humidity)
                                           - psychro.absolute_humidity(b.temperature, b.humidity), 1),
                "dew_point": None if dew_a is None or dew_b is None else round(dew_a - dew_b, 1),
            }
        span = self.store.window(now, range_name)
        last = self.store.last_switch()
        set_up = self.humidifier is not None
        # One slow or lost answer is not a fault: the last status holds until SILENT_SECONDS have passed
        silent = set_up and self.silent_since is not None and now - self.silent_since >= config.SILENT_SECONDS
        d = None if silent else self.device
        state = self._decide(now, d).state
        if not set_up:
            state = "not_set_up"
        elif silent:
            state = "unreachable"
        elif d is not None and d.water_empty:
            state = "water_empty"
        misting = d.misting if d else None
        until = self.run_until(now)
        return {
            "at": now, "range": range_name, "start": span["start"], "step": span["step"],
            "target": {"low": config.TARGET_LOW, "high": config.TARGET_HIGH, "limit": config.UPPER_LIMIT},
            "sensors": sensors, "difference": difference,
            "humidifier": {
                "set_up": set_up, "reachable": set_up and not silent,
                # power: misting now. since: when that last changed.
                "power": misting, "since": last["at"] if last and misting is not None and last["power"] == misting else None,
                "mode": self.mode, "state": state,
                "label": {**control.STATES, "unreachable": "Humidifier not answering", "not_set_up": "Not set up yet",
                          "water_empty": "Water tank empty"}[state],
                "next_start": hours.next_night_start(now) if state == "resting" else None,
                # the night hours in the chart's span, when Auto switches the humidifier on
                "on_periods": hours.night_periods(span["start"], now),
                "can_boost": self.can_start_run(now), "boost": {"until": until} if until else None,
                # misting on and off, drawn on the 24-hour chart only
                "switches": self.store.switches(span["start"]) if range_name == "24h" else [],
            },
        }
