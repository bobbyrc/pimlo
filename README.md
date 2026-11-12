# pimlo

pimlo is an AI that plays emulated games by itself and streams it to Twitch. Nobody tells it how
the game works: it watches the screen, reads raw memory if it wants, keeps its own notebook of what
it has learned, and presses buttons. The first game is Pokémon Red (Game Boy); the system is built
to be game-agnostic so fighters, racers and other consoles can follow.

- **Live:** Twitch, from the Mac mini `apple`, with the "Cockpit" overlay showing what the models
  are thinking.
- **Admin page (LAN):** http://apple.local.example.com:8787. It offers:
  - live game video at the game's frame rate with its sound (muted by default; volume and mute remembered per browser), and an on-air preview;
  - status, pause/resume, take a turn now; restart stream and reset emulator in the ⋯ menu;
  - operator chat to steer pimlo, with sending / queued / delivered state per message;
  - the latest turn, the notebook, and filterable recent events;
  - model hot-swap per role, with a refresh of LM Studio's model list;
  - runs (switch games, saves and everything learned); new runs list only games whose ROM is in the ROMs folder, with a Rescan button.
  - access control: no login; requests are refused (403) unless the Host is an IP address, localhost, the machine's own name (and name.local), or a name in PIMLO_ADMIN_HOSTS (comma-separated; apple's LaunchAgent sets apple.local.example.com). This blocks DNS-rebinding pages; POSTs must also be same-origin JSON.
- **Agents working here:** read [AGENTS.md](AGENTS.md) first; it has the binding owner rules.

## How it works

```
                  apple (M4, runs everything but the LLMs)                         aspen (M5 Pro)
 ┌─────────────────────────────────────────────────────────────────┐       ┌──────────────────────┐
 │ service process (python -m pimlo.service)                        │       │ LM Studio :1234      │
 │  ├─ game thread: stable-retro (gambatte core), 59.73 fps         │ HTTP  │  ternary-bonsai-2-9b │
 │  ├─ bot loop: stuck flag, slow brain turns ───────────────────────┼──────▶│  gemma-4-26b-a4b-qat │
 │  │            fast loop (Laya on the Neural Engine)               │ key + │  (vision, thinking   │
 │  ├─ admin HTTP server :8787 (runs, operator chat, controls)      │ Tail- │   off)               │
 │  └─ writes runs/<id>/: frame.bin, events.jsonl, notebook.json …  │ scale └──────────────────────┘
 │ streamer child (python -m pimlo.streamer)                        │
 │  └─ reads frame.bin + events.jsonl → Cockpit 1080p30 → ffmpeg ───┼──▶ Twitch (RTMP)
 └─────────────────────────────────────────────────────────────────┘
```

**Two brains.**

- **Slow brain** (`slow_brain.py`): a vision LLM takes turns at the game: each turn it looks at the screen,
  thinks, and presses buttons. It is Bonsai 2 9B by default;
  Gemma 4 26B (`google/gemma-4-26b-a4b-qat`, chosen by the owner) handles turns when it is stuck twice
  in a row, and turns that carry a new operator message.
  - **Each turn gets:**
    - a gridded screenshot;
    - the operator's messages, if any;
    - its notebook;
    - its last 6 turns: thought, presses, what it expected, and whether the screen changed;
    - which memory bytes changed;
    - feedback on its last answer.
  - **It replies in JSON:**
    - a thought and up to 12 button presses;
    - `expect`, what it thinks will happen;
    - notebook operations;
    - memory it wants to read next time;
    - a `reply` when the operator has written.
  - **Timing:** about 5–7 s per turn with the 9B.
- **Fast brain** (`fast_loop.py`, `fast_brain.py`): Laya, a tiny on-device yes/no classifier
  (~5–30 ms). The slow brain hands it a *fast question* over memory bytes it has named
  (e.g. "Which button moves x toward 40?" with one option per button describing the state). Laya
  presses the best option many times a second and hands control back when unsure or when nothing
  changes. Laya cannot learn; all learning lives in the notebook.

**The notebook** (`notebook.py`) is the bot's only memory. The bot writes all of it; nothing is
seeded. It holds:
- beliefs, lessons and places (voted up/down, capped at 20 votes, deleted at 0);
- a goal;
- up to 8 saved press routines and up to 24 named memory bytes;
- the current fast question.

