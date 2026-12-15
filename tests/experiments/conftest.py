import gzip

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.platform import Platform


@pytest.fixture
def emu_at_start(tmp_path):
    from pimlo.emulator import RetroEmulator

    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    if not (INTEGRATION_DIR / "start.state").exists():
        pytest.skip("start.state: save states are not in the repository; put them back locally to run this")
    emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, tmp_path / "work")
    emu.restore(gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes()))  # test-only save state
    yield emu
    emu.close()


@pytest.fixture
def tiny_recording():
    from pimlo.buttons import Press
    from pimlo.experiments.record import RecordedStep, Recording

    step = RecordedStep(Press(frozenset({"RIGHT"}), 16, 16), {0xC000: 0}, {0xC000: 1}, b"")
    other = RecordedStep(Press(frozenset({"LEFT"}), 16, 16), {0xC000: 1, 0xC001: 5}, {0xC000: 1, 0xC001: 6}, b"")
    return Recording(idle=[{0xC000: 0}, {0xC000: 0}], steps=[step, other])


@pytest.fixture
def emu_fake():
    class Emu:
        buttons = ("RIGHT", "LEFT")
        platform = Platform(("UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"), 59.7275, 160, 144,
                            ((0xC000, 0x2000), (0xFF80, 0x7F)))
        mem = 5

        def read_memory(self, a, n):
            return bytes([self.mem])

        def frame(self):
            return b""

        def step(self, pressed=frozenset()):
            self.mem += ("RIGHT" in pressed) - ("LEFT" in pressed)

    return Emu()
