import json
from pathlib import Path

import pytest

from pimlo.laya_client import Decider, LayaBudgetError, parse_choice

FIX = json.loads((Path(__file__).parent / "fixtures/laya_choice_result.json").read_text())


def test_parse_choice_from_real_result():
    choice, probs, low, tokens = parse_choice(FIX, "q")
    assert set(probs) == {"Scratch", "Growl"}
    assert abs(sum(probs.values()) - 1.0) < 1e-3
    assert choice == max(probs, key=probs.get)
    assert isinstance(low, bool)
    assert tokens == 58


@pytest.mark.laya
def test_live_choice_is_fast_and_valid():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    args = ("Charmander Lv6 vs Pidgey Lv3", "Which move?", {"Scratch": "damage", "Growl": "no damage"})
    d.choose(*args)  # warm-up
    r = d.choose(*args)
    assert r.choice in {"Scratch", "Growl"} and r.latency_ms < 50


@pytest.mark.laya
def test_oversized_question_raises_budget_error():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    opts = {f"option{i}": "a long description " * 10 for i in range(8)}
    with pytest.raises(LayaBudgetError):
        d.choose("x", "Pick one", opts)


def test_bad_min_confidence_rejected_before_loading():
    with pytest.raises(ValueError):
        Decider("nonexistent/bundle", min_confidence=1.5)


@pytest.mark.laya
def test_schema_invalid_question_is_not_budget_error():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    with pytest.raises(Exception) as ei:
        d.choose("x", "Pick one", {})
    assert not isinstance(ei.value, LayaBudgetError)


class _FakeAgent:
    def __init__(self, usage):
        self._result = {**FIX, "usage": usage}

    def predict(self, state, q, min_confidence):
        return self._result


def _decider(usage):
    d = Decider.__new__(Decider)  # skip bundle loading
    d._agent, d._min_confidence = _FakeAgent(usage), 0.6
    return d


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": 96, "state_tokens": 120, "state_tokens_dropped": 40, "truncated": True, "truncated_questions": ["q"]},
        {"input_tokens": 96, "truncated": 0, "truncated_questions": ["q"]},
        {"input_tokens": 96, "truncated": 0, "options": {"q": {"total": 4, "distinct": 2, "tokens_per_option": 8}}},
    ],
)
def test_silent_truncation_raises_budget_error(usage):
    with pytest.raises(LayaBudgetError):
        _decider(usage).choose("s", "Pick", {"Scratch": "a", "Growl": "b"})


def test_untruncated_usage_passes():
    assert _decider(FIX["usage"]).choose("s", "Pick", {"Scratch": "a", "Growl": "b"}).choice in {"Scratch", "Growl"}


@pytest.mark.laya
def test_long_state_raises_budget_error():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    with pytest.raises(LayaBudgetError, match="state cut"):
        d.choose("word " * 300, "Pick one", {"A": "first", "B": "second"})


@pytest.mark.laya
def test_yes_no_batch_live():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    p = d.yes_no_batch(
        ["Considering RIGHT. RIGHT moves toward the target.", "Considering LEFT. LEFT moves away from the target."],
        "Does the move considered get closer to the target?",
    )
    assert len(p) == 2 and p[0] > p[1]


@pytest.mark.laya
def test_yes_no_batch_budget():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    with pytest.raises(LayaBudgetError):
        d.yes_no_batch(["word " * 200], "Is this fine?")
