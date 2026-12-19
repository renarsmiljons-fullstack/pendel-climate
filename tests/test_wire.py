"""Everything the service sends to the humidifier, and its patience with a slow one.

These tests run the real PhilipsHumidifier code against a fake of the `aioairctrl` package
(see conftest.py). `device.log` holds every request that left the service.
The comments name the requirement each test keeps.
"""
import asyncio
import json
import sys
import time
import urllib.request

import pytest

from climate import __main__ as cli
from climate import api, config
from climate.humidifier import PhilipsHumidifier, patient_status
from climate.sensors import Reading
from climate.service import Service
from climate.store import Store
from conftest import DAY, NIGHT, SENSORS

MIST, IDLE = config.MIST_TARGET, config.IDLE_TARGET
MINUTE = 60


class Sensors:
    """Two sensors that read what the test says."""

    def __init__(self, clock):
        self.clock, self.values, self.reads = clock, {1: 35.0, 2: 36.0}, 0

    async def read(self):
        self.reads += 1
        return [Reading(i, self.clock(), v, 20.0, 90, round(v)) for i, v in self.values.items() if v is not None]


def wire(at=NIGHT, sensors=True):
    """A service that talks to the fake device through the real humidifier code."""
    t = [at]
    cfg = config.Config(sensors=SENSORS if sensors else (), humidifier_host="192.0.2.1")
    readings = Sensors(lambda: t[0])
    return Service(cfg, Store(":memory:"), readings if sensors else None, PhilipsHumidifier("192.0.2.1"), clock=lambda: t[0]), readings, t


def live(service, t, minutes):
    for _ in range(minutes):
        asyncio.run(service.step())
        t[0] += MINUTE


def a_whole_life(device, service, sensors, t):
    """Every situation the service knows, in Auto and Off."""
    live(service, t, 15)                                        # a dry night: mist
    sensors.values = {1: 47.0, 2: 46.0}; live(service, t, 15)   # the target is reached: stop
    sensors.values = {1: 35.0, 2: 52.0}; live(service, t, 15)   # too humid at one sensor
    sensors.values = {1: 35.0, 2: 36.0}; live(service, t, 15)
    sensors.values = {1: None, 2: None}; live(service, t, 30)   # both sensors silent
    sensors.values = {1: 35.0, 2: 36.0}; live(service, t, 15)
    device.reported["D03102"] = 0; live(service, t, 15)         # switched off by hand
    device.reported["D03102"] = 1; live(service, t, 15)
    t[0] = DAY; live(service, t, 15)                            # paused by day
    service.start_run(); live(service, t, 15)                   # a 3-hour run
    service.stop_run(); live(service, t, 15)
    service.start_run(); live(service, t, 200)                  # a run to its end
    device.reported["D03128"] = 60; live(service, t, 5)         # the app changes the target while Auto is paused
    service.set_mode("off"); live(service, t, 15)
    service.set_mode("auto"); t[0] = NIGHT + 86400; live(service, t, 15)
    asyncio.run(service.leave_idle())                           # the service stops


# A1
def test_the_service_sends_a_target_and_switches_power_only_at_the_edges_of_autos_hours(device):
    service, sensors, t = wire()
    a_whole_life(device, service, sensors, t)
    assert len(device.sends) >= 8                               # the life above did make it send
    for _, values, retry_count, resync in device.sends:
        assert list(values) in (["D03128"], ["D03102"])         # one value at a time: target or power
        assert values.get("D03128", MIST) in (MIST, IDLE) and values.get("D03102", 0) in (0, 1)
        assert (retry_count, resync) == (0, False)              # sent once, not six times
    power = [values["D03102"] for _, values, _, _ in device.sends if "D03102" in values]
    # night -> day: off. A run: on, stopped: off. A run to its end: on, off. The next night: on.
    # Switched off by hand in the night: left off, no power sent then.
    assert power == [0, 1, 0, 1, 0, 1]


# A1
def test_a_restart_in_the_night_never_switches_power(device):
    service, sensors, t = wire(NIGHT)
    device.reported["D03102"] = 0
    live(service, t, 120)
    assert not [s for s in device.sends if "D03102" in s[1]]


# A1
def test_power_is_switched_only_close_to_the_edge_and_after_a_read(device, monkeypatch):
    monkeypatch.setattr(config, "ANSWER_SECONDS", 0.05)
    service, sensors, t = wire(NIGHT - 4 * 3600)                # 17:00: Auto is paused
    device.reported["D03102"] = 0
    live(service, t, 1)
    t[0] = NIGHT - 3 * 3600                                     # 18:00: the night hours begin
    device.send_faults.extend(["lost"] * 100)                   # the humidifier never takes the switch
    live(service, t, 45)
    power = [i for i, e in enumerate(device.log) if e[0] == "send" and "D03102" in e[1]]
    assert power and all(device.log[i - 1] == ("read",) for i in power)
    assert len(power) <= config.POWER_EDGE_SECONDS // MINUTE + 1   # it gives up after POWER_EDGE_SECONDS


