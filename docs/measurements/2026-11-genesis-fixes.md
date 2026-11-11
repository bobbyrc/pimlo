# Genesis fixes: image scale, memory-diff floods, archive frames (2026-11-11)

Three fixes from the Genesis smoke run (F4, F5, F10). Screenshots now scale to about the Game Boy
image size, memory-diff lists stay short on scene changes, and archived frames keep full 320×224
pixels. The Game Boy screenshot and its memory list are unchanged, except that a flood summary now
replaces the list past 80 bytes. Token figures are estimates from two logged images, not new model calls.

## Image scale (F4)

The rule: the screen is scaled by the integer `k` nearest the scale that would make it 480×432, where
`k = round(sqrt(480*432 / (w*h)))`, clamped to at most ×3 and at least ×1 (`screen.scale_for`).

Why an integer: every game pixel stays a whole square, and the grid lines sit on pixel edges. The
grid is still drawn every `grid_px` game pixels, so the brief's grid text stays true.

Image size and estimated image tokens (from `genesis_fixes_render.py`):

| screen | old scale | old image | old tokens | new scale | new image | new tokens |
|---|---|---|---|---|---|---|
| 160×144 | ×3 | 480×432 | 202 | ×3 | 480×432 | 202 |
| 320×224 | ×3 | 960×672 | 630 | ×2 | 640×448 | 280 |
| 256×224 | ×3 | 768×672 | 504 | ×2 | 512×448 | 224 |
| 256×240 | ×3 | 768×720 | 540 | ×2 | 512×480 | 240 |
| 240×160 | ×3 | 720×480 | 338 | ×2 | 480×320 | 150 |

Tokens are `round(w*h/1024)`. The calibration is two logged LM Studio images: 480×432 cost 210
tokens and 960×672 cost 630 (512 + 118). The formula gives 202 and 630. The 210 is what was logged,
so the 160×144 figure is about 8 tokens low. These are estimates, not measured on the new sizes.

The Game Boy image does not change. At 160×144 `scale_for` returns ×3, the same as before. Checked
by comparing the old and new `grid_png(frame, every=16)` output on a real Game Boy frame and on a
random frame: the bytes are identical. `tests/test_screen.py::test_grid_png_size_and_grid_only`
checks the size (432×480) and the grid lines, not the bytes.

## Memory-diff floods (F5)

Evidence. 400 simulated turns per game, with a fixed press cycle: an 8-frame press, then 60 idle
frames. The noise filter runs over the last 20 turn snapshots, as in the bot.

| | 320×224 game | 160×144 game |
|---|---|---|
| turns with > 80 changed bytes | 7 of 399 | 180 of 399 |
| largest | 7,117 | 2,245 |
| quiet turns (≤ 80): median changed bytes / median lone bytes | 11 / 6 | 7 / 3 |
| biggest flood: bytes in strictly adjacent runs of 8+ | 5,860 of 7,117 | 2,165 of 2,245 |

In the biggest 320×224 flood, the lowest-address lone bytes were 4-bit pixel values (00→aa, 00→0a,
00→a0, and so on). That is graphics data, with unchanged zero bytes between the changed ones. So
strict adjacency leaves 1,257 bytes outside blocks. If a block may hold up to 2 unchanged bytes
between neighbours, 257 are left. The other floods leave 50 and 119 on the 320×224 game, and 69, 31
and 61 on the 160×144 game.

The rule:
- Up to 80 changed bytes: the list is the same as before, one line per byte, by address.
- Past 80: the count. Then the blocks (8 or more changed bytes, at most 2 unchanged bytes between
  neighbours), with the 3 largest as address ranges. Then the 40 other bytes with the fewest changed
  bytes close by, listed by address (`cap // 2`).

Why: buffers change in blocks. State bytes mostly change alone. The summary is bounded: at most 43
lines, against 81 before.

