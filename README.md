# Pendel Climate

The bedroom climate service for the [Pendel Board](https://github.com/renarsmiljons-fullstack/pendel-board). It runs on the same Raspberry Pi as the board and does four things:

- It reads two SwitchBot Meter Plus sensors over Bluetooth, once every 5 minutes.
- It keeps the readings in one SQLite file.
- It switches a Philips HU1510 humidifier on and off to hold the bedroom at 40–45 % relative humidity.
- It answers the board's **Bedroom** screen over an API that only the Pi itself can reach.

The service is a separate program on purpose. If it stops, the board's Home and Trains screens carry on, and the Bedroom screen says that the climate service is not answering.

## Try it without hardware

You need Python 3.12 or newer. Nothing else is required for the simulator.

```bash
python -m climate --simulate
curl -s http://127.0.0.1:8081/climate
```

The simulator starts with 24 hours of history from a simulated bedroom: a dry night, then automatic control.

## Install it on the Pi

[How to connect the hardware](docs/hardware-day.md) has every step, in order: install, switch Bluetooth on, find the sensors, calibrate them, connect the humidifier.

## The target is fixed in code

`climate/config.py` holds the target and every other setting:

| Setting | Value | Meaning |
| --- | --- | --- |
| `TARGET_LOW` | 40 % | Below this value, the service switches the humidifier on. |
| `TARGET_HIGH` | 45 % | At this value, the service switches the humidifier off. |
| `UPPER_LIMIT` | 50 % | If any sensor reads this value, the service switches the humidifier off at once. |
| `DEVICE_CEILING` | 50 % | The target that the service sets on the humidifier itself. |
| `SAMPLE_SECONDS` | 300 | Seconds between stored readings. |
| `SCAN_SECONDS` | 12 | Seconds that Bluetooth listens in each round. |
| `FRESH_SECONDS` | 900 | A reading older than this value is not used for control. |
| `MIN_SWITCH_SECONDS` | 600 | The shortest time between two power commands. |

The board shows the target. Neither the board nor the API can change it. To change it, edit `climate/config.py` and push.

## How control works

`climate/control.py` lists the rules in order. In short:

1. The service follows Sensor 1. If Sensor 1 has no fresh reading, the service follows Sensor 2.
2. Between 40 % and 45 % the service changes nothing. That gap prevents rapid switching.
3. If no sensor has a fresh reading, the service sends no power command. The humidifier then regulates itself against `DEVICE_CEILING` with its own sensor.
4. The same holds if the Pi or this service stops: the humidifier keeps its own ceiling.

The board offers three modes. **Auto** applies the rules above. **Manual** sends nothing, so you run the humidifier by hand. **Off** switches the humidifier off and leaves it off.

The humidifier's local connection is known to drop now and then. The service opens a new connection for every call, gives each call 20 seconds, and reports `Humidifier not answering` on the board until the humidifier answers again.

## API

The API listens on `127.0.0.1:8081`. Only the board's page (`http://127.0.0.1:8080`) may call it from a browser.

| Request | Answer |
| --- | --- |
| `GET /climate?range=24h` | Both sensors (reading, age, battery, history), the target, and the humidifier's state. `range` is `24h`, `7d`, or `30d`. |
| `POST /mode` with `{"mode": "auto"}` | Sets the mode to `auto`, `manual`, or `off`. |

`tools/record_fixtures.py` writes the API's answers for a set of fixed situations. The board's tests use those files.

## Files

| Path | Contents |
| --- | --- |
| `climate/config.py` | Settings and the config file reader. |
| `climate/sensors.py` | Decodes sensor broadcasts. Listens over Bluetooth. |
| `climate/humidifier.py` | Reads and commands the humidifier. |
| `climate/control.py` | The control rules. No clock, network, or database. |
| `climate/store.py` | The SQLite history. |
| `climate/service.py` | The loop that runs one round every 5 minutes. |
| `climate/api.py` | The local API. |
| `climate/simulate.py` | A simulated bedroom, sensors, and humidifier. |
| `pi/` | Install script, update script, and systemd units for the Pi. |

## Tests and deployment

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests need no hardware and no Bluetooth. CI runs them on every push to `main`. After a green run, CI moves the `stable` branch to that commit. The Pi pulls only `stable`, every 30 minutes.
