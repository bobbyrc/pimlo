"""Model profiles: per-model request settings as data (src/pimlo/model_profiles/)."""
import json
import re

import pytest

from pimlo import model_profiles
from pimlo.model_profiles import (PROFILE_DIR, _split, compact_schema, is_remote, load_config, load_profiles,
                                 load_providers, not_working, price, provider, remote_models, request_settings,
                                 strict_schema, system_cache_control)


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
    ({"a.json": '{"model": "a", "compact_schema": "yes"}'}, "a.json: compact_schema must be true or false"),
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


PROVIDER = {"label": "Test", "base_url": "https://example.test/api/v1", "secret_env": "TEST_KEY"}
REMOTE = {
    "model": "vendor/m",
    "provider": "test",
    "price": {"input_per_m": 1.0, "output_per_m": 2.0},
}


def _provider_file(directory, name="test", text=None, **changes):
    folder = directory / "providers"
    folder.mkdir(exist_ok=True)
    if text is None:
        data = dict(PROVIDER)
        for key, value in changes.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        text = json.dumps(data)
    (folder / f"{name}.json").write_text(text)


@pytest.fixture
def remote_dir(tmp_path):
    _provider_file(tmp_path)
    return tmp_path


def _remote(**changes):
    data = json.loads(json.dumps(REMOTE))
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return json.dumps(data)


def test_remote_profile_answers_provider_price_and_remote(tmp_path):
    _provider_file(tmp_path)
    (tmp_path / "a.json").write_text(_remote(price={"input_per_m": 1.0, "output_per_m": 2.0,
                                                    "cached_input_per_m": 0.5}))
    assert provider("vendor/m", tmp_path) == {"id": "test", "label": "Test",
                                              "base_url": "https://example.test/api/v1", "secret_env": "TEST_KEY",
                                              "auth": "bearer", "model": "vendor/m"}
    assert price("vendor/m", tmp_path) == {"input_per_m": 1.0, "output_per_m": 2.0, "cached_input_per_m": 0.5}
    assert is_remote("vendor/m", tmp_path) is True
    assert remote_models(tmp_path) == ["vendor/m"]


def test_remote_answers_are_copies(tmp_path):
    _provider_file(tmp_path)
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


def test_remote_models_is_sorted(remote_dir):
    (remote_dir / "b.json").write_text(_remote(model="z/m"))
    (remote_dir / "a.json").write_text(_remote(model="a/m"))
    assert remote_models(remote_dir) == ["a/m", "z/m"]


@pytest.mark.parametrize("text, message", [
    (_remote(provider="missing"), "unknown provider 'missing'"),
    (_remote(provider={"base_url": "https://x", "secret_env": "K"}), "unknown provider"),
    (_remote(price=None), "a provider needs a price"),
    (_remote(price={"input_per_m": True, "output_per_m": 1}), "price input_per_m must be a number"),
    (_remote(price={"input_per_m": 1, "output_per_m": -1}), "price output_per_m must be a number"),
    (_remote(price={"input_per_m": "1.0", "output_per_m": 1}), "price input_per_m must be a number"),
    (_remote(price={"input_per_m": 1, "output_per_m": 1, "output": 2}), "price may not set"),
    (_remote(price={"input_per_m": 1}), "price needs"),
    (_remote(price="cheap"), "price must be an object"),
    ('{"model": "vendor/m", "provider": "test", '
     '"price": {"input_per_m": NaN, "output_per_m": 1}}', "price input_per_m must be a number"),
    (_remote(load={"context_length": 9}), "a remote model is never loaded"),
    (_remote(strict_schema="yes"), "strict_schema must be true or false"),
    (_remote(not_working="yes"), "not_working must be true or false"),
])
def test_bad_remote_profiles_raise_naming_the_file(remote_dir, text, message):
    (remote_dir / "a.json").write_text(text)
    with pytest.raises(ValueError, match=f"a.json: .*{re.escape(message)}"):
        load_profiles(remote_dir)


