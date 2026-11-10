import numpy as np
import pytest

from pimlo.buttons import Press
from pimlo.discovery import Test, TestResult, confirmed, format_history, run_test, wrap_delta
from pimlo.platform import Platform


def res(addr, button, pred, actual, changed=True):
    t = Test(addr, Press(frozenset({button}), 16, 16), pred)
    return TestResult(t, actual, actual == pred, changed)


def test_confirmed_two_buttons():
    assert confirmed([res(1, "RIGHT", 1, 1), res(1, "LEFT", -1, -1)]) == {1}


def test_confirmed_same_button_twice_not():
    assert confirmed([res(1, "RIGHT", 1, 1), res(1, "RIGHT", 1, 1)]) == set()


def test_confirmed_zero_predictions_dont_count():
    assert confirmed([res(1, "RIGHT", 0, 0), res(1, "LEFT", 0, 0)]) == set()
    assert confirmed([res(1, "RIGHT", 1, 1), res(1, "LEFT", 0, 0)]) == set()


def test_confirmed_missed_prediction_not_counted():
    assert confirmed([res(1, "RIGHT", 1, 1), res(1, "LEFT", 1, -1)]) == set()


@pytest.mark.parametrize("old,new,d", [(255, 0, 1), (0, 255, -1), (10, 11, 1), (0, 128, -128), (0, 127, 127)])
def test_wrap_delta(old, new, d):
    assert wrap_delta(old, new) == d


def test_format_history_raw_and_masked():
    r = [res(0xD362, "RIGHT", 1, 1), res(0xD362, "A", 2, 0, changed=False)]
    assert format_history(r, None).splitlines() == [
        "#1: pressed RIGHT, predicted 0xD362 +1, actual +1 (held); screen changed: yes",
        "#2: pressed A, predicted 0xD362 +2, actual +0 (missed); screen changed: no",
    ]
    assert "predicted m0042 +1" in format_history(r[:1], {0xD362: "m0042"})


class FakeEmu:
    buttons = ("RIGHT",)
    platform = Platform(("RIGHT",), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

    def __init__(self):
        self.mem, self.fr = 5, np.zeros((2, 2, 3), dtype=np.uint8)

    def read_memory(self, a, n):
        return bytes([self.mem])

    def frame(self):
        return self.fr.copy()

    def step(self, pressed=frozenset()):
        if pressed:
            self.mem = (self.mem + 1) % 256
            self.fr[0, 0, 0] = 9


def test_run_test_fake():
    r = run_test(FakeEmu(), Test(0xC000, Press(frozenset({"RIGHT"}), 2, 0), 2))
    assert (r.actual_delta, r.held, r.screen_changed) == (2, True, True)