Limits. The summary cannot tell state from buffers with certainty. On the largest floods, lone
graphics bytes can still fill the 40 lines. The 160×144 game also crosses 80 often (180 of 399
turns in this press cycle), so it gets the summary too. Its old list showed the 80 lowest addresses.

Before and after, for `ps2/big_6.npz` (7,117 changed bytes). This is the full `turn_memory` section
as the prompt shows it.

Before (the old list, cap 80):

```text
Memory bytes that changed since your last turn (old → new; bytes that change on their own are hidden):
0xFF0000: 0 → 170
0xFF0002: 0 → 10
0xFF0007: 0 → 160
0xFF000A: 0 → 160
0xFF000B: 0 → 10
0xFF000E: 0 → 170
0xFF0012: 0 → 8
0xFF001E: 0 → 10
0xFF0020: 0 → 170
0xFF0021: 0 → 8
0xFF0022: 0 → 167
0xFF0023: 0 → 170
0xFF0024: 0 → 138
0xFF0025: 0 → 160
0xFF0026: 0 → 170
0xFF0027: 0 → 119
0xFF0028: 0 → 136
0xFF0029: 0 → 10
0xFF002A: 0 → 138
0xFF002B: 0 → 167
0xFF002C: 0 → 136
0xFF002D: 0 → 10
0xFF002E: 0 → 136
0xFF002F: 0 → 167
0xFF0030: 0 → 167
0xFF0031: 0 → 160
0xFF0032: 0 → 120
0xFF0033: 0 → 138
0xFF0034: 0 → 167
0xFF0035: 0 → 128
0xFF0036: 0 → 120
0xFF0037: 0 → 138
0xFF0038: 0 → 170
0xFF0039: 0 → 138
0xFF003A: 0 → 120
0xFF003B: 0 → 122
0xFF003C: 0 → 170
0xFF003D: 0 → 138
0xFF003E: 0 → 167
0xFF003F: 0 → 122
0xFF0040: 0 → 10
0xFF0041: 0 → 138
0xFF0042: 0 → 136
0xFF0043: 0 → 169
0xFF0044: 0 → 128
0xFF0045: 0 → 102
0xFF0046: 0 → 152
0xFF0047: 0 → 169
0xFF0048: 0 → 136
0xFF0049: 0 → 134
0xFF004A: 0 → 153
0xFF004C: 0 → 104
0xFF004D: 0 → 136
0xFF004E: 0 → 10
0xFF004F: 0 → 136
0xFF0050: 0 → 134
0xFF0051: 0 → 168
0xFF0052: 0 → 136
0xFF0053: 0 → 104
0xFF0054: 0 → 136
0xFF0055: 0 → 135
0xFF0056: 0 → 104
0xFF0057: 0 → 102
0xFF0058: 0 → 168
0xFF0059: 0 → 136
0xFF005A: 0 → 150
0xFF005B: 0 → 136
0xFF005C: 0 → 138
0xFF005D: 0 → 136
0xFF005E: 0 → 137
0xFF005F: 0 → 120
0xFF0060: 0 → 169
0xFF0061: 0 → 160
0xFF0062: 0 → 121
0xFF0063: 0 → 121
0xFF0064: 0 → 170
0xFF0065: 0 → 128
0xFF0066: 0 → 121
0xFF0067: 0 → 121
0xFF0068: 0 → 8
… and 7037 more
```

After (the summary):

