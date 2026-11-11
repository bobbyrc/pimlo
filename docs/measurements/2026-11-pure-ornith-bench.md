# Pure harness with Ornith, 2026-11-10: 2 hours from zero

## Result

This was the first 2-hour bench of the game-agnostic harness, main 4e511a6: the prompts state facts
rather than advice, the genre wording is gone, four experiments were deleted, the console values come
from the emulator core, and models have profiles. `ornith-1.5-35b-a3b` was the slow model (it plays
every turn) from the first turn. `google/gemma-4-26b-a4b-qat` was the escalation model (a call to the
bigger model, made when the bot is stuck twice in a row or when an operator message arrives). Every
game fact was off.

- **No milestones in 2:00** (none for ARM3, 9B + facts v1 or v2 either; gemma 2h had 2).
- **The fastest start of any 2h run, then a long stall.** It reached the house's upper floor at
  0:02:58 and the ground floor at 0:04:34, both earlier than any earlier run. It then went up and
  down the stairs at least 27 times and only stepped out into Pallet Town at 1:10:50. It stayed there
  until 2:00. Final count: 3 areas, 52 tiles, 1151 steps.
- **Zero turns lost to timeouts. One turn lost to a runaway reply.** No timeouts, no fatals, one
  failed turn: an Ornith reply that repeated `<tool_call>lesskilled>agreed</lesskilled>` until the
  1024-token cap cut it off after 10 s. Turn latency was median 3.1 s, p90 4.2 s, max 8.9 s. Time to
  first token (ttft) was median 1.6 s, p90 1.9 s, max 3.8 s.
- **New failure modes,** each quoted below:
  - it named the player RED and the rival AAAAAAA instead of pimlo;
  - it could not tell which figure it controlled;
  - from 1:16 it believed Pallet Town was a Pac-Man maze (198 thoughts by 2:00).
- **Not a clean zero-operator run.** The owner sent one operator message at 0:05: "That's not your
  rival, that character in the center of the screen is you".

Caveats:

- Each condition was run once.
- Every comparison here changes several things at once: the model, the prompts, and whether facts
  were on. See "Confounds".

## Setup

