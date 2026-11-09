#!/bin/bash
# Watchdog: restart the pimlo service whenever it exits. Run under nohup or launchd.
cd "$(dirname "$0")/../.." || exit 1
LOG="${PIMLO_SERVICE_LOG:-$HOME/.local/share/pimlo/service.log}"
mkdir -p "$(dirname "$LOG")"
while true; do
  echo "$(date '+%Y-%m-%d %H:%M:%S') pimlo service starting" >>"$LOG"
  uv run python -m pimlo.service "$@" >>"$LOG" 2>&1
  echo "$(date '+%Y-%m-%d %H:%M:%S') pimlo service exited rc=$?; restarting in 5s" >>"$LOG"
  sleep 5
done
