"""ModelManager: keeps the models pimlo's roles use loaded on LM Studio (owner rule: nothing else is touched)."""
import json
import threading
import time

import pytest
from lmstudio_stub import StubLMStudio

from pimlo import lmstudio
from pimlo.lmstudio import ModelManager


@pytest.fixture
def profiles(tmp_path):
    d = tmp_path / "profiles"
    d.mkdir()
    (d / "a.json").write_text('{"model": "a", "load": {"context_length": 111}}')
    (d / "b.json").write_text('{"model": "b", "load": {"context_length": 222}}')
    (d / "c.json").write_text('{"model": "c", "load": {"context_length": 333}}')
    return d


@pytest.fixture
def events():
    return []


def make(tmp_path, stub, profiles, events, *, state="state.json", **kw):
    kw.setdefault("timeout_s", 5)
    return ModelManager(stub.url, kw.pop("api_key", None), tmp_path / state,
                        on_event=lambda kind, **f: events.append((kind, f)),
                        profiles_dir=profiles, **kw)


def loads(stub):
    return [body["model"] for method, path, body in stub.requests if path == "/api/v1/models/load"]


def kinds(events):
    return [kind for kind, _ in events]


def test_startup_reconcile_loads_both_with_profile_context(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a", "b"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        assert m.reconcile(["a", "b"]) == []
        posts = [body for _, path, body in stub.requests if path == "/api/v1/models/load"]
        assert posts == [{"model": "a", "context_length": 111}, {"model": "b", "context_length": 222}]
        assert sorted(stub.loaded) == ["a", "b"]
        assert json.loads((tmp_path / "state.json").read_text()) == {"instances": ["a", "b"]}
        kind, fields = events[-1]
        assert kind == "models_loaded"
        assert fields["loaded"] == ["a", "b"] and fields["unloaded"] == []
        assert sorted((m["model"], m["by_pimlo"]) for m in fields["models"]) == [("a", True), ("b", True)]


def test_shipped_ornith_profile_is_what_pimlo_sends(tmp_path, events):
    with StubLMStudio(catalog=["ornith-1.5-35b-a3b"]) as stub:
        m = make(tmp_path, stub, None, events)  # None: the profiles shipped in src/pimlo/model_profiles/
        assert m.reconcile(["ornith-1.5-35b-a3b"]) == []
        posts = [body for _, path, body in stub.requests if path == "/api/v1/models/load"]
        assert posts == [{"model": "ornith-1.5-35b-a3b", "context_length": 16384}]


def test_switch_loads_only_the_new_model_and_unloads_pimlos_old_one(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        m.reconcile(["a", "b"])
        stub.requests.clear()
        assert m.ensure(["c", "b"]) == []
        assert loads(stub) == ["c"]
        assert m.prune(["c", "b"]) == []
        unloads = [body["instance_id"] for _, path, body in stub.requests if path == "/api/v1/models/unload"]
        assert unloads == ["a"]
        assert sorted(stub.loaded) == ["b", "c"]


def test_same_model_in_both_roles_is_loaded_once(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        make(tmp_path, stub, profiles, events).reconcile(["a", "a"])
        assert loads(stub) == ["a"]


def test_already_loaded_model_is_not_reloaded(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"], loaded={"a": ["a"]}) as stub:
        assert make(tmp_path, stub, profiles, events).ensure(["a"]) == []
        assert loads(stub) == []


def test_load_failure_falls_back_to_an_error_string(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        stub.fail_load = {"a"}
        m = make(tmp_path, stub, profiles, events)
        errors = m.ensure(["a"])
        assert len(errors) == 1 and "a" in errors[0]
        failed = [f for kind, f in events if kind == "models_load_failed"]
        assert len(failed) == 1 and failed[0]["model"] == "a"
        assert m.snapshot()["last"]["ok"] is False


def test_unknown_models_are_left_alone_unless_the_flag_is_on(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a", "x"], loaded={"x": ["x"]}) as stub:
        assert make(tmp_path, stub, profiles, events).prune(["a"]) == []
        assert not [r for r in stub.requests if r[1] == "/api/v1/models/unload"]
        assert "x" in stub.loaded
        m = make(tmp_path, stub, profiles, events, state="other.json", unload_unknown=True)
        assert m.prune(["a"]) == []
        assert "x" not in stub.loaded


def test_unreachable_server_returns_errors_and_never_raises(tmp_path, profiles, events):
    m = ModelManager("http://127.0.0.1:1", None, tmp_path / "state.json",
                     on_event=lambda kind, **f: events.append((kind, f)), profiles_dir=profiles, timeout_s=1)
    errors = m.reconcile(["a", "b"])
    assert errors and all(isinstance(e, str) for e in errors)
    failed = [f for kind, f in events if kind == "models_load_failed"]
    assert failed and failed[0]["model"] is None
    assert m.refresh() is None
    assert m.snapshot()["error"]
    assert "models_loaded" not in kinds(events)


def test_state_survives_a_restart(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        make(tmp_path, stub, profiles, events).ensure(["a"])
        assert make(tmp_path, stub, profiles, events).prune([]) == []
        assert "a" not in stub.loaded


def test_owned_ids_missing_on_the_server_are_dropped(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        make(tmp_path, stub, profiles, events).ensure(["a"])
        stub.loaded.clear()  # the server restarted
        make(tmp_path, stub, profiles, events).prune([])
        assert json.loads((tmp_path / "state.json").read_text()) == {"instances": []}


def test_models_loaded_only_when_the_set_changes(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        m.reconcile(["a"])
        events.clear()
        m.refresh()
        assert events == []
        del stub.loaded["a"]
        m.refresh()
        assert kinds(events) == ["models_loaded"]
        assert events[0][1]["models"] == []


def test_api_key_is_required_and_sent(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"], api_key="k") as stub:
        assert make(tmp_path, stub, profiles, events, api_key="k").ensure(["a"]) == []
        assert "a" in stub.loaded
        errors = make(tmp_path, stub, profiles, events, state="s2.json").prune([])
        assert errors and "401" in errors[0]


def test_snapshot_shows_loading_while_a_load_runs(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        stub.load_delay_s = 0.5
        m = make(tmp_path, stub, profiles, events)
        worker = threading.Thread(target=m.ensure, args=(["a"],))
        worker.start()
        status = None
        deadline = time.time() + 5
        while time.time() < deadline:
            loaded = m.snapshot()["loaded"]
            if loaded and loaded[0]["status"] == "loading":
                status = loaded[0]
                break
            time.sleep(0.02)
        worker.join(timeout=5)
        assert status is not None and status["model"] == "a" and status["context_length"] == 111
        assert [e["status"] for e in m.snapshot()["loaded"]] == ["loaded"]


def test_server_error_message_reaches_the_caller(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"], api_key="k") as stub:
        errors = make(tmp_path, stub, profiles, events).ensure(["a"])  # no key sent: the stub answers 401
        assert len(errors) == 1 and "401" in errors[0] and "invalid api key" in errors[0]


def test_tests_cannot_reach_a_real_host(tmp_path, profiles, events):
    m = ModelManager("http://example.invalid:1234", None, tmp_path / "state.json",
                     on_event=lambda kind, **f: events.append((kind, f)), profiles_dir=profiles, timeout_s=1)
    m.refresh()
    assert "tests may not reach" in m.snapshot()["error"]


def test_gone_owned_id_is_forgotten_on_refresh_not_only_on_prune(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        m.ensure(["a"])
        stub.loaded.clear()  # the server restarted: pimlo's "a" is gone
        m.refresh()
        assert json.loads((tmp_path / "state.json").read_text()) == {"instances": []}
        stub.loaded["a"] = ["a"]  # someone else loads "a" later, with the same instance id
        assert m.prune([]) == []
        assert "a" in stub.loaded
        assert not [r for r in stub.requests if r[1] == "/api/v1/models/unload"]
        assert json.loads((tmp_path / "state.json").read_text()) == {"instances": []}


def test_load_response_that_is_not_an_object_is_a_load_failure(tmp_path, profiles, events, monkeypatch):
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        real_call = m._call

        def odd_load(method, path, body=None, *, timeout):
            if path == "/api/v1/models/load":
                return [1, 2]  # a JSON list, not the object LM Studio sends
            return real_call(method, path, body, timeout=timeout)

        monkeypatch.setattr(m, "_call", odd_load)
        errors = m.ensure(["a"])
        assert len(errors) == 1 and "not a JSON object" in errors[0]
        assert [f["model"] for kind, f in events if kind == "models_load_failed"] == ["a"]
        assert m.snapshot()["last"]["ok"] is False


def test_unreadable_profile_is_an_error_string_in_ensure_and_snapshot(tmp_path, profiles, events, monkeypatch):
    def broken(model, profiles_dir):
        raise OSError("profile unreadable")

    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        monkeypatch.setattr("pimlo.lmstudio.load_config", broken)
        errors = m.ensure(["a"])
        assert len(errors) == 1 and "profile unreadable" in errors[0]
        m._loading = "a"  # a load in progress while the profile cannot be read
        assert m.snapshot()["loaded"][0]["context_length"] is None


def test_remote_models_are_never_loaded_or_unloaded(tmp_path, profiles, events, monkeypatch):
    monkeypatch.setattr(lmstudio, "is_remote", lambda m, d=None: m.startswith("remote/"))
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        assert m.ensure(["remote/a", "remote/b"]) == []
        assert m.prune(["remote/a"]) == []
        assert stub.requests == []  # all remote: no call at all
        assert m.ensure(["remote/a", "a"]) == []
        assert loads(stub) == ["a"]  # only the local one is loaded


def test_listed_provider_ids_are_never_loaded_or_unloaded(tmp_path, events):
    live = tmp_path / "live"
    (live / "providers").mkdir(parents=True)
    (live / "providers" / "swap.json").write_text(json.dumps({
        "label": "Swap", "base_url": "https://swap.test/v1", "secret_env": "SWAP_KEY", "auth": "basic",
        "price": {"input_per_m": 0, "output_per_m": 0}, "list_models": True}))
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, live, events)
        assert m.ensure(["swap/some-model"]) == []
        assert m.prune(["swap/some-model"]) == []
        assert stub.requests == []  # a listed provider's id is remote: no call at all
        assert m.ensure(["swap/some-model", "a"]) == []
        assert loads(stub) == ["a"]  # only the local one is loaded


def test_prune_of_nothing_still_unloads_pimlo_owned_models(tmp_path, profiles, events):
    with StubLMStudio(catalog=["a"]) as stub:
        m = make(tmp_path, stub, profiles, events)
        m.ensure(["a"])
        assert m.prune([]) == []
        assert "a" not in stub.loaded
