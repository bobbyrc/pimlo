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


class RecordingBrain(FakeBrain):
    def look(self, inp, escalate):
        self.inputs = getattr(self, "inputs", []) + [inp]
        return super().look(inp, escalate)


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
    assert [e["kind"] for e in events(tmp_path)[:2]] == ["start", "resume"]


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


def test_fast_step_waits_for_queue_to_play(tmp_path):
    emu = FakeEmu()
    marks = []

    class Fast:
        def step(self, notebook, memory):
            marks.append(len(emu.steps))
            return FastOutcome(Press(frozenset({"B"}), 10, 20), {"B": 1.0}, None, 0.0)

    bot = Bot(emu, FakeBrain(delay=2.0), Fast(), tmp_path, realtime=False)
    bot.notebook.fast = FastQuestion("q", {"B": "b"})
    t = run_bg(bot)
    wait_until(lambda: len(marks) >= 4)
    bot.stop()
    t.join(5)
    assert all(b - a >= 30 for a, b in zip(marks, marks[1:]))


def test_second_look_gets_recent_memory(tmp_path):
    brain = RecordingBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    bot.stop()
    t.join(5)
    assert len(brain.inputs[0].recent_memory) == 0
    assert len(brain.inputs[1].recent_memory) == 1


def test_snapshot_failure_is_not_fatal(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, snapshot_every_s=0.02)

    def boom():
        raise RuntimeError("disk full")

    monkeypatch.setattr(bot.loop, "request_snapshot", boom)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and sum(e["kind"] == "snapshot_failed" for e in events(tmp_path)) >= 2)
    bot.stop()
    t.join(5)
    assert (tmp_path / "notebook.json").exists()


def test_unexpected_error_logs_fatal_with_traceback(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)

    def boom(obs, t):
        raise ValueError("bug")

    monkeypatch.setattr(bot, "_tick", boom)
    with pytest.raises(ValueError):
        bot.run(duration_s=None)
    last = events(tmp_path)[-1]
    assert last["kind"] == "fatal" and "ValueError" in last["traceback"]


def test_start_event_first(tmp_path):
    Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False).run(duration_s=0.1)
    e = events(tmp_path)[0]
    assert e["kind"] == "start" and e["resumed"] is False and e["fast"] is False


def test_corrupt_newest_snapshot_falls_back(tmp_path):
    (tmp_path / "snapshot-100.state").write_bytes(b"good")
    (tmp_path / "snapshot-200.state").write_bytes(b"bad")

    class Emu(FakeEmu):
        def restore(self, blob):
            if blob == b"bad":
                raise ValueError("corrupt")
            super().restore(blob)

    emu = Emu()
    Bot(emu, FakeBrain(), None, tmp_path, realtime=False).run(duration_s=0.2)
    assert emu.restored == b"good"
    evs = events(tmp_path)
    assert any(e["kind"] == "restore_failed" and e["file"] == "snapshot-200.state" for e in evs)
    assert any(e["kind"] == "resume" and e["snapshot"] == "snapshot-100.state" for e in evs)


def test_garbage_notebook_is_renamed(tmp_path):
    (tmp_path / "snapshot-100.state").write_bytes(b"s")
    (tmp_path / "notebook.json").write_text("{not json")
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot.run(duration_s=0.2)
    assert list(tmp_path.glob("notebook.json.bad-*"))
    assert any(e["kind"] == "notebook_load_failed" for e in events(tmp_path))
    assert bot.notebook.goal == ""


def test_final_snapshot_on_clean_exit(tmp_path):
    Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, snapshot_every_s=1e9).run(duration_s=0.2)
    assert list(tmp_path.glob("snapshot-*.state"))


def test_events_log_rotates(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.EVENTS_MAX_BYTES", 200)
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    for i in range(20):
        bot._event("x", pad="y" * 50)
    assert (tmp_path / "events.jsonl.1").exists()
    assert (tmp_path / "events.jsonl").stat().st_size < 400


def test_fatal_logging_failure_does_not_mask_error(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(die_after=50), FakeBrain(), None, tmp_path, realtime=False)
    orig = bot._event

    def event(kind, **kw):
        if kind == "fatal":
            raise OSError("disk full")
        orig(kind, **kw)

    monkeypatch.setattr(bot, "_event", event)
    with pytest.raises(GameLoopError):
        bot.run(duration_s=None)


@pytest.mark.rom
def test_bot_smoke_fast_mode(emu, tmp_path):
    brain = FakeBrain([Press(frozenset({"START"}), 5, 20), Press(frozenset({"A"}), 5, 20)])
    bot = Bot(emu, brain, None, tmp_path, realtime=False)
    bot.run(duration_s=120)
    assert bot.loop.error is None
    assert any(e["kind"] == "look" for e in events(tmp_path))
