# Genesis smoke run: a second console end to end (2026-11-10)

**Question.** Does pimlo play a real game on a second console (Genesis) end to end, with no
game-specific code?

**Answer: yes, with one hand-made data folder.** Stable-retro has no integration for the owner's
game, so this change adds a data-only one (four files, no labels, no save state, no plug-in). With
it, pimlo boots the game from power-on. The brief, schema and memory map come from the Genesis
core, presses work, and new screens are counted. In 22 real turns (16 answered, 6 lost to aspen
contention) Ornith got through the intro and title screen to the NEW GAME / CONTINUE menu, then
spent the rest of its turns there. Findings F1-F12 list what breaks or reads wrong; nothing is
fixed here.

## ROM intake

- Source: `~/Desktop/Phantasy Star II (USA, Europe) (Rev A).zip` (owner-supplied), treated as untrusted:
  unzipped into a new empty scratch folder outside the repo; nothing was run from it. It holds one
  file, `Phantasy Star II (USA, Europe) (Rev A).md`, 786,432 bytes.
- pimlo's own matcher (`emulator.rom_sha1`, stable-retro's `groom_rom`):
  `0711080e968490a6b8c5fafbb9db3e62ba597231`, the No-Intro hash for this dump.
- No integration expects it: there is no `PhantasyStarII-Genesis*` folder in our pinned stable-retro
  (`stable` has 338 Genesis integrations, `contrib` 6, `experimental` 22), nor in upstream
  stable-retro `main`.
- Coordinator decision (option A): add a data-only integration at
  `src/pimlo/games/phantasy_star_ii/integration/PhantasyStarII-Genesis-v0/`:
  - `rom.sha` holds the hash above;
  - `data.json` is `{"info": {}}`, `metadata.json` is `{}`, and `scenario.json` is
    `{"reward": {}, "done": {}}`.
  - There is no `start.state` (the game boots from power-on), no RAM labels, no progress probe and
    no facts plug-in.
  - `tests/games/test_phantasy_star_ii_integration.py` checks that the folder is data only and that
    `find_game` matches it by the Rev A hash (with a patched hash; the ROM is never committed).

## Commands

Scratch folders only: `--data-dir` must be a new or empty folder outside `~/.local/share/pimlo` and
the repo. The harness
starts `pimlo.service --no-stream --no-laya` with a temporary `PIMLO_DATA_DIR`. It copies the ROM to
`<data-dir>/roms/` and points `PIMLO_PLANNER_URL` at a local server on 127.0.0.1. Both model roles
are `ornith-1.5-35b-a3b`. It stops the service by PID after N turns.

```bash
# stub LM: canned replies cycling START, START, A, DOWN, A, UP, START, C, B, RIGHT, LEFT, A
uv run python docs/measurements/genesis_smoke.py --mode stub --rom ROM.md --data-dir DIR --turns 30
# real turns: forwards only /v1/chat/completions to aspen, at most --cap of them
uv run python docs/measurements/genesis_smoke.py --mode aspen --rom ROM.md --data-dir DIR --turns 22 --cap 24
# contact sheets and turn table from each run's history archive
uv run python docs/measurements/genesis_contact_sheet.py ORNITH_DIR docs/measurements/2026-11-genesis-smoke-contact.png --cols 4
uv run python docs/measurements/genesis_contact_sheet.py STUB_DIR docs/measurements/2026-11-genesis-smoke-stub-contact.png --cols 8
```

In aspen mode the local server answers `GET /api/v1/models` itself (it reports Ornith as loaded) and
refuses every other non-chat POST, so pimlo's model manager can neither load nor unload anything on
aspen. Request headers (the API key) are forwarded, never written. aspen received 26 chat
requests in total: 4 in a first attempt that overflowed (F2), then 22.

## Results

| Check | Stub (30 turns) | Ornith (22 turns) |
|---|---|---|
| Turns answered / failed | 30 / 0 | 16 / 6 (all 6: aspen KV overflow, F2) |
| `fatal` events | 0 | 0 |
| Button enum in every request's reply schema | `B, A, MODE, START, UP, DOWN, LEFT, RIGHT, C, Y, X, Z` | same |
| First-seen screens | 11 of 31 turn screens | 7 of 22 |
| Facts block / dwell line in any prompt | absent | absent |
| Game probe (`progress.json`) | — | `"game_probe": false` |
| Emulated frames / seconds | — | 17,974 frames in 299.95 s = 59.92 fps |

No game-specific code path ran: the folder has no `progress_probe.json`, so no probe loaded, and no
prompt contains "Game facts" or "Time in this area". The model saw the game's name only because the
title screen draws it (turn 5).

### What the brief says (Ornith run, turn 1 system prompt, 8,843 characters)

Controls:

