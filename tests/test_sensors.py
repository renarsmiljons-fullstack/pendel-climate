"""Decoding SwitchBot meter broadcasts. The first payload is a real one from pySwitchbot's own tests."""
from climate import config
from climate.sensors import decode, to_reading

REAL = b"T\x00\xe4\x06\x985"       # 24.6 °C, 53 %, battery 100 %


def test_decodes_a_real_broadcast():
    assert decode(REAL) == {"temperature": 24.6, "humidity": 53, "battery": 100}


def test_meter_plus_model_letter_is_accepted():
    assert decode(b"i" + REAL[1:])["humidity"] == 53


def test_below_zero_and_fahrenheit_flag():
    assert decode(bytes([0x54, 0, 80, 0x05, 0x03, 0x80 | 41])) == {"temperature": -3.5, "humidity": 41, "battery": 80}


def test_ignores_other_devices_short_payloads_and_the_all_zero_first_broadcast():
    assert decode(b"H\x00\xe4\x06\x985") is None
    assert decode(b"T\x00") is None
    assert decode(b"T\x00\x00\x00\x00\x00") is None


def test_calibration_offset_is_applied_and_raw_value_kept():
    r = to_reading(config.Sensor(2, "AA:BB", humidity_offset=-2.5), REAL, 1000.0)
    assert (r.sensor, r.humidity, r.raw_humidity, r.temperature, r.battery, r.at) == (2, 50.5, 53, 24.6, 100, 1000.0)
