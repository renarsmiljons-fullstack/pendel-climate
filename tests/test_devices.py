"""Reading the humidifier's status answer and the config file."""
import json

from climate import config
from climate.humidifier import parse_status


def test_status_from_the_humidifiers_own_keys():
    s = parse_status({"D03102": 1, "D03128": 50, "D03125": 44, "D03240": 0})
    assert (s.power, s.target, s.humidity, s.water_empty) == (True, 50, 44, False)


def test_empty_water_tank_is_bit_8_of_the_error_code():
    assert parse_status({"D03102": 1, "D03240": 256}).water_empty
    assert not parse_status({"D03102": 0, "D03240": 1}).water_empty


def test_missing_config_file_gives_an_empty_setup(tmp_path):
    cfg = config.load(tmp_path / "none.json")
    assert cfg.sensors == () and cfg.humidifier_host is None


def test_config_file_is_read(tmp_path):
    f = tmp_path / "config.json"
    f.write_text(json.dumps({"sensors": [{"id": 1, "address": "aa:bb:cc:dd:ee:01"},
                                         {"id": 2, "address": "AA:BB:CC:DD:EE:02", "humidity_offset": -1.5}],
                             "humidifier": {"host": "192.168.10.50"}}))
    cfg = config.load(f)
    assert [(s.id, s.address, s.humidity_offset, s.name) for s in cfg.sensors] == [
        (1, "AA:BB:CC:DD:EE:01", 0.0, "Sensor 1"), (2, "AA:BB:CC:DD:EE:02", -1.5, "Sensor 2")]
    assert cfg.humidifier_host == "192.168.10.50" and cfg.primary == 1
