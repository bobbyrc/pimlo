# Purity audit: what in pimlo is game-specific or model-specific (2026-11-10)

Read-only audit of `origin/main` at b1e3e73. Every file:line below exists at that commit. Nothing was changed.
Removal work waits for the owner's decision.

## Verdict

The model is never told the game's name, and the game's code stays inside `src/pimlo/games/`. But purity is
compromised in three ways. **First, the default run already hands the model game knowledge through the facts.**
The location fact gives the game's own map names, copied from the Pokémon Red disassembly ("Pallet Town",
"Reds House 2F", "Oaks Lab"). The party fact gives creature species names. Two facts also explain game
mechanics: how the camera follows the player, and which way map x and y count. Both explanations were written
after the 9B misread its own screen position. The owner's ruling allows facts about the current state, but these
go beyond plain state, and four facts are on by default. **Second, pimlo is a Game Boy harness in code.** The
button set, memory map, 4-hex-digit addresses, frame rate, 16-pixel grid and the settle and repeat timings are
constants. Most of them are printed into the prompt, and the timings were measured on this game's menus and
walking. A different console would get wrong instructions, and a fighter or racer would get misleading signals.
**Third, about fifteen prompt sentences were written after watching this game or these models.** Most read as
generic and many were approved. A few steer play: the stale-goal line (on by default), the stuck line's "try the
buttons you have used least", "do something different" placed among the owner's RULES, and the sentence telling the
model that speed and timing don't matter. The model-specific items are mostly harmless interface fixes. The one
real piece of tuning is Bonsai's sampling settings, which are also sent to Gemma.

## Summary count

| Class | What | Items | Reach the model by default |
|---|---|---|---|
| 1 | Game knowledge that reaches a model | 17 | 14 (3 only when an off-by-default switch is on) |
| 2 | Game- or console-specific code that shapes what the model sees or does | 15 | 13 |
| 3 | Game-specific code that never reaches a model (contained), plus containment holes | 8 contained + 6 holes | 0 |
| 4 | Model-specific accommodations | 15 | 15 |
| 5 | Prompt text and harness rules tuned by watching runs | 14 | 12 |

Some items belong to more than one class. Each is listed once, under the class that matters most, with the
other classes named in the row.

Approval sources cited below: **AGENTS.md rule N** (the owner rules), **spec:N** (the design spec,
`docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`), **PR #N** (the PR body's owner-approval
line), and **overnight mandate** (approved 2026-11-09/10 while the owner was away, "pending review").

## Class 1: game knowledge that reaches a model

Sorted worst first.

