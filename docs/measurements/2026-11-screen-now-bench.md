# `screen_now` in play: short-bench A/B (2026-11-12)

## Result

**FAIL against the pre-registered bar.** With `screen_now` on, the median trial found fewer new screens,
played fewer turns and walked fewer steps, and the notebook's repeat edits (the snapshot proxy below) rose
rather than fell. Keep the setting off.

| Arm (5 trials each) | new screens | turns | steps | stuck | areas | milestones |
|---|---|---|---|---|---|---|
| `now-off` median (range) | **46** (37-65) | **412** (388-413) | **198** (183-270) | 18 (18-29) | 2 (2-2) | 0 (0-0) |
| `now-on` median (range) | **35** (17-57) | **325** (317-379) | **120** (26-267) | 19 (14-22) | 2 (1-2) | 0 (0-0) |
| change | -24% | -21% | -39% | +6% | 0 | 0 |

- **Primary not met:** median new screens fell 46 -> 35 (the bar needed at least 56).
- **Two regressions beyond 20%:** turns -21% and steps -39%. Stuck, areas and milestones are within the bar.
- **Spread:** the ranges overlap (off 37-65, on 17-57 new screens), so 5 trials cannot show the drop is
  real, and they cannot rule out a true +20% gain either. Nothing in them points to a gain: `now-on`'s
  median (35) is below `now-off`'s worst trial (37), and its best trial (57) is below `now-off`'s best (65).
- **Fewer turns is consistent with longer replies:** the median of the trials' median completion is 131
  tokens vs 82 (the `now` line adds about 49), and median turn latency 2.9 s vs 2.2 s. In 20 fixed game
  minutes the median trial played 87 fewer turns. No run isolated the cause, and prompt length was not
  compared.
