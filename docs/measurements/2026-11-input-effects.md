# Input effects: why the bot cannot type its name, and which figure it thinks it is

Run `qwen3-8-flash-next-20261112-120814` (Pokémon Red, slow and escalation model both
`bt0/qwen3.8-flash-next`, compact reply schema; on: memory_diffs, affordances, goal_staleness,
repeat_presses; everything else off), analysed read-only from copies of the run folder and history
archive taken 12:31–12:50 on 2026-11-12. Phase 1 of the input-effects stream: investigation only.

## Result

**The presses work; the model's picture of the screen and its move counting do not.** Every press
reached the game and did exactly what the keyboard does: simulating each turn's presses from the true
screen state predicted the next turn's name in all 154 name-screen turns that the simulator covers and
that are followed by another name-screen turn (0 mismatches). So
timing (d) is ruled out. Of the 90 classifiable player-name turns:

| Cause | Turns | Share |
|---|---|---|
| (b) correct read, wrong plan: miscounted cursor moves | 33 | 37% |
| (a) misread the screen: mostly the cursor | 33 | 37% |
| neither: the turn's plan was right for the true screen | 24 | 27% |

The rest were unclassifiable (15 thoughts state no name or cursor; 4 hit a keyboard state the
simulator does not cover). Two aggravating causes cut across the table:

- **(c) No per-press feedback, long blind batches.** 45 turns typed a wrong letter onto a clean
  start; after that first wrong letter the model sent a median of **7 more presses** (mean 8.7; 62%
  sent 3 or more) before it saw any screen. It then repaired by deleting everything: 35 pure-delete
  turns, 10 of which also deleted correct letters.
- **(e) Its own stale notes.** 9 of the 33 misreads repeat, word for word, the notebook entry it wrote
  the turn before ("Name field shows 'p-----'. Cursor is on 'k'"), against a screen and a memory read
  that both said otherwise.

**Two harness bugs** (details under "Harness signals"):

1. **`expect` is never sent.** The brief tells the model to reply with `expect` and calls it "your
   evidence"; the reply schema makes it optional, and under constrained decoding Qwen skipped it in
   **329 of 329** replies (Bonsai sent it 8 of 8). Every recent-turn line reads `expected: -`, so the
   predict-then-check loop the brief describes does not exist for this model.
2. **The stuck flag's "repeat" trip fires on presses that worked.** Six identical presses trip it even
   when every one changed the screen. On the name screens, RIGHT×6 or B×6 is deliberate: **65 of the 86
   stuck trips** in those 20 minutes were this, each escalating to the same model.

**Which figure am I:** after the name screen, 46 of the 79 thoughts that place "the player" on screen
put it where it is not. The common error is a seated figure in the lower left of the downstairs room,
while pimlo's own figure stands at the fixed spot it always occupies (grid column 4, row 4). See section 5.

**Replay on the real model** (60 requests, one sample each, so read the counts as direction, not size):
only **thinking on** changed the outcome. It was the only variant to type a correct next letter (3 of 8
prompts, reaching "pim" and the run's first ever "pi") and the only one with no wrong letters (0 of 8,
against 3 for the replayed prompt unchanged). It reads the screen no better. It plans better, at 46–98 s
a turn against 12. press_outcomes, the larger screenshot and the 3-press instruction made no clear
difference (the instruction was obeyed 2 times in 8), and before_after was worse (5 of 8 wrong). For
"which figure", the player-marker fact gave the exact answer and the direct move on the one prompt where
the seated figure misled every other variant; before_after and press_outcomes did not help.

## 1. The episode

