"""ServiceEmulator on stable-retro's bundled Genesis core and the free Airstriker ROM (no ROM file needed)."""
import os
import signal
from pathlib import Path

import numpy as np
import pytest
import stable_retro

import pimlo.emulator_service as es
from pimlo.emulator import RomError, rom_sha1
from pimlo.emulator_service import ServiceEmulator
from pimlo.libretro.service import EmulatorDied

SR = Path(stable_retro.__file__).parent
INTEG = SR / "data/stable/Airstriker-Genesis-v0"
ROM = INTEG / "rom.md"
GAME = "Airstriker-Genesis-v0"
MD_BUTTONS = ("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z")


@pytest.fixture
def semu(tmp_path):
    e = ServiceEmulator(GAME, INTEG, ROM, tmp_path / "work", timeout_s=2.0)
    yield e
    e.close()


def test_platform_matches_stable_retro(semu, tmp_path):
    assert semu.buttons == MD_BUTTONS
    assert 59 < semu.fps < 61
    assert semu.frame().shape == (224, 320, 3)
    assert semu.platform.regions == ((0xFF0000, 0x10000),)
    assert semu.audio_rate > 0
    assert (tmp_path / "work" / GAME / "rom.md").is_symlink()


def test_step_and_audio(semu):
    semu.step(frozenset({"START"}))
    a = semu.audio()
    assert a.dtype == np.int16 and a.shape[1] == 2


def test_unknown_button_is_value_error(semu):
    with pytest.raises(ValueError, match="NOPE"):
        semu.step(frozenset({"NOPE"}))


def test_wrong_rom_hash_is_rom_error(tmp_path):
    bad = tmp_path / "rom.md"
    bad.write_bytes(b"not a rom")
    with pytest.raises(RomError, match="mismatch"):
        ServiceEmulator(GAME, INTEG, bad, tmp_path / "w")


def test_missing_rom_is_rom_error(tmp_path):
    with pytest.raises(RomError, match="missing"):
        ServiceEmulator(GAME, INTEG, tmp_path / "nope.md", tmp_path / "w")


def test_system_without_core_is_rom_error(tmp_path):
    rom = tmp_path / "x.a26"
    rom.write_bytes(b"some bytes")
    integ = tmp_path / "integration"
    integ.mkdir()
    (integ / "rom.sha").write_text(rom_sha1(rom) + "\n")
    with pytest.raises(RomError, match="no core"):
        ServiceEmulator("X-Atari2600", integ, rom, tmp_path / "w")


def test_read_memory_inside_and_outside_mapped(semu):
    semu.step()
    via_worker = semu._svc.read_address(0xFF0000, 0x100)
    assert semu.read_memory(0xFF0000, 0x100) == via_worker
    with pytest.raises(ValueError):
        semu.read_memory(0x10, 4)


def test_snapshot_restore_round_trip(semu):
    for _ in range(60):
        semu.step()
    blob = semu.snapshot()
    mem = semu.read_memory(0xFF0000, 0x10000)
    for i in range(120):
        semu.step(frozenset({"START"}) if i % 20 == 0 else frozenset())
    semu.restore(blob)
    assert semu.read_memory(0xFF0000, 0x10000) == mem


def test_recovers_from_died_worker(semu):
    got = []
    semu.on_restart = lambda **f: got.append(f)
    for _ in range(700):
        semu.step()
    pid = semu._svc.pid
    os.kill(pid, signal.SIGKILL)
    semu.step()
    assert len(got) == 1
    assert got[0]["reason"] == "died" and got[0]["pid"] == pid
    assert got[0]["restart_s"] < 5
    assert got[0]["resumed_frame"] == es.WARMUP_FRAMES + es.CRASH_SNAPSHOT_EVERY


def test_recovers_from_hung_worker(semu):
    got = []
    semu.on_restart = lambda **f: got.append(f)
    pid = semu._svc.pid
    os.kill(pid, signal.SIGSTOP)
    semu.step()
    assert got and got[0]["reason"] == "hung"
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_restart_limit_gives_up(semu, monkeypatch):
    monkeypatch.setattr(es, "MAX_RESTARTS", 1)
    os.kill(semu._svc.pid, signal.SIGKILL)
    semu.step()  # first death: recovers
    os.kill(semu._svc.pid, signal.SIGKILL)
    with pytest.raises(EmulatorDied):
        semu.step()


def test_on_restart_raising_does_not_break_recovery(semu):
    def boom(**fields):
        raise RuntimeError("event log broke")

    semu.on_restart = boom
    os.kill(semu._svc.pid, signal.SIGKILL)
    semu.step()
    assert semu.frame().shape == (224, 320, 3)


def test_close_twice_stops_worker(tmp_path):
    e = ServiceEmulator(GAME, INTEG, ROM, tmp_path / "work", timeout_s=2.0)
    pid = e._svc.pid
    e.close()
    e.close()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_empty_picture_keeps_previous_frame(semu):
    semu.step(frozenset())
    semu._cache({"rgb": b"", "width": 0, "height": 0})
    assert semu.frame().shape == (224, 320, 3)
