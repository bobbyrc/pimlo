import pytest

from pimlo.buttons import Press, apply_press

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