| | Player name | Rival name |
|---|---|---|
| Recs (turn = rec + 1) | 14–122 (109 turns with a reply) | 126–177 (52) |
| Time (first name-screen turn to the first turn after the screen) | 12:10:08–12:24:48 (14 min 40 s) | 12:25:07–12:30:30 (5 min 23 s) |
| Presses sent | 1,290 (11.8 a turn, median 9) | 323 (6.2, median 6) |
| Letters typed / deleted | 157 / 153 | 43 / 43 |
| Best correct start of "pimlo" | "p" (never "pi") | "p" (never "pi") |
| How it ended | 7 letters, game jumped the cursor to END, A: name `(s:):z(` | 7 letters: `oooooop` |

Typing "i" after "p" needs UP then RIGHT twice (p is column 7 of row 2, i is column 9 of row 1). The
model's route was "UP RIGHT A" every time, which types "h".

### Sample: 19 consecutive turns (rec 45–63)

Columns: what the screenshot showed (decoded from the archived frame: name so far, the character under
the cursor), what the model said, what its notebook said, the presses, and the name after each press
(simulated from the true state; the next row's "screen" column is the check). ∅ = empty name.

| rec | Screen | Model said | Notebook said | Presses | Name after each press | Class |
|---|---|---|---|---|---|---|
| 45 | do, cursor o | do, o | d, d | B B UP RIGHT×4 A | d → ∅ → a | plan |
| 46 | a, a | a, a | do, o | B DOWN RIGHT×6 A | ∅ → p | ok |
| 47 | p, p | p, p | a, a | UP RIGHT A DOWN LEFT A LEFT A RIGHT A | ph → php → phpo → phpop | plan (UP RIGHT from p is h) |
| 48 | phpop, p | phpop, – | p, p | B×5 | … → ∅ | plan (deleted the good "p" too) |
| 49 | ∅, p | **p**, p | phpop, p | A UP RIGHT A DOWN RIGHT A DOWN RIGHT A UP RIGHT | p → ph → phr → phrs | misread |
| 50 | phrs, k | phrs, – | p, p | B×4 | … → ∅ | plan |
| 51 | ∅, k | **p**, k | phrs, k | UP RIGHT×6 A DOWN RIGHT×2 A LEFT A RIGHT×3 A | h → hj → hjr → hjrl | misread |
| 52 | hjrl, l | **p, k** | p, k | RIGHT×5 A | hjrlq | misread: copied notebook |
| 53 | hjrlq, q | **p, k** | p, k | UP RIGHT×7 A DOWN LEFT×4 A LEFT A RIGHT×3 A | hjrlqf → hjrlqfk (full) | copied notebook |
| 54 | hjrlqfk, END | **p, k** | p, k | same as 53 | (full: nothing typed) | copied notebook |
| 55 | hjrlqfk, END | **p, k** | p, k | same, RIGHT×2 for LEFT×4 | (full) | copied notebook |
| 56 | hjrlqfk, END | **p, k** | p, k | B×5 | … → hj | misread: copied notebook |
| 57 | hj, END | hj, – | p, k | B×8 | h → ∅ | ok |
| 58 | ∅, END | p, – | hj, h | UP RIGHT×7 A | ] | unparsed |
| 59 | ], ] | p, p | p, p | UP RIGHT A | ]z | misread (cannot see "]") |
| 60 | ]z, z | z, z | p, p | B UP RIGHT×6 A | ] → ]n | misread |
| 61 | ]n, n | n, n | z, z | RIGHT RIGHT A UP A DOWN LEFT×3 A LEFT A | ]np → ]npg → ]npgm → ]npgml | misread |
| 62 | ]npgml, l | npgml, – | n, n | B×6 | … → ∅ | misread (count right by luck) |
| 63 | ∅, l | npgml, l | npgml, l | B×6 UP RIGHT×4 A | g | misread: copied notebook |

Rec 52's prompt also carried the model's own memory read of the name bytes (`CF4C: A9 B1 AB 50 …`,
the letters j r l), and its thought still said "The name field shows 'p-----'".

