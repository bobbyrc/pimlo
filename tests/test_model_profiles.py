"""Model profiles: per-model request settings as data (src/pimlo/model_profiles/)."""
import json
import re

import pytest

from pimlo.model_profiles import (PROFILE_DIR, is_remote, load_config, load_profiles, price, provider,
                                 remote_models, request_settings, strict_schema, system_cache_control)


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


def test_load_must_be_an_object(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "load": 3}')
    with pytest.raises(ValueError, match="a.json: load must be an object"):
        load_profiles(tmp_path)


def test_unknown_load_key_is_refused(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "load": {"context_length": 9, "gpu": 1}}')
    with pytest.raises(ValueError, match=r"a.json: load may not set \['gpu'\]"):
        load_profiles(tmp_path)


def test_load_config_returns_the_load_object(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "load": {"context_length": 9}}')
    (tmp_path / "b.json").write_text('{"model": "b", "reasoning_off": {"temperature": 0.1}}')
    assert load_config("a", tmp_path) == {"context_length": 9}
    assert load_config("b", tmp_path) == {}
    assert load_config("no-such-model", tmp_path) == {}
    load_config("a", tmp_path)["context_length"] = 99
    assert load_config("a", tmp_path) == {"context_length": 9}


def test_shipped_load_settings():
    assert load_config("ternary-bonsai-2-9b") == {"context_length": 32768}
    assert load_config("ternary-bonsai-2-27b") == {"context_length": 65536}
    assert load_config("google/gemma-4-26b-a4b-qat") == {"context_length": 16384}
    assert load_config("ornith-1.5-35b-a3b") == {"context_length": 16384}
    assert load_config("qwen3.8-27b") == {"context_length": 16384}
    assert load_config("qwen3.8-27b-turbo-fable-cold-fusion-735-882-heretic-uncensored-neo-coder-max-mtp") == {"context_length": 16384}


@pytest.mark.parametrize("model", ["google/gemma-4-26b-a4b-qat", "ornith-1.5-35b-a3b", "qwen3.8-27b",
                                   "qwen3.8-27b-turbo-fable-cold-fusion-735-882-heretic-uncensored-neo-coder-max-mtp"])
def test_load_only_profiles_send_no_sampling(model):
    assert request_settings(model, "on") == {}
    assert request_settings(model, "off") == {}


REMOTE = {
    "model": "vendor/m",
    "provider": {"base_url": "https://example.test/api/v1", "api_key_env": "TEST_KEY"},
    "price": {"input_per_m": 1.0, "output_per_m": 2.0},
}


def _remote(**changes):
    data = json.loads(json.dumps(REMOTE))
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return json.dumps(data)


def test_remote_profile_answers_provider_price_and_remote(tmp_path):
    (tmp_path / "a.json").write_text(_remote(price={"input_per_m": 1.0, "output_per_m": 2.0,
                                                    "cached_input_per_m": 0.5}))
    assert provider("vendor/m", tmp_path) == {"base_url": "https://example.test/api/v1", "api_key_env": "TEST_KEY"}
    assert price("vendor/m", tmp_path) == {"input_per_m": 1.0, "output_per_m": 2.0, "cached_input_per_m": 0.5}
    assert is_remote("vendor/m", tmp_path) is True
    assert remote_models(tmp_path) == ["vendor/m"]


def test_remote_answers_are_copies(tmp_path):
    (tmp_path / "a.json").write_text(_remote())
    provider("vendor/m", tmp_path)["base_url"] = "changed"
    price("vendor/m", tmp_path)["input_per_m"] = 99
    assert provider("vendor/m", tmp_path)["base_url"] == "https://example.test/api/v1"
    assert price("vendor/m", tmp_path)["input_per_m"] == 1.0


def test_local_profile_is_not_remote(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "local-m", "reasoning_off": {"temperature": 0.1}}')
    assert provider("local-m", tmp_path) is None
    assert price("local-m", tmp_path) == {}
    assert is_remote("local-m", tmp_path) is False
    assert is_remote("no-such-model", tmp_path) is False
    assert remote_models(tmp_path) == []


def test_remote_models_is_sorted(tmp_path):
    (tmp_path / "b.json").write_text(_remote(model="z/m"))
    (tmp_path / "a.json").write_text(_remote(model="a/m"))
    assert remote_models(tmp_path) == ["a/m", "z/m"]


