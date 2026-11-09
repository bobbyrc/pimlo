"""Guess -> test -> check: run one predicted experiment on the console and score the prediction."""

from dataclasses import dataclass

import numpy as np

from pimlo.buttons import Press, apply_press


@dataclass(frozen=True)
class Test:
    __test__ = False  # not a pytest class
    address: int
    press: Press
    predicted_delta: int


@dataclass(frozen=True)
class TestResult:
    __test__ = False
    test: Test
    actual_delta: int
    held: bool
    screen_changed: bool


def wrap_delta(old: int, new: int) -> int:
    return (new - old + 128) % 256 - 128


def run_test(emu, test: Test) -> TestResult:
    before = emu.read_memory(test.address, 1)[0]
    frame = emu.frame()
    apply_press(emu, test.press)
    delta = wrap_delta(before, emu.read_memory(test.address, 1)[0])
    return TestResult(test, delta, delta == test.predicted_delta, not np.array_equal(frame, emu.frame()))


def confirmed(results: list[TestResult]) -> set[int]:
    """Addresses with >= 2 held non-zero predictions using >= 2 different buttons."""
    held: dict[int, list[frozenset[str]]] = {}
    for r in results:
        if r.held and r.test.predicted_delta:
            held.setdefault(r.test.address, []).append(r.test.press.buttons)
    return {a for a, bs in held.items() if len(bs) >= 2 and len(set(bs)) >= 2}


def format_history(results: list[TestResult], labels: dict[int, str] | None) -> str:
    labels = labels or {}
    return "\n".join(
        f"#{i}: pressed {'+'.join(sorted(r.test.press.buttons))}, predicted "
        f"{labels.get(r.test.address, f'0x{r.test.address:04X}')} {r.test.predicted_delta:+d}, "
        f"actual {r.actual_delta:+d} ({'held' if r.held else 'missed'}); "
        f"screen changed: {'yes' if r.screen_changed else 'no'}"
        for i, r in enumerate(results, 1)
    )
