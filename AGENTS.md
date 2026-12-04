# Working on this repo

This service controls a humidifier in a bedroom where a child sleeps. Change it with care.

- Run `python -m pytest -q` before you push. It takes a few seconds.
- The Pi pulls only the `stable` branch, and only CI moves `stable`. Push to `main`.
- The humidity target lives in `climate/config.py`. Do not add a way to change it from the API or the board.
- Keep `climate/control.py` pure: no clock, no network, no database. Every rule there has a test in `tests/test_control.py`. Add the test with the rule.
- Every call to a device must have a timeout and must report failure without raising. A device that does not answer is a normal case.
- An unreachable humidifier, a silent sensor, and a stopped service must each leave the humidifier safe. `tests/test_service.py` checks all three. Keep those tests.
- The Pi has 1 GB of memory and the board comes first. Add no dependency without measuring its memory on the Pi. Do not listen on Bluetooth for longer than `SCAN_SECONDS`.
- The API listens on `127.0.0.1` only. Keep it that way.
- When the API's answer changes shape, run `python tools/record_fixtures.py <pendel-board>/fixtures/climate` and update the board's tests in the same change.