def test_profile_inherits_the_provider_price(tmp_path):
    _provider_file(tmp_path, price={"input_per_m": 0, "output_per_m": 0})
    (tmp_path / "a.json").write_text(_remote(price=None))
    assert price("vendor/m", tmp_path) == {"input_per_m": 0, "output_per_m": 0}
    assert is_remote("vendor/m", tmp_path)


def test_load_profiles_reads_providers_once(tmp_path, monkeypatch):
    calls = []
    real = model_profiles.load_providers
    monkeypatch.setattr(model_profiles, "load_providers", lambda d=None: calls.append(d) or real(d))
    load_profiles(tmp_path)
    assert len(calls) == 1


@pytest.mark.parametrize("text, message", [
    ("{oops", "not JSON"),
    ("[]", "must be a JSON object"),
    ('{"base_url": "https://x", "secret_env": "K"}', "needs ['label']"),
    ('{"label": "T", "secret_env": "K"}', "needs ['base_url']"),
    ('{"label": "T", "base_url": "https://x"}', "needs ['secret_env']"),
    ('{"label": "", "base_url": "https://x", "secret_env": "K"}', "label must be a non-empty string"),
    ('{"label": "T", "base_url": "ftp://x", "secret_env": "K"}', 'base_url must start with "http://"'),
    ('{"label": "T", "base_url": "https://x", "secret_env": "test_key"}', "secret_env must match"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "auth": "digest"}',
     'auth must be "bearer" or "basic"'),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "timeout": 5}', "unknown keys ['timeout']"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "price": {"input_per_m": -1, "output_per_m": 1}}',
     "price input_per_m must be a number"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "list_models": true}',
     "a provider that lists its models needs a price"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "list_models": "yes"}',
     "list_models must be true or false"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "notes": 3}', "notes must be a string"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "compact_schema": "yes"}',
     "compact_schema must be true or false"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "strict_schema": "yes"}',
     "strict_schema must be true or false"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": {"field": "id"}}',
     "exclude must be a list"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"equals": "x"}]}',
     "exclude rule 0 needs a non-empty field"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"field": "id", "equals": "x", '
     '"contains": "y"}]}', "exclude rule 0 sets both equals and contains"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"field": "id"}]}',
     "exclude rule 0 needs equals or contains"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"field": "id", "contains": 4}]}',
     "exclude rule 0 contains must be a string"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"field": "id", "equals": {}}]}',
     "exclude rule 0 equals must be a string, number, boolean or null"),
    ('{"label": "T", "base_url": "https://x", "secret_env": "K", "exclude": [{"field": "id", "contains": "x", '
     '"other": 1}]}', "exclude rule 0 may only set field and one of equals or contains"),
])
def test_bad_provider_files_raise_naming_the_file(tmp_path, text, message):
    _provider_file(tmp_path, text=text)
    with pytest.raises(ValueError, match=f"test.json: .*{re.escape(message)}"):
        load_providers(tmp_path)


def test_provider_id_must_be_a_lowercase_slug(tmp_path):
    _provider_file(tmp_path, name="Bad_Name")
    with pytest.raises(ValueError, match="Bad_Name.json: provider id"):
        load_providers(tmp_path)


def test_provider_id_comes_from_the_file_name_and_auth_defaults_to_bearer(tmp_path):
    _provider_file(tmp_path, name="openish")
    assert load_providers(tmp_path) == {"openish": {**PROVIDER, "id": "openish", "auth": "bearer"}}


def test_basic_auth_is_accepted(tmp_path):
    _provider_file(tmp_path, auth="basic")
    assert load_providers(tmp_path)["test"]["auth"] == "basic"


def test_missing_providers_folder_is_empty(tmp_path):
    assert load_providers(tmp_path) == {}