How the per-press column was made: the keyboard's behaviour was measured in the emulator from the
12:18:51 snapshot (`input_effects.py keys`: every cell × UP/DOWN/LEFT/RIGHT, A on every cell, B, START,
SELECT, A at 7 letters; it wraps left/right within a row, UP from row 1 and DOWN from row 5 go to the
case toggle, the cursor jumps to END after the 7th letter). The simulator built from it reproduced the
next turn's name in every simulable turn, which is the evidence that no press was dropped. A
frame-by-frame chain replay from the snapshots was therefore not needed and was not run.

## 2. Classification

`input_effects.py episode` decodes each archived frame (the name screen is a fixed tile grid: name in
tile row 2, keyboard rows 5–13, the cursor triangle left of its cell), parses the name and cursor the
thought claims, and simulates the presses from the claimed state and from the true state.

| | Player (109) | Rival (52) |
|---|---|---|
| (a) misread | 33 | 5 |
| (b) wrong plan from a correct read | 33 | 15 |
| ok | 24 | 8 |
| unparsed / unsimulable | 15 / 4 | 22 / 2 |
| (d) presses not doing what the keyboard does | 0 | 0 |
| Name read correctly | 72 | 28 |
| Cursor read correctly | 44 | 21 |
| Misreads that copy last turn's notebook entry | 9 | 2 |
| Turns with a first wrong letter / presses after it (median) | 45 / 7 | 16 / 0 |
| Pure-delete turns / that also deleted correct letters | 35 / 10 | 23 / 5 |

(c) is not a separate row because it is a property of every turn: with up to 12 presses and one
screenshot at the end, a miscount early in the batch silently turns the rest into wrong letters, and the
next turn shows only the end state. The model's response was to delete everything and start again, 58
times. (e) appears as the notebook copies; the model never recorded a lesson about how many presses
reach a letter. (f) the empty-slot mark and symbol glyphs: an empty name shows a raised dash in the
first slot, which the model read as a typed letter ("'-_____' meaning the first character is set"), and
it never saw the "]" it typed at rec 58.

## 2b. Harness signals: are they true?

| Signal | On the name screens | Verdict |
|---|---|---|
| Screen changed (per turn) | yes on every turn | true, no information |
| Memory diffs | the name bytes change with each letter (e.g. CF4D 80→177) | true; the model even read them and ignored them |
| Recent turns | `expected: -` on every line | **bug 1**: `expect` is optional in the schema, never sent |
| Action memory ("On this screen before") | every name state hashes to one screen (rec 52: "seen 33 times"; 99 by the end); every press set → "same screen, something changed" | true but empty; it also lists UP, DOWN, LEFT, RIGHT as "not pressed on their own on this screen yet" after hundreds of presses in sets |
| Stuck flag | 86 trips in 20 min, 65 of them "you sent the same press 6 times in a row" | **bug 2**: the repeat trip ignores whether each press changed the screen (`stuck.py` `on_press`) |
| Escalation | 37 of 163 turns escalated | same model in both roles here: escalation changes nothing |
| press_outcomes (logged in `turn_start`, not shown) | 938 of 1,187 presses marked changed, 249 "no change" (mostly B on an empty name) | true; it says *whether* a press did something, not *what* or *where* |
| Failed turns | one, 12:28:43: the reply hit the 1,024-token limit | not a signal problem |

## 3. Replay: what changes the model's next move

