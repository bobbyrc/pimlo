import json

import pytest

from pimlo import run_settings
from pimlo.run_settings import DEFAULTS, load, save

DEFAULT = {"memory_diffs": True, "affordances": True, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}


def test_no_file_gives_defaults(tmp_path):
    assert load(tmp_path) == DEFAULT
    assert load(None) == DEFAULT


def test_save_persists_and_returns_all_settings(tmp_path):
    assert save(tmp_path, "memory_diffs", False) == {"memory_diffs": False, "affordances": True, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert load(tmp_path) == {"memory_diffs": False, "affordances": True, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {"memory_diffs": False, "affordances": True, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert save(tmp_path, "memory_diffs", True) == DEFAULT
    assert load(tmp_path) == DEFAULT


def test_affordances_round_trips_and_leaves_memory_diffs_alone(tmp_path):
    assert save(tmp_path, "affordances", False) == {"memory_diffs": True, "affordances": False, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert load(tmp_path) == {"memory_diffs": True, "affordances": False, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert json.loads((tmp_path / "settings.json").read_text()) == {"memory_diffs": True, "affordances": False, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}
    assert save(tmp_path, "affordances", True) == DEFAULT
    assert load(tmp_path) == DEFAULT


@pytest.mark.parametrize("content", ["{not json", "[1,2]", '{"memory_diffs": "false"}', '{"memory_diffs": 0}',
                                     '{"affordances": "false"}'])
def test_broken_file_gives_defaults(tmp_path, content):
    (tmp_path / "settings.json").write_text(content)
    assert load(tmp_path) == DEFAULT


def test_unknown_key_in_file_is_ignored(tmp_path):
    (tmp_path / "settings.json").write_text('{"memory_diffs": false, "other": true}')
    assert load(tmp_path) == {"memory_diffs": False, "affordances": True, "rules_reminder": False, "goal_staleness": True, "repeat_presses": True}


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


def test_repeat_presses_defaults_on_and_round_trips(tmp_path):
    assert DEFAULTS["repeat_presses"] is True
    assert save(tmp_path, "repeat_presses", False) == {**DEFAULT, "repeat_presses": False}
    assert load(tmp_path) == {**DEFAULT, "repeat_presses": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {**DEFAULT, "repeat_presses": False}
    assert save(tmp_path, "repeat_presses", True) == DEFAULT
