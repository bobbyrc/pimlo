import hashlib
from pathlib import Path

import numpy as np
import pytest
import stable_retro

from pimlo.emulator import MEMORY_MAPS, RetroEmulator, RomError, core_system, rom_sha1
from pimlo.memory import REGIONS
from pimlo.platform import Platform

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


def test_unhashable_rom_is_a_rom_error(tmp_path, stub_integration, monkeypatch):
    def too_big(*args, **kwargs):
        raise ValueError("ROM is too big")

    monkeypatch.setattr("pimlo.emulator.stable_retro.data.groom_rom", too_big)
    big = tmp_path / "big.gb"
    big.write_bytes(b"x" * 16)
    with pytest.raises(RomError, match="unreadable"):
        RetroEmulator("PokemonRed-GameBoy", stub_integration, big, tmp_path / "w")


def test_missing_rom(tmp_path, stub_integration):
    with pytest.raises(RomError, match="missing"):
        RetroEmulator("PokemonRed-GameBoy", stub_integration, tmp_path / "nope.gb", tmp_path / "w")


@pytest.mark.rom
def test_boots_and_steps(emu):
    assert emu.frame().shape == (144, 160, 3)
    p = emu.platform
    assert p.regions == ((0xC000, 0x2000), (0xFF80, 0x7F))
    assert (p.width, p.height) == (160, 144)
    assert p.grid_px == 16 and p.address_digits == 4 and p.settle_frames == 30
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
    emu.platform = Platform(("A",), 60.0, 160, 144)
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


def test_empty_screen_uses_platform_size():
    emu = _emu_with_screens(np.zeros((0, 0, 3), np.uint8))
    emu.platform = Platform(("A",), 60.0, 320, 224)
    assert emu.frame().shape == (224, 320, 3)


def test_memory_map_table_matches_compat_regions():
    assert list(MEMORY_MAPS["GameBoy"]) == REGIONS["GameBoy"]


def test_core_system():
    assert core_system("PokemonRed-GameBoy") == "GameBoy"
    assert core_system("Airstriker-Genesis-v0") == "Genesis"
    assert core_system("Alpha-SNES") is None
    assert core_system("NoDash") is None


def test_rom_sha1_skips_nes_header(tmp_path):
    body = b"body" * 10
    nes = tmp_path / "x.nes"
    nes.write_bytes(b"NES\x1a" + bytes(12) + body)
    assert rom_sha1(nes) == hashlib.sha1(body).hexdigest()
    gb = tmp_path / "x.gb"
    gb.write_bytes(body)
    assert rom_sha1(gb) == hashlib.sha1(body).hexdigest()


def test_unknown_system_is_a_rom_error(tmp_path):
    integ = tmp_path / "integration"
    integ.mkdir()
    rom = tmp_path / "x.bin"
    rom.write_bytes(b"rom bytes")
    (integ / "rom.sha").write_text(hashlib.sha1(b"rom bytes").hexdigest() + "\n")
    with pytest.raises(RomError, match="no emulator core"):
        RetroEmulator("Foo-Commodore64", integ, rom, tmp_path / "w")


def test_genesis_core_boots(tmp_path):
    integ = Path(stable_retro.__file__).parent / "data/stable/Airstriker-Genesis-v0"
    rom = integ / "rom.md"
    emu = RetroEmulator("Airstriker-Genesis-v0", integ, rom, tmp_path / "work")
    try:
        assert set(emu.buttons) == {"B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z"}
        assert 59 < emu.fps < 61
        assert emu.frame().shape == (224, 320, 3)
        p = emu.platform
        assert p.width == 320 and p.height == 224
        assert p.regions == ((0xFF0000, 0x10000),)
        assert p.address_digits == 6 and p.grid_px == 32 and p.settle_frames == 30
        assert p.buttons == emu.buttons
        assert (tmp_path / "work" / "Airstriker-Genesis-v0" / "rom.md").is_symlink()
        assert len(emu.read_memory(0xFF0000, 16)) == 16
        emu.step(frozenset({"START"}))
    finally:
        emu.close()  # stable-retro allows one emulator per process
