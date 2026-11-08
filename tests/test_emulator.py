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
