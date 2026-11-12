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
