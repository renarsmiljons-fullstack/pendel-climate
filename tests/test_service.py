"""The service on a simulated bedroom, and the API on top of it.

`room.sent` is every humidity target the service has sent to the simulated humidifier. The
simulated humidifier cannot be switched on or off by the service: it has no such command.
The comments name the requirement each test keeps.
"""
import asyncio
import json
import urllib.error
import urllib.request

import pytest

from climate import api, config, simulate
from climate.control import MODES
from climate.sensors import Reading
from climate.service import Service
from climate.store import Store
from conftest import DAY, NIGHT, SENSORS, make, run

MIST, IDLE = config.MIST_TARGET, config.IDLE_TARGET
NIGHT_STARTS = NIGHT - 3 * 3600      # 18:00 in Stockholm on the same Monday
MINUTE = 60


def hum(service):
    return service.snapshot()["humidifier"]


# ---------- Auto in the night hours ----------

# A6
def test_dry_night_is_brought_into_the_target_and_kept_there():
    service, room, t = make(NIGHT)
    run(service, t, 12 * 11)                                   # 21:00 to 08:00
    one, two = (service.store.history(i, t[0], "24h")["points"] for i in (1, 2))
    assert max(p for p in one if p is not None) < config.UPPER_LIMIT
    last_hours = [p for p in two if p is not None][-24:]       # sensor 2 is the driest: it decides
    assert all(config.TARGET_LOW - 2 <= p <= config.TARGET_HIGH + 2 for p in last_hours)
    assert room.sent[0] == MIST and set(room.sent) == {MIST, IDLE} and len(room.sent) < 30   # no rapid changes
    assert room.power is True                                  # A1: never switched in the middle of the night


# A10
def test_changes_are_at_least_10_minutes_apart():
    service, room, t = make(NIGHT)
    run(service, t, 1, MINUTE)
    assert room.sent == [MIST]
    room.humidity = 47.5                                       # the driest sensor is now at 45: time to stop
    run(service, t, 9, MINUTE)                                 # 1 to 9 minutes after the change
    assert room.sent == [MIST] and hum(service)["state"] in ("in_target", "above_target")
    run(service, t, 1, MINUTE)                                 # 10 minutes after
    assert room.sent == [MIST, IDLE]


# A7, A10, A19
def test_a_sensor_at_50_stops_the_mist_at_once_and_it_stays_stopped():
    service, room, t = make(NIGHT)
    run(service, t, 1, MINUTE)
    room.humidity = 53.0
    run(service, t, 1, MINUTE)                                 # one minute after the start: no 10-minute wait
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "too_humid"
    for _ in range(15):                                        # a sensor stays at 50 or more: stopped
        room.humidity = 51.0
        run(service, t, 1, MINUTE)
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "too_humid"
    room.humidity = 36.0                                       # every sensor below 50, and dry: control again
    run(service, t, 1, MINUTE)
    assert room.sent == [MIST, IDLE, MIST] and hum(service)["state"] == "raising"


# A8
def test_one_silent_sensor_leaves_the_other_in_charge():
    service, room, t = make(NIGHT)
    service.sensors.offsets = ((1, 0.0),)                      # sensor 2 never reports
    run(service, t, 1)
    assert room.sent == [MIST] and hum(service)["state"] == "raising"


# A8
def test_silent_sensors_stop_the_mist():
    service, room, t = make(NIGHT)
    run(service, t, 1)
    assert room.sent == [MIST]
    room.sensors_on = False
    run(service, t, 3)                                         # 15 minutes later the readings are still fresh
    assert room.sent == [MIST]
    run(service, t, 1)                                         # now they are stale
    snap = service.snapshot()
    assert room.sent == [MIST, IDLE] and snap["humidifier"]["state"] == "no_sensors"
    assert [s["fresh"] for s in snap["sensors"]] == [False, False]


