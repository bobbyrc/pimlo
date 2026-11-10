import inspect
import json
from pathlib import Path

import pytest

import pimlo.affordances as affordances
from pimlo.affordances import (
    MARK_MIN,
    MAX_ACTIONS,
    MAX_KEY_PRESSES,
    MAX_SCREENS,
    OUTCOME_WORDS,
    OUTCOMES,
    SHOW_ACTIONS,
    ActionStats,
    _untried,
    Affordances,
    action_key,
    contradicted,
    outcome,
    pressed_buttons,
    prompt_line,
    prompt_line_untried_first,
)
from pimlo import prompts
from pimlo.screens import FUZZY_BITS


def _fp(i: int) -> int:
    """Fingerprints at least 8 bits apart from each other."""
    return i * 0x0101010101010101


def _counts(**kw: int) -> dict[str, int]:
    return {o: kw.get(o, 0) for o in OUTCOMES}


def test_action_key():
    assert action_key([]) is None
    assert action_key(["A"]) == "A"
    assert action_key(["LEFT", "A"]) == "LEFT then A"
    assert action_key(["wait 30", "A+B"]) == "wait then A+B"
    six = ["UP", "DOWN", "LEFT", "RIGHT", "A", "B"]
    assert action_key(six) == "UP then DOWN then LEFT then RIGHT then …"
    assert MAX_KEY_PRESSES == 4


def test_outcome_each_result():
    a = _fp(1)
    assert outcome(a, a, after_new=True, exact_changed=False) == "new"
    assert outcome(a, _fp(2), after_new=False, exact_changed=False) == "other"
    assert outcome(a, a, after_new=False, exact_changed=True) == "changed"
    assert outcome(a, a, after_new=False, exact_changed=False) == "nothing"


def test_outcome_new_wins_even_with_equal_fingerprints():
    a = _fp(1)
    assert outcome(a, a, after_new=True, exact_changed=True) == "new"


def test_outcome_fuzzy_boundary():
    before = 0
    at_limit = (1 << FUZZY_BITS) - 1  # exactly FUZZY_BITS bits differ
    over = (1 << (FUZZY_BITS + 1)) - 1  # FUZZY_BITS + 1 bits differ
    assert outcome(before, at_limit, after_new=False, exact_changed=False) == "nothing"
    assert outcome(before, over, after_new=False, exact_changed=False) == "other"


def test_record_counts_accumulate_per_key():
    af = Affordances()
    af.record(_fp(1), "A", "changed")
    af.record(_fp(1), "A", "changed")
    af.record(_fp(1), "A", "nothing")
    af.record(_fp(1), "B", "new")
    stats = {s.key: s for s in af.lookup(_fp(1))}
    assert stats["A"].counts == _counts(changed=2, nothing=1)
    assert stats["B"].counts == _counts(new=1)
    assert len(af) == 1


def test_lookup_finds_nearby_screen():
    af = Affordances()
    af.record(_fp(1), "A", "changed")
    near = _fp(1) ^ 0b111  # 3 bits away
    assert [s.key for s in af.lookup(near)] == ["A"]


def test_lookup_far_screen_is_empty():
    af = Affordances()
    af.record(_fp(1), "A", "changed")
    far = _fp(1) ^ 0xFF  # 8 bits away
    assert af.lookup(far) == []


def test_lookup_most_recent_first():
    af = Affordances()
    af.record(_fp(1), "old", "nothing")
    af.record(_fp(1), "new", "nothing")
    assert [s.key for s in af.lookup(_fp(1))] == ["new", "old"]


def test_record_does_not_touch_other_screens():
    af = Affordances()
    af.record(_fp(1), "A", "changed")
    af.record(_fp(2), "B", "new")
    assert [s.key for s in af.lookup(_fp(1))] == ["A"]
    assert [s.key for s in af.lookup(_fp(2))] == ["B"]
    assert len(af) == 2


