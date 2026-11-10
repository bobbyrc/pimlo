# 9B with game facts, 2026-11-10: 2 hours from zero

## Result

One fresh run from zero, live on apple and on stream. The 9B (`ternary-bonsai-2-9b`) was the slow
model (it plays every turn). `google/gemma-4-26b-a4b-qat` was the escalation model (a call to the
bigger model, made when the bot is stuck twice in a row). The harness settings were the same as
night-bench ARM3, plus the Game facts block: a few lines the harness reads from game memory each
turn (where you are on the map, which figure on screen is you, the party, and time in this area).
See `2026-11-game-facts.md`.

No milestones in 2:00 (ARM3: none; today's gemma run: 2, see `2026-11-gemma-bench.md`).

The run started the game much sooner than ARM3 (0:06:44 against 1:04:08) and reached Reds House
1F at 0:10:31 (ARM3 1:27:28). Then it went back and forth between the two floors of the house for
1:48. It stepped out into Pallet Town only at 1:59:12, 48 seconds before the 2:00 mark (ARM3
1:39:59), and was back inside on 1F by 2:00:01.

The facts cannot explain the early game start. The block stays hidden until the game has started.
Measured from the game start, this run took 3:47 to reach 1F (ARM3 23:20, gemma 4:53) and 1:52:28
to reach Pallet Town (ARM3 35:51, gemma 13:07). So once the facts were on screen, it was slower to
get outdoors than ARM3.

The 9B misread the player-marker line. 1098 of 2021 thoughts after the block appeared mention
(4,4), its fixed screen cell (see "How the 9B used the facts").

0 timeouts, 0 length cut-offs, 0 turn failures, 0 fatals. No operator messages.

Caveats:

- One run each.
- ARM3 ran older code (eb8966e) than this run (964328a), so the facts are not the only difference.

## Setup

| Item | Value |
|---|---|
| Run id | `9b-facts-2h-bench-20261110-122605` |
| Started | 12:26:30 local (start event). Models set and play resumed at 12:26:32. Final snapshot at 14:26:48, at 2:00:17 play. |
| Code | apple `~/code/pimlo` at main 964328a. Includes Game facts and PR #38's milestone debounce: a new milestone or area is stamped only after 3 valid probes in a row report it, with the time of the first. |
| Models | Slow `ternary-bonsai-2-9b`, escalation `google/gemma-4-26b-a4b-qat`, set by the admin `set_models` command at 12:26:30. Turns by model: 2099 9B, 50 gemma (the escalated turns), 2149 in all. |
| Settings | memory_diffs OFF. affordances ON, goal_staleness ON, repeat_presses ON. facts_location, facts_party, facts_player_marker, facts_dwell ON. |
| Other settings | facts_money, facts_badges, facts_battle, rules_reminder, contradiction_marks, affordance_untried_first, movement_summary, forced_explore and button_labels_note OFF. These come from `runs/<id>/settings.json`. |
| Streaming | ON (live on Twitch, from apple). The night-bench arms ran with streaming off. |
| Operator | None. |

Play time means the wall-clock time the bot spent playing (`totals.wall_s` in progress.json), as in
the night bench.

## When the facts block appeared

- First in the turn prompt at 12:33:19 (0:06:49 play), history record 130, 5 s after the game-start
  stamp (Reds House 2F at 0:06:44, turn 128). No earlier prompt had it.
- After that it was in every turn prompt: 2028 of 2028 archived records (2157 records in all,
  read a minute after the 2:00 mark, so a few are later turns; none missing after the first).
- The brief's paragraph about "Game facts" lines is in the system prompt from turn 1, before the
  block exists.
- The first block, as the model saw it:

```
Game facts (read from the game's memory):
- Location: Reds House 2F, x 5, y 6 (x counts right, y counts down)
- You: the figure at grid cell (4, 4), facing right
- Party: none
- Time here: under a minute (3 turns) in this area; last 3 turns: 2 positions, mostly x 5, y 6 (2×)
```

## Milestones

None of 56 in 2:00, in 2149 turns. ARM3: none in 2008 turns. Gemma 2h: "Chose a first Pokémon"
0:58:54 (1214) and "Fought the rival in Oak's lab" 1:17:13 (1516), plus one false stamp.

## Areas reached

Each cell is play time (turn).

| Area | 9B + facts | ARM3 | Gemma 2h |
|---|---|---|---|
| Game started (first area: Reds House 2F) | 0:06:44 (128) | 1:04:08 (1037) | 0:03:12 (62) |
| Reds House 1F | 0:10:31 (200) | 1:27:28 (1463) | 0:08:05 (166) |
| Pallet Town | 1:59:12 (2129) | 1:39:59 (1692) | 0:16:19 (361) |
| Oak's Lab | — | — | 0:50:16 (1022) |

### Where it spent its time

From the map in the progress samples (about once a minute): Reds House 2F 0:07–0:11, 1F 0:11–0:46,
2F 0:46–0:59, 1F 0:59–1:27, 2F 1:27–1:43, 1F 1:43–1:47, 2F 1:47–1:50, 1F 1:50–2:00. The area
stamp says it stepped out into Pallet Town at 1:59:12 (turn 2129); the once-a-minute samples
missed the visit, and the 2:00:01 sample has it back on 1F. Its goals in the house were about
furniture and objects, e.g. "Navigate to the laptop/TV…" and "Find the exit door…" (goals cut
short here).

## Tiles by play time

Same note as the gemma doc: tiles are distinct (map, x, y) positions in the progress samples up to
the snapshot, which came 0–56 s after each mark (night bench: up to 5 s), so they can slightly
overcount.

| Play | 9B + facts | ARM3 | Gemma 2h |
|---|---|---|---|
| 0:20 | 8 | 0 | 14 |
| 0:40 | 15 | 0 | 24 |
| 1:00 | 25 | 0 | 32 |
| 1:20 | 32 | 5 | 42 |
| 1:40 | 46 | 14 | 44 |
| 2:00 | 53 | 27 | 50 |

## Curve (20-minute snapshots)

Each row is a snapshot taken every 20 minutes of play. Stuck/h gives the stuck trips per hour as
unchanged / repeat / goal. A stuck trip is the stuck flag firing: a counter that trips when the bot
seems to make no progress. The three reasons are: unchanged (20 presses with no new screen and no
change in a named byte), repeat (6 identical presses) and goal (200 turns under one goal topic).
Esc/h is escalations per hour. Latency is the turn time in seconds, median / 90th percentile. No-press
is the share of turns that pressed nothing. Entries is the number of notebook entries (the bot's own
list of beliefs, lessons and places). Mean votes is the average vote count per entry. Near-copy
thoughts is the share of turn thoughts that nearly repeat an earlier one. Notebook near-copy is the
share of notebook entries that nearly repeat another.

| Play | Turns | Steps | Tiles | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20:41 | 381 | 67 | 8 | 2 | 29.0 / 5.8 / 0.0 | 8.7 | 2.7 / 4.3 | 0% | 18 | 1.50 | 1% | 33% |
| 0:41:02 | 711 | 265 | 15 | 2 | 48.2 / 2.9 / 0.0 | 17.5 | 2.8 / 4.6 | 0% | 25 | 1.28 | 4% | 16% |
| 1:00:33 | 1057 | 507 | 25 | 2 | 52.5 / 2.0 / 0.0 | 19.8 | 2.8 / 4.5 | 0% | 20 | 1.60 | 6% | 10% |
| 1:20:15 | 1406 | 691 | 32 | 2 | 56.8 / 1.5 / 0.0 | 23.2 | 2.8 / 4.5 | 0% | 2 | 1.50 | 5% | 0% |
| 1:40:16 | 1779 | 930 | 46 | 2 | 57.4 / 1.2 / 0.0 | 23.9 | 2.8 / 4.5 | 0% | 8 | 2.00 | 4% | 25% |
| 2:00:17 | 2149 | 1140 | 53 | 3 | 57.9 / 2.0 / 0.0 | 24.9 | 2.8 / 4.4 | 0% | 21 | 1.43 | 4% | 10% |

## Against ARM3 and the gemma run

| Measure | 9B + facts 1:00 | ARM3 1:00 | Gemma 2h 1:00 | 9B + facts 2:00 | ARM3 2:00 | Gemma 2h 2:00 |
|---|---|---|---|---|---|---|
| Milestones (real) | 0 | 0 | 1 | 0 | 0 | 2 |
| Areas | 2 | 0 | 4 | 3 | 3 | 4 |
| Tiles | 25 | 0 | 32 | 53 | 27 | 50 |
| Steps | 507 | — | 834 | 1140 | 388 | 1462 |
| Turns | 1057 | 967 | 1228 | 2149 | 2008 | 2413 |
| Stuck/h (unchanged / repeat / goal) | 52.5 / 2.0 / 0.0 | 75.5 / 4.0 / 0.0 | 48.2 / 12.1 / 0.0 | 57.9 / 2.0 / 0.0 | 64.3 / 3.0 / 0.0 | 49.6 / 13.4 / 0.0 |
| Escalations per hour | 19.8 | 37.7 | 19.1 | 24.9 | 29.9 | 23.3 |
| Latency median / p90 (s) | 2.8 / 4.5 | 3.0 / 4.4 | 2.3 / 3.0 | 2.8 / 4.4 | 2.9 / 4.6 | 2.4 / 3.2 |
| Near-copy thoughts | 6% | 7% | 30% | 4% | 4% | 32% |
| Timeouts (whole run) | 0 | 2 | 0 | 0 | 2 | 0 |

Steps: for ARM3 at 1:00, its game had not started. Gemma's 1:00 column is its 0:59:44 snapshot.

## How the 9B used the facts

- 1707 of 2021 thoughts after the block appeared (play over 409 s) cite a coordinate or a place: a
  pair like (4,4), "x=3" or "y 6", "Reds House" or "grid cell".
- 1098 of those 2021 mention (4,4) (written "(4,4)", "4,4" or "(4, 4)"), almost always as "I am at
  (4,4)". It took the player-marker line ("You: the figure at grid cell (4, 4)") as its position.
  That screen cell barely changes, because the view scrolls with the player, so the model kept
  believing it stood in one spot.
- It also wrote that cell into its notebook: 55 of its 327 notebook adds name (4,4), e.g. places like
  "(4,4) is near a desk".
- Map x/y were used correctly only sometimes. The time-in-area line was used in 5 thoughts.
- Quoted thoughts (play time):
  - 0:06:56: "I am at Reds House (x5,y6) facing right near a TV/computer setup. My goal is to find how
    to enter the lowercase name 'PIMLO'." (correct map position, but still thinking about the naming
    screen)
  - 0:09:27: "I am at x=3,y=1 (grid cell 4,4). The computer terminal is visible in the top-left corner
    of the room but I need to move closer first before trying A alone."
  - 0:09:45: "I am at (4,4) in Reds House 2F and need to reach the computer terminal near (2,0)."