class StuckRadio:
    """Sensors behind a Bluetooth radio stuck in a scan: every round fails, until the radio is switched off and on."""

    def __init__(self, sensors, fails_with=None, resets_needed=1):
        self.sensors, self.fails_with, self.resets_needed, self.resets = sensors, fails_with, resets_needed, 0

    async def read(self):
        if self.resets < self.resets_needed:
            if self.fails_with:
                raise self.fails_with
            return []
        return await self.sensors.read()

    async def reset(self):
        self.resets += 1
        return True


@pytest.mark.parametrize("fails_with", [RuntimeError("[org.bluez.Error.InProgress] Operation already in progress"), None])
def test_a_deaf_radio_is_switched_off_and_on_after_3_rounds_and_the_sensors_come_back(fails_with, capsys):
    service, room, t = make(NIGHT)
    radio = StuckRadio(service.sensors, fails_with)
    service.sensors, service.reset_radio = radio, radio.reset
    run(service, t, 2)
    assert radio.resets == 0 and room.sent == []                # silent sensors: no mist
    run(service, t, 1)                                         # the third round in a row without any sensor
    assert radio.resets == 1
    run(service, t, 1)
    assert service.deaf_rounds == 0 and [s["fresh"] for s in service.snapshot()["sensors"]] == [True, True]
    assert room.sent == [MIST]
    log = capsys.readouterr().out
    assert "No sensor heard, 1 round(s) in a row" in log and "Bluetooth radio switched off and on" in log
    assert "Sensors heard again after 3 round(s)" in log
    assert ("InProgress" in log) == (fails_with is not None)  # the reason is in the journal, not swallowed


def test_a_radio_that_stays_deaf_is_reset_again_every_3_rounds_and_the_mist_stays_stopped():
    service, room, t = make(NIGHT)
    run(service, t, 1)
    assert room.sent == [MIST]
    radio = StuckRadio(service.sensors, RuntimeError("stuck"), resets_needed=99)
    service.sensors, service.reset_radio = radio, radio.reset
    run(service, t, 9)
    assert radio.resets == 3 and room.sent == [MIST, IDLE] and hum(service)["state"] == "no_sensors"


def test_a_failing_radio_reset_is_logged_and_never_raises(capsys):
    service, room, t = make(NIGHT)
    radio = StuckRadio(service.sensors, RuntimeError("stuck"), resets_needed=99)

    async def broken_reset():
        raise OSError("no bluetoothctl")
    service.sensors, service.reset_radio = radio, broken_reset
    run(service, t, 3)
    assert "Switching the Bluetooth radio off and on failed" in capsys.readouterr().out


def test_one_silent_sensor_does_not_reset_the_radio():
    service, room, t = make(NIGHT)
    service.sensors.offsets = ((1, 0.0),)
    resets = []

    async def reset():
        resets.append(1)
        return True
    service.reset_radio = reset
    run(service, t, 6)
    assert resets == [] and service.deaf_rounds == 0


# A11, A19, A1
def test_a_humidifier_switched_off_by_hand_is_left_off_and_reported():
    service, room, t = make(NIGHT)
    room.power = False
    run(service, t, 6)
    assert room.sent == [] and room.power is False
    assert (hum(service)["state"], hum(service)["power"]) == ("powered_off", False)
    room.power = True                                          # someone switches it on again: control carries on
    run(service, t, 1)
    assert room.sent == [MIST]


# ---------- Auto outside the night hours ----------

# A9, A5, A19, A21
def test_by_day_auto_is_paused_and_the_humidifier_idles_even_in_dry_air():
    service, room, t = make(DAY)
    room.target = MIST                                         # left misting, for example by the app
    run(service, t, 12)
    h = hum(service)
    assert room.sent == [IDLE] and not room.misting
    assert (h["state"], h["power"], h["next_start"]) == ("resting", False, NIGHT_STARTS)


# A9, A5
def test_at_9_in_the_morning_the_mist_stops_without_waiting_10_minutes():
    service, room, t = make(NIGHT + 11 * 3600 + 55 * MINUTE)   # 08:55
    run(service, t, 2)                                         # 08:55 and 09:00
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "resting"


