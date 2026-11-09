# pimlo

pimlo is an AI that plays emulated games by itself and streams it to Twitch. Nobody tells it how
the game works: it watches the screen, reads raw memory if it wants, keeps its own notebook of what
it has learned, and presses buttons. The first game is Pokémon Red (Game Boy); the system is built
to be game-agnostic so fighters, racers and other consoles can follow.

- **Live:** Twitch, from the Mac mini `apple`, with the "Cockpit" overlay showing what the models
  are thinking.
- **Admin page (LAN):** http://apple.local.example.com:8787 — live game, stream preview, status,
  pause/resume, look now, restart stream, model hot-swap, notebook, recent events.
- **Agents working here:** read [AGENTS.md](AGENTS.md) first; it has the binding owner rules.

## How it works

```
                  apple (M4, runs everything but the LLMs)                         aspen (M5 Pro)
 ┌─────────────────────────────────────────────────────────────────┐       ┌──────────────────────┐
 │ service process (python -m pimlo.service)                        │       │ LM Studio :1234      │
 │  ├─ game thread: stable-retro (gambatte core), 59.73 fps         │ HTTP  │  ternary-bonsai-2-9b │
 │  ├─ bot loop: stuck flag, slow brain looks ───────────────────────┼──────▶│  ternary-bonsai-2-27b│
 │  │            fast loop (Laya on the Neural Engine)               │ key + │  (vision, thinking   │
 │  ├─ admin HTTP server :8787                                      │ Tail- │   off)               │
 │  └─ writes run dir: frame.bin, events.jsonl, notebook.json, ...  │ scale └──────────────────────┘
 │ streamer child (python -m pimlo.streamer)                        │
 │  └─ reads frame.bin + events.jsonl → Cockpit 1080p30 → ffmpeg ───┼──▶ Twitch (RTMP)
 └─────────────────────────────────────────────────────────────────┘
```

**Two brains.**

- **Slow brain** (`slow_brain.py`): a vision LLM (Bonsai 2 9B by default, 27B when stuck twice in a
  row) "looks" at a gridded screenshot plus its notebook, its last actions, which memory bytes
  changed, and feedback on its last answer. It replies in JSON: a thought, up to 12 button presses,
  notebook operations, and memory it wants to read next time. About 3–5 s per look.
- **Fast brain** (`fast_loop.py`, `fast_brain.py`): Laya, a tiny on-device yes/no classifier
  (~5–30 ms). The slow brain hands it a *fast question* over memory bytes it has named
  (e.g. "Which button moves x toward 40?" with one option per button describing the state). Laya
  presses the best option many times a second and hands control back when unsure or when nothing
  changes. Laya cannot learn; all learning lives in the notebook.

**The notebook** (`notebook.py`) is the bot's only memory: beliefs, lessons, places (voted up/down;
deleted at 0), a goal, up to 8 saved press routines, up to 24 named memory bytes, and the current
fast question. Capped at 6000 characters. The bot writes all of it; nothing is seeded.

**The player brief** (`brief.py`) is the system prompt: game-agnostic interface documentation — the
goal (beat the game), the controls format, every notebook operation with an example, memory reads,
and the rules (name is "pimlo", save often, no do-overs). It never names a game or console.

**Generic aids the owner allows:** stuck flag (`stuck.py`), 16-px grid on screenshots and a
screen-changed signal (`screen.py`), memory diffs with a noise filter (`memory.py`), saved text
routines, RAM monitoring for Laya. Nothing game-specific reaches the model; `tests/test_no_game_knowledge.py`
guards the imports.

### Modules (`src/pimlo/`)

