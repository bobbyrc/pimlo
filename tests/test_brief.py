import re
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo import slow_brain
from pimlo.brief import fast_brief, fast_user, player_brief
from pimlo.buttons import Press
from pimlo.config import Settings
from pimlo.notebook import BUTTONS, MAX_PRESSES, Notebook
from pimlo.planner_client import PlanResult
from pimlo.runtime import FPS
from pimlo.slow_brain import MAX_READ_BYTES, SlowBrain, LookInput

GAME_WORDS = ["pokemon", "pokémon", "pallet", "oak", "trainer", "battle", "level"]


def test_player_brief_contents():
    text = player_brief(BUTTONS, 59.7275)
    for s in ("60 frames per second", "A, B, SELECT, START, UP, DOWN, LEFT, RIGHT",
              '{"op": "fast"', "use pimlo", "up to 12 presses"):
        assert s in text
    assert "Game Boy" not in text and "{console}" not in text and "{buttons}" not in text and "{fps}" not in text
    assert "on an emulator" in text
    assert "Both are optional: hold defaults to 8 and wait to 0." in text


def test_limits_match_code():
    assert MAX_PRESSES == 12
    assert MAX_READ_BYTES == 2048
    assert "1-60" in player_brief(BUTTONS, FPS) and "0-120" in player_brief(BUTTONS, FPS)
    ok = Press(frozenset({"A"}), hold=1, wait=0)
    ok.validate(BUTTONS)
    Press(frozenset({"A"}), hold=60, wait=120).validate(BUTTONS)
    for hold, wait in [(0, 0), (61, 0), (1, -1), (1, 121)]:
        with pytest.raises(ValueError):
            Press(frozenset({"A"}), hold=hold, wait=wait).validate(BUTTONS)


def test_fast_brief_contents():
    text = fast_brief(BUTTONS)
    assert "NONE" in text
    assert "A, B, SELECT, START, UP, DOWN, LEFT, RIGHT" in text
    assert "Game Boy" not in text and "{console}" not in text and "{buttons}" not in text
    assert "on an emulator" in text


def test_fast_user_history():
    assert fast_user([]) == "No buttons pressed yet. Which button now?"
    history = [("A", None), ("B", True), ("UP", False), ("DOWN", True), ("LEFT", None),
               ("RIGHT", False), ("START", True)]
    assert fast_user(history) == (
        "Recent buttons, oldest first: UP (screen changed: no); "
        "DOWN (screen changed: yes); LEFT (screen changed: unknown); RIGHT (screen changed: no); "
        "START (screen changed: yes). Which button now?")
    assert "A (screen" not in fast_user(history)


def test_briefs_are_game_agnostic():
    texts = [player_brief(BUTTONS, FPS), fast_brief(BUTTONS)]
    for text in texts:
        low = text.lower()
        for word in GAME_WORDS:
            assert word not in low, word
        assert not re.search(r"\bhp\b", text, re.I)


class Recorder:
    model = "?"

    def __init__(self):
        self.systems = []

    def complete_json(self, system, user, img, schema, reasoning="on"):
        self.systems.append(system)
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, None, None)


def _look_input():
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={})
    return LookInput(obs=obs, previous_memory=None, recent_memory=[], notebook=Notebook(), actions=[],
                     screen_changed=True, stuck=False, read_results="", feedback=[])


def test_slow_brain_system_prompt():
    assert SlowBrain(Recorder(), Settings()).system == slow_brain.SYSTEM
    assert slow_brain.SYSTEM == player_brief(BUTTONS, FPS)
    rec = Recorder()
    SlowBrain(rec, Settings(), system="X").look(_look_input(), False)
    assert rec.systems == ["X"]


def test_notebook_brief_states_the_bounds():
    text = player_brief(BUTTONS, FPS)
    assert "You can keep up to 8 routines; saving a 9th replaces the oldest." in text
    assert "You can name up to 24 bytes; naming a 25th replaces the oldest." in text


FAST_EXAMPLE = ('Example (made up): you find that pressing RIGHT makes the byte at C0F3 go up and LEFT makes it go down, '
                'so you name it with {"op": "name", "name": "x", "address": "C0F3"}. Then {"op": "fast", "question": '
                '"Which button moves x toward 40?", "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, '
                'which is above 40"}} lets the helper steer x to 40 for you. Each option says what the game state looks '
                'like when that button is the right one.')


def test_notebook_brief_has_worked_fast_example():
    assert FAST_EXAMPLE in player_brief(BUTTONS, FPS).split("\n")
    assert "Which button moves x toward 40?" in FAST_EXAMPLE