# A5
def test_at_18_auto_takes_control_by_itself():
    service, room, t = make(NIGHT_STARTS - 10 * MINUTE)
    run(service, t, 1)                                         # 17:50
    assert room.sent == [] and hum(service)["state"] == "resting"
    run(service, t, 2)                                         # 17:55 and 18:00
    assert room.sent == [MIST] and hum(service)["next_start"] is None


# ---------- Hands off ----------

# A2
@pytest.mark.parametrize("at", [NIGHT, DAY])
@pytest.mark.parametrize("target", [30, 50, 70])
@pytest.mark.parametrize("humidity", [25.0, 60.0])
def test_manual_mode_sends_nothing_at_all(at, target, humidity):
    service, room, t = make(at, humidity)
    service.set_mode("manual")
    room.target = target
    run(service, t, 12)
    asyncio.run(service.leave_idle())
    assert room.sent == [] and room.target == target and hum(service)["state"] == "manual"


# A2, A20
def test_what_the_app_does_in_manual_mode_is_shown_and_recorded():
    service, room, t = make(NIGHT)
    service.set_mode("manual")
    run(service, t, 1)
    room.target = 60                                           # the app starts the mist
    run(service, t, 1)
    last = service.store.last_switch()
    assert (last["power"], last["reason"]) == (True, "changed at the humidifier") and hum(service)["power"] is True


# A3
@pytest.mark.parametrize("at", [NIGHT, DAY])
@pytest.mark.parametrize("mode", MODES)
def test_without_configured_sensors_the_service_only_reads(at, mode):
    service, room, t = make(at, sensors=False)
    service.set_mode(mode)
    room.target = MIST
    run(service, t, 6)
    assert service.start_run() is False
    run(service, t, 6)
    asyncio.run(service.leave_idle())
    h = hum(service)
    assert room.sent == [] and room.target == MIST
    assert h["state"] == {"auto": "no_sensors", "manual": "manual", "off": "off"}[mode]
    assert h["power"] is True and h["can_boost"] is False      # it was read: the board shows that it mists


# A4
def test_off_mode_idles_the_humidifier_once_and_then_sends_nothing(tmp_path):
    service, room, t = make(NIGHT, db=tmp_path / "climate.db")
    run(service, t, 1, MINUTE)
    assert room.sent == [MIST]
    service.set_mode("off")
    run(service, t, 1, MINUTE)                                 # one minute after the start: no 10-minute wait
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "off"
    room.target = 60                                           # later, someone runs it from the app
    run(service, t, 12)
    assert room.sent == [MIST, IDLE] and room.target == 60
    again = Service(service.cfg, Store(tmp_path / "climate.db"), service.sensors, service.humidifier, clock=service.clock)
    run(again, t, 6)                                           # a restart does not idle it a second time
    assert room.sent == [MIST, IDLE] and room.target == 60
    again.set_mode("auto")
    again.set_mode("off")                                      # choosing Off again does
    run(again, t, 1)
    assert room.sent == [MIST, IDLE, IDLE]


# ---------- The 3-hour run ----------

# A12, A22, A23
def test_a_3_hour_run_controls_for_3_hours_and_then_auto_is_paused_again():
    service, room, t = make(DAY)
    run(service, t, 1)
    assert (hum(service)["state"], hum(service)["can_boost"], hum(service)["boost"]) == ("resting", True, None)
    started = t[0]
    assert service.start_run() is True
    h = hum(service)
    assert h["boost"] == {"until": started + 3 * 3600} and h["can_boost"] is False and h["state"] == "raising"
    run(service, t, 24)                                        # two hours
    assert room.sent[:2] == [MIST, IDLE] and hum(service)["boost"] is not None  # A6: started dry, stopped at 45
    t[0] = started + 3 * 3600 - MINUTE
    room.humidity, sent = 33.0, len(room.sent)
    run(service, t, 1, MINUTE)                                 # dry, one minute before the end: misting
    assert room.target == MIST and hum(service)["boost"] is None                # the clock is now at the end
    run(service, t, 1, MINUTE)                                 # 3 hours after the start: paused, at once
    h = hum(service)
    assert room.sent[sent:] in ([MIST, IDLE], [IDLE]) and room.target == IDLE
    assert (h["state"], h["boost"], h["can_boost"]) == ("resting", None, True)


