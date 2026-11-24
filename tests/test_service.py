import hashlib
import json
import signal
import struct
import subprocess
import sys
import textwrap
import threading
import time
import urllib.request
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo import admin, bot as botmod
from pimlo import prompts, run_settings, service
from pimlo import runs
from pimlo.emulator import rom_extensions
from pimlo.runs import RunStore, list_games
from pimlo.config import Settings
from pimlo.framebus import FrameBus
from pimlo.spend import Spend
from pimlo.platform import Platform
from pimlo.slow_brain import SlowBrain, SlowDecision


class FakeEmu:
    buttons = ("A", "B", "UP")
    platform = Platform(("A", "B", "UP"), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))
    audio_rate = 32768.0

    def step(self, pressed=frozenset()):
        pass

    def audio(self):
        return np.zeros((0, 2), np.int16)

    def frame(self):
        return np.full((144, 160, 3), 7, dtype=np.uint8)

    def read_memory(self, address, length):
        return bytes(length)

    def snapshot(self):
        return b"state"

    def restore(self, blob):
        pass


def _run(tmp_path, monkeypatch, argv):
    monkeypatch.setattr(service, "load_settings", lambda: Settings(data_dir=tmp_path))
    monkeypatch.setattr(botmod, "build_parts", lambda s, no_laya, integration_dir=None, run_dir=None: (FakeEmu(), SlowBrain(None, s), None))
    monkeypatch.setattr(SlowBrain, "take_turn",
                        lambda self, inp, esc: SlowDecision("t", [], [], [], [], "m", 0.0, None, None))
    out = {}

    def ready(svc, server):
        def probe():
            time.sleep(0.5)
            out["svc"] = svc
            url = f"http://127.0.0.1:{server.server_address[1]}/status"
            try:
                out["status"] = json.load(urllib.request.urlopen(url, timeout=5))
            except Exception as e:
                out["err"] = e
        threading.Thread(target=probe, daemon=True).start()

    # 2 game seconds, real time so the probe lands mid-run
    service.main(["--minutes", str(2 / 60), "--no-laya", "--port", "0",
                  "--run-dir", str(tmp_path / "run"), *argv], ready)
    assert "err" not in out, out.get("err")
    return out


def test_service_runs_and_serves(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, ["--no-stream"])
    assert out["status"]["stream_alive"] is False and out["status"]["stream_restarts"] == 0
    assert "frame_no" in out["status"]
    seq, frame = FrameBus(tmp_path / "run" / "frame.bin", create=False).read()
    assert seq > 0 and frame.shape == (144, 160, 3)


