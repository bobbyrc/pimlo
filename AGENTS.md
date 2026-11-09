# AGENTS.md — working on pimlo

Read this before changing anything. [README.md](README.md) explains what pimlo is and how it runs;
this file is the rules, conventions and traps. The binding design is
`docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`; when this file and the spec
disagree, the spec wins and this file should be fixed.

## Owner rules (binding — do not reinterpret)

1. **The bot learns the game itself.** Nothing may set it up for success: no game names, maps,
   characters, strategies, RAM addresses or genre hints may reach a model. Game data lives only in
   `src/pimlo/games/` and is never imported by product modules (`tests/test_no_game_knowledge.py`).
2. **Interface documentation is not game knowledge.** The models must be told they are playing a
   game, that the goal is to beat it, exactly how presses work, and every tool they can use (with
   examples). A model that cannot use its own tools from the prompt alone is a bug in the prompt.
   (This was gotten wrong once — see `tasks/lessons.md`.)
3. **Game-agnostic.** The system must later run fighters, racers and other consoles. Prompts say
   "on an emulator", never a console name. Don't add Game Boy or Pokémon assumptions to product code.
4. **Player name is "pimlo".** Don't add rules about other names.
5. **No rewinds; mistakes stand.** Save states are only for crash recovery and tests, never to undo
   a bad move. **RAM is read-only.**
6. **Allowed generic aids:** stuck flag, grid overlay, screen-changed signal, memory diffs, bot-
   written text routines, and RAM monitoring for Laya. Anything else that helps the bot needs the
   owner's approval.
7. **Models:** Bonsai 2 9B is the default slow brain, the 27B is the escalation model (stuck twice
   in a row); thinking off. Other local models on aspen may be tried and measured the same way.
   The admin page hot-swaps models per role without a restart.
8. **Operator steering is the owner's channel.** Guidance typed in the admin chat is the only
   sanctioned way game-specific help reaches the model, and it is shown on stream. Product code still
   never hardcodes game knowledge.
9. **"Stream the struggle":** the owner prefers keeping the rules and showing the bot struggle over
   bending rules to make it look good.
10. **aspen serves LLMs only.** Don't run other workloads there (small housekeeping like the log
   cleanup LaunchAgent is fine).

## Safety and outward-facing actions

- Never print, log or commit secrets. The Twitch key is inside the RTMP URL: log
  `rtmp://live.twitch.tv/app/<redacted>`. Secrets live in `~/.config/pimlo/secrets.env` (mode 600).
- Ask the owner before: merging to `main`, opening PRs, posting issues/comments, deleting models or
  files you didn't create, rebooting machines, installing system-level (sudo) things.