# A12, A10
def test_a_run_keeps_the_10_minutes_between_changes():
    service, room, t = make(DAY)
    room.target = MIST
    run(service, t, 1, MINUTE)
    assert room.sent == [IDLE]                                 # paused: idled
    service.start_run()
    run(service, t, 9, MINUTE)
    assert room.sent == [IDLE]                                 # dry air, but the last change is too recent
    run(service, t, 1, MINUTE)
    assert room.sent == [IDLE, MIST]


# A12, A7
def test_a_run_stops_at_once_when_a_sensor_reaches_50():
    service, room, t = make(DAY)
    service.start_run()
    run(service, t, 1, MINUTE)
    room.humidity = 53.0
    run(service, t, 1, MINUTE)
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "too_humid"


# A12, A8
def test_a_run_stops_the_mist_when_the_sensors_go_silent():
    service, room, t = make(DAY)
    service.start_run()
    run(service, t, 1)
    room.sensors_on = False
    run(service, t, 4)
    assert room.sent == [MIST, IDLE] and hum(service)["state"] == "no_sensors"


# A13
def test_a_run_can_be_stopped_and_auto_is_paused_again_at_once():
    service, room, t = make(DAY)
    service.start_run()
    run(service, t, 1, MINUTE)
    assert room.sent == [MIST]
    service.stop_run()
    run(service, t, 1, MINUTE)
    h = hum(service)
    assert room.sent == [MIST, IDLE] and (h["state"], h["boost"], h["can_boost"]) == ("resting", None, True)


# A14
def test_a_run_that_reaches_18_hands_over_to_the_night_hours_with_no_gap():
    service, room, t = make(NIGHT_STARTS - 30 * MINUTE, humidity=31.0)
    service.start_run()                                        # 17:30: the run would last until 20:30
    seen = []
    for _ in range(13):                                        # 17:30 to 18:30
        run(service, t, 1)
        seen.append((t[0] - config.SAMPLE_SECONDS, hum(service)["state"], hum(service)["boost"], room.target))
    assert room.sent == [MIST] and all(target == MIST for _, _, _, target in seen)   # never idled on the way
    assert all(state in ("raising", "in_target") for _, state, _, _ in seen)    # never "resting"
    assert all((boost is not None) == (at + config.SAMPLE_SECONDS < NIGHT_STARTS) for at, _, boost, _ in seen)


# A15
@pytest.mark.parametrize("mode", ["manual", "off"])
def test_changing_to_manual_or_off_ends_the_run(mode):
    service, room, t = make(DAY)
    asyncio.run(service.read_sensors())
    assert service.start_run() and hum(service)["boost"]
    service.set_mode(mode)
    assert hum(service)["boost"] is None
    service.set_mode("auto")
    assert hum(service)["boost"] is None and hum(service)["state"] == "resting"


# A16
def test_a_run_survives_a_restart_of_the_service(tmp_path):
    service, room, t = make(DAY, db=tmp_path / "climate.db")
    service.start_run()
    until = hum(service)["boost"]["until"]
    restarted, room, t = make(DAY + 10 * MINUTE, db=tmp_path / "climate.db")
    assert hum(restarted)["boost"] == {"until": until}
    run(restarted, t, 1)
    assert room.sent == [MIST]


