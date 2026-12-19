# How to connect the hardware

Follow these steps on the Raspberry Pi `pendel-board` when the sensors and the humidifier arrive. Run every command in the Raspberry Pi Connect remote shell, as the normal user.

Each step ends with a check. Do not go on until the check passes. Steps 2 and 3 change the Pi. Every other step before step 6 only reads.

## Before you start

- Write `1` and `2` on the two SwitchBot sensors.
- Put batteries in both sensors.
- Set up the humidifier in the Philips Air+ app, so that it is on the home Wi-Fi.
- In the router, give the humidifier a fixed IP address. Note the address.
- Fill the humidifier with distilled or demineralised water.

## 1. Record the Pi's memory before any change

```bash
free -h
```

Note the `available` and the swap `used` values. You compare against them in step 8.

## 2. Install the service

```bash
curl -fsSL https://raw.githubusercontent.com/renarsmiljons-fullstack/pendel-climate/stable/pi/setup.sh | bash
```

Check:

```bash
curl -s http://127.0.0.1:8081/climate
```

The answer contains `"state": "not_set_up"`. Within 5 minutes, the board shows a **Bedroom** tab.

## 3. Switch Bluetooth on

The Pi's Bluetooth radio is switched off today.

```bash
rfkill unblock bluetooth
bluetoothctl power on
```

Check:

```bash
bluetoothctl show | grep Powered
```

The line reads `Powered: yes`. Then watch the board for a few minutes. If train times stop updating, Bluetooth is disturbing the Wi-Fi. Run `bluetoothctl power off` and stop here.

## 4. Find the two sensors

Put Sensor 1 next to the Pi and leave Sensor 2 in another room.

```bash
cd ~/pendel-climate && .venv/bin/python -m climate --discover
```

The command listens for 45 seconds. The list then shows every SwitchBot meter in range, strongest signal first, with its address, signal strength, temperature, and humidity. The SwitchBot hub is not in the list. `"battery": null` is normal: these sensors broadcast no battery level. The first address is Sensor 1. Bring Sensor 2 next to the Pi, run the command again, and note the second address.

## 5. Calibrate the sensors against the Beurer HM 16

1. Put both sensors and the Beurer HM 16 side by side, away from the humidifier and the radiator.
2. Wait 2 hours.
3. Run the `--discover` command again and read the Beurer.
4. For each sensor, calculate the offset: the Beurer's humidity minus the sensor's humidity.

## 6. Write the config file

```bash
mkdir -p ~/.config/pendel-climate
nano ~/.config/pendel-climate/config.json
```

```json
{
  "sensors": [
    {"id": 1, "address": "AA:BB:CC:DD:EE:01", "humidity_offset": 0.0},
    {"id": 2, "address": "AA:BB:CC:DD:EE:02", "humidity_offset": 0.0}
  ]
}
```

Use your addresses and offsets. Leave the humidifier out for now.

```bash
systemctl --user restart pendel-climate
```

Check: after 5 minutes, the board's **Bedroom** screen shows a reading for both sensors. Then put the sensors in their places:

- Sensor 1: at the adults' sleeping area.
- Sensor 2: on the wall between the crib and the wardrobe, out of the child's reach.

Put both about 100 cm above the floor, at the same height. Keep them out of the humidifier's mist and away from the radiator and the window. Wait 5 minutes and check both readings again from where the sensors now sit.

## 7. Connect the humidifier

```bash
cd ~/pendel-climate && .venv/bin/python -m climate --check-humidifier 192.168.10.50
```

Use the humidifier's address. The command only reads. The humidifier is slow now and then, so the command waits up to 90 seconds and asks several times. The answer is a `Status(...)` line with `power`, `target`, and `misting`. If the answer is `No answer from the humidifier in 90 seconds.`, switch the humidifier off and on at the wall and try again.

When the humidifier answers, set the board's mode first. On the **Bedroom** screen, tap **Manual**. Then add the humidifier to `config.json`:

```json
  "humidifier": {"host": "192.168.10.50"}
```

Restart the service as in step 6. In **Manual** mode the service reads the humidifier and sends nothing at all.

Check: the **Bedroom** screen shows `Phone app in control`. In the Philips app, set the target humidity to 70 % and then to 30 %. The mist starts and stops, and the screen follows within about 2 minutes.

The service starts and stops the mist with the humidifier's own humidity target: 70 % starts the mist, and 30 % stops it. Switching power beeps, so Auto switches the humidifier on only when the night hours (18:00) or a 3-hour run begin, and off when they end (09:00). If the humidifier is switched off in between, Auto leaves it off until its hours next begin, and the screen says `Humidifier is off`.

Then tap **Auto**. What happens next depends on the time:

- Between 18:00 and 09:00, Auto controls. Stay for the first hour. The mist starts when the driest sensor is below 40 %, and stops when the driest sensor reaches 45 %.
- Between 09:00 and 18:00, Auto is paused, and the screen says `Paused until 18:00`. Tap **Start 3-hour run** to watch Auto control now. Tap **Stop run** to end the run.

While the config file has no sensors, the service sends nothing to the humidifier in any mode.

## 8. Measure what the service costs

Run these commands after one day:

```bash
systemctl --user show pendel-climate -p MemoryCurrent -p CPUUsageNSec
free -h
```

`MemoryCurrent` stays below 72 MB. Compare `free -h` with step 1. If swap `used` grew by more than about 100 MB, or the board feels slower, stop the service and tell Claude:

```bash
systemctl --user disable --now pendel-climate pendel-climate-update.timer
```

## If something goes wrong

| What you see | What to do |
| --- | --- |
| The board shows `Climate service not answering` | Run `systemctl --user status pendel-climate` and `journalctl --user -u pendel-climate -n 30`. |
| A sensor shows no reading | Check its address in `config.json`. Run `--discover`. If the sensor is not in the list, look at its own display: a blank display means an empty battery. |
| `Humidifier silent` for more than 15 minutes | Look at the humidifier first. If it mists, stop the mist in the Philips app: the service cannot stop it now. Then switch the humidifier off and on at the wall. The fault is a known one on the Philips side. |
| `Humidifier is off` | Switch the humidifier on by hand, or wait: Auto switches it on when its hours next begin. |
| `Too humid` | Nothing. The mist is stopped until every sensor reads below 50 %. |
| `Paused until 18:00` in Auto | Nothing. Auto controls from 18:00 to 09:00. Tap **Start 3-hour run** to control now. |
| The humidifier beeps | A beep at 18:00, at 09:00, or when a 3-hour run starts or ends is the service switching power. Any other beep without a hand on the humidifier is a fault: tell Claude. |
| `Tank empty` | Refill the tank with distilled or demineralised water. |
| Train times stop updating after step 3 | Run `bluetoothctl power off`. A USB Bluetooth adapter then replaces the built-in radio. |

To remove everything: run the `disable` command above, then delete `~/pendel-climate`, `~/.config/pendel-climate`, and `~/.local/share/pendel-climate`.