Its tools: `add`, `vote`, `forget`, `edit`, `merge`, `goal`, `routine`, `name`, `fast`.
- Re-adding something it already knows counts as a vote, unless the two differ by a button or a
  number.
- At most 2 new entries per turn.
- Capped at 6,000 characters: the 5 newest entries are protected, and after that the lowest-voted,
  least recently confirmed go first.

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
| `slow_brain.py` | builds a turn's prompt, calls the planner, parses the reply (never raises) |
| `planner_client.py` | OpenAI-compatible client for LM Studio with a hard total deadline |
| `fast_brain.py`, `fast_loop.py`, `laya_client.py` | fast questions, Laya calls, hand-back rules |
| `stuck.py` | trips on repeated presses / no change; escalates after 2 trips |
| `bot.py` | the orchestrator: turns, fast steps, events, snapshots, resume, admin commands |
| `framebus.py` | memory-mapped latest-frame file (seqlock) from bot to streamer |
| `overlay.py` | Cockpit renderer: follows events.jsonl + notebook.json, draws 1920×1080 |
| `streamer.py` | overlay + ffmpeg (VideoToolbox) → RTMP; restarts ffmpeg; exits if its parent dies |
| `admin.py` | LAN admin HTTP server: page in admin_static/, JSON endpoints, live /feed (video + audio) |
| `runs.py` | run store (`runs/<id>/`, current pointer, archive) and the game catalog found on disk |
| `history.py` | history archive: gzipped old event segments, hourly per-turn records (prompt, answer, lossless frame), 90-day retention; never raises |
| `replay.py` | CLI to look back at a turn: `python -m pimlo.replay <run_dir> --turn N \| --at TIME \| --list` |
| `service.py` | wires it all together; starts the current run; run switching (exit 4); streamer supervision; bot-liveness exit |
| `games/pokemon_red/` | integration files and observation-only labels (never shown to the model) |
| `experiments/` | the go/no-go experiments (see Results) |
| `probe.py` | measurement CLI |

## Setup (development, hyperion)

```bash
xcode-select --install          # once; stable-retro builds from source
uv sync                         # first build 3–6 min (all stable-retro cores except FBNeo/N64; tests off)
cp secrets.env.example ~/.config/pimlo/secrets.env && chmod 600 ~/.config/pimlo/secrets.env
# fill BONSAI_SERVER_API_KEY and TWITCH_STREAM_KEY (never commit them)
```

- `stable-retro` is built from a pinned source commit (the PyPI wheel has no Game Boy core).
- The ROM (Pokémon Red USA, SHA-1 `ea9bcae617fdf159b045185467ae58b2e4a48b9a`) lives at
  `~/.local/share/pimlo/roms/pokemon_red.gb`; it is never committed.
- Settings come from environment variables first, then `~/.config/pimlo/secrets.env`
  (`src/pimlo/config.py`): `PIMLO_PLANNER_URL`, `PIMLO_SLOW_MODEL`, `PIMLO_ESCALATION_MODEL`,
  `PIMLO_DATA_DIR`, `PIMLO_ROM_PATH`, `PIMLO_PLANNER_TIMEOUT_S`, `PIMLO_LAYA_BUNDLE`,
  `PIMLO_ADMIN_HOSTS`.

### Tests

```bash
uv run pytest -q                 # offline suite (~45 s)
uv run pytest -m rom             # needs the ROM
uv run pytest -m laya            # needs the Laya CoreML bundle
uv run pytest -m aspen           # needs LM Studio on aspen and the API key
```

`tests/test_streamer.py::test_killed_ffmpeg_is_restarted` and
`tests/test_service.py::test_advancing_frame_seq_does_not_exit` are timing-sensitive under full-suite
load; rerun them alone if they are the only failures.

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
  - `frame.bin` (latest frame, fixed 0.9 MB), `stream.jpg`, `turn.png` (overwritten),
  - `snapshot-*.state` (newest 3 kept, every 5 game-minutes, on shutdown and on a run switch),
  - `notebook.json` (saved after every turn that changes it), `models.json` (admin model overrides),
  - `events.jsonl` (rotates at 50 MB; the copy a rotation would delete is gzipped into the history archive first).