# A22
def test_a_run_is_offered_only_while_auto_is_paused_with_sensors_configured():
    assert hum(make(DAY)[0])["can_boost"] is True
    assert hum(make(NIGHT)[0])["can_boost"] is False and make(NIGHT)[0].start_run() is False
    for mode in ("manual", "off"):
        service = make(DAY)[0]
        service.set_mode(mode)
        assert hum(service)["can_boost"] is False and service.start_run() is False and hum(service)["boost"] is None
    assert hum(make(DAY, sensors=False)[0])["can_boost"] is False
    no_humidifier = Service(config.Config(sensors=SENSORS), Store(":memory:"), None, None, clock=lambda: DAY)
    assert hum(no_humidifier)["can_boost"] is False and no_humidifier.start_run() is False


# ---------- Patience ----------

# A17
def test_lost_answers_are_not_a_fault_until_90_seconds_have_passed():
    service, room, t = make(NIGHT)
    run(service, t, 2, MINUTE)
    assert hum(service)["power"] is True
    room.reachable = False
    silent_from = t[0]
    asyncio.run(service.tend())                                # the first request without an answer
    for later in (0, 30, 60, 89):
        t[0] = silent_from + later
        asyncio.run(service.tend())                            # more lost answers
        h = hum(service)
        assert (h["state"], h["reachable"], h["power"]) == ("raising", True, True), later
    t[0] = silent_from + 90
    h = hum(service)
    assert (h["state"], h["reachable"], h["power"], h["label"]) == ("unreachable", False, None, "Humidifier not answering")
    room.reachable = True
    asyncio.run(service.tend())
    assert (hum(service)["state"], hum(service)["reachable"]) == ("raising", True)


# A17
def test_an_answer_starts_the_90_seconds_again():
    service, room, t = make(NIGHT)
    for reachable in (False, False, True, False, False, True, False, False):   # never three lost in a row
        room.reachable = reachable
        asyncio.run(service.tend())
        assert hum(service)["state"] != "unreachable"
        t[0] += 40


# A17
def test_a_humidifier_that_never_answers_after_a_start_is_reported_after_90_seconds():
    service, room, t = make(NIGHT)
    room.reachable = False
    asyncio.run(service.step())
    t[0] += 89
    assert (hum(service)["state"], hum(service)["power"]) == ("raising", None)
    t[0] += 1
    assert hum(service)["state"] == "unreachable" and service.store.switches(0) == [] and room.sent == []


# ---------- What the board reads ----------

# A20
def test_power_means_misting_now_with_since_and_the_history():
    service, room, t = make(NIGHT)
    assert hum(service)["power"] is None                       # not read yet
    run(service, t, 1, MINUTE)                                 # idle; the service starts the mist
    assert hum(service)["power"] is False and room.power is True
    started = t[0]
    run(service, t, 1, MINUTE)                                 # the mist is seen
    h = hum(service)
    assert (h["power"], h["since"]) == (True, started)
    assert h["switches"][-1] == {"at": started, "power": True, "reason": "driest sensor reads 31 %"}
    room.humidity = 53.0
    run(service, t, 1, MINUTE)
    stopped = t[0]
    run(service, t, 1, MINUTE)
    h = hum(service)
    assert (h["power"], h["since"]) == (False, stopped)
    assert [(s["at"], s["power"]) for s in h["switches"][-2:]] == [(started, True), (stopped, False)]
    assert all(set(s) == {"at", "power", "reason"} for s in h["switches"])
    assert service.snapshot("7d")["humidifier"]["switches"] == []


# A19, A21, A23: the fields are always there
def test_every_answer_has_the_fields_the_board_reads():
    for at in (NIGHT, DAY):
        service, room, t = make(at)
        run(service, t, 1)
        h = hum(service)
        assert set(h) == {"set_up", "reachable", "power", "since", "mode", "state", "label", "next_start",
                          "can_boost", "boost", "switches"}
        assert (h["next_start"] is not None) == (h["state"] == "resting")
        assert h["label"]


def test_water_tank_empty_is_reported():
    service, room, t = make(NIGHT)
    room.water_empty = True
    run(service, t, 1)
    assert (hum(service)["state"], hum(service)["power"]) == ("water_empty", False)


def test_service_without_any_setup_still_answers():
    service = Service(config.Config(), Store(":memory:"), None, None, clock=lambda: NIGHT)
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


