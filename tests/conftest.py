"""Shared test setup: a service on the simulated bedroom, and a fake of the humidifier's network
package that records everything the service sends."""
import asyncio
import calendar
import collections
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from climate import config, simulate  # noqa: E402
from climate.service import Service  # noqa: E402
from climate.store import Store  # noqa: E402

NIGHT = float(calendar.timegm((2026, 11, 16, 20, 0, 0)))   # Monday 21:00 in Stockholm: Auto controls
DAY = float(calendar.timegm((2026, 11, 16, 11, 0, 0)))     # Monday 12:00 in Stockholm: Auto is paused
SENSORS = (config.Sensor(1, "SIM-1"), config.Sensor(2, "SIM-2"))


def make(at=NIGHT, humidity=33.0, sensors=True, db=":memory:"):
    """A service on a simulated bedroom. `t[0]` is its clock."""
    t = [at]
    room = simulate.Room(lambda: t[0], humidity)
    cfg = config.Config(sensors=SENSORS if sensors else (), humidifier_host="simulated")
    service = Service(cfg, Store(db), simulate.SimulatedSensors(room) if sensors else None,
                      simulate.SimulatedHumidifier(room), clock=lambda: t[0])
    return service, room, t


def run(service, t, rounds, seconds=config.SAMPLE_SECONDS):
    for _ in range(rounds):
        asyncio.run(service.step())
        t[0] += seconds


class FakeDevice:
    """The humidifier as the `aioairctrl` package reaches it. `log` holds every request the service
    sent, in order: ("read",) or ("send", values, retry_count, resync)."""

    def __init__(self):
        self.reported = {"D03102": 1, "D03128": 50, "D0310D": 0, "D03125": 61, "D03240": 0}
        self.log = []
        # What happens to the next requests: "lost" never arrives, "unanswered" arrives but its answer is lost
        self.read_faults, self.send_faults = collections.deque(), collections.deque()

    @property
    def sends(self):
        return [entry for entry in self.log if entry[0] == "send"]

    def module(self):
        device = self

        class CoAPClient:
            @classmethod
            async def create(cls, host, port=5683):
                return cls()

            async def get_status(self):
                device.log.append(("read",))
                if device.read_faults and device.read_faults.popleft():
                    await asyncio.sleep(3600)
                return dict(device.reported), 60

            async def set_control_values(self, data, retry_count=5, resync=True):
                device.log.append(("send", dict(data), retry_count, resync))
                fault = device.send_faults.popleft() if device.send_faults else None
                if fault != "lost":
                    device.reported.update(data)
                    device.reported["D0310D"] = 1 if device.reported["D03102"] == 1 and device.reported["D03128"] > 45 else 0
                if fault:
                    await asyncio.sleep(3600)
                return True

            async def shutdown(self):
                pass

        return types.SimpleNamespace(CoAPClient=CoAPClient)


@pytest.fixture
def device(monkeypatch):
    """Replaces the `aioairctrl` package, so the real PhilipsHumidifier code talks to a FakeDevice."""
    fake = FakeDevice()
    monkeypatch.setitem(sys.modules, "aioairctrl", fake.module())
    return fake
