"""Bot core modules must not import game knowledge, read RAM directly, or name a console."""

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "pimlo"
# emulator.py defines the label lookups; probe.py is a measurement tool.
EXEMPT = {"emulator.py", "probe.py"}
FORBIDDEN = ["pimlo.games", "pimlo.experiments", "from .games", "from .experiments", ".ram(", ".ram_names("]

FILES = sorted(p for p in SRC.glob("*.py") if p.name not in EXEMPT)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_game_knowledge(path):
    hits = []
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        for pat in FORBIDDEN:
            if pat in line:
                hits.append(f"{path.name}:{lineno}: {line.strip()!r} matches {pat!r}")
    for hit in hits:
        print(hit)
    assert not hits, "\n".join(hits)


# Text that reaches the model must not name a game, console or genre; these words are allowed only in the
# games/ plug-in data. Fixed words, then every
# species and map name from the Pokemon Red tables (checked below), whole words, any case.
TEXT_FILES = ["brief.py", "prompts.py", "game_facts.py", "notebook.py"]
GAME_WORDS = [
    "pokemon", "pokémon", "pokedex", "pokédex", "nintendo", "game boy", "gameboy", "pallet", "oak",
    "gym", "badge", "badges", "trainer", "trainers", "map", "maps", "town", "towns", "rival",
    "starter", "overworld", "pokecenter", "pokéball", "pokeball",
    "avatar", "wall", "walls", "dialogue", "dialog",
    "party", "creature", "creatures", "level", "levels", "hp", "battle", "battles",
]
# Table names that are also ordinary English words used in generic text. Empty: no table name
# hit generic text in the current sources (checked by running the test with this set empty).
ENGLISH_NAMES: set[str] = set()


@pytest.mark.parametrize("name", TEXT_FILES)
def test_no_game_words_in_model_text(name):
    from pimlo.games.pokemon_red.tables import MAP_NAMES, SPECIES_NAMES

    skip = {w.lower() for w in ENGLISH_NAMES}
    table_names = {n for n in [*SPECIES_NAMES.values(), *MAP_NAMES.values()]
                   if len(n) >= 4 and n.lower() not in skip}
    words = GAME_WORDS + sorted(table_names)
    alternatives = "|".join(r"\s+".join(re.escape(part) for part in w.split()) for w in words)
    pattern = re.compile(rf"\b({alternatives})\b", re.IGNORECASE)

    path = SRC / name
    hits = []
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        # REGIONS["GameBoy"] is the platform table, owned by the platform-profile refactor
        if name == "notebook.py" and "GameBoy" in line:
            continue
        found = sorted({m.group(1).lower() for m in pattern.finditer(line)})
        for word in found:
            hits.append(f"{name}:{lineno}: {word}: {line.strip()}")
    for hit in hits:
        print(hit)
    assert not hits, "\n".join(hits)

CONSOLE_NAMES = re.compile(
    r"\b(Game ?Boy|Gameboy|GbColor|GbAdvance|GBA|Genesis|Mega ?Drive|SNES|Snes|Super Nintendo|NES|Nes|"
    r"Nintendo|Sega|Atari|Atari2600|PlayStation|Saturn|PCEngine|NintendoDs)\b"
)
# Where a console may be named: game data, the core adapter's memory-map table, deployment config.
CONSOLE_OK = {"games", "emulator.py", "config.py"}
# Still carry compatibility names until the Platform is wired through them (phase B removes these).
PHASE_B = {"memory.py", "notebook.py", "runtime.py", "experiments"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".txt", ".md", ".json"}

CONSOLE_FILES = sorted(
    p for p in SRC.rglob("*")
    if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts
    and p.relative_to(SRC).parts[0] not in CONSOLE_OK | PHASE_B
)


@pytest.mark.parametrize("path", CONSOLE_FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_no_console_named(path):
    hits = [f"{path.relative_to(SRC)}:{n}: {line.strip()!r}"
            for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1)
            if CONSOLE_NAMES.search(line)]
    assert not hits, "\n".join(hits)


def test_console_pattern():
    for text in ["a Game Boy game", "PokemonRed-GameBoy", "Sonic-Genesis", "Mario-Snes", "NES"]:
        assert CONSOLE_NAMES.search(text), text
    for text in ["Nest", "segment", "nested", "genesis of the idea", "Saturnine"]:
        assert not CONSOLE_NAMES.search(text), text
