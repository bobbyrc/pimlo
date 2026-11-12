# Sight first: eye test, thinking, before/after pictures, short bench, review turns (2026-11-11)

## Result

**The live 27B model can tell what a press did from two pictures, and thinking does not improve that.**
Nothing here measures play yet: the three new run settings (`thinking`, `before_after`, `reflect`) are
default off and no real benchmark arm has run.

- **Before/after pairs carry signal.** Shown the screen before one press and the screen two seconds after,
  the model named the direction the player moved in 52 of 75 pairs. Always answering "none" scores 15.
  Up 15/15, down 14/15, left 10/15, right 3/15, none 10/15. It said "different room" for 2 of 3 real room
  changes and for 1 of 75 pairs in the same room. Median 3.5 s per call, 558 prompt tokens for two images.
- **Horizontal moves are the weak spot.** Of 15 moves to the right it answered down 5, up 4, right 3,
  left 2, none 1. Bumps into a wall (12 direction presses that moved nothing) were called "none" 7 times.
- **Thinking: same answers, 9 to 36 times slower, and it can run away.** With reasoning on, the first 7
  pairs were all correct, as they were with reasoning off. They took 31 to 126 s each (310 to 1,365
  completion tokens, 1,157 to 5,003 reasoning characters). The next 2 calls hit the script's 300 s timeout.
  The run was stopped there because it shared the model with the live stream, whose median turn rose from
  6.7 s to 8.0 s over the hour of testing (no live turn failed).
  An earlier 12-call attempt returned HTTP 500 on every call; the same request succeeded minutes later, and
  the cause was not found.
- **Thinking and a free-text JSON field do not mix on this model.** With reasoning on and a schema whose
  field is an unconstrained string, two text-only calls returned `{"moved": "}"}` and `{"moved": "/>"}`.
  With an enum for that field the answer was valid. The turn reply has free-text fields ("thought",
  "expect"), so `thinking` needs a per-model check before a run relies on it.

Model: `qwen3.8-27b-turbo-fable-cold-fusion-735-882-heretic-uncensored-neo-coder-max-mtp`, the only model
loaded on aspen at the time (context 8192), tested while the live run was using it. Other models were not
tested: loading one would have unloaded the live model.

## Why this was built

The analysis behind it (same day): in the live run the bot changed floors 62 times by one staircase in 3
hours without leaving the house, touched its notebook on 96 of 1,489 turns, and got one still picture per
turn with only "screen changed: yes/no" as feedback. The single-picture eye test in
`2026-11-move-and-see.md` had the 9B place its own figure correctly in 0 of 10 frames. Every earlier
comparison of settings was one run per arm.

## What exists now

| Piece | Where | State |
|---|---|---|
| Eye test | `docs/measurements/eye_test.py` | run on one model, results above |
| `thinking` | run setting, default off | request checked against a stub; eye test above |
| `before_after` | run setting, default off | stub run: 1 image on the first turn, 2 on every later one |
| Short bench | `docs/measurements/short_bench.py` | stub run only; no real arm yet |
| `reflect` | run setting, default off | stub run: review turns after 50 and 101 turns, no presses |

## Eye test: method

- `make` restores the integration's in-game start state, then walks at random for 2,000 steps (seed 0):
  each direction 20%, A and B 10% each, one tap, then 90 idle frames. Before and after each press it keeps
  the frame and (map, x, y) from memory.
- Truth: a different map id is a room change. Otherwise the change in x or y gives the direction, or
  "none". Up to 15 pairs per class are kept: 15 each of up, down, left, right and none, and 3 room changes
  (all the walk produced), 78 pairs.
- `run` sends both frames at the production scale with the grid, and asks two questions: which way the
  player's figure moved, and whether the second picture is a different room. The prompt names no game.
- Limits: one game, one room style, 3 room changes, one model, one run. The question is easier than play:
  it is one press with a 2-second gap, and the model is told a press happened.

## Short bench: method and one trap

Each trial is a separate bot run that resumes from a snapshot file holding the integration's in-game start
state, so 20 minutes are not spent on the title and naming screens. The report gives, per label, the mean
and range over trials of areas, first-seen screens, steps, turns and stuck trips, and how many trials left
the first area and after how many minutes.

**Do not run it against the model the live stream is using.** LM Studio shares one context among a
model's parallel requests. The live model had 8192 tokens loaded; a live turn is about 3.4k tokens plus
its reply, and a bench turn with memory changes on is larger, so two at once overflow and both fail.
Pause the live run, or give the bench a model the stream is not using.

## Not measured

- Whether `before_after`, `reflect` or `thinking` change how far the bot gets. That is what the short bench
  is for.
- Any model other than the one loaded. The eye test takes about 5 minutes per model with reasoning off.
- Whether the bot uses the second picture in play, where several presses and several seconds separate the
  two screens.
- `reflect` with a real model: whether the review turn writes true entries or more superstitions.

## Commands

```
# eye test (SET_DIR and results go wherever you name)
uv run python docs/measurements/eye_test.py make SET_DIR --steps 2000 --seed 0
PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/eye_test.py run SET_DIR \
  --model MODEL_ID --out off.jsonl
PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/eye_test.py run SET_DIR \
  --model MODEL_ID --reasoning on --max-calls 30 --out on.jsonl
uv run python docs/measurements/eye_test.py score off.jsonl on.jsonl

# short bench: two arms, 5 trials of 20 minutes each, then the table
PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/short_bench.py run OUT_DIR \
  --label base --slow MODEL_ID --escalation MODEL_ID
PIMLO_PLANNER_URL=http://100.64.0.1:1234 uv run python docs/measurements/short_bench.py run OUT_DIR \
  --label pair --slow MODEL_ID --escalation MODEL_ID --set before_after=true
uv run python docs/measurements/short_bench.py report OUT_DIR
```
