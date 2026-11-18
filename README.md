# pimlo

pimlo is an AI that plays emulated games by itself and streams it to Twitch. Nobody tells it how
the game works: it watches the screen, reads raw memory if it wants, keeps its own notebook of what
it has learned, and presses buttons. It is built to play any game loaded into the emulator, on any
console whose core is in the stable-retro build, with any model. So far it has played Pokémon Red
(Game Boy) and Phantasy Star II (Genesis).

- **Live:** Twitch, from the Mac mini `apple`, with an overlay showing the game, pimlo's latest
  turn, its progress and a strip of screens it has discovered.
- **Admin page (LAN):** http://apple.local.example.com:8787 (see [Admin page](#admin-page)).
- **Agents working here:** read [AGENTS.md](AGENTS.md) first; it has the binding owner rules,
  the events contract, the run settings and the traps.

## How it works

```
                  apple (M4, runs everything but the LLMs)                         aspen (M5 Pro)
 ┌─────────────────────────────────────────────────────────────────┐       ┌──────────────────────┐
 │ service process (python -m pimlo.service)                        │       │ LM Studio :1234      │
 │  ├─ game thread: stable-retro, the game console's core           │ HTTP  │  slow: ornith-1.5-   │
 │  ├─ bot loop: stuck flag, slow brain turns ───────────────────────┼──────▶│   35b-a3b            │
 │  │            fast loop (Laya on the Neural Engine)               │ key + │  escalation: gemma-  │
 │  ├─ admin HTTP server :8787 (runs, operator chat, controls)      │ Tail- │   4-26b-a4b-qat      │
 │  └─ writes runs/<id>/: frame.bin, events.jsonl, notebook.json …  │ scale └──────────────────────┘
 │ streamer child (python -m pimlo.streamer)                        │   (or a remote model via
 │  └─ reads frame.bin + events.jsonl → overlay 1080p30 → ffmpeg ───┼──▶ Twitch (RTMP)   OpenRouter)
 └─────────────────────────────────────────────────────────────────┘
```

**Two brains.**

