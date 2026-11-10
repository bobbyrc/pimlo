# Gemma bench, 2026-11-10: gemma 4 26B in both roles, 2 hours from zero

## Result

One fresh run from zero, live on apple and on stream. The model was `google/gemma-4-26b-a4b-qat`
in both roles: the slow model (it plays every turn) and the escalation model (a call to the bigger
model, used when the bot is stuck twice in a row and on turns that carry an operator message). The
harness settings were the same as night-bench ARM3, the 9B run.

The run reached 2 real milestones in 2:00 of play:

- "Chose a first Pokémon" at 0:58:54 (turn 1214).
- "Fought the rival in Oak's lab" at 1:17:13 (turn 1516). The bot won: money went from ₽3000 to
  ₽3175, and Charmander went from L5 to L6.

ARM3 reached none in 2:00. ARM4 (gemma, 1 hour, before the reply cap) reached none in 1:00.

A third stamp, "Caught a second Pokémon" at 0:58:07 (turn 1199), is false (see "False milestone"
below).

Areas came far sooner than in ARM3. Pallet Town was reached at 0:16:19, against ARM3's 1:39:59.

There were 0 planner timeouts (ARM4 had 9 in its hour). A planner timeout is a model call that hits
its 180 s limit. There was 1 length cut-off (a reply stopped by the 1024-token cap from PR #35), and
0 fatals.

Caveats, one sentence each:

- This is one run only.
- The owner sent one operator message at 1:12:51 play, 4.4 minutes before the rival milestone (the owner, not the harness or the coordinator).
- The first 5 turns ran on the 9B before the model swap.

## Setup

| Item | Value |
|---|---|
| Run id | `gemma-2h-bench-20261110-102152` |
| Started | 10:22:15 local (start event). Models swapped and play resumed at 10:22:32. Final snapshot at 12:23, at 2:00:56 play. |
| Code | apple `~/code/pimlo` at main 08bd557. Includes PR #35 (the 1024-token reply cap) and the archived `cut_off_tail` (the last 1,000 streamed characters of a cut-off reply). |
| Models | Slow and escalation `google/gemma-4-26b-a4b-qat`, set by the admin `set_models` command at 10:22:32. The first 5 turns (title screen) used `ternary-bonsai-2-9b`. |
| Turns by model (turn events in the final copy) | 2410 gemma, 5 9B, 2415 in all. progress.json had counted 2413 when it was last written, a few seconds before the copy. |
| Settings | memory_diffs OFF. affordances ON, goal_staleness ON, repeat_presses ON. |
| Other settings | rules_reminder, contradiction_marks, affordance_untried_first, movement_summary, forced_explore and button_labels_note all OFF. These come from `runs/<id>/settings.json` and match ARM3. |
| Streaming | ON (live on Twitch, from apple). The night-bench arms ran with streaming off. |
| Operator | One message from the owner at 11:35:07 (1:12:51 play): "You are the character in the center of the screen". It was delivered on one escalated turn. The bot replied: "I'll try moving right again to see if I can bypass the table or if I'm blocked by it." |

Play time means the wall-clock time the bot spent playing (`totals.wall_s` in progress.json), as in
the night bench.

## Milestones

Milestones are game goals that the progress probe stamps. The probe is the game-specific code that
reads the game's memory to decide what has happened. It never reaches the model.

### Milestones by play time (turn)

| Milestone | GEMMA 2h | ARM3 (9B, 2:00) | ARM4 (gemma, 1:00) |
|---|---|---|---|
| Chose a first Pokémon | 0:58:54 (1214) | — | — |
| Fought the rival in Oak's lab | 1:17:13 (1516) | — | — |
| Caught a second Pokémon | 0:58:07 (1199) **false stamp** | — | — |
| (any other of 56) | none | none | none |

### False milestone

The progress probe stamped "Caught a second Pokémon" 15 turns before the starter was chosen. Its
rule is "pokédex owned count ≥ 2" (`second_mon` in `src/pimlo/games/pokemon_red/progress.py`).

Three progress samples show one transient read:

- At 0:58:00 play, the dex owned count was 0 and the party was empty.
- At 0:58:07, the dex owned count was 4 and the party was empty.
- By the 0:59:44 snapshot, the display showed 1 owned and Charmander in the party.

A milestone latched on its first true sample, so one read stamped it. The read was real, not noise:
the game's starter-dex routine (`engine/events/starter_dex.asm` in the pokered disassembly) marks 4
species as owned while a starter's pokédex page is on screen, before the got-starter flag is set.
PR #38 fixes this: a new milestone or area is recorded only after 3 valid probes in a row report it,
and the dex-owned rule also requires the got-starter flag. It was deployed after this run, so this
run's progress.json still holds the false stamp.

## Areas reached

Areas are the rooms and towns the progress probe has seen. Each cell is play time (turn).

| Area | GEMMA 2h | ARM3 | ARM4 |
|---|---|---|---|
| Game started (first area: Reds House 2F) | 0:03:12 (62) | 1:04:08 (1037) | 0:07:39 (86) |
| Reds House 1F | 0:08:05 (166) | 1:27:28 (1463) | — |
| Pallet Town | 0:16:19 (361) | 1:39:59 (1692) | — |
| Oak's Lab | 0:50:16 (1022) | — | — |

### Where it spent its time

These come from the map in the progress samples, which are taken about once a minute.

- Pallet Town, 0:17–0:51 (about 34 min): mostly near the north edge, with goals like "Interact with
  the NPC on the path".
- Oak's Lab, 0:51–1:53:14 (about 62 min). After the rival battle (1:17) it stood at (9, 8) from about
  1:20 to 1:53, with goals like "Explore the shop and find an exit" and "Reach the NPC on the right".
  In the 440 turns before 1:40, 197 turns pressed UP alone and 173 pressed RIGHT (alone,
  repeated, or with A).
- Back in Pallet Town from 1:53:14 to the end.

## Tiles by play time

A tile is a distinct (map, x, y) position in the progress samples, up to the snapshot. The snapshot
came 0–56 s after each mark (night bench: up to 5 s after). So these can slightly overcount against
the night bench.

| Play | GEMMA 2h | ARM3 | ARM4 |
|---|---|---|---|
| 0:20 | 14 | 0 | 8 |
| 0:40 | 24 | 0 | 10 |
| 1:00 | 32 | 0 | 16 |
| 1:20 | 42 | 5 | — |
| 1:40 | 44 | 14 | — |
| 2:00 | 50 | 27 | — |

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
| 0:20:31 | 437 | 300 | 14 | 3 | 52.6 / 8.8 / 0.0 | 14.6 | 2.1 / 2.8 | 0% | 23 | 3.13 | 32% | 9% |
| 0:40:52 | 861 | 580 | 24 | 3 | 49.9 / 10.3 / 0.0 | 17.6 | 2.2 / 2.9 | 0% | 34 | 2.09 | 33% | 18% |
| 0:59:44 | 1228 | 834 | 32 | 4 | 48.2 / 12.1 / 0.0 | 19.1 | 2.3 / 3.0 | 0% | 46 | 2.11 | 30% | 26% |
| 1:20:44 | 1582 | 1043 | 42 | 4 | 48.3 / 17.1 / 0.0 | 22.3 | 2.4 / 3.2 | 0% | 43 | 2.07 | 29% | 21% |
| 1:40:25 | 2020 | 1083 | 44 | 4 | 51.4 / 16.1 / 0.0 | 24.5 | 2.4 / 3.2 | 0% | 38 | 1.18 | 32% | 29% |
| 2:00:56 | 2413 | 1462 | 50 | 4 | 49.6 / 13.4 / 0.0 | 23.3 | 2.4 / 3.2 | 0% | 42 | 1.55 | 32% | 31% |

"Areas" here counts the 4 areas in the Areas table (Reds House 2F, Reds House 1F, Pallet Town, Oak's Lab).

## Against ARM3 and ARM4

| Measure | GEMMA 2h at 1:00 | ARM4 at 1:00 | GEMMA 2h at 2:00 | ARM3 at 2:00 |
|---|---|---|---|---|
| Milestones (real) | 1 | 0 | 2 | 0 |
| Turns | 1228 | 609 | 2413 | 2008 |
| Steps | 834 | 591 | 1462 | 388 |
| Tiles | 32 | 16 | 50 | 27 |
| Latency median (s) | 2.3 | 2.8 | 2.4 | 2.9 |
| Escalations per hour | 19.1 | 11.0 | 23.3 | 29.9 |
| Timeouts | 0 | 9 | 0 | 2 |
| Length cut-offs | 0 | — (no cap yet) | 1 | — (no cap yet) |

ARM4's 9 timeouts each lost the whole 180 s planner limit, about 27 minutes of its hour (9 × 180 s).
That is the likely main reason it played half the turns (609 vs 1228).

Here the mean gap between turn starts was 3.01 s (median 2.87 s) over the run. There were 888 repeat
presses (a press with a repeat count, which waits for the screen to settle between repetitions).
ARM4's mean gap was 5.9 s.

Near-copy thoughts stayed at 29–33% all run. ARM3 had 4–10% and ARM4 had 17–24%. Gemma repeats its
thoughts more than the 9B, and it still made the most progress.

## Timeouts and cut-offs

- 0 timeouts in 2:00. A timeout is counted from problem text containing "timeout_s".
- 1 length cut-off. A cut-off is a reply that the 1024-token cap (the most output tokens one reply
  may use) stopped. The turn that started at 11:39:36 (1:17:20 play, just after the rival
  battle) ended at 11:39:52 (1:17:37 play), 16.2 s later. That is close to the ~17 s that
  2026-11-gemma-timeouts.md predicts for a capped runaway, instead of 180 s. Its problem was
  "your reply was cut off after its presses (reply hit the 1024-token limit); the rest of it was
  lost". Its thought ("The text box is cut off, so I need to advance it to see the rest of the
  message.") and its A press survived and ran.
- What gemma repeated (the archived `cut_off_tail`): a notebook entry's `evidence` string that began
  `Screen shows 'POK`. It then repeated the JSON escape `\u0000` (a NUL character) until the cap. It
  seems to have tried to quote on-screen text it could not read, and degenerated into one repeated
  token.
- Logging gap: a cut-off turn is logged with `latency_s` 0.0 in its turn event and in its archived
  record. It has no prompt or completion token counts. The latency medians above include that one
  0.0. With one such turn in 2413 the effect is nil. A run with many cut-offs would understate
  latency.

## Other findings

- Memory reads at address 0000. On 199 of 2413 turns (8%) the model asked to read memory starting
  at 0000 (195 reads) or at another low address (0100, 0200, 0800: 4 reads). Each was refused as
  "not in mapped memory" (for example "address 0x0000 is not in mapped memory"). They were spread
  over the whole run: 62 in the first 20 minutes, then 19–37 per 20 minutes. The brief shows
  addresses only as the placeholder XXXX. See the AGENTS.md "Hex addresses" gotcha. Gemma may be
  filling the placeholder with zeros. The refusal does not say which addresses are mapped. This is
  interface documentation (owner rule 2), so telling the model the readable ranges would be
  allowed. It is not done here.
- Stuck trips: 127 in the run, never for reason `goal`. Escalations: 47, one of them for the operator
  message.
- Notebook: 10 turn problems start with "edit". ARM3 had 119 rejected edits from the #30 schema-order
  regression, which has since been fixed.

## How to rerun

```
# Read-only snapshot: copy the run off apple, then report (the watcher did this every 20 min of play)
RUN=gemma-2h-bench-20261110-102152
COPY=/tmp/$RUN   # any empty directory
rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg --exclude turn.png apple:.local/share/pimlo/runs/$RUN/ "$COPY"/
python3 docs/measurements/night_bench.py "$COPY" --label GEMMA2H --jsonl snaps.jsonl
uv run python -m pimlo.benchmark report "$COPY"

# Length cut-offs and timeouts
grep -c 'hit the 1024-token limit' "$COPY"/events.jsonl
grep -c 'timeout_s' "$COPY"/events.jsonl

# Area and milestone stamps (play seconds, turn)
python3 -c "import json,sys; p=json.load(open(sys.argv[1]+'/progress.json')); [print(a['label'], a['reached']['wall_s'], a['reached']['turns']) for a in p['areas']+p['milestones'] if isinstance(a.get('reached'), dict)]" "$COPY"

# The cut-off reply's tail, from the history archive on apple's external drive
ssh apple "gzip -dcf /Volumes/Data/pimlo/history/$RUN/turns-*.jsonl* | grep cut_off_tail"
```

Code on apple: main 08bd557. Comparison numbers for ARM3 and ARM4 come from
`docs/measurements/2026-11-night-bench.md`.

## Follow-up: reads at 0000 and cut-off latency (2026-11-10)

- Why gemma read 0000. 195 of the 199 refused reads were exactly `{"start": "0000", "length": 16}`.
  That is the brief's example `"read": [{"start": "XXXX", "length": 16}]` with XXXX filled in as
  zeros. The thoughts on those turns name no address ("I need to test if UP moves the character."),
  so gemma copied the example when it had nothing to read. The schema is not the cause: "read" was
  already optional, with no default or minimum. Before PR #33 the example address was C0F3, and the
  9B copied that too (`{"start": "C0F3", "length": 16}`, run first-run-20261109-070832). The brief
  never said which addresses exist.
- How often in other runs (read-only, apple's history archive). In the 9B bench now running
  (9b-facts-2h-bench-20261110-122605, 337 archived turns), the 9B asked for no reads in 335 turns.
  Both of gemma's 2 escalated turns there asked for 0000/16. In first-run-20261109-070832, the 9B
  sent 4 reads in 2,954 turns, and gemma sent 10 in 108 turns, 1 of them at 0000. So this is
  mostly a gemma habit. It became visible when the example address turned into XXXX.
- Fix. The brief now gives the readable ranges, generated from the emulator's memory regions (the
  `{memory}` placeholder in the player brief, `notebook.READABLE`). It also says the example is
  only an illustration and to leave "read" out when there is no particular address. The refusal
  now ends with "readable: <ranges>". Not measured yet: whether gemma stops sending 0000. Rerun a
  gemma bench and count reads with the archive's `answer.read` field.
- Cut-off latency. A reply that hits the 1024-token cap now raises `ReplyCutOff`, which carries the
  call's latency and the server's token counts. The turn and its archived record keep them,
  instead of logging 0.0 and no counts.
