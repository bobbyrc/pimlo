# Press outcomes A/B: Phantasy Star II, 2 hours from power-on, run setting `press_outcomes` off vs on

## Result

**No visible effect on how far the bot got.** The bot reads the marks and quotes them in menus and
dialogues, but it still credits the wrong press in the cases the aid was built for. One run per arm, so
differences smaller than a whole stall (10–20 minutes) are noise.

- **Same place by 2:00.** Both runs ended in the first town with similar screen counts: 151 first-seen
  screens without marks (A) and 143 with them (B). Stuck trips
  50.5/h vs 53.0/h, escalations 22/h vs 20/h. Both spent the last half hour circling one town square.
- **B reached things earlier, with nothing pointing to the marks.** B left the name screen at 0:20:04 (A
  0:29:30) and entered a building at 0:26:43 (A never in 2:00). B's name-screen escape was the same
  try-the-untried-button search A used, ending on C. B named the hero "V"; A named it "LM". B's first building was one UP press
  from where the intro cutscene left the hero. The building then cost B 21 minutes in a YES/NO dialogue
  (0:27–0:48), so B had 64 first-seen screens at 1:00 against A's 107.
- **The marks carry information here.** 67% of 2,795 presses were marked "changed" and 33% "no change".
  They are informative in the stretches that were mostly menus and dialogues: 27–49% "changed" from
  0:20 to 0:40. They are weak while walking in town: 95% "changed" from 1:10 to 1:20, probably because
  townspeople keep moving. The buttons this game mostly ignores
  were marked "no change" most of the time (X 24%, Z 27%, Y 29%, MODE 37% "changed").
- **The bot picks up their wording, mostly in hour 1.** 54 thoughts in B say "no change" or quote a mark
  (48 in hour 1, 6 in hour 2), against 12 in A. The model says "no change" on its own too, so this
  measures the phrase, not proof of use. Four quote the mark text itself, e.g. "LEFT and B both did nothing
  (no change)" (0:30:38).
- **Wrong-press credit still happens.** The heuristic found 17 thoughts in B that credit a press its own
  mark said changed nothing. On hand check about 6 are real. At 0:20:14, B credited A for leaving the
  name screen while C, marked "changed", had done it: the same mistake A made at 0:29:30. From 0:43:00 to
  0:44:57 it said "the dialog has advanced to a new line" on turn after turn whose A press was marked
  "(no change)".
- **Costs nothing measurable.** Ornith prompts are about 380 tokens longer (median 4759 vs 4381 up to
  2:00). Ornith
  latency was 3.5 s vs 3.4 s (median), with 0 failed turns, timeouts, cut-offs or fatals in either run.

**Verdict: no visible effect on play.** The marks reach the model and it quotes them, but it does not
reliably act on them (the wrong-press credits below), and the run does not show them changing what the
bot does next often enough to matter. Keep it off by default and measure it
again on a game or stretch with more menus. One pair of runs cannot show an effect smaller than the
run-to-run spread. Nothing ties B's earlier milestones to the marks: the name screen fell to the same
untried-button search, and the first building was one press from where a cutscene left the hero.

## Setup

| Item | A (baseline) | B (press outcomes on) |
|---|---|---|
| Run id | `ps2-ornith-qwen-2h-bench-20261111-010348` | `ps2-press-outcomes-2h-be-20261111-041725` |
| Write-up | `2026-11-ps2-bench.md` | this file |
| Start (local) | 01:04:22 | 04:18:01 (first turn 04:18:02) |
| Code | main 14a0a30 | main 33be8f3 |
| Settings | defaults (no `settings.json`) | `{"press_outcomes": true}`, everything else default |
| Models | Ornith slow, qwen3.8-27b escalation, both loaded by pimlo; no reloads | same |
| Game | `PhantasyStarII-Genesis-v0` from power-on, no plug-in, facts off | same |
| Operator | no messages | no messages |

The only code between 14a0a30 and 33be8f3 is PR #60 and PR #62. PR #60 changes how admin commands are
handled while pimlo shuts down (no admin commands were sent in either run). PR #62 is the aid itself:
with `press_outcomes` on, each press in the recent-turn lines of the prompt is followed by "(changed)" or
"(no change)", and the brief gains one sentence explaining the marks. 1496 of 1497 archived B prompts
carry the marks (the first turn has no previous presses).

