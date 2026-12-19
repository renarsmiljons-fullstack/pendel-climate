"""Decoding SwitchBot meter broadcasts, and listening for them.

REAL is a real service-data payload from pySwitchbot's own tests. BED and CRIB are the bedroom's two
meters as the Pi heard them on 2026-12-08: manufacturer data only, with no battery level."""
import asyncio
import time
import types

from climate import config, sensors
from climate.sensors import (SERVICE_UUIDS, SWITCHBOT_COMPANY, BluetoothSensors, Reading, decode, decode_broadcast,
                             decode_manufacturer, discover, to_reading)
from climate.service import Service
from climate.store import Store
from conftest import NIGHT

BED_ADDRESS, CRIB_ADDRESS, HUB_ADDRESS = "CE:1C:41:06:44:01", "CE:1C:40:46:14:62", "68:EE:8F:C1:EA:C6"
BED = bytes.fromhex("ce1c41064401" "3303" "089728")      # Sensor 1: 23.8 Â°C, 40 %
CRIB = bytes.fromhex("ce1c40461462" "4903" "059728")     # Sensor 2: 23.5 Â°C, 40 %
HUB = bytes.fromhex("68ee8fc1eac6" "5a00" "089728" "0102030405")   # the hub: same company id, longer layout
PAIR = (config.Sensor(1, BED_ADDRESS), config.Sensor(2, CRIB_ADDRESS, humidity_offset=1.5))


def broadcast(address, manufacturer=None, service=None, rssi=-70):
    """One broadcast as bleak hands it to the callback."""
    return (types.SimpleNamespace(address=address),
            types.SimpleNamespace(manufacturer_data={SWITCHBOT_COMPANY: manufacturer} if manufacturer else {},
                                  service_data={SERVICE_UUIDS[0]: service} if service else {}, rssi=rssi))


def air(*schedule):
    """A scanner that hears the given (seconds after start, broadcast) pairs. `air.open` counts open scanners."""
    def scanner(callback):
        class Scanner:
            async def __aenter__(self):
                scanner.open += 1
                self.tasks = [asyncio.ensure_future(self.later(delay, b)) for delay, b in schedule]

            async def later(self, delay, b):
                await asyncio.sleep(delay)
                callback(*b)

            async def __aexit__(self, *exc):
                scanner.open -= 1
                for task in self.tasks:
                    task.cancel()
        return Scanner()
    scanner.open = 0
    return scanner


# ---------- R1: the bedroom's meters as they broadcast today ----------

def test_decodes_the_two_bedroom_sensors_as_the_pi_heard_them():
    assert decode_manufacturer(BED, BED_ADDRESS) == {"temperature": 23.8, "humidity": 40, "battery": None}
    assert decode_manufacturer(CRIB, CRIB_ADDRESS) == {"temperature": 23.5, "humidity": 40, "battery": None}


def test_manufacturer_data_below_zero_and_the_all_zero_first_broadcast():
    cold = BED[:8] + bytes([0x05, 0x03, 0x80 | 41])
    assert decode_manufacturer(cold, BED_ADDRESS) == {"temperature": -3.5, "humidity": 41, "battery": None}
    assert decode_manufacturer(BED[:8] + bytes(3), BED_ADDRESS) is None


def test_the_service_reads_both_bedroom_sensors():
    scanner = air((0.0, broadcast(BED_ADDRESS, BED)), (0.01, broadcast(CRIB_ADDRESS, CRIB)))
    readings = asyncio.run(BluetoothSensors(PAIR, scanner, clock=lambda: 1000.0).read(seconds=1))
    assert sorted(readings, key=lambda r: r.sensor) == [Reading(1, 1000.0, 40.0, 23.8, None, 40),
                                                        Reading(2, 1000.0, 41.5, 23.5, None, 40)]   # calibrated


def test_the_address_is_matched_in_any_letter_case():
    sensors = BluetoothSensors((config.Sensor(1, BED_ADDRESS.lower()),), air((0.0, broadcast(BED_ADDRESS.lower(), BED))))
    assert [r.temperature for r in asyncio.run(sensors.read(seconds=1))] == [23.8]


# ---------- R2: --discover lists the meters and not the hub ----------

def test_discover_lists_both_sensors_strongest_first_and_not_the_hub():
    scanner = air((0.0, broadcast(HUB_ADDRESS, HUB, rssi=-40)), (0.0, broadcast(BED_ADDRESS, BED, rssi=-72)),
                  (0.01, broadcast(CRIB_ADDRESS, CRIB, rssi=-55)), (0.02, broadcast("11:22:33:44:55:66", None)))
    assert asyncio.run(discover(seconds=0.1, scanner=scanner)) == [
        {"address": CRIB_ADDRESS, "rssi": -55, "temperature": 23.5, "humidity": 40, "battery": None},
        {"address": BED_ADDRESS, "rssi": -72, "temperature": 23.8, "humidity": 40, "battery": None}]


