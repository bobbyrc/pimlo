# Framework authoring: can qwen3.8-flash-next build a tool that works? (2026-11-12)

Phase 0 of framework mode (`docs/superpowers/specs/2026-11-12-framework-mode-design.md`). The test is whether
the friend's model, acting as the **builder**, can turn one real player turn into a tool that does the right
thing when it runs inside the emulator. The player's real state is a name-entry screen from run
`qwen3-8-flash-next-20261112-120814`, where the single agent typed 157 letters and deleted 153 without ever
getting past "p" (`2026-11-input-effects.md`).

## Result

**No tool worked.** In 14 replies over three start states, no tool typed even a correct first letter, in
either form, with or without thinking. For comparison, the single agent on 8 other name-screen prompts from
the same run typed 0 correct next letters with thinking off and 3 with it on (one sample each, direction
only; `2026-11-input-effects.md` on branch `bobbyrc/input-effects`), so on this test the builder role adds
nothing yet. The reason is the same in almost every reply: **the model writes a fixed macro, not a
tool that looks.** It recalls a keyboard layout, assumes the cursor starts on the first letter (it was on "r",
"o" and "b"), and hard-codes the presses for the whole name. Only one tool tried to watch the cursor in
memory, and nothing shows the two bytes it guessed were the cursor.

| Variant | Replies | Valid tool | Ran to the end | Watched memory or screen | Typed a correct letter | Wrong letters | Nothing typed | Left the screen | Latency |
|---|---|---|---|---|---|---|---|---|---|
| dsl (thinking off, 1,024) | 4 | 3 | 3 | 0 | 0 | 0 | 3 | 0 | 8–31 s |
| dsl_think (4,096) | 3 | 2 | 1 | 1 (+1 check only) | 0 | 1 | 1 | 0 | 100–102 s (10–11k reasoning characters) |
| py (1,024) | 4 | 1 | 1 | 0 | 0 | 1 | 0 | 0 | 25–28 s |
| py_long (2,048) | 3 | 3 | 2 | 1 (reads only) | 0 | 1 | 1 | 1 | 28–32 s |

(The first snapshot's `dsl` was sent twice and its `py` twice; the duplicates are identical replies and are
counted in the rows above.)

What the replies did:

- **dsl, thinking off:** at both player-name states, "clear the name field" (B ×7) on a field that was
  already empty. At the rival state the reply spent its whole 1,024 tokens planning the letters inside
  `thought` and was cut off (not JSON).
- **dsl_think:** at the first state, a 12-step macro (B ×7, then DOWN, RIGHT ×6, A, …) guarded by one
  `check` on a byte that happened to hold; it typed "xnz". At the second state, the only real closed-loop
  tool: `move_to_key_and_press(row, col)` with four `until` steps on bytes it named `cursor_y` and
  `cursor_x`, but it called it with row 150 and col 256 (a byte never reaches 256), the "x" byte never moved,
  and it stopped after 17 presses with "step 3: until never held". At the rival state it sent
  `"times_from": ""` with every press step and was refused.
- **py:** both first-state replies and the second-state reply wrote 3,100 characters of pretty-printed
  code and hit the 1,024-token cap mid-string (the brief says "one line, without indentation"; the model
  indented anyway). The one complete reply, at the rival state, was a 46-press macro that typed "qanmp♀".
- **py_long:** complete replies of 950–1,090 tokens. One read the name bytes, then died on `chr`, which our
  child's builtins left out (a sandbox lesson, not the model's fault). One typed a macro and pressed START,
  which left the name screen with a wrong name. One typed "qanlp♀".
- **Game knowledge from training:** the Python comments say "In Pokemon, cursor often starts at 'a'", and
  every macro hard-codes the name. Rule 1 accepts that the models know some games; it shows up most in code,
  where the model writes down what it remembers instead of what it measured.
