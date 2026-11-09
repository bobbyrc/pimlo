import pytest

from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR


@pytest.fixture
def emu(tmp_path):
    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    e = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, tmp_path / "work")
    yield e
    e.close()
