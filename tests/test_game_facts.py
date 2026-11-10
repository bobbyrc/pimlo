from types import SimpleNamespace

import numpy as np

from pimlo import game_facts, prompts
from pimlo.config import Settings
from pimlo.game_facts import Dwell, DwellSummary, clean, duration, enabled, prompt_block
from pimlo.notebook import Notebook
from pimlo.planner_client import PlanResult
from pimlo.slow_brain import SlowBrain, TurnInput, build_sections

LOCATION = {"key": "location", "label": "Location", "value": "Room, x 1, y 2"}


def _inp(**kw) -> TurnInput:
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1})
    d = dict(obs=obs, previous_memory=None, recent_memory=[], notebook=Notebook(), actions=[],
             screen_changed=True, stuck=False, read_results="", feedback=[])
    d.update(kw)
    return TurnInput(**d)


class Recorder:
    model = "?"

    def __init__(self):
        self.calls = []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.calls.append((self.model, system, user))
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def test_enabled_keeps_only_true_facts_switches():
    assert enabled({"facts_location": True, "facts_money": False, "memory_diffs": True, "facts_x": 1}) == frozenset({"location"})


def test_clean_keeps_well_formed_facts_and_clips_them():
    facts = [None, 3, {"key": "k", "label": 1, "value": "v"}, {"key": 1, "label": "L", "value": "v"},
             {"key": "", "label": "L", "value": "v"}, {"key": "e", "label": "L", "value": ""},
             {"key": "dwell", "label": "L", "value": "v"}, {"key": "ok", "label": " a \n b ", "value": "x" * 200},
             {"key": "long", "label": "y" * 60, "value": "v"}]
    assert clean(facts) == [("ok", "a b", "x" * 160), ("long", "y" * 40, "v")]


def test_clean_rejects_non_list_input():
    assert clean(None) == [] and clean({"key": "k", "label": "L", "value": "v"}) == [] and clean("abc") == []


def test_dwell_counts_turns_time_and_positions_per_area():
    d = Dwell()
    assert d.summary() is None
    for t, xy in ((0, (3, 6)), (30, (3, 6)), (90, (4, 6))):
        d.add(t, "1", *xy)
    assert d.summary() == DwellSummary(90, 3, 3, 2, 3, 6, 2)
    d.add(100, "2", 3, 6)
    assert d.summary() == DwellSummary(0, 1, 1, 1, 3, 6, 1)


def test_dwell_window_is_capped_and_ties_go_to_first_seen():
    d = Dwell()
    for t in range(250):
        d.add(t, "1", 0, 0)
    assert d.summary().turns == 250 and d.summary().window == 200
    tie = Dwell()
    tie.add(0, "1", 5, 5)
    tie.add(1, "1", 6, 6)
    assert (tie.summary().x, tie.summary().y) == (5, 5)


def test_duration_wording():
    assert duration(0) == "under a minute" and duration(59) == "under a minute"
    assert duration(60) == "1 min" and duration(3599) == "59 min"
    assert duration(3600) == "1 h 00 min" and duration(7500) == "2 h 05 min"


def test_prompt_block_lists_switched_on_facts_then_dwell():
    texts = prompts.defaults()
    facts = [{"key": "location", "label": "Location", "value": "L1"},
             {"key": "party", "label": "Party", "value": "x"},
             {"key": "money", "label": "Money", "value": "5"}]
    dwell = DwellSummary(seconds=60, turns=3, window=3, positions=2, x=3, y=6, count=2)
    assert prompt_block(facts, dwell, frozenset({"location", "money", "dwell"}), texts) == (
        "Game facts (read from the game's memory):\n- Location: L1\n- Money: 5\n"
        "- Time on this map: 1 min (3 turns); in the last 3 turns you stood on 2 different map positions, "
        "most often map x 3, map y 6 (2 turns)")


def test_dwell_only_shows_without_game_facts():
    texts = prompts.defaults()
    dwell = DwellSummary(seconds=120, turns=5, window=5, positions=2, x=1, y=2, count=4)
    assert prompt_block([], dwell, frozenset({"dwell"}), texts) == (
        "Game facts (read from the game's memory):\n- Time on this map: 2 min (5 turns); in the last 5 turns "
        "you stood on 2 different map positions, most often map x 1, map y 2 (4 turns)")


def test_each_fact_switch_removes_only_its_line():
    texts = prompts.defaults()
    keys = ["location", "party", "player_marker", "money", "badges", "battle"]
    facts = [{"key": k, "label": f"L{i + 1}", "value": f"v{i + 1}"} for i, k in enumerate(keys)]
    dwell = DwellSummary(seconds=60, turns=3, window=3, positions=2, x=3, y=6, count=2)
    all_keys = frozenset({"location", "party", "player_marker", "money", "badges", "battle", "dwell"})
    full = prompt_block(facts, dwell, all_keys, texts).split("\n")
    for key in sorted(all_keys):
        text = prompt_block(facts, dwell, all_keys - {key}, texts)
        lines = text.split("\n")
        if key == "dwell":
            assert not any(line.startswith("- Time on this map:") for line in lines)
            assert sum(line.startswith("- Time on this map:") for line in full) == 1
        else:
            label = f"- L{keys.index(key) + 1}: v{keys.index(key) + 1}"
            assert label not in lines
            assert [line for line in full if line != label] == lines


def test_prompt_block_is_none_when_nothing_to_show():
    texts = prompts.defaults()
    dwell = DwellSummary(seconds=0, turns=1, window=1, positions=1, x=0, y=0, count=1)
    assert prompt_block([LOCATION], dwell, frozenset(), texts) is None
    assert prompt_block([LOCATION], dwell, frozenset({"money"}), texts) is None
    assert prompt_block([LOCATION], None, frozenset({"dwell"}), texts) is None


def test_build_sections_shows_block_only_for_switched_on_facts_after_screen_line():
    inp = _inp(game_facts=[LOCATION])
    assert "Game facts" not in "\n\n".join(build_sections(inp))
    text = "\n\n".join(build_sections(inp, facts_on=frozenset({"location"})))
    assert "- Location: Room, x 1, y 2" in text
    assert text.index("Screen changed since your last turn") < text.index("Game facts")


def test_build_sections_ignores_malformed_facts():
    inp = _inp(game_facts=[None, 3, {"key": 1}, "x"])
    assert "Game facts" not in "\n\n".join(build_sections(inp, facts_on=frozenset({"location"})))


def test_take_turn_sends_facts_by_default_and_drops_them_when_switched_off(tmp_path):
    inp = _inp(game_facts=[LOCATION], run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "- Location:" in user and "Game facts" in system and "a few facts read from the game's memory" in system

    (tmp_path / "settings.json").write_text('{"facts_location": false, "facts_party": false, '
                                            '"facts_player_marker": false, "facts_dwell": false}')
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "Game facts" not in system and "a few facts read" not in system and "Game facts" not in user


def test_take_turn_keeps_brief_sentence_while_one_fact_is_off(tmp_path):
    (tmp_path / "settings.json").write_text('{"facts_location": false}')
    inp = _inp(game_facts=[LOCATION], run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "- Location:" not in user
    assert "Game facts" in system
