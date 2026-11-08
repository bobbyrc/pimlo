from pathlib import Path

import pytest

from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator

# Created by Task 3; referenced by literal path, not imported.
INTEGRATION = Path(__file__).parent.parent / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"


@pytest.fixture
def emu():
    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    e = RetroEmulator(s.game, INTEGRATION, s.rom_path, s.data_dir / "work")
    yield e
    e.close()