| Item | Value |
|---|---|
| Run id | `pure-ornith-2h-bench-20261110-201030` |
| Started | Start event at 20:10:57 local. The admin paused the run, set the models and resumed it at 20:11:17. 2:00 play was at about 22:11. |
| Code | apple `~/code/pimlo` at main 4e511a6 (PRs #44–#50). |
| Models | Slow `ornith-1.5-35b-a3b`, escalation `google/gemma-4-26b-a4b-qat`, set by `set_models` at 20:10:58. Turns by model: 1866 Ornith and 41 gemma, 1907 in all. One earlier turn was played by the default 9B before `set_models` and was discarded because the run was paused. |
| Model loading | pimlo's new model management (PR #50). At startup it loaded `ternary-bonsai-2-9b`, the default slow model before `set_models`, and unloaded it 24 s later. Ornith and gemma were already loaded (`by_pimlo: false`). There were no `models_load_failed` events. |
| Settings | No `settings.json`, so the defaults applied: memory_diffs, affordances, goal_staleness and repeat_presses on; movement_summary, button_labels_note, show_removed, halve_keeps_start and all six `facts_*` off. |
| Sampling | Ornith's profile sends no sampling settings, so LM Studio's defaults applied (PR #45). |
| Streaming | On (live on Twitch). |
| Operator | One message from the owner at 0:05:15 play, answered by gemma at 0:05:24 ("Understood, I am the character in the center."). |

"Play time" means `totals.wall_s` in progress.json: the wall-clock time the bot spent playing, as in
the earlier benches.

## Milestones

None of 56 in 2:00 (1907 turns).

## Areas reached

Each cell gives play time (turn). The "from game start" rows subtract the time the first area was
stamped, which happens when the game starts.

| Area | Pure Ornith | 9B + facts v1 | 9B → Ornith v2 | ARM3 (9B) | Gemma 2h |
|---|---|---|---|---|---|
| Game started (Reds House 2F) | 0:02:58 (49) | 0:06:44 (128) | 0:27:38 (469) | 1:04:08 (1037) | 0:03:12 (62) |
| Reds House 1F | 0:04:34 (77) | 0:10:31 (200) | 1:08:28 (1132) | 1:27:28 (1463) | 0:08:05 (166) |
| Pallet Town | 1:10:50 (1136) | 1:59:12 (2129) | 2:08:19 (1589) | 1:39:59 (1692) | 0:16:19 (361) |
| Oak's Lab | — | — | 2:40:32 (2182) | — | 0:50:16 (1022) |
| 1F, from game start | 0:01:36 | 0:03:47 | 0:40:50 | 0:23:20 | 0:04:53 |
| Pallet Town, from game start | 1:07:52 | 1:52:28 | 1:40:41 | 0:35:51 | 0:13:07 |

v2's slow model was the 9B until 1:06 play, then Ornith. v2 reached 1F 2 minutes after the switch
and Pallet Town 8 minutes after 2:00.

### Where it spent its time

From the map in the progress samples, about one a minute: Reds House 2F and 1F alternated, with at
least 27 floor changes between 0:03 and 1:08 (once-a-minute samples miss quick round trips). It entered Pallet Town at 1:10:50 and was still there at the
2:00 sample.

Its longest-held goals were:

- "Leave the room to explore further." (234 turns)
- "Determine movement controls and character interaction." (234)
- "Find an exit from the living room." (216)
- "Re-explore this storage/feeding room: confirm which sprite is me, …" (148), which it set in
  Pallet Town
- "Interact with the TV in the bottom-left corner." (118)

It left the house while chasing the TV goal, without meaning to. At 1:11 it thought "I'm back in the
overworld and my character (the checkered sprite) is now right at the house door", although it had
never been outside before.

## Curve (20-minute marks)

Each row covers play up to that mark, cut exactly at the mark with `pure_bench.py --until-play`.
Steps and tiles are the exception: they come from the last progress sample at or before the mark,
which can be up to a minute old (at 2:00, the sample at 1:59:01).

- Stuck/h counts stuck trips per hour. A stuck trip is the stuck flag firing, which means the bot
  seems to make no progress. The three columns are its reasons: unchanged (20 presses with no new
  screen and no change in a named byte), repeat (6 identical presses) and goal (200 turns under one
  goal topic).
- Esc/h counts escalations per hour.
- Latency is whole-turn seconds, median / p90 / max. ttft is seconds to the first streamed token,
  median / p90 / max.
- Entries and Mean votes describe the notebook, the bot's own list of beliefs, lessons and places.
  These two columns come from the copy taken 0–18 s after each mark.
- Near-copy thoughts is the share of thoughts that nearly repeat one of the previous 6 (word Jaccard
  ≥ 0.6). Notebook near-copy is the share of entries that nearly repeat another entry of the same
  kind.

| Play | Turns | Steps | Tiles | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency s | ttft s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 320 | 220 | 14 | 2 | 33.0 / 9.0 / 0.0 | 12.0 | 3.0 / 3.9 / 6.1 | 1.6 / 1.7 / 3.8 | 2% | 9 | 1.56 | 0.6% | 0% |
| 0:40 | 638 | 416 | 17 | 2 | 49.5 / 7.5 / 1.5 | 19.5 | 3.1 / 4.0 / 6.1 | 1.6 / 1.8 / 3.8 | 1% | 9 | 1.78 | 0.8% | 0% |
| 1:00 | 966 | 575 | 21 | 2 | 51.0 / 7.0 / 1.0 | 20.0 | 3.1 / 4.0 / 6.1 | 1.6 / 1.8 / 3.8 | 1% | 5 | 1.60 | 0.6% | 0% |
| 1:20 | 1279 | 776 | 31 | 3 | 48.8 / 6.0 / 1.5 | 19.5 | 3.1 / 4.0 / 8.9 | 1.6 / 1.8 / 3.8 | 1% | 15 | 2.07 | 0.6% | 13% |
| 1:40 | 1592 | 966 | 42 | 3 | 49.8 / 5.4 / 1.2 | 20.4 | 3.1 / 4.1 / 8.9 | 1.6 / 1.9 / 3.8 | 1% | 12 | 1.67 | 0.6% | 17% |
| 2:00 | 1907 | 1151 | 52 | 3 | 48.0 / 6.5 / 1.5 | 20.5 | 3.1 / 4.2 / 8.9 | 1.6 / 1.9 / 3.8 | 1% | 16 | 1.31 | 0.5% | 12% |

Per model, over 2:00:

- Ornith: latency 3.1 / 4.2 / 8.9 s, ttft 1.6 / 1.9 / 3.3 s (1866 turns).
- gemma: latency 3.5 / 4.7 / 5.5 s, ttft 1.9 / 2.2 / 3.8 s (41 turns).
- Every logged turn ended with finish_reason `stop`.
- The mean gap between turn starts was 3.77 s (median 3.66 s).

## Comparison at the same play times

Sources:

- ARM3 and gemma 2h figures come from `2026-11-9b-facts-bench.md`, which took them from
  `2026-11-night-bench.md` and `2026-11-gemma-bench.md`.
- v1 figures come from `2026-11-9b-facts-bench.md`.
- v2 (`9b-facts-v2-2h-bench-20261110-143743`) has no bench doc, so its figures were computed for this
  doc with the same script, cut exactly at the mark.
- The docs' figures come from snapshots taken up to a minute after each mark, so they can differ
  from an exact cut. Rerunning `pure_bench.py` on v1 and gemma gives turns within 10 of the docs and
  steps up to 59 lower, because the script takes steps from the last once-a-minute sample.

| Measure | Pure Ornith 1:00 | v1 1:00 | v2 1:00 | ARM3 1:00 | Gemma 1:00 | Pure Ornith 2:00 | v1 2:00 | v2 2:00 | ARM3 2:00 | Gemma 2:00 |
|---|---|---|---|---|---|---|---|---|---|---|
| Slow model | Ornith | 9B | 9B | 9B | gemma | Ornith | 9B | 9B, Ornith from 1:06 | 9B | gemma |
| Game facts | off | on (v1 wording) | on (v2 wording) | off (no facts yet) | off (no facts yet) | off | on | on | off | off |
| Milestones (real) | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 2 |
| Areas | 2 | 2 | 1 | 0 | 4 | 3 | 3 | 2 | 3 | 4 |
| Tiles | 21 | 25 | 6 | 0 | 32 | 52 | 53 | 27 | 27 | 50 |
| Steps | 575 | 507 | 150 | — | 834 | 1151 | 1140 | 433 | 388 | 1462 |
| Turns | 966 | 1057 | 1024 | 967 | 1228 | 1907 | 2149 | 1510 | 2008 | 2413 |
| Stuck/h (unchanged / repeat / goal) | 51.0 / 7.0 / 1.0 | 52.5 / 2.0 / 0.0 | 49.0 / 13.0 / 1.0 | 75.5 / 4.0 / 0.0 | 48.2 / 12.1 / 0.0 | 48.0 / 6.5 / 1.5 | 57.9 / 2.0 / 0.0 | 33.0 / 6.5 / 0.5 | 64.3 / 3.0 / 0.0 | 49.6 / 13.4 / 0.0 |
| Escalations/h | 20.0 | 19.8 | 24.0 | 37.7 | 19.1 | 20.5 | 24.9 | 14.5 | 29.9 | 23.3 |
| Latency median / p90 (s) | 3.1 / 4.0 | 2.8 / 4.5 | 2.7 / 4.5 | 3.0 / 4.4 | 2.3 / 3.0 | 3.1 / 4.2 | 2.8 / 4.4 | 3.2 / 7.8 | 2.9 / 4.6 | 2.4 / 3.2 |
| ttft median (s) | 1.6 | — | — | — | — | 1.6 | — | — | — | — |
| Near-copy thoughts | 0.6% | 6% | 6% | 7% | 30% | 0.5% | 4% | 4% | 4% | 32% |
| Timeouts / cut-offs / fatals | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 2 timeouts in the whole run | 0 / 0 / 0 | 0 / 1 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 2 timeouts in the whole run | 0 / 0 / 0 |
| Operator messages | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 |

Notes on the comparison:

- ttft is new in PR #50, so older runs have none.
- v2's Ornith turns between 1:06 and 2:00 were slow: median 7.6 s, p90 9.6 s, max 42.0 s. Ornith
  then had only 12 of its layers on the GPU, and escalations reloaded models. Both were fixed
  between 2:02 and 2:08 v2 play (`2026-11-aspen-memory.md`). Its 2:00 column therefore has fewer turns and lower
  per-hour stuck and escalation rates.
- The doc for gemma 2h counts 2 real milestones. Its third stamp, "Caught a second Pokémon" at 0:58:07, is false: it came 47 s before the first
  one was chosen.

### Confounds

Every column differs from this run in more than one way:

- **Model.** Ornith has played from zero only here. In v2 it took over from the 9B at 1:06, inside a
  house the 9B had already started, with facts on and a slow GPU setup.
- **Prompts.** PRs #44–#50 rewrote the brief. Against v2's system prompt:
  - The button list moved A from first to last ("B, SELECT, START, UP, DOWN, LEFT, RIGHT, A").
  - "Find out what you control: press one direction and watch what moves, or what the scene moves
    around" became "Find out what each button does: press it on its own and watch what changes on
    the screen".
  - Examples about walking were made general: "several steps in a direction" became "the same tested
    press several times in a row", and "something blocks the way or a list ends" became "the press
    stops having any effect".
  - Three advice lines were dropped: "If the screen did not change after your presses, do something
    different", "when something did not work, try something different", and the line about
    speed/timing.
  - The Game facts paragraph is gone.
  - The naming rule now reads "If the game ever asks for a name, use pimlo" (was "Whenever the game
    asks for a name, use pimlo").
- **Facts off.** v1 and v2 had the location, player-marker, party and dwell facts. ARM3 and gemma
  had no facts block at all. ARM3, gemma and v1 also ran older code than v2.
- **Operator.** This run had one owner message at 0:05, and gemma 2h had one. The others had none.
- **Sampling.** Ornith's profile sends no sampling settings, so it gets LM Studio's defaults
  (PR #45). v2's Ornith segment ran on code from before that PR.

## Failure modes seen in this run

### 1. Named the player RED and the rival AAAAAAA

The brief says "If the game ever asks for a name, use pimlo." The model knew that ("The game is
asking for my name, and per the rules I should use pimlo", 0:01:28). On the name screen it then
moved the cursor down from NEW NAME to the preset RED and pressed A. The archived frame for turn 26
reads "Right! So your name is RED!".

On the rival's name screen it pressed A on the letter A seven times: "I've added six A's and need one
more to complete the name" (0:02:23). Turn 43's archived frame (checked by eye) reads "...remember now! His name is
AAAAAAA!" (seven letters, the game's limit; a thought one turn earlier wrote eight).

Only 3 of this run's 1907 thoughts mention pimlo (v1: 52 of 2144). This run cannot say whether the
reworded rule played a part. It is one run, and the earlier runs' names were not checked.

### 2. Did not know which figure it was, and took the mother for the rival

After the naming scenes, the run was in the ground-floor room with the mother seated at the table (the
only other figure in that room).
The model believed that figure was the rival and tried to reopen the naming screen. At 0:04:09:
"I'm back in the room standing next to the rival — the naming is done or aborted."

The owner corrected it at 0:05. It still swapped which sprite was "me" for the next hour:

- 0:17:21: "the rival (girl) sitting by the TV and me (cap sprite) in the center"
- 0:17:30, the next turn: "the rival (cap sprite) standing near center-right, plus my character (the
  dark-haired figure by the TV)"
- 1:04:39: "The standing dark-haired figure (me) is near center-right; the cap sprite is decor."

583 thoughts contain "my character", "I am the" or "I'm the" (v1: 10, v2: 2). One goal held for 148 turns
began "confirm which sprite is me". 21 thoughts after 0:06 still name a rival, the last at 1:50.

v1 and v2 had the player-marker fact ("which figure on the screen is you"). This run had it off.
Missing facts are the likely cause, but Ornith differs from the 9B too.

### 3. Took Pallet Town for a Pac-Man maze

On entering Pallet Town at 1:10:50 it saw the town's row of round trees and its fence posts as
"pellets" (turn 1202, 1:15:13): "This is a new room full of small round objects (seeds/pellets) with
a central figure — likely a storage or feeding area."

By turn 1224 (1:16:30) it had settled on Pac-Man: "confirming this is a pellet-eating room like
Pac-Man". From then until 2:00, 198 thoughts mention Pac-Man or a ghost, for example:

- 1:40:29: "This is the Pac-Man arena and I am the boy sprite in the center; movement clears
  T-pellets as expected."
- 1:50:32: "This is clearly Pac-Man: I'm the boy sprite eating pellets while avoiding the ghost."

The "ghost" is a townsperson. It read ordinary memory changes as a pellet counter: "C0D7 went 3→4
confirming pellet counter increments". It also wrote this into its notebook, for example an edit to
b13 about "T-pellets". This is a new kind of failure: the model brought in a whole different game.

The refactor removed the brief's walking examples ("press one direction and watch what moves",
"several steps in a direction", "something blocks the way"). Whether that made a genre mix-up
likelier cannot be told from one run.

### 4. Stair warps read as "dark corners"

370 thoughts contain "black" or "dark" (v1: 43, v2: 63; case-insensitive substring, first 2:00). For example, at 0:23:15: "I'm stuck in
the dark corner of the room pressed against the grilles; I need to move away from them". At 0:39:36:
"The screen is completely black, meaning I've walked off into an unexplored/off-screen area".

The stair transition fades to black. The model often turned back during the fade, which may explain
some of the 27 or more floor changes.

### 5. Button order (A listed last): no harm seen

A was the very first press ("Let me press A first to see if it does anything", 0:00:24). In the first
280 turns it pressed A 74 times, behind RIGHT 123, DOWN 103 and UP 100. For comparison, v1 pressed A
94 times and gemma 97 times in their first 280 turns (each button name in a turn's press list counts,
so a combined press counts once per button).

### 6. Neutral wording: nothing seen

With all facts off, the turn prompt had no neutral ids ("area 38", "entity 4"), so this run could not
test them. No thought quoted or misread the stale-goal line or the "On this screen before" line.

### Model prior knowledge

Without being told, Ornith recognised the game from its title screen: "This is the Pokemon
title/splash screen showing the protagonist with Charmander" (turn 3). 99 thoughts name the game or
its places and characters (v1: 52, v2: 67; case-insensitive match on pokémon, charmander, pikachu,
bulbasaur, squirtle, oak or pallet, first 2:00). This comes from the model's training, not from the harness: no game
words reach the prompt (`tests/test_no_game_knowledge.py`). It did not help: it still named itself
RED and took the town for Pac-Man.

## Other measures

- **Failures:**
  - 1 turn failed: the cut-off at 1:13:23 (`planner call failed: reply hit the 1024-token limit`,
    10.0 s, ttft 0.9 s).
  - The archived `cut_off_tail` shows the loop: `<tool_call>lesskilled>agreed</lesskilled>` repeated.
  - The cap did its job. The turn cost 10 s, not the 180 s planner timeout.
  - A cut-off logs a `turn_failed`, not a `turn` with finish_reason `length`. `pure_bench.py` counts
    both.
- **Timeouts:** 0. **Fatals:** 0. **Discarded turns:** 1, the 9B's first turn while paused at startup.
- **Escalations:** 41, i.e. 40 for being stuck and 1 for the operator message (20.5/h).
- **Stuck trips:** 112, of which 96 unchanged, 13 repeat and 3 goal. Repeat presses: 20.
- **Near-copy thoughts:** 0.5%, the lowest of any 2h run (9B 4–7%, gemma 30–32%). Few of Ornith's
  thoughts reuse most of the words of a recent one.
- **Notebook:**
  - Small all run: 5–16 entries, mean votes 1.3–2.1.
  - Ops over 2:00: 73 adds, 114 edits, 90 votes (55 down, 35 up), 25 goals, 0 forgets, 0 merges.
  - v1 made 327 adds in its 2:00 and v2 202. Ornith adds a quarter as often as the 9B.
- **Notebook mass removal:** none.
  - No turn removed 5 or more entries (forgets plus down votes).
  - No `notebook_drop` events (removals by the size cap).
  - The dip from 9 entries at 0:40 to 5 at 1:00 came from scattered −1 votes taking entries to 0
    votes, 11 down votes in 20 minutes.
- **Memory reads:**
  - 35 turns asked for memory, 43 read requests in all, most often at C400 (12) and C000 (10).
  - None started outside the readable ranges (C000-DFFF, FF80-FFFE). The only refused read asked for
    length 0 at C000.
  - Compare v1: 45 reads, all 45 refused (44 outside the mapped memory, 1 sent the placeholder
    itself). v2 in its first 2:00: 16 reads, none refused.

## How to rerun

```
# Snapshot loop used live: copy the run off apple at each 20-min play mark (read-only), then summarise
RUN=pure-ornith-2h-bench-20261110-201030
COPY=/tmp/pure-bench   # any empty directory
for mark in 1200 2400 3600 4800 6000 7200; do
  until [ "$(ssh apple "tail -1 ~/.local/share/pimlo/runs/$RUN/progress.jsonl" | python3 -c 'import json,sys; print(int(json.loads(sys.stdin.read())["wall_s"]))')" -ge $mark ]; do sleep 20; done
  mkdir -p $COPY/snaps/$mark
  rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg --exclude turn.png apple:.local/share/pimlo/runs/$RUN/ $COPY/snaps/$mark/
  python3 docs/measurements/night_bench.py $COPY/snaps/$mark --label PURE --jsonl $COPY/snaps.jsonl
done

# Exact cut at each mark (any copy taken after the mark works), plus the turn archive for memory reads.
# Use --delete: the archive gzips an hour's file later, and a stale plain copy would count twice.
mkdir -p $COPY/archive/$RUN
rsync -a --delete apple:/Volumes/Data/pimlo/history/$RUN/ $COPY/archive/$RUN/
for mark in 1200 2400 3600 4800 6000 7200; do
  python3 docs/measurements/pure_bench.py $COPY/snaps/7200 --until-play $mark --history $COPY/archive/$RUN/turns-*
done

# The comparison runs, same script, same cut
for r in 9b-facts-v2-2h-bench-20261110-143743 9b-facts-2h-bench-20261110-122605 gemma-2h-bench-20261110-102152; do
  mkdir -p $COPY/$r && rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg --exclude turn.png apple:.local/share/pimlo/runs/$r/ $COPY/$r/
  for mark in 3600 7200; do python3 docs/measurements/pure_bench.py $COPY/$r --until-play $mark; done
done

# Frames quoted above (name screens: turns 26 and 43; Pallet Town: 1202, 1224).
# replay finds the archive by the run directory's real name, so copy (not symlink) the run under its id.
rsync -a $COPY/snaps/7200/ $COPY/$RUN/
uv run python -m pimlo.replay $COPY/$RUN --history-dir $COPY/archive --turn 26 --png turn26.png
```

Code on apple: main 4e511a6. `python3 docs/measurements/pure_bench.py --selftest` checks the script
itself.