- Self-healing: the watchdog loop restarts the service; the service respawns a dead or stalled
  streamer (stall = no `stream.jpg` for 30 s); the service exits if the bot stops producing frames
  for 30 s (then the watchdog restarts it and it resumes from the newest snapshot).
- History archive: `$PIMLO_HISTORY_DIR/<run id>/` (`/Volumes/Data/pimlo/history` on apple, the
  external SSD): old event segments (forever) and one record per turn with the full prompt, raw
  answer and a lossless frame (hourly files, 90 days, ~19 MB/day). Archiving pauses while the drive
  is not mounted. Browse it with `uv run python -m pimlo.replay <run_dir> --turn N`.
- Optional (sudo, owner): `sudo pmset -a autorestart 1` so apple powers back on after a power cut.

### aspen (models)

LM Studio serves the models (token required). Setup and model notes: `deploy/aspen/README.md`.
Keep `ternary-bonsai-2-9b` and `google/gemma-4-26b-a4b-qat` loaded. A user LaunchAgent deletes LM Studio
server logs older than 7 days (they contain every screenshot as base64, ~100 MB/day).

### Remote models (frontier comparison)

A model role (slow or escalation) can use a remote OpenAI-compatible endpoint instead of LM Studio.
Choose it in the admin's Models card, the same way as a local model. pimlo finds a model's endpoint in
its profile in `src/pimlo/model_profiles/`, so a remote model needs a profile. Two keys make it remote:

- `provider`: `base_url` (the endpoint) and `api_key_env` (the name of the environment variable that holds the key);
- `price`: dollars per million tokens: `input_per_m`, `output_per_m`, and optionally `cached_input_per_m`.

Shipped examples, all through OpenRouter (`https://openrouter.ai/api/v1`). Prices are from
https://openrouter.ai/api/v1/models, read 2026-11-12:

| Model id | Input | Output | Cached input |
|---|---|---|---|
| `openai/gpt-6-luna` | $0.10 | $0.50 | $0.01 |
| `anthropic/claude-haiku-5.5` | $0.10 | $0.50 | $0.01 |
| `openai/gpt-6.1-terra` | $1.00 | $5.00 | $0.05 |

- **OpenRouter key on apple:** add `OPENROUTER_API_KEY=...` to `~/.config/pimlo/secrets.env` (mode 600;
  the names are in `secrets.env.example`). pimlo reads the key on every call, so no restart is needed.
  An environment variable with the same name wins over the file.
- **Direct OpenAI:** copy a profile, set `base_url` to `https://api.openai.com/v1`, `api_key_env` to
  `OPENAI_API_KEY`, and `model` (and the file name) to the id OpenAI uses.
- **Another model:** write a JSON profile named after the model id with `/` replaced by `__`
  (`openai/gpt-6-luna` is `openai__gpt-6-luna.json`). Copy an existing remote profile. Do not add `load`:
  remote models are never loaded or unloaded on aspen. `reasoning_off` and `reasoning_on` say how
  thinking is turned off and on.
- **Cost:** each turn's cost is the `usage.cost` that OpenRouter reports for its calls; a response
  without it is priced from the profile. Spend per UTC day and per run is kept in `<data_dir>/spend.json`
  (apple: `~/.local/share/pimlo/spend.json`). When today's spend reaches the daily cap (default $10,
  editable in the Models card) and a role uses a remote model, the run pauses (`budget_paused` event)
  and stays paused until someone resumes it. To carry on, raise the cap or wait for the next UTC day,
  then resume. A turn already running when the cap is reached still finishes, so spend can pass the cap
  by the cost of that turn. A call that fails before the provider reports usage (a timeout, a dropped
  stream, or a turn cut short by a restart) is not counted at all, so the provider's own dashboard is the
  authority. If only the escalation model is remote, the whole run still pauses.

### Admin page

- **Operator chat:** message pimlo at any time, like steering Claude Code.
  - Each message reaches it on its next turn; that turn uses the escalation model and must reply.
  - The latest instruction stays at the top of every prompt until you send another.
  - The conversation is shown on stream, and stored per run in `runs/<id>/operator.jsonl`.
  - Undelivered messages survive restarts.