# ---------- Leaving the humidifier safe ----------

def test_a_service_that_stops_in_auto_stops_the_mist_first():
    service, room, t = make(NIGHT)
    run(service, t, 1)
    assert room.target == MIST
    asyncio.run(service.leave_idle())
    assert room.sent == [MIST, IDLE] and room.power is True


def test_a_humidifier_that_comes_back_gets_what_it_needs():
    service, room, t = make(NIGHT)
    room.reachable = False
    run(service, t, 3)
    assert room.sent == [] and hum(service)["state"] == "unreachable"
    room.reachable = True
    run(service, t, 1)
    assert room.sent == [MIST] and hum(service)["state"] == "raising"


# ---------- The API ----------

@pytest.fixture
def served():
    service, room, t = make(DAY)
    run(service, t, 3)
    server = api.serve(service, port=0)
    yield f"http://127.0.0.1:{server.server_address[1]}", service, t
    server.shutdown()


def get(url):
    with urllib.request.urlopen(url) as r:
        return r.status, dict(r.headers), json.loads(r.read())


def post(url, data: bytes):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method="POST")) as r:
            return r.status, dict(r.headers), json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.loads(e.read())


# A25
def test_api_answers_the_board_and_only_the_board(served):
    base, _, _ = served
    status, headers, body = get(f"{base}/climate?range=7d")
    assert status == 200 and headers["Access-Control-Allow-Origin"] == config.BOARD_ORIGIN
    assert body["range"] == "7d" and body["target"] == {"low": 40, "high": 45, "limit": 50}
    assert [s["name"] for s in body["sensors"]] == ["Sensor 1", "Sensor 2"]
    assert body["humidifier"]["mode"] == "auto" and body["humidifier"]["label"]


def test_api_changes_the_mode_but_has_no_way_to_change_the_target(served):
    base, service, _ = served
    assert post(f"{base}/mode", b'{"mode": "manual"}')[2] == {"mode": "manual"}
    assert service.mode == "manual"
    for path, data in (("/mode", b'{"mode": "turbo"}'), ("/target", b'{"low": 60}'), ("/climate", b"{}"),
                       ("/mode", b"[1]"), ("/mode", b"not json")):
        assert post(base + path, data)[0] in (400, 404)
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"{base}/climate?range=1y")
    assert e.value.code == 400


# A24, A23
def test_api_starts_and_stops_a_3_hour_run_with_the_access_rules_of_mode(served):
    base, service, t = served
    status, headers, body = post(f"{base}/boost", b'{"on": true}')
    assert status == 200 and body == {"boost": {"until": t[0] + 3 * 3600}}
    mode_headers = post(f"{base}/mode", b'{"mode": "auto"}')[1]
    for name in ("Access-Control-Allow-Origin", "Access-Control-Allow-Methods", "Access-Control-Allow-Headers"):
        assert headers[name] == mode_headers[name]
    assert headers["Access-Control-Allow-Origin"] == config.BOARD_ORIGIN
    assert get(f"{base}/climate")[2]["humidifier"]["boost"] == {"until": t[0] + 3 * 3600}
    assert post(f"{base}/boost", b'{"on": false}')[2] == {"boost": None}
    assert get(f"{base}/climate")[2]["humidifier"]["boost"] is None and service.run_until(t[0]) is None
    for data in (b'{"on": "yes"}', b"{}", b'{"on": 1}', b"not json"):
        assert post(f"{base}/boost", data)[0] == 400


# A24, A12
def test_api_refuses_a_run_that_cannot_start(served):
    base, service, t = served
    t[0] = NIGHT
    assert post(f"{base}/boost", b'{"on": true}')[0] == 409 and service.run_until(t[0]) is None
    t[0] = DAY + 3600
    service.set_mode("manual")
    assert post(f"{base}/boost", b'{"on": true}')[0] == 409
    assert post(f"{base}/boost", b'{"on": false}')[0] == 200      # stopping is always allowed
