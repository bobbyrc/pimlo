# Experiment 4: fast vision decisions (prompt v1)

Prompt v1 is deliberately thin: system `You play an unknown video game. Reply with the single next button in JSON.`,
user `Last button: <B|none>. Screen changed after it: <yes|no|unknown>. Which button now?` plus a plain screenshot
(nearest-neighbour scale 1 or 2). Schema: one `button` enum (8 buttons + NONE), `max_tokens=16`, reasoning off
(`reasoning_effort: "none"`). The prompt never says the goal or what the buttons do, so these results may reflect the
prompt rather than the models. A follow-up run will use a richer prompt.

Harness: `uv run python -m pimlo.experiments.fast_vision --model <key> --scale <1|2> [--gate]`. Latency: 60 calls on
frames from a seeded random walk from the integration start state (not the recording, which holds only 10 screenshots),
sequential. Navigation: 300 decisions from the start state, one press each (hold 16, wait 0), scored by distinct
(map, x, y) tiles read from RAM for scoring only. All runs on aspen, one at a time, context 8192 (9B at 32768).

## Random baseline (same `run_trial`, 300 single presses, seeds 0-2)

| seed | tiles | maps |
|---|---|---|
| 0 | 32 | 2 |
| 1 | 37 | 1 |
| 2 | 36 | 1 |

Consistent with Experiment 3 (43-51 tiles over 400 presses).

## Results

| model | scale | p50 s | p95 s | JSON ok | prompt tok | image B | tiles (random 32-37) | buttons chosen (300) |
|---|---|---|---|---|---|---|---|---|
| ternary-bonsai-2-2b | 1 | 0.213 | 0.287 | 60/60 | 71 | 1642 | 1 | LEFT 138, RIGHT 115, UP 18, DOWN 16, A 8, B 5 |
| ternary-bonsai-2-2b | 2 | 0.211 | 0.245 | 60/60 | 141 | 2388 | 1 | LEFT 137, RIGHT 126, A 21, B 15, DOWN 1 |
| ternary-bonsai-2-4b | 1 | 0.272 | 0.326 | 60/60 | 71 | 1642 | 1 | A 177, B 123 |
| ternary-bonsai-2-4b | 2 | 0.282 | 0.359 | 60/60 | 141 | 2388 | 1 | A 173, B 127 |
| ternary-bonsai-2-9b | 1 | 0.422 | 0.455 | 60/60 | 71 | 1642 | 1 | B 153, A 147 |
| ternary-bonsai-2-9b | 2 | 0.447 | 0.488 | 60/60 | 141 | 2388 | 1 | DOWN 125, RIGHT 90, B 34, A 30, UP 21 |
| qwen/qwen3.6-35b-a3b | 1 | 0.331 | 0.341 | 60/60 | 52 | 1642 | 1 | A 155, B 145 |
| qwen/qwen3.6-35b-a3b | 2 | 0.277 | 0.284 | 60/60 | 52 | 2388 | 1 | B 152, A 148 |

No model sent a NONE or produced invalid JSON. Not run (owner stopped the extra models after the current one):
google/gemma-4-26b-a4b-qat (loaded then unloaded unmeasured), qwen3.8-27b, ternary-bonsai-2-9b-mlx, ternary-bonsai-2-4b-mlx.
qwen3.6-35b accepted `reasoning_effort: "none"` and emitted no thinking tokens (52 prompt tokens, JSON only).

## Why every model scored 1 tile (not a harness bug)

- The start state's first frame is blank white. Every model answered A (or B) first.
- Pressing A at the start opens the TV dialogue ("...Okay! It's"), which locks movement. Replaying the 2B's recorded
  presses from the start state reproduces exactly 1 tile; scripted presses (LEFT, DOWN, ...) move the player normally,
  so presses and hold/wait frames reach the emulator.
- Most models then keep alternating A/B, so the dialogue never lets them walk. Random presses escape it by chance.

## Verdict (rule unchanged: p50 <= 0.5 s, p95 <= 0.8 s, more distinct tiles than random)

Latency passes for every measured model and scale (best: 2B scale 2, p50 0.211 s). Tiles fail for every one (1 vs 32-37).
So **no-go under prompt v1**; there is no go candidate. Latency is not the obstacle: even the 9B is under 0.5 s at both
scales. Whether a richer prompt makes screen-based control useful is open and goes to the follow-up run.
