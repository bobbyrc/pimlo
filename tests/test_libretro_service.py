"""EmulatorService against stable-retro's bundled Genesis core and the free Airstriker ROM."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import stable_retro

import pimlo.libretro.service as service_mod
from pimlo.libretro.service import EmulatorDied, EmulatorHung, EmulatorService

SR = Path(stable_retro.__file__).parent
CORE = str(next((SR / "cores").glob("genesis_plus_gx_libretro.*")))
ROM = str(SR / "data/stable/Airstriker-Genesis-v0/rom.md")
SCREEN, RAM_BASE = (320, 224), 0xFF0000
SRAM_SIZE = 65536
# stable-retro answers these from its built-in table (emulator.cpp s_envVariables); without them this core
# reads a NULL value and crashes in retro_load_game
GPGX_OPTIONS = {"genesis_plus_gx_bram": "per game", "genesis_plus_gx_render": "single field",
                "genesis_plus_gx_blargg_ntsc_filter": "disabled"}


def _service(tmp_path, **kw):
    kw.setdefault("timeout_s", 2.0)
    kw.setdefault("options", GPGX_OPTIONS)
    return EmulatorService(CORE, system_dir=str(tmp_path / "sys"), screen=SCREEN,
                           ram_base=RAM_BASE, **kw)


@pytest.fixture
def emu(tmp_path):
    svc = _service(tmp_path)
    svc.start()
    svc.load_game(ROM)
    try:
        yield svc
    finally:
        svc.stop()


def _wait_gone(pid: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_load_returns_describe_and_run_gives_video_and_audio(tmp_path):
    svc = _service(tmp_path)
    svc.start()
    try:
        info = svc.load_game(ROM)
        assert 59 <= info["av"]["fps"] <= 61
        assert info["screen"] == [320, 224]
        r = svc.run(60, video=True, audio=True)
        assert len(r["rgb"]) == 320 * 224 * 3
        assert r["audio_frames"] > 0
        assert r["frame_no"] == 60
    finally:
        svc.stop()


def test_memory_blobs_match_read_address(emu):
    r = emu.run(1, memory=((0xFF0000, 16), (0xFF0010, 4)))
    a, b = r["memory"]
    assert len(a) == 16 and len(b) == 4
    assert a + b == emu.read_address(0xFF0000, 20)
    with pytest.raises(ValueError):
        emu.read_address(0x10, 4)


def test_kill_then_restart_resumes_from_snapshot(emu):
    emu.run(120)
    emu.snapshot()
    ram = emu.read_memory("system_ram", 0, 0x10000)
    emu.run(60)
    os.kill(emu.pid, signal.SIGKILL)
    t0 = time.monotonic()
    with pytest.raises(EmulatorDied) as err:
        emu.run(1)
    assert not isinstance(err.value, EmulatorHung)
    assert time.monotonic() - t0 < 1
    assert emu.pid is None
    assert emu.restart() < 5
    assert emu.status()["frame_no"] == 120
    assert emu.read_memory("system_ram", 0, 0x10000) == ram


def test_hung_worker_is_killed_and_restart_resumes(emu):
    emu.run(120)
    emu.snapshot()
    emu.run(10)
    pid = emu.pid
    os.kill(pid, signal.SIGSTOP)
    t0 = time.monotonic()
    with pytest.raises(EmulatorHung):
        emu.run(1)
    assert 2.0 <= time.monotonic() - t0 < 4
    assert _wait_gone(pid, 1.0)
    assert emu.restart() < 5
    assert emu.status()["frame_no"] == 120


def test_stopped_worker_cannot_block_a_big_send(emu):
    emu.run(1)
    os.kill(emu.pid, signal.SIGSTOP)
    t0 = time.monotonic()
    with pytest.raises(EmulatorHung):
        emu.restore(b"\0" * (8 << 20))
    assert time.monotonic() - t0 < emu.timeout_s + 1.5
    emu.restart(resume=False)  # fresh worker, game reloaded
    os.kill(emu.pid, signal.SIGSTOP)
    t0 = time.monotonic()
    with pytest.raises(EmulatorHung):
        emu._call("unserialize", blob=b"\0" * (8 << 20), frame_no=0)
    assert time.monotonic() - t0 < emu.timeout_s + 1.5


def test_failed_loads_leave_service_usable(tmp_path, emu):
    with pytest.raises((RuntimeError, ValueError)):
        emu.load_game(str(tmp_path / "missing.md"))
    assert emu.status()["loaded"] is False
    srm = tmp_path / "w.srm"
    srm.write_bytes(b"12345")
    with pytest.raises(ValueError):
        emu.load_game(ROM, str(srm))
    assert emu.status()["loaded"] is False
    emu.load_game(ROM)
    assert emu.run(1)["frame_no"] == 1


def test_battery_written_by_stop_unload_and_periodic_run(tmp_path, monkeypatch):
    svc = _service(tmp_path)
    svc.start()
    srm = tmp_path / "b.srm"
    svc.load_game(ROM, str(srm))
    assert svc.describe()["regions"]["save_ram"] == SRAM_SIZE
    svc.run(1)
    svc.stop()
    assert len(srm.read_bytes()) == SRAM_SIZE

    svc = _service(tmp_path)
    svc.start()
    unload_srm = tmp_path / "c.srm"
    svc.load_game(ROM, str(unload_srm))
    svc.run(1)
    svc.unload_game()
    assert len(unload_srm.read_bytes()) == SRAM_SIZE
    svc.stop()

    monkeypatch.setattr(service_mod, "BATTERY_EVERY_S", 0)
    svc = _service(tmp_path)
    svc.start()
    periodic = tmp_path / "d.srm"
    svc.load_game(ROM, str(periodic))
    svc.run(1)
    assert periodic.exists()
    svc.stop()
    assert not list(tmp_path.glob("*.tmp"))


def test_battery_loaded_at_power_on_survives_reset(tmp_path):
    pattern = bytes((i * 7 + 3) % 256 for i in range(SRAM_SIZE))
    srm = tmp_path / "p.srm"
    srm.write_bytes(pattern)
    svc = _service(tmp_path)
    svc.start()
    try:
        svc.load_game(ROM, str(srm))
        assert svc.read_memory("save_ram", 0, SRAM_SIZE) == pattern
        svc.reset()
        svc.run(120)
        assert svc.read_memory("save_ram", 0, SRAM_SIZE) == pattern
    finally:
        svc.stop()


def test_two_emulators_run_side_by_side(tmp_path):
    a = _service(tmp_path / "a")
    b = _service(tmp_path / "b")
    a.start()
    b.start()
    try:
        a.load_game(ROM)
        b.load_game(ROM)
        assert a.run(30)["frame_no"] == 30
        assert b.run(30)["frame_no"] == 30
        assert a.pid != b.pid
    finally:
        a.stop()
        b.stop()


def test_option_override_reaches_the_core(tmp_path):
    svc = EmulatorService(CORE, options={**GPGX_OPTIONS, "genesis_plus_gx_addr_error": "disabled"},
                          timeout_s=2.0, system_dir=str(tmp_path / "sys"),
                          screen=SCREEN, ram_base=RAM_BASE)
    svc.start()
    try:
        svc.load_game(ROM)
        opts = svc.describe()["options"]
        if "genesis_plus_gx_addr_error" not in opts:
            pytest.skip("the bundled core declares no genesis_plus_gx_addr_error option")
        assert opts["genesis_plus_gx_addr_error"]["value"] == "disabled"
    finally:
        svc.stop()


CHILD = """
import sys, time
from pimlo.libretro.service import EmulatorService
svc = EmulatorService({core!r}, options={opts!r}, timeout_s=2.0, system_dir={sysdir!r}, screen=(320, 224),
                      ram_base=0xFF0000)