## A vs B

| Metric | A 0–1:00 | B 0–1:00 | A 0–2:00 | B 0–2:00 |
|---|---|---|---|---|
| Turns (Ornith / Qwen) | 758 (740 / 18) | 783 (762 / 21) | 1506 (1462 / 44) | 1496 (1456 / 40) |
| First-seen screens | 107 | 64 | 151 | 143 |
| Stuck/h (unchanged / repeat / goal) | 42 (41 / 1 / 0) | 50 (40 / 10 / 0) | 50.5 (46 / 4.5 / 0) | 53.0 (46 / 7 / 0) |
| Escalations | 18 | 21 | 44 (22/h) | 40 (20/h) |
| Ornith latency median / p90 / max | 3.4 / 5.2 / 15.4 s | 3.2 / 4.8 / 9.8 s | 3.4 / 5.3 / 15.4 s | 3.5 / 5.4 / 9.8 s |
| Qwen latency median / p90 / max | 17.5 / 23.9 / 30.4 s | 17.5 / 21.7 / 22.8 s | 17.7 / 23.6 / 30.4 s | 18.9 / 21.9 / 25.7 s |
| Ornith ttft median / p90 | 1.5 / 2.2 s | 1.4 / 1.9 s | 1.5 / 2.3 s | 1.5 / 2.4 s |
| Failed / timeouts / cut-offs / fatals | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Notebook add / edit / vote / goal | 50 / 134 / 64 / 31 | 42 / 84 / 32 / 30 | 80 / 241 / 142 / 65 | 90 / 234 / 104 / 68 |
| Down / up votes | 50 / 14 | 21 / 11 | 111 / 31 | 81 / 23 |
| Memory reads | 2 | 7 | 3 | 7 |
| Near-copy thoughts | 1.2% | 3.2% | 1.5% | 2.5% |
| "nothing unusual" thoughts | 65 | 13 | 201 | 85 |
| Box-will-not-close thoughts | 33 | 9 | 122 | 73 |
| "untried / untested" thoughts | 85 | 120 | 189 | 190 |
| "enter" or "door" substring (also matches center, entrance) | 213 | 60 | 401 | 392 |
| Thoughts saying "no change" or quoting a mark | 3 | 48 | 12 | 54 |
| ... quoting "(changed)" / "(no change)" literally | 0 | 3 | 0 | 4 |
| Credit claims (heuristic): all / to last turn's press / to an older press | 49 / 27 / 22 | 90 / 41 / 49 | 93 / 47 / 46 | 125 / 60 / 65 |
| ... to a press its own mark says did nothing | n/a | 14 (about 5 real) | n/a | 17 (about 6 real) |
| Presses marked "changed" | n/a | 56% of 1210 | n/a | 67% of 2795 |

First-seen screens per 10 minutes. A: 10, 0, 7, 22, 26, 42, 13, 14, 6, 1, 2, 8. B: 11, 0, 27, 0, 1, 25,
18, 21, 30, 1, 1, 8.

## How far it got

