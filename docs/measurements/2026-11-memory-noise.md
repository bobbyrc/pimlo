# Memory noise: hide bytes that change while nothing is pressed (2026-11-11)

The memory-changes list was over its 80-byte cap in half of all Genesis turn prompts, and in more
than half of the Pokémon ones. The noise filter now also hides a byte that changed, in at least 3
of the last 20 turns, between the turn's start and that turn's first press. Nothing is pressed
then, because the model is still thinking. In a replay of both runs, Genesis turns over the cap
fell from 41.2% to 26.9% (median changed bytes 65 → 25). The Pokémon position and map bytes are
shown more often than before, and its menu-cursor bytes about as often (73.3% → 72.4%). Pokémon's
over-cap rate barely changes (52.8% → 49.9%): its floods are screen buffers rewritten by the bot's
own presses, not noise.

## The problem (live prompts)

From `memory_noise_prompts.py` over the archived prompts:

| run | prompts | with a memory section | over 80 bytes | median bytes when over |
|---|---|---|---|---|
| Genesis, `ps2-ornith-qwen-2h-bench-20261111-010348` | 1,746 | 1,625 | 811 (49.9%) | 190 |
| Pokémon, `pure-ornith-2h-bench-20261110-201030` | 3,751 | 3,681 | 2,092 (56.8%) | 228 |

Genesis p90 is 348 changed bytes and the maximum is 15,903. The Pokémon run is in the older format:
past 80 bytes, its prompts listed the 80 lowest addresses followed by "… and N more".

The bench doc counted 1,411 sections and 684 floods. This count reads every archived record, and its
flood median is the same, 190. The difference is not explained.

The bot used the list. Most-quoted addresses in its thoughts:

- Genesis: FFD090 (28, plus 1 read), FFD091 (22), FFFDF2 (19), FFD038 (16).
- Pokémon: C0D6 (166), C0D7 (117), C301 (71).

Thought counts match any hex-looking token in the address range, so they are approximate.

## Why the old filter could not fix it

The filter sees one RAM snapshot per turn, the last 20. It hides a byte that changed in more than
half of them. A townsperson's position and the player's own position each change in some of the
turns. The snapshots alone cannot tell them apart.

A lower threshold (variant `rate 0.25`) shortens the Genesis list: over the cap 25.3%, median
changed bytes 29. It also hides more of the Pokémon menu cursor: 73.3% shown before, 56.9% with
`rate 0.25`. The whole Pokémon group of position, map and menu bytes falls from 48.2% to 29.7%.
The watch tables below do not have a per-byte row for `rate 0.25`, so they do not show the
position bytes on their own under it. That fails the requirement that Pokémon must not get worse.

## The signal: thinking time

Live timing: median 4.1 s between Genesis turns and 3.8 s between Pokémon turns. Most of that is the
model's reply. A turn starts once the press queue has been idle for 30 frames. Its presses run only
after the reply's presses are complete. So between the turn-start snapshot and the first press,
nothing is pressed for about 2 to 4 s (in the replay, 119 to 251 frames on the first turns).

A first attempt used the last 30 frames before a turn, the settle window. In the replay, that window
starts within 30 frames of the last press in 94% of turns (median 34 idle frames before the turn).
Walking animation is still running then. It hid the bytes the presses move, so it was dropped.

## The rule

- An address is noise if it changed in more than half of the last 20 turn snapshot pairs
  (unchanged), or in at least `IDLE_MIN` = 3 of the last 20 idle pairs.
- An idle pair is (memory at the turn's start, memory just before that turn's first press, or at
  its end when it pressed nothing). It is not recorded when anything was pressed in between, for
  example by the fast loop. It is also not recorded when the turn started before the press queue
  had been idle for the settle time (0.5 s), which can happen while the fast loop runs.
