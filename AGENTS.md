# AGENTS.md — working on pimlo

Read this before changing anything. [README.md](README.md) explains what pimlo is and how it runs;
this file is the rules, conventions and traps. The binding design is
`docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`; when this file and the spec
disagree, the spec wins and this file should be fixed.

## Owner rules (binding — do not reinterpret)

1. **The bot learns the game itself.** Nothing may set it up for success: no game names, maps,
   characters, strategies, RAM addresses or genre hints may reach a model. Game data lives only in
   `src/pimlo/games/` and is never imported by product modules (`tests/test_no_game_knowledge.py`,
   which also fails on game or genre words in brief.py, prompts.py, game_facts.py or notebook.py).
   **Facts carve-out (owner ruling 2026-11-10):** the game integration may supply plain facts about the
   current state (area and position, which figure is the player, the entities the game lists with their
   stats, counters such as money, badges or a battle flag), shown each turn as one "Game facts" block, each fact behind its own run
   setting `facts_<key>`; the product adds a generic time-in-area line (`facts_dwell`). The game's
   probe returns typed records, never sentences; `src/pimlo/game_facts.py` writes every word the model
   sees. Names the game supplies show only behind `facts_names`. All facts default off. Facts describe;
   never strategies, solutions, hints about what to do next, milestones or next goals. Product code
   still contains no game words. The end goal stays that the bot works these out from the video, so
   every fact can be switched off.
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
   written text routines, RAM monitoring for Laya, the press histogram (recent press counts
   and how long the goal has been held, approved 2026-11-09), screen memory (each turn's
   screen as a 64-bit fingerprint: the prompt says whether it is new or how often it was seen,
   and a new screen is the stuck flag's progress signal; approved 2026-11-09), and per-screen
   action memory (for each screen fingerprint, what each turn's set of presses led to there: a new
   screen, another seen screen, a change on the same screen, or nothing; the prompt line also lists
   the buttons not pressed there yet; approved 2026-11-09 under the owner's overnight mandate,
   toggleable). Under the overnight mandate (2026-11-10), toggleable generic aids are approved: repeat
   presses (a press may carry `"repeat": N`, run until a repetition leaves the screen unchanged;
   approved 2026-11-10 under the overnight mandate, behind the run setting `repeat_presses`), and the
   movement summary (how far the view scrolled, in grid cells, over the last 10 turns and since the
   goal was set, measured from frames by phase correlation; approved 2026-11-10 under the owner's
   overnight mandate, run setting `movement_summary`, default off, for owner review). Anything else
   that helps the bot needs the owner's approval.
   **Owner review required (built default off):** the button-labels brief sentence
   (`button_labels_note`, 2026-11-10) and per-press outcomes in the recent turns (`press_outcomes`, 2026-11-11).
   **The harness never issues inputs (owner ruling 2026-11-10):** the model presses every button.
   `forced_explore` was deleted 2026-11-10. **Game facts** (rule 1's carve-out, 2026-11-10) are
   approved, per-fact switches `facts_*` (location, player marker, entities, counters, dwell, names),
   all off by default.
7. **Models:** Bonsai 2 9B is the default slow brain. The escalation model is Gemma 4 26B
   (`google/gemma-4-26b-a4b-qat`, set by the owner), used when the bot is stuck twice in a row and on
   every turn that carries a new operator message; thinking off. Other local models on aspen may be tried and measured the same way.
   The admin page hot-swaps models per role without a restart. Remote frontier models (OpenRouter first) may be used in either role for comparison (owner, 2026-11-11), under a daily dollar cap that pauses the run (default $10, editable in the admin).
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
- **Never-raise boundaries:** `SlowBrain.take_turn`, `FastLoop.step`, `Notebook.apply` turn bad model
  output into feedback strings, never exceptions. Keep it that way; the bot runs unattended for 24 h.
- **Crash = restart + resume.** Unexpected exceptions in the bot loop log a `fatal` event (with
  traceback) and exit; the watchdog restarts and the bot resumes from the newest snapshot. Don't add
  catch-alls that hide bugs.
- **Events** (`runs/<id>/events.jsonl`, one JSON object per line with `t` and `kind`) are the
  contract between bot, overlay and admin.
  - **Kinds:**
    - lifecycle: `start, resume, snapshot, fatal`;
    - turns: `turn_start, turn, turn_failed, turn_discarded, escalate` (escalate has `reason` when it is `operator`);
    - review turns: `reflect` (`ops`: notebook operations in a review turn's reply; logged right before that turn's `turn` event; logged only, the overlay ignores it; a review turn uses the escalation model without an `escalate` event);
    - fast layer: `fast, handback`;
    - harness: `explore` (`button`, `turns`; old runs only; nothing writes it since 2026-11-10);
    - stuck flag and notebook: `stuck, notebook_drop`;
    - repeat presses: `repeat` (`buttons`, `of`, `ran`, `stopped`: unchanged|limit; one per repeat press, logged when it ends; logged only, the overlay ignores it).
    - admin commands: `command, command_failed, paused, resumed_play, run_switch, prompt_edit,
      setting` (`prompt_edit` has `id` and `action` set|reset; `setting` has `name` and `value`,
      one per flip of a per-run switch, and `daily_cap_usd` (a number `value`) when the daily cap changes; all logged only, never shown on stream);
    - operator chat: `operator, reply, operator_dropped, operator_undeliverable`.
    - history archive: `history_failed` (`error`; logged once per outage, e.g. the archive drive is not mounted).
    - model loading: `models_loaded` (`models`: list of {`model`, `instance_id`, `context_length`, `by_pimlo`}; `loaded`: model ids this step loaded; `unloaded`: instance ids it unloaded; logged once at startup and whenever the set of loaded instances changes), `models_load_failed` (`model` or null, `error`). Both logged only; the overlay ignores them.
    - budget: `budget_paused` (`day`, `today_usd`, `run_usd`, `cap_usd`; today's remote spend reached the daily cap while a role uses a remote model; followed by `paused`), `spend_save_failed` (`error`).
  - Runs written before the look → turn rename (2026-11-09) use `look_start, look, look_failed,
    look_discarded`; product readers map them with `progress.event_kind` (the standalone scripts in
    `docs/measurements/` keep their own copy of the map), and old files are never rewritten.
  - **`turn` fields:** `thought, buttons, expect, notebook_ops, goal, model, latency_s, ttft_s, finish_reason, problems, cost_usd`.
    `ttft_s` is the seconds until the first streamed token (a model load shows as a spike there), and
    `finish_reason` is the server's reason for ending the reply (`stop`, `length`); both are null when unknown.
    `cost_usd` is the dollars for the turn's planner calls (provider-reported `usage.cost`, else profile prices; 0 for local models).
  - **`turn_start` fields:** `model, escalated, screen_changed` (whether the screen changed since the previous turn), `screen_new` (this turn's screen was never seen before), `screen_seen` (times it was seen before), `press_outcomes` (the previous turn's presses in its `buttons` order: whether the screen changed over each one, a list of booleans; null when unknown: the first turn of a process, a turn without presses, or a count that does not match; recorded whatever the run setting says).
  - **`stuck` fields:** `reason`: `repeat` (6 identical presses), `unchanged` (20 presses without a new turn screen or a named-byte change) or `goal` (200 turns under one goal topic; rewordings count as the same goal).
  - If you add or rename a field, update `overlay.py`'s `EventFollower` and its tests in the same
    change.
- **Progress format** (`progress.json`, `progress.jsonl`) is version 2: totals `turns`/`turn_failures`
  and `turns` in reached stamps and history lines. Version 1 said `looks`/`look_failures`; readers go
  through `progress.upgrade_progress`/`upgrade_sample`, and the collector rewrites a v1 progress.json
  as v2 on startup with every total carried forward.
- **Atomic files:** write temp + `os.replace` for anything another process reads.
- **Branches and commits:** work on a feature branch, never directly on `main`; the owner decides
  when to merge. End commits with the co-author attribution your harness gives.
- **Process:** plans in `docs/superpowers/plans/`, executed with subagent-driven development; per-
  plan ledgers and briefs in `.superpowers/sdd/<plan>/` (gitignored — local only). Record decisions
  as `Ruling Rn: what — why — cost if wrong`. Keep `tasks/todo.md` current and add to
  `tasks/lessons.md` after any correction from the owner.
- Measurements and experiment results go in `docs/measurements/` with the exact command to rerun.
- **Console facts come from the Platform** (`src/pimlo/platform.py`): the loaded stable-retro core
  supplies the buttons, frame rate, screen size and readable memory (`emulator.MEMORY_MAPS` narrows a
  core's map where it maps more than the game's RAM: work and high RAM on the current console).
  Everything console-dependent is derived from it and filled into the brief (`brief.platform_values`),
  the turn prompt and the reply schema (`slow_brain.schema(platform.buttons)`) every turn: the grid
  every `grid_px` pixels (about 10 cells across, a multiple of 8: 16 at 160 px wide, 32 at 320), the
  address width (`address_digits`), and every timing, chosen in seconds and converted with the core's
  fps, rounded up: settle 0.5 s, repeat settle 0.26 s, hold up to 1 s, wait up to 2 s, a tap 0.13 s
  (30, 16, 60, 120 and 8 frames at 59.73 fps). With no known memory map the brief says memory reads
  are not available and read and name ops are refused. Product code never names a console
  (`tests/test_no_game_knowledge.py`).

## Gotchas (each one cost time)

- **LM Studio thinking:** Bonsai is a thinking model. Send `reasoning_effort: "none"`; `"off"`
  returns HTTP 400 and `"low"/"medium"` are silently ignored (27B then took 20+ min per call).
- **Response schema keys:** the slow-brain SCHEMA sets `additionalProperties: false` everywhere;
  without it the escalation model (gemma-4-26b) misspelled "notebook" and "expect" in 49 of 55
  replies, and those turns silently lost their ops. `parse()` also repairs near-miss top-level keys
  generically (`slow_brain.normalise_keys`): an unknown key that shares a 4-character prefix with
  exactly one reply key, or is within edit distance 2 of exactly one, is read as that key and reported
  as a problem line ("field 'expected' read as 'expect'"); other unknown keys are reported as
  problems. The old per-model alias list is gone. A new reply field or op key must be added to
  SCHEMA, or the model cannot send it
  (`docs/measurements/2026-11-move-and-see.md`). The constrained grammar also fixes key order:
  notebook ops are an anyOf of one schema per op (`slow_brain._NOTEBOOK_OP`), each listing only its
  own fields in writing order. One flat op object put "name" before "text" for every op, so an
  edit that had written "id" could not write "text"; 85 of 98 edits were refused in ARM3.
- **Reply token cap** (`slow_brain.MAX_REPLY_TOKENS`, 1024): Gemma 4 26B sometimes keeps generating
  after a normal reply until the call is cut off: 9 of 609 turns in night-bench ARM4, each losing the
  whole 180 s `planner_timeout_s`. The old 16384-token default takes about 260 s at gemma's ~63
  tokens/s, so it never stopped one. The longest valid reply in 6,558 bench replies was 720 tokens.
  A capped runaway ends after about 17 s with finish_reason "length", which `PlannerClient` reports as
  "reply hit the 1024-token limit"; presses already streamed still run. A cut-off turn's archived
  answer keeps the last 1,000 streamed characters as `cut_off_tail`, so the next runaway shows what it
  repeats (`docs/measurements/2026-11-gemma-timeouts.md`).
- **Local Network privacy (macOS):** a detached or launchd-started Homebrew Python on apple gets
  `[Errno 65] No route to host` to LAN addresses. Apple's `/usr/bin/curl` is exempt, so testing
  with curl lies. Use aspen's Tailscale address, or a root LaunchDaemon (exempt).
- **stable-retro:** the PyPI wheel has no Game Boy core (pinned source build). The pinned build has
  cores for Game Boy/Color, NES, SNES, Genesis/Master System/Game Gear, 32X, GBA, Atari 2600, PC
  Engine, Saturn and DS on hyperion and apple. A game is supported when its system has a core
  (`emulator.core_system`), and ROMs are matched by stable-retro's own SHA-1 (`groom_rom`: an iNES
  header is skipped). Integration folders are found by name in `runs.game_roots()` (pimlo's
  `games/`, then stable-retro's bundled data); the free Genesis homebrew `Airstriker-Genesis-v0`
  ships there and is used in tests. There is no console reset that keeps cartridge RAM
  (`env.reset()` restores the initial state and wipes the save). The bundled `start.state` is
  gzip-compressed.
- **Generated integrations** (2026-11-11, genesis-smoke F1): a ROM in the ROM folder that no integration
  matches by SHA-1 gets a data-only integration from `runs.list_games` (the admin's Runs → Rescan and the
  bot's `find_game` both go through it) in `<data_dir>/integrations/<Name>-<System>-v0/`: `rom.sha` plus
  `data.json` `{"info": {}}`, `metadata.json` `{}` and `scenario.json` `{"reward": {}, "done": {}}`; no
  state, labels or probe, so the game boots from power-on. The console comes from the file extension
  (`emulator.rom_extensions`: stable-retro's `EMU_EXTENSIONS` narrowed to systems with a core). `<Name>` is
  the file name with bracketed tags dropped and words joined ("Phantasy Star II (USA, Europe) (Rev A).md"
  → `PhantasyStarII`); it is only the admin's game id and never reaches the model. A run's game id is looked up exactly, else ignoring case (`runs.match_game`, used by `find_game` and the service's run checks): the hand-made Phantasy Star II folder (`src/pimlo/games/phantasy_star_ii/`, PR #56) was deleted 2026-11-11, its runs on apple name `PhantasyStarII-Genesis-v0`, and the integration generated from `phantasy_star_ii.md` is `PhantasyStarIi-Genesis-v0`. No run file records a ROM hash, and run files are never rewritten. An integration in
  `src/pimlo/games/` or stable-retro's data with the same hash always wins: the generated root is searched
  last and no folder is written for a known hash. An id already taken by a different ROM, ignoring case (macOS
  folder names ignore it), gets the first 7 hash digits appended; names are cut at 64 characters; copies of
  one ROM give one integration. A ROM whose folder cannot be written (read-only or full data dir) is refused;
  it never hides the other games. Refused, with a reason from
  `runs.make_integrations` (not shown in the admin yet): extensions with no core here, including `.bin`
  (several consoles share it: rename the file to its console's extension), and archives (`.zip`, `.7z`,
  ...: never unpacked; extract the ROM yourself). Tests point `runs.generated_root` at a temp dir (autouse
  fixture in `tests/conftest.py`).
- **Laya:** the ANE bundle has a 96-token budget per call; the client raises `LayaBudgetError` on
  truncation. Batched yes/no per option works (18–19/20); multiple-choice styles are near chance.
  The bot's fast question needs ≥ 2 non-empty options and at least one `{named_byte}` slot.
- **Notebook cap (6000 chars):** routines (max 8) and named bytes (max 24) are bounded because
  `enforce_cap` can only delete beliefs/lessons/places; unbounded routines once wiped every lesson.
  - **Eviction:** it protects the 5 newest entries, then drops the lowest votes and least recently
    confirmed first. Evicting by `(votes, created)` killed every new 2-vote entry at once.
  - **Votes** are capped at 20, so superstitions can be voted out.
  - **Stuck escalations halve votes** (owner-approved 2026-11-09): on an escalation for being
    stuck, every entry except the 5 newest keeps half its votes (rounded down, at least 1); entries
    that still work are voted back up. Without it, near-copies of one false lesson held 20 votes
    each for hours and the bot stayed in a dead end (`docs/measurements/2026-11-stuck-analysis.md`).
    Halving acts at most once per 100 turns (`notebook.HALVE_EVERY`, 2026-11-10): it ran 15.6 times
    an hour and kept every entry at 1 vote (`docs/measurements/2026-11-notebook-health.md`).
    With the run setting `halve_keeps_start` (default off, 2026-11-10) halving never lowers an entry
    below its starting 2 votes: in the 9B facts bench 17 halvings lowered 64 entries, nearly all from
    2 to 1 vote, and 50 of the run's 161 removals were entries a halving had left one -1 from deletion
    (`docs/measurements/2026-11-notebook-wipe.md`).
  - **At most 2 adds per turn.**
  - **Dedupe** needs word Jaccard ≥ 0.75 and no button or number in the difference ("Press A…" and
    "Press B…" are different facts). A duplicate add is rejected and is **not** a vote: re-adding a
    superstition every time the bot repeated it kept false beliefs at 20 votes.
  - **Topic dedupe** (owner-approved 2026-11-09): an add whose character-trigram cosine with an
    entry of the same kind is ≥ 0.45 is refused ("same topic as l7"), with no button or number
    exception; the bot must edit that entry instead. Rewordings of one lesson (19 of 25 live
    entries) shared too few whole words for the word dedupe (`docs/measurements/2026-11-memory-tools-2.md`).
  - **Entry hygiene** (2026-11-10): add, edit and merge strip a copied render prefix ("p6 [2] ")
    with a note, and refuse a one-word text ("p2_cabinet_x_minus_1_y_plus_0") and thinking aloud
    in text or evidence: a "?" outside quotes, a sentence starting with "wait" plus punctuation
    ("Wait —", "Wait,"; not "Wait, then" or "wait 30 frames"), "let me", "maybe I should". The brief
    states the rule (owner rule 2). There is no length cap: 140 characters would have refused 33-46%
    of real adds. Prefix echoes were 9-15% of adds overnight
    (`docs/measurements/2026-11-evidence-over-belief.md`).
- **Stuck line and notebook wipes** (2026-11-10): the stuck line used to say "The goal and notebook
  entries you followed in your recent turns got you here: vote them down or forget them." The escalation
  model, called in on exactly those turns, applied it to the whole notebook: 16 -1 votes on turn 946 and 7
  and 9 forgets on turns 1385 and 1539 of the 9B facts bench, 7 such turns in 4 runs. With 64% of entries
  at 1 vote, a -1 is a delete. The default text now scopes the audit to the one or two entries the bot
  relied on and says one -1 deletes an entry at [1]. The run setting `show_removed` (default off) lists the
  last 5 removed entries under the notebook, outside the 6000-char cap. Not a harness bug: a replay of
  every archived answer reproduced each removal (`docs/measurements/2026-11-notebook-wipe.md`,
  `notebook_wipe.py`).
- **Frame bus:** never truncate `frame.bin` while a reader has it mapped (SIGBUS). The writer only
  grows the file and zeroes the header.
- **Turn screenshot settle:** every turn waits until the press queue has been empty for
  `Platform.settle_frames` (0.5 s; 30 frames at 59.73 fps), whatever started it (stuck flag, timer,
  operator, hand-back); only while the notebook holds a fast question do those triggers skip it.
  Games take 5-25 frames to show a press, so a screenshot taken at once showed the pre-press screen
  and the bot saw each menu toggle a turn late. Waiting until the screen stops changing instead would
  fire before the press shows.
- **Repeat presses** (`Platform.repeat_settle`, 0.26 s; 16 frames at 59.73 fps): each repetition
  waits at least that many idle frames before the exact frame check, whatever its own wait. Checked
  at once, a step still animating hid 119 of 122 walls; with the settle, indoors caught every wall and
  outdoors 165 of 260 (animated tiles; a miss only costs time). The press is logged once (stuck flag
  counts it as one press; the affordance key is the plain label). Exact equality never gave a false
  stop in 222 moves (`docs/measurements/2026-11-move-and-see.md`). On a game that animates everywhere
  the screen never repeats exactly, so repeats run to their limit (at most 16).
- **Press outcomes** (2026-11-11, run setting `press_outcomes`, default off pending review): the game thread
  (`GameLoop.outcome_log`) records for every press whether the screen changed over it: exact pixel equality, the
  same comparison as the turn-level "screen changed" (an exact hash), between the frame just before the press's first
  frame and the frame just before the next press's first frame, or, after the last press, once the queue has been
  idle for `Platform.repeat_settle` frames (0.26 s). A repeated press counts as one press. It copies one frame per
  press and adds no settle time. Each `submit` returns a batch id; at the next turn start the bot keeps the entries
  of the previous turn's batch and uses them only when there is one per press (else null). Why: in the Phantasy Star
  II bench the model only knew whether the screen changed over a whole turn and credited the wrong press ("START
  for C,Y", a text box it believed never closed; `docs/measurements/2026-11-ps2-bench.md`). Limit: a press with a
  short wait can show its effect during the next press, which is then marked "changed"; the brief sentence says so.
- **Stuck flag progress and goal age** (owner-approved 2026-11-09): progress is a turn screen not
  seen before by fingerprint (`screens.py`: difference hash, same screen within 4 bits, kept in
  `runs/<id>/screens.json`), or a change in a named byte. A near-blank fingerprint (at most 4 bits
  set) matches only an identical one (`screens.nearest`, also used by action memory): fades,
  letterboxes and screens with no left-to-right brightness rise all hash near 0, and the live run's
  bucket 0 had absorbed 777 of 2,748 visits (2026-11-10). An exact hash of every frame counted
  6,393 "new" screens in 58 minutes while the bot walked ground it knew, so the flag rarely
  tripped. The exact hash still drives the "screen changed" yes/no. Every 200 turns under one goal
  topic also count as a trip (reason `goal`); a reworded goal (char-trigram cosine >= 0.45, the
  notebook's topic test) is the same topic, so rewording no longer restarts the count (2026-11-10).
- **Stale goal** (added 2026-11-10 under the owner's overnight mandate; per-run switch
  `goal_staleness`, default on, pending review): `StuckFlag` counts stuck trips and turns under the
  current goal topic (`goal_trips`, `goal_age`). From 3 trips on, every turn states only a fact:
  `Your goal "…" has been the same for N turns, and you have been stuck M times under it.` The
  prompt no longer advises a change of goal. Live fixation stretches reached 3 trips at turn
  35-126; productive goals at 93-200. The counters live in memory, so a restart resets them.
- **Action memory** (`affordances.py`, `runs/<id>/affordances.json`): at each turn start the bot
  credits the presses that ran since the previous turn start (all sources) to the previous turn's
  screen. "Nothing changed" uses the exact pixel hash, not the fingerprint: 38% of same-fingerprint
  turns still changed pixels (`docs/measurements/2026-11-affordances.md`). Per press is not
  possible: only turn-start screens are settled. While the fast loop runs, turns don't wait for a
  settle, so a few fast presses can be credited to the next turn.
- **Affordance untried list counts presses alone** (always on; a correctness fix): a button counts
  as tried on a screen only when some recorded press set held that button alone. Before, any press
  set counted all its buttons as tried. In night-bench ARM3's stuck menu the affordance line showed
  "UP then SELECT → same screen, something changed 28×" (UP moved the cursor) next to "SELECT →
  nothing changed 70×", so SELECT read as tried and useful. The file format and key scheme are
  unchanged.
- **Game facts** (`game_facts.py`; the game's probe result key `facts` is a list of typed records): the
  probe runs every 8 frames on the game thread and the progress collector keeps the latest valid
  result's facts and (area id, x, y); a turn shows them as they were at most 7 frames before its
  screenshot (after the 30-frame settle nothing has moved). Record shapes: `location` {area, name?, x,
  y}; `player_marker` {col, row, facing?}; `entities` {entities: [{id, name?, stats: [{name?, value,
  max?}]}]}; `counters` {counters: [{name, value}]}. Role-playing concepts are data, not product words:
  Pokémon Red supplies its party as entities with "level" and "HP" stats, and money, badges and "in
  battle" (0 or 1) as counters; `tests/test_no_game_knowledge.py` bans party, creature, level, HP and
  battle in product text. The probe never supplies sentences: `game_facts.py` writes every word the
  model sees. Names the game supplies (area, entity, stat and counter names) appear only while
  `facts_names` is on; otherwise they are neutral ids ("area 38", "entity 4 (stat 1: 5, stat 2:
  20/20)", "counter 1"). A game with no plug-in gets no facts block and no errors. An invalid probe (game not
  started) or a probe disabled by an error shows no facts. A fact whose key has no `facts_<key>` run
  setting is never shown: a new fact needs an entry in `run_settings.DEFAULTS` and a switch in
  `admin_static/app.js`, in its `RUN_SETTINGS` list, with a `group` (the Experiment page section it
  appears under) and a `def` (its default, the same as in DEFAULTS). The dwell line ("Time in this area") is product code computed from the
  plug-in's area id: it counts turns since the area id last changed and the positions over the last 200
  of them; it lives in memory, so a restart starts it again, and with no plug-in it is left out. The
  player marker reads the player sprite's screen position and is left out while the sprite is not drawn
  (image index 0xFF, e.g. under the save menu) or in battle. Facts never feed the stuck flag, action
  memory or anything else. Measurements: `docs/measurements/2026-11-game-facts.md`.
- **Stream journey thumbnails:** the streamer keeps a small picture of the game frame each time a
  `turn_start` says `screen_new` (the screen was never seen before). `EventFollower.poll` takes the
  frame from the frame bus (`frame.bin`, the file the game writes each frame into and the streamer
  reads) and does this only when that event is less than 10 s old, so a `screen_new` replayed from an
  old events file at startup is never paired with today's frame. A picture is kept only when its
  fingerprint (`screens.py`) has more than 4 bits set and differs from every kept one in at least 20
  bits. Files are `runs/<id>/journey/NNNNNN.png` (frames larger than 320×288 are shrunk) plus
  `index.json`, both written atomically. At most 128 are kept: past that, every second one is dropped,
  and the newest always stays. The strip shows 7 spread evenly, newest marked NEW. Errors never raise:
  the stream must keep running.
- **Operator toast:** operator messages and pimlo's replies show as a lower third over the journey
  strip. One shows at a time. Each starts when it arrives or when the previous one ends, whichever is
  later, and disappears `TOAST_S` (30 s, `overlay.py`) after its last update (its arrival, or its
  reply if that came later). Later ones queue behind it, shown as "+N waiting". A reply attaches to
  every unanswered message sent before it. The toast never moves other content.
- **Stream audio:** the game loop writes samples to `runs/<id>/audio.bin`; the streamer is the
  clock and writes exactly rate/fps samples per video frame through a writer thread (one thread
  writing both ffmpeg pipes can deadlock).
- **Child processes:** the streamer exits when its parent changes (otherwise an orphan keeps the
  Twitch connection and the next ffmpeg exits 251 — Twitch allows one connection per key). The
  service waits 12 s before SIGKILL so the streamer can reap ffmpeg first.
- **Threads at exit:** turns run on daemon threads and the planner deadline timer is a daemon;
  non-daemon threads held the process open for up to 180 s.
- **Commands during shutdown** (2026-11-11): after SIGTERM or a run switch the old process keeps answering the admin port for several seconds (final snapshot, then up to 12 s for the streamer) while its bot no longer ticks, so `/status` answering does not mean the new process is up. A `POST /command` accepted then was lost (`{"ok": true}`, no `command` event, no effect). Now a command queued before the bot stopped is applied on the way out (a pause still writes its marker), one sent after gets HTTP 503 with the reason, and `/status` says `"stopping": true`.
- **LM Studio model residency** (2026-11-10): pimlo loads and unloads the slow and escalation models itself
  through LM Studio's REST API (`src/pimlo/lmstudio.py`: `GET /api/v1/models`, `POST /api/v1/models/load`,
  `POST /api/v1/models/unload`). At startup (before the first turn) and on every `set_models`, it loads each
  role's model that is not loaded yet, with the context length from its profile in
  `src/pimlo/model_profiles/` (Bonsai 9B 32768, 27B 65536, gemma 16384, Ornith 16384, qwen3.8-27b and its community merge 16384), then unloads the models
  it loaded that no role uses. A switch loads the new model first, hands it to the bot, waits for a running
  turn to finish, and only then unloads the old one. It never loads a model that already has an instance (a
  second load makes a duplicate instance named `<id>:2`), and never reloads a loaded model whose context
  differs from its profile. It unloads only instances it loaded itself, recorded in
  `<data_dir>/lmstudio_loaded.json` (apple: `~/.local/share/pimlo/lmstudio_loaded.json`), unless the
  environment variable `PIMLO_LMSTUDIO_UNLOAD_UNKNOWN=1` is set (default off), which lets it unload any model
  no role uses. A failed load logs `models_load_failed`; the bot keeps playing, and LM Studio loads the model
  "just in time" (JIT) on the first request, the old path, whose latency shows. Every 60 s pimlo reads the
  model list and logs `models_loaded` when the set of loaded instances changed. The load API has no
  GPU-offload field (HTTP 400 `unrecognized_keys` for any unknown key), so full offload still comes only from
  the per-model default config files on aspen; whether a REST load honours their `offloadRatio` is not verified.
  Why: a JIT load unloads the previously JIT-loaded model (`unloadPreviousJITModelOnLoad`, on). With the slow
  and escalation models both JIT-loaded, each escalation unloaded one and reloaded the other (next slow turn
  32-35 s instead of 7.7 s), and a JIT load picks its own GPU offload (how is not known): Ornith got 12 GPU
  layers while both Bonsai models were resident (40 tok/s, 7.6 s median turn) and all layers when loaded
  explicitly with `--gpu max` next to gemma (76 tok/s, 2.6 s). The manual `lms load` commands in
  `deploy/aspen/README.md` are now a fallback; the per-model default configs on aspen stay, because they are
  the only source of full GPU offload. Check with `lms ps` (an explicit load shows no TTL) and llama-server's
  `--n-gpu-layers` after a load (never print its full command line: it has `--api-key`). LM Studio logs no
  line for a JIT unload. aspen's memory pressure and swap alert through `deploy/aspen/aspen-memwatch.sh`
  (`docs/measurements/2026-11-aspen-memory.md`). LM Studio runs every model with 4 parallel slots sharing one KV cache (llama-server `--kv-unified`), so a model's context is the total over all requests running on it at once: Ornith at 8192 failed both requests whenever a second one arrived during a 5.8k-token turn ("Context size has been exceeded", 2026-11-10); the load API has no parallel field, so the fix is context (16384 holds two turns).
- **LM Studio logs** every request with the screenshot inline (~100 MB/day); pruned after 7 days by
  `deploy/aspen/com.bcraig.lmstudio-log-cleanup.plist`.
- **Movement summary** (`motion.py`): phase correlation between every 4th changed frame, no window. The game scrolls 1 px per frame and 1 px shifts read as zero, and a Hann window weighted the screen centre where a still player sprite sits (both read most movement as zero). A blank frame between comparisons or a correlation peak below 0.1 counts as "the screen changed completely". Accuracy and limits: docs/measurements/2026-11-dead-reckoning.md.
- **Worktree subagents** can't write files outside their worktree; have them return reports inline.
- **Hex addresses:** the brief shows addresses only as the placeholder `{hex_address}`, one X per hex digit of `Platform.address_digits` (`XXXX` for 16-bit addresses) — a concrete example, `C0F3`, leaked into the bot's world model as an object name ("robot at C0F3", 2026-11-10); `parse_address` must accept hex with or
  without `0x`. Python's `int(s, 0)` rejects bare hex, which silently broke every memory read and
  `name` op until it was fixed.
- **Runs:** each run's data lives in `~/.local/share/pimlo/runs/<id>/`; `runs/current` names the
  playing run. Switching exits the service with code 4 and the watchdog restarts into the new run.
  - If the current run's game isn't playable (missing ROM) or the pointer is broken, startup falls
    back to the newest playable run. Never let it crash-loop.
  - The run that is playing can't be archived.
  - **A pause survives a restart** (2026-11-11): pausing writes the empty marker `runs/<id>/paused` and resuming deletes it; a bot that starts with the marker present starts paused and logs `paused` again after `start`/`resume`. Before, the pause lived only in memory and a deploy restart during a pause played 72 turns until someone pressed Resume. A turn in flight at pause is discarded (and archived) as soon as it finishes, still paused, so `/status` `turn_in_flight` goes false then; before, it stayed true until the resume.
  - Per-run switches live in `runs/<id>/settings.json`. There are eighteen: `memory_diffs` (default
    on: the turn prompt lists the memory bytes that changed) and `affordances` (default on: the
    turn prompt shows the "On this screen before" line; when off, the brief's sentences about it
    are removed too, `brief.AFFORDANCE_TEXT`; recording continues while it is off),
    `goal_staleness` (default on: the stale-goal line), `repeat_presses` (default on: a press may
    carry `repeat`; see the repeat-presses gotcha), `movement_summary` (default off: the movement
    line; see the movement-summary gotcha), `press_outcomes` (default off: in the recent turns each press is marked "(changed)" or "(no change)", and the brief documents it in one sentence, `brief.PRESS_OUTCOMES_TEXT`; see the press-outcomes gotcha), `thinking` (default off: the model reasons before it answers; the request sends reasoning on and the reply limit rises from 1024 to `slow_brain.THINKING_MAX_TOKENS`, 4096, because LM Studio counts reasoning tokens against the limit; applies to the slow and the escalation model alike), `before_after` (default off: each turn sends two images, the screen the model saw on its previous finished turn and the current screen, and the closing line is `turn_closing_pair`; the brief's sentence about it is removed while off, `brief.BEFORE_AFTER_TEXT`; the first turn of a process has no earlier screen and sends one image), `button_labels_note` (default off: the brief says button
    names are only labels), `show_removed` (default off: under the notebook, the turn prompt lists
    the last 5 entries that left it, newest first, with how and when; the brief's sentence about it
    is removed while off, `brief.REMOVED_TEXT`), `halve_keeps_start` (default off: a stuck halving
    never lowers an entry below the 2 votes it started with; see Stuck escalations halve votes),
    `reflect` (default off: every `notebook.REFLECT_EVERY`, 50, turns is a review turn by the escalation model: the prompt lists all recent turns and closes with `turn_reflect`, the reply schema holds only a thought and notebook operations (`slow_brain.reflect_schema`), and no presses run; the count lives in memory, so a restart starts it again; the brief's sentence about it is removed while off, `brief.REFLECT_TEXT`), and the six game-fact switches `facts_location`, `facts_player_marker`, `facts_entities`,
    `facts_counters`, `facts_dwell` and `facts_names`, all default off (see the Game
    facts gotcha). `run_settings.DEFAULTS` is the authoritative list. Saved values win over the
    defaults, so older runs keep what they saved. A `settings.json` that still holds a deleted key
    (`forced_explore`, `rules_reminder`, `contradiction_marks`, `affordance_untried_first`,
    `facts_money`, `facts_badges`, `facts_party`, `facts_battle`) loads fine; the key is dropped and
    nothing is mapped to the new keys, so the defaults apply. The admin
    page writes it (`POST /settings`) and every turn reads it, so a flip applies from the next
    turn; when off, the brief's sentences about the memory list are reworded too
    (`brief.MEMORY_DIFF_TEXT`).
- **Operator chat:** messages live in `runs/<id>/operator.jsonl`.
  - `delivered` marker lines record what has reached the model, so pending messages survive
    restarts.
  - Up to 5 messages go out per turn, with 20 pending at most; a message is given up after 3
    failed turns.
  - A small model can invert an instruction: operator turns use the escalation model and must
    `reply`.
- `apple.local` doesn't resolve from hyperion; use `apple.local.example.com`.
- **History archive:** `PIMLO_HISTORY_DIR` (apple: `/Volumes/Data/pimlo/history`, the external SSD) holds
  `<run id>/` with gzipped old event segments (kept forever) and hourly per-turn records (prompt, raw
  answer, lossless frame; kept 90 days); unset, it is `runs/<id>/history/`. A path under
  `/Volumes/<name>/` is used only while that volume is mounted (an unmounted drive leaves a missing
  or stale plain folder that would put the archive on the internal disk); otherwise archiving is
  skipped with one `history_failed` and resumes by itself. Records link to turns by time; no event
  field carries them.
- **macOS privacy (TCC) on external drives:** the first time a launchd-started process touches a
  removable volume (`/Volumes/Data`), macOS shows a "Removable Volumes" consent dialog on apple's
  screen and holds the file call until someone answers it. The PR #22 deploy (2026-11-09 22:13)
  froze on its first turn this way: `tccd` logged `AUTHREQ_PROMPTING ...
  kTCCServiceSystemPolicyRemovableVolumes` for pimlo's Python, and the grant is attributed to the
  responsible binary, `/opt/homebrew/Cellar/uv/<version>/bin/uv`, so a `brew upgrade uv` asks
  again. ssh sessions are exempt, so testing over ssh lies (like the Local Network gotcha). The
  archive therefore writes on its own thread: a held call becomes one `history_failed` ("stalled"),
  never a hung turn. Check with `log show --predicate 'subsystem == "com.apple.TCC"' --last 30m`.
- **Screenshot scale** (`screen.scale_for`, 2026-11-11): the model's image is the screen at the integer
  scale nearest the one giving 480×432 (a 160×144 screen at ×3), at most ×3: 160×144 stays ×3, 320×224 is
  ×2 (640×448). A fixed ×3 made a 320×224 screen 960×672, about 630 image tokens against 210. An integer
  scale keeps every game pixel square and the grid on pixel edges; the grid is still every `grid_px` game
  pixels (`docs/measurements/2026-11-genesis-fixes.md`).
- **Memory-diff floods** (`memory.format_changes`, 2026-11-11): up to 80 changed bytes
  (`slow_brain.MEMORY_LIST_CAP`) are listed one per line as before. Past 80 the prompt gives the count, the
  3 largest blocks (8 or more changed bytes, at most 2 unchanged bytes between neighbours) as address
  ranges, and the 40 most isolated other bytes. Buffers change in blocks and state bytes mostly alone. A
  scene change on a 320×224 game changed 7,117 bytes, and the old list showed its 80 lowest addresses,
  all graphics data.
- **Archived frames** keep every game pixel up to 640×480 (`history.MAX_THUMB_W/H`); the old 256×240 cap
  stored 320×224 screens at 160×112.
- **Remote models and spend** (2026-11-11): a profile with `provider` and `price` makes its model remote
  (`model_profiles.is_remote`). Calls go to the profile's `base_url`; the model is never loaded or unloaded
  on LM Studio, and `ModelManager` makes no HTTP call when every role is remote. The profile names the
  key's environment variable (`api_key_env`), never the key: the value is read on each call from the
  environment, then `~/.config/pimlo/secrets.env`, and is never logged, put in an event or shown in an
  error. Remote requests send no `reasoning_effort` (the LM Studio thinking gotcha above does not apply);
  they send the profile's `reasoning_off`/`reasoning_on` fields only. The examples send
  `provider: {require_parameters: true}` so OpenRouter routes only to providers that honour
  `response_format`; a provider that rejects the schema shows as "planner returned HTTP 400: <message>".
  Each call's dollars go to `Spend` (`src/pimlo/spend.py`, `<data_dir>/spend.json`, per UTC day and per
  run). Before a turn starts, `_tick` logs `budget_paused` and then `paused` (the existing pause marker)
  when today's total has reached the cap and a role is remote. A turn already running still finishes, so
  spend can pass the cap by the cost of that turn. A call that fails before the provider reports usage (a
  timeout, a dropped stream, or a turn cut short by a restart) is not counted at all, so the provider's own
  dashboard is the authority.
- **Remote schema, trailing text, provider errors, caching** (2026-11-12): a profile with
  `"strict_schema": true` gets the strict form of the reply schema (`slow_brain._strict`: every key
  listed in `required`, optional ones nullable, the fast question's options one field per button) and
  `json_schema.strict: true`; OpenAI's strict mode refuses the plain schema with HTTP 400, and Anthropic
  refuses the strict one ("compiled grammar is too large"), so it is per profile, never for every remote
  model. Every model's parser reads null as absent (`_drop_nulls`). A reply whose first JSON object is
  followed by more text uses that object and the turn gets "your reply had text after the JSON; it was
  ignored" (`PlanResult.trailing_text`); nothing else is salvaged. HTTP and stream errors show
  OpenRouter's `error.metadata.raw` (the provider's real reason; OpenRouter's own message is often only
  "Provider returned error"), key redacted. `system_cache_control` in a profile puts that
  `cache_control` on the system prompt: Anthropic models on OpenRouter cache only with an explicit
  marker (haiku: 5,361 of 6,807 prompt tokens cached, $0.00027 a turn). gpt-6-luna is not working yet:
  even on OpenAI in strict mode 2 of 4 replies were not fully valid
  (`docs/measurements/2026-11-frontier-fixes.md`).

## Where to look

| Need | Look at |
|---|---|
| What the bot sees and may do | `src/pimlo/brief.py`, `slow_brain.py` (`build_prompt`, `SCHEMA`) |
| Console facts (buttons, fps, screen, memory map, timings) | `src/pimlo/platform.py`, `emulator.py` (`MEMORY_MAPS`, `core_system`) |
| Every prompt text, overrides, what the model got last | `src/pimlo/prompts.py` (registry; overrides in `<data_dir>/prompts/<id>.txt`, read every turn), `runs/<id>/last_prompt.json` |
| Why a decision was made | the spec ("Decided by the owner"), plan "Rulings", `tasks/lessons.md` |
| What's left | `tasks/todo.md` |
| Live behaviour | apple `~/.local/share/pimlo/runs/<id>/events.jsonl` (`runs/current` names the run), admin `/events` |
| Operator conversation | `runs/<id>/operator.jsonl`, admin `/chat` |
| What pimlo saw, thought and did at turn N | `uv run python -m pimlo.replay <run_dir> --turn N` (or `--at TIME`, `--list`, `--png out.png`); `docs/measurements/2026-11-run-log.md` |
| Model performance | `docs/measurements/2026-11-fast-vision.md`, `2026-11-bonsai-*.md` |
| Whether a change helped play | `docs/measurements/2026-11-memory-tools.md`, `2026-11-operator-chat.md` (method: 16-min windows, screenshots every 2 min) |
| How far the view moved (movement line) | `src/pimlo/motion.py`, `docs/measurements/2026-11-dead-reckoning.md` |
| Repetition, stuck trips by cause, 27B use | `docs/measurements/memory_tools.py thoughts`, `2026-11-memory-tools-2.md` |
| What each press did on a screen | `src/pimlo/affordances.py`, `runs/<id>/affordances.json`, `docs/measurements/2026-11-affordances.md` |
| Notebook belief vs screen evidence | `docs/measurements/2026-11-evidence-over-belief.md`, `docs/measurements/evidence_replay.py` |
| Image scale, repeat presses | `docs/measurements/2026-11-move-and-see.md` |
| Whether a model can see what a press did; comparing settings over several short runs | `docs/measurements/eye_test.py`, `docs/measurements/short_bench.py`, `docs/measurements/2026-11-sight-first.md` (never bench against the model the live stream is using: they share its context) |
| Which models aspen keeps loaded, GPU offload, memory alerts | `deploy/aspen/README.md`, `docs/measurements/2026-11-aspen-memory.md`, `src/pimlo/lmstudio.py` (loading), the admin Models card and `models_loaded` events |
| Stream overlay (layout, toast, journey strip) | `src/pimlo/overlay.py`, `src/pimlo/journey.py`, `docs/measurements/2026-11-stream-redesign.md` |
| Remote models, cost, daily cap | `src/pimlo/model_profiles/` (provider, price), `src/pimlo/planner_client.py`, `src/pimlo/spend.py`, `<data_dir>/spend.json`, docs/measurements/2026-11-frontier-fixes.md (strict schema, caching) |
