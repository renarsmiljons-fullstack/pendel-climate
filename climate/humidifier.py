"""The Philips HU1510 humidifier, over its local encrypted CoAP interface (the `aioairctrl` package).

Keys are the ones the community Home Assistant integration uses for HU1509/HU1510.
The connection is known to drop now and then because of a bug on the Philips side, so every call
opens a fresh connection, has a timeout, and reports failure instead of raising. Control is built
so that an unreachable humidifier is safe: it keeps regulating itself against DEVICE_CEILING.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

POWER = "D03102"          # 1 on, 0 off
TARGET = "D03128"         # target humidity, 30-70 in steps of 5
HUMIDITY = "D03125"       # the humidifier's own humidity sensor
ERROR = "D03240"          # bit 8 set: out of water
TIMEOUT = 20


@dataclass(frozen=True)
class Status:
    power: bool
    target: int | None
    humidity: int | None
    water_empty: bool


def parse_status(reported: dict) -> Status:
    error = reported.get(ERROR) or 0
    return Status(power=reported.get(POWER) == 1, target=reported.get(TARGET), humidity=reported.get(HUMIDITY),
                  water_empty=bool(isinstance(error, int) and error & (1 << 8)))


class PhilipsHumidifier:
    def __init__(self, host: str):
        self.host = host

    async def _with_client(self, action):
        from aioairctrl import CoAPClient   # imported here so tests and the simulator run without it

        client = None
        try:
            async with asyncio.timeout(TIMEOUT):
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

    async def set(self, power: bool | None = None, target: int | None = None) -> bool:
        values = {}
        if power is not None:
            values[POWER] = 1 if power else 0
        if target is not None:
            values[TARGET] = target

        async def put(client):
            return await client.set_control_values(values)
        return bool(await self._with_client(put))
