import pytest

from pimlo.buttons import Press, apply_press, describe, label

GB = ("A", "B", "UP", "DOWN", "LEFT", "RIGHT", "START", "SELECT")


class FakeEmu:
    buttons = GB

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
