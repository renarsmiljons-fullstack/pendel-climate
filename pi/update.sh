#!/usr/bin/env bash
# Pulls the latest tested version of the climate service and restarts it if anything changed.
# Only the `stable` branch is used. CI moves it forward after all tests pass.
set -euo pipefail

DIR="${1:?usage: update.sh <repo dir>}"
cd "$DIR"
git fetch --quiet origin stable
if [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/stable)" ]; then
  exit 0
fi
before="$(git rev-parse HEAD:requirements.txt)"
git reset --quiet --hard origin/stable
if [ "$before" != "$(git rev-parse HEAD:requirements.txt)" ]; then
  "$DIR/.venv/bin/pip" install --quiet -r requirements.txt
fi
systemctl --user restart pendel-climate.service
echo "Updated to $(git rev-parse --short HEAD)"
