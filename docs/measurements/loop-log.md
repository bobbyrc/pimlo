# Self-improvement loop log

This is the record of every comparison the self-improvement loop has run, so the loop never retries
a loser. The design is in `docs/proposals/self-improvement-loop.md`. Each comparison's `result.json`
is copied to `docs/measurements/loop/<id>.json`.

## Now

- On by default via the loop: none.
- Running: none.
- Queued: the A/A baseline (`2026-11-17-00-aa-baseline`), then the 11 existing aids in job order
  (`2026-11-17-01-press-cap` to `2026-11-17-11-thinking`).

## Comparisons

| id | setting | hypothesis | verdict | new screens (variant vs baseline medians) | p | held-out | result |
|---|---|---|---|---|---|---|---|
| `2026-11-12-screen-now` | `screen_now` | The aid was meant to move screen state out of the notebook. | loss (FAIL against its pre-registered bar; imported, run before this loop, gemma, 20-minute trials) | 35 vs 46 (-24%; the bar needed at least 56) | — | — | docs/measurements/2026-11-screen-now-bench.md |

## Ideas

(each round adds ideas here; an idea already in the table is not retried)

## Daily

(one line per New York day with a loop PR: `YYYY-MM-DD: tried N, won W, lost L, inconclusive I, refused R; running …; now on by default: …`)
