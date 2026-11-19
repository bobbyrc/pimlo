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
    {
      if git fetch -q origin; then
        # a comparison that already has trials resumes from the commit it started at
        pin=$(.venv/bin/python -c 'from pimlo import bench_runner; print(bench_runner.pinned_commit() or "")' 2>>"$LOG")
        if [ -n "$pin" ]; then git checkout -q --detach "$pin"; else git checkout -q --detach origin/main; fi
      fi
    } >>"$LOG" 2>&1
    uv sync -q --frozen >>"$LOG" 2>&1
    .venv/bin/python -m pimlo.benchmark serve --one >>"$LOG" 2>&1 &
    child=$!
    wait "$child"
    rc=$?
    child=""
    echo "$(date '+%Y-%m-%d %H:%M:%S') serve --one exited rc=$rc" >>"$LOG"
    if [ "$rc" -eq 0 ]; then sleep 5; elif [ "$rc" -eq 4 ]; then sleep 1800; else sleep 600; fi
  done
}
main "$@"
