# Move and see: image scale and repeat presses (2026-11-10)

## Summary

- Tonight's control benchmark (a fresh run, 2 h): 0 milestones, 1,863 turns, 215 steps. The bot
  never left the starting room.
- Two causes were suspected. Perception: the 9B model invents objects and misplaces its own
  character on the grid. Movement: each press moves the character about one tile, so a long walk
  takes many turns.
- Two generic levers were tested. Image scale: keep the current 3x. It is a real gain over 1x, but
  going to 5x does not measurably help. Repeat presses: a press can repeat until the screen stops
  changing. Every move was exactly one tile, and the exact frame check gave no false stops, but
  it only caught walls once the game's step animation had settled. Built, not yet measured in play.

## 1. Image scale

- Premise correction: the model already receives the frame upscaled 3x with nearest-neighbour
  scaling (every pixel becomes a 3x3 block, no smoothing). `src/pimlo/screen.py` `grid_png`
  (scale=3) makes an image of 480x432 with a grid line every 16 game pixels. It is not the raw
  160x144 frame.
- Method: 12 frames. Nine were rendered from saved states found in session scratchpads: the title
  screen, the player's room (three states), the town (two), a lab with and without a dialogue box,
  and a save menu. Three were turn frames from the control run's archive (turns 259, 336 and 900).
  Four conditions: `1x_grid`, `3x_grid` (production), `5x_grid` and `3x_nogrid`.
- Each frame and condition was one call to the slow model, `ternary-bonsai-2-9b` on aspen, with
  thinking off. Each call asked the same three questions: is a text box or menu on screen? What
  is the `[column,row]` cell of the character the player controls? What up to 8 objects are
  visible? That is 48 calls, plus one dry run, run from 02:42 to 03:06 on 2026-11-10 with at least
  30 s between calls. Aspen was also serving the night-bench treatment arm, so latencies are under
  load.
- Truth: the text box was marked by eye (true for 4 frames). The player cell is known from the
  game: the player sprite is always drawn at the same screen position, column 4, row 4 (0-based,
  pixels 64-79 by 60-75). That covers every frame that shows the player (10 of 12). "Lenient"
  accepts row 3 or 4, because the sprite straddles the row line. This is analysis only. None of
  it reaches a prompt.
- Results:

  | condition | text box correct | player cell exact | lenient | column correct | answers inventing an object | mean latency | prompt tokens |
  |---|---|---|---|---|---|---|---|
  | 1x_grid | 9/12 (75%) | 0/10 | 0/10 | 1/10 | 7/12 | 2.32 s | 173 |
  | 3x_grid (prod) | 11/12 (92%) | 0/10 | 2/10 | 6/10 | 8/12 | 2.43 s | 363 |
  | 5x_grid | 12/12 (100%) | 1/10 | 3/10 | 6/10 | 7/12 | 3.00 s | 703 |
  | 3x_nogrid | 11/12 (92%) | 0/10 | 1/10 | 5/10 | 8/12 | 2.39 s | 363 |

- "Inventing an object" was graded by hand: at least one listed object is not on screen. Examples
  at 3x: "vending machine, piano, white cat" for a room with bookshelves and a table; "train car,
  vending machines, white robot"; "spider"; "Pikachu". Without the grid: "toilet paper dispenser".
  At 5x: "microwave", "floppy disk drive, security camera", "carton truck", "printer".
- Findings:
  - (a) 1x to 3x is a real gain. The text box goes from 75% to 92%, the column from 1/10 to 6/10,
    and there are fewer wild scenes (a bedroom described as "white truck, traffic light"). The
    production setting already has it.
  - (b) 5x differs from 3x by one frame on each measure. At n=12 that is noise. It costs +0.6 s
    (+24%) latency and +340 prompt tokens per call.
  - (c) Object invention and self-placement do not improve with resolution. The column is right
    about 60% of the time at 3x and 5x, and rows are mostly off by one. 7 to 8 of 12 answers
    invent objects at every scale of 3x or more. That points at the model's capability, not at
    the pixels.
  - (d) The grid neither helps nor hurts measurably.
- Decision (coordinator, 2026-11-10): keep 3x. No `image_scale` setting.
- Rerun (the frames folder is a scratchpad path, so pass `--frames` to point at your own 12 PNGs
  with the same ids):

  ```
  uv run python docs/measurements/move_and_see_scale.py --out results.jsonl
  uv run python docs/measurements/move_and_see_scale.py --score results.jsonl
  ```

## 2. Repeat presses

- Question: can "repeat a press until the screen stops changing" detect walls? It would use the
  same exact frame comparison the harness already uses for "screen changed".
- Method: an offline emulator run with no model. There were 4 saved states (2 in the player's
  house, 2 in town), 4 directions and 5 press shapes (hold frames / wait frames: 8/0, 8/8, 16/0,
  16/8, 8/16), each repeated 10 times. That is 800 repeats. The player's position was read from
  RAM, for analysis only. Each repeat's last frame was compared exactly with the previous
  repeat's frame.