- Code: `memory.NoiseFilter.observe_idle`, `memory.IDLE_MIN`; `bot.Bot._end_idle`;
  `TurnInput.idle_memory`; one call in `slow_brain.build_sections`.
- Cost: the real filter calls (`NoiseFilter()`, `observe`, `observe_idle`) take a median of 128.7 ms
  per turn for Genesis (65,536 addresses) and 16.9 ms for Pokémon (8,319 addresses). Measured on the
  15 checked turns of each game, from `memory_noise_eval.py`. The bot now keeps only the bytes that
  changed in each pair, so its `observe_idle` call scans those, not the whole memory. The timing
  above was measured on full-memory pairs, so it is an upper bound.

## Method

- `memory_noise_sim.py` boots each game from power-on. It replays every archived turn's presses at
  the run's timing: the reply's latency idle first, then the presses, then idle until the next turn,
  at least 30 frames. It saves RAM at each turn start (S) and just before the first press (P).
  Genesis: 1,746 turn-start snapshots, 65,536 bytes, 190 s. Pokémon: 3,751 turns, 8,319 bytes, 161 s.
- `memory_noise_eval.py` applies the bot's exact windows. For turn i: the diff S[i-1] → S[i], the
  rate rule over S[i-20..i-1], and idle pairs (S[j], P[j]) for j in i-20..i-1. It renders
  `format_changes(cap=80)`. The numpy rules were checked against the real `NoiseFilter` on 15 turns
  per game. Evaluated turns: 1,745 for Genesis (the first snapshot has no previous diff) and 3,750
  for Pokémon.
- A byte counts as shown when its own line is in the rendered list. Watched bytes: for Pokémon, the
  integration's player_y/x, block y/x, current_map and menu cursor bytes (names used for measuring
  only, never by the bot), plus the 5 addresses the bot quoted most. For Genesis, the 10 addresses
  the bot quoted or read most (the Genesis integration names no RAM).

## Before and after

Pokémon Red (Game Boy), 3,750 turns, 8,319 addresses:

| variant | turns | with_section | over_cap % | median_n | p90_n | median_listed | visibility integration | visibility bot-quoted | menu cursor shown |
|---|---|---|---|---|---|---|---|---|---|
| BEFORE | 3750 | 3686 | 52.8 | 109 | 369.1 | 36 | 1932/4006 = 48.2% | 4217/5885 = 71.7% | 318/434 = 73.3% |
| AFTER (idle_min 3) | 3750 | 2949 | 49.9 | 145 | 356.1 | 40 | 2162/4006 = 54.0% | 850/5885 = 14.4% | 314/434 = 72.4% |
| rate 0.25 | 3750 | 3078 | 31.6 | 47.5 | 230 | 32 | 1190/4006 = 29.7% | 917/5885 = 15.6% | 247/434 = 56.9% |
| idle_min 1 | 3750 | 2578 | 45.9 | 146 | 344 | 40 | 2267/4006 = 56.6% | 788/5885 = 13.4% | 199/434 = 45.9% |
| idle_min 2 | 3750 | 2771 | 48.9 | 149 | 352 | 40 | 2239/4006 = 55.9% | 802/5885 = 13.6% | 292/434 = 67.3% |
| idle_min 4 | 3750 | 3095 | 50.8 | 143 | 360 | 40 | 2108/4006 = 52.6% | 1059/5885 = 18.0% | 321/434 = 74.0% |
| idle_min 5 | 3750 | 3260 | 51.4 | 135 | 362 | 40 | 2059/4006 = 51.4% | 1449/5885 = 24.6% | 332/434 = 76.5% |

The idle rule moves the Pokémon bot-quoted bytes out of the list (71.7% → 14.4% shown), and
leaves the menu cursor almost where it was. The over-cap rate barely moves.

Watch, Pokémon (digits 4):

