# Game facts (2026-11-10)

Owner ruling 2026-11-10: the model may be given plain facts about the current game state, each behind
its own run setting, so it can tell who it is, where it is, and that it has been in one corner for a
long time. Facts describe; they never advise. The end goal stays that the bot works these out from the
video, so every fact can be switched off.

## What the model sees

One block per turn, after the screen lines. Captured from a local `--no-stream` run against a stub
model (it presses DOWN every turn), resumed from the Pallet Town test save state, default switches:

```
Game facts (read from the game's memory):
- Location: Pallet Town, x 18, y 16 (x counts right, y counts down)
- You: the figure at grid cell (4, 4), facing down
- Party: 1 in party; lead Charmander level 6, HP 21/21
- Time here: 5 min (155 turns) in this area; last 155 turns: 13 positions, mostly x 18, y 16 (143×)
```

The stub walked down until something blocked it, then stood there: 143 of the last 155 turns on one
spot is exactly the "walking in the same corner for hours" signal the dwell line is for.

Size: 315 characters, about 80 tokens at 4 characters per token. That is above the 30-60 the brief
aimed for; the default four lines are the owner's list, and each can be switched off. The optional
money, badges and battle lines (off by default) add about 5 tokens each.

The brief (system prompt) gains one mention in its list of inputs and one sentence in EVIDENCE: the
lines are read from the game's memory, describe the present only and never say what to do, and grid
cells are counted (column, row) from (0, 0) at the top left. Both are removed while every `facts_*`
switch is off.

## Where the facts come from

- Game side (`src/pimlo/games/pokemon_red/progress.py`): the existing progress probe returns `facts`
  (`{key, label, value}` strings) and `xy` alongside its other results. Product code renders whatever
  the game supplies (`src/pimlo/game_facts.py`) and contains no game words.
- Player marker: the player sprite's screen position (`wSpritePlayerStateData1XPixels`/`YPixels`,
  image index, facing direction; pret/pokered symbols, generated into `tables.py`). The grid cell is
  the one holding the sprite's centre. Left out while the image index is 0xFF (sprite not drawn, e.g.
  under the save menu) or in battle.
- Dwell (product side, generic): per turn, the probe's area id and x/y; resets when the area id
  changes; counts positions over the last 200 turns in the area. Kept in memory: a restart starts it
  again.
- Facts never feed the stuck flag, action memory or the notebook.

## Toggles

Fixed run settings, one per fact: `facts_location`, `facts_party`, `facts_player_marker`, `facts_dwell`
(on), `facts_money`, `facts_badges`, `facts_battle` (off). Fixed keys, rather than keys each game
declares, because the settings store and the admin endpoint validate against `run_settings.DEFAULTS`,
the admin page must list switches even when no probe is loaded, and the admin switch list is a static
array. Cost: a new game's new fact needs one entry in `DEFAULTS` and one in `admin_static/app.js`; a
game fact with no matching setting is never shown. A flip applies from the next turn (checked live:
turning `facts_location` off removed the Location line from the next prompt).

Admin switches: `2026-11-game-facts-admin.png`.

## Verification

- Real save states (`rom` tests in `tests/games/pokemon_red/test_pokemon_progress.py`):
  - integration `start.state`: location "Reds House 2F, x ...", marker "(4, 4), facing up", party none;
  - `pallet-town.state.gz`: location "Pallet Town, x 18, y 4", marker "(4, 4), facing down", party
    "1 in party; lead Charmander level 6, HP ...";
  - `oaks-lab-starter.state.gz` (save menu open, sprite not drawn): no marker.
  - The marker is cross-checked against the shadow OAM (what the screen draws): the player's four
    8x8 sprites sit in cell (4, 4) on the first two states and off screen on the third. The rendered
    frames were also checked by eye: the figure is in column 4, row 4.
- Fresh run from power-on: the probe is not valid on the title screen, so no block is shown and the
  brief keeps its generic sentence only.

Rerun:

