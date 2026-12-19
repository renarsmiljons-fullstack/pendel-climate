#!/usr/bin/env bash
# One-time setup of the climate service on the Raspberry Pi that runs the Pendel Board.
#
# Usage (on the Pi, as the normal desktop user, not root):
#   curl -fsSL https://raw.githubusercontent.com/renarsmiljons-fullstack/pendel-climate/stable/pi/setup.sh | bash
#
# What it does:
#   1. Clones the `stable` branch to ~/pendel-climate. Nothing goes into ~/pendel-board.
#   2. Installs the two Python packages into ~/pendel-climate/.venv.
#   3. Lets the service restart bluetoothd, and nothing else, without a password: a sudoers rule for
#      that one command. BlueZ can get stuck in a scan that only a restart ends (climate/sensors.py).
#   4. Starts the service, which answers on 127.0.0.1:8081 only, and checks for updates every 30 minutes.
# What it does not do: switch Bluetooth on, or write the config file. docs/hardware-day.md has those steps.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/renarsmiljons-fullstack/pendel-climate.git}"
DIR="$HOME/pendel-climate"

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo." >&2
  exit 1
fi

echo "==> Getting the service (stable branch)"
if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch --quiet origin stable
  git -C "$DIR" reset --quiet --hard origin/stable
else
  git clone --quiet --branch stable "$REPO_URL" "$DIR"
fi

echo "==> Installing Python packages"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --quiet -r "$DIR/requirements.txt"

echo "==> Letting the service restart Bluetooth (asks for your password once)"
RULE=/etc/sudoers.d/pendel-climate-bluetooth
echo "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart bluetooth.service" | sudo tee "$RULE.tmp" >/dev/null
sudo chmod 440 "$RULE.tmp"
sudo visudo -cqf "$RULE.tmp" && sudo mv "$RULE.tmp" "$RULE"

echo "==> Installing services"
mkdir -p "$HOME/.config/systemd/user"
for unit in pendel-climate.service pendel-climate-update.service pendel-climate-update.timer; do
  sed -e "s|@DIR@|$DIR|g" "$DIR/pi/$unit" > "$HOME/.config/systemd/user/$unit"
done
systemctl --user daemon-reload
systemctl --user enable --now pendel-climate.service pendel-climate-update.timer

echo
echo "Done. Check the service:   systemctl --user status pendel-climate"
echo "Check the API:             curl -s http://127.0.0.1:8081/climate"
echo "Memory in use:             systemctl --user show pendel-climate -p MemoryCurrent"
