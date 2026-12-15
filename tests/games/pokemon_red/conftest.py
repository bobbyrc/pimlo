import gzip

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR


@pytest.fixture
def emu_at_start_state(tmp_path):
    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    if not (INTEGRATION_DIR / "start.state").exists():
        pytest.skip("start.state: save states are not in the repository; put them back locally to run this")
    emu = emulator.RetroEmulator(settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work")
    # start.state is gzip-compressed; stable-retro's load_state decompresses before set_state.
    emu.restore(gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes()))  # test-only save state
    yield emu
    emu.close()
