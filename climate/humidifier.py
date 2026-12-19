"""The Philips HU1509 humidifier, over its local encrypted CoAP interface (the `aioairctrl` package).

Keys are the ones the community Home Assistant integration uses for HU1509/HU1510.

The service reads the status and changes two values: the humidity target, which starts and stops
the mist silently, and power. Switching power makes the humidifier beep, so the service sends it
only at the edges of Auto's hours, when nobody sleeps (see `Service.tend`).

The humidifier is slow now and then: an answer can take 20 to 30 seconds, and two requests in a
row can be lost. So every call opens a fresh connection, has a timeout, sends its request once,
and reports failure instead of raising. The caller reads the status again before it sends anything
a second time.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from . import config

POWER = "D03102"          # 1 on, 0 off. Switching it beeps.
TARGET = "D03128"         # target humidity, 30-70 in steps of 5
MISTING = "D0310D"        # 0 idle, 1 to 3 misting (the bedroom's HU1509 reports 3)
HUMIDITY = "D03125"       # the humidifier's own humidity sensor. It swings by 15 points: never used for control.
ERROR = "D03240"          # bit 8 set: out of water
TARGETS = range(30, 71, 5)


@dataclass(frozen=True)
class Status:
    power: bool              # switched on. Someone at the humidifier or in the app decides this.
    target: int | None       # the humidity target it is set to
    misting: bool | None     # misting now
    humidity: int | None     # its own reading, for --check-humidifier only
    water_empty: bool


def parse_status(reported: dict) -> Status:
    error = reported.get(ERROR) or 0
    misting = reported.get(MISTING)
    return Status(power=reported.get(POWER) == 1, target=reported.get(TARGET),
                  misting=None if misting is None else misting != 0, humidity=reported.get(HUMIDITY),
                  water_empty=bool(isinstance(error, int) and error & (1 << 8)))


class PhilipsHumidifier:
    def __init__(self, host: str):
        self.host = host

    async def _with_client(self, action):
        from aioairctrl import CoAPClient   # imported here so tests and the simulator run without it

        client = None
        try:
            async with asyncio.timeout(config.ANSWER_SECONDS):
                client = await CoAPClient.create(self.host)
                return await action(client)
        except Exception:
            return None
        finally:
            if client is not None:
                try:
                    async with asyncio.timeout(5):
                        await client.shutdown()
                except Exception:
                    pass

    async def status(self) -> Status | None:
        async def get(client):
            reported, _max_age = await client.get_status()
            return parse_status(reported)
        return await self._with_client(get)

    async def set_target(self, target: int) -> bool:
        """Sets the humidity target, once. False means no answer: read the status before trying again."""
        if target not in TARGETS:
            return False

        async def post(client):   # the package would otherwise send the same change up to 6 times
            return await client.set_control_values({TARGET: target}, retry_count=0, resync=False)
        return bool(await self._with_client(post))

    async def set_power(self, on: bool) -> bool:
        """Switches the humidifier on or off, once. It beeps. False means no answer: read the status before trying again."""
        async def post(client):
            return await client.set_control_values({POWER: 1 if on else 0}, retry_count=0, resync=False)
        return bool(await self._with_client(post))


async def patient_status(humidifier, clock=time.monotonic, sleep=asyncio.sleep) -> Status | None:
    """Asks for the status the way the service does: one unanswered request is not a fault.
    Tries again, at least RETRY_SECONDS apart, and gives up after SILENT_SECONDS without an answer."""
    began = clock()
    while True:
        asked = clock()
        status = await humidifier.status()
        if status is not None or clock() - began >= config.SILENT_SECONDS:
            return status
        await sleep(max(0.0, config.RETRY_SECONDS - (clock() - asked)))
