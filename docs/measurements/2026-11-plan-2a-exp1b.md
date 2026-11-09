# Plan 2a Experiment 1b: guess-test discovery loop

Thinking off, up to 12 rounds, stop early when both x (0xD362) and y (0xD361) are confirmed.
Press = hold 16 / wait 16. Per-call timeout 300 s. Transcripts: `~/.local/share/pimlo/experiments/guess_test-<model>-<variant>-<n>.json`.

| Model / variant | x hits | y hits | rounds used (median) | median s/round | wasted rounds | false confirmations |
|---|---|---|---|---|---|---|
| 9B raw | 0/3 | 0/3 | 12 | 2.4 | 0 | 0 |
| 9B masked | 0/3 | 0/3 | 12 | 2.2 | 0 | 3 (0xD13B x3) |
| 27B masked | 0/3 | 0/3 | 12 | 8.0 | 0 | 0 |

"False confirmation" = a byte confirmed (two held non-zero predictions, two buttons) that is not x or y.
No trial confirmed x or y. Held predictions per trial: 9B raw 0/0/1, 9B masked 3/4/3, 27B masked 5/2/6.

## Observations
- 9B masked always confirmed the same non-position byte 0xD13B (belief: "RIGHT decreases by 1, LEFT increases by 1"), then never tested x/y (0 tests on them in all 3 trials).
- 9B raw tested x/y 3-5 times per trial but predicted wrong signs/magnitudes; after the first RIGHT the byte often did not move again (screen changed but 0xD362 delta 0), so repeated predictions of -1 missed and the model did not recover.
- 27B masked tested x/y 1-3 times per trial, mostly with 0 predictions (which cannot confirm), no confirmation.
- Latency: 27B is ~4x slower per round than 9B.

## Verdict
No-go for 9B masked (0/3 on both x and y, needs >= 2/3). 27B masked also 0/3, so it does not rescue the approach as configured.
