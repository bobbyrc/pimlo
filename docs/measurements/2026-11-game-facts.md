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