- **Runs:**
  - Create a run for any playable game, switch, rename or archive.
  - A run is a game plus its saves, notebook, events, chat and model choices.
  - Switching saves a snapshot and restarts into the chosen run, about 25–35 s off air; switching
    back resumes exactly where it was.
  - Drop a ROM into `~/.local/share/pimlo/roms` to make its game playable. A game is playable when
    stable-retro has an integration for it (pimlo's `src/pimlo/games/`, then stable-retro's bundled
    data) and this build has a core for its console: Game Boy/Color, NES, SNES, Genesis/Master
    System/Game Gear, 32X, GBA, Atari 2600, PC Engine, Saturn and DS. An integration can be data only
    (`rom.sha` plus the JSON files, no code); a ROM no integration matches gets one generated in
    `<data_dir>/integrations/`.
- **Controls:**
  - live game and stream preview, and status JSON;
  - Pause / Resume / Take a turn now / Restart stream / Reset emulator (reset isn't supported yet; see
    Known issues);
  - model hot-swap per role: it lists the vision models LM Studio reports and persists the choice in
    `models.json`;
  - the notebook and the last 50 events.

## Results so far

| Experiment | Question | Verdict |
|---|---|---|
| Plan 2a Exp 1/1b | Can Bonsai name RAM bytes from recorded play? | No |
| Plan 2a Exp 2 | Can Bonsai write good Laya questions? | No (6–9/20 vs 19/20 hand-built) |
| Plan 2a Exp 3 | 9B navigation from screenshots vs random | No (12–27 vs 43–51 tiles) |
| Exp 4 (fast vision, prompt v1/v2) | Screenshot → button in ≤ 0.5 s, better than random? | Fast enough (2B 0.16 s, Qwen3.6-35B-A3B 0.33 s), never better than random (best 26 vs 32–37) |
| Exp 5 (steered fast vision) | Same, with the slow brain setting a goal | No (Qwen3.6 33 vs 35 tiles; steering hurt the 2B) |
| MVP live run | Does the whole system run unattended? | Yes: ~3–5 s turns, 0 failures, self-heals, survives reboot |
| Memory tools (Plan 4) | Do better notebook tools stop repeated mistakes? | Tools work: errors back to baseline, 44/100 re-adds become votes, looping stopped; the 9B still holds superstitions |
| Operator chat | Does steering improve play? | It fixes the objective (goal, talking to people), not navigation: the 9B can't execute directions and claims false success |

Details in `docs/measurements/`. Thinking must be off for Bonsai (`reasoning_effort: "none"`);
with it on, the 27B took 20+ minutes per call.

## Known issues and next steps

The living tracker is `tasks/todo.md`. Highlights:

- **The 9B is the bottleneck.**
  - **Screen reading and spatial reasoning:** it misreads screens (fence posts seen as "cabinets"),
    can't follow directions it accepts, and claims progress it didn't make.
  - **Next experiment:** hot-swap the slow brain to the 27B or Qwen3.6-35B-A3B and repeat the
    operator-chat measurement.
- **Laya is still idle on stream.** A hex-address bug (`C0F3` without `0x` was rejected) blocked
  every memory read and `name` op until it was fixed. The bot has not yet named a byte since then.
- **No console reset:** stable-retro exposes none that keeps the battery save. Options:
  power-cycle with save carry-over, or add `retro_reset` to the binding.
- **Empty-frame streamer crash:** guarded at three layers; root cause never reproduced.
- Game audio: the stream carries the game's sound from `runs/<id>/audio.bin`; if that file is
  absent the stream falls back to silence.
- Polish: collapse repeated fast entries in the overlay's action log, admin page and overlay had
  no design-review round.

## Repository map

- `src/pimlo/` — product code; `src/pimlo/experiments/` — experiments; `src/pimlo/games/` — per-game data.
- `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` — the binding design spec.
- `docs/superpowers/plans/` — implementation plans (1, 2a, 2b, 3, 4).
- `docs/measurements/` — every measurement and experiment result.
- `deploy/apple/`, `deploy/aspen/` — runtime and model-host setup.
- `tasks/todo.md` (tracker), `tasks/lessons.md` (mistakes not to repeat).
- `reports/`, `research_notes/` — background research on LLM agents playing Pokémon.
