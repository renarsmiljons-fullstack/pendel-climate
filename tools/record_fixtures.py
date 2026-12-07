"""Writes the API's answer for a set of fixed situations, as JSON files.

The board's tests use these files in place of a running service, so the board is tested against
real answers. This repo keeps them in fixtures/, and tests/test_fixtures.py fails when they are
out of date. Run it again whenever the API's answer changes, then copy the files to the board:

    python tools/record_fixtures.py
    python tools/record_fixtures.py ../pendel-board/fixtures/climate
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from climate import config, simulate  # noqa: E402
from climate.service import Service  # noqa: E402
from climate.store import Store  # noqa: E402

NOW = datetime(2026, 11, 16, 20, 40, tzinfo=timezone.utc).timestamp()   # Monday 21:40 in Stockholm: the night hours
NOON = NOW - 8 * 3600                                                    # Monday 13:40: Auto is paused


def make(days: float, humidity: float = 33.0, set_up: bool = True, end: float = NOW, apart: float = 2.0):
    t = [end - days * 86400]
    room = simulate.Room(lambda: t[0], humidity)
    cfg = config.Config(sensors=(config.Sensor(1, "SIM-1"), config.Sensor(2, "SIM-2")), humidifier_host="simulated")
    if not set_up:
        return Service(config.Config(), Store(":memory:"), None, None, clock=lambda: t[0]), room, t
    sensors = simulate.SimulatedSensors(room, ((1, 0.0), (2, -apart)))
    return Service(cfg, Store(":memory:"), sensors, simulate.SimulatedHumidifier(room), clock=lambda: t[0]), room, t


def run_until(service, t, end, before_step=None):
    async def rounds():             # one event loop for all the rounds: a month has 8640 of them
        while t[0] < end:
            if before_step:
                before_step(t[0])
            await service.step()
            t[0] += config.SAMPLE_SECONDS
    asyncio.run(rounds())
    t[0] = end


def situations() -> dict[str, dict]:
    out = {}
    # A month of automatic control, after a first dry night with control off
    service, room, t = make(30)
    service.set_mode("off")
    run_until(service, t, NOW - 300, lambda at: service.set_mode("auto") if at > NOW - 30 * 86400 + 10 * 3600 and service.mode == "off" else None)
    for r in ("24h", "7d", "30d"):
        out[f"auto_{r}"] = service.snapshot(r)
    # The first day: dry overnight, switched to automatic 14 hours ago
    service, room, t = make(1)
    service.set_mode("off")
    run_until(service, t, NOW - 300, lambda at: service.set_mode("auto") if at > NOW - 14 * 3600 and service.mode == "off" else None)
    out["first_day"] = service.snapshot("24h")
    service.set_mode("manual"); t[0] = NOW - 600; run_until(service, t, NOW - 300); out["manual"] = service.snapshot("24h")
    service.set_mode("off"); t[0] = NOW - 600; run_until(service, t, NOW - 300); out["off"] = service.snapshot("24h")
    # Just started in a dry room
    service, room, t = make(1 / 96)
    run_until(service, t, NOW - 60)
    out["raising"] = service.snapshot("24h")
    room.water_empty = True; t[0] = NOW - 400; run_until(service, t, NOW - 60); out["water_empty"] = service.snapshot("24h")
    # Devices going quiet after a normal day
    service, room, t = make(1)
    run_until(service, t, NOW - 3600)
    room.reachable = False
    run_until(service, t, NOW - 120)
    out["humidifier_silent"] = service.snapshot("24h")
    service, room, t = make(1)
    run_until(service, t, NOW - 3 * 3600)
    room.sensors_on = False
    run_until(service, t, NOW - 120)
    out["sensors_silent"] = service.snapshot("24h")
    service, room, t = make(1)
    run_until(service, t, NOW - 3 * 3600)
    service.sensors.offsets = ((1, 0.0),)                       # sensor 2's battery has died
    run_until(service, t, NOW - 120)
    out["sensor_2_silent"] = service.snapshot("24h")
    service, room, t = make(0.01, set_up=False)
    run_until(service, t, NOW)
    out["not_set_up"] = service.snapshot("24h")
    # By day Auto is paused, and offers a 3-hour run
    service, room, t = make(1, end=NOON)
    run_until(service, t, NOON - 300)
    out["resting"] = service.snapshot("24h")
    # A 3-hour run started 25 minutes ago in dry air: misting
    service, room, t = make(1, end=NOON)
    run_until(service, t, NOON - 1500)
    service.start_run()
    run_until(service, t, NOON - 60)
    out["run_misting"] = service.snapshot("24h")
    # A 3-hour run started 90 minutes ago: the air has reached the target, so it idles
    service, room, t = make(1, end=NOON)
    run_until(service, t, NOON - 5400)
    service.start_run()
    run_until(service, t, NOON - 60)
    out["run_idle"] = service.snapshot("24h")
    # Someone switched the humidifier off by hand an hour ago, in the night hours
    service, room, t = make(1)
    run_until(service, t, NOW - 3600)
    room.power = False
    run_until(service, t, NOW - 120)
    out["powered_off"] = service.snapshot("24h")
    # Laundry is drying in the bedroom: a sensor is over the ceiling
    service, room, t = make(1)
    run_until(service, t, NOW - 1200)
    room.humidity = 53.0
    run_until(service, t, NOW - 120)
    out["too_humid"] = service.snapshot("24h")
    # Sensor 2 sits by the window and reads 6 points drier
    service, room, t = make(1, apart=6.0)
    run_until(service, t, NOW - 120)
    out["sensors_apart"] = service.snapshot("24h")
    return out


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "fixtures"
    folder.mkdir(parents=True, exist_ok=True)
    for name, answer in situations().items():
        (folder / f"{name}.json").write_text(json.dumps(answer, separators=(",", ":")) + "\n", encoding="utf-8")
        h = answer["humidifier"]
        print(f"{name}: {h['state']}, misting {h['power']}, sensors {[s['humidity'] for s in answer['sensors']]}")
