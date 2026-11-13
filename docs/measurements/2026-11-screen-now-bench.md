# `screen_now` in play: short-bench A/B (2026-11-12)

## Result

Not run yet. This section is filled in after the last trial; the pass bar below was committed before
the first trial and is not changed after seeing results.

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

## Commands

Not run yet.
