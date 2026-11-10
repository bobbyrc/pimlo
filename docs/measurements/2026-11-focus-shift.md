# Focus shift: rules on new screens, stale goals (2026-11-10)

## Question

Two failure patterns showed up overnight:

1. The 9B forgets a RULES line at the decisive moment: a naming menu on a screen it has never seen.
2. It fixates on one object or goal for tens of minutes. Stuck trips fire, and the next turn
   returns to the same thing.

Terms used below:

- **New screen**: a turn whose screen is not in screen memory. Screen memory fingerprints each
  turn's screen and says whether it is new or how often it was seen. The `turn_start` event
  carries this as `screen_new`.
- **Stuck trip**: the stuck flag firing (`stuck` event).
- **Goal topic**: consecutive goals whose character-trigram cosine with the previous wording is
  at least 0.45. This is the same topic test the notebook uses for duplicate entries, so a
  reworded goal stays in the same topic.
- **Wording**: one distinct goal text inside a topic.

## Data

- Live: apple run `first-run-20261109-070832`. `events.jsonl` copied read-only at
  2026-11-10 00:58 local. 2,627 turns carry screen memory.
- Bench (CONTROL arm): night-bench run `first-run-20261110-003012` on hyperion, 9B, no operator.
  Final after the arm stopped at 02:31. 1,867 turns carry screen memory.
- Script: `docs/measurements/focus_shift.py` (subcommands `goals`, `choices`, `replay`).

## 1. New screens and irreversible choices

New-screen turns are rare:

| run   | new-screen turns | share |
|-------|------------------|-------|
| live  | 90 of 2,627      | 3.4%  |
| bench | 90 of 1,867      | 4.8%  |

Both naming menus in the bench run were new-screen turns: the player name at 05:34:52 UTC and
the rival name at 05:35:42 UTC. The 9B chose on that same first turn.

- At the player-name menu it pressed DOWN, then A, which picked a preset name.
- The brief says: "Whenever the game asks for a name, use pimlo."
- No thought in the bench run mentions pimlo or the rules.

A keyword scan for choice-like thoughts (name, menu, options, confirm, yes/no) is too noisy to
give a generic rate, because dialogue text matches too. Of the matching thoughts, 44 of 960
(bench) and 12 of 107 (live) were on new-screen turns.

### Replay of the naming turn

Run on aspen with the 9B, 2026-11-10 02:32:23 to 02:40:36 local, between the bench arms. The
recorded prompt (record t=1794288892.750716) was sent 10 times as recorded (A) and 10 times
with the rules reminder paragraph inserted after "This screen is new" (B). The variants
alternated, 20 s apart, with reasoning off.

Classification of each reply:

- **new_name**: A pressed before any UP or DOWN. The cursor starts on the new-name entry.
- **preset**: UP or DOWN before the first A.
- **other**: neither.

| variant              | new_name | preset | other | thought mentions pimlo |
|----------------------|----------|--------|-------|------------------------|
| A (as recorded)      | 2        | 6      | 2     | 0                      |
| B (with reminder)    | 3        | 5      | 2     | 0                      |

No measurable effect at n=10. The thoughts in both arms read the menu as "choose one of the
three listed names". None links the quoted rule to the new-name entry.

Caveat: a lone DOWN counts as preset, although it only moves the cursor. That applies to both
arms equally. The log is kept outside the repo; rerun with the replay command under Rerun.

## 2. Goal fixation

Goals are grouped into topics. Live run, top segments:

| turns | min  | new screens | stuck trips | wordings | fixation?      |
|-------|------|-------------|-------------|----------|----------------|
| 906   | 76.6 | 28          | 63          | 3        | yes, most of it |
| 551   | 37.7 | 52          | 18          | 1        | productive     |
| 398   | 27.1 | 0           | 30          | 3        | yes            |
| 295   | 21.3 | 0           | 18          | 1        | yes            |
| 264   | 16.4 | 10          | 12          | 1        | productive     |
| 133   | 7.7  | 0           | 3           | 1        | yes            |
| 67    | 4.2  | 0           | 4           | 1        | yes            |

