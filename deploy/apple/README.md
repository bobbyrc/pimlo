# pimlo on apple

`run-forever.sh` is a watchdog: it runs `uv run python -m pimlo.service "$@"` in a loop, appends
output to `~/.local/share/pimlo/service.log`, and restarts the service 5 s after it exits.

## Surviving reboots (no sudo)

The user LaunchAgent `com.bcraig.pimlo.agent.plist` in this folder is the supported way to run
pimlo on apple now. It starts at login and restarts the watchdog if it exits. It runs as a user
agent, not a daemon, so it needs no sudo.

Install:

The plists hold placeholder paths (`/Users/you`) and addresses (`100.64.0.1`, `*.example.com`):
put in your own before installing.

    cp deploy/apple/com.bcraig.pimlo.agent.plist ~/Library/LaunchAgents/ && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.bcraig.pimlo.agent.plist

Restart onto new code after `git pull`:

    launchctl kickstart -k gui/$(id -u)/com.bcraig.pimlo.agent

Stop:

    launchctl bootout gui/$(id -u)/com.bcraig.pimlo.agent

Logs: `~/.local/share/pimlo/service.log` (the service and watchdog output) and
`~/.local/share/pimlo/launchd.log` (anything the watchdog prints before it starts logging).

Preconditions:

- Auto-login must stay on. The agent only runs once bcraig is logged in.
- Tailscale must be up after login. The planner URL is aspen's Tailscale address.
- The Mac must not sleep. A sleeping Mac pauses the service.

`pmset autorestart 1` makes apple power back on after a power failure. It needs sudo, so it is the
owner's call and not done by any agent.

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

    cd ~/code/pimlo && PIMLO_PLANNER_URL=http://100.64.0.1:1234 PIMLO_LMSTUDIO_LABEL=aspen nohup bash deploy/apple/run-forever.sh --encoder h264_videotoolbox >/dev/null 2>&1 &

The root LaunchDaemon (the plist in this folder) is exempt from Local Network privacy, so with it
the default LAN URL works. Installing it needs sudo and is left for the owner. Before installing,
check that the service finds `~/.config/pimlo/secrets.env` and `~/.local/share/pimlo` under the
daemon: it runs as UserName bcraig, but HOME may not be set. The plist sets
`HOME=/Users/you`; if the paths still fail, check the service log.

## Stopping a run

Kill the watchdog loop's PID first, then send SIGTERM to the service's python PID. The service
saves a final snapshot and stops the streamer. Never use `pkill`.

## Install as a LaunchDaemon (alternative, only if auto-login is ever turned off; needs sudo; left for the owner, not done by any agent)

The LaunchDaemon starts at boot without a login, which the user LaunchAgent above cannot do. Use
it only if auto-login is turned off. Do not run both at once.

    sudo cp deploy/apple/com.bcraig.pimlo.plist /Library/LaunchDaemons/
    sudo launchctl bootstrap system /Library/LaunchDaemons/com.bcraig.pimlo.plist

Remove with `sudo launchctl bootout system/com.bcraig.pimlo`.


## Bench runner (self-improvement loop)

`com.bcraig.pimlo.bench.plist` runs `bench-forever.sh`: `uv run python -m pimlo.benchmark serve --one`
in a loop, from its own checkout, so one comparison always runs from one commit. Design:
`docs/proposals/self-improvement-loop.md`.

Install once (no sudo):

    git -C ~/code/pimlo worktree add --detach ~/code/pimlo-bench origin/main
    cd ~/code/pimlo-bench && uv sync
    cp deploy/apple/com.bcraig.pimlo.bench.plist ~/Library/LaunchAgents/
    launchctl bootstrap gui/501 ~/Library/LaunchAgents/com.bcraig.pimlo.bench.plist

States: `~/.local/share/pimlo/bench/states/<sha256>.state`, named by `bench/manifest.json` (copied
2026-11-17).

Status:

    cd ~/code/pimlo-bench && uv run python -m pimlo.benchmark status

Stop (kills any running trial bots by PID and resumes the live bot):

    launchctl bootout gui/501/com.bcraig.pimlo.bench

What it does to the live service:

- During a comparison it pauses the live bot (marker `paused-live`) and resumes only a pause it made.
- Between comparisons it deploys `origin/main` to `~/code/pimlo` when that checkout is clean, on
  `main` and behind, and only while the live bot is paused and idle. It runs `uv sync --frozen`, then
  restarts the agent with `launchctl kickstart -k`.
- It applies every setting in `bench/adopted.json` to the live run.

It never loads or unloads models on aspen. If the manifest's model has no loaded instance, the
comparison stops unfinished (exit 4) and the next start resumes it; finished trials are kept.

Logs: `~/.local/share/pimlo/bench/runner.log` (runner output) and `~/.local/share/pimlo/bench/launchd.log`
(anything before it starts logging).
