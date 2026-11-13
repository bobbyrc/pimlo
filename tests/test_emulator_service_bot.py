"""The bot playing on ServiceEmulator (core in its own process): a killed worker is restarted, resumed and logged."""
import json
import os
import signal
import threading
import time
from pathlib import Path

import stable_retro

from pimlo.audiobus import AudioBus
from pimlo.bot import Bot
from pimlo.buttons import Press
from pimlo.emulator_service import ServiceEmulator
from pimlo.framebus import FrameBus
from pimlo.slow_brain import SlowDecision

SR = Path(stable_retro.__file__).parent
INTEG = SR / "data/stable/Airstriker-Genesis-v0"
ROM = INTEG / "rom.md"
GAME = "Airstriker-Genesis-v0"
PRESSES = [Press(frozenset({"START"}), 8, 30), Press(frozenset({"RIGHT"}), 8, 10)]


class ScriptedBrain:
    def take_turn(self, inp, escalate):
        return SlowDecision("t", list(PRESSES), [], [], [], "m", 0.0, None, None)


def wait_until(pred, timeout=60, what="a condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out after {timeout} s waiting for {what}")


def events(run_dir, kind=None):
    path = run_dir / "events.jsonl"
    if not path.exists():  # the bot writes it on start
        return []
    evs = [json.loads(line) for line in path.read_text().splitlines()]
    return [e for e in evs if kind is None or e["kind"] == kind]


def test_bot_plays_on_the_service_and_survives_a_killed_worker(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    emu = ServiceEmulator(GAME, INTEG, ROM, tmp_path / "work", save_ram_path=run / "battery.srm", timeout_s=2.0)
    bus = FrameBus(run / "frame.bin", create=True)
    abus = AudioBus(run / "audio.bin", create=True, rate=int(emu.audio_rate))
    try:
        bot = Bot(emu, ScriptedBrain(), None, run, realtime=False, turn_every_s=2.0,
                  frame_sink=bus.write, audio_sink=abus.write)
        errors = []
        t = threading.Thread(target=lambda: _run_or_record(bot, 30, errors), daemon=True)
        t.start()
        wait_until(lambda: events(run, "turn"), what="a first turn")
        os.kill(emu._svc.pid, signal.SIGKILL)
        t.join(timeout=120)
        assert not t.is_alive() and not errors, errors
        assert len(events(run, "turn")) >= 3
        [restart] = events(run, "emulator_restart")
        assert restart["reason"] == "died"
        assert not events(run, "fatal")
        seq, frame = FrameBus(run / "frame.bin", create=False).read()
        assert frame is not None and frame.shape == (emu.platform.height, emu.platform.width, 3)
        assert frame.any()
        assert AudioBus(run / "audio.bin", create=False).read_new().size > 0
    finally:
        emu.close()
        bus.close()
        abus.close()


def test_battery_is_written_when_the_bot_stops_not_before(tmp_path):
    run = tmp_path / "run"
    emu = ServiceEmulator(GAME, INTEG, ROM, tmp_path / "work", save_ram_path=run / "battery.srm", timeout_s=2.0)
    try:
        bot = Bot(emu, ScriptedBrain(), None, run, realtime=False, turn_every_s=2.0)
        bot.run(5)
        assert not (run / "battery.srm").exists()
        emu.close()
        assert (run / "battery.srm").exists()
    finally:
        emu.close()


def _run_or_record(bot, duration, errors):
    try:
        bot.run(duration)
    except BaseException as e:  # reported by the test, not lost in a thread
        errors.append(e)
