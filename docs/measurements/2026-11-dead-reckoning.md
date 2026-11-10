# Dead reckoning: how far the view moved (2026-11-10)

Status: built, measured offline, default off (`movement_summary`). The movement line is accurate
when the view scrolls, but its "the screen changed completely" check fires on about 1 in 10 still
dialogue or menu turns. It has not been tested on play. A benchmark is needed before it is on.

## 1. What it is

A line in the turn prompt, shown only when the per-run switch `movement_summary` is on (default
off). It says how far the view scrolled over the last 10 turns, and since the goal was set, in the
16 px grid cells of the screenshot overlay. It is measured from the pixels only. No game data.

Why: in the night bench, TREATMENT walked 2.9 times as many steps as CONTROL but covered fewer
distinct tiles (21 against 28). It re-planned each turn with no sense of where it had been.

Two real lines from the logs. The emulator run has no goal, so the "since the goal" sentence is
missing. In the live prompt it is added after the first sentence.

Plain (emulator run, seed 0, turn 21):

> Your view moved over your last 10 turns: 3 right, 2 down net, 5 cells walked.

Screen changed completely (archived frames, pair 3; the cut restarts the counts):

> The screen changed completely 1 turn ago. Since then your view moved: no net movement, 0 cells walked.

Both come from the product formatter, `motion.prompt_line`, with the default prompt texts.

## 2. How it measures

1. Every game frame that is not flat (blank or fading) is kept. Frames identical to the previous
   frame are skipped.
2. Every 4th kept frame is compared with the previously compared one, using phase correlation:
   both frames go through a 2D FFT, the cross-power spectrum is taken, and the position of its peak
   is the shift in pixels. The peak height (0 to 1) says how sure it is.
3. Shifts are summed per turn. "Net" is the signed sum; "walked" is the sum of absolute shifts.
4. A flat frame between two compared frames means the screen changed completely (a fade to blank
   between scenes, even when the scenes look alike). A correlation peak below 0.1 also means
   a complete change. Either one restarts the counts.
5. Pixels are turned into cells by rounding to the 16 px grid.

Two dead ends on the way:

- (a) Comparing consecutive frames. The game scrolls 1 px per frame, and 1 px shifts read as
  zero. Fix: compare every 4th frame. (The saved logs do not keep a number for this step.)
- (b) A Hann window (a weight that fades toward the edges of the picture) was applied to the
  frames. It weighted the screen centre, where the still player sprite sits, so small scroll shifts
  read as zero. The first run walked 124 cells against 542 true, and 10.7% of moving turns were
  exact (35 of 326; `emulate.log`). With the window removed and every 4th frame compared: 99.3% of
  moving turns exact (403 of 406; `emulate2.log`).

## 3. Accuracy

Ground truth is the player's map, x and y, read from emulator RAM with the game reader in
`src/pimlo/games/`. This is for analysis only. The model never sees it.