```
uv run pytest -q tests/test_game_facts.py tests/test_progress.py tests/test_bot.py -k "fact or dwell or probe"
uv run pytest -q -m rom tests/games/pokemon_red
```

The live capture used a throwaway stub OpenAI-style server on 127.0.0.1 answering every turn with a
DOWN press, `PIMLO_DATA_DIR` in a temp folder, `PIMLO_PLANNER_URL` pointed at the stub, and
`python -m pimlo.service --no-stream --no-laya`, with the Pallet Town state copied into the run as its
newest `snapshot-*.state` so the bot resumed there.

## Wording v2 (2026-11-10)

Why: in run `9b-facts-2h-bench-20261110-122605` (slow model `ternary-bonsai-2-9b`), 508 of 930 thoughts
with the block said "I am at (4,4)": the model took the screen grid cell of its own figure as its position.
That cell never changes in the overworld, because the view follows the player, so the model believed it was
not moving. It also read map x/y as a screen cell (a goal "interact at (0,2)" meant map x 0, y 2). The time
line was used in 3 thoughts.

Changes (keys and switches unchanged):
- Location: labelled "Position on the map"; values say "map x"/"map y" and how a step changes them.
- Player marker: labelled "You in the picture"; the cell is written "grid column 4, row 4", never as a
  bracketed pair, and the line says the cell stays the same as you walk while map x and y change.
- Dwell (`turn_fact_dwell` prompt, same id and placeholders, so an override still loads): "Time on this
  map", the count of different map positions over the last turns, and "map x"/"map y".

Before (live prompt, Reds House 1F):

```
Game facts (read from the game's memory):
- Location: Reds House 1F, x 0, y 2 (x counts right, y counts down)
- You: the figure at grid cell (4, 4), facing left
- Party: none
- Time here: 2 min (37 turns) in this area; last 37 turns: 15 positions, mostly x 0, y 2 (11×)
```

After (rendered by `probe()` from `pallet-town.state.gz`, dwell numbers made up):

```
Game facts (read from the game's memory):
- Position on the map: Pallet Town, map x 18, map y 4 (one step right adds 1 to map x, one step down adds 1 to map y)
- You in the picture: the figure in grid column 4, row 4, facing down; the view follows you, so this cell stays the same as you walk and your steps show in map x and y
- Party: 1 in party; lead Charmander level 6, HP 21/21
- Time on this map: 3 min (64 turns); in the last 64 turns you stood on 13 different map positions, most often map x 18, map y 4 (26 turns)
```

9B check (19 calls on aspen, reasoning off): the live run's last prompt and screenshot, with only the facts
block swapped. Counted per thought: says "(4,4)"/"4,4"/"column 4"; cites the map position; cites the time
line.

| Arm | Calls | Grid cell quoted as position | Map position cited | Time line cited |
|---|---|---|---|---|
| old block | 7 | 4 ("I am at (4,4)") | 1 | 0 |
| new block | 7 | 0 (but 6 said "I am at (4,5)") | 1 ("map x 0, y 2") | 0 |
| new block, notebook lines with "(a,b)" removed | 5 | 2 ("I am at (4,4) facing left") | 0 | 0 |

Reading: the run's notebook was already full of screen cells the old wording had taught it ("b16 From
(4,5) pressing LEFT...", "p37 Player at (4,4)..."), and its recent-turns list repeats them, so the new arm
copied "(4,5)" from the notebook instead of "(4,4)" from the facts. This one prompt cannot show whether the
new wording stops the habit; a fresh run from power-on with the new wording is the real test. The time line
stayed unused in all 19.

Rerun: `uv run python facts_ab.py <dir with last_prompt.json and turn.png> 7` (scratch script, not
committed: it replaces the facts block in `last_prompt.json`'s user text, sends system, user and
`turn.png` through `PlannerClient.complete_json` with `slow_brain.SCHEMA`, `MAX_REPLY_TOKENS` and
`reasoning="off"` to `http://100.64.0.1:1234`, and regex-counts each thought).
