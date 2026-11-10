"""Generate tables.py from the pret/pokered disassembly.

Run: uv run python -m pimlo.games.pokemon_red.gen_tables

Fetches pinned pokered files over HTTPS (stdlib only), checks every value the progress probe
depends on against known facts, and only then writes tables.py next to this file.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

CONSTANTS_COMMIT = "0dbf95cd12f5b1511c62ce69efe283000f780a8f"
SYMBOLS_COMMIT = "bd77855a9f6407f47d61d94c5eefff7ac83c05a5"
_RAW = "https://raw.githubusercontent.com/pret/pokered"

_SYMBOL_NAMES = {
    "wIsInBattle", "wPartyCount", "wPartySpecies", "wPartyMon1HP", "wPartyMon1Level",
    "wPartyMon1MaxHP", "wPartyMon2", "wPartyMon1", "wPokedexOwned", "wPokedexSeen",
    "wPlayerMoney", "wObtainedBadges", "wCurMap", "wYCoord", "wXCoord", "wTownVisitedFlag",
    "wEventFlags", "wPlayTimeHours", "wPlayTimeMinutes", "wPlayTimeSeconds",
    "wStatusFlags6", "wPlayerName",
    "wSpritePlayerStateData1ImageIndex", "wSpritePlayerStateData1YPixels",
    "wSpritePlayerStateData1XPixels", "wSpritePlayerStateData1FacingDirection", "wShadowOAM",
}  # fmt: skip

_OUT = Path(__file__).with_name("tables.py")


def _fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read().decode("utf-8")


def _label_word(word: str) -> str:
    return word if re.fullmatch(r"B?\d+F|SS|HM\d+", word) else word.capitalize()


def _eval_num(expr: str) -> int:
    """Evaluate `$XX` / decimal literals joined by + or -, e.g. `$F0 - 2`."""
    text = re.sub(r"\$([0-9A-Fa-f]+)", r"0x\1", expr.strip())
    num = r"(?:0x[0-9A-Fa-f]+|\d+)"
    if not re.fullmatch(rf"{num}(?:\s*[-+]\s*{num})*", text):
        raise ValueError(f"unsupported constant expression: {expr!r}")
    return eval(text, {"__builtins__": {}})


def _code(line: str) -> str:
    return line.split(";", 1)[0].strip()


def _comment_index(line: str) -> int | None:
    match = re.search(r";\s*\$([0-9A-Fa-f]+)", line)
    return int(match.group(1), 16) if match else None


def parse_maps(text: str) -> tuple[dict[int, str], dict[str, int]]:
    names: dict[int, str] = {}
    ids: dict[str, int] = {}
    counter = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        code = _code(line)
        if code == "const_def":
            counter = 0
            continue
        match = re.fullmatch(r"map_const\s+(\w+)\s*,\s*\d+\s*,\s*\d+", code)
        if not match:
            continue
        name = match.group(1)
        comment = _comment_index(line)
        if comment is not None and comment != counter:
            raise AssertionError(
                f"map_constants.asm:{lineno} {name} is {counter}, comment says ${comment:02X}"
            )
        names[counter] = " ".join(_label_word(w) for w in name.split("_"))
        ids[name] = counter
        counter += 1
    return names, ids


def parse_species(text: str) -> dict[int, str]:
    names: dict[int, str] = {}
    counter = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        code = _code(line)
        if re.fullmatch(r"DEF NUM_POKEMON_INDEXES\b.*", code):
            break
        if code == "const_def":
            counter = 0
            continue
        if code == "const_skip":
            counter += 1
            continue
        match = re.fullmatch(r"const\s+(\w+)", code)
        if not match:
            continue
        name = match.group(1)
        comment = _comment_index(line)
        if comment is not None and comment != counter:
            raise AssertionError(
                f"pokemon_constants.asm:{lineno} {name} is {counter}, comment says ${comment:02X}"
            )
        if not name.startswith(("NO_MON", "MISSINGNO")):
            names[counter] = " ".join(w.capitalize() for w in name.split("_"))
        counter += 1
    return names


def parse_events(text: str) -> dict[str, int]:
    flags: dict[str, int] = {}
    counter = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        code = _code(line)
        if not code:
            continue
        head, _, rest = code.partition(" ")
        if code == "const_def":
            counter = 0
        elif head == "const_next":
            counter = _eval_num(rest)
        elif code == "const_skip":
            counter += 1
        elif head == "const_skip":
            counter += _eval_num(rest)
        elif head == "const":
            name = rest.strip()
            if not re.fullmatch(r"\w+", name) or name in flags:
                raise ValueError(
                    f"event_constants.asm:{lineno}: bad or duplicate const {name!r}"
                )
            flags[name] = counter
            counter += 1
        elif head.startswith("const"):
            raise ValueError(
                f"event_constants.asm:{lineno}: unknown directive {code!r}"
            )
        else:
            print(
                f"ignored event_constants.asm:{lineno}: {line.strip()}", file=sys.stderr
            )
    return flags


def parse_symbols(text: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"[0-9a-fA-F]{2}:([0-9a-fA-F]{4}) (\w+)", line.strip())
        if match and match.group(2) in _SYMBOL_NAMES:
            if match.group(2) in found:
                raise ValueError(f"duplicate symbol {match.group(2)} in pokered.sym")
            found[match.group(2)] = int(match.group(1), 16)
    missing = _SYMBOL_NAMES - found.keys()
    if missing:
        raise ValueError(f"symbols missing from pokered.sym: {sorted(missing)}")
    return found


def _check(label: str, actual: object, expected: object) -> None:
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def verify(maps: dict[int, str], map_ids: dict[str, int], species: dict[int, str],
           flags: dict[str, int], symbols: dict[str, int]) -> None:  # fmt: skip
    for name, want in [("PALLET_TOWN", 0), ("VIRIDIAN_CITY", 1), ("SAFFRON_CITY", 10),
                       ("ROUTE_1", 12), ("REDS_HOUSE_2F", 38), ("OAKS_LAB", 40),
                       ("VIRIDIAN_FOREST", 0x33)]:  # fmt: skip
        _check(f"MAP_IDS[{name}]", map_ids.get(name), want)
    for sid, want in [(0x01, "Rhydon"), (0x99, "Bulbasaur"), (0xB0, "Charmander"),
                      (0xB1, "Squirtle"), (0x54, "Pikachu")]:  # fmt: skip
        _check(f"SPECIES[{sid:#04x}]", species.get(sid), want)
    _check("EVENT_FOLLOWED_OAK_INTO_LAB", flags.get("EVENT_FOLLOWED_OAK_INTO_LAB"), 0)
    # Data Crystal: Brock = 0xD755 bit 7 = 0xD747 + 0x77 // 8, bit 0x77 % 8
    _check("EVENT_BEAT_BROCK", flags.get("EVENT_BEAT_BROCK"), 0x77)
    for name, want in [("wIsInBattle", 0xD057), ("wPartyCount", 0xD163),
                       ("wPartySpecies", 0xD164), ("wPartyMon1Level", 0xD18C),
                       ("wPokedexOwned", 0xD2F7), ("wPokedexSeen", 0xD30A),
                       ("wPlayerMoney", 0xD347), ("wObtainedBadges", 0xD356),
                       ("wCurMap", 0xD35E), ("wYCoord", 0xD361), ("wXCoord", 0xD362),
                       ("wTownVisitedFlag", 0xD70B), ("wEventFlags", 0xD747),
                       ("wPlayTimeHours", 0xDA41), ("wPlayTimeMinutes", 0xDA43),
                       ("wStatusFlags6", 0xD732), ("wPlayerName", 0xD158),
                       ("wSpritePlayerStateData1ImageIndex", 0xC102),
                       ("wSpritePlayerStateData1YPixels", 0xC104),
                       ("wSpritePlayerStateData1XPixels", 0xC106),
                       ("wSpritePlayerStateData1FacingDirection", 0xC109),
                       ("wShadowOAM", 0xC300)]:  # fmt: skip
        _check(f"SYMBOLS[{name}]", symbols[name], want)
    _check(
        "wPartyMon2 - wPartyMon1", symbols["wPartyMon2"] - symbols["wPartyMon1"], 0x2C
    )


def _dict_literal(name: str, annotation: str, items: list[tuple[object, str]]) -> str:
    # json.dumps gives double quotes, which is what ruff format produces.
    lines = [f"{name}: {annotation} = {{"]
    lines += [f"    {json.dumps(key)}: {json.dumps(value)}," for key, value in items]
    lines.append("}")
    return "\n".join(lines)


def render(maps, map_ids, species, flags, symbols) -> str:
    header = (
        f"# Generated by gen_tables.py from pret/pokered {CONSTANTS_COMMIT} (constants) and\n"
        f"# {SYMBOLS_COMMIT} (pokered.sym); do not edit\n"
    )
    parts = [
        header,
        _dict_literal("MAP_NAMES", "dict[int, str]", sorted(maps.items())),
        _dict_literal("MAP_IDS", "dict[str, int]", sorted(map_ids.items())),
        _dict_literal("SPECIES_NAMES", "dict[int, str]", sorted(species.items())),
        _dict_literal("EVENT_FLAGS", "dict[str, int]", sorted(flags.items())),
        _dict_literal("SYMBOLS", "dict[str, int]", sorted(symbols.items())),
    ]
    return "\n\n".join(parts) + "\n"


def main() -> None:
    constants = f"{_RAW}/{CONSTANTS_COMMIT}/constants"
    maps, map_ids = parse_maps(_fetch(f"{constants}/map_constants.asm"))
    species = parse_species(_fetch(f"{constants}/pokemon_constants.asm"))
    flags = parse_events(_fetch(f"{constants}/event_constants.asm"))
    symbols = parse_symbols(_fetch(f"{_RAW}/{SYMBOLS_COMMIT}/pokered.sym"))
    verify(maps, map_ids, species, flags, symbols)
    _OUT.write_text(render(maps, map_ids, species, flags, symbols), encoding="utf-8")
    print(
        f"wrote {_OUT.name}: {len(maps)} maps, {len(species)} species, "
        f"{len(flags)} event flags, {len(symbols)} symbols"
    )


if __name__ == "__main__":
    main()