Eight real player-name prompts (recs 84, 88, 92, 96, 100, 104, 110, 116, spread over the second half of
the episode) were rebuilt with the product's own request code (`PlannerClient.complete_json` with the
send step captured; the system text rebuilt by the product's brief code matched the archived text
exactly) and sent to `bt0/qwen3.8-flash-next` in six variants, one sample each: unchanged (base),
press_outcomes on (po: each recent press marked changed / no change from the live `turn_start` events,
plus its brief sentence), before_after on (ba: previous and current screen, the pair closing line and
sentence), thinking on (think: the profile's `enable_thinking`, 4,096-token limit), a 3-press instruction
("Choose at most 3 button presses", schema unchanged), and a ×5 screenshot instead of ×3 (large). The
archived live reply is a seventh column. Each reply was scored by simulating its presses from the true
screen state.

| Variant | Name read right | Cursor read right | Typed a correct next letter | Repaired (deleted wrong letters only) | Typed a wrong letter | Presses (mean) | Latency (mean) |
|---|---|---|---|---|---|---|---|
| live (archived) | 7 | 3 | 0 | 4 | 4 | 9.6 | 5.4 s |
| base | 7 | 4 | 0 | 3 | 3 | 12.8 | 12.5 s |
| po | 7 | 3 | 0 | 5 | 2 | 8.1 | 13.0 s |
| ba | 7 | 3 | 0 | 2 | 5 | 13.9 | 14.6 s |
| **think** | 7 | 4 | **3** | 4 | **0** | 6.8 | **68.5 s** |
| cap3 | 7 | 2 | 0 | 4 | 3 | 7.5 | 9.6 s |
| large | 7 | 3 | 0 | 5 | 2 | 5.0 | 10.8 s |

(Out of 8 each; the remaining replies, 2 for base and 1 for each other variant except live, deleted
correct letters along with wrong ones or reached a state the simulator does not cover.) Per prompt:

| rec | screen (name, cursor) | base → name | think → name |
|---|---|---|---|
| 88 | gkjm, m | ∅ | **pim** |
| 92 | hlkn, n | cpor | ∅ |
| 96 | n, n | npi (kept the wrong "n") | **pi** |
| 100 | m, m | mpmzr | ∅ |
| 110 | i, i | ∅ | **p** |

On 96, 100 and 110 base and think read the same name, correctly (base also named the cursor right; think
named it on 100 and 110 and did not state it on 96); only think deleted first and then counted the moves
right. Thinking spent 1,500–3,500 completion tokens (3,700–9,800 characters
of reasoning) per reply, so the 4,096-token limit is close. The 3-press instruction was followed in 2 of
8 replies: the schema still allows 12, and the model treats the closing sentence as advice. The ×5
screenshot did not improve cursor reading (3 of 8). The press_outcomes prompts carried both kinds of
mark (11 of them include "(no change)"), and the model did not change its plan for them.

Load on the shared server: before every call the call script read the live run's events and would have
paused on a median turn latency over twice its starting value (6.9 s) or two failed turns in 10
minutes; it never paused. Spot checks of the live run during the replay showed turn latencies of
4.5–13 s and no failed turns.

## 5. Which figure am I?

### Evidence

Live run, after the name screen (recs 183–336): `input_effects_self.py` takes the first sentence that
places "the player"/"I" somewhere on screen and compares it with where pimlo's figure really is. In this
game the figure is always drawn at the same spot, the 16×16 block at pixel (64, 60), which is grid
column 4, row 4 (the plug-in's player marker agrees). It reports "left/right/top/bottom" relative to the
visible part of the room. Of 154 turns, 23 had a text box and 79 placed the player: **33 agree, 46
disagree**. Checked by hand on 10 disagreeing frames (seed 1): in all 10 pimlo stands at the top right of
the visible room, next to the stairs it was trying to reach; 8 put "the player" on the left (7 of them
lower left, where a seated figure is), and 2 say "middle" or "middle-right". The model also kept calling that room "the bedroom".

Quotes (live, the truth is always "top right of the room, at the stairs" for these frames):

- rec 192, 12:32:12: "I can see the player character (Red) in the lower left area near a TV and a desk."
- rec 217, 12:35:15: "a person (possibly mom), and the player character."
- rec 247, 12:38:24: "The player appears to be at roughly (100, 380)."
- rec 249, 12:38:40: "the stairs which appear to be in the top-right area (the dark area with the
  sprite that looks like a person or object)". That sprite is pimlo.
- rec 252, 12:39:06: "I need to move the player character (bottom left) to the stairs (top right)."

Earlier runs (docs): the first run's 9B called its own figure a "robot" it had to collect
(`2026-11-stuck-analysis.md`, R1); pure Ornith "could not tell which figure it controlled", took the
mother for the rival and swapped which sprite was "me" for an hour (`2026-11-pure-ornith-bench.md`);
with the facts block on, the 9B said "I am at (4,4)", taking the screen cell of its figure as its map
position (`2026-11-game-facts.md`); the eye test had the 9B place its own figure correctly in 0 of 10
frames (`2026-11-sight-first.md`).

### Why

With every fact off, the prompt has four things that could tie presses to a thing on screen: the
picture, the per-turn "screen changed" flag, the action memory line and the memory diffs. None of them
says *where* anything changed. In this room the misidentification is not caused by motion: the seated
figure never moves, and pimlo's figure never moves on screen either (the room scrolls around it). The
model picks the most person-like figure in the part of the room it believes it is in, and nothing in the
prompt contradicts it. Where the view does scroll, "what moved when I pressed" points at the room, not at
pimlo, so a model that reasons from motion would also go wrong; this run gives no evidence either way on
that, because the model does not reason from motion.

### Replay: what helps it find itself

Three overworld prompts that start right after a snapshot (recs 204, 250, 292; the snapshot gives the
game state for the fact), four variants each: unchanged, before_after, press_outcomes, and the existing
`facts_player_marker` fact (block "You in the picture: the figure in grid column 4, row 4, facing
right", read from the snapshot by the plug-in's own probe; snapshot and archived frame identical for
250 and 292, 81 pixels apart for 204). Truth: pimlo at the top right of the visible room for 204 and
250 (the seated figure is in the lower left), bottom left for 292.

| rec | base | before_after | press_outcomes | player marker |
|---|---|---|---|---|
| 204 | "at roughly x=200, y=200" (≈ right) | "bottom-left corner near the TV" (wrong) | "near the bottom left" (wrong) | "roughly x=160, y=240" (near) |
| 250 | "in the middle of the room" (wrong) | "near the top-right area" (right) | "in the bottom-left" (wrong) | **"at grid column 4, row 4 (bottom-left of the stairs). I need to move UP"** (exact) |
| 292 | bottom-left corner (right) | right | right | right |

One sample per cell, so this only shows direction: when told, the model uses the fact verbatim and its
move changes (250: UP×3 instead of base's RIGHT×4 UP×4); press_outcomes did not help
and before_after was mixed. (The table is read by hand. The automatic claim parser in `input_effects_score.py`
gets two of these wrong: it reads 250's marker reply as a "bottom-left" claim because of "(bottom-left
of the stairs)", and 204's before_after reply as "right" although it says "ending up in the bottom-left
corner near the TV".)

## Fixes (generic; none issues inputs or carries game knowledge)

Root causes, ranked by share of the 90 classified player-name turns: (b) miscounted moves 37%, (a)
misread, mostly the cursor, 37% (a quarter of these copy last turn's notebook), with (c) blind batches
making every error cost a whole turn plus a full delete. The two harness bugs act on every turn. (d)
timing: 0%.

| # | Fix | Kind | Expected effect | Files |
|---|---|---|---|---|
| 1 | Make `expect` required in the reply schema, as the brief already says | bug fix (changes the schema for every model) | Every recent-turn line shows the prediction next to "screen changed", so the brief's predict-then-check loop exists for models that skip optional keys (Qwen: 0 of 329). About 20 tokens a reply. | `src/pimlo/slow_brain.py` (`schema`, `reflect_schema` untouched), `tests/test_slow_brain*.py` |
| 2 | Count a press toward the stuck flag's "repeat" trip only when that press left the screen unchanged. Today `bot.py` passes `on_press` only "new screen or named byte changed"; pass it the press's own outcome from `GameLoop.outcome_log` (recorded for press_outcomes since PR #62) | bug fix | Removes the false trips on keyboards, menus and walking (65 of 86 trips on the name screens); fewer false escalations and stuck lines; a press repeated against a wall still trips | `src/pimlo/stuck.py` (`on_press`), `src/pimlo/bot.py` (`_track_progress`), `tests/test_stuck.py` |
| 3 | Thinking on escalated turns only: a run setting that turns reasoning on just for turns that escalate (stuck twice, operator message) | switch, off by default | The replay's one variant that fixed planning (3 of 8 correct letters vs 0; 0 wrong vs 3), at 5× latency, paid only on the turns that are stuck (37 of 163 on the name screens before fix 2; fewer after). The existing `thinking` switch on every turn is the simpler test of the same effect. | `src/pimlo/run_settings.py`, `src/pimlo/slow_brain.py` (reasoning and reply limit per turn), `src/pimlo/admin_static/app.js` |
| 4 | Enforce a press cap per turn in the schema (`maxItems`) and the brief's number, from a run setting (e.g. 3) | switch, off by default | Bounds the blind presses after a first error (median 7 today) to at most 2. The instruction alone was followed 2 of 8 times, so only the schema can make it real. Untested on play: typing gets slower per turn. | `src/pimlo/slow_brain.py` (`schema`, closing text), `src/pimlo/brief.py`, `run_settings.py`, `app.js` |
| 5 | Where each press changed the screen: for each press in the recent turns, the grid cells whose pixels changed over it ("RIGHT: changed column 5–6, row 3"), from the frames the game loop already compares per press | switch, off by default | Gives the per-press feedback (c) that "changed yes/no" lacks: on a keyboard it shows where the cursor went after every press; in a room it shows which region answers direction presses. press_outcomes alone (yes/no) made no difference, so location is the untested part. Fails on scrolling or animated screens (reports most of the screen). | `src/pimlo/runtime.py` (outcome log: add the changed-cell box), `slow_brain.py` (`_turn_line`), `brief.py` sentence, `run_settings.py`, `app.js` |
| 6 | The region that stays put while the view scrolls: after direction presses that scrolled the picture (shift from `motion.py`), name the grid cells whose content did not move with the background ("after your last 5 direction presses the picture scrolled; the region around grid column 4, row 4 did not move") | switch, off by default | The generic stand-in for `facts_player_marker`, which on the replay gave the exact self-location and the direct move where every other variant failed. Needs per-press frames (exist since PR #62) and the phase-correlation shift. Fails: fixed-screen games (no scroll: fall back to the region that changed with every direction press); menus and cut-scenes (no scroll: say nothing); fixed overlays such as a status bar or text box also stay put (exclude cells that never change with or without presses); figures walking alongside. | `src/pimlo/motion.py`, `src/pimlo/runtime.py` or `bot.py` (per-press shift and cell comparison), `slow_brain.py`, `brief.py`, `run_settings.py`, `app.js` |
| 7 | Show each notebook entry's age in turns ("edited 1 turn ago, before your last presses") | switch, off by default | Targets the 9 misreads that copy last turn's state note; small expected effect | `src/pimlo/notebook.py` (render), `slow_brain.py`, `run_settings.py`, `app.js` |

Fixes 3–7 are new aids: under owner rule 6 each needs the owner's approval before it is built. Every
number in a fix-6 or fix-5 line is measured from the frames each turn (the example cell is
illustrative), never a constant, and none names what the region is.

Not recommended from this evidence: before_after for this model (worse on the name screen, mixed on
self-location), a larger screenshot (no better cursor reading), press_outcomes by itself (no
difference: it says whether a press did something, not where).

## 6. Phase 2: the four switches, replayed

Built (all off by default, marked for owner review): `thinking_escalated`, `press_cap`, `press_locations`,
`fixed_region`. With all four off, the system text, user text, schema and request parameters are
byte-identical to before (golden tests, and a reviewer's capture from main and from the branch).

**What each one changes in a real archived prompt** (rec 84, name screen; rec 296, overworld):

- `press_cap`: the brief says "Send up to 3 presses per turn (this run's limit)", the closing says
  "Choose up to 3 button presses", the schema's `maxItems` is 3, and the parser and the early-press
  watcher drop presses past 3. A press with `"repeat"` counts as one item, as the owner's spec says,
  so a capped turn can still run more than 3 button presses.
- `press_locations`: one brief sentence, and every recent press is marked, for example
  `B (changed columns 6–7, row 1), B (no change)` and `UP (changed column 3, rows 2–3)`.
- `fixed_region`: one brief sentence, and the line "After your last 3 turns in which the picture
  scrolled, the grid cells at column 4, row 3 stayed in place while the rest of the picture moved."
- `thinking_escalated`: only the request changes, on escalated turns that are not review turns:
  `enable_thinking` true and a 4,096-token limit, as with `thinking`.

**fixed_region needed a redesign before it could find anything.** The first version compared the
screen before and after each press. On real play the bot sends presses back to back (8 frames held, 4
released), so each window ends mid-step: the picture has scrolled 8–12 of 16 pixels and the walking
figure is mid-animation. In rec 292, 9 of 10 presses scrolled and only 2 found a fixed cell, never the
same one twice. Comparing the screens at the start of consecutive turns works: over recs 292–295 the
fixed cells were (4, 3), (4, 3), no scroll, and (2, 3)/(4, 3)/(4, 4), so the region became column 4,
row 3, which is pimlo's figure. It still needs 3 of the last 5 scrolling turns to agree. Of 7 snapshot
chains, 4 replay the archive exactly (0–121 pixels apart) and 1 of those 4 produced a region; the other
3 diverge from the archive within one turn and cannot be used.

**Replay** on `bt0/qwen3.8-flash-next` (26 requests, one at a time, 40 s apart, live guard on). It
used the 8 name prompts from section 3 (base, press_cap, press_locations; scored by simulating the
presses from the true screen) and 1 overworld prompt (base, fixed_region; read by hand). The phase-1
replies (old schema, `expect` optional) and the live replies are shown for comparison.

| Variant | Name read | Cursor read | Next letter right | Repaired | Typed a wrong letter | Press items / presses per turn | Turns with a first wrong letter | Presses after it (max) |
|---|---|---|---|---|---|---|---|---|
| live (archived) | 7 | 3 | 0 | 4 | 4 | 5.8 / 9.6 | 2 | 23 |
| phase-1 base | 7 | 4 | 0 | 3 (+2 over-deleted) | 3 | 8.6 / 12.8 | 1 | 13 |
| base | 6 | 3 | 1 | 5 | 2 | 6.6 / 8.9 | 1 | 21 |
| press_cap | 7 | 4 | 0 | 3 (+1 over-deleted) | 2 (+1 partial delete counted as wrong) | 2.1 / 3.5 | 0 | – |
| press_locations | 7 | 3 | 0 | 3 (+1 over-deleted) | 4 | 7.0 / 7.0 | 2 | 0 |

- **press_cap stops the blind batches.** No capped reply kept pressing after a wrong letter (base: one
  reply sent 21 presses after it), and presses per turn fell from 8.9 to 3.5. It does not make the
  plan better: the same 2 prompts (96, 100) still typed a wrong letter, now one letter each. The price
  is speed: deleting 4 letters takes two turns instead of one (rec 84 left "c"; the scoring rule
  counts that partial delete as wrong).
- **press_locations: no effect, if anything worse** (4 wrong letters against 2). The marks are
  accurate, and cursor reading did not improve.
- **fixed_region, one prompt:** base: "The stairs are to the right" → RIGHT×3, DOWN×9. With the line:
  "the stairs (the brown object at the bottom left) … to the left and down from the player's current
  position" → LEFT×2, DOWN×6. The exit mat is to the left of pimlo, so the fixed-region reply had the
  right direction and base did not. One sample: direction only.
- **thinking_escalated:** not replayed; phase 1 measured thinking itself (section 3), and the owner has
  `thinking` on for the live run.

Load on the shared server: the first pass stopped itself after 10 requests because the live run's median
turn latency (46.7 s) passed twice its starting value. That was the turn mix, not a slowdown: a
3,200-token turn takes about 52 s. Live throughput was 51–63 tokens/s before the replay and 44–63 during
it, with no failed turns. The guard now compares tokens per second (pause below 0.6× the value at start:
57.7 and 53.0 tokens/s) and never paused in the remaining 16 requests.

## Commands

Copies (read-only on apple):

    rsync -a --exclude frame.bin --exclude audio.bin apple:.local/share/pimlo/runs/qwen3-8-flash-next-20261112-120814/ $S/run/
    rsync -a apple:/Volumes/Data/pimlo/history/qwen3-8-flash-next-20261112-120814/ $S/hist/

Episode analysis (hyperion):

    uv run python docs/measurements/input_effects.py glyphs --hist $S/hist
    uv run python docs/measurements/input_effects.py selftest --hist $S/hist
    uv run python docs/measurements/input_effects.py keys --snapshot $S/run/snapshot-1794503931.state
    uv run python docs/measurements/input_effects.py episode --hist $S/hist --out $S/episode.jsonl
    uv run python docs/measurements/input_effects_self.py --hist $S/hist --from 183 --out $S/self.jsonl

Replay (cases built on hyperion, sent from apple, one at a time, 20 s apart, live-run guard on):

    uv run python docs/measurements/input_effects_replay.py build --hist $S/hist --events $S/run/events.jsonl \
        --name-recs 84,88,92,96,100,104,110,116 \
        --world 204:$S/run/snapshot-1794504831.state,250:$S/run/snapshot-1794505131.state,292:$S/run/snapshot-1794505431.state \
        --out $S/cases.jsonl
    uv run python docs/measurements/input_effects_replay.py check --cases $S/cases.jsonl
    # on apple, in a temp folder holding input_effects_call.py and cases.jsonl (standard library only):
    uv run --no-project --python 3.12 python input_effects_call.py --cases cases.jsonl --log replies.jsonl \
        --gap 20 --max-calls 60 --live-events ~/.local/share/pimlo/runs/qwen3-8-flash-next-20261112-120814/events.jsonl
    uv run python docs/measurements/input_effects_score.py --hist $S/hist --replies $S/replies.jsonl --out $S/scores.jsonl

Phase 2 (switch replay; on apple the call script also takes `--selftest`):

    uv run python docs/measurements/input_effects_replay.py build2 --hist $S/hist --events $S/run/events.jsonl \
        --name-recs 84,88,92,96,100,104,110,116 --chain-snapshot $S/run/snapshot-1794503931.state --chain-rec 76 \
        --world-snapshots $S/run/snapshot-17945{04831,05131,05431,05731}.state ... --max-world 3 --out $S/r2/cases.jsonl --render $S/r2/render
    uv run --no-project --python 3.12 python input_effects_call.py --cases r2/cases.jsonl --log r2/replies.jsonl \
        --gap 40 --max-calls 24 --live-events ~/.local/share/pimlo/runs/qwen3-8-flash-next-20261112-120814/events.jsonl
    uv run python docs/measurements/input_effects_score.py score2 --hist $S/hist --replies $S/r2/replies.jsonl \
        --phase1 $S/replies.jsonl --replies2 $S/r2/world_replies.jsonl --out $S/r2/scores2.jsonl

`$S` is any scratch folder. The credential is read on apple from `~/.config/pimlo/secrets.env` by the
call script and is never printed or stored; the cases hold no credential.
