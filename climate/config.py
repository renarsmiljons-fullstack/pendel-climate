"""Settings. The humidity target is fixed here on purpose: it is not changeable from the board.

40-45 % relative humidity is the agreed bedroom target; 50 % is the conservative ceiling at which
the mist is always stopped, whatever else is going on. Auto holds the target during the night
hours only, and during a 3-hour run started from the board.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

TARGET_LOW = 40          # % RH: the driest sensor below this starts the mist
TARGET_HIGH = 45         # % RH: the driest sensor at or above this stops it
UPPER_LIMIT = 50         # % RH: any sensor at or above this stops the mist at once
NIGHT_START_HOUR = 18    # Stockholm time: Auto controls from this hour ...
NIGHT_END_HOUR = 9       # ... until this hour the next morning
RUN_SECONDS = 3 * 3600   # how long a run started from the board lasts

# The service starts and stops the mist with the humidifier's own humidity target, which is silent
# and takes effect in about 30 seconds. Switching power makes the humidifier beep, so Auto switches it
# only at the edges of its hours: on when the night hours or a 3-hour run begin, off when they end.
# Nobody sleeps then. It never switches power in the middle of the night.
MIST_TARGET = 70         # % RH: this target on the humidifier starts the mist
IDLE_TARGET = 30         # % RH: this target stops it (the lowest the humidifier accepts)

SAMPLE_SECONDS = 300     # one reading per sensor is stored every 5 minutes
SCAN_SECONDS = 60        # the longest Bluetooth listens each time. It stops when every sensor has been
                         # heard. A slow sensor broadcasts every 15 to 20 seconds; the radio is shared with Wi-Fi
POWER_EDGE_SECONDS = 1800  # Auto switches power only this long after its hours begin or end, never later
FRESH_SECONDS = 900      # a reading older than this is not trusted for control
DEAF_ROUNDS = 3          # rounds in a row without hearing any sensor before the radio is switched off and on
RADIO_RESET_SECONDS = 20 # how long switching the radio off and on may take
MIN_CHANGE_SECONDS = 600 # at least this long between two changes (the ceiling ignores it)
KEEP_DAYS = 400          # older readings are deleted

# The humidifier is slow now and then: an answer can take 20 to 30 seconds, and two in a row can be lost.
ANSWER_SECONDS = 40      # how long one request may take
RETRY_SECONDS = 30       # at least this long from one unanswered request to the next
SILENT_SECONDS = 90      # without any answer for this long, it is reported as not answering
POLL_SECONDS = 60        # how often its status is read while it answers
CONFIRM_SECONDS = 30     # how soon it is read again after a change

API_HOST = "127.0.0.1"   # local only: no other device can reach the API
API_PORT = 8081
BOARD_ORIGIN = "http://127.0.0.1:8080"   # the only page allowed to call the API

HOME = Path(os.environ.get("PENDEL_CLIMATE_HOME", Path.home() / ".local" / "share" / "pendel-climate"))
CONFIG_FILE = Path(os.environ.get("PENDEL_CLIMATE_CONFIG", Path.home() / ".config" / "pendel-climate" / "config.json"))


@dataclass(frozen=True)
class Sensor:
    id: int                       # 1 or 2: the number written on the sensor
    address: str                  # Bluetooth address, upper case
    humidity_offset: float = 0.0  # added to each reading, from the calibration against the reference meter

    @property
    def name(self) -> str:
        return f"Sensor {self.id}"


@dataclass(frozen=True)
class Config:
    sensors: tuple[Sensor, ...] = ()
    humidifier_host: str | None = None
    db: Path = field(default_factory=lambda: HOME / "climate.db")


def load(path: Path = CONFIG_FILE) -> Config:
    """Reads the config file. A missing file gives an empty config: the service then runs,
    answers the API, and reports that nothing is set up yet."""
    if not path.exists():
        return Config()
    raw = json.loads(path.read_text())
    sensors = tuple(Sensor(int(s["id"]), s["address"].upper(), float(s.get("humidity_offset", 0)))
                    for s in raw.get("sensors", []))
    host = (raw.get("humidifier") or {}).get("host") or None
    return Config(sensors=sensors, humidifier_host=host,
                  db=Path(raw["db"]) if raw.get("db") else HOME / "climate.db")
