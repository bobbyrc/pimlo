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
   stats, the counters it keeps), shown each turn as one "Game facts" block, each fact behind its own run
   setting `facts_<key>`; the product adds a generic time-in-area line (`facts_dwell`). The game's
   probe returns typed records, never sentences; `src/pimlo/game_facts.py` writes every word the model
   sees. Names the game supplies show only behind `facts_names`. All facts default off. Facts describe, as
   plain statements with no imperatives; never strategies, solutions, hints about what to do next,
   milestones or next goals. Product code still contains no game or genre words: genre concepts (a
   party, levels, HP, battles) are data a plug-in supplies, never product vocabulary. The end goal stays that the bot works these out from the video, so
   every fact can be switched off.
2. **Interface documentation is not game knowledge.** The models must be told they are playing a
   game, that the goal is to beat it, exactly how presses work, and every tool they can use (with
   examples). A model that cannot use its own tools from the prompt alone is a bug in the prompt.
   (This was gotten wrong once — see `tasks/lessons.md`.)
3. **Game- and model-agnostic.** "If anything is model or game specific, I want to refactor it. pimlo
   should be able to play any game loaded into the emulator on any model." (owner). That means any
   console whose core is in the stable-retro build, any genre, and any model, local or remote.
   Console facts come from the Platform, model differences from data in `src/pimlo/model_profiles/`,
   game data only from an integration. Anything game-, genre-, console- or model-specific in product
   code is a bug to refactor. Prompts say "on an emulator", never a console name.