| addr | name | changed | shown BEFORE | shown AFTER | idle_changes |
|---|---|---|---|---|---|
| 0xD361 | player_y | 959 | 373 | 436 | 2 |
| 0xD362 | player_x | 792 | 428 | 481 | 1 |
| 0xD363 | player_block_y | 928 | 356 | 409 | 1 |
| 0xD364 | player_block_x | 766 | 406 | 457 | 1 |
| 0xD35E | current_map | 127 | 51 | 65 | 1 |
| 0xCC24 | menu_cursor_y | 124 | 86 | 85 | 34 |
| 0xCC25 | menu_cursor_x | 126 | 88 | 85 | 32 |
| 0xCC26 | menu_selected | 184 | 144 | 144 | 31 |
| 0xC0D6 | bot-quoted | 1416 | 1222 | 9 | 1347 |
| 0xC0D7 | bot-quoted | 1727 | 1150 | 7 | 1773 |
| 0xC114 | bot-quoted | 850 | 657 | 599 | 104 |
| 0xC301 | bot-quoted | 892 | 191 | 210 | 8 |
| 0xC00B | bot-quoted | 1000 | 997 | 25 | 796 |

The watch table shows the position and map bytes shown more often, and the audio-like bytes
C0D6, C0D7 and C00B mostly hidden. C114 and C301 are not hidden.

Phantasy Star II (Genesis), 1,745 turns, 65,536 addresses:

| variant | turns | with_section | over_cap % | median_n | p90_n | median_listed | visibility bot-quoted |
|---|---|---|---|---|---|---|---|
| BEFORE | 1745 | 1633 | 41.2 | 65 | 302 | 40 | 1815/4923 = 36.9% |
| AFTER (idle_min 3) | 1745 | 1427 | 26.9 | 25 | 237 | 22 | 255/4923 = 5.2% |
| rate 0.25 | 1745 | 1495 | 25.3 | 29 | 203 | 26 | 587/4923 = 11.9% |
| idle_min 1 | 1745 | 1138 | 20.6 | 18 | 180.6 | 14.5 | 47/4923 = 1.0% |
| idle_min 2 | 1745 | 1321 | 24.2 | 19 | 222.2 | 17 | 138/4923 = 2.8% |
| idle_min 4 | 1745 | 1494 | 29.1 | 31 | 252 | 27 | 435/4923 = 8.8% |
| idle_min 5 | 1745 | 1543 | 31.2 | 36 | 261.8 | 32 | 618/4923 = 12.6% |

The idle rule cuts the Genesis flood rate by about a third, and the bot-quoted bytes from 36.9% to
5.2% shown.

Watch, Genesis (digits 6):

| addr | name | changed | shown BEFORE | shown AFTER | idle_changes |
|---|---|---|---|---|---|
| 0xFFD090 | bot-quoted | 1 | 0 | 0 | 0 |
| 0xFFD091 | bot-quoted | 201 | 187 | 72 | 200 |
| 0xFFD092 | bot-quoted | 1476 | 40 | 7 | 1440 |
| 0xFFFDF2 | bot-quoted | 281 | 132 | 76 | 162 |
| 0xFFD038 | bot-quoted | 610 | 316 | 16 | 596 |
| 0xFFD098 | bot-quoted | 697 | 258 | 18 | 604 |
| 0xFFD0C1 | bot-quoted | 435 | 317 | 32 | 437 |
| 0xFFE80E | bot-quoted | 535 | 241 | 12 | 484 |
| 0xFFD03E | bot-quoted | 687 | 324 | 22 | 675 |
| 0xFFD080 | bot-quoted | 0 | 0 | 0 | 0 |

## What changed, per game

Genesis:

- Over the cap: 41.2% → 26.9% of turns. Median changed bytes 65 → 25. Median listed lines 40 → 22.
- Six of the eight quoted bytes that changed are now shown in 32 turns or fewer, against 40 to 324
  before. They change on their own: FFD092 changed in 1,440 idle windows out of 1,476 changes,
  FFD03E in 675 of 687, FFD038 in 596 of 610. That fits the bench's townspeople ("the memory changes
  are just from game animation (NPCs walking)"). FFD091 (187 → 72) and FFFDF2 (132 → 76) are still
  shown in many turns.
