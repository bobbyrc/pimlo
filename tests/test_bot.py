import gzip
import json
import os
import queue
import subprocess
import sys
import textwrap
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest

from pimlo.affordances import Affordances
from pimlo.bot import OPERATOR_LATEST_TURNS, Bot, BotStopped, _fmt
from pimlo import run_settings
from pimlo.buttons import Press, repeat_note
from pimlo.fast_brain import FastQuestion
from pimlo.fast_loop import FastOutcome
from pimlo.motion import MotionSummary, MotionTracker, Odometer
from pimlo.platform import Platform
from pimlo.spend import Spend
from pimlo.runtime import GameLoopError, PressOutcome
from pimlo.screens import fingerprint
from pimlo.slow_brain import PRESS_HISTORY_TURNS, SlowDecision
from pimlo.stuck import StuckFlag

A = Press(frozenset({"A"}), 1, 0)


class FakeEmu:
    buttons = ("A", "B", "UP")
    platform = Platform(("A", "B", "UP"), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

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


SETTLE_FRAMES = FakeEmu.platform.settle_frames  # 30 at 60 fps


class ButtonEmu(FakeEmu):
    """The screen changes only on frames where A is held."""
    def __init__(self):
        super().__init__()
        self.count = 0

    def step(self, pressed=frozenset()):
        super().step(pressed)
        if "A" in pressed:
            self.count += 1

    def frame(self):
        f = np.zeros((2, 2, 3), dtype=np.uint8)
        f[0, 0, 0] = self.count % 256
        return f


class CellEmu(FakeEmu):
    """A 160x144 screen; each frame with A held changes one 16x16 patch at grid cell (col 2, row 1)."""

    def __init__(self):
        super().__init__()
        self.count = 0

    def step(self, pressed=frozenset()):
        super().step(pressed)
        if "A" in pressed:
            self.count += 1

    def frame(self):
        f = np.zeros((144, 160, 3), dtype=np.uint8)
        f[16:32, 32:48, 0] = self.count % 256
        return f


class FakeBrain:
    def __init__(self, presses=(), delay=0.0):
        self.presses, self.delay = list(presses), delay
        self.calls = []

    def take_turn(self, inp, escalate):
        self.calls.append(escalate)
        time.sleep(self.delay)
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None, None)


class FakeFast:
    def __init__(self):
        self.steps = 0

    def step(self, notebook, memory):
        self.steps += 1
        return FastOutcome(Press(frozenset({"B"}), 1, 0), {"B": 1.0}, None, 0.0)


class RecordingBrain(FakeBrain):
    def take_turn(self, inp, escalate):
        self.inputs = getattr(self, "inputs", []) + [inp]
        return super().take_turn(inp, escalate)


def wait_until(pred, timeout=5, what="a condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out after {timeout} s waiting for {what}")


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


def test_turn_presses_reach_emulator(tmp_path):
    emu = FakeEmu()
    bot = Bot(emu, FakeBrain([Press(frozenset({"UP"}), 3, 0)]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: frozenset({"UP"}) in emu.steps)
    bot.stop()
    t.join(5)
    assert any(e["kind"] == "turn" for e in events(tmp_path))


def test_bot_hands_the_slow_brain_a_motion_summary(tmp_path):
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: getattr(brain, "inputs", []))
    bot.stop()
    t.join(5)
    summary = brain.inputs[0].motion
    assert isinstance(summary, MotionSummary) and summary.turns >= 1
    assert isinstance(bot.motion, MotionTracker) and isinstance(bot.odometer, Odometer)


def test_fast_presses_between_turns(tmp_path):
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


class BadQuestionFast:
    """Fast loop stand-in whose question always fails the way FastLoop._bad_question reports it:
    it clears the question (notebook.fast = None) and returns the failure message."""

    def step(self, notebook, memory):
        notebook.fast = None
        return FastOutcome(None, {}, "bad question: named value 'x' unavailable", 0.0)


def test_fast_question_failure_reaches_the_next_turn_not_the_notebook(tmp_path):
    brain = RecordingBrain([], delay=0.3)  # a turn in flight gives the fast loop its frames, as in test_fast_step_waits_for_queue_to_play
    bot = Bot(FakeEmu(), brain, BadQuestionFast(), tmp_path, realtime=False)
    bot.notebook.fast = FastQuestion("q", {"B": "b"})
    t = run_bg(bot)
    msg = "your fast question was cleared: named value 'x' unavailable"
    wait_until(lambda: any(msg in i.feedback for i in getattr(brain, "inputs", [])), timeout=10)
    bot.stop()
    t.join(5)
    assert sum(i.feedback.count(msg) for i in brain.inputs) == 1
    assert bot.notebook.entries == {}


def test_second_turn_gets_recent_memory(tmp_path):
    brain = RecordingBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    bot.stop()
    t.join(5)
    assert len(brain.inputs[0].recent_memory) == 0
    assert len(brain.inputs[1].recent_memory) == 1


class CountingEmu(FakeEmu):
    def __init__(self, die_after=None):
        super().__init__(die_after)
        self.n = 0
        self.first_press_n = None  # frame count when the first press ran

    def step(self, pressed=frozenset()):
        if pressed and self.first_press_n is None:
            self.first_press_n = self.n
        super().step(pressed)
        self.n += 1

    def read_memory(self, address, length):
        data = bytearray(length)
        if address == 0xC000:
            data[0] = self.n % 256  # a byte that changes every frame, with nothing pressed
        return bytes(data)


def test_turn_input_carries_idle_memory(tmp_path):
    brain = RecordingBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 3)
    bot.stop()
    t.join(5)
    assert brain.inputs[0].idle_memory == []
    assert len(brain.inputs[1].idle_memory) == 1
    assert len(brain.inputs[2].idle_memory) == 2
    for pair in brain.inputs[2].idle_memory:
        assert isinstance(pair, tuple) and len(pair) == 2
        assert all(isinstance(m, dict) for m in pair)
        assert pair == ({}, {})  # memory never changes here, so nothing changed on its own


class GatedCountingEmu(CountingEmu):
    """CountingEmu whose frames the test paces by what the bot has seen, never by wall-clock time.

    The emulator is unthrottled in these tests, so left alone the number of frames between two events depends on
    how fast the other threads run. attach() ties it to the bot instead: it never runs more than AHEAD frames
    past the newest frame the bot has fetched, and when the first turn starts it is parked two frames after that
    turn's screen. Every gap the test compares is then bounded (2..AHEAD frames), whatever the machine's speed.
    """

    AHEAD = 40  # past the 30 frames the bot waits to settle, well under the 128 the mod-256 compare allows

    def __init__(self):
        super().__init__()
        self.cond = threading.Condition()
        self.limit = self.AHEAD
        self.seen = -1  # newest frame_no the bot fetched
        self.pinned = self.released = False

    def step(self, pressed=frozenset()):
        with self.cond:
            self.cond.wait_for(lambda: self.n < self.limit)
        super().step(pressed)

    def attach(self, bot):
        latest, start_turn = bot.loop.latest, bot._start_turn

        def watched():
            obs = latest()
            with self.cond:
                self.seen = max(self.seen, obs.frame_no)
                if not (self.pinned or self.released):
                    self.limit = max(self.limit, self.seen + self.AHEAD)
                    self.cond.notify_all()
            return obs

        def pinned_start(obs, t):
            with self.cond:
                if not (self.pinned or self.released):  # the first turn only
                    self.pinned = True
                    self.limit = obs.frame_no + 2
                    self.cond.notify_all()
            return start_turn(obs, t)

        bot.loop.latest, bot._start_turn = watched, pinned_start

    def parked_and_seen(self):
        """Parked at its limit, and the bot has fetched the frame it is parked on."""
        with self.cond:
            return self.pinned and self.n >= self.limit and self.seen >= self.n

    def release(self):
        with self.cond:
            self.released = True
            self.limit = float("inf")
            self.cond.notify_all()


class HeldReplyBrain(RecordingBrain):
    """Hands its presses over during its first turn and keeps that turn open until the bot has written
    turn_early, so the idle pair is recorded before the second turn starts. The emulator stays parked from the
    turn's start until the presses are queued, and the presses are handed over only once the bot has fetched the
    parked frame, so the bot's memory read can neither run ahead of the press nor lag behind the park."""

    def __init__(self, presses, emu, run_dir):
        super().__init__(presses)
        self.emu, self.run_dir = emu, run_dir

    def take_turn(self, inp, escalate):
        self.inputs = getattr(self, "inputs", []) + [inp]
        self.calls.append(escalate)
        first = len(self.inputs) == 1
        if first:
            wait_until(self.emu.parked_and_seen, timeout=30, what="the emulator to park and the bot to see it")
        try:
            inp.on_presses(list(self.presses), "t")
            wait_until(lambda: turn_early_written(self.run_dir), timeout=30,
                       what="the bot to start the early presses")
        finally:
            if first:
                self.emu.release()
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None, None)


def turn_early_written(run_dir):
    path = run_dir / "events.jsonl"
    return path.exists() and '"kind": "turn_early"' in path.read_text()


def test_idle_memory_pairs_turn_start_with_a_later_memory(tmp_path):
    emu = GatedCountingEmu()
    brain = HeldReplyBrain([A], emu, tmp_path)  # its presses start early, through _start_early_presses
    bot = Bot(emu, brain, None, tmp_path, realtime=False)
    emu.attach(bot)
    t = run_bg(bot)
    try:
        wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=30, what="the second turn to start")
    finally:
        emu.release()
        bot.stop()
        t.join(5)
    assert len(brain.inputs[1].idle_memory) == 1
    pair = brain.inputs[1].idle_memory[0]
    assert 0xC000 in pair[0]
    assert pair[1][0xC000] != pair[0][0xC000]  # the byte changes every frame, so it is recorded
    # the second memory was read no later than the first press
    assert (emu.first_press_n - pair[1][0xC000]) % 256 < 128


def test_no_idle_memory_while_the_fast_loop_presses(tmp_path):
    brain = RecordingBrain([], delay=0.3)  # a turn in flight gives the fast loop its frames, as in test_fast_question_failure_reaches_the_next_turn_not_the_notebook
    bot = Bot(FakeEmu(), brain, FakeFast(), tmp_path, realtime=False)
    bot.notebook.fast = FastQuestion("q", {"B": "b"})
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 3, timeout=10)
    bot.stop()
    t.join(5)
    assert all(i.idle_memory == [] for i in brain.inputs)


class TurnBrain(RecordingBrain):
    def take_turn(self, inp, escalate):
        super().take_turn(inp, escalate)
        return SlowDecision("turn thought", list(self.presses),
                            [{"op": "add", "kind": "lesson", "text": "walls block"}],
                            [], [], "m", 0.0, None, None, expect="door opens")


