# Forced exploration: does one untried tap get a weak model out of a trap? (2026-11-10)

## 1. Question

Weak models stayed for a long time in menu and dialogue traps although the turn prompt listed
buttons they had not pressed on that screen. Two examples:

- control (goal "Select badge #2"): the longest stay ran 130 turns on one screen.
- ARM3: about an hour in an options menu (the run's stays were 168 and 141 turns). On the intro
  dialogue the prompt listed A, B, START, LEFT and RIGHT as untried.

Would the harness pressing one untried button help, and after how many turns on one screen (K)?

## 2. Data

Four runs, copied read-only on 2026-11-10 from the night-bench scratch data and from apple's live
run. The run id gives the start time.

| Run (folder name) | Source | Run start | Turns with frames | Saved states |
|---|---|---|---|---|
| control | night bench CONTROL, `first-run-20261110-003012` (affordances off) | 2026-11-10 | 1,866 | 3 |
| treatment | night bench TREATMENT, `first-run-20261110-024112` (affordances on) | 2026-11-10 | 2,086 | 6 |
| ARM3 | night bench, `first-run-20261110-044240` | 2026-11-10 | 1,065 | 3 |
| live | apple's live run, `first-run-20261109-070832` | 2026-11-09 | 761 | 3 |

The live run's frames come from its history archive, which starts at 04 UTC on 2026-11-10.

Total: 5,778 turns with frames (control 1,866, treatment 2,086, ARM3 1,065, live 761).

Terms used below:

- **Screen key**: the turn's screen fingerprint (a 64-bit picture hash), matched to earlier
  screens within 4 bits, as in `screens.nearest`.
- **Stay**: consecutive turns with the same screen key. **Dwell** is the turn's place in its stay
  (1 is the first turn).
- **Untried**: a button not pressed at any time on that screen so far in the run.
- **Pressed alone**: the turn's presses used exactly one distinct button.
- **Trip at K**: a turn at dwell K, 2K, 3K and so on.

## 3. Results

Numbers come from `docs/measurements/forced_exploration.py` (commands in section 6).

### (a) Bot compliance: did the bot itself press an untried button on a trip turn?

| Run | Trips at K=4 | Bot pressed an untried button | Share | Trips at K=8 | Bot pressed an untried button | Share |
|---|---|---|---|---|---|---|
| control | 212 | 29 | 14% | 68 | 6 | 9% |
| treatment | 142 | 26 | 18% | 52 | 6 | 12% |
| ARM3 | 92 | 4 | 4% | 40 | 1 | 3% |
| live | 120 | 2 | 2% | 45 | 0 | 0% |
| all | 566 | 61 | 11% | 205 | 13 | 6% |

The bot rarely used an untried button on its own. The share ranges from 2% to 18% by run at K=4.

### (b) First-ever press vs repeat-only presses, at dwell >= 4

"Left the screen" means the next turn showed a different screen.

| Run | First-ever press of an untried button: left | Its first press pressed alone: left | Only repeats (no untried button): left |
|---|---|---|---|
| control | 36/70 (51%) | 22/53 (42%) | 77/911 (8%) |
| treatment | 33/77 (43%) | 21/65 (32%) | 69/915 (8%) |
| ARM3 | 13/19 (68%) | 7/25 (28%) | 16/885 (2%) |
| live | 4/7 (57%) | 2/6 (33%) | 51/393 (13%) |

Turns that press an untried button leave the screen more often than repeat turns. The counts are
small in ARM3 and live.

### (c) Longest stays and how they ended (K=4 listing)

The "ended by" column is the last turn's presses, which led to the next screen.

| Run | Turns | Goal (first 60 characters) | Most presses in the stay | Ended by |
|---|---|---|---|---|
| control | 130 | Select badge #2 | A 94, SELECT 35, DOWN 30, B 28 | UP, RIGHT, UP |
| control | 59 | Select badge #2 | DOWN 35, UP 16, A 13, SELECT 7 | A |
| control | 53 | Select badge #2 | UP 30, DOWN 22, SELECT 4 | A |
| control | 40 | Find a way to interact with or select something near the TV | SELECT 18, RIGHT 14, DOWN 13 | START |
| control | 35 | Select badge #2 | UP 34 | UP, START |
| treatment | 137 | (none) | SELECT 103, DOWN 84 | A |
| treatment | 123 | Locate and interact with stairs or an exit to advance game progress | RIGHT 87, DOWN 60, LEFT 37 | UP |
| treatment | 53 | (none) | SELECT 41, DOWN 24 | A |
| treatment | 42 | (none) | LEFT 23, A 12, DOWN 9 | DOWN, RIGHT |
| treatment | 37 | (none) | SELECT 23, DOWN 24 | A |
| ARM3 | 168 | Explore menu options: change settings, exit | SELECT 119, UP 41, DOWN 35, LEFT 28 | A |
| ARM3 | 141 | Confirm selection in the menu. | RIGHT 63, UP 59, SELECT 45, DOWN 34 | START |
| ARM3 | 125 | (none) | RIGHT 92, UP 87, DOWN 10 | B |
| ARM3 | 74 | Navigate through menu options systematically using UP/DOWN | SELECT 46, DOWN 42, UP 26 | A |
| ARM3 | 59 | Find out how to navigate and select in this menu. | SELECT 45, UP 38, DOWN 10 | A |
| live | 43 | Talk to NPCs properly, then leave town to find exits. | A 40, RIGHT 37 | UP, A |
| live | 24 | Talk to NPCs properly, then leave town to find exits. | A 22, RIGHT 19 | UP, LEFT, A |
| live | 23 | Talk to NPCs properly, then leave town to find exits. | A 21, RIGHT 18 | UP, LEFT, A |
| live | 23 | Talk to NPCs properly, then leave town to find exits. | A 18, RIGHT 21 | UP, LEFT |
| live | 21 | Talk to NPCs properly, then leave town to find exits. | A 17, RIGHT 14 | UP |

In control, the goal "Select badge #2" was set on 1,132 turns, and SELECT was pressed on 223 of
them (68 of those turns pressed SELECT alone).

### (d) Forced-tap rules, offline (variants, K=4)

Each rule taps one button at dwell K, 2K and so on. "Clean-exit stays" are stays whose last
turn pressed one button, and whose exit that button was. "Turns saved" is a proxy (see section 5).
Totals over the four runs.

```
##### K=4
V5 least pressed alone this stay stays>=K 300 taps  945 (no candidate   0) | clean-exit stays 126, harness tapped the exit button earlier in  59 | turns saved (proxy) 1456
V1 untried-ever(any press)       stays>=K 300 taps  267 (no candidate 678) | clean-exit stays 126, harness tapped the exit button earlier in  26 | turns saved (proxy) 614
V2 untried-ever(alone)           stays>=K 300 taps  306 (no candidate 639) | clean-exit stays 126, harness tapped the exit button earlier in  28 | turns saved (proxy) 665
V3 not pressed this stay         stays>=K 300 taps  632 (no candidate 313) | clean-exit stays 126, harness tapped the exit button earlier in  57 | turns saved (proxy) 1389
V4 not pressed alone this stay   stays>=K 300 taps  663 (no candidate 282) | clean-exit stays 126, harness tapped the exit button earlier in  58 | turns saved (proxy) 1393
```

V3 and V4 (per stay) find about twice the exits of V1 and V2 (ever pressed): 57 and 58 exits
against 26 and 28, and about 1,390 turns saved against 614 and 665. The reason is dilution. V1 and
V2 count a button as tried if it was ever pressed on that screen, in any earlier stay, or inside
a combination. So at K=4 V1 finds no candidate on 678 of the 945 tap points, and V2 on 639. V3
and V4 ask only about this stay, so there is almost always a candidate (313 and 282 no-candidate
points). V5 (least pressed alone this stay) taps most often and saves the most turns in the proxy
(1,456), but the proxy does not count the cost of extra taps.

### (e) Emulator taps from saved states

Each saved state was restored in the emulator. Each button was tapped (held 8 frames, then 30
settle frames) and compared with the same frames without a press. Outcomes: `-` no change,
`changed` pixels changed but the screen is the same, `OTHER` a different screen. "Same" is
whether the state's own screen matches the screen recorded for its nearest turn.

| Run | State | Turn | Dwell | Same | Untried | A | B | SELECT | START | UP | DOWN | LEFT | RIGHT |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| control | 1794295552 | 1783 | 4 | no | RIGHT | - | - | - | OTHER | OTHER | OTHER | OTHER | OTHER |
| control | 1794295852 | 1856 | 1 | no | B, SELECT | - | - | - | OTHER | - | changed | OTHER | changed |
| control | 1794295888 | 1866 | 3 | yes | (none) | - | - | - | OTHER | - | changed | OTHER | changed |
| treatment | 1794303155 | 1946 | 17 | no | (none) | OTHER | OTHER | - | - | - | - | - | - |
| treatment | 1794303412 | 2005 | 76 | yes | (none) | - | - | - | OTHER | changed | - | changed | changed |
| treatment | 1794303455 | 2014 | 85 | no | (none) | OTHER | OTHER | - | - | - | - | - | - |
| treatment | 1794303712 | 2082 | 27 | yes | (none) | - | - | - | OTHER | changed | - | changed | changed |
| treatment | 1794303736 | 2086 | 31 | yes | (none) | - | - | - | OTHER | changed | - | changed | changed |
| treatment | 1794303755 | 2086 | 31 | no | (none) | - | - | - | OTHER | changed | OTHER | OTHER | - |
| ARM3 | 1794307101 | 871 | 3 | yes | A, B, START, LEFT, RIGHT | OTHER | OTHER | - | - | - | - | - | - |
| ARM3 | 1794307401 | 961 | 25 | yes | A, B, START, LEFT, RIGHT | OTHER | OTHER | - | - | - | - | - | - |
| ARM3 | 1794307701 | 1054 | 3 | yes | SELECT, START, LEFT, RIGHT | - | - | - | OTHER | OTHER | OTHER | changed | OTHER |
| live | 1794307055 | 14197 | 3 | yes | START | - | - | - | OTHER | changed | OTHER | OTHER | - |
| live | 1794307355 | 14197 | 3 | yes | START | - | - | - | OTHER | changed | OTHER | OTHER | - |
| live | 1794307655 | 14197 | 3 | yes | START | - | - | - | OTHER | changed | OTHER | OTHER | - |

Two cases:

- **ARM3 intro dialogue** (states 1794307101 and 1794307401): one A or B tap moved the game to a
  different screen, and no other button did. Both states list A, B, START, LEFT and RIGHT as
  untried. The forced tap picks by press count, not by what works, so it would press one of the
  untried buttons, and A or B is among them. In the run, turn 868 (dwell 74, goal "Progress past
  the dialogue box.") pressed A, and the stay ended on the next turn. The owner's note mentions a
  DOWN press on this dialogue. The trace has DOWN only at turn 869, after the screen had changed.
- **Treatment stairs** (states 1794303412, 1794303712, 1794303736): A, B and SELECT did nothing,
  and START moved to a different screen. Only UP, LEFT and RIGHT changed pixels. A single tap
  therefore gave no clear way out of this trap. The other three treatment states do not match their recorded
  screen (see section 5). In those, A and B also moved to a different screen, so "A, B and SELECT
  do nothing" holds for 3 of the 6 treatment states.

### (f) Risk: flagged taps in the final rule

The final rule (section 4) was simulated on each run's real turns. Each simulated tap was flagged
when its turn's thought matched a question or choice keyword (regex in the script; a keyword
proxy, see section 5).

| Run | Taps | Flagged | Share | A taps (flagged) | B taps (flagged) |
|---|---|---|---|---|---|
| control | 237 | 71 | 30% | 61 (26) | 56 (14) |
| treatment | 216 | 77 | 36% | 79 (24) | 57 (22) |
| ARM3 | 93 | 65 | 70% | 25 (20) | 20 (16) |
| live | 117 | 14 | 12% | 5 (3) | 51 (6) |
| all | 663 | 227 | 34% | 170 (73) | 184 (58) |

By button, flagged taps over all runs: A 73, B 58, START 32, LEFT 18, SELECT 15, RIGHT 15, UP 11,
DOWN 5. ARM3 is the high case: 70% of its taps were flagged, mostly on menu text that contains
the word "option" or a choice (in the examples read). So a blind tap in a menu may land in a question. The keyword list
cannot separate that from a real dialogue question.

A strict proxy was run on the same simulated taps (`risk_taps` in `forced_exploration.py`), using
the regex `yes/no|\byes\b|\bno\b\s*(option|choice)|question|asks?\b|choice|choose|\bname\b|naming`
(case-insensitive). It flagged 15 of the 663 taps. Reading the 15 flagged thoughts one by one found
2 A taps on a name-choice list: treatment turn 140 and ARM3 turn 1022. Each would have picked a name
the model had not chosen, and the name would have stood.

## 4. Decision

From the owner's coordinator, 2026-11-10, with the measured numbers filled in:

- Build the forced tap behind run setting `forced_explore` (default off, owner review). K=4: at
  every 4th turn of a stay, tap a button not pressed alone during this stay, choosing the one
  pressed least in this stay (ties in the order A, B, SELECT, START, UP, DOWN, LEFT, RIGHT), until
  every button has been pressed alone in that stay.
- Build the button-labels brief sentence behind run setting `button_labels_note` (default off).
- Count only presses alone in the affordance untried list (always on; a correctness fix).
- Not built: a prompt requirement to press an untried button. The bot itself pressed one on 2% to
  18% of K=4 trip turns (11% over the four runs), so a prompt rule would rarely be followed.

The untried-list fix (presses counted alone) is always on, and the RISK in section 3(f) is restated
in AGENTS.md (Gotchas, Forced exploration) and in the PR, so the owner decides on the forced tap
with the risk in view.

## 5. Limits

- **Turns saved is an optimistic proxy.** It assumes the state at the forced tap equals the state
  at the real exit. A clean exit needs a last turn with exactly one button, so exits by a
  combination press are not counted.
- **Saved states cover only the end of each run.** The first saved state was 5.6 minutes before
  the end of control, 9.7 of treatment, 10.6 of ARM3 and 10.0 of live. So the emulator results
  come from the last 6 to 11 minutes, not from the whole stay.
- **Five of 15 saved states do not match their recorded turn's screen** (control 1794295552 and
  1794295852; treatment 1794303155, 1794303455 and 1794303755). For those, the taps are still
  valid for that state, but the link to the turn's dwell and untried list is weaker.