> Buttons: B, A, MODE, START, UP, DOWN, LEFT, RIGHT, C, Y, X, Z.

> A press is {"buttons": ["A"], "hold": 8, "wait": 4}. […] The game runs at 60 frames per second:
> hold is how many frames the buttons stay down (1-60; about 8 is a tap, longer keeps something
> going), and wait is how many frames to pause before the next press (0-120).

> Send up to 12 presses per turn in "presses"; they run in order. […] Your next screen is taken about
> half a second after your last press ends.

> A press can also repeat: {"buttons": ["RIGHT"], "repeat": 8} runs that press up to 8 times in a row
> (repeat is 1-16). After each time the game gets at least 16 frames to settle […]

Grid: "the current screen (with a faint grid every 32 pixels …)". At 320×224 that is 10 cells across
and 7 down.

Memory:

> "read": [{"start": "XXXXXX", "length": 16}] asks to see memory bytes, starting at the hex address
> you put in place of XXXXXX (6 hex digits, with or without 0x; up to 2048 bytes per turn) […] The
> readable addresses are FF0000-FFFFFF; a read that starts anywhere else is refused. […] Memory is
> read-only.

> {"op": "name", "name": "lowercase_name", "address": "XXXXXX"} names a memory byte […] as 6 hex
> digits.

All of these come from the core (`Platform`): 12 buttons, 59.92 fps, 320×224, one memory block of
64 KiB at `0xFF0000` (the Genesis work RAM). The frame timings are the same numbers as on the Game
Boy because both run at about 60 fps: settle 30, repeat settle 16, tap 8, hold up to 60, wait up to
120.

### Presses take effect (contact sheet)

![Ornith run, turns 1-22](2026-11-genesis-smoke-contact.png)

Each tile is the screen the model saw at the start of that turn, with what it then pressed; the
next tile is the result. The tiles are the history archive's frames, 160×112 (F10).

- T5 START on the title screen → T6 a menu window opens → T7 NEW GAME / CONTINUE / ERASE GAME.
- T12 DOWN → the red marker moves from NEW GAME to CONTINUE (T13-T19). T20 UP → it is back on NEW
  GAME (T21).
- T1-T4 are the animated intro: the screen changes every turn whatever is pressed. The model said so
  itself at T4.

Stub run (30 tiles; the 31st turn was cut off by the stop and has no archived frame): the canned
presses went further than Ornith.
- It went past the logo and the intro to message windows (T15-T18) and the NEW GAME menu (T19).
- Its C at T20 opened a message (T21), and from T22 a letter grid is on screen: name entry.
- 18 of 31 turn screens changed and 11 were new.

![Stub run, turns 1-30](2026-11-genesis-smoke-stub-contact.png)

### What the model did (Ornith, turns 1-22, quoted)

| Turn | Screen | Pressed | Latency s | Prompt tokens | Thought (first 120 characters) |
|---|---|---|---|---|---|
| 1 | new | START | 3.8 | 2965 | The screen is completely black with only the grid visible. Nothing has appeared yet - this could be a loading screen, ti |
| 2 | new | DOWN | 3.5 | 4318 | This looks like a planet selection or map screen showing three planets (blue top, green center, blue bottom). I need to |
| 3 | new | DOWN | 2.6 | 3311 | This is an animated space scene with planets and figures; pressing START then DOWN advanced from a prior screen into thi |
| 4 | new | UP | 4.5 | 4459 | This is an animated cinematic/intro screen with two red figures and three orbiting planets that move on their own, so th |
| 5 | new | START | 3.0 | 4332 | This is the Phantasy Star II title screen with 'PUSH START BUTTON' prompting me to begin. I'll press START to start the |
| 6 | new | A | 5.1 | 4452 | This looks like a text entry screen - there's a blue input box with a cursor (the L-shape) and I need to enter a name. T |
| 7 | new | A | 3.5 | 4601 | The menu now shows NEW GAME (highlighted in red), CONTINUE, and ERASE GAME; I need to start a new game by confirming NEW |
| 8 | seen 1x | A | 2.9 | 3719 | The menu has returned to the title screen with NEW GAME selected (red marker), so my earlier START press brought me back |
| 9 | seen 2x | A | 2.7 | 3686 | I'm back on the main menu showing NEW GAME/CONTINUE/ERASE GAME; the selection cursor appears to be at NEW GAME (top). I |
| 10 | seen 3x | A | 7.1 | 3743 | I'm back on the title menu with NEW GAME selected (red highlight). The memory changes suggest something animated/changed |
| 11 | seen 4x | START | 2.8 | 3623 | I'm back on the main menu with NEW GAME selected; my previous A presses did nothing (screen unchanged), so I need to con |
| 12 | seen 5x | DOWN | 6.8 | 3662 | I'm back on the title menu showing NEW GAME/CONTINUE/ERASE GAME; the selection cursor appears to be on NEW GAME at top. |
| 13-18 | seen 6-11x | failed | - | - | Context size has been exceeded / failed to process mtmd chunk (F2) |
| 19 | seen 12x | A | 6.7 | 3587 | The cursor has moved to CONTINUE (from NEW GAME), confirming DOWN works even though the screen didn't visibly change in |
| 20 | seen 13x | UP | 5.5 | 3656 | The cursor has moved to CONTINUE (it was on NEW GAME before), so DOWN/UP do navigate the menu even though the screen loo |
| 21 | seen 14x | A | 2.9 | 3843 | Still on the title menu; my last START+A didn't advance to a new screen despite the screen changing (likely background a |
| 22 | seen 15x | A | 3.2 | 3737 | I'm back on the title/menu screen with NEW GAME/CONTINUE/ERASE GAME options and the cursor appears at NEW GAME; my previ |

