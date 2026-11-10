"""Every console number the model sees (frames, limits, hex width, grid) follows the running Platform."""

from types import SimpleNamespace

import numpy as np

from pimlo.affordances import ActionStats
from pimlo.config import Settings
from pimlo.notebook import Notebook
from pimlo.planner_client import PlanResult
from pimlo.platform import Platform
from pimlo.slow_brain import SlowBrain, TurnInput, parse, serve_reads

GEN = Platform(("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z"), 50.0, 320, 224,
               ((0xFF0000, 0x10000),))
NO_MEMORY = Platform(("A", "B"), 60.0, 160, 144)


class Recorder:
    model = "?"

    def __init__(self):
        self.calls = []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.calls.append((system, user, schema))
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def _turn(platform=GEN, **kw) -> TurnInput:
    obs = SimpleNamespace(frame=np.zeros((224, 320, 3), np.uint8), memory={0xFF0000: 1, 0xFF0001: 5})
    d = dict(platform=platform, obs=obs, previous_memory={0xFF0000: 0, 0xFF0001: 5}, recent_memory=[],
             notebook=Notebook(platform=platform), actions=[], screen_changed=True, stuck=False,
             read_results=serve_reads({0xFF0010: 7}, [(0xFF0010, 1)], 6), feedback=[],
             affordances=[ActionStats("UP", {"new": 0, "other": 0, "changed": 0, "nothing": 4}, 3)])
    d.update(kw)
    return TurnInput(**d)


def test_prompt_and_schema_follow_the_platform(tmp_path):
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(_turn(), False)
    system, user, schema = rec.calls[0]
    for s in ("Buttons: B, A, MODE, START, UP, DOWN, LEFT, RIGHT, C, Y, X, Z.", "50 frames per second",
              "(1-50; about 7 is a tap", "(0-100)", "hold defaults to 7", '{"wait": 25}', "at least 13 frames",
              "as 6 hex digits", '"XXXXXX"', "FF0000-FFFFFF", "every 32 pixels"):
        assert s in system, s
    for s in ("1-60", "0-120", "16 frames", "4 hex digits", '"XXXX"', "every 16 pixels", "60 frames"):
        assert s not in system, s
    assert "every 32 pixels" in user and "0xFF0000: 0 → 1" in user and "FF0010: 07" in user
    assert "every 16 pixels" not in user
    assert schema["properties"]["presses"]["items"]["anyOf"][0]["properties"]["buttons"]["items"]["enum"] == list(GEN.buttons)


def test_parse_limits_follow_the_platform():
    nb = Notebook(platform=GEN)
    d = parse({"thought": "t", "presses": [{"buttons": ["C"], "hold": 50}]}, nb, GEN)
    assert len(d.presses) == 1
    d = parse({"thought": "t", "presses": [{"buttons": ["C"], "hold": 51}]}, nb, GEN)
    assert d.presses == [] and any("1-50" in p for p in d.problems)
    d = parse({"thought": "t", "presses": [{"buttons": ["SELECT"]}]}, nb, GEN)
    assert d.presses == [] and d.problems


def test_routine_saved_under_other_limits_is_dropped():
    nb = Notebook(platform=GEN)
    nb.apply([{"op": "routine", "name": "go", "presses": [{"buttons": ["C"], "hold": 50}]}], 1.0)
    slower = Platform(GEN.buttons, 40.0, 320, 224, GEN.regions)  # max_hold 40
    d = parse({"thought": "t", "presses": [{"routine": "go"}]}, nb, slower)
    assert d.presses == [] and any(p for p in d.problems)


def test_reads_follow_the_memory_map():
    d = parse({"thought": "t", "presses": [], "read": [{"start": "FF0010", "length": 2}]}, Notebook(platform=GEN), GEN)
    assert d.reads == [(0xFF0010, 2)]
    d = parse({"thought": "t", "presses": [], "read": [{"start": "C000", "length": 2}]}, Notebook(platform=GEN), GEN)
    assert d.reads == [] and any("FF0000-FFFFFF" in p for p in d.problems)


def test_no_memory_map_says_so(tmp_path):
    rec = Recorder()
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={})
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(
        _turn(NO_MEMORY, obs=obs, previous_memory=None, read_results="", affordances=None), False)
    assert "none, because this game's emulator does not say which memory is readable" in rec.calls[0][0]
    d = parse({"thought": "t", "presses": [], "read": [{"start": "0000", "length": 2}]}, Notebook(platform=NO_MEMORY), NO_MEMORY)
    assert d.reads == [] and any("not available" in p for p in d.problems)
