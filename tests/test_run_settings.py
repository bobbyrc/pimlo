import json

import pytest

from pimlo import run_settings
from pimlo.run_settings import DEFAULTS, load, save

DEFAULT = {"memory_diffs": True, "affordances": True, "rules_reminder": False, "goal_staleness": True,
           "repeat_presses": True, "contradiction_marks": False, "affordance_untried_first": False,
           "movement_summary": False, "forced_explore": False, "button_labels_note": False,
           "show_removed": False, "halve_keeps_start": False,
           "facts_location": True, "facts_party": True, "facts_player_marker": True, "facts_dwell": True,
           "facts_money": False, "facts_badges": False, "facts_battle": False}


def test_no_file_gives_defaults(tmp_path):
    assert load(tmp_path) == DEFAULT
    assert load(None) == DEFAULT


def test_save_persists_and_returns_all_settings(tmp_path):
    assert save(tmp_path, "memory_diffs", False) == {**DEFAULT, "memory_diffs": False}
    assert load(tmp_path) == {**DEFAULT, "memory_diffs": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "memory_diffs": False}
    assert save(tmp_path, "memory_diffs", True) == DEFAULT
    assert load(tmp_path) == DEFAULT


def test_forced_explore_and_button_labels_default_off_and_round_trip(tmp_path):
    assert DEFAULTS["forced_explore"] is False and DEFAULTS["button_labels_note"] is False
    assert save(tmp_path, "forced_explore", True) == {**DEFAULT, "forced_explore": True}
    assert save(tmp_path, "button_labels_note", True) == {**DEFAULT, "forced_explore": True, "button_labels_note": True}
    assert load(tmp_path) == {**DEFAULT, "forced_explore": True, "button_labels_note": True}
    assert json.loads((tmp_path / "settings.json").read_text())["forced_explore"] is True
    assert save(tmp_path, "forced_explore", False)["forced_explore"] is False


def test_affordances_round_trips_and_leaves_memory_diffs_alone(tmp_path):
    assert save(tmp_path, "affordances", False) == {**DEFAULT, "affordances": False}
    assert load(tmp_path) == {**DEFAULT, "affordances": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "affordances": False}
    assert save(tmp_path, "affordances", True) == DEFAULT
    assert load(tmp_path) == DEFAULT


@pytest.mark.parametrize("content", ["{not json", "[1,2]", '{"memory_diffs": "false"}', '{"memory_diffs": 0}',
                                     '{"affordances": "false"}'])
def test_broken_file_gives_defaults(tmp_path, content):
    (tmp_path / "settings.json").write_text(content)
    assert load(tmp_path) == DEFAULT


def test_unknown_key_in_file_is_ignored(tmp_path):
    (tmp_path / "settings.json").write_text('{"memory_diffs": false, "other": true}')
    assert load(tmp_path) == {**DEFAULT, "memory_diffs": False}


def test_save_rejects_unknown_name_and_non_bool_values(tmp_path):
    with pytest.raises(ValueError, match="unknown setting"):
        save(tmp_path, "nope", True)
    for value in (0, 1, "false", None):
        with pytest.raises(ValueError, match="must be true or false"):
            save(tmp_path, "memory_diffs", value)
        with pytest.raises(ValueError, match="must be true or false"):
            save(tmp_path, "affordances", value)
    assert not (tmp_path / "settings.json").exists()


def test_save_leaves_no_tmp_file(tmp_path):
    save(tmp_path, "memory_diffs", False)
    assert not (tmp_path / "settings.json.tmp").exists()


def test_load_returns_fresh_dict(tmp_path):
    got = load(tmp_path)
    got["memory_diffs"] = False
    assert DEFAULTS == DEFAULT
    assert load(None) == DEFAULT
    assert run_settings.FILE == "settings.json"


def test_rules_reminder_round_trips_and_leaves_the_others_alone(tmp_path):
    assert DEFAULTS["rules_reminder"] is False  # default off: no effect in the naming-turn replay
    assert save(tmp_path, "rules_reminder", True) == {**DEFAULT, "rules_reminder": True}
    assert load(tmp_path) == {**DEFAULT, "rules_reminder": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "rules_reminder": True}
    assert save(tmp_path, "rules_reminder", False) == DEFAULT


def test_goal_staleness_round_trips_and_leaves_the_others_alone(tmp_path):
    assert save(tmp_path, "goal_staleness", False) == {**DEFAULT, "goal_staleness": False}
    assert load(tmp_path) == {**DEFAULT, "goal_staleness": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "goal_staleness": False}
    assert save(tmp_path, "goal_staleness", True) == DEFAULT


def test_contradiction_marks_and_untried_first_default_off_and_round_trip(tmp_path):
    assert DEFAULTS["contradiction_marks"] is False and DEFAULTS["affordance_untried_first"] is False
    assert save(tmp_path, "contradiction_marks", True) == {**DEFAULT, "contradiction_marks": True}
    assert save(tmp_path, "affordance_untried_first", True) == {**DEFAULT, "contradiction_marks": True,
                                                               "affordance_untried_first": True}
    assert load(tmp_path) == {**DEFAULT, "contradiction_marks": True, "affordance_untried_first": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "contradiction_marks": True,
                                                                   "affordance_untried_first": True}


def test_repeat_presses_defaults_on_and_round_trips(tmp_path):
    assert DEFAULTS["repeat_presses"] is True
    assert save(tmp_path, "repeat_presses", False) == {**DEFAULT, "repeat_presses": False}
    assert load(tmp_path) == {**DEFAULT, "repeat_presses": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "repeat_presses": False}
    assert save(tmp_path, "repeat_presses", True) == DEFAULT


def test_movement_summary_defaults_off_and_round_trips(tmp_path):
    assert load(None)["movement_summary"] is False
    assert save(tmp_path, "movement_summary", True) == {**DEFAULT, "movement_summary": True}
    assert load(tmp_path) == {**DEFAULT, "movement_summary": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "movement_summary": True}
    assert save(tmp_path, "movement_summary", False) == DEFAULT


def test_show_removed_and_halve_keeps_start_default_off_and_round_trip(tmp_path):
    for key in ("show_removed", "halve_keeps_start"):
        assert load(None)[key] is False
        assert save(tmp_path, key, True) == {**DEFAULT, key: True}
        assert load(tmp_path) == {**DEFAULT, key: True}
        assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, key: True}
        assert save(tmp_path, key, False) == DEFAULT


def test_game_facts_defaults_and_round_trip(tmp_path):
    assert all(DEFAULTS[k] is True for k in ("facts_location", "facts_party", "facts_player_marker", "facts_dwell"))
    assert all(DEFAULTS[k] is False for k in ("facts_money", "facts_badges", "facts_battle"))
    assert save(tmp_path, "facts_money", True) == {**DEFAULT, "facts_money": True}
    assert load(tmp_path) == {**DEFAULT, "facts_money": True}
