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
