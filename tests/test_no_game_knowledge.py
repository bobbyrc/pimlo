"""Bot core modules must not import game knowledge or read RAM directly."""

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
