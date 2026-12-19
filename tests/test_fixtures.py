"""The recorded answers in fixtures/ that the board's tests use (A27).

They must be what tools/record_fixtures.py writes today, and each must show the situation it is named for.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import record_fixtures  # noqa: E402


@pytest.fixture(scope="module")
def recorded():
    return record_fixtures.situations()


def test_the_files_are_what_the_recorder_writes_today(recorded):
    on_disk = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (ROOT / "fixtures").glob("*.json")}
    assert sorted(on_disk) == sorted(recorded)
    for name, answer in recorded.items():
        assert on_disk[name] == json.loads(json.dumps(answer)), f"{name}: run python tools/record_fixtures.py"


def test_each_recording_shows_its_situation(recorded):
    def h(name):
        return recorded[name]["humidifier"]

    def readings(name):
        return [s["humidity"] for s in recorded[name]["sensors"]]

    assert sorted(recorded) == sorted([
        "auto_24h", "auto_7d", "auto_30d", "first_day", "manual", "off", "raising", "water_empty",
        "humidifier_silent", "sensors_silent", "sensor_2_silent", "not_set_up",
        "resting", "run_misting", "run_idle", "powered_off", "too_humid", "sensors_apart"])
    # paused by day
    assert (h("resting")["state"], h("resting")["power"], h("resting")["can_boost"], h("resting")["boost"]) == ("resting", False, True, None)
    assert h("resting")["next_start"] == record_fixtures.NOON + 4 * 3600 + 20 * 60      # 18:00 that day
    # a 3-hour run that is misting, and one that is idle
    assert (h("run_misting")["power"], h("run_misting")["state"], h("run_misting")["can_boost"]) == (True, "raising", False)
    assert h("run_misting")["boost"] == {"until": record_fixtures.NOON - 1500 + 3 * 3600}
    assert (h("run_idle")["power"], h("run_idle")["state"]) == (False, "in_target")
    assert h("run_idle")["boost"] == {"until": record_fixtures.NOON - 5400 + 3 * 3600}
    assert any(s["power"] for s in h("run_idle")["switches"])                           # it did mist earlier in the run
    # switched off by hand, too humid, sensors apart
    assert (h("powered_off")["state"], h("powered_off")["power"], h("powered_off")["mode"]) == ("powered_off", False, "auto")
    assert h("too_humid")["state"] == "too_humid" and max(readings("too_humid")) >= 50 and h("too_humid")["power"] is False
    one, two = readings("sensors_apart")
    assert one - two >= 5 and h("sensors_apart")["state"] in ("raising", "in_target", "above_target")
    # the ones that were there before
    assert (h("raising")["state"], h("raising")["power"]) == ("raising", True)
    assert (h("manual")["state"], h("off")["state"], h("not_set_up")["state"]) == ("manual", "off", "not_set_up")
    assert (h("water_empty")["state"], h("humidifier_silent")["state"], h("humidifier_silent")["power"]) == ("water_empty", "unreachable", None)
    assert h("sensors_silent")["state"] == "no_sensors" and h("sensors_silent")["power"] is False
    assert [s["fresh"] for s in recorded["sensor_2_silent"]["sensors"]] == [True, False]
    assert h("sensor_2_silent")["state"] in ("raising", "in_target", "above_target")
    assert [recorded[f"auto_{r}"]["range"] for r in ("24h", "7d", "30d")] == ["24h", "7d", "30d"]
    for answer in recorded.values():
        assert answer["target"] == {"low": 40, "high": 45, "limit": 50}                 # A25
        assert {"power", "since", "state", "next_start", "on_periods", "can_boost", "boost", "switches"} <= set(answer["humidifier"])
