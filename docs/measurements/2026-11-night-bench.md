# Night bench, 2026-11-10: fresh runs from zero (three 2-hour arms, one 1-hour model check)

## Result

The target was "Beat Brock" (the first gym leader, a boss the bot must beat) at 2:00 of play time,
on a fresh run. Play time is wall-clock time the bot spent playing (`totals.wall_s` in
progress.json), not the game's in-game clock.

No arm reached a single milestone (0 of 56), and Brock was not beaten. CONTROL and TREATMENT spent
nearly two hours in the starting bedroom (Reds House 2F). They reached the floor below only near the
end (CONTROL at 1:57, TREATMENT at 1:47). ARM3 was stuck in the title and options menus from 9 to 51
minutes (see the ARM3 section). It started the game at 1:04 and is the only arm that got outdoors:
Pallet Town at 1:39:59, 36 minutes and 655 turns after its game started. ARM4 (gemma in both roles,
1 hour) started the game at 0:07:39 and walked the most (591 steps in its hour, against 137, 293 and
none for CONTROL, TREATMENT and ARM3 at 1:00), but it stayed on 2F.

TREATMENT played 12% more turns (2085 vs 1863) and took 2.8 times the steps (605 vs 215). A step is
one tile the player walked, as the game's progress probe counts it. TREATMENT finished the intro
later (9:00 vs 6:26). It tripped the stuck flag more (72 vs 65 per hour; the flag is a counter that
trips when the bot seems to make no progress) and escalated more (62 vs 55). Escalation means a call
to the bigger second model.

Each arm ran once. With one run per arm, these differences cannot be separated from run-to-run
noise. The bench shows the harness is far from the target. It does not show which stack is better.
The ARM3 and ARM4 results are in their sections below.

## Arms

Each arm is one fresh run from zero (no saved progress) on the same setup. The arms differ by code
branch and by settings. Settings are on/off switches that the service accepts over HTTP.

