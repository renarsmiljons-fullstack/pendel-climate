"""SwitchBot Meter Plus readings from Bluetooth broadcasts.

The meters broadcast their reading every few seconds. Nothing connects to them: the service only
listens for a short window, so the Pi's radio (shared with 2.4 GHz Wi-Fi) is busy for seconds, not minutes.
The byte layout is the one SwitchBot documents and pySwitchbot decodes (adv_parsers/_sensor_th.py).
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from . import config

SERVICE_UUIDS = ("0000fd3d-0000-1000-8000-00805f9b34fb", "00000d00-0000-1000-8000-00805f9b34fb")
METER_MODELS = "iITt"   # Meter Plus and Meter


@dataclass(frozen=True)
class Reading:
    sensor: int
    at: float                # Unix time
    humidity: float          # % RH, calibration offset applied
    temperature: float       # °C
    battery: int | None      # %
    raw_humidity: int        # as broadcast


def decode(service_data: bytes) -> dict | None:
    """Decodes one broadcast's service data. Returns None for anything that is not a meter reading."""
    if len(service_data) < 6 or chr(service_data[0] & 0x7F) not in METER_MODELS:
        return None
    decimal, whole, humid = service_data[3], service_data[4], service_data[5]
    temperature = ((whole & 0x7F) + (decimal & 0x0F) / 10) * (1 if whole & 0x80 else -1)
    humidity = humid & 0x7F
    if temperature == 0 and humidity == 0:
        return None          # the meter sends zeros until its first measurement
    return {"temperature": temperature, "humidity": humidity, "battery": service_data[2] & 0x7F}


def to_reading(sensor: config.Sensor, service_data: bytes, at: float) -> Reading | None:
    d = decode(service_data)
    if d is None:
        return None
    humidity = max(0.0, min(100.0, d["humidity"] + sensor.humidity_offset))
    return Reading(sensor.id, at, humidity, d["temperature"], d["battery"], d["humidity"])


class BluetoothSensors:
    """Listens for the configured meters. Needs the `bleak` package and a powered Bluetooth radio."""

    def __init__(self, sensors: tuple[config.Sensor, ...]):
        self.by_address = {s.address: s for s in sensors}

    async def read(self, seconds: float = config.SCAN_SECONDS) -> list[Reading]:
        from bleak import BleakScanner   # imported here so tests and the simulator run without it

        latest: dict[int, Reading] = {}

        def seen(device, adv):
            sensor = self.by_address.get(device.address.upper())
            if not sensor:
                return
            for uuid in SERVICE_UUIDS:
                data = adv.service_data.get(uuid)
                reading = to_reading(sensor, bytes(data), time.time()) if data else None
                if reading:
                    latest[sensor.id] = reading

        async with BleakScanner(detection_callback=seen):
            await asyncio.sleep(seconds)
        return list(latest.values())


async def discover(seconds: float = 20) -> list[dict]:
    """Every SwitchBot meter in range, for setting up the config file."""
    from bleak import BleakScanner

    found: dict[str, dict] = {}

    def seen(device, adv):
        for uuid in SERVICE_UUIDS:
            data = adv.service_data.get(uuid)
            d = decode(bytes(data)) if data else None
            if d:
                found[device.address.upper()] = {"address": device.address.upper(), "rssi": adv.rssi, **d}

    async with BleakScanner(detection_callback=seen):
        await asyncio.sleep(seconds)
    return sorted(found.values(), key=lambda f: -f["rssi"])
