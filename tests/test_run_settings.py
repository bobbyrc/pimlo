import json

import pytest

from pimlo import run_settings
from pimlo.run_settings import DEFAULTS, load, save


def test_no_file_gives_defaults(tmp_path):
    assert load(tmp_path) == {"memory_diffs": True}
    assert load(None) == {"memory_diffs": True}


def test_save_persists_and_returns_all_settings(tmp_path):
    assert save(tmp_path, "memory_diffs", False) == {"memory_diffs": False}
    assert load(tmp_path) == {"memory_diffs": False}
    assert json.loads((tmp_path / "settings.json").read_text()) == {"memory_diffs": False}
    assert save(tmp_path, "memory_diffs", True) == {"memory_diffs": True}
    assert load(tmp_path) == {"memory_diffs": True}


@pytest.mark.parametrize("content", ["{not json", "[1,2]", '{"memory_diffs": "false"}', '{"memory_diffs": 0}'])
def test_broken_file_gives_defaults(tmp_path, content):
    (tmp_path / "settings.json").write_text(content)
    assert load(tmp_path) == {"memory_diffs": True}


def test_unknown_key_in_file_is_ignored(tmp_path):
    (tmp_path / "settings.json").write_text('{"memory_diffs": false, "other": true}')
    assert load(tmp_path) == {"memory_diffs": False}


def test_save_rejects_unknown_name_and_non_bool_values(tmp_path):
    with pytest.raises(ValueError, match="unknown setting"):
        save(tmp_path, "nope", True)
    for value in (0, 1, "false", None):
        with pytest.raises(ValueError, match="must be true or false"):
            save(tmp_path, "memory_diffs", value)
    assert not (tmp_path / "settings.json").exists()


def test_save_leaves_no_tmp_file(tmp_path):
    save(tmp_path, "memory_diffs", False)
    assert not (tmp_path / "settings.json.tmp").exists()


def test_load_returns_fresh_dict(tmp_path):
    got = load(tmp_path)
    got["memory_diffs"] = False
    assert DEFAULTS == {"memory_diffs": True}
    assert load(None) == {"memory_diffs": True}
    assert run_settings.FILE == "settings.json"