| # | file:line | What it is | Reaches model | Approved? | From | Cost of removing | Recommendation |
|---|---|---|---|---|---|---|---|
| 1.1 | `src/pimlo/games/pokemon_red/progress.py:220-221`, names from `src/pimlo/games/pokemon_red/tables.py:5` | The location fact gives the game's own map name from the pokered disassembly ("Pallet Town", "Reds House 2F", "Oaks Lab", "Viridian Pokecenter") plus map x and y. | Default on (`facts_location`) | Facts ruling 2026-11-10 allows "area and position" (AGENTS.md rule 1); the admin helper says "area name" (`src/pimlo/admin_static/app.js:867`). Names of places and characters are otherwise banned by rule 1, and most rooms in this game never show their name on screen. | PR #37, reworded in #41 | The bot loses a reliable "where am I". The dwell line keeps working on the area id alone. | **Generalise**: show a neutral area number ("area 38") instead of the name, or give the name its own switch, default off. |
| 1.2 | `src/pimlo/games/pokemon_red/progress.py:227-228` | The player-marker fact adds "the view follows you, so this cell stays the same as you walk and your steps show in map x and y". That explains the game's camera, not its state. | Default on (`facts_player_marker`) | The fact is approved (rule 1, rule 6). The explanatory clause has no record. | PR #41, after "508 of 930 thoughts said 'I am at (4,4)'" | The 9B may go back to reading its screen cell as its position. | **Remove the clause**; keep "the figure in grid column C, row R, facing F". |
| 1.3 | `src/pimlo/games/pokemon_red/progress.py:221` | The location fact adds "(one step right adds 1 to map x, one step down adds 1 to map y)". That teaches grid movement. | Default on (`facts_location`) | No record for the clause. | PR #41 | Same as 1.2. | **Remove the clause.** |
| 1.4 | `src/pimlo/games/pokemon_red/progress.py:230-236` | The party fact names the lead creature's species ("Charmander"), its level and HP, and the party size. It reveals species names and an RPG stat model. | Default on (`facts_party`) | Yes: the ruling lists party (rule 1, rule 6 "party ... on"). | PR #37 | The bot must read party state from menus. | **Keep, but consider default off**: this fact names the most game vocabulary. |
| 1.5 | `src/pimlo/brief.py:110` | RULES: "Whenever the game asks for a name, use pimlo. Save your progress in the game regularly when it lets you." It tells the model that the game has name entry and in-game saving (genre knowledge). | Always | Yes: spec:56 ("owner's rules ... its name is pimlo whenever a game asks; save your progress regularly"), AGENTS.md rule 4. | c72acb4 (first brief) | It reflects an owner rule. Removing the save sentence risks losing progress after a reset. | **Keep** (owner rule). Optional: "If a game ever asks ...", so the sentence doesn't assert the game does. |
| 1.6 | `src/pimlo/brief.py:39-43` | Brief sentence for facts: "for example where you are and which figure on the screen is you", "A grid cell (column, row) ...". It assumes an avatar game. | While any `facts_*` is on (default on) | Part of PR #37 (facts ruling) | PR #37 | None beyond the facts themselves. | **Generalise**: drop "which figure on the screen is you". |
| 1.7 | `src/pimlo/prompts.py:96-101` | The dwell line, in product code: "Time on this map ... different map positions, most often map x .., map y ..". It puts the genre word "map" into product text, which rule 1 says contains no game words. | Default on (`facts_dwell`) | The dwell line is approved (rule 1); the "map" wording has no separate ruling. | PR #41 (9371123) | None. | **Generalise** the wording ("in this area", "positions"). |
| 1.8 | `src/pimlo/games/pokemon_red/progress.py:237-240` | Facts for money, badges and battle ("in a trainer battle"). "Badges" tells the model the game has badges, which is the game's milestone structure. | Off by default (`facts_money`, `facts_badges`, `facts_battle`) | Listed in the ruling, default off (rule 6). | PR #37 | None while off. | **Keep off. Consider removing badges**: it is the closest fact to a milestone hint. |
| 1.9 | `src/pimlo/brief.py:78` | "Find out what you control: press one direction and watch what moves, or what the scene moves around." It assumes an avatar and a scrolling scene. It was written after the bot took its own figure for a "robot" in this game. | Always | Yes: PR #14 ("All approved by the owner") | PR #14 (03d9390) | The bot may again fail to find itself. | **Keep or generalise** ("press each button alone and watch what changes"). |
| 1.10 | `src/pimlo/brief.py:29-36`, `src/pimlo/prompts.py:102-117` | Movement text: "how many grid squares the picture scrolled ... a new scene, a fade or a full-screen menu ... not a figure moving across a still picture". It assumes a scrolling top-down view. | Off by default (`movement_summary`) | Overnight mandate, for owner review (rule 6) | PR #32 | None while off. | **Keep off**; remove if it is never benchmarked. |
| 1.11 | `src/pimlo/prompts.py:118-122` | Rules reminder: "Choices on a new screen can be permanent, and your mistakes stand. Before you choose anything here, follow your rules". It was written for this game's naming screen. | Off by default (`rules_reminder`) | Overnight mandate, pending review; a 10-vs-10 replay showed no effect (`docs/measurements/2026-11-focus-shift.md`) | PR #29 | None. | **Remove** (no effect measured). |
| 1.12 | `src/pimlo/brief.py:81` | "...several steps in a direction you have already tested, or several presses to go through text". It assumes walking and dialogue boxes. | Always | No record | PR #17 (af289d1, 983c739) | None. | **Generalise** ("several presses you have already tested"). |
| 1.13 | `src/pimlo/brief.py:63-69` | Repeat-press text: "for example when something blocks the way or a list ends". It assumes walls and menus. | Default on (`repeat_presses`) | Overnight mandate (rule 6) | PR #30 | None. | **Generalise** the examples. |
| 1.14 | `src/pimlo/brief.py:83`, `src/pimlo/brief.py:19-20` | "The game may ignore presses while it is busy ... A press that seemed to do nothing may simply have come too early", repeated in the affordance sentence. It comes from this game's input lock during text and animations. | Always | No record | PR #9 (bb0918b), PR #27 | The bot may write "X does nothing" from presses that came too early. | **Keep**: true of most games. Low. |
| 1.15 | `src/pimlo/brief.py:93`, `src/pimlo/notebook.py:21` | The notebook kind "place" ("places are where things are") assumes a spatial world. | Always | No record (first brief) | c72acb4 | Low. | **Keep** or rename the kind to "note". Low. |
| 1.16 | `src/pimlo/notebook.py:219-220` | Refusal example: "like 'DOWN moves the cursor down one line'". That is menu vocabulary. | When a one-word entry is refused | No record | PR #31 | None. | **Generalise** the example (e.g. "'pressing DOWN changed the picture'"). |
| 1.17 | `src/pimlo/brief.py:101-103` | A worked fast-question example: a byte that RIGHT raises and LEFT lowers, "steer x to 40". It is labelled "made up" but teaches a player-position servo. | Always | RAM aid approved (rule 6); no record for the example | PR #4 (c69b138), PR #9 | The model may not understand the fast op. | **Keep** (rule 2 asks for tool examples). Low. |