| Module | Role |
|---|---|
| `emulator.py` | stable-retro wrapper: step, frame, read-only memory reads, snapshot/restore |
| `runtime.py` | `GameLoop`: emulator on its own thread, press queue, observations, snapshot/restore requests |
| `buttons.py` | `Press` (buttons, hold 1–60 frames, wait 0–120) |
| `memory.py` | snapshot/diff/noise filter for RAM (console facts only) |
| `screen.py` | gridded PNG for the model; did-the-screen-change check |
| `notebook.py` | the bot's notebook: ops, caps, atomic save/load |
| `brief.py` | system prompts: `player_brief`, `fast_brief`, `fast_user` |
| `slow_brain.py` | builds a look's prompt, calls the planner, parses the reply (never raises) |
| `planner_client.py` | OpenAI-compatible client for LM Studio with a hard total deadline |
| `fast_brain.py`, `fast_loop.py`, `laya_client.py` | fast questions, Laya calls, hand-back rules |
| `stuck.py` | trips on repeated presses / no change; escalates after 2 trips |
| `bot.py` | the orchestrator: looks, fast steps, events, snapshots, resume, admin commands |
| `framebus.py` | memory-mapped latest-frame file (seqlock) from bot to streamer |
| `overlay.py` | Cockpit renderer: follows events.jsonl + notebook.json, draws 1920×1080 |
| `streamer.py` | overlay + ffmpeg (VideoToolbox) → RTMP; restarts ffmpeg; exits if its parent dies |
| `admin.py` | LAN admin HTTP server and page |
| `service.py` | wires it all together; streamer supervision; bot-liveness exit |
| `games/pokemon_red/` | integration files and observation-only labels (never shown to the model) |
| `experiments/` | the go/no-go experiments (see Results) |
| `probe.py` | measurement CLI |

## Setup (development, hyperion)

```bash
xcode-select --install          # once; stable-retro builds from source
uv sync                         # first build 3–6 min (Game Boy core only; FBNeo/N64/tests off)
cp secrets.env.example ~/.config/pimlo/secrets.env && chmod 600 ~/.config/pimlo/secrets.env
# fill BONSAI_SERVER_API_KEY and TWITCH_STREAM_KEY (never commit them)
```

- `stable-retro` is built from a pinned source commit (the PyPI wheel has no Game Boy core).
- The ROM (Pokémon Red USA, SHA-1 `ea9bcae617fdf159b045185467ae58b2e4a48b9a`) lives at
  `~/.local/share/pimlo/roms/pokemon_red.gb`; it is never committed.
- Settings come from environment variables first, then `~/.config/pimlo/secrets.env`
  (`src/pimlo/config.py`): `PIMLO_PLANNER_URL`, `PIMLO_SLOW_MODEL`, `PIMLO_ESCALATION_MODEL`,
  `PIMLO_DATA_DIR`, `PIMLO_ROM_PATH`, `PIMLO_PLANNER_TIMEOUT_S`, `PIMLO_LAYA_BUNDLE`.

### Tests

```bash
uv run pytest -q                 # offline suite (~45 s)
uv run pytest -m rom             # needs the ROM
uv run pytest -m laya            # needs the Laya CoreML bundle
uv run pytest -m aspen           # needs LM Studio on aspen and the API key
```

`tests/test_streamer.py::test_killed_ffmpeg_is_restarted` is timing-sensitive under full-suite load;
rerun it alone if it is the only failure.

### Running

```bash
uv run python -m pimlo.service --fast --no-stream --minutes 2   # quick local run, no Twitch
uv run python -m pimlo.service                                   # full: bot + admin + Twitch stream
uv run python -m pimlo.streamer --run-dir D --out out.flv --encoder libx264 --seconds 10
uv run python -m pimlo.probe                                     # speed/latency measurements
```

Service flags: `--minutes N`, `--fast` (faster than real time), `--no-laya`, `--no-stream`,
`--port 8787`, `--run-dir D`, `--encoder h264_videotoolbox|libx264`.

## Operations

### apple (runtime)

pimlo runs as a **user LaunchAgent** `com.bcraig.pimlo.agent` (see `deploy/apple/README.md`). apple
auto-logs-in `bcraig` (FileVault off), so it survives reboots without sudo — verified: off air ~70 s,
resumed from the snapshot taken at shutdown.

```bash
cd ~/code/pimlo && git pull && launchctl kickstart -k gui/$(id -u)/com.bcraig.pimlo.agent   # deploy
launchctl bootout gui/$(id -u)/com.bcraig.pimlo.agent                                     # stop
```

- **aspen is reached over Tailscale** (`PIMLO_PLANNER_URL=http://100.64.0.1:1234` in the plist):
  macOS Local Network privacy blocks detached Homebrew Python from aspen's LAN address.
