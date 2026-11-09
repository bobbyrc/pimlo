# pimlo on apple

`run-forever.sh` is a watchdog: it runs `uv run python -m pimlo.service "$@"` in a loop, appends
output to `~/.local/share/pimlo/service.log`, and restarts the service 5 s after it exits.

## Start now (no sudo)

    cd /Users/you/code/pimlo
    nohup deploy/apple/run-forever.sh >/dev/null 2>&1 &

Admin page: http://apple.local.example.com:8787/ (the bare `apple.local` did not resolve from hyperion).

## Reaching aspen from apple (Local Network privacy)

macOS Local Network privacy blocks a detached Homebrew Python process from reaching aspen's LAN
address. A process started with `nohup` over SSH, after the SSH session ends, fails with
`[Errno 65] No route to host`. Apple's own `curl` is not blocked, so a curl test from apple
looks healthy and misleads.

Workaround until the LaunchDaemon is installed: start the watchdog with aspen's Tailscale
address. The API key is still required, and the tailnet is private.

    cd ~/code/pimlo && PIMLO_PLANNER_URL=http://100.64.0.1:1234 nohup bash deploy/apple/run-forever.sh --encoder h264_videotoolbox >/dev/null 2>&1 &

The root LaunchDaemon (the plist in this folder) is exempt from Local Network privacy, so with it
the default LAN URL works. Installing it needs sudo and is left for the owner. Before installing,
check that the service finds `~/.config/pimlo/secrets.env` and `~/.local/share/pimlo` under the
daemon: it runs as UserName bcraig, but HOME may not be set. The plist sets
`HOME=/Users/you`; if the paths still fail, check the service log.

## Stopping a run

Kill the watchdog loop's PID first, then send SIGTERM to the service's python PID. The service
saves a final snapshot and stops the streamer. Never use `pkill`.

## Install as a LaunchDaemon (needs sudo; left for the owner, not done by any agent)

    sudo cp deploy/apple/com.bcraig.pimlo.plist /Library/LaunchDaemons/
    sudo launchctl bootstrap system /Library/LaunchDaemons/com.bcraig.pimlo.plist

Remove with `sudo launchctl bootout system/com.bcraig.pimlo`.