def test_the_hub_and_other_senders_are_not_meters():
    assert decode_manufacturer(HUB, HUB_ADDRESS) is None                    # longer layout
    assert decode_manufacturer(BED, CRIB_ADDRESS) is None                   # the data names another sender
    assert decode_manufacturer(BED[:10], BED_ADDRESS) is None
    assert decode_broadcast(HUB_ADDRESS, {SWITCHBOT_COMPANY: HUB}, {}) is None
    assert decode_broadcast(BED_ADDRESS, {0x004C: BED}, {}) is None         # another company's data
    # A hub in the config by mistake still gives no reading
    assert asyncio.run(BluetoothSensors((config.Sensor(1, HUB_ADDRESS),), air((0.0, broadcast(HUB_ADDRESS, HUB)))).read(0.05)) == []


# ---------- R3: no battery figure is not a fault ----------

def test_a_sensor_without_a_battery_figure_is_healthy_and_reports_null():
    cfg = config.Config(sensors=PAIR, humidifier_host=None)
    service = Service(cfg, Store(":memory:"), None, None, clock=lambda: NIGHT)
    for r in (Reading(1, NIGHT - 30, 42.0, 23.8, None, 42), Reading(2, NIGHT - 30, 43.0, 23.5, None, 43)):
        service.store.add(r)
    assert service.store.latest(1).battery is None                          # stored and read back as nothing
    snap = service.snapshot()
    assert [(s["battery"], s["fresh"], s["humidity"]) for s in snap["sensors"]] == [(None, True, 42), (None, True, 43)]
    assert service.fresh_humidities(NIGHT) == {1: 42.0, 2: 43.0}            # both still count for control
    assert snap["difference"] is not None and snap["humidifier"]["state"] != "sensors_silent"


# ---------- R4: a sensor that broadcasts every 15 to 20 seconds is not missed ----------

def test_listening_lasts_until_the_slow_sensor_is_heard_and_then_stops():
    # Seconds are scaled down by 100: the slow sensor is heard after "20 seconds", the limit is far later
    scanner = air((0.0, broadcast(CRIB_ADDRESS, CRIB)), (0.03, broadcast(CRIB_ADDRESS, CRIB)),
                  (0.2, broadcast(BED_ADDRESS, BED)))
    started = time.monotonic()
    readings = asyncio.run(BluetoothSensors(PAIR, scanner).read(seconds=3.0))
    took = time.monotonic() - started
    assert sorted(r.sensor for r in readings) == [1, 2]                     # the slow one is not missed
    assert 0.18 <= took < 1.0                                               # and the radio is released at once
    assert scanner.open == 0


def test_the_listening_limit_covers_three_broadcasts_of_the_slowest_sensor():
    assert config.SCAN_SECONDS >= 3 * 20                                    # one every 15 to 20 seconds
    assert config.SCAN_SECONDS < config.SAMPLE_SECONDS / 2                  # and the radio rests most of the time
    assert config.FRESH_SECONDS >= 2 * config.SAMPLE_SECONDS + config.SCAN_SECONDS   # one missed round is no alarm


def test_listening_ends_at_the_limit_when_a_sensor_stays_silent():
    scanner = air((0.0, broadcast(CRIB_ADDRESS, CRIB)))
    started = time.monotonic()
    readings = asyncio.run(BluetoothSensors(PAIR, scanner).read(seconds=0.15))
    assert [r.sensor for r in readings] == [2] and 0.12 <= time.monotonic() - started < 1.5
    assert scanner.open == 0


def test_the_service_gives_the_listening_its_whole_limit(monkeypatch):
    # The service's own time limit must not cut the listening short of SCAN_SECONDS
    monkeypatch.setattr(config, "SCAN_SECONDS", 0.2)
    limits = []
    real = asyncio.timeout
    monkeypatch.setattr(asyncio, "timeout", lambda seconds: (limits.append(seconds), real(seconds))[1])
    sensors = BluetoothSensors(PAIR, air((0.15, broadcast(BED_ADDRESS, BED)), (0.0, broadcast(CRIB_ADDRESS, CRIB))),
                               clock=lambda: NIGHT)
    service = Service(config.Config(sensors=PAIR), Store(":memory:"), sensors, None, clock=lambda: NIGHT)
    asyncio.run(service.read_sensors())
    assert service.store.latest(1).temperature == 23.8 and service.store.latest(2).humidity == 41.5
    assert limits and limits[0] > config.SCAN_SECONDS


def test_nothing_is_kept_of_other_devices():
    sensors = BluetoothSensors(PAIR, air(*[(0.0, broadcast(HUB_ADDRESS, HUB)) for _ in range(300)]))
    assert asyncio.run(sensors.read(seconds=0.05)) == []