# A1
@pytest.mark.parametrize("mode", ["manual", "off"])
def test_manual_and_off_never_switch_power(device, mode):
    service, sensors, t = wire(DAY)
    service.set_mode(mode)
    live(service, t, 1)
    t[0] = NIGHT; live(service, t, 5)
    t[0] = DAY + 86400; live(service, t, 5)
    assert not [s for s in device.sends if "D03102" in s[1]]


# A18
def test_the_status_is_read_before_every_change(device):
    service, sensors, t = wire()
    a_whole_life(device, service, sensors, t)
    for i, entry in enumerate(device.log):
        if entry[0] == "send":
            assert i > 0 and device.log[i - 1] == ("read",)


# A2
def test_manual_mode_sends_nothing_at_all(device):
    service, sensors, t = wire()
    service.set_mode("manual")
    for at in (NIGHT, DAY):
        for target in (30, 50, 70):
            for values in ({1: 25.0, 2: 26.0}, {1: 44.0, 2: 46.0}, {1: 60.0, 2: 61.0}, {1: None, 2: None}):
                t[0], device.reported["D03128"], sensors.values = at, target, values
                live(service, t, 20)
                assert service.start_run() is False
                assert device.reported["D03128"] == target
    for power in (0, 1):
        device.reported["D03102"] = power
        live(service, t, 5)
    asyncio.run(service.leave_idle())
    assert device.sends == [] and len(device.log) > 400         # it read, and that is all it did


# A3
@pytest.mark.parametrize("mode", ["auto", "manual", "off"])
def test_without_configured_sensors_the_service_only_reads(device, mode):
    service, _, t = wire(sensors=False)
    service.set_mode(mode)
    for at in (NIGHT, DAY):
        for target in (30, 50, 70):
            t[0], device.reported["D03128"] = at, target
            live(service, t, 10)
            service.start_run()
    asyncio.run(service.leave_idle())
    assert device.sends == [] and len(device.log) == 60


# A18
def test_a_change_that_got_lost_is_sent_again_only_after_reading(device, monkeypatch):
    monkeypatch.setattr(config, "ANSWER_SECONDS", 0.05)
    service, sensors, t = wire()
    device.send_faults.append("lost")                           # the change never arrives
    live(service, t, 1)
    assert device.log == [("read",), ("send", {"D03128": MIST}, 0, False)] and device.reported["D03128"] == 50
    live(service, t, 1)                                         # read: still 50. So send it again.
    assert [e[0] for e in device.log] == ["read", "send", "read", "send"] and device.reported["D03128"] == MIST
    live(service, t, 5)
    assert len(device.sends) == 2


# A18, A10
def test_a_change_whose_answer_got_lost_is_not_sent_twice(device, monkeypatch):
    monkeypatch.setattr(config, "ANSWER_SECONDS", 0.05)
    service, sensors, t = wire()
    device.send_faults.append("unanswered")                     # the change arrives, its answer does not
    live(service, t, 1)
    assert device.reported["D03128"] == MIST
    sensors.values = {1: 46.0, 2: 47.0}                         # at once the air is in target
    live(service, t, 9)
    assert len(device.sends) == 1                               # read: it is set. And the 10 minutes count from it.
    live(service, t, 1)
    assert [values for _, values, _, _ in device.sends] == [{"D03128": MIST}, {"D03128": IDLE}]


# A17
def test_one_request_waits_at_least_30_seconds_for_its_answer():
    assert config.ANSWER_SECONDS >= 30 and config.RETRY_SECONDS >= 30
    assert 80 <= config.SILENT_SECONDS <= 100


# A17
def test_a_slow_answer_is_waited_for_and_a_lost_one_is_given_up(device, monkeypatch):
    monkeypatch.setattr(config, "ANSWER_SECONDS", 0.3)
    humidifier = PhilipsHumidifier("192.0.2.1")
    status = asyncio.run(humidifier.status())
    assert (status.power, status.target, status.misting) == (True, 50, False)
    device.read_faults.append("lost")
    started = time.monotonic()
    assert asyncio.run(humidifier.status()) is None             # reported, not raised
    assert 0.25 <= time.monotonic() - started < 2
    device.send_faults.append("lost")
    assert asyncio.run(humidifier.set_target(MIST)) is False
    assert asyncio.run(humidifier.set_target(55 + 2)) is False and len(device.sends) == 1   # not a target: never sent


class Scripted:
    """A humidifier that answers or not as the script says, at once."""

    def __init__(self, *answers):
        self.answers, self.asked, self.sent = list(answers), 0, []

    async def status(self):
        self.asked += 1
        return self.answers.pop(0) if self.answers else None

    async def set_target(self, target):
        self.sent.append(target)
        return True