| Arm | Branch @ SHA | Built from | Settings | Run id | Wall start–stop |
|---|---|---|---|---|---|
| CONTROL | bench/control @ ff610d7 | origin/main 208bd1d + bobbyrc/progress-guard ff610d7 (#26) | default (no run settings file exists on this stack) | first-run-20261110-003012 | 00:30:12–02:31:28 |
| TREATMENT | bench/treatment @ cae95de | main 208bd1d + progress-guard ff610d7 + affordance-memory 7f29be0 (#27, includes memory-toggle #25) + notebook-health 7d752e3 (#28) | memory_diffs OFF (set by POST /settings before the first turn), affordances ON | first-run-20261110-024112 | 02:41:12–04:42:16 |
| ARM3 | bench/arm3 @ eb8966e | main 208bd1d + progress-guard ff610d7 + move-and-see 877b59e (#30; stacks focus-shift 1ad3aad, which includes #27 and #28) | memory_diffs OFF, affordances ON, goal_staleness ON, rules_reminder OFF, repeat_presses ON | first-run-20261110-044240 | 04:42:40–06:43:59 |
| ARM4 | bench/arm3 @ eb8966e (same code as ARM3) | as ARM3 | as ARM3 | first-run-20261110-064423 | 06:44:22–07:45:07 |

Tests on each merged tree: 1108 / 1224 / 1281 / 1281 passed.

Local bench branches are not pushed.

**Models (CONTROL, TREATMENT and ARM3):** slow model `ternary-bonsai-2-9b` (the small model that
plays every turn), escalation model `google/gemma-4-26b-a4b-qat` (the bigger model, used when the
bot is stuck twice in a row and on turns that carry an operator message). Both run in LM Studio (the
local model server) on aspen, at `http://100.64.0.1:1234`. They are set with PIMLO_SLOW_MODEL and
PIMLO_ESCALATION_MODEL. The fast loop (Laya, a small question-answer model on the Mac's Neural
Engine) is on. The game runs in real time, with streaming off.

ARM4 is a model-ceiling check (owner rule 7 allows trying other local models): both the slow and the
escalation role run `google/gemma-4-26b-a4b-qat`. It ran for 1 hour (stopped at the 07:45 deadline
at 1:00:03 play).

TREATMENT is a best-guess harness, not a single-variable test. It bundles several changes at once.

## Milestones by play time

| Milestone | CONTROL | TREATMENT | ARM3 | ARM4 |
|---|---|---|---|---|
| (any of 56) | none in 2:00 | none in 2:00 | none in 2:00 | none in 1:00 |

## Milestones by turn

A turn is one cycle: the bot sees the screen, thinks, and presses.

| Milestone | CONTROL | TREATMENT | ARM3 | ARM4 |
|---|---|---|---|---|
| (any of 56) | none in 1863 turns | none in 2085 turns | none in 2008 turns | none in 609 turns |

### Areas reached

Areas are the only progress signal the runs gave. Each cell is play time (turn).

| Area | CONTROL play (turn) | TREATMENT play (turn) | ARM3 | ARM4 |
|---|---|---|---|---|
| Game started (first area: Reds House 2F) | 0:06:26 (123) | 0:09:00 (194) | 1:04:08 (1037) | 0:07:39 (86) |
| Reds House 1F | 1:57:00 (1809) | 1:47:02 (1879) | 1:27:28 (1463) | — |
| Pallet Town | — | — | 1:39:59 (1692) | — |

The first area is reached when the intro and naming sequence ends and the player first stands in
the game world.

### Tiles by play time

Tiles are distinct (map, x, y) positions in the progress samples (progress.jsonl), counted over
samples up to 5 s after each mark; positions visited between samples are missed, so these slightly
undercount.

| Play | CONTROL | TREATMENT | ARM3 | ARM4 |
|---|---|---|---|---|
| 0:20 | 8 | 4 | 0 | 8 |
| 0:40 | 13 | 9 | 0 | 10 |
| 1:00 | 18 | 17 | 0 | 16 |
| 1:20 | 22 | 17 | 5 | — |
| 1:40 | 23 | 17 | 14 | — |
| 2:00 | 28 | 21 | 27 | — |

## Curves (20-minute snapshots)

Each row is a snapshot taken every 20 minutes of play. Stuck/h gives the stuck trips per hour as
unchanged / repeat / goal (the three reasons; see the stuck flag in AGENTS.md). Esc/h is escalations
per hour. Latency is the turn time in seconds, median / 90th percentile. No-press is the share of
turns that pressed nothing. Entries is the number of notebook entries (the bot's own list of
beliefs, lessons and places). Mean votes is the average vote count per entry.

### CONTROL

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 360 | 52 | 1 | 44.2 / 5.9 / 2.9 | 17.7 | 3.0 / 4.4 | 2% | 10 | 1.40 | 1% | 20% |
| 0:40 | 718 | 83 | 1 | 50.5 / 3.0 / 1.5 | 19.3 | 2.9 / 4.4 | 2% | 27 | 1.33 | 2% | 19% |
| 1:00 | 1024 | 137 | 1 | 52.6 / 2.0 / 2.0 | 21.9 | 3.1 / 4.8 | 2% | 27 | 1.33 | 2% | 0% |
| 1:20 | 1292 | 153 | 1 | 50.0 / 6.0 / 2.2 | 23.1 | 3.1 / 4.9 | 2% | 23 | 1.17 | 3% | 9% |
| 1:40 | 1566 | 183 | 1 | 50.2 / 9.0 / 3.0 | 26.3 | 3.2 / 5.3 | 2% | 26 | 1.23 | 3% | 15% |
| 2:00 | 1863 | 215 | 2 | 45.3 / 16.9 / 3.0 | 27.4 | 3.2 / 5.4 | 2% | 19 | 1.16 | 3% | 42% |

### TREATMENT

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 418 | 50 | 1 | 44.6 / 14.9 / 5.9 | 23.8 | 2.4 / 3.8 | 1% | 7 | 1.57 | 2% | 0% |
| 0:40 | 785 | 127 | 1 | 50.7 / 9.0 / 4.5 | 23.9 | 2.5 / 4.2 | 1% | 25 | 1.28 | 2% | 28% |
| 1:00 | 1116 | 293 | 1 | 53.8 / 6.0 / 5.0 | 22.9 | 2.6 / 4.6 | 1% | 22 | 1.23 | 1% | 18% |
| 1:20 | 1434 | 392 | 1 | 61.3 / 4.5 / 5.2 | 28.4 | 2.7 / 4.7 | 0% | 20 | 1.20 | 1% | 10% |
| 1:40 | 1755 | 495 | 1 | 63.4 / 3.6 / 4.8 | 29.9 | 2.8 / 4.9 | 0% | 16 | 1.38 | 1% | 19% |
| 2:00 | 2085 | 605 | 2 | 63.8 / 4.0 / 4.5 | 30.9 | 2.8 / 5.0 | 0% | 18 | 1.39 | 1% | 33% |

Near-copy thoughts are the share of thoughts whose word overlap (Jaccard: shared words divided by
all words) is at least 0.6 with one of the previous 6 thoughts. Notebook near-copy is the share of
entries whose character-trigram cosine (overlap of three-letter pieces) is at least 0.45 with
another entry of the same kind.

Steps show — until the game started.

### ARM3

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 366 | — | 0 | 82.5 / 5.9 / 0.0 | 41.3 | 2.9 / 4.6 | 1% | 2 | 1.50 | 10% | 0% |
| 0:40 | 665 | — | 0 | 75.8 / 5.9 / 0.0 | 40.1 | 2.8 / 4.3 | 2% | 5 | 1.60 | 7% | 0% |
| 1:00 | 967 | — | 0 | 75.5 / 4.0 / 0.0 | 37.7 | 3.0 / 4.4 | 1% | 9 | 1.44 | 7% | 0% |
| 1:20 | 1333 | 49 | 1 | 72.4 / 3.7 / 0.0 | 35.1 | 2.9 / 4.3 | 1% | 6 | 1.00 | 6% | 0% |
| 1:40 | 1700 | 184 | 3 | 68.7 / 3.6 / 0.0 | 32.9 | 2.8 / 4.3 | 1% | 23 | 1.26 | 5% | 0% |
| 2:00 | 2008 | 388 | 3 | 64.3 / 3.0 / 0.0 | 29.9 | 2.9 / 4.6 | 1% | 25 | 1.36 | 4% | 0% |

### ARM4

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 203 | 127 | 1 | 24.0 / 0.0 / 0.0 | 6.0 | 2.7 / 4.3 | 0% | 27 | 2.70 | 17% | 0% |
| 0:40 | 412 | 355 | 1 | 27.0 / 0.0 / 0.0 | 7.5 | 2.8 / 4.5 | 0% | 33 | 1.27 | 17% | 0% |
| 1:00 | 609 | 591 | 1 | 32.0 / 0.0 / 0.0 | 11.0 | 2.8 / 4.1 | 0% | 38 | 1.13 | 24% | 0% |

## Finding: the escalation model's notebook ops are silently dropped

The escalation model (gemma) answers in JSON. The parser reads only exact key names. Gemma often
misspells them, so the parser never sees the data, and it reports nothing. Notebook ops are the
bot's edits to its notebook. Goals are one kind of notebook op.

- CONTROL: 54 of 55 escalated (gemma) answers had unknown top-level keys, and 49 of 55 put the
  notebook under a misspelled key (`notebook-op`, `notebook_op` and other variants); none used the
  exact key `notebook`.
- TREATMENT: 62 of 62 had unknown top-level keys and 59 of 62 a misspelled notebook key; none used
  `notebook`.
- Its `expect` field (the bot's prediction of what the next screen will show) is often misspelled
  too: `expect ` with a trailing space, `expectates`, `expect-screen-changed`.

Effect: nearly every escalated turn loses its notebook ops (goals included) and its expectation.
Nothing reports the loss.

Cause: the SCHEMA in `src/pimlo/slow_brain.py` (it starts at line 31; its required list is at line
63) has no `additionalProperties: false`, and it requires only `thought` and `presses`. `parse_turn`
reads the notebook list with `_items(data, "notebook", problems)` at line 329.

Consequence seen in the runs: TREATMENT had no goal for its first 98 minutes. Gemma sent 7 goal ops
under misspelled keys, and all were dropped; the slow model sent one goal op, at about 98 minutes,
and a goal was set on 365 of 2086 turns. CONTROL's slow model sent 7 goal ops (gemma's 4 were
dropped), the first on its 330th turn (18.7 min), the turn after an "unchanged" stuck trip; a goal
was set on 1537 of 1866 turns. The fix is on move-and-see's branch (#30), so ARM3 and ARM4 include
it: none of their 60 and 11 gemma answers had an unknown top-level key, and goal ops landed (ARM3
55, ARM4 186).

## ARM4 against the others at 0:20, 0:40, 1:00

All values are at the 1:00 mark.

| Measure | CONTROL | TREATMENT | ARM3 | ARM4 |
|---|---|---|---|---|
| Milestones | 0 | 0 | 0 | 0 |
| Areas | 1 | 1 | 0 | 1 |
| Tiles | 18 | 17 | 0 | 16 |
| Steps | 137 | 293 | — | 591 |
| Turns | 1024 | 1116 | 967 | 609 |
| Latency median (s) | 3.1 | 2.6 | 3.0 | 2.8 |
| Escalations per hour | 21.9 | 22.9 | 37.7 | 11.0 |
| Gemma timeouts per hour | 0 | 0 | 2 | 9 |

A timeout is a planner call that ran past its time limit (the turn notes "your reply was cut off ...
exceeded timeout_s"); every timeout in the bench was an escalated gemma turn. Whole runs: CONTROL 1,
TREATMENT 0, ARM3 2, ARM4 9.

ARM4's median time between turns was 3.1 s, like ARM3's 3.2 s, but its mean was 5.9 s against 3.7 s:
it sent 148 repeat presses in the hour (378 presses ran) against ARM3's 38 (151), and each repeat
waits for the screen to settle. That is the likely reason it had fewer turns and more steps; the
medians alone do not show it.

Gemma as the slow model was fast (median 2.8 s per turn, never near the 15 s stop rule, which ends a
run whose median turn exceeds 15 s) and had 9 timeouts in its hour (the 9B arms had 0–2), but its
thoughts repeat more: 17–24% near-copies against 1–2% for CONTROL and TREATMENT and 7–10% for ARM3
at the same marks. One hour of one run says nothing about whether gemma would get further.

ARM4 carries the same #30 edit regression as ARM3 (see the ARM3 section), worse: 267 of its 275 edit
ops were rejected for having no text.

## aspen contention

apple runs the live bot. For each arm, the bench paused it and resumed it afterwards. aspen's
request log counts every chat request. Requests from anything other than the bench are "foreign".

- CONTROL: apple paused 00:30:05, resumed 02:31:28. The arm ran 00:30:12–02:31:28. aspen logged 1868
  chat requests in that window vs 1867 bench turns, so about 1 foreign request.
- Between arms: focus-shift's 20 calls ran 02:32:23–02:40:36 (replay started 02:32:16). apple was
  up, and no bench arm was active. apple also ran between arms: 02:31:28–02:41:12 (about 10 min,
  which includes focus-shift's calls), 04:42:16–04:42:40 and 06:43:59–06:44:22 (about 20 s each).
- TREATMENT: apple paused 02:41:12, resumed 04:42:16. The arm ran 02:41:12–04:42:16. aspen logged
  2141 requests vs 2087 bench turns, so about 54 foreign requests. That matches stream
  move-and-see's announced load (at most 1 call per 30 s): light.
- ARM3: apple paused 04:42:40, resumed 06:43:59. aspen logged 2010 requests vs 2009 bench turns, so
  about 1 foreign request.
- ARM4: apple paused 06:44:22, resumed 07:45:07. aspen logged 702 requests vs 611 bench turns, so
  about 91 foreign requests, from evidence-over-belief's replay (at most 90 calls, 20 s apart):
  light.

## How to rerun

Each arm needs its own worktree (a second checkout of the repo) with the branches merged in order.
TREATMENT also needs ff610d7. It is not an ancestor of 7f29be0, so the 7f29be0 and 7d752e3 merges
alone do not give the cae95de tree.

```
# CONTROL
git worktree add -b bench/control <dir> origin/main && git -C <dir> merge ff610d7

# TREATMENT
git worktree add -b bench/treatment <dir> origin/main && git -C <dir> merge ff610d7 7f29be0 7d752e3

# ARM3
git worktree add -b bench/arm3 <dir> origin/main && git -C <dir> merge ff610d7 877b59e

# ARM4: the ARM3 tree, with PIMLO_SLOW_MODEL=google/gemma-4-26b-a4b-qat (both roles gemma) in the launch below

# Launch (from the arm's worktree). Link the ROM first:
#   mkdir -p <tmp data dir>/roms && ln -sf ~/.local/share/pimlo/roms/pokemon_red.gb <tmp data dir>/roms/pokemon_red.gb
# The API token comes from ~/.config/pimlo/secrets.env, as the service reads it.
env -u PIMLO_HISTORY_DIR PIMLO_DATA_DIR=<tmp data dir> PIMLO_PLANNER_URL=http://100.64.0.1:1234 \
  PIMLO_SLOW_MODEL=ternary-bonsai-2-9b PIMLO_ESCALATION_MODEL=google/gemma-4-26b-a4b-qat \
  PIMLO_SERVICE_LOG=<tmp data dir>/service.log bash deploy/apple/run-forever.sh --no-stream --port 8797

# Settings, POSTed after the service is up (TREATMENT, ARM3 and ARM4 POSTed only memory_diffs=false and kept every other setting at its default; CONTROL's stack has no settings, so it made no POST)
curl -X POST -H 'Content-Type: application/json' -d '{"name":"memory_diffs","value":false}' http://127.0.0.1:<port>/settings

# Pause and resume apple's live bot
curl -s -m 10 -X POST -H 'Content-Type: application/json' -H 'Host: apple.local.example.com' -d '{"name":"pause"}' http://apple.local.example.com:8787/command
curl -s -m 10 -X POST -H 'Content-Type: application/json' -H 'Host: apple.local.example.com' -d '{"name":"resume"}' http://apple.local.example.com:8787/command

# Snapshot one run (the watcher ran this every 20 min of play, and at the stop)
python3 docs/measurements/night_bench.py <run dir> --label CONTROL --jsonl snaps.jsonl

# Side-by-side report
uv run python -m pimlo.benchmark report <run dir>...

# Contention: count aspen chat requests in the arm window (start and stop use the log's own time format; check one line first)
ssh aspen 'grep -h "Received request: POST to /v1/chat/completions" ~/.lmstudio/server-logs/2026-11/2026-11-10.*.log | cut -c2-20 | awk "\$0>=\"<start>\" && \$0<=\"<stop>\"" | wc -l'
```

A watcher stopped CONTROL, TREATMENT and ARM3 at 2:00 of play (progress.json `totals.wall_s` of 7200
or more) or at Brock. ARM4's watcher stopped it at 1:00 of play, at the 07:45 deadline, or if the
median turn passed 15 s; the deadline came first, at 1:00:03 play. Each watcher took a final
snapshot and resumed apple.

## ARM3: the menu stall

ARM3 did not start its game until 1:04. From 9.2 to 50.8 minutes it saw no new screen. It was in the
title menu (NEW GAME, OPTION) and the OPTION menu. It left by pressing A and B on NEW GAME, then played
Oak's dialogue.

- **Trigger (model behaviour):** at 0:18 it pressed DOWN once, which moved the cursor to OPTION. It
  then pressed SELECT again and again, apparently believing SELECT might confirm. Over the 634 stall
  turns it pressed SELECT 355 times, UP 328, DOWN 164, A 20, B 2 and START 5. CONTROL and TREATMENT
  pressed A on NEW GAME at 0:30–0:36 (A was their top new-screen press: 8 and 7 times; ARM3 did so
  once in its first 12 minutes).
- **Code contributor (#30, move-and-see's branch, a parallel workstream):** the new strict schema
  for notebook items (the JSON shape the model's answer must follow) fixes the order of fields. Once
  the model writes `id`, it can no longer write `text`, so it puts the edit text in `name`. Over the
  whole run 119 of its 148 edit ops were rejected ("edit: text must be a non-empty string"), 49 of
  60 during the stall; TREATMENT rejected 0 of 134 and CONTROL 0 of 153. Raw answers:
  - `{"op":"edit","id":"p1","name":"CANCEL is at bottom; press UP to go up."}`
  - `{"op":"edit","id":"l1","delta":-1,"name":"navigates menu options; right selects current option",...}`
- **Topic dedupe** (refuses a new entry whose topic is too close to an existing one, and says to
  edit that entry instead): it refused adds at about the same rate as in the other arms (216 in 2008
  turns; CONTROL 276 in 1866, TREATMENT 285 in 2086; 60 during the stall). What differed is the
  remedy: in ARM3 the edits it asks for mostly failed, so corrections such as "SELECT does nothing"
  rarely landed.
- **Affordance dilution** (the hint line that says what each set of presses did on this screen): on
  the stuck menu screen it read "SELECT → nothing changed 70×", but beside it "UP then SELECT → same
  screen, something changed 28×" (the cursor had moved), so SELECT combinations looked like they
  worked.
- **Goal-stale hint** (shown when the goal has not changed for many turns): on 267 of 634 turns. The
  model only reworded its menu goal (146 turns) and did not try a different button.
- **Not causes:** repeat presses (31 in the stall; they worked as designed), goal staleness, and key
  normalisation (the parser's fix for misspelled key names: 0 presses dropped, 0 unknown top-level
  keys in its 60 gemma answers).
- **Near-copies:** 72 of 1038 thoughts (7%; 10% at 0:20), one repeated loop, clustered at 0–10 and
  40–50 minutes.
- **Verdict:** most likely model behaviour started it (the cursor moved to OPTION, plus the belief
  that SELECT confirms), and #30's edit regression kept the bot from correcting its menu lessons.
  This is one run, and ARM3 differs from TREATMENT in code and in three settings, so the cause is
  not isolated. Both findings went back to their streams before merge.