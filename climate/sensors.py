"""SwitchBot Meter Plus readings from Bluetooth broadcasts.

Nothing connects to the meters: the service only listens. A meter broadcasts its reading in one of two
layouts, and both are read here:

- manufacturer data under SwitchBot's company id. This is what the bedroom's meters send today.
  It has no battery level.
- service data, the older layout, which also has the battery level.

A meter can be slow: one broadcast every 15 to 20 seconds. So a round listens until every configured
meter has been heard, and at most `SCAN_SECONDS`. The Pi's radio is shared with 2.4 GHz Wi-Fi, and
stopping early keeps it free for most of the time.
The byte layouts are the ones pySwitchbot decodes (adv_parsers/_sensor_th.py).
"""
from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass, replace

from . import config

SERVICE_UUIDS = ("0000fd3d-0000-1000-8000-00805f9b34fb", "00000d00-0000-1000-8000-00805f9b34fb")
METER_MODELS = "iITt"       # Meter Plus and Meter
SWITCHBOT_COMPANY = 0x0969
METER_DATA_LENGTH = 11      # the meter's manufacturer data: its address (6), a counter (2), the reading (3)
DISCOVER_SECONDS = 45       # long enough to hear a slow meter two or three times


@dataclass(frozen=True)
class Reading:
    sensor: int
    at: float                # Unix time
    humidity: float          # % RH, calibration offset applied
    temperature: float       # °C
    battery: int | None      # %. None when the broadcast has no battery level: that is not a fault
    raw_humidity: int        # as broadcast


def _values(decimal: int, whole: int, humid: int, battery: int | None) -> dict | None:
    temperature = ((whole & 0x7F) + (decimal & 0x0F) / 10) * (1 if whole & 0x80 else -1)
    humidity = humid & 0x7F
    if temperature == 0 and humidity == 0:
        return None          # the meter sends zeros until its first measurement
    return {"temperature": temperature, "humidity": humidity, "battery": battery}


def decode(service_data: bytes) -> dict | None:
    """Decodes one broadcast's service data. Returns None for anything that is not a meter reading."""
    if len(service_data) < 6 or chr(service_data[0] & 0x7F) not in METER_MODELS:
        return None
    return _values(service_data[3], service_data[4], service_data[5], service_data[2] & 0x7F)


def decode_manufacturer(data: bytes, address: str) -> dict | None:
    """Decodes one broadcast's manufacturer data (company id 0x0969). Returns None for anything that is
    not a meter reading. The SwitchBot hub uses the same company id with a longer layout: it is not a meter."""
    if len(data) != METER_DATA_LENGTH:
        return None
    try:
        own = bytes.fromhex(address.replace(":", ""))
    except ValueError:
        own = b""
    if len(own) == 6 and data[:6] != own:
        return None          # the data starts with the sender's own address
    return _values(data[8], data[9], data[10], None)


def decode_broadcast(address: str, manufacturer_data: dict, service_data: dict) -> dict | None:
    """The reading in one broadcast, from whichever layout it has. The battery level comes with service data only."""
    found = None
    data = manufacturer_data.get(SWITCHBOT_COMPANY)
    if data:
        found = decode_manufacturer(bytes(data), address)
    for uuid in SERVICE_UUIDS:
        data = service_data.get(uuid)
        d = decode(bytes(data)) if data else None
        if d:
            found = d
    return found


def to_reading(sensor: config.Sensor, values: dict | bytes | None, at: float) -> Reading | None:
    """A stored reading from decoded values (or from service data bytes), with the calibration applied."""
    d = decode(values) if isinstance(values, (bytes, bytearray)) else values
    if d is None:
        return None
    humidity = max(0.0, min(100.0, d["humidity"] + sensor.humidity_offset))
    return Reading(sensor.id, at, humidity, d["temperature"], d["battery"], d["humidity"])


def _scanner(callback):
    from bleak import BleakScanner   # imported here so tests and the simulator run without it
    return BleakScanner(detection_callback=callback)


class BluetoothSensors:
    """Listens for the configured meters. Needs the `bleak` package and a powered Bluetooth radio."""

    def __init__(self, sensors: tuple[config.Sensor, ...], scanner=_scanner, clock=time.time):
        self.by_address = {s.address.upper(): s for s in sensors}
        self.scanner, self.clock = scanner, clock

    async def read(self, seconds: float = config.SCAN_SECONDS) -> list[Reading]:
        """The latest reading of each meter heard. Stops listening when all of them have been heard."""
        latest: dict[int, Reading] = {}
        all_heard = asyncio.Event()

        def seen(device, adv):
            sensor = self.by_address.get(device.address.upper())
            if not sensor:
                return               # the hub and the neighbours' devices: nothing is kept of them
            reading = to_reading(sensor, decode_broadcast(device.address, adv.manufacturer_data, adv.service_data),
                                 self.clock())
            if not reading:
                return
            before = latest.get(sensor.id)
            if reading.battery is None and before is not None:
                reading = replace(reading, battery=before.battery)
            latest[sensor.id] = reading
            if len(latest) == len(self.by_address):
                all_heard.set()

        async with self.scanner(seen):
            try:
                await asyncio.wait_for(all_heard.wait(), seconds)
            except asyncio.TimeoutError:
                pass
        return list(latest.values())


async def discover(seconds: float = DISCOVER_SECONDS, scanner=_scanner) -> list[dict]:
    """Every SwitchBot meter in range, strongest signal first, for setting up the config file."""
    found: dict[str, dict] = {}

    def seen(device, adv):
        address = device.address.upper()
        d = decode_broadcast(address, adv.manufacturer_data, adv.service_data)
        if d:
            if d["battery"] is None and address in found:
                d["battery"] = found[address]["battery"]
            found[address] = {"address": address, "rssi": adv.rssi, **d}

    async with scanner(seen):
        await asyncio.sleep(seconds)
    return sorted(found.values(), key=lambda f: -f["rssi"])


RESTART_BLUETOOTH = ("sudo", "-n", "/usr/bin/systemctl", "restart", "bluetooth.service")
POWER_CYCLE = (("bluetoothctl", "power", "off"), ("bluetoothctl", "power", "on"))


async def _run(command: tuple[str, ...]) -> bool:
    """Runs one command. True when it exits 0. Never raises; a command still running when its caller's
    time limit ends is killed."""
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(*command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return await proc.wait() == 0
    except Exception:
        return False
    finally:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass


async def reset_radio(seconds: float = config.RADIO_RESET_SECONDS) -> bool:
    """Gets a stuck Bluetooth stack listening again. Returns True when a step worked.

    BlueZ can get stuck in a scan that never stops: every round then fails with
    `org.bluez.Error.InProgress`, or hears nothing at all. It happened on 2026-12-14 and again right
    after a reboot, when the first scan started while the radio was still coming up. Switching the
    radio off and on does not end it: only restarting bluetoothd does. So that comes first. It needs the
    sudoers rule pi/setup.sh installs, which allows exactly that one command. Without the rule, `sudo -n`
    fails at once and the radio is switched off and on instead.
    Has a time limit, and reports failure instead of raising."""
    try:
        async with asyncio.timeout(seconds):
            if await _run(RESTART_BLUETOOTH):
                await asyncio.sleep(3)      # bluetoothd powers the radio up again
                return True
            for command in POWER_CYCLE:
                if not await _run(command):
                    return False
            return True
    except Exception:
        return False