- Logs: `~/.local/share/pimlo/service.log`, `launchd.log`, `runs/<id>/streamer.log`.
- Runs: `~/.local/share/pimlo/runs/<id>/`, one folder per run; `runs/current` names the playing run,
  and archived runs move to `runs/.archive/`. Each run folder (all bounded, ~5 MB after hours) holds:
  - `run.json` (id, name, game, created),
  - `frame.bin` (latest frame, fixed 0.9 MB), `stream.jpg`, `look.png` (overwritten),
  - `snapshot-*.state` (newest 3 kept, every 5 game-minutes, on shutdown and on a run switch),
  - `notebook.json` (saved after every look that changes it), `models.json` (admin model overrides),
  - `events.jsonl` (rotates at 50 MB, one old copy kept).
- Self-healing: the watchdog loop restarts the service; the service respawns a dead or stalled
  streamer (stall = no `stream.jpg` for 30 s); the service exits if the bot stops producing frames
  for 30 s (then the watchdog restarts it and it resumes from the newest snapshot).
- Optional (sudo, owner): `sudo pmset -a autorestart 1` so apple powers back on after a power cut.

### aspen (models)

LM Studio serves the models (token required). Setup and model notes: `deploy/aspen/README.md`.
Keep `ternary-bonsai-2-9b` and `ternary-bonsai-2-27b` loaded. A user LaunchAgent deletes LM Studio
server logs older than 7 days (they contain every screenshot as base64, ~100 MB/day).

### Admin page

Operator chat: message pimlo at any time, like steering Claude Code. Each message reaches it on its
next turn (that turn uses the escalation model and must reply), the latest instruction stays at the
top of every prompt until you send another, and the conversation is shown on stream. It is stored
per run in `runs/<id>/operator.jsonl`.

Also: live game and stream preview, status JSON, Pause / Resume / Look now / Restart stream / Reset
emulator (reset is not supported yet — see Known issues), model hot-swap per role (lists the
vision models LM Studio reports; persists in `models.json`), notebook and last 50 events.

## Results so far

| Experiment | Question | Verdict |
|---|---|---|
| Plan 2a Exp 1/1b | Can Bonsai name RAM bytes from recorded play? | No |
| Plan 2a Exp 2 | Can Bonsai write good Laya questions? | No (6–9/20 vs 19/20 hand-built) |
| Plan 2a Exp 3 | 9B navigation from screenshots vs random | No (12–27 vs 43–51 tiles) |
| Exp 4 (fast vision, prompt v1/v2) | Screenshot → button in ≤ 0.5 s, better than random? | Fast enough (2B 0.16 s, Qwen3.6-35B-A3B 0.33 s), never better than random (best 26 vs 32–37) |
| Exp 5 (steered fast vision) | Same, with the slow brain setting a goal | No (Qwen3.6 33 vs 35 tiles; steering hurt the 2B) |
| MVP live run | Does the whole system run unattended? | Yes: ~3–5 s looks, 0 failures, self-heals, survives reboot |

Details in `docs/measurements/`. Thinking must be off for Bonsai (`reasoning_effort: "none"`);
with it on, the 27B took 20+ minutes per call.

## Known issues and next steps

The living tracker is `tasks/todo.md`. Highlights:

- **Laya is idle on stream:** the 9B has not yet named a memory byte, so it cannot write a usable
  fast question. Unusable questions are now rejected with feedback and the brief has a worked
  example; watch whether it starts naming bytes.
- **The 9B struggles with the notebook interface** (many rejected votes on non-existent ids,
  malformed ops). The feedback loop works; prompt or model changes may help.
- **No console reset:** stable-retro exposes none that keeps the battery save. Options:
  power-cycle with save carry-over, or add `retro_reset` to the binding.
- **Empty-frame streamer crash:** guarded at three layers; root cause never reproduced.
- Polish: collapse repeated fast entries in the overlay's action log, game audio (stream is
  silent), admin page and overlay had no design-review round.

## Repository map

- `src/pimlo/` — product code; `src/pimlo/experiments/` — experiments; `src/pimlo/games/` — per-game data.
- `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` — the binding design spec.
- `docs/superpowers/plans/` — implementation plans (1, 2a, 2b, 3).
- `docs/measurements/` — every measurement and experiment result.
- `deploy/apple/`, `deploy/aspen/` — runtime and model-host setup.
- `tasks/todo.md` (tracker), `tasks/lessons.md` (mistakes not to repeat).
- `reports/`, `research_notes/` — background research on LLM agents playing Pokémon.
