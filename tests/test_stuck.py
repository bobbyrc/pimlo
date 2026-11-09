import numpy as np

from pimlo.buttons import Press
from pimlo.stuck import StuckFlag

A = Press(frozenset({"A"}), 4, 0)
B = Press(frozenset({"B"}), 4, 0)


def test_repeat_trip():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    assert not flag.tripped()
    flag.on_press(A, True, True)
    assert flag.tripped()


def test_different_press_breaks_repeat_run():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    flag.on_press(B, True, True)
    flag.on_press(A, True, True)
    assert not flag.tripped()


def test_unchanged_trip():
    flag = StuckFlag(repeat_limit=100, unchanged_limit=3)
    flag.on_press(A, False, False)
    flag.on_press(B, False, False)
    assert not flag.tripped()
    flag.on_press(A, False, False)
    assert flag.tripped()


def test_change_resets_unchanged_run():
    flag = StuckFlag(repeat_limit=100, unchanged_limit=3)
    flag.on_press(A, False, False)
    flag.on_press(B, False, False)
    flag.on_press(A, False, True)  # a named value changed
    flag.on_press(B, False, False)
    flag.on_press(A, False, False)
    assert not flag.tripped()


def test_on_progress_resets_counters():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    flag.on_progress()
    flag.on_press(A, True, True)
    assert not flag.tripped()
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    assert flag.tripped()


def test_on_progress_clears_trip_count():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)  # trip 1
    flag.on_progress()
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)  # trip 2, but progress happened in between
    assert not flag.escalate()


def test_escalate_only_after_two_trips_without_progress():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    flag.tripped()  # the bot consumed trip 1
    assert not flag.escalate()
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)  # trip 2
    assert flag.escalate()


def test_escalate_resets_after_returning_true():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    for _ in range(2):
        flag.on_press(A, True, True)
        flag.on_press(A, True, True)
    assert flag.escalate()
    assert not flag.escalate()
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)  # one trip only
    assert not flag.escalate()


def test_tripped_is_one_shot():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press(A, True, True)
    flag.on_press(A, True, True)
    assert flag.tripped()
    assert not flag.tripped()


def test_signature_same_frame_same_string_different_frame_differs():
    flag = StuckFlag()
    frame = np.zeros((144, 160, 3), dtype=np.uint8)
    same = frame.copy()
    other = frame.copy()
    other[10, 10, 0] = 1
    assert flag.signature(frame) == flag.signature(same)
    assert flag.signature(frame) != flag.signature(other)