Sample: three save states (an Oak's-lab-like interior, a bedroom, and an outdoor area), about 1,200
turns per run, 400 turns from each state. Half of the turns replay a real night-bench bot answer
(3,889 plans from six history files: TREATMENT and CONTROL). The other half are random plans of 1
to 3 presses.

Runs: seed 0 is `emulate4` (after the blank-frame fix); seed 1 is `emulate5`.

### Per-frame method (B), the one the product uses

| Measure | Seed 0 | Seed 1 |
|---|---|---|
| Moved turns (same map, position changed) | 406 | 344 |
| Moved turns exact | 98.8% (401/406) | 100.0% (344/344) |
| Moved turns direction-correct | 98.8% (401/406) | 100.0% (344/344) |
| Mean absolute error, cells | 0.02 | 0.00 |
| Steps: true vs walked, cells | 685 vs 732.6 | 603 vs 629.8 |
| Moved turns, false cut | 2.2% (9/406) | 0.9% (3/344) |
| Still, direction presses: false move | 0.8% (4/514) | 0.0% (0/616) |
| Still, direction presses: flagged as complete change | 2.9% (15/514) | 3.1% (19/616) |
| Still, A/B/START (dialogue, menus): false move | 0.4% (1/265) | 0.0% (0/234) |
| Still, A/B/START: flagged as complete change | 11.3% (30/265) | 7.3% (17/234) |
| Map changes: cut detected | 86.7% (13/15) | 100.0% (6/6) |
| Map changes: read as movement with no cut | 13.3% (2/15) | 0.0% (0/6) |

Per map, seed 0 (moved turns, B exact / A exact): map 0, 52 turns, 94.2% / 88.5%; map 12, 10 turns,
80.0% / 60.0%; map 37, 97 turns, 100% / 93.8%; map 38, 62 turns, 100% / 96.8%; map 40, 185 turns,
100% / 97.3%.

The two seed-0 map changes read as movement: a map 0 to 12 change with a 144 px vertical shift
(9 cells), and a map 0 to 37 change with a 16 px shift. Neither had a blank frame.

### Before and after the blank-frame fix (seed 0)

Before: `emulate2.log`. After: `emulate4.log`. Same states and answers, same seed.

| Measure | Before | After |
|---|---|---|
| Moved turns exact | 99.3% (403/406) | 98.8% (401/406) |
| Moved turns, false cut | 1.5% (6/406) | 2.2% (9/406) |
| Still, direction presses, flagged as complete change | 1.4% (7/514) | 2.9% (15/514) |
| Still, A/B/START, flagged as complete change | 5.7% (15/265) | 11.3% (30/265) |
| Map changes: cut detected | 40.0% (6/15) | 86.7% (13/15) |
| Map changes: read as movement with no cut | 60.0% (9/15) | 13.3% (2/15) |

The fix is a trade. On seed 0 the blank-frame rule raised map changes flagged as a complete
change from 40% to 87% (6 of 15 to 13 of 15), and map changes read as movement fell to 2 of 15
(from 9 of 15). The cost: the share of still A/B/START turns flagged as a complete change rose from
5.7% to 11.3% (15 to 30 of 265). Those 30 turns come in two kinds:

- (a) The correlation peak is at or below about 0.06, so the whole picture was replaced.
- (b) There is a blank frame between two compared frames, with a high peak (0.8 to 1.0). The game
  blanked the screen and came back on the same map.

Battle screens and full-screen menus keep the same map and the same player position, so they most
likely fall into (b). The turns were not labelled one by one, so this attribution is unconfirmed.
By the feature's own definition, menus, fades and scene changes count as "the screen
changed completely", so these flags are mostly intended, not errors. The cost is real though: every
time the bot opens and closes such a screen, its movement counts restart.

### Turn-screen method (A), for comparison

A compares only the screen at the start of each turn with the screen at the end. Same runs:

| Measure | Seed 0 | Seed 1 |
|---|---|---|
| Moved turns exact | 94.3% (383/406) | 94.5% (325/344) |
| Moved turns direction-correct | 95.1% (386/406) | 94.8% (326/344) |
| Mean absolute error, cells | 0.30 | 0.40 |
| Still, direction presses: false move | 1.4% (7/514) | 1.9% (12/616) |
| Still, A/B/START: false move | 8.7% (23/265) | 5.1% (12/234) |

Per-frame wins because it measures the scroll as it happens. A turn-screen pair records only the
two ends, so anything that appears and disappears within a turn can count as movement, and a
scroll that ends mid-tile is hard to read from two far-apart screens. (The cause is inferred, not
separately measured.)

### What the sample covers and does not

- Covered: walking and scrolling in three areas, with real and random presses, 2,400 turns across
  two seeds.
- Not covered: battles (none measured), a few dozen outdoor turns, and one game.

## 4. Cost

- Feed cost, measured per fed frame (the tracker call only, not the emulator): mean 0.069 ms
  (seed 0) and 0.055 ms (seed 1). The per-turn 99th percentile is 0.26 ms per frame.
- At 60 frames per second, that is about 4 ms of work per second (under 0.5% of one core), on the
  machine that ran the script.
- Prompt: about 20 to 40 tokens per turn when on. This is an estimate from character counts (the
  lines are 77 to 151 characters; about 4 characters per token). It is not counted with the
  model's tokenizer.
- No model calls.

## 5. On real turns (archive)

Run on the TREATMENT history archive (`archive4.log`). Only 319 of 2,086 records carry a frame.

| Measure | Share of pairs |
|---|---|
| Pairs with nonzero cells of movement | 40.6% (129/318) |
| Cut (correlation peak below 0.1) | 5.3% (17/318) |
| Flat frame (no position) | 2.2% (7/318) |

Caveats, which make these numbers not comparable to the emulator's:

- The pairs are consecutive frame records, not consecutive turns. Each file has 39 to 74 gaps. A
  pair can span several turns, and a longer gap is more likely to contain a complete change.
- The archive path calls `frame_shift` directly. It does not run the blank-frame rule, so its
  "cut" is correlation-peak only.

The first ten lines of `archive4.log` (pair numbers, not turns):

```
t=1 presses=UP, DOWN | Your view moved over your last turn: no net movement, 0 cells walked.
t=2 presses=RIGHT | The screen changed completely 1 turn ago. Since then your view moved: no net movement, 0 cells walked.
t=3 presses=A | The screen changed completely 1 turn ago. Since then your view moved: no net movement, 0 cells walked.
t=4 presses=B, SELECT | The screen changed completely 2 turns ago. Since then your view moved: 3 left net, 3 cells walked.
t=5 presses=A | The screen changed completely 1 turn ago. Since then your view moved: no net movement, 0 cells walked.
t=6 presses=START | The screen changed completely 2 turns ago. Since then your view moved: no net movement, 0 cells walked.
t=7 presses=A | The screen changed completely 1 turn ago. Since then your view moved: no net movement, 0 cells walked.
t=8 presses=DOWN, RIGHT | The screen changed completely 2 turns ago. Since then your view moved: no net movement, 0 cells walked.
t=9 presses=DOWN | The screen changed completely 3 turns ago. Since then your view moved: no net movement, 0 cells walked.
t=10 presses=DOWN | The screen changed completely 4 turns ago. Since then your view moved: no net movement, 0 cells walked.
```

Four of these ten pairs contain a cut (t=2, 3, 5 and 7), and three of the four followed an A
press. That fits the false-cut pattern in section 3, but the screens were not looked at to confirm
it.

## 6. Limits

- Fixed-screen games (a figure moves on a still picture) get "no net movement". Version 1 sees
  scrolling only.
- Parallax and multi-layer scrolling are untested.
- The counts start empty after a restart. The goal's start time is then unknown, so there is no
  "since the goal" sentence until the goal changes.
- A door between two similar rooms with no fade would read as a short move.
- Full-screen menus, battles and fades restart the counts (7–11% of still A/B/START turns), even
  when the bot returns to the same spot afterwards. A later version could resume the counts when the
  picture after the change matches the one before it.
- The effect on play is unmeasured. It stays off by default until a benchmark compares CONTROL
  against `movement_summary` on, using distinct tiles and milestones.
- A picture that is one repeating pattern across the whole screen (for example a uniform tiled
  floor with no other detail) has no single best match: a synthetic fully periodic texture shifted
  by 1 px gave correlation peaks of 0.003–0.011, below the 0.1 threshold, so it would be read as a
  complete change. Real screens in the sample always had enough non-repeating detail (walls,
  furniture, the player), but a game with large plain tiled areas may see more false complete
  changes.

## 7. Rerun

Placeholders: `<states>` is the three save states, `<answers>` the answer files, `<out>` an output
file, and `<turns files>` the TREATMENT history files sorted by name.

- `snapshot-1794303755.state` and `snapshot-1794303155.state` were copied from apple's live run
  `first-run-20261109-070832`.
- `bench-treatment.state` came from the night-bench TREATMENT run.
- The answers are every `turns-*.jsonl*` under the night-bench TREATMENT run
  `first-run-20261110-024112/history/` and the CONTROL run `first-run-20261110-003012/history/`.

```
uv run python docs/measurements/dead_reckoning.py emulate --states <states> --answers <answers> --turns 400 --seed 0 --out <out>.jsonl > <out>.log 2>&1
uv run python docs/measurements/dead_reckoning.py emulate --states <states> --answers <answers> --turns 400 --seed 1 --out <out>.jsonl > <out>.log 2>&1
uv run python docs/measurements/dead_reckoning.py report <out>.jsonl
uv run python docs/measurements/dead_reckoning.py archive <turns files> --show 40
```

The emulate command needs the ROM and the local settings. Each run took about 1 to 2 minutes.
