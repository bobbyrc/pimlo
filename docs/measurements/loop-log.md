# Self-improvement loop log

This is the record of every comparison the self-improvement loop has run, so the loop never retries
a loser. The design is in `docs/proposals/self-improvement-loop.md`. Each comparison's `result.json`
is copied to `docs/measurements/loop/<id>.json`.

## Now

- On by default via the loop: none.
- Running: none.
- Queued: the 11 existing aids in job order (`2026-11-17-01-press-cap` to `2026-11-17-11-thinking`).

## Comparisons

| id | setting | hypothesis | verdict | new screens (variant vs baseline medians) | p | held-out | result |
|---|---|---|---|---|---|---|---|
| `2026-11-17-00-aa-baseline` | — (A/A) | defaults against defaults, to measure the bench's noise | inconclusive (expected: loss or inconclusive) | 52.5 vs 45.5 (+15%, both arms on defaults) | 0.240 | — (A/A has none) | docs/measurements/loop/2026-11-17-00-aa-baseline.json |
| `2026-11-12-screen-now` | `screen_now` | The aid was meant to move screen state out of the notebook. | loss (FAIL against its pre-registered bar; imported, run before this loop, gemma, 20-minute trials) | 35 vs 46 (-24%; the bar needed at least 56) | — | — | docs/measurements/2026-11-screen-now-bench.md |

## Bench noise (A/A, 2026-11-17)

Twelve pairs of 300-turn trials, both arms on defaults, on apple and aspen, with Ornith for both roles.
Tuning states red-start and red-town alternated, two trials ran at once, 5.7 h wall time. Every trial
finished on its first attempt and all guards were ok.

- New screens per trial: mean 49.6, SD 18.0, coefficient of variation 36% (the design assumed 22%
  from the gemma bench).
- Pair differences (variant minus baseline): -25, 60, 13, -11, 25, 3, 23, 40, 6, 28, -13, -65. Mean
  +7.0, SD 32.9, so the standard error of the mean difference over 12 pairs is 9.5 screens, 19% of
  the mean.
- Median latency per turn: 4.0-5.1 s.

What it means: the exact sign-flip test keeps false wins at 5% whatever the spread, but with this
spread 12 pairs detect only gains of about 31% at p < 0.05 (80% power near 48%). 24 pairs detect
about 22% (80% power near 34%), and 36 pairs about 18% (28%). The A/A also shows a median gain of
+15% from noise alone, above the 10% median-gain bar, so that bar filters little; the p-value carries
the decision. The design says the pair counts are raised before the loop starts when the spread is
much larger than 22%. The owner chose 24 tuning pairs (2026-11-18; `benchmark.STAGE2_PAIRS`), so
an inconclusive comparison now takes about 11.5 h and a win about 14 h at about 28 minutes per pair.

## Ideas

(each round adds ideas here; an idea already in the table is not retried)

## Daily

(one line per New York day with a loop PR: `YYYY-MM-DD: tried N, won W, lost L, inconclusive I, refused R; running …; now on by default: …`)
