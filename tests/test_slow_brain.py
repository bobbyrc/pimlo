import re
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo.config import Settings
from pimlo.notebook import BUTTONS, MAX_PRESSES, Notebook
from pimlo.planner_client import PlannerError, PlanResult
from pimlo.slow_brain import SYSTEM, LookInput, SlowBrain, build_prompt, parse, serve_reads

GAME_WORDS = re.compile(r"\b(pok[eé]mon|gym|trainer|route|badge|oak|pallet|red|blue|town|battle)\b", re.I)


def inp(**kw):
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1})
    d = dict(obs=obs, previous_memory={0xC000: 0}, recent_memory=[], notebook=Notebook(),
             actions=[f"act{i}" for i in range(12)], screen_changed=True, stuck=True,
             read_results="C000: 01", feedback=["bad"])
    d.update(kw)
    return LookInput(**d)


def test_prompt_sections_and_no_game_words():
    text, png = build_prompt(inp())
    assert png[:4] == b"\x89PNG"
    for h in ("Your notebook:", "Your last actions:", "Screen changed since your last look: yes",
              "You seem stuck: try something different.", "Memory bytes that changed",
              "Bytes you asked to read:\nC000: 01", "Problems with your last answer:\nbad",
              "Choose up to 12 button presses"):
        assert h in text
    assert "act1\n" not in text and "act2\n" in text and text.index("act2") < text.index("act11")  # max 10, newest last
    assert not GAME_WORDS.search(SYSTEM + text)
    text2, _ = build_prompt(inp(stuck=False, actions=[], read_results="", feedback=[], previous_memory=None))
    assert "stuck" not in text2 and "last actions" not in text2 and "Problems" not in text2
    assert "Screen changed since your last look: yes" in text2


def test_parse_drops_invalid_items_and_reports_them():
    data = {"thought": "t", "presses": [
        {"buttons": ["A"], "hold": 4, "wait": 4},
        {"buttons": ["JUMP"], "hold": 4, "wait": 4},
        {"buttons": ["A"], "hold": 0, "wait": 4},
        {"routine": "nope"}],
        "read": [{"start": "0xC000", "length": 4096}]}
    d = parse(data, Notebook(), BUTTONS)
    assert len(d.presses) == 1 and d.reads == [] and len(d.problems) == 4


@pytest.mark.parametrize("data, key", [
    ({"presses": 5}, "presses"),
    ({"read": "x"}, "read"),
    ({"notebook": {"op": "add"}}, "notebook"),
    ([1], "JSON object"),
])
def test_parse_non_list_fields_do_not_raise(data, key):
    d = parse(data, Notebook(), BUTTONS)
    assert d.presses == [] and d.reads == [] and d.ops == []
    assert any(key in p for p in d.problems)


def test_parse_caps_presses_at_max():
    press = {"buttons": ["A"], "hold": 4, "wait": 4}
    d = parse({"presses": [press] * (MAX_PRESSES + 3)}, Notebook(), BUTTONS)
    assert len(d.presses) == MAX_PRESSES
    assert any("too many presses" in p for p in d.problems)


def test_parse_accepts_press_without_wait():
    d = parse({"presses": [{"buttons": ["RIGHT"], "hold": 8}]}, Notebook(), BUTTONS)
    assert d.problems == [] and d.presses[0].wait == 0


def test_routine_expands():
    nb = Notebook()
    assert nb.apply([{"op": "routine", "name": "go", "presses": [
        {"buttons": ["UP"], "hold": 2, "wait": 1}, {"buttons": ["A"], "hold": 2, "wait": 1}]}], 0) == []
    d = parse({"thought": "", "presses": [{"routine": "go"}]}, nb, BUTTONS)
    assert len(d.presses) == 2 and d.problems == []


class Fake:
    model = "?"

    def __init__(self, exc=None):
        self.exc, self.calls = exc, []

    def complete_json(self, system, user, img, schema, reasoning="on"):
        self.calls.append((self.model, reasoning))
        if self.exc:
            raise self.exc
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def test_failed_call_returns_empty_decision():
    d = SlowBrain(Fake(PlannerError("boom")), Settings()).look(inp(), False)
    assert d.presses == [] and any("boom" in p for p in d.problems)
    assert d.completion_tokens is None


def test_completion_tokens_filled():
    d = SlowBrain(Fake(), Settings()).look(inp(), False)
    assert (d.prompt_tokens, d.completion_tokens) == (7, 9)


def test_escalate_uses_escalation_model():
    f = Fake()
    b = SlowBrain(f, Settings(slow_model="s", escalation_model="e"))
    assert b.look(inp(), True).model == "e" and b.look(inp(), False).model == "s"
    assert [c[0] for c in f.calls] == ["e", "s"]


def test_reasoning_always_off():
    f = Fake()
    SlowBrain(f, Settings()).look(inp(), True)
    assert f.calls[0][1] == "off"


def test_serve_reads_unmapped():
    assert serve_reads({0xC000: 0xAB, 0xC001: 1}, [(0xC000, 3)]) == "C000: AB 01 unmapped"
