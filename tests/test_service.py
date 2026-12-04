"""The service loop on a simulated bedroom, and the API on top of it."""
import asyncio
import json
import urllib.error
import urllib.request

import pytest

from climate import api, config, simulate
from climate.sensors import Reading
from climate.service import Service
from climate.store import Store


def make(humidity=33.0):
    t = [1_800_000_000.0]
    room = simulate.Room(lambda: t[0], humidity)
    cfg = config.Config(sensors=(config.Sensor(1, "SIM-1"), config.Sensor(2, "SIM-2")), humidifier_host="simulated")
    service = Service(cfg, Store(":memory:"), simulate.SimulatedSensors(room), simulate.SimulatedHumidifier(room), clock=lambda: t[0])
    return service, room, t


def run(service, t, rounds):
    for _ in range(rounds):
        asyncio.run(service.step())
        t[0] += config.SAMPLE_SECONDS


def test_dry_room_is_brought_into_the_target_and_kept_there():
    service, room, t = make()
    run(service, t, 12 * 24)                                   # 24 hours
    seen = [p for p in service.store.history(1, t[0], "24h")["points"] if p is not None]
    assert room.target == config.DEVICE_CEILING                # the humidifier's own ceiling was set
    assert max(seen) < config.UPPER_LIMIT
    assert all(config.TARGET_LOW - 2 <= p <= config.TARGET_HIGH + 2 for p in seen[-48:])   # the last 12 hours
    switches = service.store.switches(0)
    assert switches[0]["power"] is True and len(switches) < 60   # no rapid switching


def test_a_silent_humidifier_is_reported_and_nothing_is_recorded_as_switched():
    service, room, t = make()
    room.reachable = False
    run(service, t, 3)
    snap = service.snapshot()
    assert snap["humidifier"]["state"] == "unreachable" and snap["humidifier"]["power"] is None
    assert service.store.switches(0) == []
    room.reachable = True
    run(service, t, 1)
    assert room.power is True and service.snapshot()["humidifier"]["state"] == "raising"


def test_silent_sensors_leave_the_humidifier_to_its_own_ceiling():
    service, room, t = make()
    run(service, t, 2)
    assert room.power is True
    room.sensors_on = False
    run(service, t, 6)                                         # 30 minutes: readings are now stale
    snap = service.snapshot()
    assert snap["humidifier"]["state"] == "no_sensors" and room.power is True and room.target == config.DEVICE_CEILING
    assert [s["fresh"] for s in snap["sensors"]] == [False, False]


def test_a_switch_made_by_hand_is_recorded_and_manual_mode_leaves_it_alone():
    service, room, t = make()
    service.set_mode("manual")
    run(service, t, 1)
    room.power = True
    run(service, t, 1)
    assert service.store.last_switch()["reason"] == "changed at the humidifier" and room.power is True


def test_off_mode_switches_off_and_stays_off_in_a_dry_room():
    service, room, t = make()
    run(service, t, 2)
    service.set_mode("off")
    run(service, t, 4)
    assert room.power is False and service.snapshot()["humidifier"]["state"] == "off"


def test_service_without_any_setup_still_answers():
    service = Service(config.Config(), Store(":memory:"), None, None, clock=lambda: 1_800_000_000.0)
    asyncio.run(service.step())
    snap = service.snapshot()
    assert snap["sensors"] == [] and snap["humidifier"]["state"] == "not_set_up"


def test_history_averages_readings_per_chart_point_and_leaves_gaps_empty():
    store, now = Store(":memory:"), 1_800_000_000.0
    for minutes_ago, h in ((70, 30), (65, 32), (5, 40)):
        store.add(Reading(1, now - minutes_ago * 60, h, 20.0, 90, h))
    hist = store.history(1, now, "24h")
    assert len(hist["points"]) == 96 and hist["stats"] == {"low": 30, "avg": 34, "high": 40}
    filled = [p for p in hist["points"] if p is not None]
    assert filled == [31.0, 40.0] and hist["points"][-3] is None


@pytest.fixture
def served():
    service, room, t = make()
    run(service, t, 3)
    server = api.serve(service, port=0)
    yield f"http://127.0.0.1:{server.server_address[1]}", service
    server.shutdown()


def get(url):
    with urllib.request.urlopen(url) as r:
        return r.status, dict(r.headers), json.loads(r.read())


def test_api_answers_the_board_and_only_the_board(served):
    base, _ = served
    status, headers, body = get(f"{base}/climate?range=7d")
    assert status == 200 and headers["Access-Control-Allow-Origin"] == config.BOARD_ORIGIN
    assert body["range"] == "7d" and body["target"] == {"low": 40, "high": 45, "limit": 50}
    assert [s["name"] for s in body["sensors"]] == ["Sensor 1", "Sensor 2"]
    assert body["humidifier"]["mode"] == "auto" and body["humidifier"]["label"]


def test_api_changes_the_mode_but_has_no_way_to_change_the_target(served):
    base, service = served
    req = urllib.request.Request(f"{base}/mode", data=b'{"mode": "manual"}', method="POST")
    with urllib.request.urlopen(req) as r:
        assert json.loads(r.read()) == {"mode": "manual"}
    assert service.mode == "manual"
    for path, data in (("/mode", b'{"mode": "turbo"}'), ("/target", b'{"low": 60}'), ("/climate", b"{}")):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + path, data=data, method="POST"))
        assert e.value.code in (400, 404)
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"{base}/climate?range=1y")
    assert e.value.code == 400
