# pimlo on apple

`run-forever.sh` is a watchdog: it runs `uv run python -m pimlo.service "$@"` in a loop, appends
output to `~/.local/share/pimlo/service.log`, and restarts the service 5 s after it exits.

## Start now (no sudo)

    cd /Users/you/code/pimlo
    nohup deploy/apple/run-forever.sh >/dev/null 2>&1 &

Admin page: http://apple.local:8787/

## Install as a LaunchDaemon (needs sudo; left for the owner, not done by any agent)

    sudo cp deploy/apple/com.bcraig.pimlo.plist /Library/LaunchDaemons/
    sudo launchctl bootstrap system /Library/LaunchDaemons/com.bcraig.pimlo.plist

Remove with `sudo launchctl bootout system/com.bcraig.pimlo`.

## Stop a nohup run

Kill the watchdog loop's PID first, otherwise it restarts the service, then the service:

    ps aux | grep -E 'run-forever|pimlo.service' | grep -v grep
    kill <watchdog pid>
    kill <service pid>