def test_record_bad_result_raises():
    af = Affordances()
    with pytest.raises(ValueError):
        af.record(_fp(1), "A", "bogus")
    assert len(af) == 0


def test_lookup_returns_copies_and_keeps_turn():
    af = Affordances()
    af.record(_fp(1), "A", "changed")
    turn = af.turn
    got = af.lookup(_fp(1))
    got[0].counts["changed"] = 99
    got.clear()
    assert af.turn == turn
    assert af.lookup(_fp(1))[0].counts["changed"] == 1


def test_max_actions_keeps_most_recently_used():
    af = Affordances(max_actions=2)
    af.record(_fp(1), "X", "nothing")
    af.record(_fp(1), "Y", "nothing")
    af.record(_fp(1), "Z", "nothing")
    assert sorted(s.key for s in af.lookup(_fp(1))) == ["Y", "Z"]


def test_max_actions_rerecord_refreshes_key():
    af = Affordances(max_actions=2)
    af.record(_fp(1), "X", "nothing")
    af.record(_fp(1), "Y", "nothing")
    af.record(_fp(1), "X", "changed")  # refresh X
    af.record(_fp(1), "Z", "nothing")  # drops Y, the least recently used
    assert sorted(s.key for s in af.lookup(_fp(1))) == ["X", "Z"]


def test_max_screens_keeps_most_recent():
    af = Affordances(max_screens=2)
    af.record(_fp(1), "A", "nothing")
    af.record(_fp(2), "A", "nothing")
    af.record(_fp(3), "A", "nothing")
    assert len(af) == 2
    assert af.lookup(_fp(1)) == []
    assert len(af.lookup(_fp(2))) == 1
    assert len(af.lookup(_fp(3))) == 1


def test_save_load_round_trip(tmp_path: Path):
    path = tmp_path / "affordances.json"
    af = Affordances(path)
    af.record(_fp(1), "LEFT then A", "changed")
    af.record(_fp(1), "UP", "nothing")
    af.record(_fp(1), "UP", "new")
    af.record(_fp(2), "DOWN", "other")
    af.save()

    assert not (tmp_path / "affordances.json.tmp").exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1

    back = Affordances(path)
    assert back.load_error is None
    assert back.turn == af.turn == 4
    assert len(back) == 2
    got = back.lookup(_fp(1))
    assert [s.key for s in got] == ["UP", "LEFT then A"]
    assert got[0].counts == _counts(nothing=1, new=1)
    assert got[0].last_turn == 3
    assert got[1].counts == _counts(changed=1)
    assert back.lookup(_fp(2))[0].counts == _counts(other=1)


def test_save_without_path_writes_nothing(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    af = Affordances()
    af.record(_fp(1), "A", "new")
    af.save()
    assert list(tmp_path.iterdir()) == []


def test_missing_file_starts_empty_without_error(tmp_path: Path):
    af = Affordances(tmp_path / "nope.json")
    assert af.load_error is None
    assert len(af) == 0
    assert af.turn == 0


@pytest.mark.parametrize("content", [
    "not json at all",
    json.dumps({"version": 2, "turn": 0, "screens": []}),
    json.dumps({"version": 1, "turn": 1, "screens": [["zz" * 8, 1, [], []]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", -1, [], []]]}),
    json.dumps({"version": 1, "turn": True, "screens": []}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [["LEFT", 1, 0, 2, 0]], []]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [["", 1, 0, 0, 0, 1]], []]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [["A", True, 0, 0, 0, 1]], []]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, []]]}),  # old 3-item row
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [], [""]]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [], [5]]]}),
    json.dumps({"version": 1, "turn": 1, "screens": [["00ff00ff00ff00ff", 1, [], "A"]]}),
])
def test_malformed_file_starts_empty_with_error(tmp_path: Path, content: str):
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    af = Affordances(path)
    assert len(af) == 0
    assert af.turn == 0
    assert isinstance(af.load_error, str) and af.load_error


