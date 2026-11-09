import threading
import time

import numpy as np
import pytest

from pimlo.buttons import Press
from pimlo.runtime import GameLoop


class FakeEmu:
    buttons = ("A", "B", "UP")

    def __init__(self):
        self.steps: list[frozenset[str]] = []
        self.threads: set[int] = set()

    def _touch(self):
        self.threads.add(threading.get_ident())

    def step(self, pressed=frozenset()):
        self._touch()
        self.steps.append(pressed)

    def frame(self):
        self._touch()
        f = np.zeros((2, 2, 3), dtype=np.uint8)
        f[0, 0, 0] = len(self.steps) % 256
        return f

    def read_memory(self, address, length):
        self._touch()
        return bytes(length)

    def snapshot(self):
        self._touch()
        return b"state"

    def restore(self, blob):
        self._touch()
        self.restored = blob


def wait_until(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.001)
    raise AssertionError("timed out")


def test_presses_expand_to_hold_then_wait():
    g = GameLoop(FakeEmu(), realtime=False)
    # submit before start: a fast-mode loop would otherwise step idle frames first
    g.submit([Press(frozenset({"A"}), 2, 1), Press(frozenset({"B"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.latest().frame_no >= 10)
    g.stop()
    assert g.emu.steps[:4] == [frozenset({"A"}), frozenset({"A"}), frozenset(), frozenset({"B"})]
    assert [(s, p.buttons) for _, s, p in g.pressed_log()] == [
        ("slow", frozenset({"A"})),
        ("slow", frozenset({"B"})),
    ]


def test_idle_when_queue_empty():
    g = GameLoop(FakeEmu(), realtime=False)
    g.start()
    wait_until(lambda: g.latest().frame_no >= 5)
    g.stop()
    assert all(s == frozenset() for s in g.emu.steps)


def test_clear_queue_drops_pending_frames():
    g = GameLoop(FakeEmu(), realtime=True)
    g.start()
    g.submit([Press(frozenset({"A"}), 60, 0)], "x")
    g.clear_queue()
    wait_until(lambda: g.latest().queued_frames == 0)
    g.stop()


def test_realtime_paces_to_fps():
    g = GameLoop(FakeEmu(), realtime=True)
    g.start()
    time.sleep(1.0)
    g.stop()
    print("frames in 1s:", g.latest().frame_no)
    assert 54 <= g.latest().frame_no <= 66


def test_snapshot_served_between_frames():
    g = GameLoop(FakeEmu(), realtime=False)
    g.start()
    assert g.request_snapshot().result(timeout=2) == b"state"
    g.request_restore(b"blob").result(timeout=2)
    g.stop()
    assert g.emu.restored == b"blob"


def test_submit_rejects_unknown_button():
    g = GameLoop(FakeEmu(), realtime=False)
    with pytest.raises(ValueError):
        g.submit([Press(frozenset({"TURBO"}), 1, 0)], "slow")


def test_only_game_thread_touches_emulator():
    emu = FakeEmu()
    g = GameLoop(emu, realtime=False)
    g.start()
    for _ in range(50):
        g.latest()
        g.submit([Press(frozenset({"A"}), 1, 0)], "x")
    g.stop()
    assert emu.threads == {g.thread_ident}


@pytest.mark.rom
def test_real_emulator_runs_and_publishes_memory(emu):
    g = GameLoop(emu, realtime=False)
    g.start()
    wait_until(lambda: g.latest().frame_no >= 120, timeout=30)
    g.stop()
    obs = g.latest()
    assert len(obs.memory) == 0x2000 + 0x7F
    assert obs.frame.ndim == 3