- Allowed without asking: committing and pushing the working branch, restarting pimlo on apple to
  deploy, streaming to Twitch (it is pimlo's channel), installing user-level LaunchAgents.
- Stop processes by PID, never `pkill`/`killall` by pattern. On apple the service shows as
  `.../Python.app/Contents/MacOS/Python -m pimlo.service` (capital P) — a grep for `python -m`
  misses it. Prefer `launchctl kickstart -k` / `bootout` for the LaunchAgent.
- Tests and scripts write only to temp/run dirs passed in, never `~/.local/share/pimlo`.
- A permission denial is final: report it, don't route around it.

## Machines

| Host | Role | Notes |
|---|---|---|
| hyperion | development (M1 Max) | repo worktree; ROM present; ffmpeg present |
| apple | runtime (M4, 16 GB) | `~/code/pimlo`; LaunchAgent `com.bcraig.pimlo.agent`; also runs GitHub runners and openclaw |
| aspen | LM Studio (M5 Pro, 64 GB) | port 1234, API token; `~/.lmstudio/bin/lms`; Tailscale `100.64.0.1` |

SSH: `ssh apple`, `ssh aspen` (BatchMode works). Host health: Beszel hub on sequoia.

## Conventions

- **Python 3.12, uv.** `uv run pytest -q` must stay green; add a test with every behaviour change
  (TDD is the norm here). Markers `rom`, `laya`, `aspen` are excluded by default.
- **Never-raise boundaries:** `SlowBrain.look`, `FastLoop.step`, `Notebook.apply` turn bad model
  output into feedback strings, never exceptions. Keep it that way; the bot runs unattended for 24 h.
- **Crash = restart + resume.** Unexpected exceptions in the bot loop log a `fatal` event (with
  traceback) and exit; the watchdog restarts and the bot resumes from the newest snapshot. Don't add
  catch-alls that hide bugs.
- **Events** (`events.jsonl`, one JSON object per line with `t` and `kind`) are the contract between
  bot, overlay and admin. Kinds include `start, resume, look_start, look, look_failed, fast,
  handback, stuck, escalate, snapshot, command, command_failed, paused, resumed_play, fatal`. If you
  add or rename a field, update `overlay.py`'s `EventFollower` and its tests in the same change.
- **Atomic files:** write temp + `os.replace` for anything another process reads.
- **Branches and commits:** work on a feature branch, never directly on `main`; the owner decides
  when to merge. End commits with the co-author attribution your harness gives.
- **Process:** plans in `docs/superpowers/plans/`, executed with subagent-driven development; per-
  plan ledgers and briefs in `.superpowers/sdd/<plan>/` (gitignored — local only). Record decisions
  as `Ruling Rn: what — why — cost if wrong`. Keep `tasks/todo.md` current and add to
  `tasks/lessons.md` after any correction from the owner.
- Measurements and experiment results go in `docs/measurements/` with the exact command to rerun.

## Gotchas (each one cost time)

- **LM Studio thinking:** Bonsai is a thinking model. Send `reasoning_effort: "none"`; `"off"`
  returns HTTP 400 and `"low"/"medium"` are silently ignored (27B then took 20+ min per call).
- **Local Network privacy (macOS):** a detached or launchd-started Homebrew Python on apple gets
  `[Errno 65] No route to host` to LAN addresses. Apple's `/usr/bin/curl` is exempt, so testing
  with curl lies. Use aspen's Tailscale address, or a root LaunchDaemon (exempt).
- **stable-retro:** the PyPI wheel has no Game Boy core (pinned source build). There is no console
  reset that keeps cartridge RAM (`env.reset()` restores the initial state and wipes the save).
  The bundled `start.state` is gzip-compressed.
- **Laya:** the ANE bundle has a 96-token budget per call; the client raises `LayaBudgetError` on
  truncation. Batched yes/no per option works (18–19/20); multiple-choice styles are near chance.
  The bot's fast question needs ≥ 2 non-empty options and at least one `{named_byte}` slot.
- **Notebook cap (6000 chars):** routines (max 8) and named bytes (max 24) are bounded because
  `enforce_cap` can only delete beliefs/lessons/places; unbounded routines once wiped every lesson.
- **Frame bus:** never truncate `frame.bin` while a reader has it mapped (SIGBUS). The writer only
  grows the file and zeroes the header.
- **Child processes:** the streamer exits when its parent changes (otherwise an orphan keeps the
  Twitch connection and the next ffmpeg exits 251 — Twitch allows one connection per key). The
  service waits 12 s before SIGKILL so the streamer can reap ffmpeg first.
- **Threads at exit:** looks run on daemon threads and the planner deadline timer is a daemon;
  non-daemon threads held the process open for up to 180 s.
- **LM Studio logs** every request with the screenshot inline (~100 MB/day); pruned after 7 days by
  `deploy/aspen/com.bcraig.lmstudio-log-cleanup.plist`.
- **Worktree subagents** can't write files outside their worktree; have them return reports inline.
- **Hex addresses:** the brief tells the model to write `C0F3`; `parse_address` must accept hex with or
  without `0x`. Python's `int(s, 0)` rejects bare hex, which silently broke every memory read and
  `name` op until it was fixed.
- **Runs:** each run's data lives in `~/.local/share/pimlo/runs/<id>/`; `runs/current` names the
  playing run. Switching exits the service with code 4 and the watchdog restarts into the new run.
- `apple.local` doesn't resolve from hyperion; use `apple.local.example.com`.

## Where to look

| Need | Look at |
|---|---|
| What the bot sees and may do | `src/pimlo/brief.py`, `slow_brain.py` (`build_prompt`, `SCHEMA`) |
| Why a decision was made | the spec ("Decided by the owner"), plan "Rulings", `tasks/lessons.md` |
| What's left | `tasks/todo.md` |
| Live behaviour | apple `~/.local/share/pimlo/run/events.jsonl`, admin `/events`, `docs/measurements/2026-11-mvp-live.md` |
| Model performance | `docs/measurements/2026-11-fast-vision.md`, `2026-11-bonsai-*.md` |
