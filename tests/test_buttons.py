import pytest

from pimlo.buttons import Press, apply_press, describe, label
from pimlo.platform import Platform

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 60.0, 160, 144)


class FakeEmu:
    platform = GB

    def __init__(self):
        self.steps = []

    def step(self, pressed):
        self.steps.append(pressed)


def test_press_validation():
    for bad in [Press(frozenset({"TURBO"}), 4, 0), Press(frozenset({"A"}), 0, 0),
                Press(frozenset({"A"}), 61, 0), Press(frozenset({"A"}), 4, 121)]:
        with pytest.raises(ValueError):
            bad.validate(GB)
    Press(frozenset({"A", "B"}), 60, 120).validate(GB)


def test_limits_follow_platform():
    fast = Platform(("A",), 50.0, 256, 224)
    Press(frozenset({"A"}), 50, 100).validate(fast)
    with pytest.raises(ValueError):
        Press(frozenset({"A"}), 51, 0).validate(fast)
    with pytest.raises(ValueError):
        Press(frozenset({"A"}), 8, 101).validate(fast)


def test_apply_press_steps_hold_then_wait():
    emu = FakeEmu()
    apply_press(emu, Press(frozenset({"A"}), 2, 3))
    assert emu.steps == [frozenset({"A"})] * 2 + [frozenset()] * 3


def test_apply_press_invalid_steps_nothing():
    emu = FakeEmu()
    with pytest.raises(ValueError):
        apply_press(emu, Press(frozenset({"A"}), 99, 0))
    assert emu.steps == []


def test_wait_only_press_validates():
    Press(frozenset(), 0, 30).validate(GB)
    Press(frozenset(), 0, 120).validate(GB)
    for bad in [Press(frozenset(), 0, 121), Press(frozenset(), 61, 0)]:
        with pytest.raises(ValueError):
            bad.validate(GB)
    with pytest.raises(ValueError):
        Press(frozenset({"A"}), 0, 0).validate(GB)


def test_apply_wait_only_press_steps_only_empty_frames():
    emu = FakeEmu()
    apply_press(emu, Press(frozenset(), 0, 5))
    assert emu.steps == [frozenset()] * 5


def test_label():
    assert label(Press(frozenset({"B", "A"}), 8, 0)) == "A+B"
    assert label(Press(frozenset(), 0, 30)) == "wait 30"
    assert label(Press(frozenset(), 8, 30)) == "wait 38"


def test_describe_full_press_or_wait():
    assert describe(Press(frozenset({"A"}), 8, 4)) == "A hold 8 wait 4"
    assert describe(Press(frozenset(), 0, 30)) == "wait 30"


def test_repeat_validation_range():
    from pimlo.buttons import REPEAT_MAX
    for bad in [0, REPEAT_MAX + 1]:
        with pytest.raises(ValueError, match="repeat must be 1-16"):
            Press(frozenset({"A"}), 8, 0, bad).validate(GB)
    Press(frozenset({"A"}), 8, 0, 1).validate(GB)
    Press(frozenset({"A"}), 8, 0, REPEAT_MAX).validate(GB)


def test_wait_only_repeat_rejected():
    with pytest.raises(ValueError, match="repeat needs buttons"):
        Press(frozenset(), 0, 30, 2).validate(GB)


def test_shown_and_describe_include_repeat():
    from pimlo.buttons import shown
    p = Press(frozenset({"LEFT"}), 8, 0, 8)
    assert shown(p) == "LEFT x8"
    assert describe(p) == "LEFT hold 8 wait 0 x8"
    assert shown(Press(frozenset({"LEFT"}), 8, 0)) == "LEFT"
    assert describe(Press(frozenset({"LEFT"}), 8, 0)) == "LEFT hold 8 wait 0"


def test_label_ignores_repeat():
    assert label(Press(frozenset({"LEFT"}), 8, 0, 8)) == "LEFT"


def test_repeat_note_wording():
    from pimlo.buttons import repeat_note
    p = Press(frozenset({"LEFT"}), 8, 0, 8)
    assert repeat_note(p, 3, "unchanged") == (
        "LEFT x8 ran 3 of 8: the screen did not change after repeat 3, so it stopped")
    assert repeat_note(p, 8, "limit") == "LEFT x8 ran all 8: the screen changed after each one"