- **Two `now-on` trials never left the first area** (on-2, on-3; short_bench's "left first area" is 3 of 5
  vs 5 of 5). Single-trial observations (`2026-11-screen-now-bench/observations.md`): on-2 walked 26 steps
  in 20 minutes and its most-edited entry was about a text box; on-3 ended in a settings menu ("I need to
  figure out how to change the highlighted BATTLE STYLE setting or exit the menu"). Every `now-off` trial
  ended walking in a room.

### Snapshot rewrites (outside the bar)

The aid was meant to move screen state out of the notebook. The proxy counts repeat edits (an entry edited
again within 3 turns); it does not read what the edit says. It rose on this model:

| Arm | edits | snapshot rewrites (share of edits) | most edits on one entry |
|---|---|---|---|
| `now-off` | 238 | 51 (21.4%) | 14 |
| `now-on` | 383 | 101 (26.4%) | 32 |

In `now-on-4` belief b7 was edited 32 times as a cursor read ("The cursor is currently on SAVE", "... on
CANCEL", "... on EXIT", "... on ASH") and l7 11 times ("The cursor is at YES"); in `now-on-3` p3 was
edited 15 times as a description of the dialogue box. That is the learning-loop doc's pattern (one entry
rewritten as a snapshot of the screen), and in these trials it happened while the `now` line carried the
same kind of read. In `now-off-1` the most-edited entry was a rule about presses ("Pressing UP moves the
character UP unless at the top edge ...", 14 edits). Texts per trial: `2026-11-screen-now-bench/observations.md`.

### Filled `now` lines (outside the bar)

1,687 of 1,687 archived `now-on` answers (100%) had a non-empty `now`, and the next prompt showed it ("Your
read of the previous screen, before your last presses: A menu is displayed on the screen with 'CANCEL'
highlighted by a triangle marker."). The field was filled and delivered; in the trials above the model still wrote screen reads
into the notebook too. Failed turns: 0 in both arms.

## Question

PR #90 added the run setting `screen_now` (off by default): each reply carries a one-line `now` (what the
model reads on the screen this turn), shown once on the next turn as "Your read of the previous screen,
before your last presses: ..." and then dropped, so screen state stops being written into the notebook.
Its offline test (`2026-11-learning-aids.md`) was 8 prompts x 1 sample. Does it help in real play?

## Design (pre-registered)

- **Arms:** `now-off` (all run settings at their defaults) and `now-on` (`--set screen_now=true`, all else
  default). Thinking off (the default).
- **Model:** `google/gemma-4-26b-a4b-qat` on aspen's LM Studio for both roles (slow and escalation).
- **Game and start:** Pokémon Red from the integration's in-game start state (what `short_bench.py`
  restores), no fast loop (`--no-laya`), no operator messages.
- **Size:** 5 trials per arm, 20 game minutes each, run interleaved (off-0, on-0, off-1, on-1, ...) so any
  drift in the model server hits both arms.
- **Metrics:** `short_bench.py`'s per-trial `turns, new_screens, stuck, steps, areas, milestones`, compared
  by the **median** over the 5 trials of each arm.

### Pass bar

`now-on` **passes** only if both hold:

1. **Primary:** median `new_screens` of `now-on` >= 1.2 x median `new_screens` of `now-off`, and strictly
   greater (if `now-off`'s median is 0, `now-on` needs a median of at least 1).
2. **No regression:** no other metric's median is worse by more than 20%. "Worse" is lower for `turns`,
   `steps`, `areas` and `milestones`, and higher for `stuck`. Because these are integer counts, a metric
   counts as worse only when the relative difference exceeds 20% **and** the absolute difference of the
   medians is at least 1. A metric whose `now-off` median is 0 can only be worse for `stuck` (any median
   of 1 or more).

Otherwise it **fails**. A trial that does not finish (no `done` file) is rerun once; the bar uses the 5
finished trials per arm. If an arm ends with fewer than 5 finished trials, the verdict is reported as
"incomplete" with the numbers, not as pass or fail.

**Why 20%:** no earlier short-bench arm exists to take a spread from (`2026-11-sight-first.md` built the
script and ran only a stub). The nearest evidence is single 2-hour runs per arm, where two runs differing
only in one aid ended 151 vs 143 first-seen screens and were judged no visible effect
(`2026-11-press-outcomes-bench.md`). With 5 trials a 20% gap in medians is the smallest effect worth
reporting; the per-trial ranges are reported next to the verdict so a reader can see whether the gap is
larger than the spread.

### Reported outside the bar

- **Snapshot rewrites** (the learning-loop doc's measure, made generic): from each turn's `notebook_ops` in
  `events.jsonl`, an `edit` of an entry id that was edited in one of the 3 previous turns counts as a
  snapshot rewrite. Reported per arm as count, share of all edits, and the most edits on one entry.
  (Amended while trial `now-off-0` was running, before any result was read: the first version also counted
  edits after an add, but the event log's add lines carry no entry id.)
  (`2026-11-learning-loop.md` found one entry rewritten 123 times, nearly every turn, as a screen
  snapshot.)
- **Filled `now` lines** (`now-on` only): share of archived turn answers whose `now` is a non-empty string
  after stripping whitespace.
- Median turn latency and completion tokens per arm, failed turns.

## Per trial

| trial | turns | new screens | stuck | steps | areas | edits | rewrites | most edits on one entry | `now` filled | latency median s | completion median |
|---|---|---|---|---|---|---|---|---|---|---|---|
| now-off-0 | 388 | 65 | 18 | 270 | 2 | 43 | 7 | 10 | - | 2.3 | 85.5 |
| now-on-0 | 321 | 57 | 14 | 267 | 2 | 56 | 11 | 7 | 321/321 | 3.1 | 130 |
| now-off-1 | 413 | 46 | 18 | 188 | 2 | 45 | 10 | 14 | - | 2.2 | 80 |
| now-on-1 | 325 | 35 | 19 | 195 | 2 | 54 | 0 | 8 | 325/325 | 2.9 | 133 |
| now-off-2 | 412 | 48 | 18 | 198 | 2 | 73 | 20 | 13 | - | 2.2 | 91 |
| now-on-2 | 317 | 17 | 22 | 26 | 1 | 70 | 14 | 9 | 317/317 | 3.1 | 139 |
| now-off-3 | 412 | 37 | 29 | 227 | 2 | 42 | 10 | 14 | - | 2.1 | 82 |
| now-on-3 | 345 | 23 | 20 | 59 | 1 | 95 | 34 | 25 | 345/345 | 2.8 | 131 |
| now-off-4 | 400 | 42 | 19 | 183 | 2 | 35 | 4 | 4 | - | 2.3 | 82 |
| now-on-4 | 379 | 36 | 17 | 120 | 2 | 108 | 42 | 32 | 379/379 | 2.6 | 126 |

Milestones were 0 in every trial. The full report output is in
`2026-11-screen-now-bench/report.md`; the raw trial folders were not kept in the repo.

## Setup and timing

- **Code:** main at 41b7d70 (PR #90 merged), plus this doc and the analysis script.
- **Model:** `google/gemma-4-26b-a4b-qat` for both roles, the instance already loaded on aspen's LM Studio
  (context 16384). The bench loaded and unloaded nothing (`pimlo.bot` does not manage models). The live run
  was on a different model the whole time (the coordinator checked apple's `/status`: `bt0/qwen3.8-flash-next`
  for both roles), so the bench did not share the live model's context. `ternary-bonsai-2-9b` was also
  loaded on aspen and was not touched.
- **When:** 2026-11-12 23:23 to 2026-11-13 02:43 local on hyperion, interleaved off-0, on-0, off-1, ... ;
  about 20 minutes of wall time per trial (game time runs in real time). No trial failed. One start was restarted:
  the first start of `now-off-0` was stopped by hand after about 30 s (the tool running it had a 2-hour
  limit, shorter than the bench), and its folder was deleted before relaunching. No result had been read at
  that point.
- **Limits:** one model, one game, one start state, 20 minutes per trial. Milestones were 0 everywhere, so
  this measures the opening only. Perception accuracy of the `now` lines (the offline test's measure) was
  not scored.

## Commands

```
# OUT_DIR is any empty folder; short_bench writes nothing outside it.
# Interleaved: run each label with --trials n for n = 1..5 (done trials are skipped).
M=google/gemma-4-26b-a4b-qat
for n in 1 2 3 4 5; do
  PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/short_bench.py run OUT_DIR \
    --label now-off --trials $n --slow $M --escalation $M
  PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/short_bench.py run OUT_DIR \
    --label now-on --trials $n --slow $M --escalation $M --set screen_now=true
done
uv run python docs/measurements/short_bench.py report OUT_DIR
uv run python docs/measurements/2026-11-screen-now-bench/analyse.py report OUT_DIR   # per-trial table, extras, verdict
uv run python docs/measurements/2026-11-screen-now-bench/analyse.py self-check
```