4. **Player name is "pimlo".** Don't add rules about other names.
5. **No rewinds; mistakes stand.** Save states are only for crash recovery and tests, never to undo
   a bad move. **RAM is read-only.** **Exception, battery files (owner ruling D3, 2026-11-12):** at
   power-on the emulator service may load the game's own battery save file into cartridge save RAM,
   the way a real cartridge keeps its save. Never mid-play, never by the model or any MCP tool. The
   battery file is written atomically on stop, on unload and periodically.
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
   **Standing mandate (owner, 2026-11-17):** a new generic aid that beats the defaults on the
   benchmark (verdict `win`, `docs/proposals/self-improvement-loop.md`) may be switched on by default
   without asking first; each one is appended here, dated, "on by default under the owner's standing
   mandate, 2026-11-17", with its bench result, for the owner's later review. Rules 1-5 and 7-10 stay
   binding: a change that would need one of them relaxed is written up in `docs/proposals/` for the
   owner instead of built. Loop wins so far: none.
   **Owner review required (built default off):** the button-labels brief sentence
   (`button_labels_note`, 2026-11-10), per-press outcomes in the recent turns (`press_outcomes`,
   2026-11-11; its A/B showed no visible effect on play), the list of recently removed notebook
   entries (`show_removed`) and halving that keeps an entry's starting votes (`halve_keeps_start`),
   `thinking_escalated`, `press_cap`, `press_locations` and `fixed_region` (approved 2026-11-12 from the
   input-effects investigation, `docs/measurements/2026-11-input-effects.md`), and `screen_now`
   (built 2026-11-12 under the owner's ruling on `docs/measurements/2026-11-learning-aids.md`; bench before use).
   **Sight-first switches** (owner-approved 2026-11-11, default off until benched): `thinking`,
   `before_after`, `reflect`.
   **The harness never issues inputs (owner ruling 2026-11-10):** the model presses every button.
   `forced_explore` was deleted 2026-11-10; `rules_reminder`, `contradiction_marks` and
   `affordance_untried_first` are deleted too. **Game facts** (rule 1's carve-out, 2026-11-10) are
   approved, per-fact switches `facts_*` (location, player marker, entities, counters, dwell, names),
   all off by default.
7. **Models:** a model's sampling, load settings and provider are data in its profile in
   `src/pimlo/model_profiles/`. Current practice: the slow brain is Ornith (`ornith-1.5-35b-a3b`,
   context 16384; the code default is still Bonsai 2 9B), and the escalation model is Gemma 4 26B
   (`google/gemma-4-26b-a4b-qat`, set by the owner), used when the bot is stuck twice in a row and on
   every turn that carries a new operator message; thinking off. Other models may be tried and
   measured the same way (Qwen3.8-27B as escalation was 5x slower and no better on the Genesis run).
   pimlo loads and unloads its role models on LM Studio itself; the admin page hot-swaps models per
   role without a restart. Remote frontier models (OpenRouter, or any OpenAI-compatible key) may be
   used in either role for comparison (owner, 2026-11-11), under a daily dollar cap that pauses the
   run (default $10, editable in the admin).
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
- Ask the owner before: posting issues/comments, deleting models or files you didn't create,
  rebooting machines, installing system-level (sudo) things.
- Allowed without asking: merging any PR (owner, 2026-11-11), opening PRs (owner, 2026-11-12), committing and pushing the working branch, restarting pimlo on apple to
  deploy, streaming to Twitch (it is pimlo's channel), installing user-level LaunchAgents.
- Stop processes by PID, never `pkill`/`killall` by pattern. On apple the service shows as
  `.../Python.app/Contents/MacOS/Python -m pimlo.service` (capital P) — a grep for `python -m`
  misses it. Prefer `launchctl kickstart -k` / `bootout` for the LaunchAgent.
- Tests and scripts write only to temp/run dirs passed in, never `~/.local/share/pimlo`.
- A permission denial is final: report it, don't route around it.

## Machines

| Host | Role | Notes |
|---|---|---|
| hyperion | development (M1 Max) | repo worktrees; ROMs present; ffmpeg present |
| apple | runtime (M4, 16 GB) | `~/code/pimlo`; LaunchAgent `com.bcraig.pimlo.agent`; also runs GitHub runners and openclaw |
| aspen | LM Studio (M5 Pro, 64 GB) | port 1234, API token; `~/.lmstudio/bin/lms`; Tailscale `100.64.0.1`; pimlo loads its role models (now Ornith `ornith-1.5-35b-a3b` and `google/gemma-4-26b-a4b-qat`, 16384 context each); per-model default configs hold context and GPU offload; memwatch alert job (its ntfy token is unresolved: posts get 401) |

SSH: `ssh apple`, `ssh aspen` (BatchMode works). `apple.local` doesn't resolve from hyperion; use
`apple.local.example.com`. Host health: Beszel hub on sequoia.

## Conventions

- **Python 3.12, uv.** `uv run pytest -q` must stay green; add a test with every behaviour change
  (TDD is the norm here). Markers `rom`, `laya`, `aspen` are excluded by default.
- **Never-raise boundaries:** `SlowBrain.take_turn`, `FastLoop.step`, `Notebook.apply` turn bad model
  output into feedback strings, never exceptions. Keep it that way; the bot runs unattended for 24 h.
- **Crash = restart + resume.** Unexpected exceptions in the bot loop log a `fatal` event (with
  traceback) and exit; the watchdog restarts and the bot resumes from the newest snapshot. Don't add
  catch-alls that hide bugs.
- **Atomic files:** write temp + `os.replace` for anything another process reads.
- **Branches and commits:** work on a feature branch, never directly on `main`; merging a PR needs
  no approval (see Safety). End commits with the co-author attribution your harness gives.
- **Process:** plans in `docs/superpowers/plans/`, executed with subagent-driven development; per-
  plan ledgers and briefs in `.superpowers/sdd/<plan>/` (gitignored — local only). Record decisions
  as `Ruling Rn: what — why — cost if wrong`. Keep `tasks/todo.md` current and add to
  `tasks/lessons.md` after any correction from the owner.
- **Measurements** and experiment results go in `docs/measurements/` with the exact command to
  rerun. Never bench against the model the live stream is using: they share its context.
- **Console facts come from the Platform** (`src/pimlo/platform.py`): the loaded stable-retro core
  supplies the buttons, frame rate, screen size and readable memory (`emulator.MEMORY_MAPS` narrows a
  core's map where it maps more than the game's RAM). Everything console-dependent is derived from it
  and filled into the brief (`brief.platform_values`), the turn prompt and the reply schema
  (`slow_brain.schema(platform.buttons)`) every turn: the grid every `grid_px` pixels (about 10 cells
  across, a multiple of 8: 16 at 160 px wide, 32 at 320), the address width (`address_digits`), and
  every timing, chosen in seconds and converted with the core's fps, rounded up: settle 0.5 s,
  repeat settle 0.26 s, hold up to 1 s, wait up to 2 s, a tap 0.13 s. With no known memory map the
  brief says memory reads are not available and read and name ops are refused.
- **Model facts come from profiles** (`src/pimlo/model_profiles/<id with / as __>.json`, keyed by
  the `model` field inside): sampling for thinking off and on (`reasoning_off`, `reasoning_on`), the
  LM Studio `load` settings (context length), and for a remote model `provider` (`base_url`,
  `api_key_env`), `price`, `strict_schema`, `compact_schema` and `system_cache_control`. A new model needs a profile,
  never a code branch.
- **Prompts** live in the registry `src/pimlo/prompts.py`; the owner can override any text in the
  admin (`<data_dir>/prompts/<id>.txt`, read every turn). Whatever reached the model last is in
  `runs/<id>/last_prompt.json`.

### Events contract

`runs/<id>/events.jsonl`: one JSON object per line with `t` and `kind`; every event goes through
`Bot._event`. It is the contract between bot, overlay and admin. If you add or rename a field,
update `overlay.py`'s `EventFollower` and its tests in the same change. The overlay reads
`start, turn_start, turn_early, turn, escalate, turn_failed, turn_discarded, fast, operator,
reply, stuck, paused, resumed_play, command`; every other kind is logged only.

| Group | Kinds (fields besides `t`, `kind`) |
|---|---|
| lifecycle | `start` (resumed, fast), `resume` (snapshot), `resume_fresh`, `snapshot` (file, bytes), `fatal` (error, traceback) |
| turns | `turn_start`, `turn_early` (thought, buttons, frames (per press, aligned with buttons: (hold + wait) × repeat): logged when a turn's presses start before its reply ends; the overlay shows them at once, and the later `turn` is unchanged and still counts the turn), `turn`, `turn_failed` (error, retry_in_s), `turn_discarded` (reason: paused), `escalate` (reason, only when `operator`), `reflect` (ops: the number of notebook operations in a review turn; logged right before that turn's `turn`; a review turn uses the escalation model without an `escalate` event) |
| fast layer | `fast` (buttons, probs, latency_ms), `handback` (reason) |
| stuck flag, notebook | `stuck` (reason: `repeat` 6 identical presses that each left the screen unchanged (an unknown outcome counts), `unchanged` 20 presses without a new turn screen or named-byte change, `goal` 200 turns under one goal topic), `notebook_drop` (ids) |
| repeat presses | `repeat` (buttons, of, ran, stopped: unchanged\|limit; one per repeat press, when it ends) |
| admin | `command` (name, args), `command_failed` (name, error), `paused`, `resumed_play`, `run_switch` (from, to), `prompt_edit` (id, action: set\|reset), `setting` (name, value: one per flip of a run switch, and `daily_cap_usd` with a number when the cap changes) |
| operator chat | `operator`, `reply`, `operator_dropped`, `operator_undeliverable` (text), `operator_expired` (text, shown_turns: the latest instruction stopped being shown) |
| models | `models_loaded` (models: list of {model, instance_id, context_length, by_pimlo}; loaded: model ids this step loaded; unloaded: instance ids it unloaded; at startup and whenever the set of loaded instances changes), `models_load_failed` (model or null, error) |
| emulator service | `emulator_restart` (reason: `died`\|`hung`, pid: the worker that died or was killed, restart_s, resumed_frame: the worker frame the restored crash snapshot was taken at, null when it restarted from power-on; only with run setting `emulator_service`, logged only) |
| budget | `budget_paused` (day, today_usd, run_usd, cap_usd; followed by `paused`), `spend_save_failed` (error) |
| errors kept going | `history_failed` (error; once per outage), `restore_failed` (file, error), `snapshot_failed`, `progress_failed`, `frame_sink_failed`, `turn_png_failed`, `notebook_load_failed`, `notebook_save_failed`, `operator_save_failed`, `screens_load_failed`, `screens_save_failed`, `affordances_load_failed`, `affordances_save_failed` (error) |

- **`turn`:** thought, presses (count), buttons, expect, notebook_ops, ops (count), goal, model,
  escalated, latency_s, ttft_s, finish_reason, prompt_tokens, completion_tokens, problems, cost_usd.
  `ttft_s` is the seconds until the first streamed token (a model load shows as a spike there);
  `finish_reason` is the server's reason for ending the reply (`stop`, `length`); both null when
  unknown. `cost_usd` is the dollars for the turn's planner calls (provider-reported `usage.cost`,
  else profile prices; 0 for local models).
- **`turn_start`:** model, escalated, screen_changed (since the previous turn), screen_new (never seen
  before), screen_seen (times seen before), press_outcomes (the previous turn's presses in `buttons`
  order: whether the screen changed over each, a list of booleans; null on the first turn of a
  process, a turn without presses, or a count mismatch; recorded whatever the run setting says).
- **Old names:** runs written before the look → turn rename (2026-11-09) use `look_start, look,
  look_failed, look_discarded`; product readers map them with `progress.event_kind` (the scripts in
  `docs/measurements/` keep their own copy), and old files are never rewritten. `explore` (`button`,
  `turns`) appears only in old runs; nothing writes it since 2026-11-10.
- **Progress format** (`progress.json`, `progress.jsonl`) is version 2 (`turns`/`turn_failures`).
  Version 1 said `looks`/`look_failures`; readers go through `progress.upgrade_progress` /
  `upgrade_sample`, and the collector rewrites a v1 progress.json as v2 on startup.
- **Admin `/status`:** frame_no, paused, stopping, turn_in_flight, fails, slow_model,
  escalation_model, fast_enabled, started_t, screens_seen, operator_pending, spend (day, today_usd,
  run_usd, cap_usd), plus run, stream_alive, stream_on, stream_restarts and settings from the service.
  `stream_on` is false while the run has the marker `runs/<id>/stream_off` (admin menu "Go off air",
  commands `stream_off`/`stream_on`): the streamer child is stopped and not respawned, play goes on.
  `stopping` is true once the bot has stopped (shutdown or run switch); `POST /command` then gets
  HTTP 503.

### Run settings

Per-run switches in `runs/<id>/settings.json`; `run_settings.DEFAULTS` is the authoritative list
(twenty-four). The admin's Experiment page writes them (`POST /settings`) and every turn reads them, so
a flip applies from the next turn (except `emulator_service`,
read once at start: a flip applies on the next restart).
The self-improvement loop flips a default only on a benchmark win (rule 6's standing mandate) and
lists it in `bench/adopted.json`, which the bench runner applies to the live run.
Saved values win over defaults; unknown keys (deleted switches
such as `forced_explore`, `rules_reminder`, `contradiction_marks`, `affordance_untried_first`,
`facts_money`, `facts_badges`, `facts_party`, `facts_battle`) are dropped on load. A new switch needs
an entry in DEFAULTS and in `admin_static/app.js` `RUN_SETTINGS` with a `group` and a `def` equal to
its default.

| Switch | Default | What it does |
|---|---|---|
| `memory_diffs` | on | the turn prompt lists the memory bytes that changed; off rewords the brief (`brief.MEMORY_DIFF_TEXT`) |
| `affordances` | on | the "On this screen before" line; off removes its brief sentences (`brief.AFFORDANCE_TEXT`); recording continues |
| `goal_staleness` | on | the stale-goal line (see Stuck flag) |
| `repeat_presses` | on | a press may carry `"repeat": N` |
| `press_cap` | off | reply schema `maxItems` is `run_settings.PRESS_CAP` (3) instead of 12, and the brief's number via `brief.with_press_cap` |
| `movement_summary` | off | how far the view scrolled, in grid cells (see Movement summary) |
| `fixed_region` | off | when the picture scrolled, a line naming the grid cells that stayed in place (left out when it did not scroll); it compares the screens at the start of consecutive turns (settled, except while the notebook holds a fast question, when turns start on a timer) (FixedRegion keeps the last 5 such turns and needs 3 that agree); brief sentence `brief.FIXED_REGION_TEXT` |
| `press_locations` | off | each recent press marked with the grid cells that changed over it; brief sentence `brief.PRESS_LOCATIONS_TEXT` |
| `press_outcomes` | off | each recent press marked "(changed)" / "(no change)", plus one brief sentence (`brief.PRESS_OUTCOMES_TEXT`) |
| `thinking_escalated` | off | reasoning on only for escalated turns (stuck twice, or an operator message); with `thinking` on every turn thinks; no brief sentence |
| `thinking` | off | reasoning on for both roles; reply limit rises from 1024 to `slow_brain.THINKING_MAX_TOKENS` (4096), because LM Studio counts reasoning tokens against it |
| `before_after` | off | two images per turn: the screen of the previous finished turn and the current one; closing line `turn_closing_pair`; brief sentence `brief.BEFORE_AFTER_TEXT`; the first turn of a process sends one image |
| `button_labels_note` | off | the brief says button names are only labels |
| `emulator_service` | off | the emulator core runs in its own supervised worker process (`emulator_service.ServiceEmulator`; see Emulator service); read once at start, so a flip applies on the next restart |
| `show_removed` | off | the last 5 entries that left the notebook, newest first, under it (outside the cap); brief sentence `brief.REMOVED_TEXT` |
| `halve_keeps_start` | off | a stuck halving never lowers an entry below its starting 2 votes |
| `reflect` | off | every `notebook.REFLECT_EVERY` (50) turns a review turn by the escalation model: all recent turns listed, closing `turn_reflect`, reply schema `slow_brain.reflect_schema` (thought and notebook ops only), no presses; the count resets on restart; brief sentence `brief.REFLECT_TEXT` |
| `screen_now` | off | when on, the reply has a required one-line field `now` (what the model reads on the screen this turn that its presses may change); the next turn shows it once as one paragraph "Your read of the previous screen, before your last presses: ..." above the notebook (`turn_now`), then discards it; the brief gets one sentence and the reply line names `now` (`brief.NOW_TEXT`); the text is clipped to 300 characters; review turns keep their own schema without `now` |
| `facts_location`, `facts_player_marker`, `facts_entities`, `facts_counters`, `facts_dwell`, `facts_names` | off | the Game facts block, one switch per fact (see Game facts) |

## Gotchas (each one cost time)

### Models and LM Studio

- **Thinking off on LM Studio:** send `reasoning_effort: "none"` (`planner_client.py`); `"off"`
  returns HTTP 400 and `"low"/"medium"` were silently ignored by Bonsai (the 27B then took 20+ min per
  call). Remote requests send no `reasoning_effort`, only the profile's `reasoning_off`/`reasoning_on`.
- **Reply schema keys:** `slow_brain.schema()` sets `additionalProperties: false` everywhere; without
  it gemma misspelled "notebook" and "expect" in 49 of 55 replies and those turns silently lost their
  ops. `slow_brain.normalise_keys` also repairs near-miss top-level keys generically (a 4-character
  shared prefix or edit distance ≤ 2 with exactly one reply key) and reports it as a problem line. A
  new reply field or op key must be added to the schema, or the model cannot send it. The
  constrained grammar fixes key order: notebook ops are an anyOf of one schema per op
  (`slow_brain._notebook_op`), each listing only its own fields in writing order; one flat op object
  put "name" before "text" and 85 of 98 edits were refused (`docs/measurements/2026-11-move-and-see.md`).
  A profile or provider with `"compact_schema": true` gets one notebook-op object instead (an op enum plus every op's fields, ordered so each op's own fields come in its writing order) for grammar engines that limit anyOf alternatives (bt0 allows 8); a provider's value is the default for its models and a profile's own value wins.
- **Reply token cap** (`slow_brain.MAX_REPLY_TOKENS`, 1024): gemma sometimes keeps generating after a
  valid reply until cut off; with the old 16384 cap each runaway lost the whole 180 s
  `planner_timeout_s`. The longest valid reply in 6,558 bench replies was 720 tokens. A capped runaway
  ends with finish_reason "length" ("reply hit the N-token limit"); presses already streamed still
  run, and the archived answer keeps the last 1,000 streamed characters as `cut_off_tail`
  (`docs/measurements/2026-11-gemma-timeouts.md`).
- **pimlo loads its own models** (`src/pimlo/lmstudio.py`, REST `GET /api/v1/models`, `POST
  /api/v1/models/load`, `/unload`). At startup and on every model switch it loads each role's model
  that has no instance, with the profile's context length, hands the new model to the bot, waits for a
  running turn, then unloads models it loaded that no role uses. It never loads a model that already
  has an instance (a second load makes a duplicate `<id>:2`), never reloads one whose context differs,
  and unloads only instances it recorded in `<data_dir>/lmstudio_loaded.json` unless
  `PIMLO_LMSTUDIO_UNLOAD_UNKNOWN=1`. It polls the list every 60 s (`service.MODELS_POLL_S`). A failed
  load logs `models_load_failed` and play continues on LM Studio's just-in-time load. Why: a JIT load
  unloads the previously JIT-loaded model, so every escalation swapped the two models (next slow turn
  32-35 s instead of 7.7 s), and JIT picks its own GPU offload (Ornith got 12 layers: 40 tok/s against
  76 with all layers).
- **GPU offload and context on aspen:** the load API has no offload field (HTTP 400
  `unrecognized_keys`), so full offload comes only from the per-model default config files on aspen
  (`deploy/aspen/README.md`). LM Studio runs 4 parallel slots sharing one KV cache, so a model's context
  is the total over concurrent requests: Ornith at 8192 failed whenever a second request arrived
  during a 5.8k-token turn; 16384 holds two. Check offload with llama-server's `--n-gpu-layers`, and
  never print its full command line (it has `--api-key`).
- **LM Studio logs** every request with the screenshot inline (~100 MB/day); pruned after 7 days by
  `deploy/aspen/com.bcraig.lmstudio-log-cleanup.plist`. LM Studio logs no line for a JIT unload.
- **Remote models:** a profile with `provider` and `price` is remote (`model_profiles.is_remote`): it is
  never loaded on LM Studio, and the key is read on each call from the variable `api_key_env` names
  (environment, then `~/.config/pimlo/secrets.env`) and never logged or shown. The examples send
  `provider: {require_parameters: true}` so OpenRouter routes only to providers that honour
  `response_format`. `"strict_schema": true` sends the strict schema form (`slow_brain._strict`:
  every key required, optional ones nullable); OpenAI needs it and Anthropic refuses it ("compiled
  grammar is too large"), so it is per profile. Every parser reads null as absent
  (`slow_brain._drop_nulls`). A reply with text after its first JSON object uses that object and the
  turn gets a problem line (`PlanResult.trailing_text`). HTTP errors show OpenRouter's
  `error.metadata.raw`, key redacted. Anthropic models cache only with `system_cache_control`. GPT-6
  Luna is not working yet; Haiku 5.5 is (`docs/measurements/2026-11-frontier-fixes.md`).
- **Spend** (`src/pimlo/spend.py`, `<data_dir>/spend.json`): a call that fails before the provider
  reports usage is not counted, and a turn already running when the cap is reached still finishes, so
  the provider's dashboard is the authority.

### Machines

- **Local Network privacy (macOS):** a detached or launchd-started Homebrew Python on apple gets
  `[Errno 65] No route to host` to LAN addresses. Apple's `/usr/bin/curl` is exempt, so testing with
  curl lies. Use aspen's Tailscale address, or a root LaunchDaemon (exempt).
- **macOS privacy (TCC) on external drives:** the first time a launchd-started process touches a
  removable volume (`/Volumes/Data`), macOS shows a consent dialog on apple's screen and holds the file
  call until someone answers. The grant is attributed to the responsible binary
  (`/opt/homebrew/Cellar/uv/<version>/bin/uv`), so a `brew upgrade uv` asks again; ssh sessions are
  exempt, so testing over ssh lies. The history archive therefore writes on its own thread: a held
  call becomes one `history_failed` ("stalled"), never a hung turn. Check with `log show --predicate
  'subsystem == "com.apple.TCC"' --last 30m`.
- **Worktree subagents** can't write files outside their worktree; have them return reports inline.

### Emulator, games and the Platform

- **stable-retro:** the PyPI wheel has no Game Boy core, so it is built from a pinned source commit.
  The build has cores for Game Boy/Color, NES, SNES, Genesis/Master System/Game Gear, 32X, GBA, Atari
  2600, PC Engine, Saturn and DS. A game is supported when its system has a core
  (`emulator.core_system`); ROMs match by stable-retro's SHA-1 (an iNES header is skipped).
  Integration folders are found in `runs.game_roots()`: pimlo's `src/pimlo/games/`, then stable-retro's
  bundled data, then generated ones. The bundled free Genesis homebrew `Airstriker-Genesis-v0` is used
  in tests. The Python binding exposes no console reset, so the admin's
  Reset logs `command_failed`. `env.reset()` is not one: with pimlo's `State.NONE` env it zeroes the
  buttons and steps one frame, neither restarting the console nor changing the save bank; only an env
  started from a save state restores that state, with the save RAM it held
  (`docs/measurements/2026-11-emulator-service.md`, rows 3-4). `start.state` is
  gzip-compressed. **Save states are never committed** (the repo is public, owner 2026-12-15): the
  integration's `start.state` and `tests/games/*/states/*.state.gz` are gitignored local files, and the
  tests that need them skip without them. Likewise commit no real hostnames, IPs or home paths.
- **Generated integrations** (`runs.make_integrations`, via `runs.list_games`): a ROM no integration
  matches by SHA-1 gets a data-only folder `<data_dir>/integrations/<Name>-<System>-v0/` (`rom.sha`,
  `data.json` `{"info": {}}`, `metadata.json` `{}`, `scenario.json` `{"reward": {}, "done": {}}`; no
  state, labels or probe, so it boots from power-on). The console comes from the extension
  (`emulator.rom_extensions`). `<Name>` is the file name with bracketed tags dropped and words joined;
  it is only the admin's game id and never reaches the model. An id taken by a different ROM
  (ignoring case) gets 7 hash digits appended; names are cut at 64 characters. A known hash always
  wins. Refused with a reason: extensions with no core here, including `.bin` (several consoles share
  it: rename the file), archives (never unpacked), and ROMs whose folder cannot be written. Tests point
  `runs.generated_root` at a temp dir (autouse fixture in `tests/conftest.py`).
- **Game ids match ignoring case** (`runs.match_game`, used by `find_game` and the service's run
  checks): Phantasy Star II runs on apple name `PhantasyStarII-Genesis-v0` (the hand-made folder,
  deleted 2026-11-11), while the integration generated from `phantasy_star_ii.md` is
  `PhantasyStarIi-Genesis-v0`. Run files record no ROM hash and are never rewritten.
- **Hex addresses:** the brief never shows a concrete address, only the placeholder `{hex_address}`
  (one X per hex digit): a concrete example once leaked into the bot's world model as an object name.
  `notebook.parse_address` accepts hex with or without `0x`; Python's `int(s, 0)` rejects bare hex,
  which once silently broke every memory read and `name` op.
- **Screenshot scale** (`screen.scale_for`): the integer scale whose area is nearest 480×432, at most
  ×3 (160×144 → ×3, 320×224 → ×2). A fixed ×3 made a 320×224 screen about 630 image tokens against 210;
  an integer scale keeps game pixels square and the grid on pixel edges
  (`docs/measurements/2026-11-genesis-fixes.md`).
- **Memory-diff floods** (`memory.format_changes`): up to 80 changed bytes
  (`slow_brain.MEMORY_LIST_CAP`) are listed one per line. Past 80 the prompt gives the count, the 3
  largest blocks (8 or more changed bytes, gaps of at most 2) as ranges, and the 40 most isolated other
  bytes. A scene change on a 320×224 game changed 7,117 bytes and the old list showed only graphics data.
- **Archived frames** keep every game pixel up to 640×480 (`history.MAX_THUMB_W/H`).

### Emulator service

- **What it is** (`src/pimlo/libretro/`, `emulator_service.py`; run setting `emulator_service`, off;
  `docs/measurements/2026-11-emulator-service.md`): a libretro core runs in a child worker
  (`python -I -m pimlo.libretro.worker`), one per emulator, so several can run in one process. Every
  send and every reply has a deadline (`timeout_s`, 5 s): a dead worker raises `EmulatorDied`, a silent
  one is killed by PID and raises `EmulatorHung`. `ServiceEmulator` then restarts it, resumes from its
  crash snapshot (taken every 600 frames; never used to undo a move) with the frame counter carried
  over, and logs `emulator_restart`; more than 3 restarts in 10 minutes re-raise, so the bot logs
  `fatal` and the watchdog restarts pimlo. The worker runs in its own session and exits when its
  parent goes away (it checks every second while idle).
- **Parity with stable-retro:** the first switch uses stable-retro's own core binaries from the venv
  (`emulator_service.core_file`), so a stable-retro crash snapshot restores into the service and a
  running game moves across. Work RAM and screen pixels are identical at every checkpoint on Game Boy
  and Genesis (`tests/test_emulator_service_parity.py`) because the frontend copies stable-retro: 3
  warm-up frames, the same environment answers, no `retro_set_controller_port_device`, the screen read
  at the core's reported size or `CORES` `screen` (stable-retro's fixScreenSize), and RGB565 widened by
  shifting, without bit replication (white is (248, 252, 248)). Genesis sound right after a restore
  differs (not asserted; it only feeds the stream).
- **`CORES`** (`emulator.py`, next to `MEMORY_MAPS`): per stable-retro system, the core file,
  stable-retro's button names by libretro joypad id (so a run keeps its button names), core options,
  a screen-size override and the RAM base. A core option is answered only when listed; otherwise the
  core keeps its own default. Genesis Plus GX reads a NULL value and crashes in `retro_load_game`
  unless `genesis_plus_gx_bram`, `genesis_plus_gx_render` and `genesis_plus_gx_blargg_ntsc_filter` are
  answered (stable-retro's built-in table). Atari 2600 and Saturn are not listed: stable-retro resizes
  their frames in ways the service does not copy.
- **Wire format** (`libretro/wire.py`): a JSON header plus raw byte blobs, never pickle: the worker
  runs native core code, so the parent must never unpickle what it sends.
- **Battery file** (owner ruling D3, see rule 5): a run keeps `runs/<id>/battery.srm`, loaded only at
  the worker's power-on (start, and a crash restart before the snapshot restore) and written
  atomically on stop (at process exit, through `atexit`), on unload and at most every 60 s when it
  changed. A file of the wrong size fails the load and unloads the core.
- **MCP server** (`python -m pimlo.mcp_emulator --roms DIR [--saves DIR] [--allow-reset]`; optional
  extra, `uv sync --extra mcp`, pinned to `mcp` 1.x because 2.x renamed its server API): tools
  `list_games`, `load_game`, `unload_game`, `press`, `screenshot`, `audio_chunk`, `read_memory`,
  `status`, and `reset` only with `--allow-reset`. No tool writes memory, loads or saves states or
  rewinds; the server picks the battery file. pimlo itself never calls reset (D3: no reset for now).

### Bench runner

- **What it is:** `src/pimlo/bench_runner.py`, started by the LaunchAgent `com.bcraig.pimlo.bench` on
  apple from its own checkout `~/code/pimlo-bench` at `origin/main`. `benchmark serve --one` runs the
  oldest pending job (one comparison, with its verdict) and exits; `deploy/apple/bench-forever.sh`
  loops it.
- **Trials:** a comparison runs a variant bot and a baseline bot at once, pair by pair, each
  `pimlo.bot --turns 300 --no-laya` from a state in `bench/manifest.json`, in a fresh data dir of its
  own, inside the trial folder (`runs/<arm>-<pair>/data`). No live prompt overrides, spend or history reach them. A trial that fails or
  runs past 60 minutes is killed by PID and rerun once; a second failure makes the comparison
  `incomplete`.
- **Live bot:** paused during a comparison (marker `paused-live`) because aspen's 16384-token context
  holds two bot turns at once. The runner resumes only a pause it made itself.
- **Models:** the runner never loads or unloads a model. If the manifest's model has no loaded
  instance, the comparison stops unfinished (exit 4, `note` in `result.json`); the next start resumes
  it and finished trials are kept. Models not loaded means no live pause, and the runner retries every
  30 minutes.
- **Verdict and guards:** `benchmark.py` computes the verdict by a pre-registered rule. Do not edit it
  to rescue a candidate. A candidate job whose commit touches a protected path is refused:
  `src/pimlo/games/`, `src/pimlo/model_profiles/`, `tests/test_no_game_knowledge.py`, `AGENTS.md`,
  `src/pimlo/screens.py`, `src/pimlo/progress.py`, `src/pimlo/benchmark.py`,
  `src/pimlo/bench_runner.py`, `bench/manifest.json`, `bench/adopted.json`. Exempt: A/A jobs (setting
  null) and jobs added in the same commit as `bench/manifest.json`. A candidate job may only add its
  own default-off key to `run_settings.DEFAULTS`, and a candidate job whose bot.py diff touches how screens are recorded (`screen_new`, `screens.visit`, `fingerprint(`, `self.screens`) is refused, and a trial whose screen_new count disagrees with its `screens.json` (written by protected `screens.py`) fails the "screens" guard.
- **Between comparisons:** `bench-forever.sh` wraps its body in a function because `git checkout`
  rewrites the script while bash is still reading it. A resumed comparison runs from its recorded
  commit (bench-forever checks it out; a moved HEAD makes it `incomplete`). It deploys main to the
  live checkout and applies `bench/adopted.json` to the live run: a run's `settings.json` stores every
  key once any switch was flipped, so a new default does not reach the live run by itself.

### Turns and presses

- **Turn screenshot settle:** every turn waits until the press queue has been idle for
  `Platform.settle_frames` (0.5 s), whatever started it; only while the notebook holds a fast question
  do triggers skip it. Games take 5-25 frames to show a press, so a screenshot taken at once showed the
  pre-press screen. Waiting until the screen stops changing instead would fire before the press shows.
- **Repeat presses** (`Platform.repeat_settle`, 0.26 s): each repetition waits at least that many idle
  frames before an exact frame check, and stops at the first unchanged repetition or at 16
  (`buttons.REPEAT_MAX`). Checked at once, a step still animating hid 119 of 122 walls. The press is
  logged once (the stuck flag counts one press; the affordance key is the plain label). On a game that
  animates everywhere the screen never repeats exactly, so repeats run to their limit
  (`docs/measurements/2026-11-move-and-see.md`).
- **Press outcomes:** the game thread (`GameLoop.outcome_log`) records per press whether the screen
  changed (exact pixel equality between the frame before the press and the frame before the next
  press, or after the last press once the queue has been idle for `repeat_settle`). Each `submit`
  returns a batch id; the next turn start uses the previous batch only when it has one entry per press.
  Limit: a press with a short wait can show its effect during the next press, which is then marked
  changed. The A/B showed no visible effect on play
  (`docs/measurements/2026-11-press-outcomes-bench.md`). Each outcome is a `runtime.PressOutcome` (batch,
  changed, frame, press, and the changed grid boxes and `most`; the changed boxes are measured only while
  press_locations is on); the stuck flag's repeat trip reads them (`StuckFlag.on_press_outcome`), so a press
  repeated while the screen keeps changing never trips it.
- **Commands during shutdown:** after SIGTERM or a run switch the old process answers the admin port
  for several seconds while its bot no longer ticks, so `/status` answering does not mean the new
  process is up. A command queued before the stop is applied on the way out; one sent after gets 503
  and `/status` says `"stopping": true`. Before this, such commands returned `{"ok": true}` and were
  lost.
- **A pause survives a restart:** pausing writes the empty marker `runs/<id>/paused`, resuming deletes
  it, and a bot that starts with it present starts paused and logs `paused`. A turn in flight at pause
  is discarded (`turn_discarded`) and archived as soon as it finishes.

### Stuck flag and memory aids

- **Screen memory and stuck progress** (`screens.py`, `runs/<id>/screens.json`): progress is a turn
  screen not seen before by 64-bit difference-hash fingerprint (same screen within 4 bits) or a change
  in a named byte. A near-blank fingerprint (at most 4 bits set) matches only an identical one
  (`screens.nearest`): fades and letterboxes all hash near 0, and one bucket once absorbed 777 of 2,748
  visits. An exact hash of every frame counted 6,393 "new" screens in 58 minutes of known ground, so the
  flag rarely tripped; the exact hash still drives the "screen changed" yes/no.
- **Escalation and goal age** (`stuck.py`): two trips without progress in between escalate. Every 200
  turns under one goal topic count as a trip; a reworded goal (char-trigram cosine ≥ 0.45, the
  notebook's topic test) is the same topic.
- **Stale goal** (`goal_staleness`): from 3 trips under one goal topic every turn states only a fact,
  `Your goal "…" has been the same for N turns, and you have been stuck M times under it.`; the line
  gives no advice. Live fixation stretches reached 3 trips at turn 35-126, productive goals at 93-200. The
  counters live in memory, so a restart resets them.
- **Stuck line scope:** it once said "The goal and notebook entries you followed in your recent turns
  got you here: vote them down or forget them", and the escalation model, called in on exactly those
  turns, applied it to the whole notebook (16 -1 votes in one turn; with 64% of entries at 1 vote a -1
  is a delete). The stuck line now states the facts (`prompts.py` `turn_stuck`); keep anything that
  reads as "clean up the notebook" out of it (`docs/measurements/2026-11-notebook-wipe.md`).
- **Action memory** (`affordances.py`, `runs/<id>/affordances.json`): at each turn start the bot
  credits the presses since the previous turn start (all sources) to the previous turn's screen.
  "Nothing changed" uses the exact pixel hash, not the fingerprint: 38% of same-fingerprint turns still
  changed pixels. Per press is not possible: only turn-start screens are settled. While the fast loop
  runs, a few fast presses can be credited to the next turn. A button counts as tried on a screen only
  when some press set held it alone; before, "UP then SELECT" made SELECT read as tried and useful.
- **Movement summary** (`motion.py`): phase correlation between every 4th changed frame, no window.
  1 px shifts read as zero, and a Hann window weighted the screen centre where a still player sprite
  sits. A blank frame between comparisons or a correlation peak below 0.1 counts as "the screen
  changed completely" (`docs/measurements/2026-11-dead-reckoning.md`).

### Notebook

- **Cap 6000 chars:** routines (max 8) and named bytes (max 24) are bounded because `enforce_cap` can
  only delete beliefs, lessons and places; unbounded routines once wiped every lesson. Eviction
  protects the 5 newest, then drops the lowest votes and least recently confirmed first (evicting by
  `(votes, created)` killed every new 2-vote entry at once).
- **Votes** are capped at 20, so superstitions can be voted out. At most 2 adds per turn.
- **Stuck escalations halve votes:** every entry except the 5 newest keeps half its votes (rounded
  down, at least 1; with `halve_keeps_start` never lowered below 2, and an entry at 1 stays at 1), at most once per 100 turns
  (`notebook.HALVE_EVERY`). Without halving, near-copies of one false lesson held 20 votes for hours;
  halving on every escalation ran 15.6 times an hour and kept every entry at 1 vote
  (`docs/measurements/2026-11-stuck-analysis.md`, `2026-11-notebook-health.md`).
- **Dedupe:** an add needs word Jaccard < 0.75 with every entry of its kind, unless a button or number differs
  ("Press A…" and "Press B…" are different facts). A duplicate add is refused and is **not** a vote:
  re-adding a superstition each time kept false beliefs at 20 votes. **Topic dedupe:** an add whose
  char-trigram cosine with an entry of the same kind is ≥ 0.45 is refused ("same topic as l7"), with
  no exception; the bot must edit that entry (`docs/measurements/2026-11-memory-tools-2.md`).
- **Entry hygiene:** add, edit and merge strip a copied render prefix ("p6 [2] ") with a note, and
  refuse a one-word text and thinking aloud ("?" outside quotes, a sentence starting "wait" plus
  punctuation, "let me", "maybe I should"). There is no length cap: 140 characters would have refused
  a third of real adds (`docs/measurements/2026-11-evidence-over-belief.md`).
- **Laya** (fast layer): the ANE bundle has a 96-token budget per call and `laya_client` raises
  `LayaBudgetError` on truncation. Batched yes/no per option works (18–19/20); multiple-choice styles
  are near chance. A fast question needs ≥ 2 non-empty options and at least one `{named_byte}` slot.

### Game facts

- `game_facts.py` writes every word; the game's probe (`probe` key `facts`, typed records) never
  supplies sentences. Record shapes: `location` {area, name?, x, y}; `player_marker` {col, row,
  facing?}; `entities` {entities: [{id, name?, stats: [{name?, value, max?}]}]}; `counters`
  {counters: [{name, value}]}. Genre concepts are data: Pokémon Red supplies its party as entities with
  "level" and "HP" stats and money, badges and "in battle" as counters, while
  `tests/test_no_game_knowledge.py` bans those words in product text. Names show only with
  `facts_names`; otherwise neutral ids ("area 38", "entity 4 (stat 1: 5, stat 2: 20/20)", "counter 1").
- The probe runs on the bot thread at most every 8 frames (`progress.PROBE_EVERY_FRAMES`); a turn
  shows facts at most 7 frames old. A game with no plug-in, an invalid probe or a probe disabled by an
  error shows no block. A fact key without a `facts_<key>` run setting is never shown. The dwell line
  (`facts_dwell`) is product code over the area id (turns since it changed, positions over the last
  200), in memory only. The player marker is left out while the sprite is not drawn or in battle.
  Facts never feed the stuck flag, action memory or anything else
  (`docs/measurements/2026-11-game-facts.md`).

### Stream

- **Frame bus:** never truncate `frame.bin` while a reader has it mapped (SIGBUS). The writer keeps
  it at one fixed size and only zeroes the header.
- **Audio:** the game loop writes samples to `runs/<id>/audio.bin`; the streamer is the clock and
  writes rate/fps samples per video frame (cumulative rounding) through a writer thread: one thread
  writing both ffmpeg pipes can deadlock.
- **Child processes:** the streamer exits when its parent changes (otherwise an orphan keeps the
  Twitch connection and the next ffmpeg exits 251: Twitch allows one connection per key). The service
  waits 12 s before SIGKILL so the streamer can reap ffmpeg first.
- **Threads at exit:** turns run on daemon threads and the planner deadline timer is a daemon;
  non-daemon threads held the process open for up to 180 s.
- **Layout** (owner pick "Lanes" + strip A, 2026-11-12, `docs/measurements/2026-11-team-panel.md`): the
  side panel is a stack of lanes (`overlay.LANES`, one drawing unit per role, each returns its bottom),
  then the goal and "What it figured out" (the 3 newest notebook entries). Today there is one lane, the
  player's; framework mode adds coordinator and builder lanes above it (approved target
  `docs/measurements/2026-11-team-mockups/team-A-team.png`). The run counters (play time, turns, stuck,
  big model; screens is not shown) live in the strip under the game, each moving one with a bar per 5
  minutes over the last hour (`OverlayState.hour_bins`, from `turn`, `stuck` and `escalate` events). The
  journey thumbnail strip was removed with `journey.py`: nothing writes `runs/<id>/journey/` any more,
  and old runs' folders are left alone (nothing reads them).
- **Thought bubble** (`overlay._draw_bubble`, `_draw_actions`; owner pick B, 2026-11-12,
  `docs/measurements/2026-11-thought-sync.md`): while a turn has no decision yet (`thinking_now`: a
  `turn_start` with no `turn_early` or `turn` after it) the bubble is violet with "THINKING n s", "usually
  a–b s" (median and p90 of the last 50 `turn` latencies, from 5 turns on), and the previous decision
  shrunk to one dated "Last move" line; the game picture gets a violet edge and the tag "pimlo is looking
  at this screen · n s" (`Layer.tag`, pasted by `animate` every frame, after `compose`). Amber STUCK and
  teal milestone edges win over violet. Once the turn decides, the bubble shows its thought headed
  "DECIDED · about this screen, n s ago" with the screen kept at that `turn_start` (the first bus frame
  polled after it, at most 10 s late; 4 kept). Keys show as runs ("DOWN ×6"); the running one is lit with
  a pip per press when `turn_early` carries `frames` (per-press frame counts, aligned with `buttons`) and
  progress.json gives the frame rate (`frames / emulated_s`); without them, or when they are malformed, no
  press is lit. The streamer re-renders when the THINKING second, the decision's age or the running press
  changes (`streamer._marks`).
- **Operator toast:** messages and replies show as a lower third over the counter strip, one at a
  time, each for `overlay.TOAST_S` (30 s) after its last update; later ones queue as "+N waiting". A
  reply attaches to every unanswered message sent before it.

### Runs, operator chat and history

- **Runs** live in `<data_dir>/runs/<id>/`; `runs/current` names the playing run. Switching exits
  the service with code 4 and the watchdog restarts into the new run. If the current run's game isn't
  playable or the pointer is broken, startup falls back to the newest playable run: never let it
  crash-loop. The playing run can't be archived.
- **Operator chat** (`runs/<id>/operator.jsonl`): `delivered` marker lines record what reached the
  model, so pending messages survive restarts. Up to 5 messages per turn, 20 pending at most; a
  message is given up after 3 failed turns (counted in memory). A small model can invert an
  instruction, so operator turns use the escalation model and must `reply`.
  - **The latest instruction expires** (`bot.OPERATOR_LATEST_TURNS`, 50): the newest delivered
    message is shown first on the 50 turns after the turn that delivered it, with how many more turns
    it will be shown, then left out together with the whole "Earlier conversation" history; a newer
    message starts its own count and brings the history back for its delivering turn and the 50
    after it. The count is turn starts
    since the newest `delivered` marker, recounted from `events.jsonl` after a restart; expiry logs one
    `operator_expired`. The message stays in `operator.jsonl`, the admin chat and the stream. Why: on
    2026-11-11 one message stayed in all 1,373 prompts while the bot looped on it
    (`docs/measurements/2026-11-learning-loop.md`).
- **History archive** (`PIMLO_HISTORY_DIR`; apple: `/Volumes/Data/pimlo/history`; unset:
  `runs/<id>/history/`): a path under `/Volumes/<name>/` is used only while that volume is mounted (an
  unmounted drive leaves a plain folder that would fill the internal disk); otherwise archiving is
  skipped with one `history_failed` and resumes by itself. Records link to turns by time.

## Where to look

| Need | Look at |
|---|---|
| What the bot sees and may do | `src/pimlo/brief.py`, `slow_brain.py` (`build_prompt`, `schema`) |
| Console facts (buttons, fps, screen, memory map, timings) | `src/pimlo/platform.py`, `emulator.py` (`MEMORY_MAPS`, `core_system`) |
| Model settings, local or remote | `src/pimlo/model_profiles/`, `docs/measurements/2026-11-model-profiles.md` |
| Every prompt text, overrides, what the model got last | `src/pimlo/prompts.py`, `<data_dir>/prompts/<id>.txt`, `runs/<id>/last_prompt.json` |
| Why a decision was made | the spec ("Decided by the owner"), plan "Rulings", `tasks/lessons.md` |
| What's left | `tasks/todo.md` |
| Live behaviour | apple `~/.local/share/pimlo/runs/<id>/events.jsonl`, admin `/events` |
| Operator conversation | `runs/<id>/operator.jsonl`, admin `/chat` |
| What pimlo saw, thought and did at turn N | `uv run python -m pimlo.replay <run_dir> --turn N` (or `--at TIME`, `--list`, `--png out.png`, `--system`); `docs/measurements/2026-11-run-log.md` |
| Comparing runs or settings | `uv run python -m pimlo.benchmark report RUN_DIR...`, `docs/measurements/short_bench.py`, `docs/measurements/2026-11-sight-first.md` |
| Whether a model can see what a press did | `docs/measurements/eye_test.py`, `docs/measurements/2026-11-sight-first.md` |
| Which local models fit and how fast | `docs/measurements/2026-11-model-scout.md`, `2026-11-pure-ornith-bench.md`, `2026-11-ps2-bench.md`, `2026-11-gemma-bench.md` |
| Whether a change helped play | `docs/measurements/2026-11-memory-tools.md`, `2026-11-operator-chat.md`, `2026-11-press-outcomes-bench.md` |
| Repetition, stuck trips by cause | `docs/measurements/memory_tools.py thoughts`, `2026-11-memory-tools-2.md`, `2026-11-stuck-analysis.md` |
| What each press did on a screen | `src/pimlo/affordances.py`, `runs/<id>/affordances.json`, `docs/measurements/2026-11-affordances.md` |
| Notebook health, belief vs evidence | `docs/measurements/2026-11-notebook-wipe.md` (`notebook_wipe.py`), `2026-11-evidence-over-belief.md` (`evidence_replay.py`) |
| aspen: loaded models, GPU offload, memory alerts | `deploy/aspen/README.md`, `docs/measurements/2026-11-aspen-memory.md`, `src/pimlo/lmstudio.py`, admin Models card, `models_loaded` events |
| Stream overlay (layout, lanes, counter strip, toast) | `src/pimlo/overlay.py`, `docs/measurements/2026-11-team-panel.md`, `docs/measurements/2026-11-stream-redesign.md` |
| Remote models, cost, daily cap | `src/pimlo/planner_client.py`, `src/pimlo/spend.py`, `<data_dir>/spend.json`, `docs/measurements/2026-11-frontier-fixes.md` |
| Learning-loop directions tested offline (credit, now slot, scored predictions) | `docs/measurements/2026-11-learning-loop.md`, `docs/measurements/2026-11-learning-aids.md` |
| Emulator service, core table, MCP server | `src/pimlo/libretro/`, `src/pimlo/emulator_service.py`, `emulator.CORES`, `src/pimlo/mcp_emulator.py`, `docs/measurements/2026-11-emulator-service.md` |
| Self-improvement loop: bench, comparisons, what was tried | `docs/proposals/self-improvement-loop.md`, `docs/measurements/loop-log.md`, `src/pimlo/bench_runner.py`, `python -m pimlo.benchmark status`, apple `~/.local/share/pimlo/bench/` |
