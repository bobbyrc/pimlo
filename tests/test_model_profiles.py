"""Model profiles: per-model request settings as data (src/pimlo/model_profiles/)."""
import json

import pytest

from pimlo.model_profiles import PROFILE_DIR, load_profiles, request_settings


def test_shipped_profiles_load_and_follow_the_file_name_rule():
    profiles = load_profiles()
    assert profiles, "no profiles shipped"
    for path in PROFILE_DIR.glob("*.json"):
        model = json.loads(path.read_text())["model"]
        assert path.stem == model.replace("/", "__"), path.name
        for mode in ("on", "off"):
            assert isinstance(request_settings(model, mode), dict)


def test_bonsai_values_moved_from_code():
    assert request_settings("ternary-bonsai-2-9b", "off") == {
        "temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}
    assert request_settings("ternary-bonsai-2-9b", "on") == {
        "temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0}


def test_unknown_model_gets_nothing():
    assert request_settings("no-such-model", "off") == {}
    assert request_settings("ternary-bonsai-2-9b-extra", "off") == {}  # exact id only


def test_returned_dict_is_a_copy():
    request_settings("ternary-bonsai-2-9b", "off")["temperature"] = 99
    assert request_settings("ternary-bonsai-2-9b", "off")["temperature"] == 0.7


def test_missing_mode_is_empty(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "reasoning_off": {"temperature": 0.1}}')
    assert request_settings("a", "on", tmp_path) == {}
    assert request_settings("a", "off", tmp_path) == {"temperature": 0.1}


@pytest.mark.parametrize("files, message", [
    ({"a.json": "{oops"}, "a.json: not JSON"),
    ({"a.json": '["x"]'}, 'a.json: needs a "model" string'),
    ({"a.json": '{"model": ""}'}, 'a.json: needs a "model" string'),
    ({"a.json": '{"model": "a", "reasoning-off": {}}'}, "a.json: unknown keys"),
    ({"a.json": '{"model": "a", "reasoning_off": 1}'}, "a.json: reasoning_off must be an object"),
    ({"a.json": '{"model": "a", "reasoning_on": {"max_tokens": 9}}'}, "a.json: reasoning_on may not set"),
    ({"a.json": '{"model": "m"}', "b.json": '{"model": "m"}'}, "b.json and a.json both describe 'm'"),
])
def test_bad_profiles_raise(tmp_path, files, message):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    with pytest.raises(ValueError, match=message):
        load_profiles(tmp_path)
