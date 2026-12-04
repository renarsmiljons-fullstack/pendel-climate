"""The service loop: every few minutes read the sensors, store the readings, and nudge the humidifier.

Sensors and humidifier are passed in, so the same loop runs with real devices on the Pi and with
simulated ones on a laptop and in the tests.
"""
from __future__ import annotations

import asyncio
import time

from . import config, control
from .store import Store


class Service:
    def __init__(self, cfg: config.Config, store: Store, sensors, humidifier, clock=time.time):
        self.cfg, self.store, self.sensors, self.humidifier, self.clock = cfg, store, sensors, humidifier, clock
        self.device = None          # last humidifier status, or None while it cannot be reached
        self.device_at = None       # when it last answered
        self.decision = control.Decision(None, "no_sensors", "starting")
        self.ceiling_set = False
        self._loop = self._wake = None

    def wake(self) -> None:
        """Run the next round now instead of waiting (called from the API thread after a mode change)."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    @property
    def mode(self) -> str:
        return self.store.get("mode", "auto")

    def set_mode(self, mode: str) -> None:
        if mode not in control.MODES:
            raise ValueError(mode)
        self.store.set("mode", mode)

    def fresh_humidities(self, now: float) -> dict[int, float | None]:
        out = {}
        for s in self.cfg.sensors:
            r = self.store.latest(s.id)
            out[s.id] = r.humidity if r and now - r.at <= config.FRESH_SECONDS else None
        return out

    async def step(self) -> None:
        """One round. Never raises: a failed device is recorded and tried again next round."""
        now = self.clock()
        if self.sensors is not None:
            try:
                for reading in await self.sensors.read():
                    self.store.add(reading)
            except Exception:
                pass                # Bluetooth off or busy: the readings go stale and control holds back
        status = None
        if self.humidifier is not None:
            status = await self.humidifier.status()
            if status is not None:
                self.device, self.device_at = status, now
                if not self.ceiling_set or status.target != config.DEVICE_CEILING:
                    self.ceiling_set = await self.humidifier.set(target=config.DEVICE_CEILING)
            else:
                self.device = None
        last = self.store.last_switch()
        self.decision = control.decide(self.mode, self.fresh_humidities(now), self.cfg.primary,
                                       status.power if status else None, now - last["at"] if last else None)
        if self.decision.power is not None and status is not None:
            if await self.humidifier.set(power=self.decision.power):
                self.store.add_switch(now, self.decision.power, self.decision.reason)
                self.device = type(status)(self.decision.power, status.target, status.humidity, status.water_empty)
        elif status is not None and (last is None or last["power"] != status.power):
            # switched by hand, in the Philips app, or by the humidifier itself: note it for the chart
            self.store.add_switch(now, status.power, "changed at the humidifier")

    async def run(self) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        last_prune = 0.0
        while True:
            started = self.clock()
            await self.step()
            if started - last_prune > 86400:
                self.store.prune(started)
                last_prune = started
            try:
                await asyncio.wait_for(self._wake.wait(), max(5.0, config.SAMPLE_SECONDS - (self.clock() - started)))
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    def snapshot(self, range_name: str = "24h") -> dict:
        """Everything the board's Bedroom view shows, as one JSON-ready answer."""
        now = self.clock()
        sensors = []
        for s in self.cfg.sensors:
            r = self.store.latest(s.id)
            sensors.append({
                "id": s.id, "name": s.name,
                "humidity": round(r.humidity) if r else None, "temperature": round(r.temperature, 1) if r else None,
                "battery": r.battery if r else None, "age_seconds": round(now - r.at) if r else None,
                "fresh": bool(r and now - r.at <= config.FRESH_SECONDS),
                "history": self.store.history(s.id, now, range_name),
            })
        span = self.store.window(now, range_name)
        last = self.store.last_switch()
        d = self.device
        state = self.decision.state if (d is not None or self.humidifier is None) else "unreachable"
        if self.humidifier is None:
            state = "not_set_up"
        elif d is not None and d.water_empty:
            state = "water_empty"
        return {
            "at": now, "range": range_name, "start": span["start"], "step": span["step"],
            "target": {"low": config.TARGET_LOW, "high": config.TARGET_HIGH, "limit": config.UPPER_LIMIT},
            "sensors": sensors,
            "humidifier": {
                "set_up": self.humidifier is not None, "reachable": d is not None,
                "power": d.power if d else None, "since": last["at"] if last and d and last["power"] == d.power else None,
                "mode": self.mode, "state": state,
                "label": {**control.STATES, "unreachable": "Humidifier not answering", "not_set_up": "Not set up yet",
                          "water_empty": "Water tank empty"}[state],
                # on and off times are drawn on the 24-hour chart only
                "switches": self.store.switches(span["start"]) if range_name == "24h" else [],
            },
        }
