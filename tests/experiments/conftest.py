import gzip

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR


@pytest.fixture
def emu_at_start(tmp_path):
    from pimlo.emulator import RetroEmulator

    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, tmp_path / "work")
    emu.restore(gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes()))  # test-only save state
    yield emu
    emu.close()