def test_streamer_monitor_respawns_exiting_child(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STREAMER_CMD", lambda run_dir, encoder: [sys.executable, "-c", "pass"])
    monkeypatch.setattr(service, "BACKOFF_START_S", 0.1)
    out = _run(tmp_path, monkeypatch, [])
    assert out["svc"].stream_restarts >= 1


def test_monitor_restarts_stalled_streamer(tmp_path, monkeypatch):
    # alive but never writes stream.jpg: the stall check must kill and respawn it
    monkeypatch.setattr(service, "STREAMER_CMD", lambda run_dir, encoder: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(service, "BACKOFF_START_S", 0.1)
    monkeypatch.setattr(service, "STALL_CHECK_S", 0.2)
    monkeypatch.setattr(service, "STALL_GRACE_S", 1)
    monkeypatch.setattr(service, "STALL_AFTER_S", 1)
    svc = service.Service(None, Settings(), tmp_path, "libx264")
    svc.start_monitor()
    deadline = time.monotonic() + 10
    while svc.stream_restarts < 1 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert svc.stream_restarts >= 1
    svc.stop_stream()
    assert svc._proc.poll() is not None  # no streamer child left running


def test_stream_off_stops_streamer_and_on_starts_it(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "STREAMER_CMD", lambda run_dir, encoder: [sys.executable, "-c", "import time; time.sleep(60)"])
    svc = service.Service(None, Settings(), tmp_path, "libx264")

    def wait(cond):
        deadline = time.monotonic() + 10
        while not cond() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert cond()

    svc.start_monitor()
    wait(lambda: svc._proc is not None and svc._proc.poll() is None)
    first = svc._proc
    svc.set_stream(False)
    assert (tmp_path / "stream_off").exists() and not svc.stream_on()
    wait(lambda: first.poll() is not None)
    time.sleep(0.7)
    assert svc._proc is first and svc.stream_restarts == 0  # stays off, not counted as a crash
    svc.set_stream(True)
    wait(lambda: svc._proc is not first and svc._proc.poll() is None)
    svc.stop_stream()


def test_list_models_empty_on_error(monkeypatch):
    monkeypatch.setattr(service, "remote_models", lambda: [])
    svc = service.Service(None, Settings(planner_url="http://127.0.0.1:1"), None, "libx264")
    assert svc.list_models() == []


def test_list_models_appends_remote_models_after_lmstudio_ones(monkeypatch):
    monkeypatch.setattr(service, "remote_models", lambda: ["remote/a"])
    monkeypatch.setattr(service, "_get_data", lambda url, key: [{"id": "local-x", "type": "vlm"}])
    svc = service.Service(None, Settings(planner_url="http://127.0.0.1:1"), None, "libx264")
    assert svc.list_models() == ["local-x", "remote/a"]


def test_list_models_still_lists_remote_models_when_lmstudio_is_down(monkeypatch):
    monkeypatch.setattr(service, "remote_models", lambda: ["remote/a"])
    svc = service.Service(None, Settings(planner_url="http://127.0.0.1:1"), None, "libx264")
    assert svc.list_models() == ["remote/a"]


def test_set_budget_cap_sets_saves_logs_and_returns_snapshot(tmp_path):
    bot = SimpleNamespace(spend=Spend(tmp_path / "spend.json", "r"), events=[])
    bot._event_quiet = lambda kind, **fields: bot.events.append((kind, fields))
    svc = service.Service(bot, Settings(data_dir=tmp_path), tmp_path, "libx264")
    snap = svc.set_budget_cap(3.5)
    assert snap["cap_usd"] == 3.5 and snap["day"] == bot.spend.snapshot()["day"]
    assert bot.events == [("setting", {"name": "daily_cap_usd", "value": 3.5})]
    assert json.loads((tmp_path / "spend.json").read_text())["cap_usd"] == 3.5
    with pytest.raises(ValueError):
        svc.set_budget_cap(-1)
    assert len(bot.events) == 1


def test_bot_stall_exits_with_code_3(tmp_path, monkeypatch):
    (tmp_path / "frame.bin").write_bytes(struct.pack("<Q", 7) + bytes(8))  # seq never changes
    monkeypatch.setattr(service, "BOT_CHECK_S", 0.02)
    monkeypatch.setattr(service, "BOT_STALL_GRACE_S", 0.05)
    monkeypatch.setattr(service, "BOT_STALL_AFTER_S", 0.05)
    codes = []
    monkeypatch.setattr(service, "_EXIT", codes.append)
    t = threading.Thread(target=service._watch_bot, args=(tmp_path, time.monotonic(), threading.Event()), daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive() and codes == [3]


def test_advancing_frame_seq_does_not_exit(tmp_path, monkeypatch):
    # Virtual time: each wait() is one check interval. The frame counter advances on every check, so the
    # watcher must never see a stall, however slowly the machine runs the loop.
    monkeypatch.setattr(service, "BOT_CHECK_S", 0.02)
    monkeypatch.setattr(service, "BOT_STALL_GRACE_S", 0.05)
    monkeypatch.setattr(service, "BOT_STALL_AFTER_S", 0.05)
    codes = []
    monkeypatch.setattr(service, "_EXIT", codes.append)

    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(service, "time", clock)

    class Ticks:
        """A stop event whose wait() runs one virtual interval: the bot writes a frame, then time moves on."""

        def __init__(self, n):
            self.left, self.i = n, 0

        def wait(self, timeout):
            if self.left == 0:
                return True
            self.left -= 1
            self.i += 1
            (tmp_path / "frame.bin").write_bytes(struct.pack("<Q", self.i) + bytes(8))
            clock.now += timeout
            return False

    service._watch_bot(tmp_path, clock.now - 1.0, Ticks(30))
    assert codes == []


def test_a_frozen_frame_seq_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "BOT_CHECK_S", 0.02)
    monkeypatch.setattr(service, "BOT_STALL_GRACE_S", 0.05)
    monkeypatch.setattr(service, "BOT_STALL_AFTER_S", 0.05)
    codes = []
    monkeypatch.setattr(service, "_EXIT", codes.append)

    class Clock:
        now = 100.0

        def monotonic(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(service, "time", clock)

    class Frozen:
        def wait(self, timeout):
            clock.now += timeout
            return False

    (tmp_path / "frame.bin").write_bytes(struct.pack("<Q", 1) + bytes(8))
    service._watch_bot(tmp_path, clock.now - 1.0, Frozen())
    assert codes == [3]


CHILD_IGNORES_TERM_FOR_1S = textwrap.dedent("""
    import os, signal, time
    def on_term(*_):
        time.sleep(1)
        os._exit(0)
    signal.signal(signal.SIGTERM, on_term)
    print("ready", flush=True)
    time.sleep(60)
""")


def _spawn_child():
    p = subprocess.Popen([sys.executable, "-c", CHILD_IGNORES_TERM_FOR_1S], stdout=subprocess.PIPE)
    assert p.stdout.readline().strip() == b"ready"
    return p


def test_terminate_uses_terminate_wait_constant(monkeypatch):
    assert service.TERMINATE_WAIT_S == 12
    monkeypatch.setattr(service, "TERMINATE_WAIT_S", 0.3)  # shorter than the child's 1 s: SIGKILL lands
    p = _spawn_child()
    service._terminate(p)
    assert p.returncode == -signal.SIGKILL
    monkeypatch.setattr(service, "TERMINATE_WAIT_S", 3)  # longer than 1 s: the child exits on its own
    p = _spawn_child()
    service._terminate(p)
    assert p.returncode == 0


# -- runs -----------------------------------------------------------------------------------
def _runs_env(tmp_path, monkeypatch):
    """Two integration folders: a playable Game Boy game and an unplayable SNES one."""
    (tmp_path / "roms").mkdir()
    (tmp_path / "roms" / "a.gb").write_bytes(b"rom")
    root = tmp_path / "games"
    for gid, sha in (("Foo-GameBoy", hashlib.sha1(b"rom").hexdigest()), ("Bar-Snes", "0" * 40)):
        (root / gid).mkdir(parents=True)
        (root / gid / "rom.sha").write_text(sha)
    monkeypatch.setattr(service, "_games", lambda s: list_games(s.rom_path.parent, [root]))
    monkeypatch.setattr(service, "load_settings", lambda: Settings(data_dir=tmp_path, game="Foo-GameBoy", rom_path=tmp_path / "roms" / "a.gb"))
    monkeypatch.setattr(botmod, "build_parts", lambda s, no_laya, integration_dir=None, run_dir=None: (FakeEmu(), SlowBrain(None, s), None))
    monkeypatch.setattr(SlowBrain, "take_turn",
                        lambda self, inp, esc: SlowDecision("t", [], [], [], [], "m", 0.0, None, None))


def test_service_passes_its_run_dir_to_build_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "load_settings", lambda: Settings(data_dir=tmp_path))
    run = tmp_path / "run"
    run.mkdir()
    run_settings.save(run, "emulator_service", True)
    seen = {}

    def build_parts(s, no_laya, integration_dir=None, run_dir=None):
        seen["run_dir"] = run_dir
        return FakeEmu(), SlowBrain(None, s), None
    monkeypatch.setattr(botmod, "build_parts", build_parts)
    monkeypatch.setattr(SlowBrain, "take_turn",
                        lambda self, inp, esc: SlowDecision("t", [], [], [], [], "m", 0.0, None, None))
    service.main(["--minutes", str(1 / 60), "--no-laya", "--no-stream", "--port", "0", "--run-dir", str(run)])
    assert seen["run_dir"] == run


def _main_runs(tmp_path, ready=None):
    service.main(["--minutes", str(2 / 60), "--no-laya", "--no-stream", "--port", "0"], ready)


def test_fresh_data_dir_creates_first_run(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    seen = {}
    _main_runs(tmp_path, lambda svc, server: seen.update(status=svc.status()))
    cur = RunStore(tmp_path).current()
    assert cur.name == "First run" and cur.game == "Foo-GameBoy"
    assert seen["status"]["run"] == {"id": cur.id, "name": "First run", "game": "Foo-GameBoy"}


def test_legacy_run_dir_is_migrated(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "notebook.json").write_text("{}")
    _main_runs(tmp_path)
    assert not (tmp_path / "run").exists()
    assert (RunStore(tmp_path).current().dir / "notebook.json").exists()


def test_switch_run_exits_4_and_sets_current(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    other = store.create("Foo-GameBoy", "Second")

    def ready(svc, server):
        threading.Timer(0.3, svc.switch_run, [other.id]).start()

    with pytest.raises(SystemExit) as e:
        service.main(["--no-laya", "--no-stream", "--port", "0"], ready)
    assert e.value.code == 4
    assert RunStore(tmp_path).current().id == other.id


def test_create_run_validates_game(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)

    def ready(svc, server):
        assert {g["id"]: (g["playable"], g["supported"]) for g in svc.list_games()} == {
            "Foo-GameBoy": (True, True)}
        for bad in ("Nope", "Bar-Snes"):
            with pytest.raises(ValueError):
                svc.create_run(bad, "x")
        r = svc.create_run("Foo-GameBoy", "Mine")
        assert r["name"] == "Mine" and not r["current"]
        assert {x["name"] for x in svc.list_runs()} == {"First run", "Mine"}

    _main_runs(tmp_path, ready)


def test_list_games_rescans_the_roms_folder_each_call(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    (tmp_path / "games" / "Baz-GameBoy").mkdir(parents=True)
    (tmp_path / "games" / "Baz-GameBoy" / "rom.sha").write_text(hashlib.sha1(b"baz").hexdigest())

    def ready(svc, server):
        assert [g["id"] for g in svc.list_games()] == ["Foo-GameBoy"]
        (tmp_path / "roms" / "b.gb").write_bytes(b"baz")
        assert sorted(g["id"] for g in svc.list_games()) == ["Baz-GameBoy", "Foo-GameBoy"]

    _main_runs(tmp_path, ready)


def test_unplayable_current_run_falls_back_to_newest_playable(tmp_path, monkeypatch, caplog):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    store.create("Foo-GameBoy", "Old")
    bad = store.create("Bar-Snes", "Bad")
    store.set_current(bad.id)
    newest = store.create("Foo-GameBoy", "Newest")
    _main_runs(tmp_path)
    assert store.current().id == newest.id
    assert f"run {bad.id} not playable (no matching ROM); falling back" in caplog.text


def test_run_whose_game_id_differs_only_in_case_from_a_generated_one_keeps_playing(tmp_path, monkeypatch):
    """A run made under an integration folder that was later deleted names an id the generated integration
    (named from the ROM file name) spells with other case. It must resume, and run.json is never rewritten."""
    _runs_env(tmp_path, monkeypatch)
    system = rom_extensions()[".gb"]
    (tmp_path / "roms" / "some_game_ii.gb").write_bytes(b"other rom")
    root = tmp_path / "games"
    monkeypatch.setattr(service, "_games", lambda s: list_games(s.rom_path.parent, [root, runs.generated_root()]))
    store = RunStore(tmp_path)
    old = store.create(f"SomeGameII-{system}-v0", "Old")
    store.set_current(old.id)
    store.create("Foo-GameBoy", "Newer")  # where startup would fall back if the old run's game did not resolve
    before = (old.dir / "run.json").read_bytes()
    seen = {}
    _main_runs(tmp_path, lambda svc, server: seen.update(status=svc.status()))
    assert store.current().id == old.id
    assert seen["status"]["run"]["id"] == old.id
    assert (old.dir / "run.json").read_bytes() == before
    assert (runs.generated_root() / f"SomeGameIi-{system}-v0" / "rom.sha").exists()


def test_no_playable_run_and_game_exits_2(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    store.set_current(store.create("Foo-GameBoy", "Only").id)
    (tmp_path / "roms" / "a.gb").unlink()  # the ROM disappears: nothing is playable now
    with pytest.raises(SystemExit) as e:
        _main_runs(tmp_path)
    assert e.value.code == 2


def test_missing_game_with_no_playable_run_creates_first_run_for_settings_game(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    old = store.create("Gone-GameBoy", "Old")
    store.set_current(old.id)
    _main_runs(tmp_path)
    cur = store.current()
    assert cur.name == "First run" and cur.game == "Foo-GameBoy"
    assert old.dir.exists() and len(store.list()) == 2


def test_dangling_pointer_uses_newest_run(tmp_path, monkeypatch, caplog):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    store.create("Foo-GameBoy", "A")
    newest = store.create("Foo-GameBoy", "B")
    _main_runs(tmp_path)
    assert store.current().id == newest.id
    assert f"no current run; using {newest.id}" in caplog.text
    assert len(store.list()) == 2  # no fresh "First run" was created


def test_switch_run_refuses_unplayable_game(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    bad = store.create("Bar-Snes", "Bad")
    seen = {}

    def ready(svc, server):
        with pytest.raises(ValueError, match=f"run {bad.id}: game not playable"):
            svc.switch_run(bad.id)
        seen["first"] = svc.run.id

    _main_runs(tmp_path, ready)
    assert store.current().id == seen["first"]  # the pointer was not written


def test_archive_refuses_the_run_being_played_even_if_pointer_moved(tmp_path, monkeypatch):
    _runs_env(tmp_path, monkeypatch)
    store = RunStore(tmp_path)
    other = store.create("Foo-GameBoy", "Second")

    def ready(svc, server):
        store.set_current(other.id)  # pointer moved, but this process still plays the first run
        with pytest.raises(ValueError, match="can't archive the run that is playing"):
            svc.archive_run(svc.run.id)
        assert svc.run.dir.exists()

    _main_runs(tmp_path, ready)


def test_games_search_the_folder_of_the_rom_path(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(service, "list_games", lambda roms, roots: seen.update(roms=roms) or [])
    service._games(Settings(data_dir=tmp_path / "data", rom_path=tmp_path / "elsewhere" / "x.gb"))
    assert seen["roms"] == tmp_path / "elsewhere"


class _StopAfterBot(Exception):
    pass


def test_service_passes_progress_probe_to_bot(tmp_path, monkeypatch):
    sentinel = object()
    seen = {}

    def fake_load_probe(path):
        seen["path"] = path
        return sentinel

    class RecordingBot:
        def __init__(self, *args, **kwargs):
            seen["kwargs"] = kwargs
            raise _StopAfterBot

    settings = Settings(data_dir=tmp_path)
    monkeypatch.setattr(service, "load_settings", lambda: settings)
    monkeypatch.setattr(service, "load_probe", fake_load_probe)
    monkeypatch.setattr(botmod, "find_game", lambda game_id, roms_dir: SimpleNamespace(integration_dir=tmp_path / "integ"))
    monkeypatch.setattr(botmod, "build_parts", lambda s, no_laya, integration_dir=None, run_dir=None: (FakeEmu(), SlowBrain(None, s), None))
    monkeypatch.setattr(botmod, "Bot", RecordingBot)
    with pytest.raises(_StopAfterBot):
        service.main(["--no-laya", "--no-stream", "--port", "0", "--run-dir", str(tmp_path / "run")])
    assert seen["kwargs"]["progress_probe"] is sentinel
    assert seen["path"] == botmod._integration_dir(settings, None)


class _PromptBot:
    """Stands in for Bot: _event_quiet appends to events.jsonl the way the real Bot does."""

    def __init__(self, run_dir):
        self.run_dir = run_dir

    def _event_quiet(self, kind, **fields):
        with open(self.run_dir / "events.jsonl", "a") as f:
            f.write(json.dumps({"t": 1.0, "kind": kind, **fields}) + "\n")

    def status(self):
        return {}


PLAYER_BRIEF_PLACEHOLDERS = ("buttons", "fps", "memory", "grid_px", "tap", "max_hold", "max_wait", "settle_frames",
                             "repeat_settle", "hex_digits", "hex_address", "example_button")
EDITED_BRIEF = "Edited " + " ".join("{" + p + "}" for p in PLAYER_BRIEF_PLACEHOLDERS)


def _prompt_svc(tmp_path):
    return service.Service(_PromptBot(tmp_path), Settings(data_dir=tmp_path), tmp_path, "libx264")


def _prompt_events(tmp_path):
    p = tmp_path / "events.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def test_list_prompts_shape_and_defaults(tmp_path):
    rows = _prompt_svc(tmp_path).list_prompts()
    assert len(rows) == len(prompts.REGISTRY)
    assert set(rows[0]) == {"id", "title", "description", "placeholders", "default", "text", "overridden", "error"}
    assert rows[0]["id"] == "player_brief" and rows[0]["placeholders"] == list(PLAYER_BRIEF_PLACEHOLDERS)
    assert all(r["overridden"] is False and r["text"] == r["default"] for r in rows)


def test_list_prompts_reports_broken_override_error(tmp_path):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "player_brief.txt").write_text("B {buttons} only", encoding="utf-8")
    row = next(r for r in _prompt_svc(tmp_path).list_prompts() if r["id"] == "player_brief")
    assert row["overridden"] is True and row["text"] == row["default"]
    assert "missing placeholders" in row["error"]


def test_set_prompt_writes_override_and_logs_without_text(tmp_path):
    svc = _prompt_svc(tmp_path)
    text = EDITED_BRIEF
    svc.set_prompt("player_brief", text)
    assert prompts.get_text(tmp_path, "player_brief") == text
    row = next(r for r in svc.list_prompts() if r["id"] == "player_brief")
    assert row["overridden"] is True and row["text"] == text
    assert _prompt_events(tmp_path) == [{"t": 1.0, "kind": "prompt_edit", "id": "player_brief", "action": "set"}]


def test_set_prompt_missing_placeholder_raises_and_logs_nothing(tmp_path):
    svc = _prompt_svc(tmp_path)
    with pytest.raises(ValueError, match="missing placeholders"):
        svc.set_prompt("player_brief", "no placeholders here")
    assert _prompt_events(tmp_path) == []
    assert not any(r["overridden"] for r in svc.list_prompts())


def test_reset_prompt_removes_override_and_logs_reset(tmp_path):
    svc = _prompt_svc(tmp_path)
    svc.set_prompt("player_brief", EDITED_BRIEF)
    svc.reset_prompt("player_brief")
    row = next(r for r in svc.list_prompts() if r["id"] == "player_brief")
    assert row["overridden"] is False and row["text"] == row["default"]
    assert [e["action"] for e in _prompt_events(tmp_path)] == ["set", "reset"]


def test_unknown_prompt_id_raises_and_logs_nothing(tmp_path):
    svc = _prompt_svc(tmp_path)
    with pytest.raises(ValueError):
        svc.set_prompt("nope", "text")
    with pytest.raises(ValueError):
        svc.reset_prompt("nope")
    assert _prompt_events(tmp_path) == []


# -- run settings ---------------------------------------------------------------------------

def test_run_settings_default_in_status_and_flip_is_saved_and_logged(tmp_path):
    svc = _prompt_svc(tmp_path)
    assert svc.status()["settings"] == {"memory_diffs": True, "affordances": True, "goal_staleness": True, "repeat_presses": True, "movement_summary": False, "press_outcomes": False, "button_labels_note": False, "show_removed": False, "halve_keeps_start": False, "facts_location": False, "facts_player_marker": False, "facts_entities": False, "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False, "before_after": False, "reflect": False, "thinking_escalated": False, "press_cap": False, "press_locations": False, "fixed_region": False, "screen_now": False, "emulator_service": False}
    assert svc.set_run_setting("memory_diffs", False) == {"memory_diffs": False, "affordances": True, "goal_staleness": True, "repeat_presses": True, "movement_summary": False, "press_outcomes": False, "button_labels_note": False, "show_removed": False, "halve_keeps_start": False, "facts_location": False, "facts_player_marker": False, "facts_entities": False, "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False, "before_after": False, "reflect": False, "thinking_escalated": False, "press_cap": False, "press_locations": False, "fixed_region": False, "screen_now": False, "emulator_service": False}
    assert svc.status()["settings"]["memory_diffs"] is False
    assert json.loads((tmp_path / "settings.json").read_text()) == {"memory_diffs": False, "affordances": True, "goal_staleness": True, "repeat_presses": True, "movement_summary": False, "press_outcomes": False, "button_labels_note": False, "show_removed": False, "halve_keeps_start": False, "facts_location": False, "facts_player_marker": False, "facts_entities": False, "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False, "before_after": False, "reflect": False, "thinking_escalated": False, "press_cap": False, "press_locations": False, "fixed_region": False, "screen_now": False, "emulator_service": False}
    assert _prompt_events(tmp_path) == [{"t": 1.0, "kind": "setting", "name": "memory_diffs", "value": False}]


def test_affordances_setting_flip_is_saved_and_logged(tmp_path):
    svc = _prompt_svc(tmp_path)
    assert svc.set_run_setting("affordances", False) == {"memory_diffs": True, "affordances": False, "goal_staleness": True, "repeat_presses": True, "movement_summary": False, "press_outcomes": False, "button_labels_note": False, "show_removed": False, "halve_keeps_start": False, "facts_location": False, "facts_player_marker": False, "facts_entities": False, "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False, "before_after": False, "reflect": False, "thinking_escalated": False, "press_cap": False, "press_locations": False, "fixed_region": False, "screen_now": False, "emulator_service": False}
    assert svc.status()["settings"]["affordances"] is False
    assert _prompt_events(tmp_path) == [{"t": 1.0, "kind": "setting", "name": "affordances", "value": False}]


def test_run_setting_bad_name_raises_and_logs_nothing(tmp_path):
    svc = _prompt_svc(tmp_path)
    with pytest.raises(ValueError):
        svc.set_run_setting("nope", True)
    assert _prompt_events(tmp_path) == []
    assert not (tmp_path / "settings.json").exists()


# -- LM Studio model loading ------------------------------------------------------------
from lmstudio_stub import StubLMStudio  # noqa: E402

from pimlo import lmstudio  # noqa: E402


def _main_with_models(tmp_path, monkeypatch, stub_url):
    monkeypatch.setattr(service, "load_settings",
                        lambda: Settings(data_dir=tmp_path, planner_url=stub_url, slow_model="a", escalation_model="b"))
    monkeypatch.setattr(botmod, "build_parts", lambda s, no_laya, integration_dir=None, run_dir=None: (FakeEmu(), SlowBrain(None, s), None))
    monkeypatch.setattr(SlowBrain, "take_turn",
                        lambda self, inp, esc: SlowDecision("t", [], [], [], [], "m", 0.0, None, None))
    service.main(["--minutes", str(2 / 60), "--no-laya", "--no-stream", "--port", "0",
                  "--run-dir", str(tmp_path / "run")])


def test_startup_loads_the_roles_models_before_the_first_turn(tmp_path, monkeypatch):
    with StubLMStudio(catalog=["a", "b"]) as stub:
        _main_with_models(tmp_path, monkeypatch, stub.url)
        assert sorted(stub.loaded) == ["a", "b"]
        saved = json.loads((tmp_path / "lmstudio_loaded.json").read_text())
        assert sorted(saved["instances"]) == ["a", "b"]
        events = [json.loads(line) for line in (tmp_path / "run" / "events.jsonl").read_text().splitlines()]
        assert any(e["kind"] == "models_loaded" for e in events)


class FakeBot:
    """Stands in for Bot. Records commands into the stub's request log; set_models takes effect at once."""

    def __init__(self, stub, slow="a", escalation="b", turn_for=0.0):
        self.stub, self.slow, self.escalation = stub, slow, escalation
        self.turn_for = turn_for  # seconds a turn stays in flight after set_models arrives
        self.applied_at = None
        self.events = []

    def command(self, name, **args):
        if self.stub is not None:
            self.stub.requests.append(("BOT", name, args))
        if name == "set_models":
            self.slow = args.get("slow", self.slow)
            self.escalation = args.get("escalation", self.escalation)
            self.applied_at = time.monotonic()

    def status(self):
        in_flight = self.applied_at is not None and time.monotonic() < self.applied_at + self.turn_for
        return {"slow_model": self.slow, "escalation_model": self.escalation, "turn_in_flight": in_flight}

    def _event_quiet(self, kind, **fields):
        self.events.append((kind, fields))


def _switch_svc(tmp_path, stub, bot):
    models = lmstudio.ModelManager(stub.url, None, tmp_path / "lmstudio_loaded.json",
                                   on_event=bot._event_quiet, timeout_s=5)
    return service.Service(bot, Settings(data_dir=tmp_path), tmp_path, "libx264", models=models), models


def _wait_switches(svc, n, timeout=10):
    """Wait until n model switches have finished (the worker counts each one in a finally)."""
    deadline = time.monotonic() + timeout
    while svc._switches_done < n and time.monotonic() < deadline:
        time.sleep(0.01)
    assert svc._switches_done >= n


def _posts(stub):
    """The order-relevant requests: loads, unloads and the bot's commands."""
    out = []
    for method, path, body in stub.requests:
        if method == "BOT":
            out.append(("BOT", path, body))
        elif method == "POST" and path == "/api/v1/models/load":
            out.append(("load", body["model"]))
        elif method == "POST" and path == "/api/v1/models/unload":
            out.append(("unload", body["instance_id"]))
    return out


def test_switch_loads_new_model_then_hands_over_then_unloads_old(tmp_path):
    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        bot = FakeBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        stub.requests.clear()
        svc.command("set_models", slow="c")
        _wait_switches(svc, 1)
        assert _posts(stub) == [("load", "c"), ("BOT", "set_models", {"slow": "c"}), ("unload", "a")]
        assert sorted(stub.loaded) == ["b", "c"]


def test_same_model_in_both_roles_is_not_reloaded(tmp_path):
    with StubLMStudio(catalog=["a", "b"]) as stub:
        bot = FakeBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        stub.requests.clear()
        svc.command("set_models", slow="b")
        _wait_switches(svc, 1)
        assert not [p for p in _posts(stub) if p[0] == "load"]
        assert [p for p in _posts(stub) if p[0] == "unload"] == [("unload", "a")]
        assert sorted(stub.loaded) == ["b"]


def test_load_failure_still_hands_over_and_prunes(tmp_path):
    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        stub.fail_load = {"c"}
        bot = FakeBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        stub.requests.clear()
        svc.command("set_models", slow="c")
        _wait_switches(svc, 1)
        assert ("BOT", "set_models", {"slow": "c"}) in _posts(stub)
        assert any(kind == "models_load_failed" and f["model"] == "c" for kind, f in bot.events)
        assert "a" not in stub.loaded


def test_old_model_is_unloaded_only_after_the_running_turn_ends(tmp_path):
    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        bot = FakeBot(stub, turn_for=0.5)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        svc.command("set_models", slow="c")
        deadline = time.monotonic() + 5
        while bot.applied_at is None and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.3)
        assert "a" in stub.loaded  # the turn is still in flight
        _wait_switches(svc, 1)
        assert "a" not in stub.loaded


def test_models_pimlo_did_not_load_are_left_alone(tmp_path):
    with StubLMStudio(catalog=["a", "b", "c", "x"], loaded={"x": ["x"]}) as stub:
        bot = FakeBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        svc.command("set_models", slow="c")
        _wait_switches(svc, 1)
        assert "x" in stub.loaded
        assert ("unload", "x") not in _posts(stub)


def test_without_models_set_commands_go_straight_to_the_bot(tmp_path):
    bot = FakeBot(None)
    svc = service.Service(bot, Settings(data_dir=tmp_path), tmp_path, "libx264", models=None)
    svc.command("set_models", slow="c")
    assert bot.applied_at is not None and bot.slow == "c"
    assert svc.model_state()["error"] == "model management is off"


def test_a_command_for_a_stopped_bot_is_refused(tmp_path):
    class StoppedBot(FakeBot):
        def command(self, name, **args):
            raise botmod.BotStopped("pimlo is stopping")

    svc = service.Service(StoppedBot(None), Settings(data_dir=tmp_path), tmp_path, "libx264", models=None)
    with pytest.raises(admin.Unavailable, match="stopping"):
        svc.command("pause")


def test_a_model_switch_for_a_stopping_bot_is_refused(tmp_path):
    class StoppingBot(FakeBot):
        def status(self):
            return {**super().status(), "stopping": True}

    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        bot = StoppingBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        with pytest.raises(admin.Unavailable, match="stopping"):
            svc.command("set_models", slow="c")
        assert svc._switches.empty()
        assert bot.applied_at is None


def test_quick_switches_run_one_at_a_time_in_arrival_order(tmp_path):
    with StubLMStudio(catalog=["a", "b", "c", "d"]) as stub:
        bot = FakeBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        stub.requests.clear()
        svc.command("set_models", slow="c")
        svc.command("set_models", slow="d")
        _wait_switches(svc, 2)
        assert bot.slow == "d"
        loads_in_order = [p[1] for p in _posts(stub) if p[0] == "load"]
        assert loads_in_order == ["c", "d"]
        assert [p for p in _posts(stub) if p[0] == "BOT"] == [
            ("BOT", "set_models", {"slow": "c"}), ("BOT", "set_models", {"slow": "d"})]


def test_bot_that_never_applies_the_switch_means_nothing_is_unloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "SWITCH_APPLY_WAIT_S", 0.3)

    class IgnoringBot(FakeBot):
        def command(self, name, **args):
            self.stub.requests.append(("BOT", name, args))  # recorded, but the status never changes

    with StubLMStudio(catalog=["a", "b", "c"]) as stub:
        bot = IgnoringBot(stub)
        svc, models = _switch_svc(tmp_path, stub, bot)
        models.reconcile(["a", "b"])
        svc.command("set_models", slow="c")
        _wait_switches(svc, 1)
        assert "a" in stub.loaded  # pimlo's old model is kept
        assert not [p for p in _posts(stub) if p[0] == "unload"]
        failed = [f for kind, f in bot.events if kind == "models_load_failed" and f["model"] is None]
        assert len(failed) == 1
        assert "did not apply the model switch" in failed[0]["error"] and "nothing was unloaded" in failed[0]["error"]
