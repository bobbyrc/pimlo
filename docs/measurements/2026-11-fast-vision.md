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

# Prompt v2

System prompt `fast_brief(BUTTONS)` and user text `fast_user(history)` from `pimlo/brief.py` (game-agnostic: goal and
button meanings stated, last 5 presses with screen-changed flags). Everything else as v1: scale 2 only, 60-call latency,
300-decision navigation, `max_tokens=16`, `reasoning_effort: "none"`, context 8192 (9B at 32768), one extra model loaded at
a time. New: 120 idle frames before each trial's first decision (also for the random baseline), so the first screenshot is
not the blank start frame. Latency calls carry a 2-press dummy history so the prompt length is realistic.
Run: `uv run python -m pimlo.experiments.fast_vision --model <key> --scale 2` (`--prompt v1` reproduces v1).

Random baseline with settle (seeds 0-2, 300 presses): 32, 37, 36 tiles (maps 2, 1, 1), uniform over the six buttons.
Identical to v1: the settle does not change the baseline.

| model | p50 s | p95 s | tiles | maps | buttons chosen (300 decisions) |
|---|---|---|---|---|---|
| ternary-bonsai-2-2b | 0.163 | 0.177 | 22 | 1 | UP 191, DOWN 80, LEFT 19, RIGHT 10 |
| ternary-bonsai-2-4b | 0.306 | 0.323 | 23 | 2 | A 143, RIGHT 57, LEFT 22, UP 21, START 18, NONE 17, B 15, DOWN 7 |
| ternary-bonsai-2-9b | 0.444 | 0.468 | 8 | 1 | RIGHT 121, A 57, LEFT 49, DOWN 44, UP 27, B 2 |
| qwen/qwen3.6-35b-a3b | 0.327 | 0.336 | 24 | 2 | UP 98, RIGHT 72, DOWN 51, A 39, B 13, LEFT 10, NONE/invalid 17 (9 calls failed) |
| google/gemma-4-26b-a4b-qat | 0.588 | 0.602 | 2 | 1 | DOWN 297, UP 3 |
| qwen3.8-27b | 1.343 | 1.385 | 26 | 2 | RIGHT 131, A 80, DOWN 56, UP 29, LEFT 4 |
| ternary-bonsai-2-9b-mlx | n/a | n/a | 1 | 1 | all 360 calls failed: "planner returned empty content" |
| ternary-bonsai-2-4b-mlx | n/a | n/a | 1 | 1 | all 360 calls failed: "planner returned empty content" |

JSON ok 60/60 in the latency phase for every working model; the nav phase had 9 failed calls for qwen3.6-35b only.
Latency misses the gate (p50 <= 0.5 s, p95 <= 0.8 s) for gemma (p50 0.588) and qwen3.8-27b (1.34 s); nav was run for
everyone for the quality picture.

## Verdict (rule unchanged)

Go needs p50 <= 0.5 s, p95 <= 0.8 s and more distinct tiles than random (32-37). **No-go again: no model beats random.**
The richer prompt helps a lot (v1: 1 tile everywhere; v2: 22-26 tiles for 2B, 4B, qwen3.6-35b and qwen3.8-27b) but the
best, qwen3.8-27b at 26 tiles, still trails the weakest random seed (32) and is 1.3 s per decision. Among models inside the
latency gate the best are qwen3.6-35b (24 tiles, p50 0.33 s), 4B (23) and 2B (22, p50 0.16 s). The 9B scores worst of the
Bonsai set (8) despite fitting latency. **Best go candidate: none.** Closest: 2B (fastest, 22 tiles) or qwen3.6-35b
(24 tiles). Caveat: one 300-decision trial per model, so differences of a few tiles are noise; the models are
direction-biased (2B mostly UP, gemma almost only DOWN), which wall-bumps without exploring.

# Experiment 5: steered

Question: does a fast screenshot model beat random when the slow brain gives it a goal? `--steer K` (here K=10): before
decision 0 and every 10 decisions the real `SlowBrain` (ternary-bonsai-2-9b, system = `player_brief` + a sentence telling it
a fast helper follows its goal op) looks at the screen with one `Notebook` per trial; its notebook ops are applied and
its presses are discarded, so tiles are attributable to the fast model. The fast model gets `fast_brief` + " Follow your
planner's goal when one is given." and `fast_user(history)` + " Your planner's goal: <goal>". Scale 2, 120 settle frames,
300 fast decisions, two trials per cell (no seed control on the model; two plain runs). Command:
`uv run python -m pimlo.experiments.fast_vision --model <key> --scale 2 --steer <0|10> --trials 2`.
Random baseline: 32 / 37 / 36 tiles (mean 35).

| fast model | steer | tiles (t0, t1) | mean tiles | maps | fast p50 s | looks / goal set (t0, t1) | look p50 s | fast buttons (trial 0) |
|---|---|---|---|---|---|---|---|---|
| qwen3.6-35b-a3b | 0 | 26, 27 | 26.5 | 2, 2 | 0.330 | - | - | UP 113, RIGHT 93, DOWN 53, A 15, LEFT 11, NONE/err 15 |
| qwen3.6-35b-a3b | 10 | 34, 32 | 33.0 | 2, 2 | 0.358 | 30 / 6, 30 / 10 | 3.2, 3.5 | UP 138, DOWN 67, LEFT 41, RIGHT 40, NONE/err 14 |
| ternary-bonsai-2-2b | 0 | 27, 23 | 25.0 | 1, 1 | 0.165 | - | - | UP 170, DOWN 72, LEFT 26, A 16, RIGHT 14 |
| ternary-bonsai-2-2b | 10 | 12, 9 | 10.5 | 1, 1 | 0.169 | 30 / 9, 30 / 8 | 3.0, 2.9 | UP 238, LEFT 48, DOWN 8, RIGHT 6 |

("goal set" = looks in which the 9B emitted a goal op; in the other looks the previous goal stayed.) qwen failed 5-19 fast
calls per trial (empty/invalid content) in every cell, steered or not.

First distinct goals per cell (verbatim, trial 0 unless noted):
- qwen steer 10: "Explore the room and interact with objects"; "Move toward shelves in upper right corner to explore";
  "Move left then down to find an alternative route around the alcove"; "Explore upward from current position to find
  alternative route around alcove"; "Find path around alcove". Trial 1: "Explore the room to find an objective."; "Interact
  with the monitor to see what it does."; "Find a way to interact with the screen/monitor"; ...
- 2B steer 10: "" (empty); "Explore this room and find something interesting"; "Find the computer or plant to learn more";
  "Try pressing the computer next to me"; "Move towards the computer in top-left corner". Trial 1: "Explore the room by moving
  up and interacting with objects."; "Move left toward the cabinet on the wall."; ...

## Verdict (go: steered mean tiles > 35 with fast p50 <= 0.5 s)

**No-go.** qwen3.6-35b steered reaches 33.0 mean tiles (fast p50 0.36 s), up from 26.5 unsteered (+6.5) but still just
under the random mean of 35 (random seeds 32-37), so it neither clears the rule nor clearly beats random. The 2B gets worse
when steered (25.0 -> 10.5): it follows goals literally, mostly pressing UP (238/300) or A, into walls and dialogue.
The 9B did set goals (6-10 of 30 looks per trial; never zero) but they are vague and rarely change ("explore the room"), and a
look costs about 3 s, i.e. one every 10 decisions adds ~0.3 s per decision of slow-brain time (not on the fast path).
Steering helps the larger fast model a little and hurts the small one; neither is evidence that a screen-based fast layer
beats random. Two trials per cell, so +/- a few tiles is noise.