| | A | B |
|---|---|---|
| Name screen passed | 0:29:30, name "LM" (escaped with C then Y) | 0:20:04, name "V" (escaped with C on END) |
| Intro cutscenes | 0:29:30–0:31:08 | 0:20:05–0:20:45 |
| First town | 0:31:55 | 0:20:50 |
| Commander's briefing | in the intro | 0:24:47, after 4 minutes in town |
| First building entered | never walked through a door (opened the weapon shop's menu by talking at its counter, 0:33:55) | 0:26:43: one UP press into the house the hero stood in front of after a cutscene |
| Stuck inside it | — | 0:27–0:48:52 on the house's companion YES/NO dialogue |
| Party menu (ITEM / STATE / TECH / STRNG / EQP) | 1:20:44 | 1:03:59 |
| Second building | — | 1:15:05: a building where it saved the game ("put your memories and experiences into storage?"), out at 1:15:51 |
| 1:30–2:00 | circling one town square | circling one town square, trying to walk into a red building's doorway |

![B's first-seen screens](2026-11-press-outcomes-bench-contact.png)

48 of B's 145 archived first-seen screens, evenly spaced; the last tile is from just after 2:00. A's
sheet is `2026-11-ps2-bench-contact.png`. Times come from the frames and the thoughts.

Saving the game in a save building is normal play, not a rewind: pimlo never loads it (owner rule 5).

## What the marks did

### How informative they are

| Window | Presses | "changed" |
|---|---|---|
| 0:00–0:20 (title, menu, name screen) | 418 | 69% |
| 0:20–0:40 (cutscenes, house dialogue) | 353 | 39% |
| 0:40–1:00 (dialogue, then town) | 439 | 58% |
| 1:00–1:30 (town, new streets) | 848 | 83% |
| 1:30–2:00 (one town square) | 737 | 67% |

Per 10 minutes: 68, 70, 49, 27, 49, 64, 67, 95, 86, 59, 75, 68%. 490 of 1496 turns (33%) had every press
marked "no change", 43% in hour 1 and 22% in hour 2. A mark is informative where it can be "no change":
on menus, in dialogues, and for buttons the game ignores. While walking in town it is almost always
"changed", probably because townspeople move even when the hero walks into a wall. Counts include
"wait" entries (45 of the 2,795, 42% "changed").

By button (a combined press such as LEFT+UP counts its one mark for each button): directions 69–78% "changed", A 59%, B 82%, START 51%, C 68%, and X, Y, Z, MODE 24–37%.

**Do the marks match the turn-level signal?** For turns with exactly one press, the mark agreed with the
next turn's "screen changed" flag in 775 of 909 cases (85%). 89 presses were marked "no change" while
the next screenshot had changed. That fits the brief's caveat (an effect that shows after the press's
window) or a townsperson moving during the 0.5 s settle. 45 were marked "changed" while the next screenshot was
identical to the last one (the screen changed and came back, e.g. a blinking cursor).

### Whether the bot used them

Thoughts that say "no change" or "(changed)": 54 in B, 12 in A. 50 of B's 54 are the plain words
"no change", which the model also uses on its own (A: "my last UP press resulted in no change"), so the
fourfold rise suggests, but does not prove, that the marks set the wording. Examples, mostly in menus
and dialogues:

> 0:30:38 "Still stuck in the roster menu; LEFT and B both did nothing (no change), so I need to find how
> to exit or navigate this menu."

> 0:30:48 "The menu has three options with the marker on SEE STRNGTH at top. DOWN didn't move it (no
> change). Let me try UP"

> 1:52:05 "Let me try interacting with NPCs more carefully since B alone did something (changed)."

> 1:37:18 (Qwen) "movement presses show 'no change' but the character is clearly at bottom-left. The game
> may be ignoring my inputs due to timing or a state issue."

Use fell from 48 such thoughts in hour 1 to 6 in hour 2, when B was mostly walking in town and 76% of
marks said "changed".

### Wrong-press credit

The heuristic looks for a thought that says a named button did something ("pressing START confirmed",
"from pressing MODE", "A worked"), then checks the marks of the previous turn's presses. It is noisy.
Of the 17 hits in B where the credited button's press was marked "no change", about 6 are real. The rest are plans
(0:01:09 "I need to press A while NEW GAME is selected", 1:15:39), general history (seven thoughts at
0:37:00–0:37:59, "A has worked intermittently (~4/37)"), or agree with the mark (0:31:51 and 1:39:49,
"START changed something ... but returned to same screen").
The real ones:

| Play | Previous presses (marks) | Thought |
|---|---|---|
| 0:15:09 | RIGHT (changed), A (no change) | "pressing RIGHT then A moved the cursor and added content" |
| 0:21:32 | RIGHT (no change) | "suggesting RIGHT moved me there" |
| 0:43:03, 0:44:12, 0:44:57 | A (no change) each time | "my presses are progressing the conversation", "the previous A press worked after all", "my repeated A presses are eventually progressing", on a dialogue line that had not changed |
| 1:04:11 | START (no change) | "START opened a menu overlay" (the menu may have opened late, after the mark's window) |

The heuristic also misses some. At 0:20:14 B wrote "my earlier A presses successfully advanced from the
menu through name entry into gameplay". C (0:20:00, marked "changed") had left the name screen, and the
A at 0:20:04 was pressed on the next menu. This is the mistake A made at the same point ("pressing START
confirmed my name", 0:29:30), with the mark that says otherwise in the prompt.

A's run has no marks, so its count of claims that credit a "no change" press is not available.
Credit to a button the previous turn did not press is common in both runs (46 in A, 65 in B). Hand
samples of 10 found about 3 real misattributions in each ("my last turn's A press changed memory", when
the last press was UP; A at 0:29:33, 1:33:23 and 1:43:20, B at 0:57:03 and 1:12:33). The rest are
general claims about earlier turns.

### The text-box loop

A's loop was the search box ("There seems to be nothing unusual here"), which the same button closes and
reopens: 201 thoughts. B has 85, and 73 against A's 122 for "the box will not close". B also spent less
time in town: about 75 minutes against A's 88 (from the milestone table: A 0:31:55–2:00 less the
shop; B 0:20:50–0:24:47, 0:26:19–0:26:43 and 0:48:52–2:00 less the save building). Per town hour that is about 68 against 137 "nothing
unusual" thoughts. B is still in the loop at the end ("still stuck at the building entrance with the
'There seems to be not' dialogue box blocking entry despite many A presses", 1:17).

B's own loop was the house dialogue at 0:27–0:48. 51 thoughts say A works "intermittently" (A's run: 0),
and several claim progress on a line the marks show did not change (see the table above). The marks did
not break this loop. It ended at 0:48:52.