- Prompt tokens per answered turn: 2,965-4,601 (median 3,728).
- Latency: 2.6-7.1 s.
- Its one notebook entry is a misreading of the empty menu window at T6: "This is a text entry screen
  with a blue box and cursor; I need to type the name 'pimlo'".
- T19 used the memory list: "the memory bytes D0FB and D12B changed from 4→6 which is likely the
  selection index".
- It pressed A six times on the NEW GAME menu (T7-T10, T21, T22), and A never started a game. The action-memory line listed B,
  C and the other buttons as "not pressed on their own on this screen yet", and it tried none of
  them. C is the button that took the stub's run on from the same menu. That is the struggle, not a
  harness fault.

## Findings (nothing fixed here)

**F1. This game needed a hand-made integration with nothing game-specific in it. pimlo could make
one itself for any ROM whose console has a core.**
- What it takes: everything pimlo uses at run time comes from the core: the buttons, fps, screen
  size and memory map (`Platform`).
  - Today pimlo takes the console from the integration folder's name (`emulator.core_system`).
  - For a bare ROM, stable-retro can name the console from the file extension
    (`stable_retro.get_romfile_system`, via `EMU_EXTENSIONS`). pimlo does not call it yet.
  - Product code never reads `data.json` labels (`.ram(` is banned by
    `tests/test_no_game_knowledge.py`).
  - A save state is optional: from power-on the bot does every step itself, which suits owner rule
    1.
  - So a generic step could hash each unmatched file in `roms/` with `groom_rom` and write a
    `<Name>-<System>-v0/` folder (the hash plus the three empty JSON files) under a pimlo-owned data
    folder. `runs.game_roots()` would have to search that folder too; today it searches only
    `src/pimlo/games` and stable-retro's data. We estimate that at about 30-50 lines plus tests.
- Limits:
  - extensions outside `EMU_EXTENSIONS` (`.bin`, `.gen`, `.smc`, `.zip`) need a mapping or a rename,
    and `.bin` is ambiguous across consoles;
  - archives must be unpacked as untrusted data first;
  - the game id would come from the file name;
  - a stable-retro integration with the same hash should win;
  - such games get no facts plug-in or progress probe;
  - consoles other than the Game Boy get the core's whole memory map (`emulator.MEMORY_MAPS` narrows
    only the Game Boy).
- Not built.

**F2. A second client on aspen's Ornith overflows its shared context and kills live turns.**
- Ornith is loaded with an 8,192-token context and parallel 4, and the four slots share one KV cache.
  apple's Pokémon turns use about 4.7-5.8k tokens each and keep Ornith busy almost continuously.