svc.start()
svc.load_game({rom!r})
print(svc.pid, flush=True)
time.sleep(60)
"""


def test_worker_exits_when_parent_is_killed(tmp_path):
    code = CHILD.format(core=CORE, rom=ROM, sysdir=str(tmp_path / "sys"), opts=GPGX_OPTIONS)
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    worker_pid = None
    try:
        line = parent.stdout.readline()
        assert line.strip().isdigit(), parent.stderr.read()
        worker_pid = int(line)
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=5)
        assert _wait_gone(worker_pid, 5), "worker outlived its parent"
    finally:
        parent.kill() if parent.poll() is None else None
        if worker_pid is not None:
            try:
                os.kill(worker_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_worker_stdout_is_not_the_protocol_channel(tmp_path):
    code = """
from pimlo.libretro.service import EmulatorService
svc = EmulatorService({core!r}, options={opts!r}, timeout_s=2.0, system_dir={sysdir!r}, screen=(320, 224),
                      ram_base=0xFF0000)
svc.start()
svc.load_game({rom!r})
svc.run(1)
svc.stop()
print("only-this", flush=True)
""".format(core=CORE, rom=ROM, sysdir=str(tmp_path / "sys"), opts=GPGX_OPTIONS)
    out = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "only-this\n"


def test_stop_cleans_up_even_when_the_battery_write_raises(tmp_path, monkeypatch):
    svc = _service(tmp_path)
    svc.start()
    svc.load_game(ROM, str(tmp_path / "b.srm"))
    pid = svc.pid

    def boom():
        raise ValueError("describe failed")

    monkeypatch.setattr(svc, "describe", boom)
    svc.stop()  # must not raise
    assert svc.pid is None
    assert _wait_gone(pid, 2), "worker survived stop()"


CHILD_BUSY = """
import sys, threading, time
from pimlo.libretro.service import EmulatorService
svc = EmulatorService({core!r}, options={opts!r}, timeout_s=2.0, system_dir={sysdir!r}, screen=(320, 224),
                      ram_base=0xFF0000)
svc.start()
svc.load_game({rom!r})
# keeps the worker inside retro_run: it never reads its socket again while this runs
threading.Thread(target=lambda: svc._call("run", timeout=600, frames=10_000_000, buttons=[], video=False,
                                          audio=False, memory=[]), daemon=True).start()
time.sleep(0.5)
print(svc.pid, flush=True)
time.sleep(60)
"""


def test_worker_busy_inside_the_core_exits_when_parent_is_killed(tmp_path):
    code = CHILD_BUSY.format(core=CORE, rom=ROM, sysdir=str(tmp_path / "sys"), opts=GPGX_OPTIONS)
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    worker_pid = None
    try:
        line = parent.stdout.readline()
        assert line.strip().isdigit(), parent.stderr.read()
        worker_pid = int(line)
        time.sleep(0.5)
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait(timeout=5)
        assert _wait_gone(worker_pid, 5), "busy worker outlived its parent"
    finally:
        if parent.poll() is None:
            parent.kill()
        if worker_pid is not None:
            try:
                os.kill(worker_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
