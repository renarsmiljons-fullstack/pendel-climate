"""Settings. The humidity target is fixed here on purpose: it is not changeable from the board.

40-45 % relative humidity is the agreed bedroom target; 50 % is the conservative ceiling at which
the humidifier is always switched off, whatever else is going on.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

TARGET_LOW = 40          # % RH: below this the humidifier is switched on
TARGET_HIGH = 45         # % RH: at or above this it is switched off
UPPER_LIMIT = 50         # % RH: any sensor at or above this forces it off at once
DEVICE_CEILING = 50      # % RH: target set on the humidifier itself, so it stops alone if the Pi goes quiet

SAMPLE_SECONDS = 300     # one reading per sensor is stored every 5 minutes
SCAN_SECONDS = 12        # how long Bluetooth listens each time (the radio is shared with Wi-Fi)
FRESH_SECONDS = 900      # a reading older than this is not trusted for control
MIN_SWITCH_SECONDS = 600 # at least this long between two power commands (the ceiling ignores it)
KEEP_DAYS = 400          # older readings are deleted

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
    primary: int = 1              # the sensor that control follows; the other one takes over if it goes quiet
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
    return Config(sensors=sensors, humidifier_host=host, primary=int(raw.get("primary", 1)),
                  db=Path(raw["db"]) if raw.get("db") else HOME / "climate.db")