## Class 2: game- or console-specific code that shapes what the model sees or does

| # | file:line | What it is | Reaches model | Approved? | From | What breaks elsewhere / cost of removing | Recommendation |
|---|---|---|---|---|---|---|---|
| 2.1 | `src/pimlo/notebook.py:20`, `src/pimlo/slow_brain.py:47` | The button list is the Game Boy's 8 buttons, hard-coded twice: in the brief ("Buttons: ...") and as the reply schema enum. The core's own list (`src/pimlo/emulator.py:42-43`) is ignored. | Always | No record; plan-4 R2 accepts it "because the button set is still the Game Boy's" | c72acb4, PR #30 | Any other console: wrong buttons, and the schema forbids the real ones. | **Generalise**: take the list from the emulator. |
| 2.2 | `src/pimlo/memory.py:11`, `src/pimlo/notebook.py:32`, `src/pimlo/notebook.py:151`, `src/pimlo/notebook.py:160`, `src/pimlo/notebook.py:166`, `src/pimlo/runtime.py:139`, `src/pimlo/brief.py:101`, `src/pimlo/brief.py:106` | The Game Boy memory map (C000-DFFF, FF80-FFFE) is printed into the brief and refusals. Addresses must be 4 hex digits (a 16-bit address space). The key "GameBoy" is hard-coded. | Always | No record | PR #40 (ranges), earlier REGIONS | SNES, GBA and Genesis have other maps and wider addresses; the brief would be wrong. | **Generalise**: a per-console table supplied by the emulator layer, with the address width derived from it. |
| 2.3 | `src/pimlo/runtime.py:20`, `src/pimlo/slow_brain.py:284`, `src/pimlo/slow_brain.py:490` | FPS = 59.7275 (the Game Boy refresh rate) is a constant. The brief says "60 frames per second", and hold and wait are counted in frames. `src/pimlo/emulator.py:44` reads the real rate, but nothing uses it. | Always | No record | PR #3 | A 50 or 30 fps game: every timing in the brief is wrong. | **Generalise**: use `emu.fps`. |
| 2.4 | `src/pimlo/screen.py:9`, `src/pimlo/brief.py:73`, `src/pimlo/prompts.py:162`, `src/pimlo/motion.py:13`, `src/pimlo/games/pokemon_red/progress.py:46` | A faint grid every 16 px at 3x scale; the prompt hard-codes "every 16 pixels". 16 px is two Game Boy tiles, which is one walking step in this game (plan-2a:397). | Always (every screenshot) | The grid overlay is approved (spec:57, rule 6); the spacing has no separate record | PR #2 (7cf0708) | Other resolutions or tile sizes: the grid no longer lines up with anything. | **Generalise**: derive spacing from the frame size, and fill the number into the text. |
| 2.5 | `src/pimlo/bot.py:44` | SETTLE_FRAMES = 30. Every turn waits 0.5 s after the last press before its screenshot, because "games take 5-25 frames to react", measured on this game's menus. | Always (what the screenshot shows) | Owner decision: a bug fix, not an aid (PR #16) | PR #16 | In a fast game the screenshot is 0.5 s stale. | **Keep**, but make it a per-game or per-console setting. |
| 2.6 | `src/pimlo/buttons.py:9`, `src/pimlo/runtime.py:93` | REPEAT_SETTLE = 16 (this game's step animation is about 16 frames). Repeats stop when the screen is pixel-identical. | Default on (`repeat_presses`) | Overnight mandate (rule 6) | PR #30 | Racer: the screen never stops changing, so repeats never stop. Fighter: idle animation. | **Keep**; note it is calibrated on one game. |
| 2.7 | `src/pimlo/screens.py:21`, `src/pimlo/screens.py:43` | Screen fingerprint: same screen within 4 of 64 bits; near-blank fingerprints match only an identical one (tuned on this game's fades: bucket 0 had absorbed 777 of 2,748 visits). It drives the new/seen line, stuck progress and the affordance keys. | Always | Screen memory approved 2026-11-09 (rule 6); near-blank tuning, PR #31 | PR #19, PR #31 | Racer: every frame is "new", so the stuck flag never trips. | **Keep**; measure on a second game. |
| 2.8 | `src/pimlo/stuck.py:15`, `src/pimlo/stuck.py:74-78`, `src/pimlo/slow_brain.py:36` | Stuck thresholds: 6 identical presses, 20 presses without progress, 200 turns per goal, escalation after 2 trips, stale goal after 3 trips. They were calibrated on this game's runs (`docs/measurements/2026-11-memory-tools-2.md` says they "may need tuning on other games"). | Always (when tripped) | Stuck flag approved (spec:58, rule 6) | PR #3, #14, #19, #29 | Racer or fighter: holding or mashing one press trips the flag at once. | **Keep**; mark as single-game calibration. |
| 2.9 | `src/pimlo/buttons.py:23-27`, `src/pimlo/notebook.py:237`, `src/pimlo/brief.py:79` | Hold 1-60 frames, wait 0-120, defaults 8 and 0, "about 8 is a tap". These are 60 Hz choices. | Always | Listed in the spec (spec:270) | PR #3, #24 | A fighter charge move of more than 1 s is impossible; at 30 fps the caps halve. | **Generalise** later (seconds, or per console). |
| 2.10 | `src/pimlo/affordances.py:21-26`, `src/pimlo/affordances.py:48-56` | Action-memory outcome classes use the exact pixel hash. A game that animates everywhere never shows "nothing changed". | Default on (`affordances`) | Overnight mandate (rule 6) | PR #27 | The line becomes uninformative in animated games. | **Keep**. Low. |
| 2.11 | `src/pimlo/motion.py:13-17` | Movement measurement: compare every 4th frame and use no window, because "the game scrolls 1 px per frame" and the still player sprite sits in the centre. Fixed-screen games read "no net movement" (`docs/measurements/2026-11-dead-reckoning.md:188`). | Off by default (`movement_summary`) | Overnight mandate, for owner review | PR #32 | None while off. | **Keep off.** |
| 2.12 | `src/pimlo/fast_loop.py:27` | Fast-helper presses: hold 16, wait 4. 16 frames is one step in this game. | When a fast question is active | Fast layer approved (rule 6) | PR #3 | Low. | **Keep**. Low. |
| 2.13 | `src/pimlo/bot.py:42-43`, `src/pimlo/brief.py:55-60`, `src/pimlo/prompts.py:70-73` | Forced exploration: the harness taps an untried button after 4 turns on one screen. This is the harness issuing inputs, which the 2026-11-10 ruling forbids. | Off by default (`forced_explore`) | "Owner review required, not to be extended" (rule 6) | PR #33 | None while off; the stay counters still run. | **Remove** when the owner decides (the code only waits for that). |
| 2.14 | `src/pimlo/memory.py:48`, `src/pimlo/slow_brain.py:305` | The memory-diff noise filter (a byte is hidden if it changed in more than half of recent snapshots) and an 80-line cap. Tuned on this game's RAM. | Default on (`memory_diffs`) | Memory diffs approved (rule 6) | PR #2, #3 | Low. | **Keep**. Low. |
| 2.15 | `src/pimlo/emulator.py:62` | The fallback blank frame is 160x144 (the Game Boy resolution). | Only if the core returns an empty screen | No record | — | Low. | **Generalise** if a second console is added. Low. |

## Class 3: contained, and the containment holds (mostly)

Game code that never reaches a model:

| # | file:line | What it is |
|---|---|---|
| 3.1 | `src/pimlo/games/pokemon_red/progress.py:153` | 56-entry milestone catalog (story events, badges, bosses) read from RAM; goes to `progress.json`, the overlay, the admin page and the benchmark. |
| 3.2 | `src/pimlo/games/pokemon_red/progress.py:65` | Badge names, for the overlay and progress only. |
| 3.3 | `src/pimlo/games/pokemon_red/tables.py:5` | Generated tables: map names, species, event flags, RAM symbols (from pret/pokered, `gen_tables.py`). Only the map and species names leak, through facts 1.1 and 1.4. |
| 3.4 | `src/pimlo/games/pokemon_red/facts.py:38` | RAM fact reader, used only by the measurement tool `src/pimlo/probe.py`. |
| 3.5 | `src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy/` | `data.json` (named RAM addresses), `progress_probe.json` (module pointer), `rom.sha`, `start.state`. |
| 3.6 | `src/pimlo/benchmark.py`, `src/pimlo/progress.py`, `src/pimlo/overlay.py` | Generic collectors and display: no game words (grep, below). |
| 3.7 | `src/pimlo/admin_static/app.js:866-872` | Admin helper texts for the facts switches ("lead creature's species", "badges"): owner UI only. |
| 3.8 | `src/pimlo/probe.py:14-15`, `src/pimlo/experiments/` | Measurement tools that import `pimlo.games`; no product module imports them. |

**Evidence that it holds:**

- `uv run pytest -q tests/test_no_game_knowledge.py -v`: 33 passed, one per top-level module.
- Searching product code for imports of `pimlo.games` (excluding `games/`) finds only `src/pimlo/probe.py:14-15` (a tool, exempt from the test) and `experiments/` (never imported by product code).
- The live bot loads game code by data, not by import: `src/pimlo/progress.py:177` imports the module named in `progress_probe.json`.
- Only `facts` and `(area id, x, y)` cross from the probe into a turn (`src/pimlo/progress.py:307-309`, `src/pimlo/bot.py:542-567`). Milestones, state and display rows never do. Test: `tests/test_bot.py:1107 test_progress_never_reaches_the_model`.
- Facts flow only while their switch is on. The check is at `src/pimlo/game_facts.py:96`, using `game_facts.enabled` (`src/pimlo/game_facts.py:21-23`). A fact key with no `facts_<key>` setting can never be on, because `run_settings.load` keeps only known keys (`src/pimlo/run_settings.py:27`). Tests: `tests/test_game_facts.py:98 test_each_fact_switch_removes_only_its_line`, `:138 test_take_turn_sends_facts_by_default_and_drops_them_when_switched_off`, `tests/test_bot.py:1153 test_invalid_probe_gives_no_facts_or_dwell`.
- Searching product code outside `games/` and `experiments/` for game words (`pok|badge|gym|oak|pallet|rival|trainer|starter|charmander|...`) finds only the facts switch names, the default game id and path (holes 3.H2-3.H3), and admin helper text.

**Holes in the containment** (none sends text to a model, but each is game or console knowledge in product code):

| # | file:line | Hole | Recommendation |
|---|---|---|---|
| 3.H1 | `src/pimlo/game_facts.py:26-40` | Fact text is free text from the game probe. The harness only clips it to 40/160 characters; nothing checks that a fact "describes, never advises". Purity depends on whoever writes the probe. Items 1.2 and 1.3 are examples of explanation slipping in. | Add a review rule for probe fact text (a test that facts contain no instructions), or have the product phrase facts from typed values. |
| 3.H2 | `src/pimlo/bot.py:689` | The integration path is hard-coded as `games/pokemon_red/integration/<game>`. It passes the containment test because the test matches import strings only. | Generalise: find the integration folder through `runs.list_games`. |
| 3.H3 | `src/pimlo/config.py:12`, `src/pimlo/config.py:14` | The default game is "PokemonRed-GameBoy" and the ROM `pokemon_red.gb`. | Keep as deployment config, or move to the env file. |
| 3.H4 | `src/pimlo/runs.py:28`, `src/pimlo/runs.py:76`, `src/pimlo/service.py:134` | Only games whose id ends in "-GameBoy" are allowed ("only Game Boy games"). | Remove once 2.1-2.3 are generalised. |
| 3.H5 | `tests/test_no_game_knowledge.py:9-12` | The test scans only top-level `src/pimlo/*.py` for import strings and `.ram(`. It does not scan prompt text for game words, or `games/`, `experiments/` or `admin_static/`, and it exempts `probe.py`. | Extend it: forbid game words in `brief.py`, `prompts.py` and refusal strings. |
| 3.H6 | `src/pimlo/progress.py:263-266`, `src/pimlo/bot.py:542-544` | The probe reads RAM and feeds the dwell counter even with every fact off. Only the prompt block is gated. That is fine (nothing reaches the model), but "facts off" does not mean "probe off". | Keep; document it. |

## Class 4: model-specific accommodations

| # | file:line | What it is | For which model | Reaches model | Approved? | From | Interface fix or tuning? | Recommendation |
|---|---|---|---|---|---|---|---|---|
| 4.1 | `src/pimlo/planner_client.py:158-163` | Sampling settings: temperature 0.7, top_p 0.8, top_k 20, presence_penalty 1.5. The comment says these are "PrismML's per-mode recommendations for Bonsai", yet every call sends them, Gemma's included. | Bonsai 2 | Every call (request parameters) | No record | plan-1:347, PR #2 | **Tuning to one model**, applied to another | **Make per-model** (or drop to the server defaults for non-Bonsai models). |
| 4.2 | `src/pimlo/prompts.py:141-144` | The stuck line was rewritten to limit the audit: "Check the one or two notebook entries you relied on ... An entry at [1] is deleted by a single -1." | Gemma (it applied the old line to the whole notebook) | Always when stuck | No explicit approval (AGENTS.md gotcha "Stuck line and notebook wipes") | PR #43 | Prompt tuned after one model's literal reading; the fix is to the harness's own wording | **Keep** (the old text caused the wipe). |
| 4.3 | `src/pimlo/slow_brain.py:529-530`, `src/pimlo/bot.py:504` | Operator turns go to the escalation model and must include "reply", because "the 9B once inverted an instruction and ignored replies". | 9B (weakness), Gemma (routing) | On operator turns | Yes: PR #6 (owner request), rule 7, rule 8 | PR #6 | Routing | **Keep.** |
| 4.4 | `src/pimlo/bot.py:496-510`, `src/pimlo/stuck.py:74-78`, `src/pimlo/config.py:16-17` | Escalation to Gemma 4 26B after 2 stuck trips. Note: AGENTS.md says "stuck twice in a row", but the code counts 2 trips since the last progress. | Bonsai 9B, Gemma 26B | Model choice | Yes: rule 7 | PR #3, #35/#36 | Routing | **Keep**; fix the AGENTS.md wording. |
| 4.5 | `src/pimlo/slow_brain.py:32` | MAX_REPLY_TOKENS = 1024, because Gemma runaways lost 180 s each (9 of 609 turns). | Gemma | Request parameter | AGENTS.md gotcha; config line "owner decision" (PR #35) | PR #35 | Interface fix (the longest valid reply was 720 tokens) | **Keep.** |
| 4.6 | `src/pimlo/slow_brain.py:41-44` | Key aliases ("notebook_op", "expectates", ...), from Gemma's misspellings in 49 of 55 replies. | Gemma | Reply parsing | AGENTS.md gotcha | PR #30 | Interface fix (the list is Gemma's) | **Keep.** |
| 4.7 | `src/pimlo/slow_brain.py:45-107` | A closed JSON schema (`additionalProperties: false`) with one schema per notebook op, fixing key order. A flat op object refused 85 of 98 edits. | Gemma (mainly) | Grammar | AGENTS.md gotcha | PR #30 | Interface fix; helps any model | **Keep.** |
| 4.8 | `src/pimlo/planner_client.py:161-162` | `reasoning_effort: "none"`: LM Studio needs "none" to turn off Bonsai's thinking ("off" gives HTTP 400). | Bonsai (thinking model) | Request parameter | Spec (thinking off) | PR #2 | Interface fix | **Keep.** |
| 4.9 | `src/pimlo/brief.py:106` | "The example is only an illustration ... Leave 'read' out when you have no particular address in mind", because 195 of Gemma's 199 refused reads copied the example. | Gemma | Always | No record | PR #40 | Interface fix | **Keep.** |
| 4.10 | `src/pimlo/slow_brain.py:175`, `src/pimlo/prompts.py:64`, `src/pimlo/prompts.py:162` | Old thoughts are left out of the recent turns, and the closing asks the model to "Base your 'thought' on this screen", because the 9B copied its old thoughts. | 9B | Always | Yes: PR #20 ("owner-approved F1, F2") | PR #20 | Tuning, but any model benefits | **Keep.** |
| 4.11 | `src/pimlo/brief.py:112` | "Reply in JSON on one line, without indentation, with 'thought' (one short sentence)", to cut the 9B's decode time. | 9B | Always | No record | PR #17 | Interface fix | **Keep.** |
| 4.12 | `src/pimlo/notebook.py:43-48`, `src/pimlo/notebook.py:206-228`, `src/pimlo/brief.py:93` | Notebook refusals for thinking aloud ("?", "Wait —", "let me", "maybe I should") and for copied "p6 [2] " prefixes. These are small-model habits. A "?" outside quotes also blocks legitimate text. | 9B / small models | On refusal | No explicit approval (AGENTS.md "entry hygiene") | PR #31 | Tuning | **Keep or review** the "?" rule. |
| 4.13 | `src/pimlo/notebook.py:438-454`, `src/pimlo/brief.py:102`, `src/pimlo/laya_client.py:42` | Fast-question constraints (at least 2 options, at least one named byte) and a 0.6 confidence threshold, all shaped by Laya's batched yes/no style. | Laya | Always (brief), on refusal | The Laya fast layer is approved (rule 6, spec:170) | PR #3, #9 | Interface fix | **Keep.** |
| 4.14 | `src/pimlo/fast_loop.py:74-78`, `src/pimlo/prompts.py:163-165` | When a fast question breaks, the harness itself adds a notebook lesson "fast question failed: {error}", which can contain Laya internals ("state cut by N of M tokens"). | Laya | In the notebook | No record | PR #3 | Interface feedback; the harness writes into the bot's own notebook | **Keep or move to the problems line.** Low. |
| 4.15 | `src/pimlo/screen.py:9` | Image scale 3x, chosen on the 9B ("5x adds 0.6 s and 340 tokens per call", `docs/measurements/2026-11-move-and-see.md`). | 9B | Every screenshot | No record | PR #2, PR #30 | Interface fix | **Keep.** |

## Class 5: prompt text and harness rules tuned by watching runs

These read as generic but were written after watching this game or one model. Sorted by how much they steer play.

| # | file:line | What it is | Reaches model | Approved? | From (what was observed) | Cost of removing | Recommendation |
|---|---|---|---|---|---|---|---|
| 5.1 | `src/pimlo/prompts.py:145-150`, `src/pimlo/slow_brain.py:36` | Stale goal: after 3 stuck trips under one goal, every turn says "It is not working: set a new goal ... that aims at something different". It directs the model's planning. | Default on (`goal_staleness`) | Overnight mandate, "pending review" (AGENTS.md gotcha) | PR #29: the "Select badge #2" fixation (1,291 turns); the threshold "fires at turn 35-126 in every live fixation stretch" | Longer fixations. | **Owner decides.** Of the default-on lines, this one reads most like a hint. |
| 5.2 | `src/pimlo/brief.py:110`, `src/pimlo/brief.py:112` | "If the screen did not change after your presses, do something different" sits inside RULES, but it is strategy, not an owner rule: the spec's rule list (spec:56) does not include it. Also "when something did not work, try something different". | Always | No record | c72acb4 (first brief), PR #5 | Low. | **Move it out of RULES or remove it.** |
| 5.3 | `src/pimlo/prompts.py:143-144` | Stuck line: "Then try something you have not tried, for example the buttons you have used least, several presses in a row." That is an exploration strategy. | When stuck | Yes: PR #14 (A4, "All approved by the owner") | PR #14: the "robot / rapid pattern" dead end | More time stuck. | **Keep (approved)**, or cut it to "try something you have not tried". |
| 5.4 | `src/pimlo/brief.py:89` | "Before you believe that the speed, timing or order of a sequence matters, try the same buttons slowly ... the speed did not matter." It came from this run's "rapid alternating presses are required" superstition. In a fighter, timing is the game. | Always | No record | PR #9 (bb0918b); plan-4:15-22 | Superstitions may come back. | **Generalise** ("test whether timing matters") or remove. |
| 5.5 | `src/pimlo/brief.py:79` | "A game may act on only one of several buttons pressed together: ... compare it with each of its buttons pressed alone." It came from the RIGHT+UP superstition. | Always | Yes: PR #14 (A2) | PR #14 | Low. | **Keep.** |
| 5.6 | `src/pimlo/brief.py:81` | "Thinking is slow and pressing is fast ... send in one turn all the presses you are sure of", added because the 9B sent only 1-2 presses per turn. It tells the model how to play faster. | Always | No record | PR #17 | Slower play. | **Keep**: it describes the interface's cost. Low. |
| 5.7 | `src/pimlo/brief.py:86-87`, `src/pimlo/prompts.py:162` | EVIDENCE section ("Much of what changes on screen is the game running ... Judge a turn by your 'expect'") and "Vote on an entry only when this screen shows ...". Written after 632 of about 976 up-votes came from re-adds. | Always | No record | PR #9 | More superstitions. | **Keep** (method text, rule 2). |
| 5.8 | `src/pimlo/prompts.py:123-128`, `src/pimlo/brief.py:13-21`, `src/pimlo/affordances.py:215-229` | Action memory's "Buttons not pressed on their own on this screen yet". It nudges the model to explore by button. The "on their own" rule came from one menu (SELECT did nothing 70 times). | Default on (`affordances`) | Overnight mandate (rule 6) | PR #27, PR #33 | Less systematic exploring. | **Keep.** |
| 5.9 | `src/pimlo/prompts.py:74-78` | Press counts over the last 50 turns, and how long the goal has held. | Always | Yes: PR #14 (A6), rule 6 | PR #14 | Low. | **Keep.** |
| 5.10 | `src/pimlo/notebook.py:28-29` | Dedupe thresholds: word Jaccard 0.75 and trigram cosine 0.45, calibrated on this run's rewordings (19 of 25 entries). | On refusal | Topic dedupe approved 2026-11-09 | PR #19 | Notebook fills with copies. | **Keep.** |
| 5.11 | `src/pimlo/notebook.py:34`, `src/pimlo/notebook.py:37`, `src/pimlo/bot.py:497-498` | On stuck escalation, entries' votes are halved (5 newest protected), at most every 100 turns. Tuned on these runs. | Notebook contents | Halving approved 2026-11-09; HALVE_EVERY is an overnight change | PR #14, PR #28 | False lessons hold 20 votes for hours. | **Keep.** |
| 5.12 | `src/pimlo/brief.py:80` | "Your next screen is taken about half a second after your last press ends." | Always | Owner decision (PR #16) | PR #16 | Low. | **Keep.** |
| 5.13 | `src/pimlo/prompts.py:129-139`, `src/pimlo/brief.py:22-26` | Untried-first wording and contradiction marks, written against one model's priming and one menu trap. | Off by default | Overnight mandate; the replay showed no benefit | PR #31 | None. | **Remove** (no benefit measured). |
| 5.14 | `src/pimlo/brief.py:46`, `src/pimlo/brief.py:49-52`, `src/pimlo/prompts.py:60-62` | The button-labels note (off) and the "Recently removed" list (off, written after the Gemma notebook wipe). | Off by default | Owner review (labels); no explicit record (removed list) | PR #33, PR #43 | None. | **Keep off until measured.** |

## Method and reconciliation

Ten cheap (Haiku) agents gathered evidence: the strings that reach the model, harness constants, model
accommodations, the history of `brief.py`, `prompts.py` and `slow_brain.py`, PR bodies for #1-43, the spec,
plans and lessons, every measurement doc, and the containment checks. One independent agent (Sonnet) was given
only the criteria and the repo, not those findings, and swept on its own. I checked every row above against the
code at b1e3e73.

How the two lists compared:

- **Both found:** the default-on facts with tuned wording (1.1-1.4), RULES name and save (1.5), the Game Boy
  constants (2.1-2.4), the settle and repeat timings, the stuck and stale-goal lines, Bonsai sampling sent to
  Gemma, the hard-coded integration path, and the narrow containment test.
- **Only the independent sweep found:** the "place" notebook kind (1.15), the fast-example servo (1.17), the
  16-frame fast hold (2.12), the harness writing a notebook lesson (4.14), and free-text facts with no content check (3.H1).
- **Only my list found:** that the map names come from the disassembly's table (1.1), "do something different"
  placed in RULES without an owner record (5.2), and the AGENTS.md versus code mismatch on escalation (4.4).
- **Where I overruled the sweep:**
  - It marked "save your progress regularly" as unapproved. spec:56 lists it as an owner rule.
  - It said "Your next screen is taken about half a second..." has no record. PR #16 records it as an owner decision.
  - It said "Base your thought on this screen" has no record. PR #20 lists it as owner-approved F2.

## Owner decisions (2026-11-10)

The refactor streams cite the item numbers above, so those numbers stay as they are.

- Refactor every model-specific and game-specific item in this audit.
- Facts become a game plug-in. Names stay behind their own switch, and every fact defaults to off.
- Advice lines become facts with no imperatives.
- Delete `forced_explore`, `rules_reminder`, `contradiction_marks` and `affordance_untried_first`.
- Prove the result on a second console, which the owner will supply.