def test_second_turn_gets_recent_turn(tmp_path):
    brain = TurnBrain([Press(frozenset({"B", "UP"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    bot.stop()
    t.join(5)
    assert brain.inputs[0].recent_turns == []
    (turn,) = brain.inputs[1].recent_turns
    assert turn.thought == "turn thought"
    assert turn.buttons == ["B+UP"]
    assert turn.expect == "door opens"
    assert turn.notebook == ["add lesson: walls block"]
    assert turn.screen_changed is brain.inputs[1].screen_changed


def test_recent_turns_keep_last_fifty(tmp_path):
    brain = TurnBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= PRESS_HISTORY_TURNS + 3, timeout=60)
    bot.stop()
    t.join(5)
    for i, inp in enumerate(brain.inputs):
        assert len(inp.recent_turns) == min(i, PRESS_HISTORY_TURNS)


def test_turn_records_notebook_goal(tmp_path):
    brain = TurnBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    bot.notebook.apply([{"op": "goal", "text": "reach the door"}], 1.0)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    bot.stop()
    t.join(5)
    assert brain.inputs[1].recent_turns[0].goal == "reach the door"


def test_turn_gets_run_dir_and_turn_start_reports_screen_changed(tmp_path):
    brain = RecordingBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: getattr(brain, "inputs", []))
    stop_join(bot, t)
    assert brain.inputs[0].run_dir == bot.run_dir
    start = next(e for e in events(tmp_path) if e["kind"] == "turn_start")
    assert isinstance(start["screen_changed"], bool)


def test_turn_event_and_archive_carry_ttft_and_finish_reason(tmp_path):
    class TimedBrain(FakeBrain):
        def take_turn(self, inp, escalate):
            d = super().take_turn(inp, escalate)
            d.ttft_s, d.finish_reason = 0.75, "stop"
            d.prompt = {"t": time.time(), "system": "SYS", "user": "USER TEXT"}
            return d

    bot = Bot(FakeEmu(), TimedBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    wait_until(lambda: archived(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["ttft_s"] == 0.75 and turn["finish_reason"] == "stop"
    rec = archived(tmp_path)[0]
    assert rec["ttft_s"] == 0.75 and rec["finish_reason"] == "stop"


def test_turn_event_has_expect_and_notebook_ops(tmp_path):
    brain = TurnBrain([A])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["expect"] == "door opens"
    assert turn["notebook_ops"] == ["add lesson: walls block"]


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
    assert any(e["kind"] == "turn" for e in events(tmp_path))


def stop_join(bot, t):
    bot.stop()
    t.join(5)


def kinds(run_dir):
    return [e["kind"] for e in events(run_dir)]


def _has_kind(run_dir, kind):
    return (run_dir / "events.jsonl").exists() and kind in kinds(run_dir)


class SettingsBrain(FakeBrain):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        from pimlo.config import Settings
        self.settings = Settings()


def test_turn_events_and_png(tmp_path):
    bot = Bot(FakeEmu(), SettingsBrain([Press(frozenset({"B", "UP"}), 1, 0)]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    ev = events(tmp_path)
    assert (tmp_path / "turn.png").read_bytes()[:4] == b"\x89PNG"
    start = next(e for e in ev if e["kind"] == "turn_start")
    assert start["model"] == bot.slow_brain.settings.slow_model and start["escalated"] is False
    turn = next(e for e in ev if e["kind"] == "turn")
    assert turn["buttons"] == ["B+UP"] and turn["goal"] is None
    assert turn["prompt_tokens"] is None and turn["completion_tokens"] is None


def test_wait_only_turn_is_labelled_wait(tmp_path):
    bot = Bot(FakeEmu(), SettingsBrain([Press(frozenset(), 0, 30)]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["buttons"] == ["wait 30"]


def test_turn_writes_only_turn_event_kinds(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.BACKOFF_START_S", 0.0)  # retry the failed turn at once
    bot = Bot(FakeEmu(), ChatBrain(fail_first=True), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and {"turn", "turn_failed"} <= set(kinds(tmp_path)))
    stop_join(bot, t)
    ks = kinds(tmp_path)
    assert {"turn_start", "turn_failed", "turn"} <= set(ks)
    assert not [k for k in ks if "look" in k]

def test_frame_sink_disabled_on_error(tmp_path):
    calls = []

    def sink(frame):
        calls.append(frame.shape)
        raise RuntimeError("nope")

    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, frame_sink=sink)
    t = run_bg(bot)
    wait_until(lambda: calls and bot.loop.latest().frame_no > 50)
    time.sleep(0.1)
    stop_join(bot, t)
    assert len(calls) == 1 and kinds(tmp_path).count("frame_sink_failed") == 1


def test_frame_sink_receives_frames(tmp_path):
    calls = []
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, frame_sink=calls.append)
    t = run_bg(bot)
    wait_until(lambda: len(calls) > 5)
    stop_join(bot, t)


def test_pause_resume_turn_now(tmp_path):
    brain = FakeBrain(presses=[Press(frozenset({"A"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, turn_every_s=1e9)
    t = run_bg(bot)
    wait_until(lambda: len(brain.calls) >= 1)
    bot.command("pause")
    wait_until(lambda: bot.status()["paused"])
    wait_until(lambda: (tmp_path / "paused").exists())  # the marker is written just after the status flips
    n = len(brain.calls)
    bot.command("turn_now")
    time.sleep(0.2)
    assert len(brain.calls) == n  # paused: no turns
    bot.command("resume")
    wait_until(lambda: len(brain.calls) > n)
    assert not (tmp_path / "paused").exists()
    stop_join(bot, t)
    k = kinds(tmp_path)
    assert "paused" in k and "resumed_play" in k
    cmds = [e for e in events(tmp_path) if e["kind"] == "command"]
    assert [c["name"] for c in cmds][:2] == ["pause", "turn_now"]


def test_pause_survives_a_restart(tmp_path):
    brain = FakeBrain(presses=[Press(frozenset({"A"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, turn_every_s=1e9)
    t = run_bg(bot)
    wait_until(lambda: len(brain.calls) >= 1)
    bot.command("pause")
    wait_until(lambda: (tmp_path / "paused").exists())
    stop_join(bot, t)

    brain2 = FakeBrain(presses=[Press(frozenset({"A"}), 1, 0)])
    bot2 = Bot(FakeEmu(), brain2, None, tmp_path, realtime=False, turn_every_s=1e9)
    assert bot2.status()["paused"]
    t2 = run_bg(bot2)
    n = bot2.loop.latest().frame_no
    wait_until(lambda: bot2.loop.latest().frame_no > n + 100)
    assert brain2.calls == []  # still paused after the restart: no turns
    assert bot2.status()["paused"] and not bot2.status()["turn_in_flight"]
    bot2.command("resume")
    wait_until(lambda: len(brain2.calls) >= 1)
    assert not (tmp_path / "paused").exists()
    stop_join(bot2, t2)
    assert kinds(tmp_path).count("paused") == 2  # the pause, and the restart that kept it


def test_command_after_stop_is_refused_not_lost(tmp_path):
    # The admin keeps answering while a stopping process shuts down; a command then must not vanish.
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, turn_every_s=1e9)
    t = run_bg(bot)
    wait_until(lambda: bot.loop.latest().frame_no > 10)
    stop_join(bot, t)
    assert bot.status()["stopping"]
    with pytest.raises(BotStopped):
        bot.command("pause")
    assert not (tmp_path / "paused").exists()


def test_command_queued_before_stop_is_applied_on_the_way_out(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, turn_every_s=1e9)
    bot.command("pause")
    bot.stop()  # stops before the loop's first tick could drain the queue
    bot.run(None)
    assert (tmp_path / "paused").exists()
    assert "command" in kinds(tmp_path) and "paused" in kinds(tmp_path)


def test_turn_now_triggers_turn(tmp_path):
    brain = FakeBrain(presses=[Press(frozenset({"A"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, FakeFast(), tmp_path, realtime=False, turn_every_s=1e9)
    bot.notebook.fast = FastQuestion("q", {"B": "b"})
    t = run_bg(bot)
    wait_until(lambda: len(brain.calls) >= 1)
    n = len(brain.calls)
    bot.command("turn_now")
    wait_until(lambda: len(brain.calls) > n)
    stop_join(bot, t)


def test_reset_is_not_supported(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("reset")
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "command_failed" in kinds(tmp_path))
    stop_join(bot, t)
    e = next(e for e in events(tmp_path) if e["kind"] == "command_failed")
    assert e["name"] == "reset" and "not supported" in e["error"]
    assert "reset" not in kinds(tmp_path)


def test_set_models(tmp_path):
    bot = Bot(FakeEmu(), SettingsBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("set_models", slow="a")
    wait_until(lambda: (tmp_path / "models.json").exists())
    bot.command("set_models", escalation="b")
    wait_until(lambda: bot.status()["escalation_model"] == "b")
    stop_join(bot, t)
    st = bot.status()
    assert (st["slow_model"], st["escalation_model"]) == ("a", "b")
    assert json.loads((tmp_path / "models.json").read_text()) == {"slow": "a", "escalation": "b"}


def test_failing_command_is_logged_and_bot_keeps_ticking(tmp_path):
    brain = FakeBrain()
    brain.settings = None  # dataclasses.replace(None, ...) raises in _set_models
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("set_models", slow="a")
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "command_failed" in kinds(tmp_path))
    n = bot.loop.latest().frame_no
    wait_until(lambda: bot.loop.latest().frame_no > n + 100)
    assert bot.loop.alive()
    stop_join(bot, t)
    e = next(e for e in events(tmp_path) if e["kind"] == "command_failed")
    assert e["name"] == "set_models" and e["error"].startswith(("TypeError", "AttributeError"))
    assert "fatal" not in kinds(tmp_path)


def test_turn_in_flight_at_pause_is_discarded(tmp_path):
    gate = threading.Event()

    class GatedBrain(FakeBrain):
        # only the first turn is held open and carries presses; later turns are empty
        def take_turn(self, inp, escalate):
            self.calls.append(escalate)
            if len(self.calls) == 1:
                gate.wait(5)
                presses = [Press(frozenset({"UP"}), 3, 0)]
            else:
                presses = []
            return SlowDecision("t", presses, [], [], [], "m", 0.0, None, None)

    emu = FakeEmu()
    brain = GatedBrain()
    bot = Bot(emu, brain, None, tmp_path, realtime=False, turn_every_s=1e9)
    t = run_bg(bot)
    wait_until(lambda: len(brain.calls) == 1)
    bot.command("pause")
    wait_until(lambda: bot.status()["paused"])
    gate.set()
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn_discarded" in kinds(tmp_path))  # collected while still paused
    assert bot.status()["paused"] and not bot.status()["turn_in_flight"]
    assert frozenset({"UP"}) not in emu.steps  # nothing applied while paused
    bot.command("resume")
    wait_until(lambda: "turn_discarded" in kinds(tmp_path))
    wait_until(lambda: len(brain.calls) >= 2)
    stop_join(bot, t)
    assert frozenset({"UP"}) not in emu.steps
    assert all(e["presses"] == 0 for e in events(tmp_path) if e["kind"] == "turn")
    d = next(e for e in events(tmp_path) if e["kind"] == "turn_discarded")
    assert d["reason"] == "paused"


def test_turn_png_failure_is_not_fatal(tmp_path, monkeypatch):
    def boom(frame):
        raise ValueError("odd frame")

    monkeypatch.setattr("pimlo.bot.grid_png", boom)
    bot = Bot(FakeEmu(), FakeBrain([A]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    assert kinds(tmp_path).count("turn_png_failed") >= 1
    assert "fatal" not in kinds(tmp_path)


def test_turn_runs_on_daemon_thread_and_does_not_hold_exit(tmp_path):
    # a turn that is still running (30 s) must not delay the process exit
    script = textwrap.dedent(f"""
        import sys, threading
        sys.path.insert(0, {os.path.dirname(__file__)!r})
        from test_bot import FakeBrain, FakeEmu
        from pimlo.bot import Bot

        started = threading.Event()

        class Brain(FakeBrain):
            def take_turn(self, inp, escalate):
                print("daemon", threading.current_thread().daemon, flush=True)
                started.set()
                return super().take_turn(inp, escalate)

        bot = Bot(FakeEmu(), Brain(delay=30), None, {str(tmp_path)!r}, realtime=False)
        t = threading.Thread(target=bot.run, args=(None,))
        t.start()
        assert started.wait(5)  # the turn is in flight when the bot stops
        bot.stop()
        t.join(5)
        print("run returned", not t.is_alive(), flush=True)
    """)
    t0 = time.monotonic()
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    assert "daemon True" in out.stdout and "run returned True" in out.stdout
    assert time.monotonic() - t0 < 15  # the turn sleeps 30 s; exit must not wait for it


class OpsBrain(FakeBrain):
    def take_turn(self, inp, escalate):
        self.calls.append(escalate)
        op = {"op": "add", "kind": "belief", "text": "pressing A opens the menu", "evidence": "turn 1"}
        return SlowDecision("t", [], [op], [], [], "m", 0.0, None, None)


def test_notebook_saved_after_turn_that_changes_it(tmp_path):
    bot = Bot(FakeEmu(), OpsBrain(), None, tmp_path, realtime=False, snapshot_every_s=1e9)
    t = run_bg(bot)
    nb = tmp_path / "notebook.json"
    wait_until(lambda: nb.exists() and json.loads(nb.read_text())["entries"])
    assert not list(tmp_path.glob("snapshot-*.state"))  # saved by the turn, not by a snapshot
    stop_join(bot, t)


def test_notebook_save_failure_is_logged_not_fatal(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(), OpsBrain(), None, tmp_path, realtime=False, snapshot_every_s=1e9)

    def boom(path):
        raise OSError("disk full")

    monkeypatch.setattr(bot.notebook, "save", boom)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "notebook_save_failed" in kinds(tmp_path))
    stop_join(bot, t)
    assert "fatal" not in kinds(tmp_path)


class ChatBrain:
    """Records every turn's input; answers only a new operator message. Fails the first turn if asked."""

    def __init__(self, fail_first=False):
        self.inputs, self.fail_first = [], fail_first

    def take_turn(self, inp, escalate):
        self.inputs.append(inp)
        if self.fail_first and len(self.inputs) == 1:
            return SlowDecision("", [], [], [], ["planner call failed: boom"], "m", 0.0, None, None)
        return SlowDecision("t", [], [], [], [], "m", 0.0, None, None, reply="ok" if inp.operator_new else "")


def chat_lines(run_dir):
    """The chat lines in operator.jsonl, without the bot's "delivered" bookkeeping markers."""
    p = run_dir / "operator.jsonl"
    rows = [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []
    return [r for r in rows if r["from"] != "delivered"]


def test_say_is_delivered_once_and_reply_appended(tmp_path):
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="  hello  ")
    wait_until(lambda: any(i.operator_new for i in brain.inputs) and len(chat_lines(tmp_path)) == 2)
    wait_until(lambda: any(i.operator_new == [] and ("operator", "hello") in i.operator_history for i in brain.inputs))
    stop_join(bot, t)
    assert [i.operator_new for i in brain.inputs if i.operator_new] == [["hello"]]
    assert chat_lines(tmp_path)[0]["from"] == "operator" and chat_lines(tmp_path)[0]["text"] == "hello"
    assert chat_lines(tmp_path)[1]["from"] == "pimlo" and chat_lines(tmp_path)[1]["text"] == "ok"
    assert bot.status()["operator_pending"] == 0
    assert any(e["kind"] == "reply" and e["text"] == "ok" for e in events(tmp_path))
    assert any(e["kind"] == "operator" and e["text"] == "hello" for e in events(tmp_path))


def test_failed_turn_requeues_operator_message(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.BACKOFF_START_S", 0.0)  # retry at once
    brain = ChatBrain(fail_first=True)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="hi")
    wait_until(lambda: len(brain.inputs) >= 2 and "ok" in [c["text"] for c in chat_lines(tmp_path)])
    stop_join(bot, t)
    assert brain.inputs[0].operator_new == ["hi"] and brain.inputs[1].operator_new == ["hi"]
    assert "turn_failed" in kinds(tmp_path)
    assert [c["text"] for c in chat_lines(tmp_path)].count("hi") == 1


def test_empty_say_is_ignored_and_logged(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="   ")
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "command_failed" in kinds(tmp_path))
    stop_join(bot, t)
    e = next(e for e in events(tmp_path) if e["kind"] == "command_failed")
    assert e["name"] == "say" and e["error"] == "empty message"
    assert bot.status()["operator_pending"] == 0 and not (tmp_path / "operator.jsonl").exists()


def test_say_is_truncated_to_1000_chars(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="x" * 1500)
    wait_until(lambda: len(chat_lines(tmp_path)) == 1)
    stop_join(bot, t)
    assert chat_lines(tmp_path)[0]["text"] == "x" * 1000


def test_chat_loads_last_50_lines_and_skips_bad_ones(tmp_path):
    rows = [json.dumps({"t": float(i), "from": "operator", "text": f"m{i}"}) for i in range(60)]
    marker = json.dumps({"t": 60.0, "from": "delivered", "upto": 59.0})  # all 60 were answered
    (tmp_path / "operator.jsonl").write_text("\n".join(["junk"] + rows + [marker]) + "\n")
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="new")
    wait_until(lambda: any(i.operator_new for i in brain.inputs))
    stop_join(bot, t)
    hist = next(i.operator_history for i in brain.inputs if i.operator_new)
    assert hist == [("operator", f"m{i}") for i in range(11, 60)]  # every chat line but the new one; slow_brain keeps 8


class AlwaysFailBrain(ChatBrain):
    def take_turn(self, inp, escalate):
        self.inputs.append(inp)
        return SlowDecision("", [], [], [], ["planner call failed: boom"], "m", 0.0, None, None)


def test_undelivered_say_survives_restart_then_is_history(tmp_path):
    bot1 = Bot(FakeEmu(), ChatBrain(), None, tmp_path, realtime=False)
    bot1.command("pause")  # no turn may start before the message is recorded
    bot1.command("say", text="go to the gym")
    t1 = run_bg(bot1)
    wait_until(lambda: bot1.status()["operator_pending"] == 1)
    stop_join(bot1, t1)

    brain2 = ChatBrain()
    bot2 = Bot(FakeEmu(), brain2, None, tmp_path, realtime=False)
    assert bot2.status()["operator_pending"] == 1
    bot2.command("resume")  # the pause above is persisted, so the restarted bot starts paused
    t2 = run_bg(bot2)
    wait_until(lambda: (tmp_path / "operator.jsonl").exists() and '"delivered"' in (tmp_path / "operator.jsonl").read_text(), timeout=30)
    stop_join(bot2, t2)
    assert brain2.inputs[0].operator_new == ["go to the gym"]
    rows = [json.loads(line) for line in (tmp_path / "operator.jsonl").read_text().splitlines()]
    marker = next(r for r in rows if r["from"] == "delivered")
    assert marker["upto"] == rows[0]["t"]

    brain3 = ChatBrain()
    bot3 = Bot(FakeEmu(), brain3, None, tmp_path, realtime=False)
    assert bot3.status()["operator_pending"] == 0
    t3 = run_bg(bot3)
    wait_until(lambda: brain3.inputs)
    stop_join(bot3, t3)
    assert brain3.inputs[0].operator_new == []
    assert ("operator", "go to the gym") in brain3.inputs[0].operator_history
    assert all(who in ("operator", "pimlo") for who, _ in brain3.inputs[0].operator_history)


class EscalationRecordingBrain(ChatBrain):
    def __init__(self):
        super().__init__()
        self.escalated = []

    def take_turn(self, inp, escalate):
        self.escalated.append(escalate)
        return super().take_turn(inp, escalate)


def test_operator_turn_uses_escalation_model_and_logs_why(tmp_path):
    brain = EscalationRecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="hello")
    wait_until(lambda: any(i.operator_new for i in brain.inputs) and len(chat_lines(tmp_path)) == 2)
    stop_join(bot, t)
    idx = next(i for i, x in enumerate(brain.inputs) if x.operator_new)
    assert brain.escalated[idx] is True
    escalates = [e for e in events(tmp_path) if e["kind"] == "escalate"]
    assert escalates and all(e["reason"] == "operator" for e in escalates)


def test_latest_operator_message_is_passed_until_a_new_one_arrives(tmp_path):
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    bot.command("say", text="stay in the gym")
    wait_until(lambda: any(i.operator_latest == "stay in the gym" and ("pimlo", "ok") in i.operator_history
                           for i in brain.inputs))
    stop_join(bot, t)
    assert all(i.operator_latest == "" for i in brain.inputs if i.operator_new)
    assert all(i.operator_latest in ("", "stay in the gym") for i in brain.inputs)


def _delivering_index(brain, text):
    return next((i for i, x in enumerate(brain.inputs) if x.operator_new == [text]), None)


def test_latest_operator_message_shows_for_50_turns_then_expires(tmp_path):
    assert OPERATOR_LATEST_TURNS == 50
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    bot.command("say", text="take the stairs")
    t = run_bg(bot)
    wait_until(lambda: _delivering_index(brain, "take the stairs") is not None, timeout=60)
    k = _delivering_index(brain, "take the stairs")
    wait_until(lambda: len(brain.inputs) >= k + 52, timeout=60)
    stop_join(bot, t)
    for n in range(1, 51):
        assert brain.inputs[k + n].operator_latest == "take the stairs"
        assert brain.inputs[k + n].operator_latest_turns == 50 - n
    assert ("operator", "take the stairs") in brain.inputs[k + 50].operator_history
    assert brain.inputs[k + 51].operator_latest == ""
    assert brain.inputs[k + 51].operator_latest_turns == 0
    assert brain.inputs[k + 51].operator_history == []  # the conversation leaves the prompt with it
    expired = [e for e in events(tmp_path) if e["kind"] == "operator_expired"]
    assert [(e["text"], e["shown_turns"]) for e in expired] == [("take the stairs", 50)]


def test_newer_operator_message_restarts_the_count(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.OPERATOR_LATEST_TURNS", 3)
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    bot.command("say", text="a")
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists()
               and any(e["kind"] == "operator_expired" and e["text"] == "a" for e in events(tmp_path)))
    bot.command("say", text="b")
    wait_until(lambda: any(e["kind"] == "operator_expired" and e["text"] == "b" for e in events(tmp_path))
               and (k := _delivering_index(brain, "b")) is not None and len(brain.inputs) >= k + 5)
    stop_join(bot, t)
    k = _delivering_index(brain, "b")
    assert k is not None
    assert [(i.operator_latest, i.operator_latest_turns) for i in brain.inputs[k + 1:k + 4]] == [("b", 2), ("b", 1), ("b", 0)]
    assert brain.inputs[k + 4].operator_latest == ""
    assert all(i.operator_latest != "a" for i in brain.inputs[k:])
    ka = _delivering_index(brain, "a")
    assert k > ka + 4  # "b" was sent only after "a" expired
    assert brain.inputs[ka + 3].operator_history and brain.inputs[ka + 4].operator_history == []  # "a" expired with its history
    assert ("operator", "a") in brain.inputs[k].operator_history  # the delivering turn brings the history back
    assert ("operator", "b") in brain.inputs[k + 3].operator_history
    assert brain.inputs[k + 4].operator_history == []
    expired_b = [e for e in events(tmp_path) if e["kind"] == "operator_expired" and e["text"] == "b"]
    assert [e["shown_turns"] for e in expired_b] == [3]


def test_operator_expiry_count_survives_restart(tmp_path, monkeypatch):
    from pimlo.progress import read_events
    monkeypatch.setattr("pimlo.bot.OPERATOR_LATEST_TURNS", 3)
    (tmp_path / "operator.jsonl").write_text(
        json.dumps({"t": 100.0, "from": "operator", "text": "go"}) + "\n"
        + json.dumps({"t": 200.0, "from": "delivered", "upto": 100.0}) + "\n")
    (tmp_path / "events.jsonl").write_text(
        json.dumps({"t": 150.0, "kind": "turn_start"}) + "\n"  # before the marker: not counted
        + "not json\n"
        + json.dumps({"t": 300.0, "kind": "turn_start"}) + "\n"
        + json.dumps({"t": 400.0, "kind": "look_start"}) + "\n")  # old name for turn_start: counted
    brain1 = ChatBrain()
    bot1 = Bot(FakeEmu(), brain1, None, tmp_path, realtime=False)
    t1 = run_bg(bot1)
    wait_until(lambda: len(brain1.inputs) >= 2)
    stop_join(bot1, t1)
    assert brain1.inputs[0].operator_latest == "go" and brain1.inputs[0].operator_latest_turns == 0
    assert brain1.inputs[0].operator_history == [("operator", "go")]
    assert brain1.inputs[1].operator_latest == "" and brain1.inputs[1].operator_history == []
    expired = [e for e in read_events(tmp_path) if e["kind"] == "operator_expired"]
    assert [(e["text"], e["shown_turns"]) for e in expired] == [("go", 3)]

    brain2 = ChatBrain()
    bot2 = Bot(FakeEmu(), brain2, None, tmp_path, realtime=False)
    t2 = run_bg(bot2)
    wait_until(lambda: brain2.inputs)
    stop_join(bot2, t2)
    assert brain2.inputs[0].operator_latest == "" and brain2.inputs[0].operator_history == []
    assert len([e for e in read_events(tmp_path) if e["kind"] == "operator_expired"]) == 1


def test_no_operator_message_means_no_latest_line(tmp_path):
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(brain.inputs) >= 3)
    stop_join(bot, t)
    assert all(i.operator_latest == "" and i.operator_latest_turns == 0 for i in brain.inputs)
    assert "operator_expired" not in kinds(tmp_path)


def test_one_turn_carries_at_most_five_operator_messages(tmp_path):
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    for i in range(7):
        bot.command("say", text=f"m{i}")
    t = run_bg(bot)
    wait_until(lambda: len(brain.inputs) >= 2)
    stop_join(bot, t)
    assert brain.inputs[0].operator_new == [f"m{i}" for i in range(5)]
    assert brain.inputs[1].operator_new == ["m5", "m6"]


def test_pending_queue_is_capped_at_20_and_drops_the_oldest(tmp_path):
    brain = ChatBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    for i in range(25):
        bot.command("say", text=f"m{i}")
    t = run_bg(bot)
    wait_until(lambda: len(brain.inputs) >= 4, timeout=30)  # 20 kept, 5 per turn
    stop_join(bot, t)
    carried = [x for i in brain.inputs for x in i.operator_new]
    assert carried == [f"m{i}" for i in range(5, 25)]
    assert [e["text"] for e in events(tmp_path) if e["kind"] == "operator_dropped"] == [f"m{i}" for i in range(5)]


def test_message_moves_to_history_after_three_failed_turns(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.BACKOFF_START_S", 0.0)  # retry at once
    brain = AlwaysFailBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    bot.command("say", text="poison")
    t = run_bg(bot)
    wait_until(lambda: len(brain.inputs) >= 4, timeout=30)
    stop_join(bot, t)
    assert [i.operator_new for i in brain.inputs[:3]] == [["poison"]] * 3
    assert brain.inputs[3].operator_new == [] and ("operator", "poison") in brain.inputs[3].operator_history
    assert [e["text"] for e in events(tmp_path) if e["kind"] == "operator_undeliverable"] == ["poison"]


def test_turn_now_does_not_bypass_failure_backoff(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.BACKOFF_START_S", 60.0)
    brain = ChatBrain(fail_first=True)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn_failed" in kinds(tmp_path))
    bot.command("say", text="hi")
    wait_until(lambda: bot.status()["operator_pending"] == 1)
    stop_join(bot, t)
    assert kinds(tmp_path).count("turn_start") == 1  # the say did not start a turn during the backoff
    assert len(brain.inputs) == 1


def test_blank_reply_is_not_stored(tmp_path):
    class BlankReplyBrain(FakeBrain):
        def take_turn(self, inp, escalate):
            return SlowDecision("t", [], [], [], [], "m", 0.0, None, None, reply="   ")

    bot = Bot(FakeEmu(), BlankReplyBrain(), None, tmp_path, realtime=False)
    bot.command("say", text="hi")
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    assert [c["from"] for c in chat_lines(tmp_path)] == ["operator"]
    assert "reply" not in kinds(tmp_path)


def test_turn_screen_new_then_seen_and_screens_file_written(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    obs = SimpleNamespace(frame_no=0, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    assert (tmp_path / "screens.json").exists()
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    starts = [e for e in events(tmp_path) if e["kind"] == "turn_start"]
    assert (starts[0]["screen_new"], starts[0]["screen_seen"]) == (True, 0)
    assert (starts[1]["screen_new"], starts[1]["screen_seen"]) == (False, 1)
    assert bot.status()["screens_seen"] == 1


def _events_so_far(run_dir):
    path = run_dir / "events.jsonl"
    return events(run_dir) if path.exists() else []


def test_new_turn_screen_resets_stuck_trips(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot.stuck._trip("unchanged")
    bot.stuck._trip("unchanged")
    bot._stuck_pending = True
    obs = SimpleNamespace(frame_no=0, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot._start_turn(obs, time.monotonic())  # never-seen screen: progress, so no escalation
    bot._turn_future.result(5)
    assert not any(e["kind"] == "escalate" for e in _events_so_far(tmp_path))
    assert bot.stuck.escalate() is False


def test_repeated_turn_screen_with_two_trips_escalates(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    obs = SimpleNamespace(frame_no=0, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot.screens.visit(fingerprint(obs.frame))  # this screen was already visited
    bot.stuck._trip("unchanged")
    bot.stuck._trip("unchanged")
    bot._stuck_pending = True
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    assert any(e["kind"] == "escalate" for e in _events_so_far(tmp_path))


def test_screens_save_failure_is_logged_not_fatal(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)

    def disk_full():
        raise OSError("disk full")

    monkeypatch.setattr(bot.screens, "save", disk_full)
    _start_one_turn(bot)  # must not raise
    failed = [e for e in _events_so_far(tmp_path) if e["kind"] == "screens_save_failed"]
    assert failed and "disk full" in failed[0]["error"]


def test_garbage_screens_file_logs_screens_load_failed(tmp_path):
    (tmp_path / "screens.json").write_text("not json at all {", encoding="utf-8")
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    assert bot.screens.load_error
    t = run_bg(bot)
    wait_until(lambda: any(e["kind"] == "screens_load_failed" for e in _events_so_far(tmp_path)))
    stop_join(bot, t)
    assert [e for e in events(tmp_path) if e["kind"] == "screens_load_failed"][0]["error"]


class OncePressBrain(FakeBrain):
    """Presses only on the first turn; records every TurnInput it gets."""

    def __init__(self, presses):
        super().__init__(presses)
        self.inputs = []

    def take_turn(self, inp, escalate):
        self.inputs.append(inp)
        decision = super().take_turn(inp, escalate)
        self.presses = []
        return decision


def _two_turns_with_press(tmp_path):
    brain = OncePressBrain([Press(frozenset({"UP"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: [e["kind"] for e in _events_so_far(tmp_path)].count("turn_start") >= 2
               and (tmp_path / "affordances.json").exists())
    stop_join(bot, t)
    return bot, brain


def test_presses_between_turns_are_recorded_on_the_turn_screen(tmp_path):
    _two_turns_with_press(tmp_path)
    fp = fingerprint(np.zeros((2, 2, 3), dtype=np.uint8))
    stats = Affordances(tmp_path / "affordances.json").lookup(fp)
    assert [s.key for s in stats] == ["UP"]
    assert sum(stats[0].counts.values()) == 1


def test_turn_input_carries_affordances_of_its_screen(tmp_path):
    bot, brain = _two_turns_with_press(tmp_path)
    assert brain.inputs[0].affordances == []
    assert [s.key for s in brain.inputs[1].affordances] == ["UP"]
    assert brain.inputs[1].affordances == bot.affordances.lookup(fingerprint(brain.inputs[1].obs.frame))
    first_fp = fingerprint(np.zeros((2, 2, 3), dtype=np.uint8))
    assert bot.affordances.pressed(first_fp) == {"UP"}


def test_no_presses_between_turns_records_nothing(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    _start_one_turn(bot)
    _start_one_turn(bot)
    assert len(bot.affordances) == 0
    assert not (tmp_path / "affordances.json").exists()


def test_affordances_save_failure_is_logged_not_fatal(tmp_path, monkeypatch):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)

    def disk_full():
        raise OSError("disk full")

    monkeypatch.setattr(bot.affordances, "save", disk_full)
    bot._aff_prev = fingerprint(np.zeros((2, 2, 3), dtype=np.uint8))
    bot._aff_labels = ["UP"]
    _start_one_turn(bot)  # must not raise
    failed = [e for e in _events_so_far(tmp_path) if e["kind"] == "affordances_save_failed"]
    assert failed and "disk full" in failed[0]["error"]


def test_garbage_affordances_file_logs_affordances_load_failed(tmp_path):
    (tmp_path / "affordances.json").write_text("not json at all {", encoding="utf-8")
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    assert bot.affordances.load_error
    t = run_bg(bot)
    wait_until(lambda: any(e["kind"] == "affordances_load_failed" for e in _events_so_far(tmp_path)))
    stop_join(bot, t)
    assert [e for e in events(tmp_path) if e["kind"] == "affordances_load_failed"][0]["error"]


def test_stuck_event_carries_reason(tmp_path):
    brain = FakeBrain([A] * 4)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, stuck=StuckFlag(repeat_limit=2, unchanged_limit=2))
    t = run_bg(bot)
    wait_until(lambda: any(e["kind"] == "stuck" for e in _events_so_far(tmp_path)))
    stop_join(bot, t)
    stuck = [e for e in events(tmp_path) if e["kind"] == "stuck"]
    assert stuck and stuck[0]["reason"] in ("repeat", "unchanged")


def test_goal_unchanged_for_goal_limit_turns_trips_stuck(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False, turn_every_s=0.01,
              stuck=StuckFlag(goal_limit=2))
    t = run_bg(bot)
    wait_until(lambda: any(e["kind"] == "stuck" for e in _events_so_far(tmp_path)))
    stop_join(bot, t)
    stuck = [e for e in events(tmp_path) if e["kind"] == "stuck"]
    assert stuck[0]["reason"] == "goal"
    assert sum(1 for e in events(tmp_path) if e["kind"] == "turn") >= 2


def test_turn_input_carries_goal_age_and_trips(tmp_path):
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    bot.stuck.goal_age = 41
    bot.stuck.goal_trips = 3
    _start_one_turn(bot)
    inp = brain.inputs[-1]
    assert inp.goal_age == 41
    assert inp.goal_trips == 3


def test_turn_input_carries_stuck_reason_and_count(tmp_path):
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, stuck=StuckFlag(unchanged_limit=7))
    bot.stuck._trip("unchanged")
    bot._stuck_pending = True
    _start_one_turn(bot)
    inp = brain.inputs[-1]
    assert inp.stuck and inp.stuck_reason == "unchanged" and inp.stuck_count == 7


def test_turn_input_has_no_stuck_reason_when_not_stuck(tmp_path):
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    _start_one_turn(bot)
    inp = brain.inputs[-1]
    assert not inp.stuck and inp.stuck_reason is None and inp.stuck_count == 0


def test_one_pixel_change_is_not_progress(tmp_path):
    # Two frames that differ in one pixel: different SHA-1, same screen fingerprint.
    # Presses must still count toward the unchanged trip.
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False,
              stuck=StuckFlag(repeat_limit=100, unchanged_limit=3))
    f1 = np.zeros((144, 160, 3), dtype=np.uint8)
    f2 = f1.copy()
    f2[70, 80, 0] = 3
    assert bot.stuck.signature(f1) != bot.stuck.signature(f2)
    log = []
    bot.loop.pressed_log = lambda: log
    for i, frame in enumerate((f1, f2, f1, f2)):
        log.append((i + 1, "slow", A))
        bot._track_progress(SimpleNamespace(frame=frame, memory={}))
    assert bot.stuck.reason == "unchanged"


def _add_lessons(bot, votes):
    texts = ["walls block the way", "doors open slowly", "water is deep", "ladders climb up",
             "keys unlock gates", "stairs lead down", "signs are readable", "traps hurt badly"][:len(votes)]
    for i, text in enumerate(texts):
        bot.notebook.apply([{"op": "add", "kind": "lesson", "text": text}], float(i + 1))
    for e, v in zip(sorted(bot.notebook.entries.values(), key=lambda e: e.created), votes):
        e.votes = v


def _start_one_turn(bot):
    obs = SimpleNamespace(frame_no=0, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)


def test_no_idle_window_when_a_turn_starts_unsettled(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._idle_from = 100
    obs = SimpleNamespace(frame_no=100 + SETTLE_FRAMES - 1, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    assert bot._idle_start is None  # a press may still be showing

    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._idle_from = 100
    obs = SimpleNamespace(frame_no=100 + SETTLE_FRAMES, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={})
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    assert bot._idle_start is not None


def test_stuck_escalation_halves_notebook_votes(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    _add_lessons(bot, [20, 3, 1, 7, 8, 9, 10, 11])
    bot.stuck.escalate = lambda: True
    bot._stuck_pending = True
    _start_one_turn(bot)
    assert [e.votes for e in sorted(bot.notebook.entries.values(), key=lambda e: e.created)] == \
        [10, 1, 1, 7, 8, 9, 10, 11]


def test_stuck_escalation_with_halve_keeps_start_keeps_two_votes(tmp_path):
    run_settings.save(tmp_path, "halve_keeps_start", True)
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    _add_lessons(bot, [20, 3, 1, 7, 8, 9, 10, 11])
    bot.stuck.escalate = lambda: True
    bot._stuck_pending = True
    _start_one_turn(bot)
    assert [e.votes for e in sorted(bot.notebook.entries.values(), key=lambda e: e.created)] == \
        [10, 2, 1, 7, 8, 9, 10, 11]


def test_stuck_without_escalation_leaves_votes(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    _add_lessons(bot, [20, 3, 1, 7, 8, 9, 10, 11])
    bot.stuck.escalate = lambda: False
    bot._stuck_pending = True
    _start_one_turn(bot)
    assert [e.votes for e in sorted(bot.notebook.entries.values(), key=lambda e: e.created)] == \
        [20, 3, 1, 7, 8, 9, 10, 11]


def test_operator_escalation_does_not_halve_votes(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    _add_lessons(bot, [20, 3, 1, 7, 8, 9, 10, 11])
    bot._operator_pending.append(bot._record("operator", "go left"))
    _start_one_turn(bot)
    assert [e.votes for e in sorted(bot.notebook.entries.values(), key=lambda e: e.created)] == \
        [20, 3, 1, 7, 8, 9, 10, 11]


def test_progress_never_reaches_the_model(tmp_path):
    from pimlo.progress import Probe
    from pimlo.prompts import get_text
    from pimlo.slow_brain import build_prompt
    sentinel = "SENTINEL-PROGRESS"
    catalog = [{"id": f"{sentinel}-badge", "label": f"{sentinel} badge", "kind": "badge"}]
    probe = Probe(fn=lambda memory: {
        "state": {"note": sentinel}, "display": [{"key": "k", "label": sentinel, "value": "1"}],
        "position": [0, 1, 2], "area": {"id": "0", "label": f"{sentinel} area"},
        "phase": "overworld", "reached": [f"{sentinel}-badge"]}, catalog=catalog)
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, progress_probe=probe)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2 and (tmp_path / "progress.json").exists(),
               timeout=10)
    bot.stop()
    t.join(5)
    assert sentinel in (tmp_path / "progress.json").read_text()  # the probe really ran
    for inp in brain.inputs:
        assert sentinel not in repr(inp)
        assert sentinel not in build_prompt(inp)[0]
    assert sentinel not in get_text(tmp_path, "player_brief")  # the system prompt every slow turn sends


def test_game_facts_reach_the_turn_input(tmp_path):
    from pimlo.progress import Probe
    from pimlo.slow_brain import build_sections
    fact = {"key": "location", "area": 7, "name": "FACT-SENTINEL", "x": 1, "y": 2}
    probe = Probe(fn=lambda memory: {
        "state": {}, "display": [], "position": [0, 1, 2], "area": {"id": "7", "label": "a"},
        "phase": "overworld", "reached": [], "facts": [fact], "xy": [1, 2]}, catalog=[])
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, progress_probe=probe)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=10)
    bot.stop()
    t.join(5)
    assert all(inp.game_facts == [fact] for inp in brain.inputs)
    assert brain.inputs[0].dwell.turns == 1
    assert brain.inputs[1].dwell.turns == 2
    assert brain.inputs[1].dwell.x == 1 and brain.inputs[1].dwell.y == 2
    text = "\n\n".join(build_sections(brain.inputs[0], facts_on=frozenset({"location"})))
    assert "- Location: area 7, x 1, y 2" in text and "FACT-SENTINEL" not in text
    text = "\n\n".join(build_sections(brain.inputs[0], facts_on=frozenset({"location"}), facts_names=True))
    assert "- Location: FACT-SENTINEL (area 7), x 1, y 2" in text
    if (tmp_path / "affordances.json").exists():  # facts never reach action memory
        assert "FACT-SENTINEL" not in (tmp_path / "affordances.json").read_text()


def test_invalid_probe_gives_no_facts_or_dwell(tmp_path):
    from pimlo.progress import Probe
    probe = Probe(fn=lambda memory: {"valid": False, "display": []}, catalog=[])
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, progress_probe=probe)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=10)
    bot.stop()
    t.join(5)
    assert all(inp.game_facts == [] for inp in brain.inputs)
    assert all(inp.dwell is None for inp in brain.inputs)


class PatternEmu(FakeEmu):
    def __init__(self):
        super().__init__()
        self.pattern = (np.arange(144 * 160 * 3) % 251).astype(np.uint8).reshape(144, 160, 3)

    def frame(self):
        return self.pattern


def test_model_image_is_raw_game_frame(tmp_path):
    from pimlo.screen import grid_png
    from pimlo.slow_brain import build_prompt
    emu = PatternEmu()
    brain = RecordingBrain()
    bot = Bot(emu, brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 1, timeout=10)
    bot.stop()
    t.join(5)
    inp = brain.inputs[0]
    assert np.array_equal(inp.obs.frame, emu.pattern)
    assert build_prompt(inp)[1] == grid_png(emu.pattern, every=16)


def test_progress_file_written_without_probe(tmp_path):
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=10)
    bot.stop()
    t.join(5)
    doc = json.loads((tmp_path / "progress.json").read_text())  # final flush at exit
    assert doc["game_probe"] is False
    assert doc["totals"]["turns"] >= 1
    assert doc["totals"]["steps"] is None


def test_probe_crash_does_not_stop_play(tmp_path):
    from pimlo.progress import Probe

    def boom(memory):
        raise RuntimeError("probe broke")

    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False,
              progress_probe=Probe(fn=boom, catalog=[]))
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=10)
    bot.stop()
    t.join(5)
    assert any(e["kind"] == "progress_failed" for e in events(tmp_path))
    doc = json.loads((tmp_path / "progress.json").read_text())
    assert "probe broke" in doc["probe_error"]


def test_broken_probe_module_does_not_stop_play(tmp_path):
    from pimlo.progress import load_probe
    integ = tmp_path / "integ"
    integ.mkdir()
    (integ / "progress_probe.json").write_text('{"module": "no_such_probe_module_for_test"}')
    brain = RecordingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path / "run", realtime=False,
              progress_probe=load_probe(integ))
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2, timeout=10)
    bot.stop()
    t.join(5)
    assert any(e["kind"] == "progress_failed" for e in events(tmp_path / "run"))
    doc = json.loads((tmp_path / "run" / "progress.json").read_text())
    assert "failed to load" in doc["probe_error"]


def _bot_with_queue(tmp_path, pending):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot.loop = SimpleNamespace(pending=lambda: pending[0])
    bot._last_turn_t = 0.0  # keep the turn_every_s timer from firing (pass t=0.0)
    return bot


def _obs(frame_no):
    return SimpleNamespace(frame_no=frame_no)


class FakeEmu50(FakeEmu):
    platform = Platform(FakeEmu.buttons, 50.0, 160, 144, FakeEmu.platform.regions)


def test_settle_follows_platform_fps(tmp_path):
    pending = [0]
    bot = Bot(FakeEmu50(), FakeBrain(), None, tmp_path, realtime=False)
    bot.loop = SimpleNamespace(pending=lambda: pending[0])
    bot._last_turn_t = 0.0
    assert bot._want_turn(_obs(100), 0.0) is False  # first idle frame starts the clock
    assert bot._want_turn(_obs(124), 0.0) is False  # 24 idle frames: half a second at 50 fps is 25
    assert bot._want_turn(_obs(125), 0.0) is True


def test_integration_dir_found_through_the_game_list(tmp_path, monkeypatch):
    from pimlo import bot as botmod
    from pimlo.emulator import RomError
    from pimlo.bot import _integration_dir

    seen = {}

    def fake_find(game_id, roms_dir):
        seen.update(game_id=game_id, roms_dir=roms_dir)
        return SimpleNamespace(integration_dir=tmp_path / "x")

    monkeypatch.setattr(botmod, "find_game", fake_find)
    s = SimpleNamespace(game="G-Genesis", rom_path=tmp_path / "r.md")
    assert _integration_dir(s, None) == tmp_path / "x"
    assert seen == {"game_id": "G-Genesis", "roms_dir": tmp_path}

    monkeypatch.setattr(botmod, "find_game", lambda game_id, roms_dir: None)
    with pytest.raises(RomError):
        _integration_dir(s, None)

    assert _integration_dir(s, tmp_path / "explicit") == tmp_path / "explicit"


def test_queue_empty_turn_waits_settle_frames(tmp_path):
    pending = [3]
    bot = _bot_with_queue(tmp_path, pending)
    assert bot._want_turn(_obs(100), 0.0) is False
    pending[0] = 0
    assert bot._want_turn(_obs(101), 0.0) is False
    assert bot._want_turn(_obs(101 + SETTLE_FRAMES - 1), 0.0) is False
    assert bot._want_turn(_obs(101 + SETTLE_FRAMES), 0.0) is True


def test_settle_counts_from_the_frame_before_the_last_step(tmp_path):
    # The game thread pops the last queued frame before stepping it, so the queue can look
    # empty while the screenshot is still one frame behind the last held frame (k + 1).
    k = 200
    pending = [1]
    bot = _bot_with_queue(tmp_path, pending)
    assert bot._want_turn(_obs(k - 1), 0.0) is False
    pending[0] = 0
    assert bot._want_turn(_obs(k), 0.0) is False
    assert bot._want_turn(_obs(k + SETTLE_FRAMES - 1), 0.0) is False
    assert bot._want_turn(_obs(k + SETTLE_FRAMES), 0.0) is True


def test_new_presses_restart_the_settle(tmp_path):
    pending = [0]
    bot = _bot_with_queue(tmp_path, pending)
    assert bot._want_turn(_obs(100), 0.0) is False
    assert bot._want_turn(_obs(100 + SETTLE_FRAMES), 0.0) is True
    pending[0] = 2
    assert bot._want_turn(_obs(101 + SETTLE_FRAMES), 0.0) is False
    pending[0] = 0
    first_empty = 102 + SETTLE_FRAMES
    assert bot._want_turn(_obs(first_empty), 0.0) is False
    assert bot._want_turn(_obs(first_empty + SETTLE_FRAMES - 1), 0.0) is False
    assert bot._want_turn(_obs(first_empty + SETTLE_FRAMES), 0.0) is True


def test_no_presses_means_no_extra_wait(tmp_path):
    bot = _bot_with_queue(tmp_path, [0])
    assert bot._want_turn(_obs(100), 0.0) is False
    assert bot._want_turn(_obs(100 + SETTLE_FRAMES), 0.0) is True
    for f in (100 + SETTLE_FRAMES + 1, 500, 501):
        assert bot._want_turn(_obs(f), 0.0) is True


def test_next_turn_screenshot_is_settled_after_presses(tmp_path):
    brain = RecordingBrain([Press(frozenset({"A"}), 4, 0)])
    # real time: unthrottled, the game runs hundreds of frames per bot tick and hides the bug
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=True)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 5, timeout=10)
    bot.stop()
    t.join(5)
    checked = 0
    for frame_no, _source, press in bot.loop.pressed_log():
        later = [inp for inp in brain.inputs if inp.obs.frame_no > frame_no]
        if not later:  # the newest presses have no following turn yet
            continue
        last_held = frame_no + press.hold
        assert later[0].obs.frame_no - last_held >= SETTLE_FRAMES - 1
        checked += 1
    assert checked >= 2


TRIGGER_SETUPS = (
    lambda b: setattr(b, "_turn_now", True),
    lambda b: setattr(b, "_stuck_pending", True),
    lambda b: setattr(b, "_handed_back", True),
    lambda b: setattr(b, "_last_turn_t", -1000.0),  # the turn_every_s timer has expired
)


def test_other_triggers_wait_for_the_settle_too(tmp_path):
    for setup in TRIGGER_SETUPS:
        pending = [5]
        bot = _bot_with_queue(tmp_path, pending)
        setup(bot)
        assert bot._want_turn(_obs(100), 0.0) is False
        pending[0] = 0
        assert bot._want_turn(_obs(101), 0.0) is False
        assert bot._want_turn(_obs(101 + SETTLE_FRAMES), 0.0) is True


def test_with_the_fast_loop_active_other_triggers_do_not_wait(tmp_path):
    for setup in TRIGGER_SETUPS:
        bot = _bot_with_queue(tmp_path, [5])
        bot.fast_loop = object()
        bot.notebook.fast = object()
        setup(bot)
        assert bot._want_turn(_obs(100), 0.0) is True


def test_with_the_fast_loop_active_a_settled_queue_alone_starts_no_turn(tmp_path):
    bot = _bot_with_queue(tmp_path, [0])
    bot.fast_loop = object()
    bot.notebook.fast = object()
    assert bot._want_turn(_obs(100), 0.0) is False
    assert bot._want_turn(_obs(100 + SETTLE_FRAMES), 0.0) is False


def test_turns_without_presses_do_not_wait_again(tmp_path):
    brain = RecordingBrain([])  # every answer has no presses
    # real time, so a needless settle would show as a 30-frame gap between turns
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=True)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 4, timeout=10)
    bot.stop()
    t.join(5)
    frames = [inp.obs.frame_no for inp in brain.inputs]
    # turn 1 starts on the startup timer and turn 2 waits one settle; after that no-press turns follow at once
    gaps = [b - a for a, b in zip(frames[1:], frames[2:])]
    assert gaps and max(gaps) < SETTLE_FRAMES, frames


class EarlyBrain(FakeBrain):
    """Hands its presses over early, then waits until the emulator has actually run them."""

    def __init__(self, emu, presses):
        super().__init__(presses)
        self.emu, self.seen = emu, []

    def take_turn(self, inp, escalate):
        self.calls.append(escalate)
        if inp.on_presses is not None:
            inp.on_presses(list(self.presses), "t")
        want, before = self.presses[0].buttons, len(self.emu.steps)
        end = time.monotonic() + 2
        while time.monotonic() < end and want not in self.emu.steps[before:]:  # presses from older turns don't count
            time.sleep(0.005)
        self.seen.append(want in self.emu.steps[before:])
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None, None)


def test_early_presses_run_before_the_reply_finishes(tmp_path):
    emu = FakeEmu()
    brain = EarlyBrain(emu, [Press(frozenset({"UP"}), 3, 0)])
    bot = Bot(emu, brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(brain.seen) >= 3)
    bot.stop()
    t.join(5)
    assert brain.seen[0] is True
    slow = [e for e in bot.loop.pressed_log() if e[1] == "slow"]
    assert len(brain.seen) <= len(slow) <= len(brain.calls)


def test_early_presses_dropped_when_turn_is_discarded(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._early = queue.SimpleQueue()
    bot._discard_turn = True
    bot._early.put(([A], "t"))
    bot._start_early_presses(_obs(0))
    assert bot.loop.pending() == 0 and bot._early_started is False
    assert not _has_kind(tmp_path, "turn_early")


def test_early_presses_dropped_when_paused(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._early = queue.SimpleQueue()
    bot._paused = True
    bot._early.put(([A], "t"))
    bot._start_early_presses(_obs(0))
    assert bot.loop.pending() == 0 and bot._early_started is False
    assert not _has_kind(tmp_path, "turn_early")


def test_early_presses_submitted_only_once(tmp_path):
    ref = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    ref.loop.submit([A], "slow")
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._early = queue.SimpleQueue()
    bot._early.put(([A], "t"))
    bot._early.put(([A], "t"))
    bot._start_early_presses(_obs(0))
    assert bot.loop.pending() == ref.loop.pending() == 1


class EarlyEventBrain(FakeBrain):
    """Hands its presses over once, then waits until the bot has written turn_early before replying."""

    def __init__(self, presses, run_dir):
        super().__init__(presses)
        self.run_dir = run_dir

    def take_turn(self, inp, escalate):
        self.calls.append(escalate)
        if inp.on_presses is not None:
            inp.on_presses(list(self.presses), "t")
        end = time.monotonic() + 2
        while time.monotonic() < end and not _has_kind(self.run_dir, "turn_early"):
            time.sleep(0.005)
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None, None)


def test_early_presses_write_one_turn_early_event_before_the_turn(tmp_path):
    brain = EarlyEventBrain([A], tmp_path)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: _has_kind(tmp_path, "turn"))
    bot.stop()
    t.join(5)
    evs = events(tmp_path)
    first_turn = next(i for i, e in enumerate(evs) if e["kind"] == "turn")
    early = [i for i, e in enumerate(evs) if e["kind"] == "turn_early" and i < first_turn]
    assert len(early) == 1
    turn_early, turn = evs[early[0]], evs[first_turn]
    assert turn_early["thought"] == "t"
    assert turn_early["buttons"] == turn["buttons"] and turn_early["buttons"]


def test_turn_without_early_presses_writes_no_turn_early(tmp_path):
    brain = RecordingBrain([A])  # hands nothing over; its presses come with the reply
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: _has_kind(tmp_path, "turn"))
    bot.stop()
    t.join(5)
    assert "turn_early" not in kinds(tmp_path)


def test_finish_turn_does_not_resubmit_early_presses(tmp_path):
    def finish(early_started):
        bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
        fut = Future()
        fut.set_result(SlowDecision("t", [A], [], [], [], "m", 0.0, None, None))
        bot._turn_future, bot._early_started = fut, early_started
        bot._finish_turn(SimpleNamespace(frame_no=0))
        return bot.loop.pending()

    assert finish(True) == 0
    assert finish(False) > 0


def test_settle_clock_runs_while_the_reply_is_still_streaming(tmp_path):
    bot = _bot_with_queue(tmp_path, [0])
    bot._turn_future = Future()
    bot._track_running_turn(_obs(100))
    bot._turn_future = None
    assert bot._want_turn(_obs(100 + SETTLE_FRAMES), 0.0) is True


class EarlyNoWaitBrain(RecordingBrain):
    def take_turn(self, inp, escalate):
        self.inputs = getattr(self, "inputs", []) + [inp]
        self.calls.append(escalate)
        if inp.on_presses is not None:
            inp.on_presses(list(self.presses), "t")
        time.sleep(0.05)
        return SlowDecision("t", list(self.presses), [], [], [], "m", 0.0, None, None)


def test_early_presses_are_settled_before_the_next_turn(tmp_path):
    brain = EarlyNoWaitBrain([Press(frozenset({"A"}), 4, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=True)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 5, timeout=10)
    bot.stop()
    t.join(5)
    checked = 0
    for frame_no, _source, press in bot.loop.pressed_log():
        later = [inp for inp in brain.inputs if inp.obs.frame_no > frame_no]
        if not later:
            continue
        last_held = frame_no + press.hold
        assert later[0].obs.frame_no - last_held >= SETTLE_FRAMES - 1
        checked += 1
    assert checked >= 2


class ArchivingBrain(FakeBrain):
    """Every decision carries the prompt and raw answer that the history archive stores."""

    def take_turn(self, inp, escalate):
        d = super().take_turn(inp, escalate)
        d.prompt = {"t": time.time(), "system": "SYS", "user": "USER TEXT"}
        d.answer = {"thought": "hi"}
        return d


class PlannerDownBrain(FakeBrain):
    def take_turn(self, inp, escalate):
        d = super().take_turn(inp, escalate)
        d.problems = ["planner call failed: connection refused"]
        d.prompt = {"t": time.time(), "system": "SYS", "user": "USER TEXT"}
        return d


def archived(run_dir):
    out = []
    for p in sorted((run_dir / "history").glob("turns-*.jsonl")):
        out += [json.loads(line) for line in p.read_text().splitlines()]
    return out


def test_events_rotation_archives_the_old_copy_first(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.EVENTS_MAX_BYTES", 100)
    (tmp_path / "events.jsonl.1").write_text('{"t": 1000.5, "kind": "old"}\n')
    old = (tmp_path / "events.jsonl.1").read_bytes()
    (tmp_path / "events.jsonl").write_text(json.dumps({"t": 2000.0, "kind": "y", "pad": "z" * 120}) + "\n")
    current = (tmp_path / "events.jsonl").read_bytes()
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot._event("x")
    assert gzip.decompress((tmp_path / "history" / "events-1000.jsonl.gz").read_bytes()) == old
    assert (tmp_path / "events.jsonl.1").read_bytes() == current
    assert kinds(tmp_path) == ["x"]


def test_history_failure_does_not_stop_rotation_and_is_logged_once(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.bot.EVENTS_MAX_BYTES", 100)
    (tmp_path / "history").write_text("not a folder")  # the archive cannot create its folder
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    logged, rotations = [], []
    real_event, real_archive = bot._event, bot.history.archive_events

    def record(kind, **fields):
        logged.append((kind, fields))
        real_event(kind, **fields)

    def count_rotation():
        rotations.append(1)
        return real_archive()

    monkeypatch.setattr(bot, "_event", record)
    monkeypatch.setattr(bot.history, "archive_events", count_rotation)
    for _ in range(5):
        bot._event("x", pad="y" * 150)
    assert len(rotations) == 4
    assert (tmp_path / "events.jsonl.1").exists()
    failed = [f for kind, f in logged if kind == "history_failed"]
    assert len(failed) == 1 and failed[0]["error"]


def test_successful_turn_is_archived_with_prompt_answer_and_frame(tmp_path):
    bot = Bot(FakeEmu(), ArchivingBrain([A]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    bot.stop()
    t.join(5)
    assert bot.history.flush()
    rec = archived(tmp_path)[0]
    assert rec["user"] == "USER TEXT"
    assert rec["answer"] == {"thought": "hi"}
    assert rec["error"] is None
    assert (rec["frame"]["w"], rec["frame"]["h"]) == (2, 2)  # FakeEmu.frame() is 2x2


def test_planner_failure_is_archived_with_its_error(tmp_path):
    bot = Bot(FakeEmu(), PlannerDownBrain(), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn_failed" in kinds(tmp_path))
    bot.stop()
    t.join(5)
    assert bot.history.flush()
    rec = archived(tmp_path)[0]
    assert "planner call failed" in rec["error"]
    assert rec["answer"] is None


def test_append_failure_never_raises_and_is_logged_once(tmp_path):
    (tmp_path / "history").write_text("not a folder")
    bot = Bot(FakeEmu(), ArchivingBrain([A]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and kinds(tmp_path).count("turn") >= 2)
    assert bot.history.flush()  # the write failure is queued now; it surfaces on the next append
    n = kinds(tmp_path).count("turn")
    wait_until(lambda: kinds(tmp_path).count("turn") > n)
    bot.stop()
    t.join(5)
    failed = [e for e in events(tmp_path) if e["kind"] == "history_failed"]
    assert len(failed) == 1 and failed[0]["error"]
    assert "fatal" not in kinds(tmp_path)


def test_decision_without_prompt_archives_nothing(tmp_path):
    bot = Bot(FakeEmu(), FakeBrain([A]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    bot.stop()
    t.join(5)
    assert not (tmp_path / "history").exists()


def test_history_root_from_settings_is_used(tmp_path):
    for root in (tmp_path / "hist", str(tmp_path / "hist")):
        run_dir = tmp_path / ("run-" + type(root).__name__)
        brain = ArchivingBrain([A])
        brain.settings = SimpleNamespace(history_dir=root, slow_model="m", escalation_model="m2")
        bot = Bot(FakeEmu(), brain, None, run_dir, realtime=False)
        t = run_bg(bot)
        wait_until(lambda: (run_dir / "events.jsonl").exists() and "turn" in kinds(run_dir))
        stop_join(bot, t)
        assert bot.history.flush()
        assert not (run_dir / "history").exists()  # nothing under the run's own folder
        segment = next((tmp_path / "hist" / run_dir.name).glob("turns-*.jsonl"))
        assert json.loads(segment.read_text().splitlines()[0])["user"] == "USER TEXT"


def test_turn_discarded_at_pause_is_archived_with_reason(tmp_path):
    gate = threading.Event()

    class GatedArchivingBrain(FakeBrain):
        # only the first turn is held open and carries presses; later turns are empty
        def take_turn(self, inp, escalate):
            self.calls.append(escalate)
            if len(self.calls) == 1:
                gate.wait(5)
                presses = [Press(frozenset({"UP"}), 3, 0)]
            else:
                presses = []
            d = SlowDecision("t", presses, [], [], [], "m", 0.0, None, None)
            d.prompt = {"t": time.time(), "system": "SYS", "user": "USER TEXT"}
            d.answer = {"thought": "hi"}
            return d

    brain = GatedArchivingBrain()
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, turn_every_s=1e9)
    t = run_bg(bot)
    wait_until(lambda: len(brain.calls) == 1)
    bot.command("pause")
    wait_until(lambda: bot.status()["paused"])
    gate.set()
    bot.command("resume")
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn_discarded" in kinds(tmp_path))
    stop_join(bot, t)
    assert bot.history.flush()
    discarded = [r for r in archived(tmp_path) if r["error"] == "discarded: paused"]
    assert len(discarded) == 1
    assert discarded[0]["user"] == "USER TEXT" and discarded[0]["answer"] == {"thought": "hi"}


def blocked_archive_dir(gate):
    """Stands in for macOS holding a file call while a privacy dialog is open."""
    def ensure_dir(self):
        gate.wait(60)
        raise PermissionError("denied")
    return ensure_dir


def test_stalled_history_write_does_not_hang_the_bot(tmp_path, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr("pimlo.history.HistoryArchive._ensure_dir", blocked_archive_dir(gate))
    bot = Bot(FakeEmu(), ArchivingBrain([A]), None, tmp_path, realtime=False)
    bot.history.stall_s = 0.2
    t = run_bg(bot)
    try:
        wait_until(lambda: (tmp_path / "events.jsonl").exists() and kinds(tmp_path).count("turn") >= 3
                   and "history_failed" in kinds(tmp_path), timeout=10)  # the stall is reported after stall_s, not after N turns
        failed = [e for e in events(tmp_path) if e["kind"] == "history_failed"]
        assert len(failed) == 1 and "stalled" in failed[0]["error"]
    finally:
        gate.set()
    n = kinds(tmp_path).count("turn")
    wait_until(lambda: kinds(tmp_path).count("turn") > n)
    assert bot.history.flush()
    stop_join(bot, t)
    failed = [e for e in events(tmp_path) if e["kind"] == "history_failed"]
    assert len(failed) == 1  # the PermissionError that ends the stall belongs to the same outage


def test_rotation_while_history_is_stalled_does_not_block_the_bot(tmp_path, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr("pimlo.history.HistoryArchive._ensure_dir", blocked_archive_dir(gate))
    monkeypatch.setattr("pimlo.bot.EVENTS_MAX_BYTES", 100)
    (tmp_path / "events.jsonl.1").write_text('{"t": 1000.5, "kind": "old"}\n')
    (tmp_path / "events.jsonl").write_text(json.dumps({"t": 2000.0, "kind": "y", "pad": "z" * 120}) + "\n")
    current = (tmp_path / "events.jsonl").read_bytes()
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False)
    bot.history.events_timeout_s = 0.2
    try:
        start = time.monotonic()
        bot._event("x")
        assert time.monotonic() - start < 1
        assert (tmp_path / "events.jsonl.1").read_bytes() == current  # rotated without waiting for the archive
        assert kinds(tmp_path) == ["history_failed", "x"]
    finally:
        gate.set()


def test_actions_history_shows_wait_only_press_as_wait():
    assert _fmt(Press(frozenset(), 0, 30), "slow") == "wait 30 (slow)"
    assert _fmt(Press(frozenset({"B", "UP"}), 8, 4), "fast") == "B+UP hold 8 wait 4 (fast)"


REPEAT = Press(frozenset({"UP"}), 2, 0, 4)  # FakeEmu's buttons are A, B, UP


def test_repeat_press_is_shown_as_xn_and_its_outcome_reaches_the_next_turns(tmp_path):
    bot = Bot(FakeEmu(), OncePressBrain([REPEAT]), None, tmp_path, realtime=False)
    brain = bot.slow_brain
    t = run_bg(bot)
    wait_until(lambda: [e["kind"] for e in _events_so_far(tmp_path)].count("turn_start") >= 3
               and "repeat" in [e["kind"] for e in _events_so_far(tmp_path)])
    stop_join(bot, t)
    evs = events(tmp_path)
    turn = next(e for e in evs if e["kind"] == "turn")
    assert turn["buttons"] == ["UP x4"]
    rep = next(e for e in evs if e["kind"] == "repeat")
    assert rep["buttons"] == "UP" and rep["of"] == 4
    # FakeEmu's screen never changes, so the repeat stops after its first repetition
    assert (rep["ran"], rep["stopped"]) == (1, "unchanged")
    note = repeat_note(REPEAT, 1, "unchanged")
    assert brain.inputs[1].recent_turns[-1].repeats == (note,)
    assert brain.inputs[2].recent_turns[-2].repeats == (note,)  # attached once, not repeated on later turns
    assert brain.inputs[2].recent_turns[-1].repeats == ()


def test_repeat_setting_off_runs_each_press_once(tmp_path):
    run_settings.save(tmp_path, "repeat_presses", False)
    emu = FakeEmu()
    bot = Bot(emu, OncePressBrain([REPEAT]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: emu.steps.count(frozenset({"UP"})) >= 2 and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["buttons"] == ["UP"]
    assert "repeat" not in kinds(tmp_path)
    assert emu.steps.count(frozenset({"UP"})) == 2  # hold 2, once
    assert [press.repeat for _, _, press in bot.loop.pressed_log()] == [1]


def test_turn_start_reports_each_press_outcome_of_the_previous_turn(tmp_path):
    brain = RecordingBrain([Press(frozenset({"A"}), 2, 0), Press(frozenset({"B"}), 2, 0)])
    bot = Bot(ButtonEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 3)
    stop_join(bot, t)
    starts = [e for e in events(tmp_path) if e["kind"] == "turn_start"]
    assert starts[0]["press_outcomes"] is None
    assert starts[1]["press_outcomes"] == [True, False]
    assert starts[2]["press_outcomes"] == [True, False]
    assert brain.inputs[1].recent_turns[-1].press_outcomes == (True, False)


def test_press_regions_are_unknown_when_a_press_was_measured_while_press_locations_was_off(tmp_path):
    brain = RecordingBrain([Press(frozenset({"A"}), 2, 0), Press(frozenset({"B"}), 2, 0)])
    take = brain.take_turn

    def take_and_switch(inp, escalate):  # press_locations goes on after the first batch was pressed
        run_settings.save(tmp_path, "press_locations", True)
        return take(inp, escalate)

    brain.take_turn = take_and_switch
    bot = Bot(CellEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    stop_join(bot, t)
    assert brain.inputs[1].recent_turns[-1].press_outcomes == (True, False)
    assert brain.inputs[1].recent_turns[-1].press_regions is None


def test_turn_without_presses_has_no_press_outcomes(tmp_path):
    brain = RecordingBrain([])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    stop_join(bot, t)
    assert all(e["press_outcomes"] is None for e in events(tmp_path) if e["kind"] == "turn_start")
    assert brain.inputs[1].recent_turns[-1].press_outcomes is None


def test_second_turn_shows_the_frame_the_first_turn_saw(tmp_path):
    brain = RecordingBrain([])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    stop_join(bot, t)
    assert brain.inputs[0].previous_frame is None
    assert brain.inputs[1].previous_frame is brain.inputs[0].obs.frame


def test_reflect_turn_is_notebook_only_on_the_escalation_model(tmp_path, monkeypatch):
    import pimlo.bot
    monkeypatch.setattr(pimlo.bot, "REFLECT_EVERY", 2)
    run_settings.save(tmp_path, "reflect", True)
    brain = RecordingBrain([Press(frozenset({"A"}), 2, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 5)
    stop_join(bot, t)
    assert [i.reflect for i in brain.inputs[:5]] == [False, False, True, False, False]
    assert brain.calls[2] is True and brain.calls[0] is False
    kinds = [e["kind"] for e in events(tmp_path) if e["kind"] in ("reflect", "turn", "escalate")]
    assert kinds[:4] == ["turn", "turn", "reflect", "turn"]  # the reflect event comes right before its turn event
    turns = [e for e in events(tmp_path) if e["kind"] == "turn"]
    assert [e["presses"] for e in turns[:4]] == [1, 1, 0, 1]  # the review turn pressed nothing
    assert [e["ops"] for e in events(tmp_path) if e["kind"] == "reflect"] == [0]


def test_reflect_setting_off_never_makes_a_review_turn(tmp_path, monkeypatch):
    import pimlo.bot
    monkeypatch.setattr(pimlo.bot, "REFLECT_EVERY", 2)
    brain = RecordingBrain([])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 5)
    stop_join(bot, t)
    assert not any(i.reflect for i in brain.inputs)
    assert not any(e["kind"] == "reflect" for e in events(tmp_path))


class CostBrain(SettingsBrain):
    """Reports each cost through the client's on_cost hook, as PlannerClient does, then answers or raises."""

    def __init__(self, costs=(), fail=False):
        super().__init__([Press(frozenset({"B"}), 1, 0)])
        self.client = SimpleNamespace(on_cost=None)
        self.costs, self.fail = list(costs), fail

    def take_turn(self, inp, escalate):
        for usd in self.costs:
            self.client.on_cost("m", usd)
        if self.fail:
            raise RuntimeError("boom")
        return super().take_turn(inp, escalate)


def test_turn_cost_is_on_the_turn_event_and_the_spend_file(tmp_path):
    bot = Bot(FakeEmu(), CostBrain([0.25]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    turn = next(e for e in events(tmp_path) if e["kind"] == "turn")
    assert turn["cost_usd"] == 0.25
    assert Spend(tmp_path / "spend.json", tmp_path.name).today() == 0.25


def test_local_turn_costs_nothing_and_writes_no_spend_file(tmp_path):
    bot = Bot(FakeEmu(), SettingsBrain([Press(frozenset({"B"}), 1, 0)]), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    assert next(e for e in events(tmp_path) if e["kind"] == "turn")["cost_usd"] == 0.0
    assert not (tmp_path / "spend.json").exists()


def test_cost_of_a_failed_turn_still_counts(tmp_path):
    bot = Bot(FakeEmu(), CostBrain([0.1], fail=True), None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn_failed" in kinds(tmp_path))
    stop_join(bot, t)
    assert Spend(tmp_path / "spend.json", tmp_path.name).today() == pytest.approx(0.1)


def test_remote_model_over_daily_cap_pauses_instead_of_starting_a_turn(tmp_path, monkeypatch):
    from pimlo import bot as bot_module
    monkeypatch.setattr(bot_module, "is_remote", lambda m, *a: True)
    spend = Spend(tmp_path / "spend.json", "r")
    spend.set_cap(0)
    brain = SettingsBrain([Press(frozenset({"B"}), 1, 0)])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False, spend=spend)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "paused" in kinds(tmp_path))
    stop_join(bot, t)
    assert (tmp_path / "paused").exists()
    assert "turn_start" not in kinds(tmp_path) and brain.calls == []
    bp = next(e for e in events(tmp_path) if e["kind"] == "budget_paused")
    assert set(bp) >= {"t", "kind", "day", "today_usd", "run_usd", "cap_usd"}
    assert bp["cap_usd"] == 0


def test_local_model_over_daily_cap_still_runs_turns(tmp_path, monkeypatch):
    from pimlo import bot as bot_module
    monkeypatch.setattr(bot_module, "is_remote", lambda m, *a: False)
    spend = Spend(tmp_path / "spend.json", "r")
    spend.set_cap(0)
    bot = Bot(FakeEmu(), SettingsBrain([Press(frozenset({"B"}), 1, 0)]), None, tmp_path, realtime=False, spend=spend)
    t = run_bg(bot)
    wait_until(lambda: (tmp_path / "events.jsonl").exists() and "turn" in kinds(tmp_path))
    stop_join(bot, t)
    assert "budget_paused" not in kinds(tmp_path)


def test_status_reports_spend_snapshot(tmp_path):
    bot = Bot(FakeEmu(), SettingsBrain(), None, tmp_path, realtime=False)
    assert set(bot.status()["spend"]) == {"day", "today_usd", "run_usd", "cap_usd"}


def test_main_keeps_spend_in_the_data_dir(tmp_path, monkeypatch):
    from pimlo import bot as bot_mod
    seen = {}

    class FakeBot:
        def __init__(self, *args, spend, **kwargs):
            seen["spend"] = spend

        def run(self, seconds, max_turns=None):
            pass

    monkeypatch.setattr("pimlo.config.load_settings", lambda: SimpleNamespace(data_dir=tmp_path / "data"))
    monkeypatch.setattr(bot_mod, "build_parts", lambda *a, **k: (None, None, None))
    monkeypatch.setattr(bot_mod, "load_probe", lambda *a: None)
    monkeypatch.setattr(bot_mod, "_integration_dir", lambda *a: None)
    monkeypatch.setattr(bot_mod, "Bot", FakeBot)
    monkeypatch.setattr(bot_mod.signal, "signal", lambda *a: None)
    bot_mod.main(["--run-dir", str(tmp_path / "runs" / "r1")])
    assert seen["spend"].path == tmp_path / "data" / "spend.json"


def _outcome_bot(tmp_path, outcomes):
    """A bot whose loop reports these PressOutcomes (no real frames), with only the repeat trip live."""
    bot = Bot(FakeEmu(), FakeBrain(), None, tmp_path, realtime=False,
              stuck=StuckFlag(repeat_limit=6, unchanged_limit=1000))
    bot.loop = SimpleNamespace(pressed_log=lambda: [(o.frame, "slow", o.press) for o in outcomes],
                               outcome_log=lambda: outcomes, repeat_log=lambda: [], pending=lambda: 0)
    return bot


def _track(bot):
    bot._track_progress(SimpleNamespace(frame_no=0, frame=np.zeros((2, 2, 3), dtype=np.uint8), memory={}))


def test_six_identical_presses_that_changed_the_screen_do_not_trip_repeat(tmp_path):
    outcomes = [PressOutcome(batch=1, changed=True, frame=i + 1, press=A) for i in range(6)]
    bot = _outcome_bot(tmp_path, outcomes)
    _track(bot)
    assert not bot.stuck.tripped()


def test_six_identical_presses_that_left_the_screen_unchanged_trip_repeat(tmp_path):
    outcomes = [PressOutcome(batch=1, changed=False, frame=i + 1, press=A) for i in range(6)]
    bot = _outcome_bot(tmp_path, outcomes)
    _track(bot)
    assert bot.stuck.tripped() and bot.stuck.reason == "repeat"


def test_press_outcomes_reach_the_stuck_flag_once(tmp_path):
    outcomes = [PressOutcome(batch=1, changed=False, frame=i + 1, press=A) for i in range(5)]
    bot = _outcome_bot(tmp_path, outcomes)
    _track(bot)
    _track(bot)  # the same five outcomes again must not count twice
    assert not bot.stuck.tripped()


def test_turn_early_lists_frames_per_press_including_a_repeat(tmp_path):
    brain = EarlyEventBrain([A, Press(frozenset({"A"}), 8, 4, 3)], tmp_path)
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: _has_kind(tmp_path, "turn"))
    bot.stop()
    t.join(5)
    early = next(e for e in events(tmp_path) if e["kind"] == "turn_early")
    assert len(early["buttons"]) == 2
    assert early["frames"] == [1, 36]


def test_turn_start_passes_each_presses_regions_of_the_previous_turn(tmp_path):
    run_settings.save(tmp_path, "press_locations", True)
    brain = RecordingBrain([Press(frozenset({"A"}), 2, 0), Press(frozenset({"B"}), 2, 0)])
    bot = Bot(CellEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 2)
    stop_join(bot, t)
    expected = tuple((o.changed, o.regions, o.most) for o in bot.loop.outcome_log()[:2])
    assert len(expected) == 2
    assert expected[0] == (True, ((2, 1, 2, 1),), False)  # the A press changed one cell
    assert brain.inputs[1].recent_turns[-1].press_regions == expected


def _scrolling_screens(n):
    """n screens of one textured background rolled 16 px left per screen, with a fixed 16x16 block at grid cell (col 4, row 3)."""
    rng = np.random.default_rng(0)
    bg = rng.integers(0, 256, size=(144, 160, 3), dtype=np.uint8)
    block = rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8)
    screens = []
    for k in range(n):
        f = np.roll(bg, -16 * k, axis=1)
        f[48:64, 64:80] = block
        screens.append(f)
    return screens


def _finish_turn_on(bot, frame):
    """Run one turn that starts on this screen and finishes, as the bot loop does."""
    obs = SimpleNamespace(frame_no=0, frame=frame, memory={})
    bot._start_turn(obs, time.monotonic())
    bot._turn_future.result(5)
    bot._finish_turn(obs)


def test_failed_turns_on_the_same_screen_do_not_add_more_scroll_masks(tmp_path):
    bot = Bot(FakeEmu(), RecordingBrain([]), None, tmp_path, realtime=False)
    s0, s1 = _scrolling_screens(2)
    _finish_turn_on(bot, s0)  # the scroll: s0 -> s1 is seen once the next turn starts
    for _ in range(3):  # three starts on s1, each failed (its future dropped, never finished)
        obs = SimpleNamespace(frame_no=0, frame=s1, memory={})
        bot._start_turn(obs, time.monotonic())
        bot._turn_future.result(5)
        bot._turn_future = None
    assert bot.fixed_region.region() is None  # one scroll is one mask; three would have made a region


def test_fixed_region_is_fed_once_per_turn_from_the_settled_screens(tmp_path):
    brain = RecordingBrain([])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    screens = _scrolling_screens(4)
    for f in screens[:3]:  # three screens make two comparisons: not enough yet
        _finish_turn_on(bot, f)
    assert bot.fixed_region.region() is None
    _finish_turn_on(bot, screens[3])  # the third comparison counts in this turn's input
    assert bot.fixed_region.region() == (3, ((4, 3, 4, 3),))
    assert brain.inputs[-1].fixed_region == (3, ((4, 3, 4, 3),))


class NowBrain(RecordingBrain):
    """Each turn's reply carries the next string of nows as its now field ("" when the list runs out)."""

    def __init__(self, nows):
        super().__init__()
        self.nows = list(nows)

    def take_turn(self, inp, escalate):
        d = super().take_turn(inp, escalate)
        d.now = self.nows.pop(0) if self.nows else ""
        return d


def test_screen_now_is_shown_once_on_the_next_turn(tmp_path):
    run_settings.save(tmp_path, "screen_now", True)
    brain = NowBrain(["a box at top", ""])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 3)
    stop_join(bot, t)
    assert [i.previous_now for i in brain.inputs[:3]] == ["", "a box at top", ""]


def test_screen_now_off_never_passes_previous_now(tmp_path):
    brain = NowBrain(["a box at top", "another"])
    bot = Bot(FakeEmu(), brain, None, tmp_path, realtime=False)
    t = run_bg(bot)
    wait_until(lambda: len(getattr(brain, "inputs", [])) >= 3)
    stop_join(bot, t)
    assert [i.previous_now for i in brain.inputs[:3]] == ["", "", ""]


def _parts_settings(tmp_path):
    return SimpleNamespace(game="G", rom_path=tmp_path / "rom", data_dir=tmp_path, planner_url="u", slow_model="m",
                           bonsai_server_api_key=None, planner_timeout_s=1.0, laya_bundle=None)


def test_build_parts_runs_the_core_in_a_service_only_when_the_run_setting_is_on(tmp_path, monkeypatch):
    from pimlo import bot as bot_module, emulator, emulator_service, planner_client, slow_brain
    monkeypatch.setattr(emulator, "RetroEmulator", lambda *a, **k: ("retro", a, k))
    monkeypatch.setattr(emulator_service, "ServiceEmulator", lambda *a, **k: ("service", a, k))
    monkeypatch.setattr(planner_client, "PlannerClient", lambda *a, **k: None)
    monkeypatch.setattr(slow_brain, "SlowBrain", lambda client, s: "brain")
    s, run = _parts_settings(tmp_path), tmp_path / "run"
    run.mkdir()
    emu, brain, fast = bot_module.build_parts(s, True, integration_dir=tmp_path, run_dir=run)
    assert emu[0] == "retro" and brain == "brain" and fast is None  # setting absent: defaults
    run_settings.save(run, "emulator_service", True)
    emu, _, _ = bot_module.build_parts(s, True, integration_dir=tmp_path, run_dir=run)
    assert emu[0] == "service" and emu[2]["save_ram_path"] == run / "battery.srm"
    assert bot_module.build_parts(s, True, integration_dir=tmp_path)[0][0] == "retro"  # no run dir given


def test_emulator_restart_is_logged_as_an_event(tmp_path):
    emu = FakeEmu()
    emu.on_restart = None  # the attribute a ServiceEmulator has; the bot sets it
    Bot(emu, FakeBrain(), None, tmp_path, realtime=False)
    emu.on_restart(reason="died", pid=1, restart_s=0.1, resumed_frame=600)
    [ev] = [e for e in events(tmp_path) if e["kind"] == "emulator_restart"]
    assert {k: v for k, v in ev.items() if k not in ("t", "kind")} == {
        "reason": "died", "pid": 1, "restart_s": 0.1, "resumed_frame": 600}