- Not verified: the bench's name-screen cursor (FFD090/FFD091). In the replay FFD090 changed once and
  FFD091 changed on its own (200 idle windows for 201 changes). So the replay did not reproduce that
  screen, and this measurement cannot say whether it stays visible. A cursor that moves only when
  pressed stays visible by construction: see the Pokémon menu cursor and position bytes.

Pokémon:

- Position and map bytes are shown more often, because the flood is shorter: player_y 373 → 436 of
  959 changes, player_x 428 → 481 of 792, current_map 51 → 65 of 127.
- Menu cursor about the same: CC24 86 → 85, CC25 88 → 85, CC26 144 → 144 (summed 73.3% → 72.4%).
  These bytes changed in 31-34 idle windows. Why they change with nothing pressed was not
  investigated.
- The audio-like bytes the bot quoted most are now hidden: C0D6 (1,222 → 9 shown), C0D7 (1,150 → 7),
  C00B (997 → 25). They changed in most idle windows.
- Over the cap: only 52.8% → 49.9%. The median changed bytes rises 109 → 145, because quiet turns
  whose only changes were these bytes now have no list at all (with a section: 3,686 → 2,949).
  Pokémon floods are tile and screen buffers that menus, text boxes and map loads rewrite after the
  bot's own presses. They respond to the bot, so the noise filter rightly keeps them. The flood
  summary handles them.
- Sensitivity: idle_min 1 or 2 hides more of the menu cursor (45.9% and 67.3%, against 72.4% at 3).
  idle_min 4 or 5 lets more Genesis noise back (over the cap 29.1% and 31.2%, against 26.9%). 3 is
  the lowest value that keeps the Pokémon menu cursor.

## Limits

- The replay starts at power-on with the run's presses at the run's timing. The games diverge from
  the live runs, so this is bot-like RAM, not the live RAM. Not measured live: nothing was deployed.
- The first 3 idle pairs after a restart are not there yet. The pairs live in memory, like the turn
  snapshots.
- A byte that changes on its own only rarely (fewer than 3 of 20 turns) is still shown.
- In a flood, the list shows the 40 most isolated bytes. Adjacent state bytes, such as the 4 Pokémon
  position bytes, lose to lone bytes there. That is a separate change to `format_changes`.

## Rerun

```
# live prompt statistics (copy the runs from apple first: runs/<id>/ and /Volumes/Data/pimlo/history/<id>/ into <DIR>/<id>/run and <DIR>/<id>/history)
uv run python docs/measurements/memory_noise_prompts.py --run <DIR>/ps2-ornith-qwen-2h-bench-20261111-010348 --run <DIR>/pure-ornith-2h-bench-20261110-201030 --out <OUT>/prompts
# replay (Genesis ROM: apple ~/.local/share/pimlo/roms/phantasy_star_ii.md)
uv run python docs/measurements/memory_noise_sim.py --game PhantasyStarII-Genesis-v0 --integration src/pimlo/games/phantasy_star_ii/integration/PhantasyStarII-Genesis-v0 --rom <phantasy_star_ii.md> --history <DIR>/ps2-ornith-qwen-2h-bench-20261111-010348/history --out <SIM>/ps2
uv run python docs/measurements/memory_noise_sim.py --game PokemonRed-GameBoy --integration src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy --rom ~/.local/share/pimlo/roms/pokemon_red.gb --history <DIR>/pure-ornith-2h-bench-20261110-201030/history --out <SIM>/gb
# before/after
uv run python docs/measurements/memory_noise_eval.py --sim <SIM> --out <OUT>/eval
# tests
uv run pytest -q tests/test_memory.py tests/test_bot.py tests/test_slow_brain.py
```
