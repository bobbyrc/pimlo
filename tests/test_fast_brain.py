import pytest

from pimlo.fast_brain import FastQuestion, TemplateError, decide, fill


def test_fill_slots_and_offsets():
    assert fill("x {x}→{x+1}, target {tx}", {"x": 5, "tx": 9}) == "x 5→6, target 9"
    assert fill("{y-2}", {"y": 3}) == "1"


def test_unknown_slot_rejected():
    with pytest.raises(TemplateError, match="hp"):
        fill("{hp}", {"x": 1})


def test_unbalanced_braces_rejected():
    for bad in ["{x", "x}", "{x*2}", "{ x }"]:
        with pytest.raises(TemplateError):
            fill(bad, {"x": 1})


def test_decide_picks_highest_yes():
    class Fake:
        def yes_no_batch(self, states, q):
            return [0.1 if "LEFT" in s else 0.9 for s in states]

    fq = FastQuestion("Closer?", {"LEFT": "LEFT x {x}", "RIGHT": "RIGHT x {x}"})
    assert decide(fq, {"x": 1}, Fake())[0] == "RIGHT"


def test_decide_tie_first_option():
    class Fake:
        def yes_no_batch(self, states, q):
            return [0.5] * len(states)

    fq = FastQuestion("?", {"UP": "a", "DOWN": "b"})
    assert decide(fq, {}, Fake())[0] == "UP"