def test_provider_files_are_not_read_as_profiles(tmp_path):
    _provider_file(tmp_path)  # a valid provider has no "model": reading it as a profile would fail
    assert load_profiles(tmp_path) == {}


def test_unknown_provider_reference_names_the_profile(tmp_path):
    (tmp_path / "a.json").write_text(_remote(provider="nope"))
    with pytest.raises(ValueError, match="a.json: unknown provider 'nope'"):
        load_profiles(tmp_path)


def test_listed_id_needs_no_profile(tmp_path):
    _provider_file(tmp_path, name="bt0x", auth="basic", list_models=True,
                   price={"input_per_m": 0, "output_per_m": 0})
    prov = provider("bt0x/some-model", tmp_path)
    assert prov["model"] == "some-model"
    assert prov["id"] == "bt0x"
    assert prov["auth"] == "basic"
    assert is_remote("bt0x/some-model", tmp_path) is True
    assert price("bt0x/some-model", tmp_path) == {"input_per_m": 0, "output_per_m": 0}
    assert remote_models(tmp_path) == []  # remote_models lists profile ids only


def test_ids_that_do_not_name_a_listed_provider_are_not_remote(tmp_path):
    _provider_file(tmp_path, name="plain")  # a provider without list_models
    _provider_file(tmp_path, name="bt0x", list_models=True, price={"input_per_m": 0, "output_per_m": 0})
    assert provider("plain/x", tmp_path) is None
    assert provider("bt0x/", tmp_path) is None
    assert provider("bt0x", tmp_path) is None
    assert provider("nowhere/x", tmp_path) is None
    assert is_remote("plain/x", tmp_path) is False


def test_split_needs_a_listed_provider_and_a_non_empty_tail():
    assert _split("bt0x/m", {"bt0x": {"list_models": True}}) == ("bt0x", "m")
    assert _split("bt0x/a/b", {"bt0x": {"list_models": True}}) == ("bt0x", "a/b")
    assert _split("bt0x/m", {"bt0x": {}}) is None
    assert _split("bt0x/", {"bt0x": {"list_models": True}}) is None
    assert _split("m", {"bt0x": {"list_models": True}}) is None


def test_listed_id_profile_cannot_set_provider(tmp_path):
    _provider_file(tmp_path)
    _provider_file(tmp_path, name="bt0x", list_models=True, price={"input_per_m": 0, "output_per_m": 0})
    (tmp_path / "a.json").write_text('{"model": "bt0x/m", "provider": "test"}')
    with pytest.raises(ValueError, match="a.json: the provider comes from the id prefix"):
        load_profiles(tmp_path)


def test_listed_id_profile_cannot_set_load(tmp_path):
    _provider_file(tmp_path, name="bt0x", list_models=True, price={"input_per_m": 0, "output_per_m": 0})
    (tmp_path / "a.json").write_text('{"model": "bt0x/m", "load": {"context_length": 9}}')
    with pytest.raises(ValueError, match="a.json: a remote model is never loaded"):
        load_profiles(tmp_path)


def test_not_working_is_true_only_when_the_profile_says_so(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "not_working": true}')
    (tmp_path / "b.json").write_text('{"model": "b", "not_working": false}')
    (tmp_path / "c.json").write_text('{"model": "c"}')
    assert not_working("a", tmp_path) is True
    assert not_working("b", tmp_path) is False
    assert not_working("c", tmp_path) is False
    assert not_working("no-such-model", tmp_path) is False


def test_not_working_must_be_a_bool(tmp_path):
    (tmp_path / "a.json").write_text('{"model": "a", "not_working": 1}')
    with pytest.raises(ValueError, match="a.json: not_working must be true or false"):
        load_profiles(tmp_path)