- A concurrent request of about 3-5k tokens runs the shared cache out ("Context size has been
  exceeded", or "failed to process mtmd chunk" while the image is being read). The overflow fails
  both requests, not just the newcomer's.
- At 23:50:11, 23:50:21 and 23:50:59 the first smoke attempt cost apple about 3 turns (paired
  `send_error` task ids in LM Studio's log). From 23:58 to 00:00 the 6 failed smoke turns overlapped
  apple again (F3).
- Any bench, scout or smoke run against the live model has this risk. Running one needs the live bot
  paused, a separate model instance or more context.

**F3. apple-side bug: a paused run resumes playing after a service restart while `/status` still says
paused.**
- apple was paused for this run at 23:56:28, and a deploy restarted its service at 23:57:54.
- `/status` kept reporting `paused=true`, but the bot played 65 turns until it was resumed at
  00:02:21. It overlapped smoke turns 13-18.
- The model load seen on aspen at 23:58:10 was apple's pimlo loading qwen3.8-27b for an escalation
  switch, not this harness. Reported by the coordinator.
- In the code, the pause flag lives only in memory (`bot.py` starts `_paused = False`), so a restart
  forgets a pause. `/status` reads that same flag. Why it still showed `paused=true` (a stale page,
  or another source) was not checked here.

**F4. A Genesis screenshot costs about three times the image tokens of a Game Boy one.**
- `screen.grid_png` scales every screen ×3: 480×432 for 160×144, but 960×672 for 320×224.
- In LM Studio's log the Genesis image arrived as a 512 + 118-token chunk, against 210 tokens for
  apple's Game Boy image. With a fresh notebook the Genesis prompts were already 3.0-4.6k tokens.
- A fixed upscale suits small screens but triples the image cost here, and it eats into Ornith's
  8,192 context as the notebook grows.

**F5. Memory diffs are flooded on every scene change.**
- The readable window is right: 64 KiB of work RAM at `FF0000-FFFFFF`.
- Genesis games keep graphics buffers in work RAM, so each transition changes thousands of bytes:
  - in 5 of 21 Ornith turns, "… and 7076 more", 4087, 97, 3842 and 128;
  - in 9 of 29 stub turns, up to 4,906.
- The list then shows only the first 80 bytes, sorted by address from `0xFF0000` up, which are
  buffer bytes rather than state.
- The noise filter learns bytes that change on their own over many turns. A one-off burst passes
  straight through it.
- On quiet menu turns the list was short (2-19 bytes) and the model used it (T19).

**F6. A blinking cursor is caught lit or unlit at random.**
- The menu marker blinks. The screenshot taken half a second after the last press shows it red on
  some turns and absent on others (contact sheet T9 and T11 against T10 and T12).
- The model kept writing "the cursor appears to be at NEW GAME". The screen fingerprint correctly
  treats both phases as the same screen.
- This is generic: any game with a blinking cursor will do it. The settle time is not the cause;
  the screen is never still.

**F7. The intro animates without input.** T1-T4 always read "screen changed: yes", and a repeat
press there would run to its limit. The brief already warns about this, and the model noticed it
(T4). Expected, not a bug.

**F8. The model misread an opening window.** At T6 an empty blue window (the menu drawing in)
became a notebook belief about a name-entry screen. One 0.5 s screenshot caught a transition frame.
This is generic to animated menus.

**F9. Model addresses drop the `FF` prefix in prose.** It wrote "D0FB and D12B" for `0xFFD0FB` and
`0xFFD12B`. It sent no read or name ops this run, so no refusal was seen. `notebook.parse_address`
accepts 1 to 6 hex digits, so "D0FB" would parse as `0x00D0FB`. It would then be refused because
that address is outside the readable `FF0000-FFFFFF`, and the refusal message would not point at the
missing prefix.

**F10. The history archive halves Genesis frames.** `history.thumbnail` caps archived frames at 256
px wide, so a 320×224 frame is stored as 160×112 (every second pixel). `pimlo.replay` and this
contact sheet lose the menu text. AGENTS.md calls the archived frame "lossless". It is lossless
only up to 256 px wide.

**F11. README is stale.** It says "Only Game Boy games are enabled until the button set is
generalised". The run picker now accepts any game whose console has a core (`Game.supported`), as
this run shows.

**F12. Not covered by this smoke:**
- the stream overlay with a 320×224 frame, and Genesis audio on stream (`--no-stream`);
- the fast loop (`--no-laya`);
- a save and continue;
- runs longer than 22 turns (notebook growth against F2/F4).

## Making it playable on apple (steps, not done)

1. Merge this PR to `main` (owner). The integration folder ships in `src/pimlo/games/`, which
   `runs.game_roots()` already searches.
2. Deploy on apple as usual: `cd ~/code/pimlo && git pull && launchctl kickstart -k
   gui/$(id -u)/com.bcraig.pimlo.agent`. No dependency changes, so `uv sync` is not needed.
   Confirm the core exists:
   `uv run python -c "import stable_retro; print(stable_retro.get_system_info('Genesis'))"`.
3. Copy the extracted `.md` file, not the zip, into apple's ROMs folder. That is the folder of
   `PIMLO_ROM_PATH`, which defaults to `~/.local/share/pimlo/roms` (Pokémon's ROM lives there). Any
   file name works, because games are matched by SHA-1:
   `scp "Phantasy Star II (USA, Europe) (Rev A).md" apple.local.example.com:~/.local/share/pimlo/roms/phantasy_star_ii.md`.
4. Admin page → Runs → Rescan, then create a run for `PhantasyStarII-Genesis-v0` and switch to it.
   The switch saves a snapshot and restarts, about 25-35 s off air.
5. Before leaving it on air:
   - nothing else should be using aspen's Ornith (F2);
   - check the overlay renders a 320×224 frame and the stream carries Genesis audio (F12);
   - Pokémon facts switches do not apply: this game has no plug-in, so no facts block appears
     whatever the `facts_*` settings say.
