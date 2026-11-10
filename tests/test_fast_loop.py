from pimlo.buttons import Press
from pimlo.fast_brain import FastQuestion
from pimlo.fast_loop import FastLoop
from pimlo.laya_client import LayaBudgetError
from pimlo.notebook import Notebook
from pimlo.platform import Platform

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))


class FakeDecider:
    def __init__(self, probs):
        self.probs = probs  # P(yes) per state, in options order
        self.calls = []

    def yes_no_batch(self, states, question):
        self.calls.append((states, question))
        return list(self.probs)


class BudgetDecider:
    def yes_no_batch(self, states, question):
        raise LayaBudgetError("state cut by 3 of 9 tokens")


def notebook(question="Is {hp} low?", options=None, named=None):
    n = Notebook(platform=GB)
    n.named = dict(named if named is not None else {"hp": 0xC000})
    n.fast = FastQuestion(question, options or {"UP": "hp {hp}", "DOWN": "hp {hp+1}"})
    return n


def test_fast_press_follows_platform():
    assert FastLoop(FakeDecider([0.9, 0.1]), GB).hold == 16 and FastLoop(FakeDecider([0.9, 0.1]), GB).wait == 4
    slow = Platform(("A",), 50.0, 256, 224)
    loop = FastLoop(FakeDecider([0.9, 0.1]), slow)
    assert loop.hold == 13 and loop.wait == 3


def test_press_is_highest_yes_probability():
    out = FastLoop(FakeDecider([0.2, 0.9]), GB).step(notebook(), {0xC000: 5})
    assert out.handback is None
    assert out.press == Press(frozenset({"DOWN"}), 16, 4)
    assert out.probs == {"UP": 0.2, "DOWN": 0.9}
    assert out.latency_ms >= 0


def test_low_confidence_hands_back_without_press():
    out = FastLoop(FakeDecider([0.3, 0.59]), GB, min_p=0.6).step(notebook(), {0xC000: 5})
    assert out.press is None and out.handback == "low confidence"


def test_no_fast_question_hands_back():
    n = notebook()
    n.fast = None
    out = FastLoop(FakeDecider([0.9, 0.1]), GB).step(n, {0xC000: 5})
    assert out.press is None and out.handback == "no fast question"


def test_no_change_hands_back_after_eight_presses():
    loop = FastLoop(FakeDecider([0.9, 0.1]), GB, no_change_limit=8)
    n = notebook()
    outs = [loop.step(n, {0xC000: 5}) for _ in range(9)]
    assert all(o.press is not None for o in outs[:8])
    assert outs[8].press is None and outs[8].handback == "no change"


def test_change_resets_no_change_streak():
    loop = FastLoop(FakeDecider([0.9, 0.1]), GB, no_change_limit=3)
    n = notebook()
    for v in (5, 5, 5, 6, 6, 6, 7):  # streak 2, reset by change, then 2 more: never reaches 3
        out = loop.step(n, {0xC000: v})
        assert out.handback is None


def test_no_change_resets_so_same_question_gets_fresh_eight_presses():
    loop = FastLoop(FakeDecider([0.9, 0.1]), GB, no_change_limit=8)
    n = notebook()
    outs = [loop.step(n, {0xC000: 5}) for _ in range(18)]
    assert outs[8].handback == "no change"  # 8 presses, then hand back
    assert all(o.press is not None for o in outs[9:17])  # next 8 presses, not handed back at once
    assert outs[17].handback == "no change"


class SeqDecider:
    def __init__(self, seq):
        self.seq = list(seq)

    def yes_no_batch(self, states, question):
        return self.seq.pop(0)


def test_low_confidence_step_is_not_counted_and_breaks_the_run():
    # limit 3, constant values: press, low-confidence, then presses; the low step does not count
    seq = [[0.9, 0.1], [0.3, 0.2]] + [[0.9, 0.1]] * 4
    loop = FastLoop(SeqDecider(seq), GB, no_change_limit=3)
    n = notebook()
    outs = [loop.step(n, {0xC000: 5}) for _ in range(6)]
    assert outs[1].handback == "low confidence"
    assert [o.press is not None for o in outs] == [True, False, True, True, True, False]
    assert outs[5].handback == "no change"


def test_bad_question_cleared_and_handed_back():
    n = notebook(question="Is {hp} low?", options={"UP": "hp {hp}", "DOWN": "hp {hp+1}"})
    n.named = {}  # {hp} now references a removed name
    out = FastLoop(FakeDecider([0.9, 0.1]), GB).step(n, {})
    assert out.press is None and out.handback.startswith("bad question: ")
    assert n.fast is None and n.entries == {}  # no notebook lesson for a bad question


def test_missing_memory_value_is_bad_question():
    n = notebook()
    out = FastLoop(FakeDecider([0.9, 0.1]), GB).step(n, {})  # hp address not in memory
    assert out.press is None and out.handback.startswith("bad question: ")
    assert n.fast is None


class RaisingDecider:
    def yes_no_batch(self, states, question):
        raise RuntimeError("boom")


def test_decider_crash_hands_back_without_touching_question_or_lessons():
    n = notebook()
    out = FastLoop(RaisingDecider(), GB).step(n, {0xC000: 5})
    assert out.press is None and out.handback == "fast layer error: boom"
    assert n.fast is not None and n.fast.question == "Is {hp} low?"
    assert not [e for e in n.entries.values() if e.kind == "lesson"]


def test_budget_error_is_bad_question():
    n = notebook()
    out = FastLoop(BudgetDecider(), GB).step(n, {0xC000: 5})
    assert out.press is None and out.handback.startswith("bad question: ")
    assert n.fast is None


def test_bad_question_clears_the_question_and_adds_no_lesson():
    n = notebook()
    before = dict(n.entries)
    out = FastLoop(FakeDecider([0.9, 0.1]), GB).step(n, {})  # hp address not in memory
    assert n.fast is None and n.entries == before
    assert out.press is None and out.handback.startswith("bad question: ")
