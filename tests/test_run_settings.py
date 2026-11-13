import json

import pytest

from pimlo import run_settings
from pimlo.run_settings import DEFAULTS, PRESS_CAP, load, save

DEFAULT = {"memory_diffs": True, "affordances": True, "goal_staleness": True,
           "repeat_presses": True,
           "movement_summary": False, "press_outcomes": False, "button_labels_note": False,
           "show_removed": False, "halve_keeps_start": False,
           "facts_location": False, "facts_player_marker": False, "facts_entities": False,
           "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False,
           "before_after": False, "reflect": False, "thinking_escalated": False, "press_cap": False,
           "press_locations": False, "fixed_region": False, "screen_now": False, "emulator_service": False}


def test_no_file_gives_defaults(tmp_path):
    assert load(tmp_path) == DEFAULT
    assert load(None) == DEFAULT


def test_save_persists_and_returns_all_settings(tmp_path):
    assert save(tmp_path, "memory_diffs", False) == {**DEFAULT, "memory_diffs": False}
    assert load(tmp_path) == {**DEFAULT, "memory_diffs": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "memory_diffs": False}
    assert save(tmp_path, "memory_diffs", True) == DEFAULT
    assert load(tmp_path) == DEFAULT


def test_button_labels_note_default_off_and_round_trip(tmp_path):
    assert DEFAULTS["button_labels_note"] is False
    assert save(tmp_path, "button_labels_note", True) == {**DEFAULT, "button_labels_note": True}
    assert load(tmp_path) == {**DEFAULT, "button_labels_note": True}
    assert json.loads((tmp_path / "settings.json").read_text())["button_labels_note"] is True
    assert save(tmp_path, "button_labels_note", False) == DEFAULT


def test_old_settings_with_deleted_keys_load(tmp_path):
    old = {"rules_reminder": True, "contradiction_marks": True, "affordance_untried_first": True, "forced_explore": True, "memory_diffs": False}
    (tmp_path / "settings.json").write_text(json.dumps(old))
    got = load(tmp_path)
    assert got == {**DEFAULTS, "memory_diffs": False}
    assert not set(old) - {"memory_diffs"} & set(got)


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


def test_goal_staleness_round_trips_and_leaves_the_others_alone(tmp_path):
    assert save(tmp_path, "goal_staleness", False) == {**DEFAULT, "goal_staleness": False}
    assert load(tmp_path) == {**DEFAULT, "goal_staleness": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "goal_staleness": False}
    assert save(tmp_path, "goal_staleness", True) == DEFAULT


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


def test_before_after_defaults_off_and_round_trips(tmp_path):
    assert load(None)["before_after"] is False
    assert save(tmp_path, "before_after", True) == {**DEFAULT, "before_after": True}
    assert load(tmp_path) == {**DEFAULT, "before_after": True}
    assert save(tmp_path, "before_after", False) == DEFAULT


def test_reflect_defaults_off_and_round_trips(tmp_path):
    assert load(None)["reflect"] is False
    assert save(tmp_path, "reflect", True) == {**DEFAULT, "reflect": True}
    assert load(tmp_path) == {**DEFAULT, "reflect": True}
    assert save(tmp_path, "reflect", False) == DEFAULT


def test_press_outcomes_defaults_off_and_round_trips(tmp_path):
    assert load(None)["press_outcomes"] is False
    assert save(tmp_path, "press_outcomes", True) == {**DEFAULT, "press_outcomes": True}
    assert load(tmp_path) == {**DEFAULT, "press_outcomes": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "press_outcomes": True}
    assert save(tmp_path, "press_outcomes", False) == DEFAULT


def test_show_removed_and_halve_keeps_start_default_off_and_round_trip(tmp_path):
    for key in ("show_removed", "halve_keeps_start"):
        assert load(None)[key] is False
        assert save(tmp_path, key, True) == {**DEFAULT, key: True}
        assert load(tmp_path) == {**DEFAULT, key: True}
        assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, key: True}
        assert save(tmp_path, key, False) == DEFAULT


def test_game_facts_defaults_and_round_trip(tmp_path):
    assert all(DEFAULTS[k] is False for k in DEFAULT if k.startswith("facts_"))
    assert save(tmp_path, "facts_counters", True) == {**DEFAULT, "facts_counters": True}
    assert load(tmp_path) == {**DEFAULT, "facts_counters": True}


def test_removed_facts_keys_in_settings_file_are_ignored(tmp_path):
    (tmp_path / "settings.json").write_text('{"facts_money": true, "facts_badges": true, "facts_party": true, "facts_battle": true}')
    assert load(tmp_path) == DEFAULT
    assert "facts_money" not in load(tmp_path) and "facts_badges" not in load(tmp_path)
    assert "facts_party" not in load(tmp_path) and "facts_battle" not in load(tmp_path)
    assert load(tmp_path)["facts_counters"] is False and load(tmp_path)["facts_entities"] is False  # not mapped across


def test_input_effects_switches_default_off_and_round_trip(tmp_path):
    assert PRESS_CAP == 3
    for key in ("thinking_escalated", "press_cap", "press_locations", "fixed_region"):
        assert load(None)[key] is False
        assert save(tmp_path, key, True) == {**DEFAULT, key: True}
        assert load(tmp_path) == {**DEFAULT, key: True}
        assert save(tmp_path, key, False) == DEFAULT


def test_screen_now_defaults_off_and_round_trips(tmp_path):
    assert load(None)["screen_now"] is False
    assert save(tmp_path, "screen_now", True) == {**DEFAULT, "screen_now": True}
    assert load(tmp_path) == {**DEFAULT, "screen_now": True}
    assert save(tmp_path, "screen_now", False) == DEFAULT

