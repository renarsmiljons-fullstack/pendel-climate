# Working on this repo

This service controls a humidifier in a bedroom where a child sleeps. Change it with care.

- Run `python -m pytest -q` before you push. It takes a few seconds.
- The Pi pulls only the `stable` branch, and only CI moves `stable`. Push to `main`.
- Switching power makes the humidifier beep. Auto switches it only at the edges of its hours: on when the night hours or a 3-hour run begin, off when they end, and only within `POWER_EDGE_SECONDS` of that edge. Nobody sleeps then. Never switch power in the middle of the night, after a restart, or in Manual or Off. Starting and stopping the mist is done with the humidity target only. `tests/test_wire.py` inspects everything the service sends. Keep those tests.
- In Manual mode, and while no sensors are configured, the service sends nothing at all.
- The humidity target and the night hours live in `climate/config.py`. Do not add a way to change them from the API or the board.
- Keep `climate/control.py` pure: no clock, no network, no database. Every rule there has a test in `tests/test_control.py`. Add the test with the rule.
- Auto controls by relative humidity only. Absolute humidity and dew point (`climate/psychro.py`) are for display: calculate them from stored readings, do not store them, and do not use them in `climate/control.py`.
- Every call to a device must have a timeout and must report failure without raising. A device that does not answer is a normal case.
- Read the humidifier's status before every change, and never send the same change twice without that read. One slow or lost answer is not a fault: see the README, "A slow humidifier".
- A silent sensor and a stopped service must each stop the mist. `tests/test_service.py` checks both. Keep those tests. An unreachable humidifier cannot be stopped: the README says what then happens. Do not make that case worse.
- The Pi has 1 GB of memory and the board comes first. Add no dependency without measuring its memory on the Pi. Do not listen on Bluetooth for longer than `SCAN_SECONDS`, and stop as soon as every sensor has been heard. A sensor's battery level can be `null`: never treat `null` as low.
- The API listens on `127.0.0.1` only. Keep it that way.
- When the API's answer changes, run `python tools/record_fixtures.py`. It writes `fixtures/`, and `tests/test_fixtures.py` fails until you do. Then copy the files to `<pendel-board>/fixtures/climate` and update the board's tests.
