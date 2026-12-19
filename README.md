# Pendel Climate

The bedroom climate service for the [Pendel Board](https://github.com/renarsmiljons-fullstack/pendel-board). It runs on the same Raspberry Pi as the board and does four things:

- It reads two SwitchBot Meter Plus sensors over Bluetooth, once every 5 minutes.
- It keeps the readings in one SQLite file.
- During the night hours, it starts and stops the mist of a Philips HU1509 humidifier to hold the bedroom at 40–45 % relative humidity.
- It answers the board's **Bedroom** screen over an API that only the Pi itself can reach.

The service is a separate program on purpose. If it stops, the board's Home and Trains screens carry on, and the Bedroom screen says that the climate service is not answering.

## Try it without hardware

You need Python 3.12 or newer. Nothing else is required for the simulator.

```bash
python -m climate --simulate
curl -s http://127.0.0.1:8081/climate
```

The simulator starts with 24 hours of history from a simulated bedroom: a dry start, then automatic control.

## Install it on the Pi

[How to connect the hardware](docs/hardware-day.md) has every step, in order: install, switch Bluetooth on, find the sensors, calibrate them, connect the humidifier.

## The target starts the mist. Power changes only at the edges of the night

The service starts and stops the mist with the humidifier's own humidity target, which is silent.

Switching the humidifier on or off makes it beep. So Auto switches it only when nobody sleeps: on when the night hours (18:00) or a 3-hour run begin, and off when they end (09:00), after the mist has been stopped. It tries for at most 30 minutes after that edge. It never switches power in the middle of the night, after a restart, or in Manual or Off. If someone switches the humidifier off by hand in the night, it stays off until the next evening.

- Target 70 % starts the mist.
- Target 30 % stops the mist.

A change of target is silent and takes effect in about 30 seconds. The humidifier must be switched on for this to work. If someone switches it off, at the humidifier or in the Philips app, the service leaves it off and the board says `Humidifier is off`.

The humidifier's own humidity reading swings by 15 points within minutes. The service does not use it.

## The settings are fixed in code

`climate/config.py` holds the target, the night hours, and every other setting:

| Setting | Value | Meaning |
| --- | --- | --- |
| `TARGET_LOW` | 40 % | When the driest sensor is below this value, the mist starts. |
| `TARGET_HIGH` | 45 % | When the driest sensor reaches this value, the mist stops. |
| `UPPER_LIMIT` | 50 % | When any sensor reaches this value, the mist stops at once. |
| `NIGHT_START_HOUR` | 18 | Auto controls from 18:00, Stockholm time. |
| `NIGHT_END_HOUR` | 9 | Auto controls until 09:00 the next morning. |
| `RUN_SECONDS` | 10800 | How long a 3-hour run lasts. |
| `MIST_TARGET` | 70 % | The target that the service sets to start the mist. |
| `IDLE_TARGET` | 30 % | The target that the service sets to stop the mist. |
| `SAMPLE_SECONDS` | 300 | Seconds between stored readings. |
| `SCAN_SECONDS` | 60 | The longest that Bluetooth listens in each round. It stops as soon as every sensor has been heard. |
| `FRESH_SECONDS` | 900 | A reading older than this value is not used for control. |
| `MIN_CHANGE_SECONDS` | 600 | The shortest time between two changes of the target. |
| `ANSWER_SECONDS` | 40 | How long the humidifier may take to answer one request. |
| `RETRY_SECONDS` | 30 | The shortest time from one unanswered request to the next. |
| `SILENT_SECONDS` | 90 | After this long without any answer, the board says `Humidifier not answering`. |
| `POLL_SECONDS` | 60 | Seconds between two reads of the humidifier's status. |

The board shows the target. Neither the board nor the API can change it. To change it, edit `climate/config.py` and push.

## The three modes

The board offers three modes.

- **Auto**: the service controls the mist during the night hours, 18:00 to 09:00 Stockholm time. Outside the night hours Auto is paused: the service stops the mist and the board says `Paused`.
- **Manual**: the service sends nothing at all. You run the humidifier from the Philips app, including the app's own schedule. The service still reads the sensors and the humidifier, so the board shows what happens.
- **Off**: the service stops the mist once, then sends nothing.

While no sensors are configured, the service sends nothing in any mode. It only reads.

## How Auto controls

`climate/control.py` lists the rules in order. In short:

1. The driest sensor with a fresh reading decides. Below 40 % the mist starts. It runs until the driest sensor reaches 45 %, then it stops. Between 40 % and 45 % nothing changes.
2. If any sensor reaches 50 %, the mist stops at once. It stays stopped until every sensor is below 50 %.
3. If one sensor is silent, the other decides. If no sensor has a fresh reading, the mist stops.
4. Two changes are at least 10 minutes apart. Rule 2 does not wait, and nor does a pause: the end of the night hours, the end of a run, or the **Off** mode.

## The 3-hour run

While Auto is paused, the board shows a **Start 3-hour run** button. For 3 hours from that moment, Auto controls as it does at night. **Stop run** ends the run, and Auto is paused again. If a run reaches 18:00, the night hours take over with no gap. A change to Manual or Off ends the run. A run survives a restart of the service.

## A slow humidifier

From the Pi, the humidifier sometimes takes 20 to 30 seconds to answer, and sometimes two requests in a row get no answer. The service is patient:

- It gives each request 40 seconds. After an unanswered request it tries again, at least 30 seconds after the previous one.
- The board says `Humidifier not answering` only after 90 seconds without any answer.
- The humidifier has its own loop in the service. A slow humidifier never delays the sensor readings or the answers to the board.
- Before every change, the service reads what the humidifier is set to. It never sends the same change twice without that read.

`python -m climate --check-humidifier HOST` follows the same rules, and it only reads.

## What can go wrong while the mist runs

The mist runs with the humidifier's target at 70 %. Something must set the target back to 30 % to stop it.

- If the service stops or restarts in Auto, it first stops the mist.
- If the sensors go silent, the service stops the mist.
- If a round hears no sensor at all, the service logs it (`journalctl --user -u pendel-climate`). After 3 such rounds in a row (15 minutes) it restarts bluetoothd, and again every 15 minutes while Bluetooth stays deaf. BlueZ can get stuck in a scan that only a restart ends. The sudoers rule that `pi/setup.sh` installs allows the service that one command. Without the rule it switches the radio off and on instead, which is not always enough.
- If the Pi loses power, or the humidifier stops answering while the mist runs, nothing sets the target back. The humidifier then mists until its own sensor reads 70 %, or until the water tank is empty. The board shows `Humidifier not answering`. Stop the mist in the Philips app, or switch the humidifier off by hand.

## API

The API listens on `127.0.0.1:8081`. Only the board's page (`http://127.0.0.1:8080`) may call it from a browser.

| Request | Answer |
| --- | --- |
| `GET /climate?range=24h` | Both sensors (reading, age, battery, history), the difference between them, the target, and the humidifier's state. `range` is `24h`, `7d`, or `30d`. |
| `POST /mode` with `{"mode": "auto"}` | Sets the mode to `auto`, `manual`, or `off`. |
| `POST /boost` with `{"on": true}` | Starts a 3-hour run. `{"on": false}` stops it. The answer is `409` if a run cannot start now. |

A sensor's `battery` is its battery level in %, or `null`. The bedroom's sensors broadcast no battery level, so `null` is normal and does not mean a low battery. A sensor can broadcast as seldom as every 15 to 20 seconds. That is why a round listens for up to 60 seconds.

Each sensor in `sensors` has these fields for the air's moisture:

| Field | Meaning |
| --- | --- |
| `humidity` | Relative humidity in %. Auto controls by this value only. |
| `temperature` | Temperature in °C. |
| `absolute_humidity` | Water in the air in g/m³, to one decimal. `null` without a reading. |
| `dew_point` | Dew point in °C, to one decimal. `null` without a reading. |
| `history` | `points` holds the relative humidity for the chart. `temperature`, `absolute_humidity`, and `dew_point` are lists of the same length, for the same times. |

`difference` is Sensor 1 minus Sensor 2 for `humidity`, `temperature`, `absolute_humidity`, and `dew_point`. It is `null` unless both sensors have a fresh reading.

Relative humidity changes with the temperature at the sensor. Absolute humidity and dew point do not. Two sensors with different relative humidity and the same dew point measure the same air at different temperatures.

The service calculates absolute humidity and dew point from the stored humidity and temperature with the Magnus formula (`climate/psychro.py`). It does not store them.

In the answer of `GET /climate`, the `humidifier` object has these fields:

| Field | Meaning |
| --- | --- |
| `set_up` | `true` if a humidifier is configured. |
| `reachable` | `false` after 90 seconds without an answer. |
| `power` | `true` while the humidifier mists, `false` while it does not, `null` when unknown. |
| `since` | When `power` last changed (Unix seconds), or `null`. |
| `mode` | `auto`, `manual`, or `off`. |
| `state` | One of the states in the next table. |
| `label` | The state in words. |
| `next_start` | When the night hours begin next (Unix seconds) while `state` is `resting`. Otherwise `null`. |
| `on_periods` | The night hours within the answer's span, when Auto switches the humidifier on: a list of `[from, to]` (Unix seconds), cut to `start` and `at`. The board shades them on its chart. |
| `can_boost` | `true` only while a 3-hour run can start: Auto is paused, and sensors and humidifier are configured. |
| `boost` | `{"until": <Unix seconds>}` while a 3-hour run is on. Otherwise `null`. |
| `switches` | The history of the mist: a list of `{"at", "power", "reason"}`. Filled for `range=24h` only. |

| `state` | Meaning |
| --- | --- |
| `raising` | Auto controls, and the driest sensor is below 40 %. |
| `in_target` | Auto controls, and the driest sensor reads 40 % to 45 %. |
| `above_target` | Auto controls, and the driest sensor is above 45 %. |
| `too_humid` | Auto controls, and a sensor reads 50 % or more. The mist is stopped. |
| `resting` | Auto is paused outside the night hours. |
| `powered_off` | Auto controls, but someone switched the humidifier off. Auto switches it on again only when its hours next begin. |
| `no_sensors` | Auto has no fresh sensor reading, or no sensors are configured. |
| `manual`, `off` | The mode is Manual or Off. |
| `unreachable` | The humidifier has not answered for 90 seconds. |
| `water_empty` | The water tank is empty. |
| `not_set_up` | No humidifier is configured. |

## Recorded answers

`tools/record_fixtures.py` writes the API's answers for a set of fixed situations into `fixtures/`. The board's tests use copies of those files. `tests/test_fixtures.py` fails if the files are out of date.

```bash
python tools/record_fixtures.py
```

## Files

| Path | Contents |
| --- | --- |
| `climate/config.py` | Settings and the config file reader. |
| `climate/sensors.py` | Decodes sensor broadcasts. Listens over Bluetooth. |
| `climate/humidifier.py` | Reads the humidifier and sets its target. |
| `climate/control.py` | The control rules. No clock, network, or database. |
| `climate/hours.py` | The night hours in Stockholm time. |
| `climate/store.py` | The SQLite history. |
| `climate/psychro.py` | Absolute humidity and dew point from temperature and relative humidity. |
| `climate/service.py` | The sensor loop and the humidifier loop. |
| `climate/api.py` | The local API. |
| `climate/simulate.py` | A simulated bedroom, sensors, and humidifier. |
| `fixtures/` | The recorded answers. |
| `pi/` | Install script, update script, and systemd units for the Pi. |

## Tests and deployment

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests need no hardware and no Bluetooth. CI runs them on every push to `main`. After a green run, CI moves the `stable` branch to that commit. The Pi pulls only `stable`, every 30 minutes.
