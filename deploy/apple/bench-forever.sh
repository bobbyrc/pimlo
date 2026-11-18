#!/bin/bash
# Bench runner watchdog: runs `pimlo.benchmark serve --one` in a loop from its own checkout
# ~/code/pimlo-bench at origin/main, so one comparison always runs from one commit.
main() {
  cd "$(dirname "$0")/../.." || exit 1
  LOG="${PIMLO_BENCH_LOG:-$HOME/.local/share/pimlo/bench/runner.log}"
  mkdir -p "$(dirname "$LOG")"
  child=""
  # launchd stops us with SIGTERM: pass it to the runner, which stops its trials and resumes the live bot
  trap 'if [ -n "$child" ]; then kill -TERM "$child" 2>/dev/null; wait "$child"; fi; exit 0' TERM INT
  while true; do
    { git fetch -q origin && git checkout -q --detach origin/main; } >>"$LOG" 2>&1
    uv sync -q --frozen >>"$LOG" 2>&1
    .venv/bin/python -m pimlo.benchmark serve --one >>"$LOG" 2>&1 &
    child=$!
    wait "$child"
    rc=$?
    child=""
    echo "$(date '+%Y-%m-%d %H:%M:%S') serve --one exited rc=$rc" >>"$LOG"
    if [ "$rc" -eq 0 ]; then sleep 5; else sleep 600; fi
  done
}
main "$@"