def test_not_working_is_false_for_a_broken_profile_dir(tmp_path):
    (tmp_path / "a.json").write_text("{oops")
    assert not_working("a", tmp_path) is False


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
    assert strict_schema("openai/gpt-6.1-terra") is True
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
    assert remote_models() == sorted([*expected, "bt0/qwen3.8-flash-next", "bt0/gpt-oss-120b"])
    for model, (input_per_m, output_per_m, cached_per_m) in expected.items():
        assert is_remote(model)
        assert price(model) == {"input_per_m": input_per_m, "output_per_m": output_per_m,
                                "cached_input_per_m": cached_per_m}
        assert provider(model)["base_url"] == "https://openrouter.ai/api/v1"
        assert provider(model)["secret_env"] == "OPENROUTER_API_KEY"
        assert provider(model)["id"] == "openrouter"
        assert provider(model)["model"] == model
        if model == "openai/gpt-6-luna":
            assert request_settings(model, "off") == {
                "reasoning": {"effort": "none"},
                "provider": {"order": ["openai"], "allow_fallbacks": False, "require_parameters": True}}
            continue
        assert request_settings(model, "off") == {"reasoning": {"effort": "none"},
                                                  "provider": {"require_parameters": True}}
    for model in remote_models():
        assert provider(model)["base_url"].startswith("https://")


def test_shipped_bt0_model_uses_the_listed_provider():
    prov = provider("bt0/qwen3.8-flash-next")
    assert prov["model"] == "qwen3.8-flash-next"
    assert prov["id"] == "bt0"
    assert prov["auth"] == "basic"
    assert prov["base_url"] == "https://ai.bt0.dev/v1"
    assert is_remote("bt0/qwen3.8-flash-next")
    assert price("bt0/qwen3.8-flash-next") == {"input_per_m": 0, "output_per_m": 0}
    assert request_settings("bt0/qwen3.8-flash-next", "off") == {"chat_template_kwargs": {"enable_thinking": False}}
    assert request_settings("bt0/qwen3.8-flash-next", "on") == {"chat_template_kwargs": {"enable_thinking": True}}


def test_luna_is_routed_to_openai_only():
    assert request_settings("openai/gpt-6-luna", "off")["provider"] == {
        "order": ["openai"], "allow_fallbacks": False, "require_parameters": True}
    assert request_settings("openai/gpt-6-luna", "on")["provider"] == {
        "order": ["openai"], "allow_fallbacks": False, "require_parameters": True}
    assert price("openai/gpt-6-luna")["input_per_m"] == 0.125


def test_shipped_not_working_profile():
    assert not_working("openai/gpt-6-luna") is True
    assert not_working("anthropic/claude-haiku-5.5") is False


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


def test_provider_sets_schema_default_and_profile_overrides(tmp_path):
    folder = tmp_path / "providers"
    folder.mkdir()
    free = {"input_per_m": 0, "output_per_m": 0}
    (folder / "swap.json").write_text(json.dumps({"label": "Swap", "base_url": "https://x/v1", "secret_env": "SWAP_KEY",
                                                  "price": free, "list_models": True, "compact_schema": True}))
    (folder / "named.json").write_text(json.dumps({"label": "N", "base_url": "https://n/v1", "secret_env": "N_KEY",
                                                   "price": free, "compact_schema": True}))
    (tmp_path / "swap__off.json").write_text('{"model": "swap/off", "compact_schema": false}')
    (tmp_path / "m.json").write_text('{"model": "m", "provider": "named"}')
    assert compact_schema("swap/anything", tmp_path) is True
    assert compact_schema("swap/off", tmp_path) is False
    assert compact_schema("local-model", tmp_path) is False
    assert strict_schema("swap/anything", tmp_path) is False
    assert compact_schema("m", tmp_path) is True


def test_shipped_bt0_models_get_compact_schema():
    assert compact_schema("bt0/qwen3.8-flash-next") is True
    assert compact_schema("bt0/gpt-oss-120b") is True
    assert compact_schema("google/gemma-4-26b-a4b-qat") is False
    assert compact_schema("openai/gpt-6-luna") is False
    assert strict_schema("openai/gpt-6-luna") is True