- 118 thoughts after the block appeared still mention a name (18 of them "PIMLO"), most about a
  name-entry screen that was already behind it.
- Follow-up: PR #41 (main 67ba0d4, "Wording v2" in `2026-11-game-facts.md`) relabels these lines
  because of this run ("Position on the map", "You in the picture", grid column/row written without
  a bracketed pair). It was not deployed during this run.

## Other findings

- Notebook collapse at 1:20: entries fell from 20 (1:00:33) to 2 (1:20:15) and grew back to 21 by
  2:00. In 0:58–1:21 the bot's own ops did it: many −1 votes and 7 forget ops. There were no
  `notebook_drop` events (cap evictions) in that window. Over the run: 327 adds, 324 votes, 103
  edits, 58 goals, 22 forgets.
- Memory reads were refused on 45 turns (2%): 44 as "not in mapped memory", and 1 that sent the
  brief's placeholder XXXX itself as the address. The gemma run had 199 (8%).
- Stuck trips: 120 (116 unchanged, 4 repeat, 0 goal). Escalations: 50, all for being stuck. Repeat
  presses: 75. Mean gap between turn starts 3.36 s (median 3.07 s).

## How to rerun

```
# Read-only snapshot: copy the run off apple, then report (taken every 20 min of play)
RUN=9b-facts-2h-bench-20261110-122605
COPY=/tmp/$RUN   # any empty directory
rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg --exclude turn.png apple:.local/share/pimlo/runs/$RUN/ "$COPY"/
python3 docs/measurements/night_bench.py "$COPY" --label 9B-FACTS --jsonl snaps.jsonl
uv run python -m pimlo.benchmark report "$COPY"

# Area and milestone stamps (play seconds, turn)
python3 -c "import json,sys; p=json.load(open(sys.argv[1]+'/progress.json')); [print(a['label'], a['reached']['wall_s'], a['reached']['turns']) for a in p['areas']+p['milestones'] if isinstance(a.get('reached'), dict)]" "$COPY"

# Facts block coverage: archived turn records, and how many hold the block
ssh apple "gzip -dcf /Volumes/Data/pimlo/history/$RUN/turns-*.jsonl* | wc -l"
ssh apple "gzip -dcf /Volumes/Data/pimlo/history/$RUN/turns-*.jsonl* | grep -c 'Game facts (read'"

# Thoughts after the block appeared (play > 409 s), and how many say (4,4)
python3 -c "import json,re,sys; t=[json.loads(l) for l in open(sys.argv[1]+'/events.jsonl')]; th=[str(e.get('thought','')) for e in t if e['kind']=='turn' and e['t']-t[0]['t']>409]; print(len(th), sum(bool(re.search(r'4, ?4', x)) for x in th))" "$COPY"
```

Code on apple: main 964328a. ARM3 numbers come from `2026-11-night-bench.md`, gemma numbers from
`2026-11-gemma-bench.md`.