```text
Memory bytes that changed since your last turn (old → new; bytes that change on their own are hidden):
7117 bytes changed, too many to list one by one.
6860 of them are in 93 blocks of 8 or more changed bytes close together; largest: 0xFF02AD-0xFF0410 (329), 0xFF1080-0xFF11BA (308), 0xFF0440-0xFF0581 (305)
The 40 most isolated of the other 257 (fewest changed bytes close by), by address:
0xFF0012: 0 → 8
0xFF0124: 0 → 170
0xFF0151: 0 → 10
0xFF015C: 0 → 160
0xFF017A: 0 → 8
0xFF0414: 0 → 160
0xFF0418: 0 → 160
0xFF041C: 0 → 160
0xFF042E: 0 → 9
0xFF0585: 0 → 154
0xFF0589: 0 → 154
0xFF058D: 0 → 160
0xFF0598: 0 → 160
0xFF05AA: 0 → 8
0xFF05C2: 0 → 10
0xFF0705: 0 → 169
0xFF0719: 0 → 10
0xFF071D: 0 → 169
0xFF0881: 0 → 144
0xFF08CA: 0 → 9
0xFF08CE: 0 → 9
0xFF08D2: 0 → 9
0xFF09E5: 0 → 128
0xFF09E9: 0 → 128
0xFF09ED: 0 → 128
0xFF0ACD: 0 → 10
0xFF0AD1: 0 → 10
0xFF0B45: 0 → 128
0xFF0B49: 0 → 80
0xFF0B4D: 0 → 128
0xFF0C2C: 0 → 160
0xFF0C31: 0 → 10
0xFF0C35: 0 → 10
0xFF0C45: 0 → 9
0xFF0C4A: 0 → 10
0xFF0CFD: 0 → 160
0xFF0D02: 0 → 152
0xFF0D51: 0 → 138
0xFF0D55: 0 → 160
0xFF102D: 0 → 153
```

Lines and characters per file (old list vs summary):

| file | changed bytes | old lines | old chars | new lines | new chars |
|---|---|---|---|---|---|
| ps2/big_13 | 4,184 | 81 | 1,483 | 43 | 1,014 |
| ps2/big_15 | 3,793 | 81 | 1,384 | 43 | 981 |
| ps2/big_6 | 7,117 | 81 | 1,442 | 43 | 982 |
| gb/big_109 | 2,245 | 81 | 1,291 | 43 | 883 |
| gb/big_14 | 1,333 | 81 | 1,318 | 34 | 714 |
| gb/big_6 | 454 | 81 | 1,252 | 43 | 877 |

## Archive frames (F10)

`history.MAX_THUMB_W/H` went from 256×240 to 640×480. Frames up to that size are archived at full
size. Larger frames still keep every k-th pixel. Before, a 320×224 frame was stored at 160×112.

Archived PNG sizes (`frame_png`):

| file | full frame | every 2nd pixel (what the old cap stored at 320 wide) |
|---|---|---|
| ps2/big_6 (320×224) | 7,511 bytes | 2,257 bytes |
| ps2/big_13 (320×224) | 15,217 bytes | 5,136 bytes |
| ps2/big_15 (320×224) | 258 bytes | 176 bytes |
| gb/big_109 (160×144) | 813 bytes | 406 bytes (the old cap did not halve 160-wide frames) |
| gb/big_14 (160×144) | 968 bytes | 402 bytes (same note) |
| gb/big_6 (160×144) | 686 bytes | 294 bytes (same note) |

The halved column only matters for the 320×224 game. The 160×144 frames were never halved.

## README (F11)

The stale "Only Game Boy games are enabled" sentence is replaced by what is playable now: a game
needs a stable-retro integration and a core for its console. The README edit was already in the
working tree when this change started. This change did not edit README.md.

## Rerun

```bash
# memory-diff data, both games (commands from the docstring of memdiff_runs.py)
uv run python docs/measurements/memdiff_runs.py --game PhantasyStarII-Genesis-v0 \
  --integration src/pimlo/games/phantasy_star_ii/integration/PhantasyStarII-Genesis-v0 \
  --rom "<extracted Phantasy Star II .md path>" --out <DIR>/ps2 --turns 400
uv run python docs/measurements/memdiff_runs.py --game PokemonRed-GameBoy \
  --integration src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy \
  --rom "$(uv run python -c 'from pimlo.config import load_settings; print(load_settings().rom_path)')" \
  --out <DIR>/gb --turns 400

# render the comparison from the saved data (prints only)
uv run python docs/measurements/genesis_fixes_render.py --data <DIR>

# tests
uv run pytest -q tests/test_screen.py tests/test_memory.py tests/test_history.py
```