# ---------- R5: the old layout (service data) still works ----------

def test_service_data_is_still_read_and_brings_the_battery():
    scanner = air((0.0, broadcast(BED_ADDRESS, None, REAL)), (0.01, broadcast(CRIB_ADDRESS, CRIB)))
    readings = sorted(asyncio.run(BluetoothSensors(PAIR, scanner, clock=lambda: 5.0).read(seconds=1)), key=lambda r: r.sensor)
    assert readings[0] == Reading(1, 5.0, 53.0, 24.6, 100, 53)
    assert readings[1].battery is None


def test_a_broadcast_with_both_layouts_keeps_the_battery():
    assert decode_broadcast(BED_ADDRESS, {SWITCHBOT_COMPANY: BED}, {SERVICE_UUIDS[0]: REAL}) == {
        "temperature": 24.6, "humidity": 53, "battery": 100}
    # Service data first, then manufacturer data alone: the newer values, and the battery heard before
    scanner = air((0.0, broadcast(BED_ADDRESS, None, REAL)), (0.02, broadcast(BED_ADDRESS, BED)))
    one = BluetoothSensors(PAIR[:1] + (config.Sensor(2, "AA:AA:AA:AA:AA:AA"),), scanner, clock=lambda: 5.0)
    assert asyncio.run(one.read(seconds=0.1)) == [Reading(1, 5.0, 40.0, 23.8, 100, 40)]
    found = asyncio.run(discover(seconds=0.1, scanner=air((0.0, broadcast(BED_ADDRESS, None, REAL)), (0.02, broadcast(BED_ADDRESS, BED)))))
    assert found == [{"address": BED_ADDRESS, "rssi": -70, "temperature": 23.8, "humidity": 40, "battery": 100}]

REAL = b"T\x00\xe4\x06\x985"       # 24.6 Â°C, 53 %, battery 100 %


def test_decodes_a_real_broadcast():
    assert decode(REAL) == {"temperature": 24.6, "humidity": 53, "battery": 100}


def test_meter_plus_model_letter_is_accepted():
    assert decode(b"i" + REAL[1:])["humidity"] == 53


def test_below_zero_and_fahrenheit_flag():
    assert decode(bytes([0x54, 0, 80, 0x05, 0x03, 0x80 | 41])) == {"temperature": -3.5, "humidity": 41, "battery": 80}


def test_ignores_other_devices_short_payloads_and_the_all_zero_first_broadcast():
    assert decode(b"H\x00\xe4\x06\x985") is None
    assert decode(b"T\x00") is None
    assert decode(b"T\x00\x00\x00\x00\x00") is None


def test_calibration_offset_is_applied_and_raw_value_kept():
    r = to_reading(config.Sensor(2, "AA:BB", humidity_offset=-2.5), REAL, 1000.0)
    assert (r.sensor, r.humidity, r.raw_humidity, r.temperature, r.battery, r.at) == (2, 50.5, 53, 24.6, 100, 1000.0)


def fake_commands(monkeypatch, exit_codes):
    """Replaces the subprocess call. exit_codes: the first word of a command -> its exit code."""
    calls = []

    class Proc:
        def __init__(self, code):
            self.returncode = code

        async def wait(self):
            return self.returncode

    async def fake_exec(*args, **kwargs):
        calls.append(args)
        return Proc(exit_codes.get(args[0], 0))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(asyncio, "sleep", lambda s, real=asyncio.sleep: real(0))
    return calls


def test_reset_radio_restarts_bluetoothd_first(monkeypatch):
    calls = fake_commands(monkeypatch, {})
    assert asyncio.run(sensors.reset_radio()) is True
    assert calls == [("sudo", "-n", "/usr/bin/systemctl", "restart", "bluetooth.service")]


def test_without_the_sudoers_rule_reset_radio_switches_the_radio_off_then_on(monkeypatch):
    calls = fake_commands(monkeypatch, {"sudo": 1})
    assert asyncio.run(sensors.reset_radio()) is True
    assert calls[1:] == [("bluetoothctl", "power", "off"), ("bluetoothctl", "power", "on")]


def test_reset_radio_reports_failure_without_raising(monkeypatch):
    async def missing(*args, **kwargs):
        raise FileNotFoundError("bluetoothctl")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", missing)
    assert asyncio.run(sensors.reset_radio()) is False


def test_reset_radio_has_a_time_limit(monkeypatch):
    class Hung:
        returncode = None
        killed = False

        async def wait(self):
            await asyncio.sleep(3600)

        def kill(self):
            Hung.killed = True

    async def hung(*args, **kwargs):
        return Hung()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", hung)
    started = time.monotonic()
    assert asyncio.run(sensors.reset_radio(seconds=0.1)) is False
    assert time.monotonic() - started < 2 and Hung.killed
