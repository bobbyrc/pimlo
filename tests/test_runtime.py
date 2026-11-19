import threading
import types
import time

import numpy as np
import pytest

from pimlo.buttons import Press
from pimlo.platform import Platform
from pimlo.runtime import GameLoop, GameLoopError, PressOutcome


class FakeEmu:
    buttons = ("A", "B", "UP")
    platform = Platform(("A", "B", "UP"), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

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


def test_realtime_paces_to_fps(monkeypatch):
    # Virtual clock: the loop's perf_counter/sleep are replaced, so pacing is
    # measured in simulated seconds and does not depend on machine speed.
    now = [0.0]
    emu = FakeEmu()
    at_one_second = []
    done = threading.Event()

    def fake_sleep(d):
        now[0] += d
        if now[0] >= 1.0 and not at_one_second:
            at_one_second.append(len(emu.steps))
            done.set()
        if done.is_set():
            real_sleep(0.001)  # idle until stop(); frames after the mark are ignored

    real_sleep = time.sleep
    fake_time = types.SimpleNamespace(perf_counter=lambda: now[0], sleep=fake_sleep)
    monkeypatch.setattr("pimlo.runtime.time", fake_time)
    g = GameLoop(emu, realtime=True)
    g.start()
    assert done.wait(10)
    g.stop()
    assert 59 <= at_one_second[0] <= 61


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


def test_thread_death_surfaces_and_fails_pending_futures():
    gate = threading.Event()

    class Boom(FakeEmu):
        def step(self, pressed=frozenset()):
            gate.wait(2)
            raise RuntimeError("boom")

    g = GameLoop(Boom(), realtime=False)
    g.start()
    fut = g.request_snapshot()
    gate.set()
    with pytest.raises(RuntimeError, match="boom"):
        fut.result(timeout=1)
    t0 = time.monotonic()
    with pytest.raises(GameLoopError):
        g.latest()
    assert time.monotonic() - t0 < 1
    wait_until(lambda: not g.alive())


def test_start_raises_when_first_frame_fails():
    class Boom(FakeEmu):
        def frame(self):
            raise RuntimeError("no frame")

    with pytest.raises(GameLoopError):
        GameLoop(Boom(), realtime=False).start()


def test_requests_after_stop_raise_and_racing_requests_resolve():
    g = GameLoop(FakeEmu(), realtime=False)
    g.start()
    futs = []

    def spam():
        for _ in range(200):
            try:
                futs.append(g.request_snapshot())
            except RuntimeError:
                return

    t = threading.Thread(target=spam)
    t.start()
    g.stop()
    t.join()
    for f in futs:
        f.exception(timeout=1)  # resolved either way; a hang raises TimeoutError
    with pytest.raises(RuntimeError, match="not running"):
        g.request_snapshot()
    with pytest.raises(RuntimeError, match="not running"):
        g.request_restore(b"x")


def test_observations_are_immutable_copies():
    g = GameLoop(FakeEmu(), realtime=False)
    g.start()
    a = g.latest()
    wait_until(lambda: g.latest().frame_no > a.frame_no)
    b = g.latest()
    g.stop()
    with pytest.raises(ValueError):
        b.frame[0, 0, 0] = 1
    assert a.memory is not b.memory
    with pytest.raises(TypeError):
        b.memory[0xC000] = 1


def test_pending_counts_hold_and_wait_before_any_frame():
    g = GameLoop(FakeEmu(), realtime=False)
    g.submit([Press(frozenset({"A"}), 3, 2)], "slow")
    assert g.pending() == 5


AUDIO = np.arange(549 * 2, dtype=np.int16).reshape(549, 2)


class AudioEmu(FakeEmu):
    def audio(self):
        self._touch()
        return AUDIO


def test_audio_sink_receives_each_step_audio():
    got = []
    g = GameLoop(AudioEmu(), realtime=False, audio_sink=got.append)
    g.start()
    wait_until(lambda: g.latest().frame_no >= 5)
    g.stop()
    assert len(got) >= 5
    for a in got:
        assert a.dtype == np.int16 and np.array_equal(a, AUDIO)


def test_failing_audio_sink_is_dropped_and_loop_keeps_running():
    calls = []

    def bad(samples):
        calls.append(samples)
        raise RuntimeError("disk full")

    g = GameLoop(AudioEmu(), realtime=False, audio_sink=bad)
    g.start()
    wait_until(lambda: g.latest().frame_no >= 10)
    g.stop()
    assert len(calls) == 1
    assert g.audio_sink is None
    assert g.error is None


def test_wait_only_press_steps_empty_frames_and_is_logged():
    g = GameLoop(FakeEmu(), realtime=False)
    g.submit([Press(frozenset(), 0, 3), Press(frozenset({"A"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.latest().frame_no >= 10)
    g.stop()
    assert g.emu.steps[:4] == [frozenset()] * 3 + [frozenset({"A"})]
    assert [(f, s, p.buttons, p.wait) for f, s, p in g.pressed_log()] == [
        (0, "slow", frozenset(), 3),
        (3, "slow", frozenset({"A"}), 0),
    ]


def test_pending_counts_wait_only_frames():
    g = GameLoop(FakeEmu(), realtime=False)
    g.submit([Press(frozenset(), 0, 7)], "slow")
    assert g.pending() == 7


class ScreenEmu(FakeEmu):
    """The screen changes on every step until `change_until` steps, then stays put."""

    def __init__(self, change_until: int = 200):
        super().__init__()
        self.change_until = change_until

    def frame(self):
        self._touch()
        f = np.zeros((2, 2, 3), dtype=np.uint8)
        f[0, 0, 0] = min(len(self.steps), self.change_until) % 256
        return f


class PlatformEmu(FakeEmu):
    """A different console: 50 fps, memory at 0x7E0000."""
    platform = Platform(("A", "B", "UP"), 50.0, 2, 2, ((0x7E0000, 4),))

    def read_memory(self, address, length):
        self._touch()
        return bytes(range(length))


class PlatformScreenEmu(ScreenEmu):
    platform = PlatformEmu.platform


LEFT = frozenset({"UP"})  # any valid button; the fake emu accepts all of them
EMPTY = frozenset()


def test_repeat_runs_all_when_screen_keeps_changing():
    g = GameLoop(ScreenEmu(change_until=10**6), realtime=False)
    g.submit([Press(LEFT, 2, 0, 3)], "slow")
    g.start()
    wait_until(lambda: g.repeat_log())
    g.stop()
    per_rep = [LEFT] * 2 + [EMPTY] * FakeEmu.platform.repeat_settle
    assert g.emu.steps[:3 * len(per_rep)] == per_rep * 3
    assert [(start, p.repeat, ran, stopped) for start, p, ran, stopped in g.repeat_log()] == [
        (0, 3, 3, "limit")]


def test_repeat_stops_at_first_unchanged_repetition():
    g = GameLoop(ScreenEmu(change_until=36), realtime=False)  # screen settles after 2 repeats of 18
    g.submit([Press(LEFT, 2, 0, 8)], "slow")
    g.start()
    wait_until(lambda: g.repeat_log())
    assert g.pending() == 0  # the rest of the press is dropped the moment it stops
    g.stop()
    (_, press, ran, stopped), = g.repeat_log()
    assert (press.repeat, ran, stopped) == (8, 3, "unchanged")
    assert sum(s == LEFT for s in g.emu.steps) == 3 * 2  # three repetitions held, then nothing


def test_repeat_logs_one_press_and_start_matches_repeat_log():
    g = GameLoop(ScreenEmu(change_until=36), realtime=False)
    g.submit([Press(LEFT, 2, 0, 8)], "slow")
    g.start()
    wait_until(lambda: g.repeat_log())
    g.stop()
    (start, press, _, _), = g.repeat_log()
    assert [(f, s, p.repeat) for f, s, p in g.pressed_log()] == [(start, "slow", 8)]


def test_normal_press_unaffected_and_not_in_repeat_log():
    g = GameLoop(ScreenEmu(), realtime=False)
    g.submit([Press(LEFT, 2, 1)], "slow")
    g.start()
    wait_until(lambda: g.latest().frame_no >= 6)
    g.stop()
    assert g.emu.steps[:3] == [LEFT, LEFT, EMPTY]
    assert g.repeat_log() == []


def test_repeat_pads_short_wait_to_settle_but_normal_press_does_not():
    g = GameLoop(ScreenEmu(change_until=10**6), realtime=False)
    g.submit([Press(LEFT, 2, 3, 2)], "slow")
    g.start()
    wait_until(lambda: g.repeat_log())
    g.stop()
    per_rep = [LEFT] * 2 + [EMPTY] * FakeEmu.platform.repeat_settle
    assert g.emu.steps[:2 * len(per_rep)] == per_rep * 2

    n = GameLoop(ScreenEmu(), realtime=False)
    n.submit([Press(LEFT, 2, 3)], "slow")
    n.start()
    wait_until(lambda: n.latest().frame_no >= 6)
    n.stop()
    assert n.emu.steps[:5] == [LEFT, LEFT, EMPTY, EMPTY, EMPTY]


def test_platform_limits_validate_presses():
    g = GameLoop(PlatformEmu(), realtime=False)
    g.submit([Press(frozenset({"A"}), 50, 100)], "slow")  # the platform's own limits: 50 frames, 100 wait
    with pytest.raises(ValueError):
        g.submit([Press(frozenset({"A"}), 51, 0)], "slow")
    with pytest.raises(ValueError):
        g.submit([Press(frozenset({"A"}), 8, 101)], "slow")


def test_platform_repeat_settle():
    per_rep = [LEFT] * 2 + [EMPTY] * 13
    assert PlatformEmu.platform.repeat_settle == 13
    g = GameLoop(PlatformScreenEmu(change_until=10**6), realtime=False)
    g.submit([Press(LEFT, 2, 0, 3)], "slow")
    g.start()
    wait_until(lambda: g.repeat_log())
    g.stop()
    assert g.emu.steps[:3 * len(per_rep)] == per_rep * 3


def test_platform_memory_and_fps():
    g = GameLoop(PlatformEmu(), realtime=False)
    g.start()
    wait_until(lambda: g.latest().frame_no >= 2)
    g.stop()
    assert dict(g.latest().memory) == {0x7E0000: 0, 0x7E0001: 1, 0x7E0002: 2, 0x7E0003: 3}
    assert g.platform.fps == 50.0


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
        self._touch()
        f = np.zeros((2, 2, 3), dtype=np.uint8)
        f[0, 0, 0] = self.count % 256
        return f


def test_each_press_records_whether_the_screen_changed():
    g = GameLoop(ButtonEmu(), realtime=False)
    batch = g.submit([Press(frozenset({"A"}), 2, 0), Press(frozenset({"B"}), 2, 0), Press(frozenset({"A"}), 1, 3)], "slow")
    assert batch == 1
    g.start()
    wait_until(lambda: len(g.outcome_log()) >= 3)
    g.stop()
    assert [(o.batch, o.changed) for o in g.outcome_log()] == [(1, True), (1, False), (1, True)]


def test_outcome_carries_its_press_frame_and_press():
    g = GameLoop(ButtonEmu(), realtime=False)
    presses = [Press(frozenset({"A"}), 1, 0), Press(frozenset({"B"}), 1, 0, repeat=3), Press(frozenset({"A"}), 2, 0)]
    g.submit(presses, "slow")
    g.start()
    wait_until(lambda: len(g.outcome_log()) >= 3)
    g.stop()
    outcomes = g.outcome_log()
    assert [o.frame for o in outcomes] == [frame for frame, _, _ in g.pressed_log()]
    assert [o.press for o in outcomes] == presses
    assert len(g.pressed_log()) == 3  # the repeat press is logged once


def test_submit_returns_increasing_batch_ids():
    g = GameLoop(ButtonEmu(), realtime=False)
    assert g.submit([Press(frozenset({"A"}), 1, 0)], "slow") == 1
    assert g.submit([Press(frozenset({"B"}), 1, 0)], "slow") == 2
    g.start()
    wait_until(lambda: len(g.outcome_log()) >= 2)
    g.stop()
    assert [(o.batch, o.changed) for o in g.outcome_log()] == [(1, True), (2, False)]


def test_repeated_press_counts_as_one_outcome():
    g = GameLoop(ButtonEmu(), realtime=False)
    g.submit([Press(frozenset({"A"}), 1, 0, repeat=3), Press(frozenset({"B"}), 1, 0, repeat=3)], "slow")
    g.start()
    wait_until(lambda: g.latest().frame_no >= 200)
    g.stop()
    assert [(o.batch, o.changed) for o in g.outcome_log()] == [(1, True), (1, False)]


def test_last_press_outcome_waits_for_idle_frames():
    g = GameLoop(ButtonEmu(), realtime=False)
    g.submit([Press(frozenset({"B"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.outcome_log())
    wait_until(lambda: g.latest().frame_no >= 1 + g.platform.repeat_settle)  # the log is written before the frame is published
    g.stop()
    assert [(o.batch, o.changed) for o in g.outcome_log()] == [(1, False)]


def test_empty_submit_still_counts_a_batch():
    g = GameLoop(ButtonEmu(), realtime=False)
    assert g.submit([], "slow") == 1
    assert g.submit([Press(frozenset({"A"}), 1, 0)], "slow") == 2


class PatchEmu(FakeEmu):
    """A full-size screen; a press of A changes one 16x16 patch at grid cell (col 2, row 1)."""

    platform = Platform(("A", "B", "UP"), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

    def __init__(self):
        super().__init__()
        self.count = 0

    def step(self, pressed=frozenset()):
        super().step(pressed)
        if "A" in pressed:
            self.count += 1

    def frame(self):
        self._touch()
        f = np.zeros((144, 160, 3), dtype=np.uint8)
        f[16:32, 32:48, 0] = self.count % 256
        return f


def test_changed_press_records_its_region_grid_cells():
    g = GameLoop(PatchEmu(), realtime=False)
    g.measure_regions = True
    g.submit([Press(frozenset({"A"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.outcome_log())
    g.stop()
    (o,) = g.outcome_log()
    assert o.changed is True
    assert o.regions == ((2, 1, 2, 1),)
    assert o.most is False


def test_unchanged_press_has_default_region_fields():
    g = GameLoop(PatchEmu(), realtime=False)
    g.submit([Press(frozenset({"B"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.outcome_log())
    g.stop()
    (o,) = g.outcome_log()
    assert (o.changed, o.regions, o.most) == (False, (), False)


def test_regions_stay_empty_while_measure_regions_is_off():
    g = GameLoop(PatchEmu(), realtime=False)
    g.submit([Press(frozenset({"A"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: g.outcome_log())
    g.stop()
    (o,) = g.outcome_log()
    assert (o.changed, o.regions, o.most) == (True, (), False)


def test_press_outcome_defaults_keep_four_argument_construction():
    o = PressOutcome(1, True, 0, Press(frozenset({"A"}), 1, 0))
    assert (o.regions, o.most, o.measured) == ((), False, False)


def test_measured_is_true_for_changed_and_unchanged_presses_while_measure_regions_is_on():
    g = GameLoop(PatchEmu(), realtime=False)
    g.measure_regions = True
    g.submit([Press(frozenset({"A"}), 1, 0), Press(frozenset({"B"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: len(g.outcome_log()) >= 2)
    g.stop()
    assert [(o.changed, o.measured) for o in g.outcome_log()] == [(True, True), (False, True)]


def test_measured_is_false_while_measure_regions_is_off():
    g = GameLoop(PatchEmu(), realtime=False)
    g.submit([Press(frozenset({"A"}), 1, 0), Press(frozenset({"B"}), 1, 0)], "slow")
    g.start()
    wait_until(lambda: len(g.outcome_log()) >= 2)
    g.stop()
    assert [(o.changed, o.measured) for o in g.outcome_log()] == [(True, False), (False, False)]

