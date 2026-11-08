import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR


@pytest.fixture
def emu_at_start_state(tmp_path):
    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    emu = emulator.RetroEmulator(settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work")
    emu.restore((INTEGRATION_DIR / "start.state").read_bytes())  # test-only use of a save state
    yield emu
    emu.close()
