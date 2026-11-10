# pimlo — an emulator-playing bot that learns as it plays, streamed to Twitch

Status: design, revision 2 (owner changed direction: the bot learns the game itself) · 2026-11-08

## Intent

pimlo is a bot that plays retro console games on an emulator, unattended, around the clock, and
streams to Twitch. It is **not told how to play**. It starts with only the screen, the console's raw
memory and a list of buttons, and it learns the game as it goes by keeping its own notebook. The
point of the stream is to watch it figure things out: viewers see the game, two models at work — a
slow reasoning model (Bonsai 2) that looks, experiments and writes down what it learns, and a fast
decision model (Laya) that acts on those discoveries in milliseconds — and the notebook growing.

The first game is Pokémon Red/Blue. More games and consoles follow, so nothing in the bot may be
specific to Pokémon.

## Goals (v1)

- Plays Pokémon Red from a new game with no human input, at normal game speed.
- Learns only through its own notebook: everything it knows about the game, it wrote itself.
- Streams to Twitch continuously with the Cockpit overlay (below).
- **Success:** runs unattended for 24 hours on Twitch without being touched, and its notebook shows
  real discoveries it made itself (what memory bytes mean, places, what works). Beating Brock is a
  milestone to chase, not the v1 bar (owner's decision).
- Survives a process crash or Mac reboot by resuming where it was, notebook included.
- Has an admin web UI the owner uses to watch, tweak and repair the bot (section 8).

## Non-goals (v1)

- Any game other than Pokémon Red (the architecture allows them; v1 does not build them).
- N64 and PlayStation (not supported by the chosen emulator on macOS; accepted).
- Training or fine-tuning any model's weights. "Learning" means the notebook.
- Twitch chat interaction. *My call; can be added later.*
- Cloud model APIs. Both models run locally.

## Anti-goals (a failure even if it "works")

- **No setting it up for success.** No game knowledge anywhere the bot can see or that shapes what
  it does: no hand-written notes or walkthroughs, no labelled memory map, no goal lists, no
  routines (pathfinding, battle logic, menu handling, saving), no game-specific progress signals,
  no telling it which game it is. **No action helpers either**, even generic ones: the models press
  buttons themselves (owner's decision).
- **No rewinds.** Losses, blackouts and bad routes stand. Save states are never loaded to undo a
  decision or because the bot is stuck; only after a process, emulator or Mac failure.
- **No cheating.** Game memory is read-only. The bot never writes RAM.
- **No frozen stream.** If a model is slow or unreachable, the game and stream keep going.
- **No babysitting.** If it needs a human during the 24 hours, v1 has failed.

## What the bot may know

| Source | Allowed? |
|---|---|
| The screen (what a human sees) | Yes |
| The console's raw memory, unlabelled — as "which bytes changed", as raw bytes from any address range the slow brain asks for, and as values at addresses its own notebook has named | Yes (owner's decision) |
| Its own notebook | Yes — it is the only place game knowledge lives |
| Owner's rules: it is playing a video game on a console with these buttons; its name is "pimlo" whenever a game asks; save your progress regularly; mistakes stand, there are no do-overs | Yes — these are rules, not hints |
| Generic aids that know nothing about any game: a faint grid overlay on screenshots sent to the slow brain, and a "screen changed / didn't change" signal | Yes (owner's decision, after research) |
| A stuck flag: generic counters (same buttons repeated, screen unchanged, named values unchanged) that only force a fresh slow-brain turn — the code never picks moves | Yes (owner's decision) |
| Button routines the slow brain wrote into its notebook as text, replayed by name | Yes, text only — no code written by the bot (owner's decision) |
| The game's title, any walkthrough, labelled memory, goal lists, our routines, game-aware helpers | No |

The models already know about Pokémon from their training data. That can't be removed and is
accepted; nothing in pimlo adds to it.

## Constraints

### Machines

| Host | Hardware | Role |
|---|---|---|
| **hyperion** | Apple M1 Max, 32 GB, macOS 26.7 | Development machine: code is written and tested here (owner's decision) |
| **apple** | Apple M4, 16 GB, macOS 27.2 | Runs the bot: emulator, memory watcher, Laya, overlay, stream encoder |
| **aspen** | Apple M5 Pro, 64 GB, macOS 27.2 | Serves models with **LM Studio** (already installed) and nothing else, so its performance doesn't dip. The bot uses Bonsai 2 27B in GGUF form with its vision file (owner's decision) |

- apple already sits at ~63% memory use from other workloads; the bot must fit in what is left.
- apple → aspen is the home LAN (aspen on Wi-Fi with strong signal). The Bonsai endpoint must
  require an API key and must never be exposed to the internet.
- On macOS, Local Network privacy blocks per-user LaunchAgents from reaching LAN hosts; services that
  use the LAN run as root LaunchDaemons with a `UserName` key.
- Host health is visible in the existing Beszel hub (http://sequoia.local.example.com:8090).

### Software

- **Laya-CoreML** 0.6.1: text-only, answers multiple-choice/yes-no questions with probabilities.
  The Neural Engine bundle takes **96 tokens total** (question + options + state). Measured on
  hyperion: p50 8.4 ms per decision. It is frozen: it cannot learn and keeps no memory between calls.
- **stable-retro** 1.0.1: wraps libretro cores; Game Boy and many other consoles on Apple Silicon.
  It needs a per-game integration folder (ROM hash plus a variables file) just to load a ROM.
- **Bonsai 2 27B** (PrismML): ternary Qwen3.8 27B, accepts images via a separate vision file
  (GGUF only; PrismML's MLX build of the 27B has no vision). Served by LM Studio's OpenAI-compatible
  server; its llama.cpp engine must be new enough for Bonsai's `Q2_0` format (stock llama.cpp b11556
  or later), otherwise it loads without error and produces garbage. Fallback: Bonsai 2 9B. It is a
  "thinking" model and can run long unless capped.
- **Language:** Python 3.12. *My call: Laya and stable-retro are Python-only.*
- **ROM:** supplied by the owner (Pokémon Red USA, SHA-1 `ea9bcae617fdf159b045185467ae58b2e4a48b9a`),
  never committed. Needed on hyperion for tests and on apple to run.
- **Secrets:** `~/.config/pimlo/secrets.env` (mode 600, `KEY=value`), environment variable first.
  Keys: `BONSAI_SERVER_API_KEY`, `TWITCH_STREAM_KEY`.

## Architecture

```
                         apple                                              aspen
┌───────────────────────────────────────────────────────────────┐   ┌──────────────┐
│ Emulator adapter ── frames ──────────────► Overlay ─► ffmpeg ─► Twitch           │
│   │  └── raw RAM ─► Memory watcher ─ diffs ─┐                  │   │ Bonsai 2 27B │
│   │                       │ named values    │                  │   │  (HTTP, LAN) │
│   │                       ▼                 ▼                  │   └──────▲───────┘
│   │◄── buttons ── Fast brain (Laya) ◄── Notebook ◄──► Slow brain client ───┘
│   │◄── buttons ───────────────────────────────────────┘                 │
│ Supervisor: launchd, crash snapshots (game state + notebook)    │
└───────────────────────────────────────────────────────────────┘
```

### 1. Emulator adapter (built in Plan 1; raw memory read added in its final fixes)

Load a game, step a frame with held buttons, read the frame, audio and **raw, unlabelled memory by
address**, write/load a crash snapshot. The label-based `ram(name)` read exists only for the
observation-only labels (section 6) and must never be used on the bot's path. Read-only memory is enforced by a test. The per-game folder holds only what
stable-retro needs to load the ROM, plus the observation-only labels in section 6.

### 2. Memory watcher (generic)

Turns raw memory into something a model can read, with no knowledge of any game:

- **Diffs:** which bytes changed between two moments, with old → new values and the buttons pressed
  in between, capped in size. Bytes that change on almost every frame (timers, counters) are
  filtered out by a generic rule (change rate), because they would drown everything else. *My call.*
- **Named values:** reads the addresses the notebook has given names to, for the fast brain.
- **Raw reads on request:** returns the raw bytes of any address ranges the slow brain asks for
  (owner's decision: Bonsai may look at memory directly whenever it wants), capped at 2 KB per turn
  to keep its prompt manageable. *Cap is my call.*

### 3. Notebook (generic; written only by the bot)

A persisted file the slow brain edits through structured output. Suggested sections, which the bot
fills itself: memory map guesses (address → meaning, confidence, evidence), places and how they
connect, lessons (what worked, what didn't), the current goal and plan, and **fast-brain questions**
(see 5). Capped in size; the slow brain compacts it itself when it grows. Never edited by a human
(the admin UI shows it read-only). Saved with every crash snapshot.

### 4. Slow brain (Bonsai 2 27B on aspen)

Called on a timer (cadence set from measured latency), when the fast brain has no question to ask
or keeps abstaining, and after a run of fast steps. It receives the notebook, a screenshot, the
memory diff since its last turn, the raw bytes it asked for last time, and the recent action log.
It returns (JSON schema): notebook edits, a short reasoning text for the overlay, the next few
**button presses** to make now, any **memory ranges** it wants to see raw on its next turn, and
optionally a fast-brain question to put in charge. Calls are asynchronous with a hard deadline;
invalid responses are discarded and logged. While it thinks, the game keeps running.

### 5. Fast brain (Laya on apple)

When the notebook holds an active fast-brain question, each step the bot builds a short text state
from the named memory values plus the last action and whether anything changed, asks Laya the
question, and presses the chosen button. The question, its options (each mapped to a button) and
which named values feed it are all written by the slow brain — e.g. "which way to step toward the
door?" with options UP/DOWN/LEFT/RIGHT. Questions must fit Laya's 96 tokens.

This copies how Laya's Snake demo works, with Bonsai in the role the demo's hand-written code plays.
In the demo, code recomputes every step a short state and a description per option ("Safe. Best
progress toward food.") and Laya picks from those. Here, **Bonsai writes the context Laya sees**: the
question, a state line and a description per option, with **live slots** filled from named memory
values every step (e.g. `RIGHT: x {x}→{x+1}, target x {tx}`), plus a generic per-option fact the bot
tracks itself: what happened the last time that button was pressed here (named values changed or
not). Bonsai rewrites this context on every turn, and especially when Laya abstains or nothing
changes for a while. The slot filling is plain substitution of values Bonsai named; it knows nothing
about any game. *My call.*

**Question style (measured, docs/measurements/2026-11-laya-styles.md):** Laya is asked one **yes/no
question per option**, batched (`predict_batch`): the state names the option being considered plus
its live facts, and the question is fixed per decision (e.g. "Does this move get closer to the
target?"). The bot presses the option with the highest P(yes). In the 20-case test this chose a
valid move 18/20 times at ~31 ms per decision with high confidence, while every multiple-choice
style was near chance (4–6/20). Our code only takes the highest P(yes); tie-breaking and "blocked"
handling stay in what Bonsai writes, never in game rules of ours. Confidence alone does not mean
correct (one yes/no variant was confidently wrong), so the slow brain also watches whether the fast
brain's moves actually change the named values. Low-confidence answers
stop the fast brain and hand control back to the slow brain. Early in a run the notebook has no
named values or questions, so the slow brain drives on its own and the bot is slow; it speeds up as
the notebook fills in. That shift is the learning viewers see.

### 6. Observation-only game labels (not visible to the bot)

The labelled Pokémon Red memory map built in Plan 1 (location, party HP, badges, money) is used
only for tests, measurements and the viewer overlay's "ground truth" next to the bot's own guesses.
It never feeds the bot or triggers anything it does. *My call.*

### 7. Overlay, streaming, supervisor

- 1920×1080 at game speed: game frame scaled with nearest-neighbour, plus the Cockpit panels. The
  emulator loop owns the frame clock; rendering and encoding run in a separate process and never
  block it. ffmpeg with the Mac's hardware H.264 encoder, RTMP to Twitch, always with an audio track
  (game audio, or silence). *My calls.*
- Supervisor: root LaunchDaemon on apple, auto-restart; snapshot of game state + notebook every few
  minutes and on clean shutdown; resumes from the newest after a failure; restarts ffmpeg alone if
  Twitch drops; logs enough to tell a stalled bot from a running one.

### 8. Admin web UI

LAN only, no login. Live view of the raw game and the composed stream frame; status (stream, aspen
reachable, model latencies, uptime); tools: restart stream, configure models (Bonsai endpoint and
size, Laya bundle, slow-brain cadence) without restarting, **reset emulator** (the console's reset:
the game reboots to its title screen with its battery save kept, so the bot continues from its last
in-game save if it made one), pause/resume, force a slow-brain call now, recent logs, and a
read-only notebook view. Any use during the 24-hour v1 run counts as touching it. Its visual design
is settled with mockups before it is built.

## The stream: "Cockpit" overlay (approved, updated for learning)

Mockup: `.superpowers/brainstorm/67325-1794178089/content/cockpit-v2.html`. Game centred; purple =
slow brain, teal = fast brain.

- **Left — Slow brain (Bonsai 2 27B · aspen):** current goal and reasoning (its own words);
  thumbnail of the screenshot it was shown; thinking time; tokens/s; prompt size; LAN round-trip;
  countdown to its next turn.
- **Right — Fast brain (Laya · Neural Engine):** the question the slow brain wrote, option
  probabilities as bars, prompt fill (n/96), confidence, latency, calls/min, sparkline.
- **Bottom — "What pimlo has figured out":** its memory-map guesses (address → its meaning), shown
  next to the observation-only ground truth where one exists, plus its latest lessons. *My call.*
- **Bottom — action log and run stats:** buttons pressed and by whom (slow/fast), uptime, total
  decisions, notebook size, discoveries so far, share of steps the fast brain handled.

## Decided by the owner

- Pokémon Red/Blue first; more games and consoles later. Streams to Twitch unattended.
- The bot learns as it goes through its own notebook; nothing sets it up for success.
- Inputs: the screen, plus raw unlabelled memory whose meaning the bot works out itself.
- Buttons only: no action helpers, not even generic ones.
- Bonsai (9B by default; Gemma 4 26B when stuck, see Decided by the owner) learns what memory means; Laya uses what it learned for fast decisions.
- Bonsai on aspen (LLM-only host); the bot on apple; development on hyperion.
- stable-retro as the emulator layer; no N64/PlayStation.
- Cockpit overlay with the interesting technical details.
- No rewinds; new game from scratch; the planner picks the starter; player name always "pimlo".
- The bot saves in-game regularly (as a rule it is told, not a routine it is given).
- Admin web UI with live video, restart stream, configure models, reset emulator.
- v1 success = 24 h untouched + visible learning; Brock is a milestone.
- **Game-agnostic goal and the fast-layer rule** (owner, 2026-11-09): pimlo is about systemic ways for
  language models to understand a game, learn it, and choose inputs at the right moment — Pokémon Red is
  only the first test bed; fighters, racers and other real-time games follow. **Fast-layer rule:** if a
  screenshot → input decision can be made in about **0.5 s**, the fast layer decides from screenshots;
  otherwise fold in generic **RAM monitoring** (code that watches memory, game-agnostic) so Laya gets
  better live inputs. The owner explicitly allows this RAM monitoring as a generic aid.
- **Stream the struggle** (owner's decision, 2026-11-09, after all four Plan 2a experiments were
  no-go — see `docs/measurements/2026-11-plan-2a*.md`): keep every rule (no game knowledge, no
  helpers, local models only) and accept very slow progress. The stream's value is watching the bot
  try to learn from nothing; v1 success stays "24 h untouched + visible learning in the notebook".
- **Screen-first** (owner's decision, 2026-11-09, after Experiments 1, 1b and 2 were no-go: the local
  models could not discover memory meanings or write precise fast-brain questions on their own). The
  bot steers mainly from screenshots read by the 9B; raw memory stays available but secondary.
  Experiment 3 was **no-go** (the 9B covered 12–27 tiles in 100 steps vs 43–51 for random presses, at
  ~2 s per step); under "stream the struggle" the design keeps screen-first anyway and accepts it.
  Plan 2b feeds the slow brain the screenshot first, plus memory diffs and its notebook.
- **Slow brain defaults to Bonsai 2 9B; Bonsai 2 27B is called only when the bot is particularly
  stuck** (owner's decision, 2026-11-09, after 27B turns took minutes). *My call for the trigger:*
  escalate when the stuck flag trips twice in a row without the 9B's fresh turn producing progress
  (a named value changing or a new screen); the 27B reads and writes the same notebook. Both run
  with thinking **off** (LM Studio accepts only on/off; "medium" was silently ignored).
- **The escalation model is Gemma 4 26B (`google/gemma-4-26b-a4b-qat`), not Bonsai 2 27B**
  (owner's decision, 2026-11-10). It keeps the trigger above (stuck twice in a row) and also takes
  every turn that carries a new operator message. Where this spec names the 27B as the slow brain or
  escalation model, read Gemma 4 26B. Its timeouts and the 1024-token reply cap:
  `docs/measurements/2026-11-gemma-timeouts.md`.
- After the research report (`reports/LLM agents playing Pokémon.md`): a code-raised stuck flag that
  only forces a fresh slow-brain turn; bot-written text routines replayed by name (no bot-written
  code); a grid overlay on slow-brain screenshots and a screen-changed signal.

## My calls (owner to check)

- **What a button press is:** the models output presses as `(button or buttons, hold frames 1–60,
  wait frames 0–120)`, up to 12 per slow-brain response and one per fast-brain decision. The model
  chooses every button and every timing; nothing chooses for it, so this is not a helper.
- **Reset with no in-game save:** the game starts over from a new game. The notebook always
  survives a reset (a human who resets still remembers what they learned); only a future "new run"
  tool would clear it.
- **"Touched" during the 24 h run:** the owner using any admin tool, editing anything, or
  restarting anything by hand. Automatic recovery (supervisor restart, ffmpeg reconnect) and just
  watching the admin UI are fine.
- **Judging "visible learning":** the owner reads the notebook. The overlay also shows how many of
  the bot's memory guesses match the observation-only ground truth, as a viewer stat, not a gate.
- **If Laya proves poor:** the bot still works, because the slow brain drives whenever the fast
  brain abstains. Laya's real usefulness gets reported after measuring; it is not a v1 gate.
- **Switching models:** the admin UI changes which endpoint/model the bot calls. Making another
  model available on aspen (download, serve) is a deployment step, not an admin-UI feature.
- **Hot-swapping models (owner, 2026-11-09):** the admin UI hot-swaps the model for each role
  (slow brain, escalation, fast vision when used) from the vision-capable models aspen's LM Studio
  lists, with no bot restart: the next call uses the new model. Bonsai is the default, not a
  requirement; other local models on aspen are fair game and get measured the same way.
- **Stream audio:** game audio on. Nintendo's game content guidelines allow streaming gameplay
  with its audio.
- **Plan 1 code:** the planner client built in Plan 1 is the slow-brain client; the Laya client is
  the fast-brain client; the labelled Pokémon memory map is observation-only (section 6).
- Python 3.12.
- Memory diffs drop bytes that change on almost every frame (a generic change-rate rule).
- The Plan 1 labelled memory map is kept for observation only (tests, measurements, viewer ground
  truth) and never reaches the bot.
- The overlay shows the bot's guesses next to ground truth.
- Twitch chat interaction is out of v1.
- Always send an audio track; emulator loop owns the frame clock.

## Left to the builder

- Prompt wording (within "What the bot may know"), notebook format and size cap, diff size cap,
  slow-brain cadence and deadlines, Laya bundle choice, how "reset emulator" keeps the battery save,
  overlay rendering library, service configuration.

## Risks to retire early

1. **Learning speed:** a 27B model starting from nothing may progress very slowly. The notebook,
   diffs and Laya hand-off are the levers; game hints are not.
2. **Laya quality:** an obvious move question came back 50/50 in Plan 1. Test a set of
   bot-style questions (direction choices from named values) before relying on it.
3. **Memory noise:** Game Boy RAM changes constantly; the diff filter decides whether the slow
   brain can see cause and effect at all.
4. **Bonsai latency:** sets how often the slow brain takes a turn and how fast the bot moves early on.
5. **Memory on apple:** 16 GB with ~63% already in use.