- **Same prompt, same reply.** The server decodes deterministically for these requests, so retrying a
  builder on the same input changes nothing; only new information (a run's result) can change its tool.

What this means for the design (`2026-11-12-framework-mode-design.md`, section 8):

1. The premise that can still work is **iteration**: the builder sees what its tool did and fixes it. A
   first attempt from one player turn does not work. The next cheap test (phase 0b): feed each tool's run
   result back (stop reason, screen after, and for each press the few memory bytes that changed) and ask for
   a fix; 2 rounds × 3 states × 2 forms = 12 requests.
2. Results must carry **per-press memory changes**: no reply found the cursor byte, and the per-turn diff
   mixes 12 presses. Per press, a byte that moves by one with each RIGHT is easy to see.
3. Python needs a reply cap of at least 2,048 tokens, and the sandbox's builtins must be the full set minus
   the dangerous ones (import, open, eval, exec, compile, input, globals, vars, getattr on dunders) rather than
   a short allow-list. Code also took about 4× the reply tokens of a JSON tool (950–1,090 against 223–361).
4. The declarative form failed more legibly: its two refusals name the exact field, and the one closed-loop
   attempt exists only in it.

## Method

- **Start states:** three emulator snapshots taken by the live run: `snapshot-1794503931` (player name, empty,
  cursor on "r"), `snapshot-1794504231` (player name, empty, cursor on "o"), `snapshot-1794504531` (rival
  name, empty, cursor on "b"). Each is restored and run for 30 idle frames, and that frame is the image.
- **What the builder is shown:** the archived player turn whose screen matches the snapshot (within 2.3 s of
  it, all three matched): its notebook, recent turns and memory diffs. The player's closing instruction is
  cut off. A builder brief goes first (`framework_authoring_texts.py`: `DSL` for declarative tools, option (a),
  or `PY` for a Python function, option (b)), and a closing line asks for one tool and how to call it. Both
  briefs give the tool the same view of the game: named memory bytes and whether the screen changed. The
  briefs are game-agnostic and pass the `GAME_WORDS` check.
- **Variants:** `dsl` (thinking off, 1,024-token reply cap), `dsl_think` (thinking on, 4,096), `py` (thinking
  off, 1,024), `py_long` (thinking off, 2,048, added after both `py` replies at the first snapshot hit the
  1,024-token cap). The server gave **identical replies to identical prompts** (both `dsl` samples at the
  first snapshot are the same reply, token for token), so after the first snapshot each variant was sent once
  per state.
- **Scope:** a subset of each option (no `tool`, `screen_is` or `region_is` steps; a simpler `game.press`/`game.read` API than the spec's `pad`). It tests authoring, not the I/O contract.
- **Scoring:** `framework_authoring_score.py` validates the reply as the product would. A DSL tool is run by
  an interpreter of the brief's semantics; a Python tool is run in a child process under
  `sandbox-exec` (no network, no file writes; `RLIMIT_CPU` 5 s, 30 s of wall time, at most 64 presses), which
  talks to the emulator only through press and read messages. Then the name on screen is decoded with the
  input-effects decoder and compared with "pimlo" (the brief's rule, used for every name the game asks for).
  Outcomes: typed correct (a longer correct start, no wrong letters), repaired, wrong letter, no change,
  other, refused (the reply was not a valid tool).
- **Prompt size:** 2,350–2,860 prompt tokens per request (one player turn plus the brief and one image).
- **Load on the shared server:** sent from apple one at a time, 20 s apart, with the input-effects live
  guard (it reads the live run's events and pauses on slow or failing live turns). 14 requests, 0 errors, the guard never paused.

## Selftest of the scorer and sandbox (hyperion, macOS 26.7)

10 of 10 passed in `sandbox-exec` mode: DSL macro types "p"; `times_from`; unknown button refused; `until` that never holds stops after its max; Python macro types "p"; an endless loop is killed by the CPU limit; `import os` fails (no `__import__`); a read outside memory is an error; and outside the tool API, a sandboxed Python's network connect and file write both fail with `PermissionError`. apple (macOS 27.2) is not checked yet.

## Commands

`$IE` is a scratch folder holding copies of the live run folder (`$IE/run`) and its history archive
(`$IE/hist`), as `2026-11-input-effects.md` made them. `$SP/ie/` holds `input_effects.py`,
`input_effects_glyphs.json` and `input_effects_call.py` from branch `bobbyrc/input-effects`
(`git show origin/bobbyrc/input-effects:docs/measurements/<file> > $SP/ie/<file>`).

    uv run python docs/measurements/framework_authoring_build.py build --hist $IE/hist --run $IE/run \
        --snapshots 1794503931,1794504231,1794504531 --samples dsl=2,py=2,dsl_think=1 \
        --decoder $SP/ie/input_effects.py --out $SP/cases.jsonl
    uv run python docs/measurements/framework_authoring_build.py check --cases $SP/cases.jsonl
    # py_long: each case "<T>-py-1" copied as "<T>-py_long-1" with payload max_tokens 2048, appended to cases_all.jsonl
    # on apple, in a temp folder holding input_effects_call.py and cases_all.jsonl (standard library only):
    uv run --no-project --python 3.12 python input_effects_call.py --cases cases_all.jsonl --log replies.jsonl \
        --gap 20 --max-calls 15 --live-events ~/.local/share/pimlo/runs/qwen3-8-flash-next-20261112-120814/events.jsonl
    uv run python docs/measurements/framework_authoring_score.py selftest --decoder $SP/ie/input_effects.py --run $IE/run
    uv run python docs/measurements/framework_authoring_score.py score --decoder $SP/ie/input_effects.py \
        --cases $SP/cases_all.jsonl --replies $SP/replies.jsonl --run $IE/run --out $SP/scores.jsonl

The credential is read on apple from `~/.config/pimlo/secrets.env` by the call script and is never printed or
stored; the cases hold no credential.

## Phase 0b: iteration from run results (2026-11-12)

**Result: iteration got one tool to type the right name, but not by watching anything.** Over 4 chains ×
3 fix rounds (12 requests), one chain ended a round with a correct name: the declarative builder at the second
player-name state typed "pimlo" in round 2. Its tool was still a fixed macro. What changed was that it read the
cursor's real position off the screen and took the exact error from round 1. No builder used the per-press
memory changes: the bytes that track the cursor (one moves by 2 per LEFT or RIGHT, one by 1 per UP or DOWN)
were in the Python chain's feedback in every round, and no tool ever read or named them. The gate in the design
spec ("a tool that types a correct letter by watching memory or the screen") is **not met**.

### Method

- **Chained rounds, no going back.** Each round's tool runs from the emulator state the previous round's tool
  left behind. After each run the builder gets its own reply back, then a new message
  (`framework_authoring_texts.FEEDBACK`): the stop reason, the press count, and for each press whether the
  screen changed and up to 8 memory bytes that changed over it (smallest change first; bytes that change during
  60 idle frames before the run are left out), with the screen after the run as an image. The closing line asks
  it to fix the tool or build a better one. A refused reply gets the refusal ("cut off at the reply limit…").
  Named bytes carry from round to round. No decoded game text is ever in the feedback.
- **Chains:** the round-0 tools from phase 0 for the three states × {declarative thinking off, Python 2,048}.
  The two Python chains at the player-name states had pressed START at the end of their round-0 macro, which
  accepted a wrong name and left the screen; that cannot be undone, so those chains end at round 0. The 12
  requests went to the 4 remaining chains, 3 rounds each.
- Thinking off throughout (the live run has thinking on and long turns; the guard never paused, 0 errors,
  8–39 s per request).
- Scorer fix found on the way: "repaired" now requires that only wrong letters were deleted (an early version
  counted retyping different wrong letters as a repair).

### Per chain (name on screen after each round; round 0 is phase 0's tool)

| Chain | Round 0 | Round 1 | Round 2 | Round 3 |
|---|---|---|---|---|
| state 1 (player, cursor "r"), declarative | "" (B ×7) | "j" (`until` RIGHT on byte DFD9 == 112, held by chance, then A) | "jj" (gave up: a tool that only presses A) | "jj" (`until` on byte C3D4, never held after 16) |
| state 2 (player, cursor "o"), declarative | "" (B ×7) | "" (refused at run: `times_from` given 0) | **"pimlo"** (12-step macro from the real cursor) | "pimlo," (tried to reach End, typed ",") |
| state 3 (rival, cursor "b"), declarative | cut off | cut off | cut off | cut off |
| state 3, Python | "qanlp♀" | "gECG;" | "J!" (64-press limit) | "A.?♂?/" (64-press limit) |
| state 1, Python | left the screen with a wrong name | — | — | — |
| state 2, Python | left the screen with a wrong name | — | — | — |

Tools that typed a correct letter: 1 of 12 in phase 0b (0 of 14 in phase 0). Tools that watched memory or the
screen: 2 of 12 (both on bytes that are not the cursor).

### What the builder did with the feedback (quotes)

- State 2, declarative, round 2, the success: "The previous tool failed because 'times_from' expects a
  positive integer (1-16), but I passed 0 for 'row' and 'col'. The cursor is currently on 'o' (Row 2, Col 6).
  … since the starting position is known (on 'o'), I can just hardcode the sequence for 'pimlo' into a single
  tool". It used the refusal and the screen, and dropped the parameters altogether.
- State 3, Python, round 1: "The previous tool failed because it assumed a fixed starting cursor position
  and didn't account for the current state of the name field." Its fix pressed UP ×5 and LEFT ×10 to "reset"
  the cursor to the top left. On this keyboard LEFT wraps inside a row and UP from the top row goes to the case
  switch, so the reset itself was wrong. The per-press lines that showed this were in the feedback, but the
  builder did not use them. Rounds 2 and 3 added a case toggle and ran into the 64-press limit.
- State 1, declarative, round 2: "The previous tool accidentally typed 'j' because the memory byte 0xDFD9 did
  not correspond to the character 'p' as expected. … I will instead build a tool that simply presses A".
  Round 3 tried another wrong byte.
- State 3, declarative: every round was cut off at 1,024 tokens while planning letter by letter inside
  `thought`, and the "cut off" feedback did not change that.

### Commands (in addition to the ones above)

    uv run python docs/measurements/framework_authoring_iterate.py step --round 0 --cases $SP/cases_all.jsonl \
        --replies $SP/replies.jsonl --run $IE/run --decoder $SP/ie/input_effects.py --work $SP/iter \
        --chains 1794503931-dsl,1794504231-dsl,1794504531-dsl,1794504531-py_long
    # on apple, for K = 1, 2, 3: send $SP/iter/cases_rK.jsonl with input_effects_call.py (log replies_rK.jsonl,
    # --gap 20 --max-calls 4, same --live-events), copy replies_rK.jsonl back to $SP/iter/, then:
    uv run python docs/measurements/framework_authoring_iterate.py step --round K --cases $SP/iter/cases_rK.jsonl \
        --replies $SP/iter/replies_rK.jsonl --run $IE/run --decoder $SP/ie/input_effects.py --work $SP/iter \
        --chains 1794503931-dsl,1794504231-dsl,1794504531-dsl,1794504531-py_long
    uv run python docs/measurements/framework_authoring_iterate.py summary --work $SP/iter

## Stronger builder: Haiku 5.5 on the same gate (2026-11-12)

**Result: Haiku 5.5 did no better. 0 of 12 tools typed a correct letter, and none watched memory or the
screen.** It read the screen and the feedback more accurately than qwen and said so in plain words ("the
grid wraps", "the cursor starts from wherever it was left"), but every fix was another blind count. It never
named a byte, and twice it considered `until` and turned it down. The design's assumption that a builder turns
measured feedback into tools that look **fails with a capable small model too**, so it is not only a matter of
model size. Cost: $0.0083 for 12 requests (OpenRouter's reported `usage.cost`), against a cap of $0.25.

### Method

`anthropic/claude-haiku-5.5` via OpenRouter, thinking off (its profile's `reasoning_off`), the same declarative
builder brief, player turns, feedback text and chained rounds as phase 0b. 3 chains (one per start state) ×
(round 0 + 3 fix rounds) = 12 requests, sent from apple one at a time by `framework_call.py` with a cost cap.
The Python form was left out: it is not the recommended option, and the 12 requests would not cover both
forms. There was no budget left for a third builder, because Haiku did not pass early.

### Per chain (name on screen after each round; the character under the cursor in brackets)

| Chain | Round 0 | Round 1 | Round 2 | Round 3 |
|---|---|---|---|---|
| state 1 (cursor "r") | "" (homing macro stopped: count 0 out of range) | "" (same, again) | "" (a "reset to a" macro) | "-" (typed a symbol) |
| state 2 (cursor "o") | "o" (pressed A on the cursor) | "op" (RIGHT, A: a "p", after the wrong "o") | "" (deleted both) | "q" (assumed the cursor was back on "o"; it was on "p") |
| state 3, rival (cursor "b") | "b" (pressed A) | "bm" (move from an assumed "a") | "bm!" (homing overshot to the symbols) | "bm!" (nothing typed) |

Tools that typed a correct letter in place: 0 of 12. Closed-loop tools: 0 of 12. Bytes named: 0. Replies
valid: 12 of 12 (none cut off; 265–473 completion tokens, 1.7–8.7 s).

### What it did with the feedback (quotes)

- State 1, round 1: "The tool failed because a 'times' count was out of range (0 from times_from), and the
  cursor position is unknown, so I need a fixed reset: press UP enough to reach row 1, LEFT enough to reach
  column 1". The feedback was read correctly, and the fix was a blind count.
- State 1, round 3: "The cursor wraps around the grid edges, so pressing UP and LEFT many times does not
  reliably land on 'a' … I'll use an until loop that presses LEFT until the screen stops changing is
  unreliable, so I'll build a tool that presses RIGHT a fixed number of times". It saw the wrap from the
  per-press lines and the image, considered a closed loop, and chose a macro.
- State 3, round 2: "the cursor-moving tool is nearly right but the cursor starts from wherever it was left,
  not from a; the tool must return to the top-left first … using many LEFT/UP presses."

The per-press lines carried what a looking tool needs in every round (one byte moving by 2 per LEFT or
RIGHT, one by 1 per UP or DOWN, both wrapping exactly where the cursor wraps). Neither builder ever cited a
byte from them.

### Commands

    uv run python docs/measurements/framework_authoring_build.py build --hist $IE/hist --run $IE/run \
        --snapshots 1794503931,1794504231,1794504531 --samples dsl=1 --variant-name dsl_haiku \
        --model anthropic/claude-haiku-5.5 --decoder $SP/ie/input_effects.py --out $SP/haiku/cases_h0.jsonl
    # on apple (OPENROUTER_API_KEY read from ~/.config/pimlo/secrets.env, never printed), for round 0 and each
    # round K's cases_rK.jsonl from the step command:
    uv run --no-project --python 3.12 python framework_call.py --cases cases_hK.jsonl --log haiku_log.jsonl \
        --url-prefix https://openrouter.ai/api/v1 --secret-env OPENROUTER_API_KEY --auth bearer \
        --cost-cap 0.25 --price-in 0.1 --price-out 0.5 --gap 5
    uv run python docs/measurements/framework_authoring_iterate.py step --round K --cases <cases for round K> \
        --replies $SP/haiku/replies_all.jsonl --run $IE/run --decoder $SP/ie/input_effects.py --work $SP/haiku \
        --chains 1794503931-dsl_haiku,1794504231-dsl_haiku,1794504531-dsl_haiku

## Final gate: a builder with reasoning on, and an easier second task (2026-11-12)

The owner's decision D0: "One final gate, then decide." Build only if it passes. Written before any request
was sent:

- **Builders.** `anthropic/claude-haiku-5.5` with reasoning on (its profile's `reasoning_on`, effort medium),
  reply cap 4,096 tokens (the product's `THINKING_MAX_TOKENS`). Only if it passes either task:
  `openai/gpt-6.1-terra` (reasoning on) on one task, up to 6 requests.
- **Task 1, name screen:** the same 12-request chained gate as before (3 states × round 0 + 3 fix rounds,
  declarative tools, the same brief, player turns and feedback).
- **Task 2, walk until blocked:** 3 overworld snapshots from the same live run, each with the archived player
  turn whose screen matches it; the same brief and feedback, with the closing line `CLOSING_WALK` (a tool that
  keeps pressing one direction until a press stops having any effect, instead of a fixed count). Up to 12
  requests, chained the same way.
- **Scoring task 2.** For each run, the reference is the same direction pressed from the same start, one tap
  at a time with the settle wait, until a press leaves the screen unchanged (at most 32). A tool **reaches the
  goal** when it ends on the same screen as the reference, and the reference needed at least 2 moving presses
  (a direction blocked at once proves nothing).
- **Closed loop** means the tool stops on a condition it checks (an `until` or `check` on a memory byte or on
  the screen). A tool with fixed counts that happens to end in the right place does not count.
- **Pass criterion (not to be adjusted afterwards):** for each task, at least one tool that reaches its goal
  by watching the screen or memory (closed loop), reproduced on a second start state. Reproduced means either
  a second chain also ends with such a tool, or the same tool, run with the same call from another task state's
  start, reaches the goal there too. The gate passes only if both tasks pass.
- **Money:** a hard cap of $0.50 for everything, counted from OpenRouter's reported cost; stop on 2 errors in a
  row. bt0 and aspen are not used.

### Result: FAIL

**Task 1 (name screen) fails for every builder; task 2 (walk until blocked) passes; the gate needs both, so it
fails.** No counted tool typed a correct letter by watching memory or the screen. In the walk task the
reasoning builder wrote the right closed-loop tool (`until <direction> when screen same`) on two states, and one
of them also reached the goal from a third state's start. Total cost: $0.124 for 26 requests (plus one request
refused by the provider with HTTP 400 before any work, $0), 0 errors.

| Builder | Task | Requests | Cost | Valid | Closed loop (valid tools) | Reached the goal | … by watching (pass) | Reproduced |
|---|---|---|---|---|---|---|---|---|
| Haiku 5.5, reasoning on | name | 12 | $0.017 | 9 | 2 (both a B-clear `until`, nothing typed) | 1 ("p", a fixed 3-press fix) | 0 | — |
| Haiku 5.5, reasoning on | walk | 8 (chains stop once they pass) | $0.006 | 8 | 8 | 2 (+5 trivial: a direction blocked at once) | 2 (two states) | yes: 2 chains, and a cross-run on the third state |
| GPT-6.1 Terra, reasoning on | name | 6 | $0.101 | 2 | 0 | 2 ("pimlo", "piml": fixed macros) | 0 | — |

Name task, per chain (name on screen after each round):

| Chain | Haiku r0 | r1 | r2 | r3 | Terra r0 | Terra r1 |
|---|---|---|---|---|---|---|
| state 1 (cursor "r") | "q" | "q" | **"p"** (fixed: B, LEFT, A) | "pb" | **"pimlo"** (fixed 20-press macro) | cut off at 4,096 |
| state 2 (cursor "o") | "" (closed-loop B-clear) | refused (an invalid step list) | "qanmp" | refused | cut off at 4,096 | cut off at 4,096 |
| state 3, rival (cursor "b") | "]" | "" (deleted) | "" | refused (not exactly one tool) | **"piml"** (fixed macro) | refused (see below) |

Walk task, per chain (direction, the reference's moving presses, outcome):

| Chain | r0 | r1 | r2 | r3 |
|---|---|---|---|---|
| 1794504831 | UP 1: trivial | UP 0: trivial | UP 0: trivial (a "test one step" tool) | LEFT 4: stopped short (`until … changed`, max 2) |
| 1794505131 | RIGHT 0: trivial | RIGHT 0: trivial | **DOWN 6: reached, pass** | — |
| 1794505431 | **UP 5: reached, pass** | — | — | — |

Cross-run: the pass from 1794505131 (DOWN until the screen stays the same) also reached the goal from
1794504831's start (moving 6). The 1794505431 tool (UP) was trivial on the other two starts (UP moves at most 1
there).

**Why the walk pass says little.** The walk request names the stop rule ("until a press stops having any
effect"), and the tool is that sentence in the step language. The player can already do the same with a
repeat press (`"repeat": N`, which stops when a repetition leaves the screen unchanged, owner-approved
2026-11-10). So task 2 shows that a reasoning builder can translate a stated rule into a tool, not that it can
find the rule. Its misses were choices of direction: 5 of 8 tools walked a direction where fewer than 2 presses move at all.

### The one sign that the design's idea can work (not counted)

Terra's round-1 reply at the rival state used the per-press feedback exactly as the design intends. It named
the cursor's column and row bytes, the name length and the first letter's byte. All four are the right bytes,
read from the per-press lines (the cursor bytes moving by 2 and 1 per press). It wrote: "The tool entered piml
correctly; this one verifies it, adds o, and selects End". The tool checks those four bytes, presses A, then
`until DOWN when cursor_row == 5` and `until RIGHT when cursor_column == 17`, then A. **It was refused because
of a defect in this experiment, not the model:** in the strict schema form, `screen` is an enum without null,
so a strict reply cannot leave it empty, and every byte condition also carried `"screen": "same"` ("condition
has both byte and screen"). Run offline with that forced value removed (no request, outside the pre-registered
count), the tool typed the "o", walked the cursor to End by watching the bytes, and confirmed the name: memory
afterwards holds `pimlo<end>`. One state only, and the tool is specific to that state (it checks
`name_length == 4`), so it would not be reproduced even if counted. Terra's state-1 reply in round 1 had begun
naming the same bytes before it was cut off at 4,096 tokens by a run of whitespace.

### Quotes

- Haiku (reasoning), walk, 1794505131 round 2, the pass after two trivial rounds: "The until step already stops
  when a press leaves the screen unchanged, so RIGHT was blocked at the wall; the player needs to move in a
  different direction, and a tool that presses DOWN until blocked lets it slide toward the room's exit."
- Haiku (reasoning), name, state 1 round 2: "The first slot holds q and the cursor is actually on q, not p, so
  the tool must delete it, step LEFT once onto p, and then press A." It read the screen correctly and wrote a
  fixed 3-press fix, which typed the right letter without watching anything.
- Terra, name, state 1 round 0: "The name is empty and the cursor is on r; the tool enters pimlo from that
  position." A 20-press fixed macro that was entirely right.

### Findings outside the gate

- `openai/gpt-6.1-terra`'s profile on main has no `"strict_schema": true`. OpenRouter routed it to OpenAI,
  which refused pimlo's schema with HTTP 400 ("'required' is required to be supplied"), so the product would
  fail every Terra turn. Here it was sent with `--strict`, as the product does for a profile with the flag.
- Strict form and optional enums: `slow_brain._strict` makes an optional property nullable but keeps its enum,
  which has no null, so a strict reply cannot leave an optional enum field empty. It hit this experiment's
  `screen` field. Not checked: whether the product sends any optional enum field in strict mode.
- GPT-6.1 Terra with reasoning on hit the 4,096-token cap in 3 of 6 replies by emitting long runs of
  whitespace inside the JSON.

### Commands (final gate)

    uv run python docs/measurements/framework_authoring_build.py build --hist $IE/hist --run $IE/run \
        --snapshots 1794503931,1794504231,1794504531 --samples dsl_think=1 --variant-name dsl_hthink \
        --model anthropic/claude-haiku-5.5 --decoder $SP/ie/input_effects.py --out $SP/final/name_h0.jsonl
    uv run python docs/measurements/framework_authoring_build.py build --hist $IE/hist --run $IE/run \
        --snapshots 1794504831,1794505131,1794505431 --samples dsl_think=1 --variant-name dsl_hthink_walk \
        --closing walk --model anthropic/claude-haiku-5.5 --decoder $SP/ie/input_effects.py --out $SP/final/walk_h0.jsonl
    uv run python docs/measurements/framework_authoring_build.py build ... --variant-name dsl_terra \
        --model openai/gpt-6.1-terra --strict ... --out $SP/final/terra_h0.jsonl
    # each round: send with framework_call.py on apple (--auth bearer --secret-env OPENROUTER_API_KEY
    # --cost-cap 0.50, prices from the profile), then
    uv run python docs/measurements/framework_authoring_iterate.py step --task name|walk --round K ...
    uv run python docs/measurements/framework_authoring_iterate.py selftest-walk --run $IE/run --decoder $SP/ie/input_effects.py --work $SP/final/selftest

Walk start states: 1794505131 and 1794505431 match their archived player turn pixel for pixel; 1794504831's
turn differs by 81 pixels (the image is always the snapshot's own screen). Rounds chain as in phase 0b; a
chain that passes is not sent further.
