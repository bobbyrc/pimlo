# Laya question styles (2026-11-08, hyperion)

`uv run python docs/measurements/laya_styles.py`. 20 grid cases: 10 single-axis (one correct move), 6 diagonal
ties (stated rule "Tie: prefer horizontal."), 4 diagonal cases with the preferred move "Blocked last time".
Ground truth = distance-reducing, non-blocked move, ties to horizontal. Chance is 25% for the choice styles.
"valid" counts any non-blocked distance-reducing move (ignores the tie rule). Budget errors count as wrong and
are excluded from the probability columns. Latency is p50 per decision (C: four answers).

| style | acc | valid | single-axis | mean top p | min top p | low-conf @0.6 | budget errs | p50 ms |
|---|---|---|---|---|---|---|---|---|
| A live-slot, ANE | 4/20 | 4 | 2/10 | 0.59 | 0.51 | 9/20 | 5 | 7.8 |
| B single cue, ANE | 6/20 | 6 | 3/10 | 0.49 | 0.38 | 17/20 | 0 | 7.8 |
| C yes/no, 4 sequential `predict`, ANE | 9/20 | 11 | 5/10 | 0.95 | 0.90 | 0/20 | 0 | 30.8 |
| C yes/no, 1 `predict` with 4 noul questions, ANE | 9/20 | 11 | 5/10 | 0.95 | 0.90 | 0/20 | 0 | 30.6 |
| C yes/no, `predict_batch` of 4 states ("Move considered: X"), ANE | 13/20 | 18 | 9/10 | 0.96 | 0.93 | 0/20 | 0 | 30.9 |
| D live-slot, GPU | 5/20 | 5 | 3/10 | 0.62 | 0.50 | 11/20 | 0 | 97.2 |
| E single cue, GPU | 6/20 | 6 | 3/10 | 0.49 | 0.38 | 17/20 | 0 | 78.6 |

Budget errors (A only): 5 of 20 cases lost 1-2 state tokens and truncated the question (blocked and tie cases,
whose state/options are longer). The GPU bundle's 1,024 tokens removes this (D: 0 errors).

- Choice styles (A, B, D, E) are near chance (4-6/20) even when B hands the model the answer as text ("Moves
  toward the target." on exactly the right options). The model does not use the cue; the 0.6 threshold flags
  most of them (B/E 17/20 low-confidence), so they would mostly hand control back to the slow brain.
- Yes/no (C) is the only style that is confident (top p 0.90-0.99, zero low-confidence), but the multi-question
  forms are confidently wrong: the four questions name the direction only in the question text, and 9/20 is
  barely better than chance among "valid" picks. Caution: high confidence did not mean correct.
- Putting the direction in the state and asking one fixed yes/no question (`predict_batch`, 4 states) is far
  better: 18/20 valid, 9/10 single-axis, p 0.93+. The 7 misses on exact accuracy are mostly ties/blocked
  cases where several moves legitimately say "yes"; the tie rule must be applied by plain code, not by Laya.
- ANE vs GPU: same accuracy within noise; GPU is 10-12x slower (78-97 ms vs 8 ms) and spams an E5RT stderr
  warning. The GPU bundle is only worth it for its 1,024-token budget.
- `predict_batch` gave no speed-up on ANE (30.9 ms for four states vs 30.8 sequential), so a 4-way yes/no
  decision costs ~31 ms, which is fine for a slow-brain-paced loop.

**Recommendation:** use per-option yes/no (`noul`) with the option named in the state and one fixed question
(`predict_batch` over the options), take the options that answer yes with high confidence, and break ties and
blocked cases in plain code; do not use multiple-choice with live slots or cues.