- **Slow brain** (`slow_brain.py`): a vision LLM takes turns at the game: each turn it looks at the
  screen, thinks, and presses buttons. The slow model plays most turns; the escalation model takes
  turns when the bot is stuck twice in a row and every turn that carries a new operator message.
  Which model fills each role is chosen in the admin (code defaults: `ternary-bonsai-2-9b` and
  `google/gemma-4-26b-a4b-qat`; current practice: Ornith `ornith-1.5-35b-a3b` as the slow model).
  - **Each turn gets:**
    - a gridded screenshot (optionally with the previous turn's screen next to it);
    - the operator's messages, if any;
    - its notebook;
    - its last 6 turns: thought, presses, what it expected, and whether the screen changed;
    - whether this screen is new or how often it was seen, and what each set of presses did here before;
    - which memory bytes changed, and the memory it asked to read;
    - the stuck and stale-goal lines when they apply, and game facts if switched on;
    - feedback on its last answer.
  - **It replies in JSON:**
    - a thought and up to 12 button presses (a press may repeat until the screen stops changing);
    - `expect`, what it thinks will happen;
    - notebook operations;
    - memory it wants to read next time;
    - a `reply` when the operator has written.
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

Its tools: `add`, `vote`, `forget`, `edit`, `merge`, `goal`, `routine`, `name`, `fast`, `clear_fast`.
At most 2 new entries per turn; a near-duplicate or same-topic add is refused (edit the entry
instead); capped at 6,000 characters. The rules behind these limits are in AGENTS.md.

**The player brief** (`brief.py`) is the system prompt: game-agnostic interface documentation — the
goal (beat the game), the controls format with the loaded console's buttons and timings, every
notebook operation with an example, memory reads, and the rules (name is "pimlo", save often, no
do-overs). It never names a game or console.

**Generic aids** (owner-approved list: AGENTS.md rule 6): stuck flag (`stuck.py`), grid on
screenshots and screen-changed signal (`screen.py`), screen memory (`screens.py`), per-screen action
memory (`affordances.py`), memory diffs (`memory.py`), press counts, repeat presses, and switchable
experiments per run (movement summary, press outcomes, before/after pictures, thinking, review turns,
game facts). Nothing game-specific reaches the model; `tests/test_no_game_knowledge.py` guards it.

### Modules (`src/pimlo/`)

| Module | Role |
|---|---|
| `emulator.py`, `platform.py` | stable-retro adapter (read-only memory, snapshot/restore); the loaded core's buttons, fps, screen size, readable memory and timings |
| `emulator_service.py`, `libretro/` | the emulator service (run setting `emulator_service`, off): a libretro core in a supervised worker process, restarted and resumed if it dies or hangs; `ServiceEmulator` has `RetroEmulator`'s interface; `emulator.CORES` says which core runs each console |
| `mcp_emulator.py` | MCP server over the emulator service, so other agents can play (optional extra `mcp`) |
| `runtime.py`, `buttons.py` | `GameLoop`: the only code touching the emulator, on its own thread (press queue, repeats, press outcomes); `Press` validation |
| `screen.py`, `screens.py`, `memory.py`, `motion.py` | gridded screenshot and changed check; screen fingerprints; RAM diff; view movement |
| `notebook.py`, `affordances.py`, `stuck.py` | the bot's notebook; per-screen action memory; stuck detection |
| `brief.py`, `prompts.py`, `game_facts.py` | the player brief; prompt registry with overrides; the Game facts block |
| `slow_brain.py`, `planner_client.py`, `model_profiles/`, `lmstudio.py`, `spend.py` | turn prompt, reply schema and parsing (never raises); OpenAI-compatible client with a hard deadline; per-model profiles; LM Studio loading; remote spend and daily cap |
| `fast_brain.py`, `fast_loop.py`, `laya_client.py` | fast questions, Laya calls, hand-back rules |
| `bot.py` | the orchestrator: turns, fast steps, events, snapshots, resume, admin commands |
| `framebus.py`, `audiobus.py`, `overlay.py`, `journey.py`, `streamer.py` | latest frame and audio to the streamer; overlay drawing; journey thumbnails; ffmpeg → RTMP |
| `admin.py`, `admin_static/` | LAN admin HTTP server and page |
| `runs.py`, `run_settings.py`, `progress.py`, `history.py` | run store and game catalog (incl. generated integrations); per-run switches; progress collector; history archive |
| `service.py`, `config.py` | wires it together; settings from env and secrets file |
| `replay.py`, `benchmark.py`, `probe.py`, `discovery.py` | look back at a turn; compare runs; speed/latency probe; one predicted experiment |
| `games/pokemon_red/` | integration, observation-only labels and the facts probe (imported only by `probe.py` and `experiments/`, never by the bot) |
| `experiments/` | the early go/no-go experiments (see Results) |

## Setup (development, hyperion)

```bash
xcode-select --install          # once; stable-retro builds from source
uv sync                         # first build 3–6 min (all stable-retro cores except FBNeo/N64; tests off)
cp secrets.env.example ~/.config/pimlo/secrets.env && chmod 600 ~/.config/pimlo/secrets.env
# fill the keys you need (never commit them)
```

- `stable-retro` is built from a pinned source commit (`pyproject.toml`; the PyPI wheel has no Game
  Boy core).
- ROMs live in `~/.local/share/pimlo/roms/` and are never committed. A ROM is playable when its
  console has a core here; it is matched to an integration by SHA-1, or gets a generated one. The
  default game is Pokémon Red USA (`pokemon_red.gb`, SHA-1 `ea9bcae617fdf159b045185467ae58b2e4a48b9a`).
- Secrets (`secrets.env`): `BONSAI_SERVER_API_KEY` (LM Studio's API token on aspen),
  `TWITCH_STREAM_KEY`, for remote models `OPENROUTER_API_KEY` / `OPENAI_API_KEY`, and on aspen
  `NTFY_ACCESS_TOKEN` (memory alerts).
- Settings come from environment variables first, then `~/.config/pimlo/secrets.env`
  (`src/pimlo/config.py`): `PIMLO_DATA_DIR`, `PIMLO_GAME`, `PIMLO_ROM_PATH`, `PIMLO_PLANNER_URL`,
  `PIMLO_SLOW_MODEL`, `PIMLO_ESCALATION_MODEL`, `PIMLO_PLANNER_TIMEOUT_S`, `PIMLO_LAYA_BUNDLE`,
  `PIMLO_ADMIN_HOSTS`, `PIMLO_HISTORY_DIR`, `PIMLO_LMSTUDIO_UNLOAD_UNKNOWN`.

### Tests

```bash
uv run pytest -q                 # offline suite (~3 min)
uv run pytest -m rom             # needs the ROM
uv run pytest -m laya            # needs the Laya CoreML bundle
uv run pytest -m aspen           # needs LM Studio on aspen and the API key
uv run --extra mcp pytest tests/test_mcp_emulator.py   # MCP round trip (skipped without the extra)
```

`tests/test_streamer.py::test_killed_ffmpeg_is_restarted`,
`tests/test_service.py::test_advancing_frame_seq_does_not_exit` and
`tests/test_bot.py::test_idle_memory_pairs_turn_start_with_a_later_memory` are timing-sensitive
under full-suite load; rerun them alone if they are the only failures.

### Running

```bash
uv run python -m pimlo.service --fast --no-stream --minutes 2   # quick local run, no Twitch
uv run python -m pimlo.service                                   # full: bot + admin + Twitch stream
uv run python -m pimlo.streamer --run-dir D --out out.flv --encoder libx264 --seconds 10
uv run python -m pimlo.probe                                     # speed/latency measurements
uv run python -m pimlo.replay <run_dir> --turn N                 # what pimlo saw, thought and did
uv run python -m pimlo.benchmark report RUN_DIR...               # compare runs side by side
uv sync --extra mcp && uv run --extra mcp python -m pimlo.mcp_emulator --roms DIR --saves DIR   # let another agent play
```

Service flags: `--minutes N`, `--fast` (faster than real time), `--no-laya`, `--no-stream`,
`--port 8787`, `--run-dir D`, `--encoder h264_videotoolbox|libx264`.

## Operations

### apple (runtime)

pimlo runs as a **user LaunchAgent** `com.bcraig.pimlo.agent` (`deploy/apple/README.md`). apple
auto-logs-in `bcraig` (FileVault off), so it survives reboots without sudo (off air ~70 s, resumed
from the snapshot taken at shutdown).

```bash
cd ~/code/pimlo && git pull && launchctl kickstart -k gui/$(id -u)/com.bcraig.pimlo.agent   # deploy
launchctl bootout gui/$(id -u)/com.bcraig.pimlo.agent                                     # stop
```

- **aspen is reached over Tailscale** (`PIMLO_PLANNER_URL=http://100.64.0.1:1234` in the plist):
  macOS Local Network privacy blocks launchd-started Homebrew Python from aspen's LAN address. The
  plist also sets `PIMLO_ADMIN_HOSTS` and `PIMLO_HISTORY_DIR`; the models come from the admin.
- Logs: `~/.local/share/pimlo/service.log`, `launchd.log`, `runs/<id>/streamer.log`.
- Runs: `~/.local/share/pimlo/runs/<id>/`, one folder per run; `runs/current` names the playing run,
  and archived runs move to `runs/.archive/`. Each run folder holds:
  - `run.json` (id, name, game, created), `settings.json` (run switches), `models.json` (admin
    model choices), `paused` (present while paused);
  - `frame.bin`, `audio.bin`, `stream.jpg`, `turn.png`, `last_prompt.json` (overwritten);
  - `snapshot-*.state` (newest 3, every 5 game-minutes, on shutdown and on a run switch);
  - `notebook.json`, `screens.json`, `affordances.json`, `operator.jsonl`, `progress.json(l)`,
    `journey/`;
  - `events.jsonl` (rotates at 50 MB; the segment a rotation closes goes to the history archive).
- Data-dir files outside runs: `spend.json` (remote spend and cap), `lmstudio_loaded.json` (models
  pimlo loaded), `prompts/` (prompt overrides), `integrations/` (generated integrations), `roms/`.
- Self-healing: the watchdog loop restarts the service; the service respawns a dead or stalled
  streamer (stall = no fresh `stream.jpg` for 30 s); the service exits if the bot stops producing
  frames for 30 s (the watchdog restarts it and it resumes from the newest snapshot). A pause survives
  restarts.
- History archive: `$PIMLO_HISTORY_DIR/<run id>/` (`/Volumes/Data/pimlo/history` on apple, the
  external SSD): old event segments (forever) and one record per turn with the full prompt, raw
  answer and a lossless frame (hourly files, 90 days). Archiving pauses while the drive is not
  mounted. Browse it with `pimlo.replay`.
- Optional (sudo, owner): `sudo pmset -a autorestart 1` so apple powers back on after a power cut.

### aspen (models)

LM Studio serves the local models (token required); setup and per-model notes are in
`deploy/aspen/README.md`.
- pimlo loads each role's model itself at startup and on a switch, with the context length from its
  profile, and unloads models it loaded that no role uses (`src/pimlo/lmstudio.py`).
- Full GPU offload comes from per-model default config files on aspen, because the load API cannot
  set it; the context length pimlo loads with comes from the profile.
- A user LaunchAgent deletes LM Studio server logs older than 7 days (they contain every screenshot,
  ~100 MB/day).
- `aspen-memwatch.sh` alerts on memory pressure and swap through ntfy. Its token (`NTFY_ACCESS_TOKEN` in
  `secrets.env`) is not resolved yet: posts currently get HTTP 401.

### Remote models (frontier comparison)

A model role (slow or escalation) can use a remote OpenAI-compatible endpoint instead of LM Studio.
Choose it in the admin's Models card, the same way as a local model. A remote model needs a profile
in `src/pimlo/model_profiles/` with two keys:

- `provider`: the id of a provider file in `src/pimlo/model_profiles/providers/` (its endpoint and key name; see [Adding a provider](#adding-a-provider));
- `price`: dollars per million tokens: `input_per_m`, `output_per_m`, and optionally `cached_input_per_m`.

Optional: `strict_schema` (strict JSON schema, needed by OpenAI), `system_cache_control` (prompt
caching on Anthropic models), and `reasoning_off` / `reasoning_on` (how thinking is turned off and on).

Shipped examples, all through OpenRouter (`https://openrouter.ai/api/v1`), prices from
https://openrouter.ai/api/v1/models, read 2026-11-12:

| Model id | Input | Output | Cached input | Status |
|---|---|---|---|---|
| `anthropic/claude-haiku-5.5` | $0.10 | $0.50 | $0.01 | works |
| `openai/gpt-6-luna` | $0.125 (cache write) | $0.50 | $0.01 | not working yet: replies not reliably valid |
| `openai/gpt-6.1-terra` | $1.00 | $5.00 | $0.05 | |

- **OpenRouter key on apple:** `OPENROUTER_API_KEY` in `~/.config/pimlo/secrets.env` (mode 600).
  pimlo reads the key on every call, so no restart is needed. An environment variable with the same
  name wins over the file.
- **Direct OpenAI:** add a provider file `providers/openai.json` (`base_url` `https://api.openai.com/v1`,
  `secret_env` `OPENAI_API_KEY`), then copy a profile, set its `provider` to `openai`, and set `model`
  (and the file name) to the id OpenAI uses.
- **Another model:** write a JSON profile named after the model id with `/` replaced by `__`
  (`openai/gpt-6-luna` is `openai__gpt-6-luna.json`). Do not add `load`: remote models are never
  loaded or unloaded on aspen.
- **Cost:** each turn's cost is the `usage.cost` the provider reports, else it is priced from the
  profile. Spend per UTC day and per run is kept in `<data_dir>/spend.json`. When today's spend
  reaches the daily cap (default $10, editable in the Models card) and either role uses a remote model,
  the run pauses (`budget_paused` event) until someone resumes it: raise the cap or wait for the next
  UTC day, then resume. Calls that fail before usage is reported are not counted, so the provider's
  dashboard is the authority.

### Adding a provider

A provider is a file `src/pimlo/model_profiles/providers/<id>.json` with these keys:

- `label`: the group name the admin's model picker shows its models under.
- `base_url`: an OpenAI-compatible endpoint, ending before `/chat/completions` (for example `https://host/v1`).
- `secret_env`: the name of the key in `~/.config/pimlo/secrets.env`, never the value.
- `auth`: `"bearer"` (default, sends `Authorization: Bearer <secret>`) or `"basic"` (the secret holds `user:password`).
- `price`: optional dollars per million tokens (`input_per_m`, `output_per_m`).
- `list_models`: `true` (needs a `price`) makes every model the provider's GET /models lists selectable as
  `<id>/<model>`. `exclude` rules (`{"field": "<dotted path>", "equals": ...}` or `"contains": ...`) drop
  embedding, speech or alias entries.

A profile `<id>__<model>.json` stays optional, for sampling or thinking overrides. A provider without
`list_models` needs one profile per model with `"provider": "<id>"`, as the OpenRouter ones do.

### Admin page

No login: requests are refused (403) unless the Host is an IP address, localhost, the machine's own
name (and name.local), or a name in `PIMLO_ADMIN_HOSTS` (comma-separated). This blocks DNS-rebinding
pages; POSTs must also be same-origin JSON. Pages:

- **Live:** game video at the game's frame rate with its sound (muted by default), an on-air
  preview, progress, recent turns, and the **Models** card: model per role (hot-swapped, saved in
  `models.json`), what LM Studio has loaded, today's remote spend and the daily cap. Controls: Pause /
  Resume / Take a turn now; Restart stream and Reset emulator in the ⋯ menu (reset is not supported
  yet: see Known issues).
- **Steer:** operator chat. Each message reaches pimlo on its next turn, which uses the escalation
  model and must reply; after a message is delivered, the latest instruction and the earlier
  conversation stay in the next 50 prompts, then both leave the prompt (a newer message starts a new
  count). The conversation is shown on stream, stored in `runs/<id>/operator.jsonl`, and undelivered
  messages survive restarts.
- **Notebook**, **Experiment** (the run switches; AGENTS.md lists them), **Runs**, and under "more":
  **Prompts** (edit any prompt text), **Events**, **Progress**.
- **Runs:** create a run for any playable game, switch, rename or archive. A run is a game plus its
  saves, notebook, events, chat, settings and model choices. Switching saves a snapshot and restarts
  into the chosen run, about 25–35 s off air; switching back resumes exactly where it was. Drop a ROM
  into `~/.local/share/pimlo/roms` and press Rescan to make its game playable.

## Results so far

| Experiment | Question | Verdict |
|---|---|---|
| Plan 2a Exp 1/1b | Can Bonsai name RAM bytes from recorded play? | No |
| Plan 2a Exp 2 | Can Bonsai write good Laya questions? | No (6–9/20 vs 19/20 hand-built) |
| Plan 2a Exp 3 | 9B navigation from screenshots vs random | No (12–27 vs 43–51 tiles) |
| Exp 4 (fast vision, prompt v1/v2) | Screenshot → button in ≤ 0.5 s, better than random? | Fast enough (2B 0.16 s, Qwen3.6-35B-A3B 0.33 s), never better than random (best 26 vs 32–37) |
| Exp 5 (steered fast vision) | Same, with the slow brain setting a goal | No (Qwen3.6 33 vs 35 tiles; steering hurt the 2B) |
| MVP live run | Does the whole system run unattended? | Yes: ~3–5 s turns, 0 failures, self-heals, survives reboot |
| Memory tools (Plan 4) | Do better notebook tools stop repeated mistakes? | Tools work: errors back to baseline, looping stopped; the 9B still holds superstitions |
| Operator chat | Does steering improve play? | It fixes the objective (goal, talking to people), not navigation: the 9B can't execute directions and claims false success |
| Phantasy Star II bench | Qwen3.8-27B as escalation? | No: about 5x slower than Ornith and no better (`2026-11-ps2-bench.md`) |
| Press outcomes A/B | Do per-press "changed" marks help? | No visible effect on play (`2026-11-press-outcomes-bench.md`) |
| Frontier smoke | Do remote models return valid turns? | Haiku 5.5 yes; GPT-6 Luna not yet (`2026-11-frontier-fixes.md`) |

Details in `docs/measurements/`.

## Known issues and next steps

The living tracker is `tasks/todo.md`. Highlights:

- **The models are the bottleneck:** small local models misread screens, can't follow directions
  they accept, and claim progress they didn't make. The sight-first switches (`thinking`,
  `before_after`, `reflect`) await a real benchmark (`docs/measurements/2026-11-sight-first.md`).
- **No console reset:** stable-retro exposes none that keeps the battery save. Options:
  power-cycle with save carry-over, or add `retro_reset` to the binding.
- **Emulator hang holding the GIL** defeats the in-process watchdog (issue #10).
- **Empty-frame streamer crash:** guarded at three layers; root cause never reproduced.
- **aspen memwatch** has no working ntfy token yet (HTTP 401).

## Repository map

- `src/pimlo/` — product code; `src/pimlo/experiments/` — experiments; `src/pimlo/games/` — per-game data.
- `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` — the binding design spec.
- `docs/superpowers/plans/` — implementation plans.
- `docs/measurements/` — every measurement and experiment result.
- `deploy/apple/`, `deploy/aspen/` — runtime and model-host setup.
- `docs/proposals/self-improvement-loop.md` — the benchmark loop; `uv run python -m pimlo.benchmark status` shows its queue.
- `tasks/todo.md` (tracker), `tasks/lessons.md` (mistakes not to repeat).
- `reports/`, `research_notes/` — background research on LLM agents playing Pokémon.
