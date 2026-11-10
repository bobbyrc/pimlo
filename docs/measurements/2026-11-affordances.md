# Per-screen action memory (affordances)

The bot knows whether the current screen is new or has been seen N times, but not what each
press did on that screen. So a weak model repeats presses that did nothing there, and it skips
presses it never tried there. The proposed aid is a per-run record keyed by screen fingerprint
(a short number computed from the picture), with one line in the turn prompt per turn that
reports, counts only, what each press set led to on this screen.

Status: Phase 2 wires it in. The bot records every turn (whatever the switch says). The prompt
shows the line when the per-run switch `affordances` is on (default on; admin page switch
"Button effects"), and the brief documents the line. The owner approved the aid on 2026-11-09
under the overnight mandate. Built on the memory-toggle branch (PR #25), so it merges after it.

## Data

Two runs, copied read-only from apple on 2026-11-10:

- `first-run-20261109-070832`: 251 of its 13,688 turns had an archived frame. The per-turn
  archive started in the hour 04 UTC on 2026-11-10, so only turns from then on are covered.
- `night-1-baseline-20261109-235434`: 42 of 43 turns.

A frame is the exact picture the turn's fingerprint is taken from.

Caveat: this is one hour of one run, mostly spent inside a few rooms. The sample is small.

## Evidence

Numbers come from `docs/measurements/affordances_sim.py` (rerun steps below).

**Is "this screen" stable?** In the first run, the 251 turns fall into 24 screens. Two
fingerprints within 4 bits of each other count as one screen, as in `screens.py`.

Between consecutive turns (248 pairs), the fingerprint stayed within 4 bits 148 times. Of those
148, the pixels still differed in 56 (a sprite moved, a cursor or text changed) and were
identical in 92.

So a fingerprint means "this place or view". "Nothing changed" must come from the exact pixel
hash, not the fingerprint. Otherwise it would mislead 38% of the time (56 of 148). When the view
scrolls, each step is a new screen. On a static background the screen stays the same, and only
the "changed" outcome tells the moves apart.

**Attribution.** Presses per turn in the first run: 0 presses: 12 turns, 1: 79, 2: 154, 3: 4,
4: 1, 5: 1. The bot fingerprints the settled screen only at each turn start, because it waits
for 30 quiet frames first. Intermediate frames are not settled, since games take 5 to 25 frames
to show a press. So each turn is attributed as a whole. The key is the turn's full press
sequence (for example "LEFT then A"), hold lengths are ignored, and the sequence is cut after 4
presses.

**How often did the bot waste a press?** Counts are for turns whose screen already had records
in the run. Percentages are of `seen_screen_with_records`.

| Counter | First run (213 turns) | Night run (22 turns) |
|---|---|---|
| `chose_untried_key`: press set never tried on this screen | 77 (36.2%) | 9 (40.9%) |
| `repeat_only_nothing`: repeated a press set that only ever did nothing here | 18 (8.5%) | 2 (9.1%) |
| of those repeats, the repeat did something anyway | 5 (2.3% of all) | 1 (4.5% of all) |
| of those repeats, it again did nothing | 13 (6.1% of all) | 1 (4.5% of all) |
| `repeat_stay_on_screen_only`: repeated a press set that only ever kept the bot on this screen | 71 (33.3%) | 7 (31.8%) |
| repeats where some button had never been pressed on this screen (`..._with_untried`) | 18 of 18 | 2 of 2 |

In the first run, 13 of 18 repeats of a do-nothing press (72%) did nothing again. Every such
repeat happened while some button had never been pressed on that screen.

**Token cost.** The prompt line's length has a median of 208 characters and a maximum of 331 in
the first run (133 and 169 in the night run; see the note in Rerun). At 4 characters per token,
that is about 52 and 83 tokens. On a prompt of about 4,000 tokens, the line is about 1.3% to 2.1%
of the prompt.

## Design

**Outcomes** (what the next turn's screen showed, for the press set of the turn before):

- `new`: the next turn's screen was never seen before in this run.
- `other`: a different screen seen before (fingerprints more than 4 bits apart).
- `changed`: the same screen, but the pixels differ.
- `nothing`: identical pixels.

**Store:** `runs/<id>/affordances.json`, version 1. It is written atomically (temp file, then
`os.replace`). It holds up to 5,000 screens and 16 press sets per screen; the least recently used
entries are dropped first. A corrupt file means start empty; it never crashes the bot.

**Prompt line** (wired in Phase 2; the text is editable in the prompt registry). Example:

```
On this screen before (what each set of presses you sent from here led to, this run): LEFT then A → a new screen 1×, same screen, something changed 2×; UP → nothing changed 4×. Buttons not pressed on this screen yet: DOWN, RIGHT, B, START, SELECT.
```

It sits right after the "This screen: you have seen it N times" line, and its registry id is
`turn_affordances`. It is shown only when the screen has records. It lists at most 8 press sets, most recent first.
It reports history only and gives no advice. The untried list comes from the emulator's own
button list, so it is game-agnostic.

**What is recorded (Phase 2):** at each turn start, the bot records the previous turn's screen
fingerprint, the presses that actually ran since then (from all sources), and the outcome.
Nothing is recorded after a restart until a second turn, or when no press ran.

Per-press effect line (suggested by the night-watch stream): the last N presses each marked
changed / no change. Folded in instead of a second line: a run like RIGHT into a wall six times
shows as `RIGHT → nothing changed 6×` on that screen, and unlike a last-N list it survives leaving
the screen and coming back. Evidence it matters: 2026-11-09 23:08-23:58 the bot pressed RIGHT into
a wall repeatedly and `unchanged` stuck trips ran at 42 per hour.

## Rulings

- **R1:** Attribute per turn, keyed by the whole press sequence. Only turn-start screens are
  settled. A press that only works as the second of two gets credited to the pair; the line still
  shows the pair. Cost if wrong: a single press's effect is blurred into its pair.
- **R2:** "Nothing" uses the exact pixel hash. The fingerprint decides only same screen versus
  other. 38% of same-fingerprint turns still changed pixels. Cost if wrong: none known.
- **R3:** Hold lengths are ignored in the key. This gives fewer keys and keeps the line short. A
  short and a long hold that differ (one step versus several) are merged. Cost if wrong: some
  distinct moves share one history.
- **R4:** The line shows counts only, with no "try X". The allowed aids report facts about the
  bot's own play; advice would be the harness playing for it. Cost if wrong: a weak model may still ignore the untried list.
- **R5:** The store is independent and is not merged into `screens.json`. `screens.py` stays
  unchanged, and each aid can be toggled alone. Cost if wrong: the two fingerprint tables can
  disagree slightly at the 4-bit boundary.
- **R6:** Recording runs whatever the switch says. The switch only hides the line and its brief
  sentences. Why: flipping it on mid-run then shows the run's full history. Cost if wrong: a few
  KB of disk per run.

## Rerun

Copy the data first (read-only), then run the script on each run directory:

```
mkdir -p /tmp/aff/first && scp 'apple:/Volumes/Data/pimlo/history/first-run-20261109-070832/turns-*.jsonl' /tmp/aff/first/ && scp apple:.local/share/pimlo/runs/first-run-20261109-070832/events.jsonl /tmp/aff/first/
uv run python docs/measurements/affordances_sim.py /tmp/aff/first
```

For the night run, copy its `night-1-baseline-20261109-235434` files the same way into
`/tmp/aff/night`, then run the script on that directory.

Output from the run that produced the numbers above:

```
first-run-20261109-070832 pairs 236 screens 24 {'new': 22, 'other': 77, 'seen_screen_with_records': 213, 'chose_untried_key': 77, 'changed': 52, 'nothing': 85, 'repeat_stay_on_screen_only': 71, 'repeat_only_nothing': 18, 'repeat_only_nothing_with_untried': 18, 'repeat_only_nothing_then_did_something': 5}
 line chars median 208 max 331
night-1-baseline-20261109-235434 pairs 38 screens 16 {'new': 13, 'nothing': 9, 'other': 8, 'seen_screen_with_records': 22, 'chose_untried_key': 9, 'changed': 8, 'repeat_stay_on_screen_only': 7, 'repeat_only_nothing': 2, 'repeat_only_nothing_with_untried': 2, 'repeat_only_nothing_then_did_something': 1}
 line chars median 133 max 169
```

The night line lengths are 133 and 169 here, not the 136 and 172 of the prototype. The
difference comes from the button set: the script derives the buttons from each run's own turns,
and the night run never pressed B. The first run's button set matches the prototype's.

## Next

Measure the effect on a fresh run: the repeat rate of do-nothing presses, new screens per hour,
and `unchanged` stuck trips per hour, A/B with the switch off vs on.
