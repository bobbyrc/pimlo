import numpy as np
import pytest

from pimlo.emulator import RetroEmulator, RomError

SHA = "ea9bcae617fdf159b045185467ae58b2e4a48b9a"


@pytest.fixture
def stub_integration(tmp_path):
    d = tmp_path / "integration"
    d.mkdir()
    (d / "rom.sha").write_text(SHA + "\n")
    return d


def test_wrong_rom_hash_names_expected_sha(tmp_path, stub_integration):
    bad = tmp_path / "rom.gb"
    bad.write_bytes(b"not a rom")
    with pytest.raises(RomError) as e:
        RetroEmulator("PokemonRed-GameBoy", stub_integration, bad, tmp_path / "work")
    assert SHA in str(e.value)
    assert str(bad) in str(e.value)


def test_missing_rom(tmp_path, stub_integration):
    with pytest.raises(RomError, match="missing"):
        RetroEmulator("PokemonRed-GameBoy", stub_integration, tmp_path / "nope.gb", tmp_path / "w")


@pytest.mark.rom
def test_boots_and_steps(emu):
    assert emu.frame().shape == (144, 160, 3)
    assert {"A", "B", "START", "SELECT", "UP", "DOWN", "LEFT", "RIGHT"} <= set(emu.buttons)
    before = emu.ram("vblank_frame_counter")
    for _ in range(30):
        emu.step()
    assert emu.ram("vblank_frame_counter") != before
    assert 59 < emu.fps < 61


@pytest.mark.rom
def test_audio_is_stereo_int16(emu):
    emu.step()
    a = emu.audio()
    assert a.dtype == np.int16 and a.ndim == 2 and a.shape[1] == 2 and emu.audio_rate > 0


@pytest.mark.rom
def test_snapshot_restore_roundtrip(emu):
    for _ in range(300):
        emu.step()
    blob, counter = emu.snapshot(), emu.ram("vblank_frame_counter")
    for _ in range(60):
        emu.step()
    first = emu.frame().copy()
    emu.restore(blob)
    assert emu.ram("vblank_frame_counter") == counter  # restore refreshes ram()
    for _ in range(60):
        emu.step()
    assert np.array_equal(emu.frame(), first)  # emulation is deterministic


@pytest.mark.rom
def test_unknown_button_rejected(emu):
    with pytest.raises(ValueError):
        emu.step(frozenset({"TURBO"}))


@pytest.mark.rom
def test_second_emulator_uses_its_own_work_dir(tmp_path):
    from pimlo.config import load_settings
    from pimlo.games.pokemon_red import INTEGRATION_DIR

    import stable_retro

    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip("ROM not found")
    for name in ("a", "b"):  # stable-retro allows one emulator per process
        e = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, tmp_path / name)
        try:
            path = stable_retro.data.get_file_path(s.game, "data.json", inttype=stable_retro.data.Integrations.CUSTOM_ONLY)
            assert str(path).startswith(str(tmp_path / name))
        finally:
            e.close()


@pytest.mark.rom
def test_read_memory(emu):
    import json

    from pimlo.games.pokemon_red import INTEGRATION_DIR

    for _ in range(600):
        emu.step()
    addr = json.loads((INTEGRATION_DIR / "data.json").read_text())["info"]["player_x"]["address"]
    assert emu.read_memory(addr, 1)[0] == emu.ram("player_x")
    assert len(emu.read_memory(0xC000, 2048)) == 2048
    assert len(emu.read_memory(0xCFF0, 0x20)) == 0x20  # spans two blocks
    with pytest.raises(ValueError):
        emu.read_memory(0x0000, 4)
    with pytest.raises(ValueError):
        emu.read_memory(0xDFFE, 4)


class _FakeEm:
    def __init__(self, screens):
        self._screens = list(screens)

    def get_screen(self):
        return self._screens.pop(0)


def _emu_with_screens(*screens):
    emu = object.__new__(RetroEmulator)  # skip the ROM and core setup
    emu._env = type("FakeEnv", (), {"em": _FakeEm(screens)})()
    return emu


def test_empty_screen_returns_last_good_frame():
    good = np.full((144, 160, 3), 9, np.uint8)
    emu = _emu_with_screens(good, np.zeros((0, 0, 3), np.uint8))
    emu.frame()
    assert np.array_equal(emu.frame(), good)


def test_empty_screen_before_any_frame_is_black_frame():
    emu = _emu_with_screens(np.zeros((0, 0, 3), np.uint8))
    out = emu.frame()
    assert out.shape == (144, 160, 3)
    assert not out.any()