@pytest.mark.parametrize("text, message", [
    (_remote(provider={"base_url": "https://x"}), "provider must be an object with exactly"),
    (_remote(provider={"base_url": "https://x", "api_key_env": "K", "timeout": 5}),
     "provider must be an object with exactly"),
    (_remote(provider={"base_url": "ftp://x", "api_key_env": "K"}), 'base_url must start with "http://"'),
    (_remote(provider={"base_url": "https://x", "api_key_env": "test_key"}), "api_key_env must match"),
    (_remote(price=None), "a provider needs a price"),
    (_remote(price={"input_per_m": True, "output_per_m": 1}), "price input_per_m must be a number"),
    (_remote(price={"input_per_m": 1, "output_per_m": -1}), "price output_per_m must be a number"),
    (_remote(price={"input_per_m": "1.0", "output_per_m": 1}), "price input_per_m must be a number"),
    (_remote(price={"input_per_m": 1, "output_per_m": 1, "output": 2}), "price may not set"),
    (_remote(price={"input_per_m": 1}), "price needs"),
    (_remote(price="cheap"), "price must be an object"),
    ('{"model": "vendor/m", "provider": {"base_url": "https://x", "api_key_env": "K"}, '
     '"price": {"input_per_m": NaN, "output_per_m": 1}}', "price input_per_m must be a number"),
    (_remote(load={"context_length": 9}), "a remote model is never loaded"),
    (_remote(strict_schema="yes"), "strict_schema must be true or false"),
])
def test_bad_remote_profiles_raise_naming_the_file(tmp_path, text, message):
    (tmp_path / "a.json").write_text(text)
    with pytest.raises(ValueError, match=f"a.json: .*{re.escape(message)}"):
        load_profiles(tmp_path)


def test_strict_schema_is_true_only_for_a_profile_that_sets_true(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "strict_schema": true}')
    (tmp_path / "b.json").write_text('{"model": "b", "strict_schema": false}')
    (tmp_path / "c.json").write_text('{"model": "c"}')
    assert strict_schema("a", tmp_path) is True
    assert strict_schema("b", tmp_path) is False
    assert strict_schema("c", tmp_path) is False
    assert strict_schema("no-such-model", tmp_path) is False


def test_strict_schema_is_false_for_a_broken_profile(tmp_path):
    (tmp_path / "a.json").write_text("{oops")
    assert strict_schema("a", tmp_path) is False


def test_shipped_strict_schema_profiles():
    assert strict_schema("openai/gpt-6-luna") is True
    assert strict_schema("anthropic/claude-haiku-5.5") is False


def test_is_remote_and_remote_models_are_false_for_a_broken_profile(tmp_path):
    (tmp_path / "a.json").write_text("{oops")
    assert is_remote("vendor/m", tmp_path) is False
    assert remote_models(tmp_path) == []


def test_unreadable_profile_counts_as_not_remote(tmp_path):
    (tmp_path / "a.json").mkdir()  # a directory named like a profile: reading it is an OSError
    assert is_remote("vendor/m", tmp_path) is False
    assert remote_models(tmp_path) == []


def test_shipped_remote_profiles():
    expected = {
        "openai/gpt-6-luna": (0.125, 0.50, 0.01),
        "anthropic/claude-haiku-5.5": (0.10, 0.50, 0.01),
        "openai/gpt-6.1-terra": (1.00, 5.00, 0.05),
    }
    assert remote_models() == sorted(expected)
    for model, (input_per_m, output_per_m, cached_per_m) in expected.items():
        assert is_remote(model)
        assert price(model) == {"input_per_m": input_per_m, "output_per_m": output_per_m,
                                "cached_input_per_m": cached_per_m}
        assert provider(model) == {"base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY"}
        if model == "openai/gpt-6-luna":
            assert request_settings(model, "off") == {
                "reasoning": {"effort": "none"},
                "provider": {"order": ["openai"], "allow_fallbacks": False, "require_parameters": True}}
            continue
        assert request_settings(model, "off") == {"reasoning": {"effort": "none"},
                                                  "provider": {"require_parameters": True}}
    for model in remote_models():
        assert provider(model)["base_url"].startswith("https://")


def test_luna_is_routed_to_openai_only():
    assert request_settings("openai/gpt-6-luna", "off")["provider"] == {
        "order": ["openai"], "allow_fallbacks": False, "require_parameters": True}
    assert request_settings("openai/gpt-6-luna", "on")["provider"] == {
        "order": ["openai"], "allow_fallbacks": False, "require_parameters": True}
    assert price("openai/gpt-6-luna")["input_per_m"] == 0.125


def test_system_cache_control_returns_the_object(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "system_cache_control": {"type": "ephemeral"}}')
    (tmp_path / "b.json").write_text('{"model": "b"}')
    assert system_cache_control("a", tmp_path) == {"type": "ephemeral"}
    assert system_cache_control("b", tmp_path) is None
    assert system_cache_control("no-such-model", tmp_path) is None
    system_cache_control("a", tmp_path)["type"] = "changed"
    assert system_cache_control("a", tmp_path) == {"type": "ephemeral"}


@pytest.mark.parametrize("value", ['"ephemeral"', "{}"])
def test_system_cache_control_must_be_a_non_empty_object(tmp_path, value):
    (tmp_path / "a.json").write_text(f'{{"model": "a", "system_cache_control": {value}}}')
    with pytest.raises(ValueError, match="a.json: system_cache_control must be a non-empty object"):
        load_profiles(tmp_path)


def test_shipped_haiku_sends_the_cache_marker():
    assert system_cache_control("anthropic/claude-haiku-5.5") == {"type": "ephemeral"}
    assert system_cache_control("openai/gpt-6-luna") is None