### Other differences

- **Repeat stuck trips:** 14 in B against 9 in A, 10 of them in hour 1, while B pressed A on the house
  dialogue over and over. Unchanged trips were the same (92 and 92).
- **Notebook:** similar activity (add 90 vs 80, edit 234 vs 241). Fewer votes in B (104 vs 142, down 81 vs 111).
- **Memory reads:** 7 vs 3; all of B's were in hour 1.
- **Near-copy thoughts:** 2.5% vs 1.5%, from the long stretches of "same dialogue, press A".

## Caveats

- One run per arm. The two runs diverged at the name screen (0:20 vs 0:29), and the rest of each run
  depends on where that left the hero. No analysis here separates the marks from chance for the
  milestone differences.
- The first-seen-screens count rewards scrolling, so it says little about progress in town.
- Phrase counts and the credit heuristic are regex searches over thoughts. Their precision is stated
  above where it was checked by hand.
- B's prompts are about 380 tokens longer. Latency did not move.

## Rerun

```sh
D=/tmp/pob   # any scratch dir; the last command rewrites the committed contact sheet
for X in A:ps2-ornith-qwen-2h-bench-20261111-010348 B:ps2-press-outcomes-2h-be-20261111-041725; do
  N=${X%%:*}; RUN=${X#*:}
  rsync -a apple:.local/share/pimlo/runs/$RUN/ $D/$N/run/ --exclude frame.bin --exclude audio.bin
  rsync -a --delete apple:/Volumes/Data/pimlo/history/$RUN/ $D/$N/hist/
  for U in 3600 7200; do
    uv run python docs/measurements/pure_bench.py $D/$N/run --until-play $U --history $D/$N/hist/turns-*
    uv run python docs/measurements/press_outcomes_bench.py $D/$N/run --until-play $U --history $D/$N/hist/turns-*
  done
done
uv run python docs/measurements/ps2_bench.py $D/B/run --history $D/B/hist/turns-* \
    --contact docs/measurements/2026-11-press-outcomes-bench-contact.png --max-tiles 48 --cols 6
```

`press_outcomes_bench.py` (selftest: `--selftest`) pairs each turn's marks (the `press_outcomes` list on
the next `turn_start`) with that turn's presses. It reports the share marked "changed" per hour, per 10
minutes and per button. It also cross-tabulates single-press marks against the next turn's `screen_changed`, counts phrases, and classifies credit claims. `ps2_bench.py`
has no play-time cut. Its per-10-minute screen list runs past 2:00 (A's run kept playing for hours), so
only the first 12 buckets are used. Phrase patterns (case-insensitive): `nothing unusual`; box will not
close `(won't|will not|doesn't|does not|didn't|did not|can't|cannot)\s+(close|dismiss|go away|disappear)|still
(open|says|showing|displayed|there)|close (this|the) (box|dialog|dialogue|text)`; `untried|haven't
tried|not tried|untested`; `enter|door`; mark references `\(changed\)|\(no change\)|\bno change\b|\bmarked\b|\bmarks?\b`;
`intermittent` (counted separately with grep). Using `rsync --delete` for the history matters: a copy
taken mid-run keeps an uncompressed hour file next to its later `.gz`, which double-counts that hour.