- **The risk flags are a keyword proxy.** "confirm" also matches "confirmed", and "option"
  matches menu text such as "OPTION". Flagged counts are not a measure of real questions.
- **Repeat-count labels.** In ARM3, 47 of 1,775 press labels have a count suffix such as "UP x8".
  `pressed_buttons` reads that as one button named "UP x8", so those presses do not count as UP
  in the untried or pressed-alone sets. The effect is confined to ARM3. The scripts keep this
  behaviour unchanged, and it should be fixed in the product code before the untried list is
  judged.
- **The tap shares a turn with the bot's presses.** The affordance memory records them together, so a turn with a tap is keyed "UP then B", not "UP", and it gives no on-its-own evidence for UP. A failed or discarded turn still uses up its slot: turn 4 failing means the next tap is at turn 8.
- **Risk versus variant V4.** The risk simulation counts each tap as a press (the owner's rule),
  while the variants script does not. Both give 663 taps at K=4; their tie-breaks can differ, which
  was not checked.

## 6. Rerun

```
uv run python docs/measurements/forced_exploration.py stays /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/control /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/treatment /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/ARM3 /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/live
uv run python docs/measurements/forced_exploration.py variants /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/control /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/treatment /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/ARM3 /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/live
uv run python docs/measurements/forced_exploration.py taps /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/control /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/treatment /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/ARM3 /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/live
uv run python docs/measurements/forced_exploration.py risk /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/control /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/treatment /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/ARM3 /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-forced-exploration/db158038-68b3-48a2-b66c-749ae2422c0b/scratchpad/runs/live
```

`taps` needs the ROM at `~/.local/share/pimlo/roms/pokemon_red.gb`. Add `--png DIR` to save the
tapped frames. Each run folder must hold `events.jsonl`, `history/` and the `snapshot-*.state` files.
