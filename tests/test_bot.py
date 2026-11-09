import json
import threading
import time

import numpy as np
import pytest

from pimlo.bot import Bot
from pimlo.buttons import Press
from pimlo.fast_brain import FastQuestion
from pimlo.fast_loop import FastOutcome
from pimlo.runtime import GameLoopError
from pimlo.slow_brain import SlowDecision
from pimlo.stuck import StuckFlag

A = Press(frozenset({"A"}), 1, 0)


class FakeEmu:
    buttons = ("A", "B", "UP")

    def __init__(self, die_after=None):
        self.steps = []
        self.die_after = die_after
        self.restored = None

    def step(self, pressed=frozenset()):
        if self.die_after is not None and len(self.steps) >= self.die_after:
            raise RuntimeError("emulator exploded")
        self.steps.append(pressed)

    def frame(self):
        return np.zeros((2, 2, 3), dtype=np.uint8)

    def read_memory(self, address, length):
        return bytes(length)

    def snapshot(self):
        return b"state"

    def restore(self, blob):
        self.restored = blob


class FakeBrain:
    def __init__(self, presses=(), delay=0.0):
        self.presses, self.delay = list(presses), delay
        self.calls = []

    def look(self, inp, escalate):
        self.calls.append(escalate)
        time.sleep(self.delay)
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None)


class FakeFast:
    def __init__(self):
        self.steps = 0

    def step(self, notebook, memory):
        self.steps += 1
        return FastOutcome(Press(frozenset({"B"}), 1, 0), {"B": 1.0}, None, 0.0)


def wait_until(pred, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.005)
    raise AssertionError("timed out")


def run_bg(bot, duration=None):
    t = threading.Thread(target=bot.run, args=(duration,), daemon=True)
    t.start()
    return t


def events(run_dir):
    return [json.loads(line) for line in (run_dir / "events.jsonl").read_text().splitlines()]


def test_game_keeps_running_while_planner_hangs(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(delay=2.0), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: bot.loop.alive() and bot.loop.latest().frame_no > 10)
    n = bot.loop.latest().frame_no
    wait_until(lambda: bot.loop.latest().frame_no > n + 1000, timeout=1)
    bot.stop()
    t.join(5)
    assert not t.is_alive()


def test_look_presses_reach_emulator(tmp_path):
    emu = FakeEmu()
    bot = Bot(emu, FakeBrain([Press(frozenset({"UP"}), 3, 0)]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: frozenset({"UP"}) in emu.steps)
    bot.stop()
    t.join(5)
    assert any(e["kind"] == "look" for e in events(tmp_path))


def test_fast_presses_between_looks(tmp_path):
    emu, fast = FakeEmu(), FakeFast()
    bot = Bot(emu, FakeBrain(delay=2.0), fast, tmp_path, realtime=False)
    bot.notebook.fast = FastQuestion("q", {"B": "b"})
    t = run_bg(bot)
    wait_until(lambda: frozenset({"B"}) in emu.steps)
    bot.stop()
    t.join(5)
    assert fast.steps > 0
    assert any(e["kind"] == "fast" for e in events(tmp_path))


def test_escalates_after_two_stuck_trips(tmp_path):
    brain = FakeBrain([A] * 4)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, stuck=StuckFlag(repeat_limit=2, unchanged_limit=2))
    t = run_bg(bot)
    wait_until(lambda: True in brain.calls)
    bot.stop()
    t.join(5)
    kinds = [e["kind"] for e in events(tmp_path)]
    assert "stuck" in kinds and "escalate" in kinds
    assert brain.calls[0] is False


def test_snapshot_and_notebook_written_periodically(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, snapshot_every_s=0.5)
    bot.run(duration_s=5)
    assert (tmp_path / "notebook.json").exists()
    snaps = list(tmp_path.glob("snapshot-*.state"))
    assert 1 <= len(snaps) <= 3
    assert snaps[0].read_bytes() == b"state"
    assert any(e["kind"] == "snapshot" for e in events(tmp_path))


def test_resume_from_snapshot(tmp_path):
    (tmp_path / "snapshot-100.state").write_bytes(b"old")
    (tmp_path / "snapshot-200.state").write_bytes(b"newest")
    from pimlo.notebook import Notebook
    nb = Notebook()
    nb.goal = "keep going"
    nb.save(tmp_path / "notebook.json")
    emu = FakeEmu()
    bot = Bot(emu, FakeBrain(), None, tmp_path, realtime=False)
    bot.run(duration_s=0.5)
    assert emu.restored == b"newest"
    assert bot.notebook.goal == "keep going"
    assert events(tmp_path)[0]["kind"] == "resume"


def test_events_log_is_jsonl(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain([A]), None, tmp_path, realtime=False)
    bot.run(duration_s=2)
    evs = events(tmp_path)
    assert evs and all("t" in e and "kind" in e for e in evs)


def test_game_thread_death_is_fatal(tmp_path):
    bot = Bot(FakeEmu(die_after=50), FakeBrain(), None, tmp_path, realtime=False)
    with pytest.raises(GameLoopError):
        bot.run(duration_s=None)
    assert events(tmp_path)[-1]["kind"] == "fatal"
    assert (tmp_path / "notebook.json").exists()


@pytest.mark.rom
def test_bot_smoke_fast_mode(emu, tmp_path):
    brain = FakeBrain([Press(frozenset({"START"}), 5, 20), Press(frozenset({"A"}), 5, 20)])
    bot = Bot(emu, brain, None, tmp_path, realtime=False)
    bot.run(duration_s=120)
    assert bot.loop.error is None
    assert any(e["kind"] == "look" for e in events(tmp_path))