- Results:
  - Every move was exactly 1 tile.
  - False stops (the player moved but the frame was identical): 0 of 222.
  - Checked right after the press, most blocked repeats were missed. Hold 8, wait 0 caught 3 of
    122, because the step animation was still running.
  - With 16 idle frames before the check, indoors caught 310 of 310 blocked repeats. Outdoors it
    caught 165 of 260, because animated tiles keep changing pixels. A missed stop only costs time
    (up to N bumps).
  - The 64-bit fingerprint (the screen memory hash) was not usable as the test. Blocked repeats
    differed by 0 to 25 bits, and moves by 1 to 40 bits, so the two ranges overlap.
- Design (approved): a press may carry `"repeat": N` (1 to 16). Each repetition holds the buttons,
  then waits at least 16 idle frames (or its own wait, if longer). After each repetition, the game
  thread compares the full frame with the frame before that repetition, and stops early when they
  are identical. The next turn's history says how many repetitions ran and why they stopped. An
  event `repeat` records each one. The whole feature sits behind the per-run switch
  `repeat_presses` (default on). The stuck flag counts a repeat press once. The affordance key
  ignores the repeat count.
- Rerun (needs the saved states named in the script, which are scratchpad paths):

  ```
  uv run python docs/measurements/move_and_see_repeat.py --out repeat.jsonl
  ```

- Known limits (from review, accepted): (1) the outcome note is attached to the turn that is current when the next turn starts; turns wait for the press queue to settle, but while a fast question is active they skip that wait, so a repeat still running then is reported on the following turn. (2) If the queue is cleared mid-repeat (pause, or a new answer replacing old presses), that press logs no `repeat` event and no note. (3) There is no cap on a turn's total frames: 12 presses × 16 repeats × (hold 60 + wait 120) is about 10 minutes of queue; in practice repeats stop at the first unchanged screen, and long holds were not seen in the runs so far.
- Not yet measured: the effect on play. Night-bench ARM3 is planned for that.

## 3. Strict response schema (bug fix)

- Bug (found by night-bench): the escalation model `google/gemma-4-26b-a4b-qat` ignored the
  schema's key names. In the CONTROL arm, 49 of 55 of its answers wrote "notebook-op" or
  "notebook_op" for "notebook", or "expectates" or "expect-screen-changed" for "expect"
  (TREATMENT: 24 of 25). The schema had no `additionalProperties: false`, and parse read exact
  keys only, so those turns silently lost their notebook ops (goals included) and their expect.
- Fix:
  - `additionalProperties: false` on the top level, every press item, read items and notebook op
    objects. The op object lists every key the notebook reads. "options" stays a free object of
    button to text.
  - `parse()` first maps near-miss top-level keys: case, whitespace, and `-` and `_` variants,
    plus a small alias map such as `notebook_op` to `notebook` and `expectates` to `expect`. An
    exact key wins. Every remaining unknown key becomes one problem note: "unknown field 'x'
    ignored; use: thought, presses, expect, notebook, read, reply".
  - The streaming press watcher uses the same mapping.
- Probe (2026-11-10 03:57 to 03:59, 4 calls 30 s apart during the TREATMENT arm, a real production
  prompt from the bench and its screenshot):
  - LM Studio accepted the strict schema for both models (no HTTP 400).
  - ternary-bonsai-2-9b: 2 of 2 replies had only known keys (3.7 s, 2.3 s).
  - gemma-4-26b: 2 of 2 replies had only known keys, with notebook ops using op, kind, text and
    evidence (4.9 s, 4.9 s). parse reported no problems.
  - n=2 per model. This shows the schema is accepted and enforced on these replies. The next bench
    arm will show the rate.
- Rerun (4 live calls; it reads `last_prompt.json` from a bench run dir):

  ```
  uv run python docs/measurements/move_and_see_schema_probe.py --out probe.jsonl
  ```
- Regression (night-bench ARM3, fixed): the closed op object listed one fixed key order for every op (op, kind, text,
  evidence, id, delta, ids, name, ...). A grammar-constrained model writes keys only in that order, so an edit that had
  written "id" could no longer write "text" and put it in "name": `{"op":"edit","id":"p1","name":"CANCEL is at bottom;
  press UP to go up."}` was refused. 85 of 98 edit ops were refused in ARM3, against 0 of 134 in TREATMENT and 0 of 153
  in CONTROL. Notebook ops are now an anyOf of one closed schema per op, with "op" pinned by a one-value enum and only
  that op's fields in writing order (edit: op, id, text, evidence; vote: op, id, delta; add: op, kind, text, evidence).
  `tests/test_slow_brain.py::test_every_notebook_op_survives_its_schema_order` simulates the order constraint for every
  op. Live check (2026-11-10 07:46-07:48, 3 calls 30 s apart after the
  bench arms ended, a bench prompt plus a one-line request for an edit op): LM Studio accepted the anyOf for both models
  (no HTTP 400). Every edit came back as op, id, text, evidence with its text (9B: 2 of 2 replies; gemma-4-26b: 1 of 1,
  plus a goal op), and parse reported no problems. Rerun: `uv run python docs/measurements/move_and_see_schema_probe.py
  --models ternary-bonsai-2-9b,google/gemma-4-26b-a4b-qat,ternary-bonsai-2-9b --nudge "Notebook tool check: in this turn,
  include exactly one edit op that rewrites your first notebook entry (use its id) with a corrected, more precise text
  and evidence." --out probe.jsonl`.
