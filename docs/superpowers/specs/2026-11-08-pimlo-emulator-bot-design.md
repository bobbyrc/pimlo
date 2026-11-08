# pimlo — an emulator-playing bot that streams to Twitch

Status: design, awaiting approval · 2026-11-08

## Intent

pimlo is a bot that plays retro console games on an emulator, unattended, around the clock, and
streams to Twitch. The point of the stream is to watch the bot think: viewers see the game plus a
live view of two models at work — a fast local decision model (Laya) making frequent small choices,
and a slower local reasoning model (Bonsai 2) deciding what to do next — along with the technical
details that make that interesting (latency, tokens/s, what the planner was shown, what the bot
reads from game memory).

The first game is Pokémon Red/Blue. More games and consoles follow, so the core must not be
Pokémon-specific.

## Goals (v1)

- Plays Pokémon Red on the emulator with no human input, at normal game speed.
- **Starts a new game.** The bot plays the intro itself, and the planner chooses the starter on
  stream (owner's decision). "Beat Brock" is measured from this fresh start.
- **Player name is always "pimlo"** in any game that asks for one (owner's decision).
- Streams to Twitch continuously, with the "Cockpit" overlay described below.
- **Success:** runs unattended for 24 hours on Twitch without being touched and makes real progress:
  at minimum, beats Brock (first gym).
- After Brock it keeps playing as far as its goal vocabulary and routines allow. v1 builds the
  vocabulary and routines needed through Pewter City; the knowledge notes outline the whole game.
  Extending routines to later mechanics (HMs, Surf, the Bike) is post-v1. *My call.*
- Survives a process crash or Mac reboot by resuming where it was, without anyone intervening.
- Saves the game in-game periodically, like a human player, so a console reset picks up from the
  last in-game save (owner's decision).
- Has an admin web UI the owner uses to watch, tweak and repair the bot (section 8).
- The core (emulator access, fast layer, planner, overlay, streaming) knows nothing about Pokémon;
  everything game-specific lives in one per-game folder.

## Non-goals (v1)

- Any game other than Pokémon Red (the architecture allows them; v1 does not build them).
- N64 and PlayStation (not supported by the chosen emulator on macOS; accepted).
- Twitch chat interaction (viewers influencing the bot). *My call; can be added later.*
- Training or fine-tuning any model.
- Cloud model APIs. Both models run locally.

## Anti-goals (a failure even if it "works")

- **No rewinds.** The bot lives with the consequences: losses, blackouts and bad routes stand. Save
  states are never loaded to undo a decision, and never because the bot is stuck or lost: being
  stuck is handled by re-planning (stuck meter). A snapshot is loaded only after the process,
  emulator or Mac has failed and restarted. *My call.*
- **No cheating.** Game memory is read-only. The bot never writes RAM (no editing HP, items, money,
  position).
- **No frozen stream.** If the planner is slow or unreachable, the game and stream keep going.
- **No babysitting.** If it needs a human to restart or unstick it during the 24 hours, v1 has failed.

## Constraints

### Machines

| Host | Hardware | Role |
|---|---|---|
| **apple** | Apple M4, 16 GB, macOS 27.2 | Runs the bot: emulator, fast layer, Laya, overlay, stream encoder |
| **aspen** | Apple M5 Pro, 64 GB, macOS 27.2 | Runs Bonsai 2 and nothing else, so its performance doesn't dip |

- apple already sits at ~63% memory use from other workloads; the bot must fit in what is left.
  Measure memory on apple early.
- apple → aspen is the home LAN (aspen on Wi-Fi with strong signal). The Bonsai endpoint must listen
  on the LAN only, never be exposed to the internet.
- Host health is visible in the existing Beszel hub (http://sequoia.local.example.com:8090).

### Software

- **Laya-CoreML** (`pip install laya-coreml`, Apache-2.0): requires Apple Silicon, macOS 15+, Python
  3.11–3.13. Text-only, answers `choice` / `score` / `noul` (yes/no) questions with calibrated
  probabilities. The Neural Engine bundles (`laya-multilingual-coreml-ane`, `-ane-w8`) are ~5 ms per
  decision but limited to **96 tokens total** (question + options + state). The CPU/GPU bundles allow
  512–1,024 tokens and are slower.
- **stable-retro** (Farama, `pip install stable-retro`, Python 3.11–3.14): wraps libretro cores;
  supports Game Boy/Color, GBA, NES, SNES, Genesis, and more on Apple Silicon. Per-game integration
  files name RAM variables. It ships an *experimental* Pokémon Red integration. Its macOS install has
  separate Apple Silicon build instructions; the install is unproven on apple.
- **Bonsai 2 27B** (PrismML, Apache-2.0): ternary-compressed Qwen3.8 27B, multimodal (accepts
  images), ~6–9 GB. Smaller 2B/4B/9B variants exist.
- **Language:** Python 3.12 (inside both libraries' supported range). *My call: Laya and
  stable-retro are Python-only.*
- **ROM:** supplied by the owner; never committed to the repository. stable-retro only accepts a ROM
  whose hash matches its integration (the No-Intro dump of Pokémon Red, USA). If the experimental
  integration's RAM variables are unusable, write our own RAM map from the community disassembly's
  symbol file (pret/pokered) rather than switching emulators. *My call.*
- **Secrets:** `~/.config/pimlo/secrets.env` (mode 600, `KEY=value`), read after the environment.
  Keys: `TWITCH_STREAM_KEY`. Commit a `secrets.env.example` with names only.

## Architecture

```
                         apple                                          aspen
┌──────────────────────────────────────────────────────────┐   ┌─────────────────┐
│  Emulator adapter (stable-retro)                         │   │  Bonsai 2 27B   │
│    frames ─┬────────────────────────────► Overlay ──► ffmpeg ──► Twitch (RTMP) │
│    RAM ────┤                                ▲            │   │  (HTTP, LAN)    │
│            ▼                                │ metrics    │   └───────▲─────────┘
│  Game module (pokemon_red/)                 │            │           │
│    facts ──► Fast layer ──► buttons ─► adapter           │           │
│              (routines + Laya)                           │           │
│    facts + screenshot ──► Planner client ────────────────┼───────────┘
│                          (goal) ──► Fast layer           │
│  Supervisor: launchd, crash-resume snapshots             │
└──────────────────────────────────────────────────────────┘
```

### 1. Emulator adapter (generic)

The only code that talks to stable-retro. Contract the rest of the bot uses:

- load a game (ROM + integration), advance one frame with a set of held buttons, get the current
  frame (RGB array) and audio samples;
- read named RAM variables (from the game's integration file), read-only;
- write and load a snapshot, **used only by the supervisor for crash recovery**.

A second emulator (e.g. RetroArch or BizHawk) would be a second adapter behind the same contract.

### 2. Game module (one folder per game; `pokemon_red/` first)

Everything game-specific:

- **RAM map:** the stable-retro integration (extend the experimental Pokémon Red one with whatever
  variables are missing: map id, x/y, facing, party species/level/HP/moves, battle state, menu/text
  state, badges, money, bag).
- **Facts:** turns RAM into a structured facts dict (location, party, battle, menu state, badges) and
  short text renderings of it for Laya questions (each must fit Laya's 96-token budget, question and
  options included).
- **Goal vocabulary:** the small, fixed set of goal types the planner may choose from, each one
  executable by a routine. For Pokémon Red, at least: go to a map/coordinate, grind in an area until
  a level, heal at a Pokémon Center, fight a trainer/gym leader, buy items, talk to / interact with a
  tile. The planner picks a goal type plus arguments; it never emits raw button presses.
- **In-game saving:** a routine that saves through the game's own menu. The fast layer runs it on
  its own, not the planner: every ~15 minutes of play and after milestones (badge, new town, new
  Pokémon), only when it is safe (not in battle or mid-dialogue). *Cadence is my call.* A
  boot routine handles the title screen: "Continue" if a save exists, otherwise start a new game.
- **Routines:** deterministic code that carries out a goal: pathfinding over the map's walkable tiles,
  advancing text boxes, navigating menus, running a battle turn by turn (asking Laya the fuzzy
  questions).
- **Knowledge notes:** a short, hand-written outline of the game (route order, gym types, key items
  and where they are), included in planner prompts so a 27B model doesn't have to rediscover the
  whole game.
- **Progress signals:** what counts as progress (new map entered, new tile visited, level gained,
  badge earned, key item obtained). They drive the stuck meter.

### 3. Fast layer (generic, driven by the game module)

- Runs the current goal's routine every frame at normal game speed.
- Uses **plain code** for mechanical work (walking a path, mashing through text) and **Laya** for
  frequent fuzzy choices (which move, switch or not, run or fight, heal now or press on, which item).
- Every Laya call is recorded for the overlay: question, options, probabilities, latency, prompt fill
  out of 96 tokens, confidence.
- Low-confidence answers (Laya's `min_confidence` gate) fall back to a safe default defined by the
  routine, never stall.

### 4. Planner client (generic)

- Calls Bonsai 2 on aspen over HTTP with: the knowledge notes, the facts, recent history (last goals
  and outcomes), the goal vocabulary, and **one current screenshot** (a few KB; network cost is
  negligible next to model time).
- Returns a structured response: one goal (type + arguments) plus a short plain-language reasoning
  string for the overlay. Invalid or unparseable responses are discarded and the last goal continues.
- **When it is called:** on a timer (starting point ~60 s, tuned once aspen's speed is measured), on
  a milestone (goal completed, battle ended, map changed), or early when the stuck meter fills.
- **Failure handling:** request timeout; on timeout, error or aspen being down, the fast layer keeps
  executing the last goal; retries back off. The stream never waits on the planner.
- Every call is recorded for the overlay: goal, reasoning, the screenshot sent, thinking time,
  tokens/s, prompt tokens, LAN round-trip time.

### 5. Stuck meter

A 0–1 value that rises while no progress signal fires and resets on progress. Crossing a threshold
triggers an early re-plan with extra context ("you have made no progress for N minutes doing X").
Shown on the overlay.

### 6. Overlay and streaming

- Renders a 1920×1080 frame at the game's frame rate: the game frame scaled up with nearest-neighbour
  (crisp pixels), plus the Cockpit panels (below), from the latest metrics.
- Pipes frames and game audio to `ffmpeg` using the Mac's hardware H.264 encoder (VideoToolbox) and
  pushes RTMP to Twitch with `TWITCH_STREAM_KEY`.
- The game runs at normal speed (~60 fps) because it is being watched. The emulator loop owns the
  frame clock; overlay rendering and encoding must never block it (run them in a separate process,
  fed the latest frame and metrics). Laya calls happen only when a routine needs a decision, usually
  while the game is waiting for input, so ~5 ms fits inside a frame. Planner calls are always
  asynchronous. *My call.*
- The stream always carries an audio track: game audio if stable-retro exposes it cleanly, otherwise
  silence (Twitch handles video-only streams poorly). *My call.*

### 7. Supervisor and crash recovery

- Runs as a `launchd` service on apple, restarted automatically on exit or reboot.
- Writes a snapshot every few minutes (and on clean shutdown); on start, resumes from the newest
  snapshot. Snapshots are for resuming only, never for undoing a decision (see anti-goals).
- Restarts ffmpeg if the Twitch connection drops, without restarting the game.
- Logs to a file; exposes enough health information to tell a stalled bot from a running one
  (last frame time, last planner response time).

### 8. Admin web UI

A web page served by the bot on apple for the owner to watch, tweak and repair it. It is for when
the owner chooses to step in; the bot never depends on it to keep running.

- **Access:** home network only, no login (same model as the Beszel hub). Must not be reachable from
  the internet.
- **Live view:** the emulator video, near real time. Shows both the raw game and the composed stream
  frame, so a game problem can be told apart from an overlay or stream problem.
- **Status:** stream live or not, aspen/Bonsai reachable, latency of both models, current goal,
  stuck meter, uptime.
- **Tools:**
  - **Restart stream:** reconnect ffmpeg to Twitch without touching the game.
  - **Configure models:** the Bonsai endpoint and model size, the Laya bundle, planner cadence;
    applied without restarting the bot.
  - **Reset emulator:** the console's reset button (owner's definition). The game reboots to its
    title screen and the bot picks up from its last in-game save via "Continue". Progress since that
    save is lost, as it would be for a human; this is not a rewind.
  - **Pause / resume** the bot, **force a re-plan** now, and **recent logs**.
- Any use of these tools during the 24-hour v1 run counts as "touching it".
- It should look good, not like a debug page; its visual design is settled before it is built.

## The stream: "Cockpit" overlay (approved)

Mockup: `.superpowers/brainstorm/67325-1794178089/content/cockpit-v2.html`. Game centred; purple
= planner, teal = Laya, yellow = memory readout.

- **Left — Planner (Bonsai 2 27B · aspen):** current goal; its reasoning text; thumbnail of the
  screenshot it was shown; thinking time; tokens/s; prompt size; LAN round-trip; countdown to next plan.
- **Right — Laya (Neural Engine):** the live question with option probabilities as bars; prompt fill
  (n/96 tokens); confidence; last-call latency; calls/min; latency sparkline. Energy per call is a
  *maybe* (needs `sudo powermetrics` on apple); drop it if that is awkward to run unattended.
- **Bottom — memory readout:** location name and coordinates, badges, money, party with HP bars.
- **Bottom — action log:** recent button presses, paths, Laya answers, new planner goals.
- **Bottom — run stats:** uptime, total decisions, stuck meter.

## Decided by the owner

- Pokémon Red/Blue first; more games and consoles later.
- Streams to Twitch, runs in the background unattended.
- Laya for fast on-device decisions.
- Bonsai 2 as the reasoning model, served from aspen; aspen runs LLMs only.
- The bot itself runs on apple.
- stable-retro as the emulator layer; losing N64 and PlayStation is acceptable.
- Cockpit overlay with the interesting technical details visible.
- No rewinds: the bot lives with the consequences.
- v1 success = 24 h unattended on Twitch and real progress (beat Brock).
- New game from scratch; the planner picks the starter.
- Player name is always "pimlo".
- The bot saves in-game periodically and resumes from that save after a console reset.
- Admin web UI: live emulator video, restart stream, configure models, reset emulator, plus the
  status and tools in section 8 (LAN only, no login).

## My calls (owner to check)

- Python 3.12.
- RAM is read-only; snapshots only for crash recovery.
- Planner chooses from a fixed per-game goal vocabulary rather than emitting button presses.
- Twitch chat interaction is out of v1.
- Always send an audio track: game audio if available, else silence.
- Never load a snapshot because the bot is stuck; only after a process/emulator/Mac failure.
- After Brock, keep playing as far as v1's routines allow (built through Pewter City).
- Fall back to our own RAM map from pret/pokered if the stable-retro integration is unusable.
- Emulator loop owns the frame clock; overlay and encoding run in a separate process.

## Left to the builder

- Which server software runs Bonsai 2 on aspen (it must accept images and return structured output;
  verify the ternary format is supported), and which Bonsai size (start with 27B; fall back to 9B if
  too slow).
- Which Laya bundle (Neural Engine 96-token vs CPU/GPU 512/1,024-token), per question type.
- Pathfinding details, exact RAM addresses, overlay rendering library, prompt wording, planner timer
  and stuck-meter thresholds.
- Project layout, test strategy, service configuration.

## Risks to retire early

1. **stable-retro on apple:** does it build and run on the M4 / macOS 27, and is the Pokémon Red
   integration usable?
2. **Bonsai 2 on aspen:** load it, measure image + text latency and tokens/s; this sets the planner
   cadence.
3. **Laya on game decisions:** its published numbers are speed and conversion fidelity, not accuracy
   on tasks like move choice. Check a handful of battle questions by hand before relying on it.
4. **Memory on apple:** 16 GB with ~63% already in use.
5. **27B planning quality:** weaker than a frontier model; the knowledge notes, exact RAM facts,
   fixed goal vocabulary and stuck meter are the mitigations.
