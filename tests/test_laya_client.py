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