def loop_pauses(humidifier, stop_after):
    """Runs the humidifier loop with waits that take no time. Returns the waits it asked for."""
    service = Service(config.Config(sensors=SENSORS, humidifier_host="x"), Store(":memory:"), None, humidifier, clock=lambda: NIGHT)
    waits = []

    async def wait(kind, seconds):
        waits.append((kind, round(seconds)))
        if len(waits) == stop_after:
            raise asyncio.CancelledError

    async def pause(seconds):
        await wait("pause", seconds)

    async def wakeable(seconds):
        await wait("wait", seconds)

    async def go():
        service._wake = asyncio.Event()
        service._pause, service._wait = pause, wakeable
        try:
            await service._humidifier_loop()
        except asyncio.CancelledError:
            pass

    asyncio.run(go())
    return waits


# A17
def test_after_a_lost_answer_the_next_request_comes_at_least_30_seconds_later():
    silent = Scripted()
    assert loop_pauses(silent, 3) == [("pause", 30)] * 3 and silent.asked == 3
    assert silent.sent == []


def test_a_humidifier_that_answers_is_read_every_minute_and_sooner_after_a_change(device):
    status = asyncio.run(PhilipsHumidifier("192.0.2.1").status())
    humidifier = Scripted(status, status)                       # target 50 and no sensor reading: the first round idles it
    assert loop_pauses(humidifier, 2) == [("wait", config.CONFIRM_SECONDS), ("wait", config.POLL_SECONDS)]
    assert humidifier.sent == [IDLE] and (config.POLL_SECONDS, config.CONFIRM_SECONDS) == (60, 30)


# A18
def test_a_humidifier_that_hangs_delays_neither_the_sensors_nor_the_board(device, monkeypatch):
    monkeypatch.setattr(config, "SAMPLE_SECONDS", 0.05)
    device.read_faults.extend(["lost"] * 10)                    # every request hangs for the full 40 seconds
    cfg = config.Config(sensors=SENSORS, humidifier_host="192.0.2.1")
    sensors = Sensors(time.time)
    service = Service(cfg, Store(":memory:"), sensors, PhilipsHumidifier("192.0.2.1"))
    server = api.serve(service, port=0)

    def ask():
        started = time.monotonic()
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/climate", timeout=5) as r:
            return json.loads(r.read()), time.monotonic() - started

    async def go():
        running = asyncio.ensure_future(service.run())
        await asyncio.sleep(0.6)
        answer = await asyncio.to_thread(ask)
        running.cancel()
        return answer

    try:
        body, took = asyncio.run(go())
    finally:
        server.shutdown()
    assert sensors.reads >= 4                                   # the sensors were read again and again meanwhile
    assert [s["humidity"] for s in body["sensors"]] == [35, 36] and took < 1
    assert device.log == [("read",)]                            # the one request is still waiting for its answer
    assert body["humidifier"]["state"] != "unreachable"         # and half a second of silence is not a fault


# ---------- --check-humidifier ----------

# A18, A17
def test_check_humidifier_is_as_patient_as_the_service():
    status = object()
    now, sleeps = [0.0], []

    async def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    slow = Scripted(None, None, status)
    assert asyncio.run(patient_status(slow, clock=lambda: now[0], sleep=sleep)) is status
    assert sleeps == [30, 30] and slow.sent == []               # two lost answers are not a fault
    now[0], sleeps = 0.0, []
    silent = Scripted()
    assert asyncio.run(patient_status(silent, clock=lambda: now[0], sleep=sleep)) is None
    assert sleeps == [30, 30, 30] and now[0] >= config.SILENT_SECONDS and silent.sent == []


# A18, A1
def test_check_humidifier_only_reads(device, monkeypatch, capsys):
    monkeypatch.setattr(config, "ANSWER_SECONDS", 0.05)
    monkeypatch.setattr(config, "RETRY_SECONDS", 0.05)
    monkeypatch.setattr(sys, "argv", ["climate", "--check-humidifier", "192.0.2.1"])
    device.read_faults.extend(["lost", "lost"])
    asyncio.run(cli.main())
    out = capsys.readouterr().out
    assert "Status(power=True, target=50, misting=False" in out
    assert device.log == [("read",)] * 3


def test_check_humidifier_says_so_when_there_is_no_answer(device, monkeypatch, capsys):
    for name, value in (("ANSWER_SECONDS", 0.05), ("RETRY_SECONDS", 0.05), ("SILENT_SECONDS", 0.2)):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(sys, "argv", ["climate", "--check-humidifier", "192.0.2.1"])
    device.read_faults.extend(["lost"] * 20)
    asyncio.run(cli.main())
    assert "No answer from the humidifier in 0.2 seconds." in capsys.readouterr().out
    assert device.sends == []
