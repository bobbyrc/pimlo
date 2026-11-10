# AGENTS.md — working on pimlo

Read this before changing anything. [README.md](README.md) explains what pimlo is and how it runs;
this file is the rules, conventions and traps. The binding design is
`docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`; when this file and the spec
disagree, the spec wins and this file should be fixed.

## Owner rules (binding — do not reinterpret)

1. **The bot learns the game itself.** Nothing may set it up for success: no game names, maps,
   characters, strategies, RAM addresses or genre hints may reach a model. Game data lives only in
   `src/pimlo/games/` and is never imported by product modules (`tests/test_no_game_knowledge.py`).
   **Facts carve-out (owner ruling 2026-11-10):** the game integration may supply plain facts about the
   current state (area and position, party, which figure is the player, money, badges, battle state),
   shown each turn as one "Game facts" block, each fact behind its own run setting `facts_<key>`; the
   product adds a generic time-in-area line (`facts_dwell`). Facts describe; never strategies, solutions,
   hints about what to do next, milestones or next goals. Product code still contains no game words: it
   renders what the game's probe supplies (`src/pimlo/game_facts.py`). The end goal stays that the bot
   works these out from the video, so every fact can be switched off.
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
   toggleable). Under the overnight mandate (2026-11-10), toggleable generic aids are approved:
   contradiction marks and the untried-first affordance wording (both per-run switches, default off:
   the 2026-11-10 replay showed no benefit), repeat presses (a press may carry `"repeat": N`, run
   until a repetition leaves the screen unchanged; approved 2026-11-10 under the overnight mandate,
   behind the run setting `repeat_presses`), and the movement summary (how far the view scrolled, in
   grid cells, over the last 10 turns and since the goal was set, measured from frames by phase
   correlation; approved 2026-11-10 under the owner's overnight mandate, run setting
   `movement_summary`, default off, for owner review). Anything else that helps the bot needs the
   owner's approval.
   **Owner review required (built default off, 2026-11-10):** the forced exploration tap (run setting `forced_explore`; see Gotchas, Forced exploration, and its RISK) and the button-labels brief sentence (`button_labels_note`).
   **The harness never issues inputs (owner ruling 2026-11-10):** the model presses every button.
   `forced_explore` goes against this: it stays off and is not to be extended; its code stays until the
   owner decides to remove it. **Game facts** (rule 1's carve-out, 2026-11-10) are approved, per-fact
   switches `facts_*`: location, party, player marker and dwell on; money, badges and battle off.
7. **Models:** Bonsai 2 9B is the default slow brain. The escalation model is Gemma 4 26B
   (`google/gemma-4-26b-a4b-qat`, set by the owner), used when the bot is stuck twice in a row and on
   every turn that carries a new operator message; thinking off. Other local models on aspen may be tried and measured the same way.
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
    - fast layer: `fast, handback`;
    - harness: `explore` (`button`, `turns`; the forced exploration tap, run setting `forced_explore`, owner review required);
    - stuck flag and notebook: `stuck, notebook_drop`;
    - repeat presses: `repeat` (`buttons`, `of`, `ran`, `stopped`: unchanged|limit; one per repeat press, logged when it ends; logged only, the overlay ignores it).
    - admin commands: `command, command_failed, paused, resumed_play, run_switch, prompt_edit,
      setting` (`prompt_edit` has `id` and `action` set|reset; `setting` has `name` and `value`,
      one per flip of a per-run switch; both logged only, never shown on stream);
    - operator chat: `operator, reply, operator_dropped, operator_undeliverable`.
    - history archive: `history_failed` (`error`; logged once per outage, e.g. the archive drive is not mounted).
  - Runs written before the look → turn rename (2026-11-09) use `look_start, look, look_failed,
    look_discarded`; product readers map them with `progress.event_kind` (the standalone scripts in
    `docs/measurements/` keep their own copy of the map), and old files are never rewritten.
  - **`turn` fields:** `thought, buttons, expect, notebook_ops, goal, model, latency_s, problems`.
  - **`turn_start` fields:** `model, escalated, screen_changed` (whether the screen changed since the previous turn), `screen_new` (this turn's screen was never seen before), `screen_seen` (times it was seen before).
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

## Gotchas (each one cost time)

- **LM Studio thinking:** Bonsai is a thinking model. Send `reasoning_effort: "none"`; `"off"`
  returns HTTP 400 and `"low"/"medium"` are silently ignored (27B then took 20+ min per call).
- **Response schema keys:** the slow-brain SCHEMA sets `additionalProperties: false` everywhere;
  without it the escalation model (gemma-4-26b) misspelled "notebook" and "expect" in 49 of 55
  replies, and those turns silently lost their ops. `parse()` also maps near-miss keys
  (`slow_brain.normalise_keys`) and reports each unknown key as a problem. A new reply field or
  op key must be added to SCHEMA, or the model cannot send it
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
- **stable-retro:** the PyPI wheel has no Game Boy core (pinned source build). There is no console
  reset that keeps cartridge RAM (`env.reset()` restores the initial state and wipes the save).
  The bundled `start.state` is gzip-compressed.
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
  `SETTLE_FRAMES` (30) game frames, whatever started it (stuck flag, timer, operator, hand-back);
  only while the notebook holds a fast question do those triggers skip it. Games take 5-25 frames to
  show a press, so a screenshot taken at once showed the pre-press screen and the bot saw each menu
  toggle a turn late.
- **Repeat presses** (`buttons.REPEAT_SETTLE`, 16): each repetition waits at least 16 idle frames
  before the exact frame check, whatever its own wait. Checked at once, a step still animating hid
  119 of 122 walls; with the settle, indoors caught every wall and outdoors 165 of 260 (animated
  tiles; a miss only costs time). The press is logged once (stuck flag counts it as one press; the
  affordance key is the plain label). Exact equality never gave a false stop in 222 moves
  (`docs/measurements/2026-11-move-and-see.md`).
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
- **Rules reminder and stale goal** (added 2026-11-10 under the owner's overnight mandate; per-run
  switches `rules_reminder` (default off) and `goal_staleness` (default on), pending review):
  on a turn whose screen is new, the turn prompt quotes the brief's RULES paragraph (taken from the
  effective brief, so an override applies; without a RULES heading it points at the section
  instead). In a fresh run the 9B met the naming menu as a new screen and took a preset name that
  same turn. `StuckFlag` counts stuck trips and turns under the current goal topic
  (`goal_trips`, `goal_age`); from 3 trips on, every turn says how long the goal has held and asks
  for a goal that aims at something different. Live fixation stretches reached 3 trips at turn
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
- **Forced exploration** (owner review required; built default off, run setting `forced_explore`):
  after every 4th consecutive turn on one screen (a "stay", matched by screen fingerprint within 4
  bits), the harness appends one tap (held 8 frames) after the bot's own presses. The tap is a
  button not pressed alone during this stay, the least-pressed one first, ties in button order. It
  repeats every 4 turns until every button has been pressed alone there. No tap while the fast loop
  is active or on discarded or failed turns. Logged as `explore`; constants `EXPLORE_EVERY` and
  `EXPLORE_HOLD` in `bot.py`.
  - **RISK:** a forced tap can make an irreversible choice the model never intended: an A on a
    yes/no prompt or a name list picks an answer, and a B on a text-entry screen deletes typed
    characters. Mistakes stand (rule 5), so this ships off for the owner to decide. On the
    2026-11-10 night-bench data (the 663 simulated taps), 227 landed on turns whose thought matched
    a broad keyword proxy (menu, option, confirm, question, "?"), mostly ordinary menus and
    dialogue. A strict proxy (question, ask, choice, choose, name, naming, yes/no) flagged 15; read
    one by one, 2 of those were A taps on a name-choice list (treatment turn 140, ARM3 turn 1022)
    that would have picked a name the model had not chosen. The model never chose those names; they
    would have stood.
  - **Evidence:** at K=4 the bot itself pressed an untried button on 2-18% of its trip turns (turns
    at dwell 4, 8, ...). At dwell 4 or more, a first-ever press of an untried button left the screen
    43-68% of the time, versus 2-13% for turns that only repeated tried buttons. Offline, the rule
    would have tapped the button that really ended the stay earlier in 58 of 126 clean exits, saving
    about 1,400 of 5,778 turns (an optimistic proxy), with 663 taps. Emulator: one A or B tap
    advanced ARM3's intro dialogue (the bot spent 74 turns there), while on treatment's stairs A, B
    and SELECT did nothing. See `docs/measurements/2026-11-forced-exploration.md`.
  - **Limits:** the tap runs in the same turn as the bot's presses, so the affordance memory records them together (e.g. "UP then B") and that turn gives no on-its-own evidence for UP; recording UP alone would credit B's effect to UP. A failed or discarded turn still uses up its slot (turn 4 failing means the next tap is at turn 8).
- **Game facts** (`game_facts.py`; probe result keys `facts` and `xy`): the probe runs every 8 frames on
  the game thread and the progress collector keeps the latest valid result's facts and (area id, x, y); a
  turn shows them as they were at most 7 frames before its screenshot (after the 30-frame settle nothing
  has moved). An invalid probe (game not started) or a probe disabled by an error shows no facts. A game
  fact whose key has no `facts_<key>` run setting is never shown: a new fact needs an entry in
  `run_settings.DEFAULTS` and a switch in `admin_static/app.js`. The dwell line counts turns since the
  area id last changed and the positions over the last 200 of them; it lives in memory, so a restart
  starts it again. The player marker reads the player sprite's screen position and is left out while
  the sprite is not drawn (image index 0xFF, e.g. under the save menu) or in battle. Facts never feed the
  stuck flag, action memory or anything else. Measurements: `docs/measurements/2026-11-game-facts.md`.
- **Stream audio:** the game loop writes samples to `runs/<id>/audio.bin`; the streamer is the
  clock and writes exactly rate/fps samples per video frame through a writer thread (one thread
  writing both ffmpeg pipes can deadlock).
- **Child processes:** the streamer exits when its parent changes (otherwise an orphan keeps the
  Twitch connection and the next ffmpeg exits 251 — Twitch allows one connection per key). The
  service waits 12 s before SIGKILL so the streamer can reap ffmpeg first.
- **Threads at exit:** turns run on daemon threads and the planner deadline timer is a daemon;
  non-daemon threads held the process open for up to 180 s.
- **LM Studio model residency** (2026-11-10): pimlo never loads or unloads models. A request naming a model that
  is not loaded makes LM Studio load it "just in time" (JIT), and its setting `unloadPreviousJITModelOnLoad` (on)
  unloads the previously JIT-loaded model. With the slow and escalation models both JIT-loaded, each escalation
  unloaded one and reloaded the other (next slow turn 32-35 s instead of 7.7 s), and a JIT load picks its
  own GPU offload (how is not known): Ornith got 12 GPU layers while both Bonsai models were resident (40 tok/s,
  7.6 s median turn) and all layers when loaded explicitly with `--gpu max` next to gemma (76 tok/s, 2.6 s).
  Keep the slow and escalation models loaded explicitly
  (`lms load`, no TTL) with full offload, unload models no role uses, and keep their per-model default configs;
  commands in `deploy/aspen/README.md`. LM Studio logs no line for a JIT unload: check `lms ps` (an explicit load
  shows no TTL) and llama-server's `--n-gpu-layers` (never print its full command line: it has `--api-key`).
  aspen's memory pressure and swap alert through `deploy/aspen/aspen-memwatch.sh`
  (`docs/measurements/2026-11-aspen-memory.md`).
- **LM Studio logs** every request with the screenshot inline (~100 MB/day); pruned after 7 days by
  `deploy/aspen/com.bcraig.lmstudio-log-cleanup.plist`.
- **Movement summary** (`motion.py`): phase correlation between every 4th changed frame, no window. The game scrolls 1 px per frame and 1 px shifts read as zero, and a Hann window weighted the screen centre where a still player sprite sits (both read most movement as zero). A blank frame between comparisons or a correlation peak below 0.1 counts as "the screen changed completely". Accuracy and limits: docs/measurements/2026-11-dead-reckoning.md.
- **Worktree subagents** can't write files outside their worktree; have them return reports inline.
- **Hex addresses:** the brief shows addresses only as the placeholder `XXXX` (4 hex digits) — a concrete example, `C0F3`, leaked into the bot's world model as an object name ("robot at C0F3", 2026-11-10); `parse_address` must accept hex with or
  without `0x`. Python's `int(s, 0)` rejects bare hex, which silently broke every memory read and
  `name` op until it was fixed.
- **Runs:** each run's data lives in `~/.local/share/pimlo/runs/<id>/`; `runs/current` names the
  playing run. Switching exits the service with code 4 and the watchdog restarts into the new run.
  - If the current run's game isn't playable (missing ROM) or the pointer is broken, startup falls
    back to the newest playable run. Never let it crash-loop.
  - The run that is playing can't be archived.
  - Per-run switches live in `runs/<id>/settings.json`. There are nineteen: `memory_diffs` (default
    on: the turn prompt lists the memory bytes that changed) and `affordances` (default on: the
    turn prompt shows the "On this screen before" line; when off, the brief's sentences about it
    are removed too, `brief.AFFORDANCE_TEXT`; recording continues while it is off),
    `rules_reminder` (default off: new screens quote the brief's RULES; a 10-vs-10 replay of the
    naming turn showed no effect, `docs/measurements/2026-11-focus-shift.md`), `goal_staleness`
    (default on: the stale-goal line), `repeat_presses` (default on: a press may carry
    `repeat`; see the repeat-presses gotcha), `contradiction_marks` (default off; a 30-record replay showed no benefit,
    docs/measurements/2026-11-evidence-over-belief.md: a notebook entry naming a
    button that, pressed alone on this screen, did nothing 5+ times and never anything else gets the
    note "(on this screen: X → nothing changed N×)"; the brief's sentence about it is removed while
    off, `brief.CONTRADICTION_TEXT`) and `affordance_untried_first` (default off; no benefit in the
    same replay, slightly more presses of the failed button: the "On this screen
    before" line leads with untried buttons and counts, without naming, the press sets that only did
    nothing), `movement_summary` (default off: the movement line; see the movement-summary gotcha),
    `forced_explore` (default off, owner review required, not to be extended: see Forced
    exploration), `button_labels_note` (default off: the brief says button names are only labels),
    `show_removed` (default off: under the notebook, the turn prompt lists the last 5 entries that
    left it, newest first, with how and when; the brief's sentence about it is removed while off,
    `brief.REMOVED_TEXT`), `halve_keeps_start` (default off: a stuck halving never lowers an entry
    below the 2 votes it started with; see Stuck escalations halve votes)
    and the seven game-fact switches `facts_location`, `facts_party`, `facts_player_marker`,
    `facts_dwell` (default on), `facts_money`, `facts_badges`, `facts_battle` (default off; see
    the Game facts gotcha). `run_settings.DEFAULTS` is the authoritative list. The admin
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

## Where to look

| Need | Look at |
|---|---|
| What the bot sees and may do | `src/pimlo/brief.py`, `slow_brain.py` (`build_prompt`, `SCHEMA`) |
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
| Why the harness may tap a button, its risk | `docs/measurements/2026-11-forced-exploration.md`, `forced_exploration.py` |
| Which models aspen keeps loaded, GPU offload, memory alerts | `deploy/aspen/README.md`, `docs/measurements/2026-11-aspen-memory.md` |