def test_prompt_line_empty_is_none():
    assert prompt_line([], ["A"], "{actions} / {untried}") is None


def test_prompt_line_exact_text():
    stats = [
        ActionStats("LEFT then A", _counts(new=1, changed=2), 5),
        ActionStats("UP", _counts(nothing=4), 3),
    ]
    buttons = ["UP", "DOWN", "LEFT", "RIGHT", "A", "B"]
    line = prompt_line(stats, buttons, "Before: {actions}. Untried: {untried}.")
    assert line == (
        "Before: LEFT then A → a new screen 1×, same screen, something changed 2×; "
        "UP → nothing changed 4×. Untried: DOWN, LEFT, RIGHT, A, B."
    )


def test_prompt_line_shows_only_shown_actions_but_untried_counts_all():
    stats = [ActionStats(f"K{i}", _counts(nothing=1), 100 - i) for i in range(SHOW_ACTIONS)]
    stats.append(ActionStats("DOWN", _counts(nothing=1), 0))
    line = prompt_line(stats, ["DOWN", "B"], "{actions}|{untried}")
    assert "DOWN →" not in line
    assert line.endswith("|B")
    assert line.count(" → ") == SHOW_ACTIONS


def test_prompt_line_combined_press_counts_both_buttons_and_ignores_wait():
    stats = [ActionStats("A+B then wait then …", _counts(nothing=1), 1)]
    assert prompt_line(stats, ["A", "B"], "{untried}") == "A, B"
    assert prompt_line(stats, ["A", "B", "C"], "{untried}") == "A, B, C"


def test_prompt_line_all_tried_is_none_text():
    stats = [ActionStats("UP", _counts(changed=1), 1), ActionStats("DOWN then wait", _counts(changed=1), 1)]
    assert prompt_line(stats, ["UP", "DOWN"], "{untried}") == "none"


def test_module_wording_is_game_agnostic():
    text = inspect.getsource(affordances).lower()
    for word in ("game boy", "pokémon", "pokemon", "nintendo"):
        assert word not in text
    for word in OUTCOME_WORDS.values():
        for banned in ("game boy", "pokémon", "pokemon", "nintendo"):
            assert banned not in word.lower()


def test_constants():
    assert MAX_SCREENS == 5000
    assert MAX_ACTIONS == 16


def test_pressed_buttons_splits_combos_and_ignores_wait():
    assert pressed_buttons(["A", "A+B", "wait 30"]) == {"A", "B"}
    assert pressed_buttons([]) == set()


def test_record_pressed_then_pressed_returns_copy():
    af = Affordances()
    af.record(_fp(1), "A", "nothing", ["A", "START"])
    got = af.pressed(_fp(1))
    assert got == {"A", "START"}
    got.add("UP")
    assert af.pressed(_fp(1)) == {"A", "START"}


def test_pressed_uses_nearest_screen_and_empty_when_unknown():
    af = Affordances()
    af.record(_fp(1), "A", "nothing", ["B"])
    assert af.pressed(_fp(1) ^ 0b111) == {"B"}
    assert af.pressed(_fp(2)) == set()


def test_pressed_survives_press_set_eviction():
    af = Affordances(max_actions=1)
    af.record(_fp(1), "A then …", "nothing", {"A", "START"})
    af.record(_fp(1), "B", "nothing")  # evicts the "A then …" press set
    assert [s.key for s in af.lookup(_fp(1))] == ["B"]
    assert af.pressed(_fp(1)) == {"A", "START"}


def test_save_load_round_trip_keeps_pressed(tmp_path: Path):
    path = tmp_path / "affordances.json"
    af = Affordances(path)
    af.record(_fp(1), "A", "nothing", {"A", "START"})
    af.save()
    back = Affordances(path)
    assert back.load_error is None
    assert back.pressed(_fp(1)) == {"A", "START"}
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["screens"][0]) == 4 and data["screens"][0][3] == ["A", "START"]