88% of live turns sat in goal segments of 200 or more turns. Rewordings defeat exact-text
counting: the 906-turn topic had 3 wordings.

Bench (final): the goal "Select badge #2 and see what happens" (159 turns) was re-set as
"Select badge #2" (cosine 0.60, one topic).

- That topic ran 1,291 turns, 88.1 min, 43 new screens and 102 stuck trips.
- 40% of all presses went to a button that did nothing there (night-watch).
- The 200-turn goal trip fired, and the bot kept the goal.
- Two earlier bench goals at one object: 85 turns with 3 trips, and 125 turns with 8 trips.

### Threshold

Turn index within the topic segment at which K=3 stuck trips is reached. "Total" counts every
trip under the topic. "Since new" restarts at each new screen.

| segment                 | total | since new |
|-------------------------|-------|-----------|
| live 906t (fixation)    | 35    | 35        |
| live 398t (0 new)       | 44    | 44        |
| live 295t (0 new)       | 57    | 57        |
| live 67t (0 new)        | 50    | 50        |
| live 133t (0 new)       | 126   | 126       |
| live 551t (productive)  | 200   | 321       |
| live 264t (productive)  | 93    | 174       |
| bench badge 1,291t      | 40    | 40        |
| bench object 125t       | 39    | 85        |
| bench object 85t        | 74    | never     |

Chosen: K=3, counting total trips per topic. It fires 2 to 8 min into every fixation stretch
and later in productive goals. "Since new" never fires in a small room where new screens are
cheap (the 85-turn bench case).

## What was built

Per-run switches, pending the owner's review: `rules_reminder` default off (see the replay
above), `goal_staleness` default on.

- `rules_reminder`: on a new-screen turn, adds the line "Choices on a new screen can be
  permanent, and your mistakes stand. Before you choose anything here, follow your rules:
  {rules}". The effective brief's RULES paragraph is quoted, with placeholders filled. If the
  paragraph is missing, the fallback is "the RULES section of your instructions".
- `goal_staleness`: `StuckFlag.goal_trips` and `goal_age` count trips and turns under the
  current goal topic. From 3 trips, every turn shows: 'Your goal "{goal}" has not changed in
  {turns} turns, and you have been stuck {trips} times under it. It is not working: set a new
  goal ... that aims at something different, not the same thing in other words.' The 200-turn
  goal trip uses the same topic test. Counters live in memory, so a restart resets them.

Rulings (coordinator, 2026-11-10): quoted RULES wording with fallback; K=3 total trips per topic,
with the goal trip switched to the topic test; both switches default on at first, then
`rules_reminder` turned off by default after the null replay.

## Proposals for the owner (not built)

- Escalate to the 27B on new-screen turns (3 to 5% of turns). The replay shows the 9B does not
  apply a quoted rule at a naming menu, and an escalation model may. This needs the owner's
  decision (owner rule 7).
- `rules_reminder` is off by default because of the null replay; the owner can turn it on per
  run to try it (one line of about 80 tokens on 3 to 5% of turns).

## Rerun

```
uv run python docs/measurements/focus_shift.py goals <apple run>/events.jsonl
uv run python docs/measurements/focus_shift.py goals <bench run>/events.jsonl
uv run python docs/measurements/focus_shift.py choices <bench run>/events.jsonl
uv run python docs/measurements/focus_shift.py replay <bench run> --t 1794288892.750716 --n 10 --gap 20 --log replay.jsonl
```

- `<apple run>` is a copy of apple's `~/.local/share/pimlo/runs/first-run-20261109-070832`.
- `<bench run>` is the night-bench CONTROL run directory.
- Run the replay only while aspen is otherwise idle.