def test_untried_dilution_up_then_select_does_not_try_select():
    stats = [ActionStats("UP then SELECT", _counts(changed=28), 1)]
    assert _untried(stats, ["A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"]) == \
        "A, B, SELECT, START, UP, DOWN, LEFT, RIGHT"


def test_untried_counts_single_button_keys():
    stats = [ActionStats("A then A", _counts(nothing=1), 1),
             ActionStats("B then wait", _counts(nothing=1), 2),
             ActionStats("START", _counts(nothing=1), 3),
             ActionStats("LEFT+RIGHT", _counts(nothing=1), 4),
             ActionStats("UP then UP then UP then UP then …", _counts(nothing=1), 5)]
    assert _untried(stats, ["A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"]) == \
        "SELECT, UP, DOWN, LEFT, RIGHT"


def test_prompt_line_dilution_case_lists_select_as_untried():
    stats = [ActionStats("UP then SELECT", _counts(changed=28), 2),
             ActionStats("SELECT", _counts(nothing=70), 1)]
    line = prompt_line(stats, ["UP", "SELECT"], prompts.defaults()["turn_affordances"])
    assert ("UP then SELECT → same screen, something changed 28×; SELECT → nothing changed 70×. "
            "Buttons not pressed on their own on this screen yet: UP.") in line


def test_blank_screens_are_not_merged_in_record():
    af = Affordances()
    af.record(0, "A", "nothing")
    af.record(0b11, "B", "new")
    assert len(af) == 2
    assert [s.key for s in af.lookup(0b11)] == ["B"]


def test_contradicted_marks_button_that_only_did_nothing():
    stats = [ActionStats("SELECT", _counts(nothing=5), 1)]
    assert contradicted(stats, ["SELECT"]) == {"SELECT": 5}


def test_contradicted_needs_min_nothing_count():
    assert MARK_MIN == 5
    stats = [ActionStats("SELECT", _counts(nothing=4), 1)]
    assert contradicted(stats, ["SELECT"]) == {}


def test_contradicted_any_other_outcome_clears_it():
    stats = [ActionStats("SELECT", _counts(nothing=6, changed=1), 1)]
    assert contradicted(stats, ["SELECT"]) == {}


def test_contradicted_ignores_combination_keys():
    stats = [ActionStats("A+B", _counts(nothing=9), 1)]
    assert contradicted(stats, ["A", "B"]) == {}


def test_contradicted_follows_buttons_order():
    stats = [ActionStats("SELECT", _counts(nothing=5), 1), ActionStats("START", _counts(nothing=7), 2)]
    got = contradicted(stats, ["START", "SELECT"])
    assert got == {"START": 7, "SELECT": 5}
    assert list(got) == ["START", "SELECT"]


def test_contradicted_custom_n():
    stats = [ActionStats("SELECT", _counts(nothing=2), 1)]
    assert contradicted(stats, ["SELECT"], n=2) == {"SELECT": 2}


def test_untried_first_counts_pure_nothing_presses_instead_of_naming_them():
    stats = [
        ActionStats("SELECT", _counts(nothing=6), 1),
        ActionStats("DOWN", _counts(changed=2, nothing=1), 2),
        ActionStats("A", _counts(new=1), 3),
    ]
    line = prompt_line_untried_first(stats, ["A", "B", "SELECT", "DOWN"], "U:{untried} A:{actions} N:{nothing}")
    assert line == ("U:B A:DOWN → same screen, something changed 2×, nothing changed 1×; "
                    "A → a new screen 1× N:1")


def test_untried_first_all_pure_nothing_shows_none():
    stats = [ActionStats("UP", _counts(nothing=3), 1)]
    assert prompt_line_untried_first(stats, ["UP", "A"], "{actions}|{nothing}|{untried}") == "none|1|A"


def test_untried_first_empty_is_none():
    assert prompt_line_untried_first([], ["A"], "{actions}") is None
