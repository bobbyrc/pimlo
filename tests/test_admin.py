import http.client
import io
import json
import shutil
import socket
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pimlo import admin
from pimlo.admin import serve
from pimlo.audiobus import AudioBus
from pimlo.framebus import FrameBus as RealFrameBus

DATA = Path(__file__).parent / "data"


class FakeController:
    def __init__(self, run_dir: Path, frame: np.ndarray | None = None, models=("m-small", "m-big")):
        self.run_dir = run_dir
        self.frame = frame
        self.models = list(models)
        self.commands: list[tuple[str, dict]] = []
        self.restarts = 0
        self.calls: list[tuple] = []
        self.fail: Exception | None = None  # raised by the run methods when set
        self.runs = [{"id": "r1", "name": "First", "game": "PokemonRed-GameBoy",
                      "created": 1.0, "current": True}]
        self.games = [{"id": "PokemonRed-GameBoy", "playable": True, "supported": True}]
        self.prompts = [{"id": "player_brief", "title": "Player brief", "description": "d",
                         "placeholders": ["buttons", "fps"], "default": "D {buttons} {fps}",
                         "text": "D {buttons} {fps}", "overridden": False}]

    def command(self, name, **args):
        self.commands.append((name, args))

    def status(self):
        return {"frame_no": 7, "paused": False, "stream_alive": True}

    def latest_frame(self):
        return self.frame

    def restart_stream(self):
        self.restarts += 1

    def set_stream(self, on):
        self.stream_calls = [*getattr(self, "stream_calls", []), on]

    def list_models(self):
        return self.models

    def model_state(self):
        return {"loaded": [{"model": "m-small", "instance_id": "m-small", "context_length": 4096,
                            "by_pimlo": True, "status": "loaded"}],
                "last": None, "error": None, "checked_t": 1.0, "unload_unknown": False}

    def _record(self, *call):
        self.calls.append(call)
        if self.fail is not None:
            raise self.fail

    def list_runs(self):
        return self.runs

    def list_games(self):
        return self.games

    def create_run(self, game, name):
        self._record("create_run", game, name)
        return {"id": "r2", "name": name, "game": game, "created": 2.0, "current": False}

    def switch_run(self, run_id):
        self._record("switch_run", run_id)

    def rename_run(self, run_id, name):
        self._record("rename_run", run_id, name)

    def archive_run(self, run_id):
        self._record("archive_run", run_id)

    def list_prompts(self):
        return self.prompts

    def set_prompt(self, prompt_id, text):
        self._record("set_prompt", prompt_id, text)

    def set_run_setting(self, name, value):
        self._record("set_run_setting", name, value)
        return {name: value}

    def set_budget_cap(self, cap_usd):
        self._record("set_budget_cap", cap_usd)
        return {"day": "2026-11-11", "today_usd": 0.0, "run_usd": 0.0, "cap_usd": cap_usd}

    def reset_prompt(self, prompt_id):
        self._record("reset_prompt", prompt_id)


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


@pytest.fixture
def static_dir(tmp_path, monkeypatch):
    d = tmp_path / "static"
    d.mkdir()
    (d / "index.html").write_bytes(b'<!doctype html><script src="/static/app.js"></script>')
    (d / "app.js").write_bytes(b"console.log('hi');")
    monkeypatch.setattr(admin, "STATIC_DIR", d)
    return d


@pytest.fixture
def make_server(run_dir):
    servers = []

    def make(ctl: FakeController, admin_hosts=()):
        server = serve(ctl, "127.0.0.1", 0, admin_hosts)
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield make
    for s in servers:
        s.shutdown()
        s.server_close()


def request(url, data=None):
    """Return (status, content_type, body bytes); HTTP errors come back as values too."""
    req = urllib.request.Request(url, data=data)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def test_page_and_json_gets(make_server, run_dir, static_dir, monkeypatch):
    from pimlo import planner_client
    monkeypatch.setattr(planner_client, "list_provider_models", lambda prov, timeout_s=5.0: [], raising=False)
    base = make_server(FakeController(run_dir))
    status, ctype, body = request(base + "/status")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body) == {"frame_no": 7, "paused": False, "stream_alive": True}

    status, ctype, body = request(base + "/models")
    assert status == 200 and [(e["id"], e["note"]) for e in json.loads(body)] == [("m-big", ""), ("m-small", "loaded")]


def test_notebook_served_raw(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/notebook")[0] == 404
    (run_dir / "notebook.json").write_text('{"goal": "x"}')
    status, ctype, body = request(base + "/notebook")
    assert status == 200 and ctype == "application/json"
    assert body == b'{"goal": "x"}'


def test_frame_png_encodes_latest_frame(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/frame.png")[0] == 503

    frame = np.zeros((4, 6, 3), dtype=np.uint8)
    frame[:, :, 0] = 255
    base = make_server(FakeController(run_dir, frame=frame))
    status, ctype, body = request(base + "/frame.png")
    assert status == 200 and ctype == "image/png"
    img = Image.open(io.BytesIO(body))
    assert img.size == (6, 4)
    assert img.convert("RGB").getpixel((0, 0)) == (255, 0, 0)


def test_stream_and_turn_images(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/stream.jpg")[0] == 404
    assert request(base + "/turn.png")[0] == 404

    (run_dir / "stream.jpg").write_bytes(b"\xff\xd8jpeg")
    (run_dir / "turn.png").write_bytes(b"\x89PNGdata")
    assert request(base + "/stream.jpg") == (200, "image/jpeg", b"\xff\xd8jpeg")
    assert request(base + "/turn.png") == (200, "image/png", b"\x89PNGdata")


def test_turn_png_falls_back_to_look_png_from_older_runs(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    (run_dir / "look.png").write_bytes(b"\x89PNGold")
    assert request(base + "/turn.png") == (200, "image/png", b"\x89PNGold")
    (run_dir / "turn.png").write_bytes(b"\x89PNGnew")
    assert request(base + "/turn.png") == (200, "image/png", b"\x89PNGnew")


def test_events_tail(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert json.loads(request(base + "/events")[2]) == []

    lines = [{"t": i, "kind": "k"} for i in range(10)]
    (run_dir / "events.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    status, ctype, body = request(base + "/events?n=3")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body) == lines[-3:]
    assert len(json.loads(request(base + "/events")[2])) == 10
    assert request(base + "/events?n=abc")[0] == 400


def test_events_from_older_runs_come_back_with_current_kinds(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    shutil.copy(DATA / "events_mixed.jsonl", run_dir / "events.jsonl")
    src = [json.loads(line) for line in (DATA / "events_mixed.jsonl").read_text().splitlines()]
    status, _, body = request(base + "/events?n=50")
    events = json.loads(body)
    assert status == 200 and len(events) == 15
    assert [e["t"] for e in events] == [e["t"] for e in src]
    kinds = {e["kind"] for e in events}
    assert kinds == {"start", "turn_start", "turn", "turn_failed", "stuck", "turn_discarded"}
    assert events[1]["model"] == "m-old"  # other fields survive the rename
    assert events[2] == {**src[2], "kind": "turn"}


def test_turn_now_and_its_old_name_both_reach_the_controller(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    assert request(base + "/command", data=json.dumps({"name": "look_now"}).encode())[0] == 200
    assert request(base + "/command", data=json.dumps({"name": "turn_now"}).encode())[0] == 200
    assert request(base + "/command", data=json.dumps({"name": "nope"}).encode())[0] == 400
    assert ctl.commands == [("turn_now", {}), ("turn_now", {})]


def test_post_command_forwards_name_and_args(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps({"name": "set_models", "args": {"slow": "m-big", "escalation": "m-small"}})
    status, _, _ = request(base + "/command", data=body.encode())
    assert status == 200
    body = json.dumps({"name": "pause", "args": {}})
    assert request(base + "/command", data=body.encode())[0] == 200
    assert ctl.commands == [
        ("set_models", {"slow": "m-big", "escalation": "m-small"}),
        ("pause", {}),
    ]


def test_restart_stream_calls_controller(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps({"name": "restart_stream"}).encode()
    assert request(base + "/command", data=body)[0] == 200
    assert ctl.restarts == 1
    assert ctl.commands == []


def test_stream_on_and_off_call_controller(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    for name in ("stream_off", "stream_on"):
        assert request(base + "/command", data=json.dumps({"name": name}).encode())[0] == 200
    assert ctl.stream_calls == [False, True]
    assert ctl.commands == []


def test_unknown_command_and_bad_body_are_400(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    for bad in [
        {"name": "explode", "args": {}},
        {"name": ["pause"]},
        {"name": "pause", "args": {"x": "1"}},
        {"name": "set_models", "args": {"slow": 3}},
    ]:
        assert request(base + "/command", data=json.dumps(bad).encode())[0] == 400, bad
    assert request(base + "/command", data=b"{not json")[0] == 400
    assert request(base + "/command", data=b"[1, 2]")[0] == 400
    assert ctl.commands == [] and ctl.restarts == 0


def test_unknown_path_is_404(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/nope")[0] == 404


def raw_post_status(base, headers: str, path: str = "/command") -> int:
    """Send only the request head (no body) and return the status code."""
    host, port = base.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as sock:
        head = "POST {} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n{}\r\n"
        sock.sendall(head.format(path, headers).encode())
        status_line = sock.makefile("rb").readline()
    return int(status_line.split()[1])


def test_bad_content_length_is_400_and_huge_is_413(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    assert raw_post_status(base, "Content-Length: -1\r\n") == 400
    assert raw_post_status(base, "Content-Length: abc\r\n") == 400
    assert raw_post_status(base, "Content-Length: 100000000\r\n") == 413
    assert ctl.commands == []


def test_set_models_rejects_unknown_id(make_server, run_dir):
    base = make_server(FakeController(run_dir, models=["a", "b"]))
    body = json.dumps({"name": "set_models", "args": {"slow": "zzz"}}).encode()
    status, _, resp = request(base + "/command", data=body)
    assert status == 400 and json.loads(resp) == {"error": "unknown model zzz"}


def test_set_models_accepts_known_id(make_server, run_dir):
    ctl = FakeController(run_dir, models=["a", "b"])
    base = make_server(ctl)
    body = json.dumps({"name": "set_models", "args": {"slow": "a"}}).encode()
    assert request(base + "/command", data=body)[0] == 200
    assert ctl.commands == [("set_models", {"slow": "a"})]


def _write_profiles(folder: Path) -> None:
    (folder / "providers").mkdir()
    (folder / "providers" / "swap.json").write_text(json.dumps({
        "label": "Swap", "base_url": "https://x/v1", "secret_env": "SWAP_AUTH", "auth": "basic",
        "price": {"input_per_m": 0, "output_per_m": 0}, "list_models": True}))
    (folder / "providers" / "paid.json").write_text(json.dumps(
        {"label": "Paid", "base_url": "https://y/v1", "secret_env": "PAID_KEY"}))
    (folder / "vendor__m.json").write_text(json.dumps(
        {"model": "vendor/m", "provider": "paid", "price": {"input_per_m": 0.1, "output_per_m": 0.5}}))
    (folder / "vendor__broken.json").write_text(json.dumps(
        {"model": "vendor/broken", "provider": "paid", "price": {"input_per_m": 1, "output_per_m": 2},
         "not_working": True}))


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    folder = tmp_path / "profiles"
    folder.mkdir()
    _write_profiles(folder)
    monkeypatch.setattr(admin.model_profiles, "PROFILE_DIR", folder)
    return folder


def test_model_catalog_groups_and_sorts(profiles):
    got = admin.model_catalog(["zeta-local", "alpha-local", "vendor/m", "vendor/broken"], {"alpha-local"},
                              {"swap": ["up-b", "up-a"]}, "host · LM Studio")
    assert got == [
        {"id": "alpha-local", "name": "alpha-local", "group": "host · LM Studio", "note": "loaded"},
        {"id": "zeta-local", "name": "zeta-local", "group": "host · LM Studio", "note": ""},
        {"id": "vendor/broken", "name": "vendor/broken", "group": "Paid",
         "note": "$1.00/$2.00 per M · not working yet"},
        {"id": "vendor/m", "name": "vendor/m", "group": "Paid", "note": "$0.10/$0.50 per M"},
        {"id": "swap/up-a", "name": "up-a", "group": "Swap", "note": "free"},
        {"id": "swap/up-b", "name": "up-b", "group": "Swap", "note": "free"},
    ]


def test_model_catalog_drops_duplicates_and_bad_values(profiles):
    got = admin.model_catalog(["a", "a", "", None, "vendor/m"], set(), {"swap": ["x", "x"]}, "L")
    assert [e["id"] for e in got] == ["a", "vendor/m", "swap/x"]


def test_model_catalog_with_broken_profile_lists_everything_as_local(profiles):
    (profiles / "broken.json").write_text("{not json")
    got = admin.model_catalog(["a", "vendor/m"], set(), {"swap": ["x"]}, "L")
    assert got == [{"id": i, "name": i, "group": "L", "note": ""} for i in ["a", "vendor/m", "swap/x"]]


def test_models_route_returns_catalog_and_skips_failed_listing(make_server, run_dir, profiles, monkeypatch):
    from pimlo import planner_client

    def fake_list(prov, timeout_s=5.0):
        if prov["id"] == "swap":
            return ["up-a"]
        raise planner_client.PlannerError("down")

    monkeypatch.setattr(planner_client, "list_provider_models", fake_list, raising=False)
    monkeypatch.setenv("PIMLO_PLANNER_URL", "http://aspen.local.example.com:1234")
    base = make_server(FakeController(run_dir, models=("m-small",)))
    status, _, body = request(base + "/models")
    assert status == 200
    assert json.loads(body) == [
        {"id": "m-small", "name": "m-small", "group": "aspen · LM Studio", "note": "loaded"},
        {"id": "swap/up-a", "name": "up-a", "group": "Swap", "note": "free"},
    ]


@pytest.mark.parametrize("url, label", [
    ("http://aspen.local.example.com:1234", "aspen · LM Studio"),
    ("http://100.64.0.1:1234", "100.64.0.1 · LM Studio"),
    ("http://[::1]:1234", "::1 · LM Studio"),
])
def test_local_label_names_the_host(monkeypatch, url, label):
    monkeypatch.delenv("PIMLO_LMSTUDIO_LABEL", raising=False)
    monkeypatch.setenv("PIMLO_PLANNER_URL", url)
    assert admin._local_label() == label


def test_local_label_uses_configured_label(monkeypatch):
    monkeypatch.setenv("PIMLO_PLANNER_URL", "http://100.64.0.1:1234")
    monkeypatch.setenv("PIMLO_LMSTUDIO_LABEL", "aspen")
    assert admin._local_label() == "aspen · LM Studio"
    monkeypatch.setenv("PIMLO_LMSTUDIO_LABEL", "   ")
    assert admin._local_label() == "100.64.0.1 · LM Studio"


def test_local_label_survives_bad_settings(monkeypatch):
    monkeypatch.setenv("PIMLO_PLANNER_TIMEOUT_S", "x")
    assert admin._local_label() == "LM Studio"


def test_set_models_accepts_listed_provider_id(make_server, run_dir, profiles):
    ctl = FakeController(run_dir, models=["a", "b"])
    base = make_server(ctl)
    body = json.dumps({"name": "set_models", "args": {"slow": "swap/anything"}}).encode()
    assert request(base + "/command", data=body)[0] == 200
    assert ctl.commands == [("set_models", {"slow": "swap/anything"})]
    body = json.dumps({"name": "set_models", "args": {"slow": "zzz"}}).encode()
    assert request(base + "/command", data=body)[0] == 400


def test_set_models_accepts_anything_when_no_models_listed(make_server, run_dir):
    ctl = FakeController(run_dir, models=[])
    base = make_server(ctl)
    body = json.dumps({"name": "set_models", "args": {"slow": "zzz"}}).encode()
    assert request(base + "/command", data=body)[0] == 200


def test_events_tail_of_large_file(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    lines = [{"t": i, "kind": "k", "pad": "x" * 20} for i in range(10_000)]
    text = "".join(json.dumps(x) + "\n" for x in lines)
    (run_dir / "events.jsonl").write_text(text)
    assert len(text) > 256 * 1024  # the tail path is actually taken
    status, _, body = request(base + "/events?n=3")
    assert status == 200 and json.loads(body) == lines[-3:]


def post_json(base, path, obj):
    return request(base + path, data=json.dumps(obj).encode())


def test_runs_and_games_get(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, ctype, body = request(base + "/runs")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body)[0]["id"] == "r1"
    assert json.loads(request(base + "/games")[2])[0]["playable"] is True


def test_create_run_switches_only_when_asked(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/runs", {"game": "G", "name": "N", "switch": False})
    assert status == 200 and json.loads(body)["run"]["id"] == "r2"
    assert ctl.calls == [("create_run", "G", "N")]
    status, _, _ = post_json(base, "/runs", {"game": "G", "name": "N", "switch": True})
    assert status == 200
    assert ctl.calls[-2:] == [("create_run", "G", "N"), ("switch_run", "r2")]


def test_run_actions_forward_arguments(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    assert post_json(base, "/runs/switch", {"id": "r1"})[0] == 200
    assert post_json(base, "/runs/rename", {"id": "r1", "name": "New"})[0] == 200
    assert post_json(base, "/runs/archive", {"id": "r1"})[0] == 200
    assert ctl.calls == [
        ("switch_run", "r1"), ("rename_run", "r1", "New"), ("archive_run", "r1"),
    ]


def test_run_errors_map_keyerror_404_and_valueerror_400(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    ctl.fail = KeyError("nope")
    status, _, body = post_json(base, "/runs/switch", {"id": "nope"})
    assert status == 404 and json.loads(body) == {"error": str(KeyError("nope"))}
    ctl.fail = ValueError("current run cannot be archived")
    status, _, body = post_json(base, "/runs/archive", {"id": "r1"})
    assert status == 400 and json.loads(body) == {"error": "current run cannot be archived"}
    ctl.fail = ValueError("bad name")
    assert post_json(base, "/runs", {"game": "G", "name": "", "switch": False})[0] == 400


def test_run_bodies_are_validated(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    bad = [
        ("/runs", {"game": "G"}),                          # no name
        ("/runs", {"game": 3, "name": "N"}),
        ("/runs", {"game": "G", "name": "N", "switch": "yes"}),
        ("/runs/switch", {}),
        ("/runs/rename", {"id": "r1"}),
        ("/runs/archive", ["r1"]),
    ]
    for path, obj in bad:
        status, _, _ = post_json(base, path, obj)
        assert status == 400, (path, obj)
    assert request(base + "/runs/switch", data=b"{not json")[0] == 400
    assert request(base + "/runs/switch", data=b"null")[0] == 400
    assert ctl.calls == []


def test_run_bodies_share_the_size_limits(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert raw_post_status(base, "Content-Length: -1\r\n", "/runs") == 400
    assert raw_post_status(base, "Content-Length: 100000000\r\n", "/runs/rename") == 413


def test_unknown_run_path_is_404(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert post_json(base, "/runs/explode", {})[0] == 404


def test_say_forwards_text_and_rejects_bad_args(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    assert post_json(base, "/command", {"name": "say", "args": {"text": "hi"}})[0] == 200
    assert ctl.commands == [("say", {"text": "hi"})]
    assert post_json(base, "/command", {"name": "say", "args": {"slow": "x"}})[0] == 400
    assert post_json(base, "/command", {"name": "say", "args": {"text": 5}})[0] == 400
    assert ctl.commands == [("say", {"text": "hi"})]


def test_command_the_controller_cannot_take_is_503_with_the_reason(make_server, run_dir):
    class Stopping(FakeController):
        def command(self, name, **args):
            raise admin.Unavailable("pimlo is stopping")

    base = make_server(Stopping(run_dir))
    status, _, body = post_json(base, "/command", {"name": "pause", "args": {}})
    assert status == 503 and json.loads(body)["error"] == "pimlo is stopping"


def test_chat_endpoint_tails_operator_log(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert json.loads(request(base + "/chat")[2]) == []  # no log yet
    rows = [{"t": 1.0, "from": "operator", "text": "a"}, {"t": 2.0, "from": "pimlo", "text": "b"},
            {"t": 3.0, "from": "operator", "text": "c"}]
    (run_dir / "operator.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    status, _, body = request(base + "/chat?n=2")
    assert status == 200
    assert json.loads(body) == [rows[1], {**rows[2], "state": "pending"}]
    assert request(base + "/chat?n=x")[0] == 400


def test_chat_endpoint_hides_delivered_markers(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    rows = [{"t": 1.0, "from": "operator", "text": "a"}, {"t": 2.0, "from": "pimlo", "text": "b"},
            {"t": 3.0, "from": "delivered", "upto": 1.0}, {"t": 4.0, "from": "operator", "text": "c"}]
    (run_dir / "operator.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    status, _, body = request(base + "/chat?n=2")
    assert status == 200
    assert json.loads(body) == [rows[1], {**rows[3], "state": "pending"}]  # the marker takes no slot


def write_jsonl(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_chat_state_pending_then_delivered(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    write_jsonl(run_dir / "operator.jsonl", [
        {"t": 1.0, "from": "operator", "text": "a"},
        {"t": 2.0, "from": "operator", "text": "b"},
        {"t": 3.0, "from": "delivered", "upto": 1.5},
        {"t": 4.0, "from": "operator", "text": "c"},
    ])
    body = json.loads(request(base + "/chat?n=10")[2])
    assert [(e["text"], e["state"]) for e in body] == [
        ("a", "delivered"), ("b", "pending"), ("c", "pending")]


def test_chat_state_gave_up_from_undeliverable(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    write_jsonl(run_dir / "operator.jsonl", [{"t": 1.0, "from": "operator", "text": "a"}])
    write_jsonl(run_dir / "events.jsonl",
                [{"t": 5.0, "kind": "operator_undeliverable", "text": "a"}])
    body = json.loads(request(base + "/chat")[2])
    assert body[0]["state"] == "gave_up"


def test_chat_state_gave_up_from_dropped(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    write_jsonl(run_dir / "operator.jsonl", [{"t": 1.0, "from": "operator", "text": "a"}])
    write_jsonl(run_dir / "events.jsonl", [{"t": 5.0, "kind": "operator_dropped", "text": "a"}])
    body = json.loads(request(base + "/chat")[2])
    assert body[0]["state"] == "gave_up"


def test_chat_state_older_undeliverable_does_not_mark(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    write_jsonl(run_dir / "operator.jsonl", [{"t": 1.0, "from": "operator", "text": "a"}])
    write_jsonl(run_dir / "events.jsonl",
                [{"t": 0.5, "kind": "operator_undeliverable", "text": "a"}])
    body = json.loads(request(base + "/chat")[2])
    assert body[0]["state"] == "pending"


def test_chat_state_only_on_operator_lines(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    write_jsonl(run_dir / "operator.jsonl", [
        {"t": 1.0, "from": "pimlo", "text": "b"},
        {"t": 2.0, "from": "operator", "text": "a"},
    ])
    body = json.loads(request(base + "/chat")[2])
    assert "state" not in body[0]
    assert body[1]["state"] == "pending"


def test_real_page_points_at_app_js(make_server, run_dir):
    index = admin.STATIC_DIR / "index.html"
    if not index.exists():
        pytest.skip("admin_static/index.html is not written yet")
    base = make_server(FakeController(run_dir))
    status, _, body = request(base + "/")
    assert status == 200 and b"/static/app.js" in body


def test_real_page_renders_run_switches_from_app_js(make_server, run_dir):
    index = admin.STATIC_DIR / "index.html"
    script = admin.STATIC_DIR / "app.js"
    base = make_server(FakeController(run_dir))
    _, _, page = request(base + "/")
    assert b'id="run-settings"' in page
    assert b"set-memory-diffs" not in page  # the switches are built by app.js, not hardcoded
    js = script.read_text(encoding="utf-8")
    assert '"memory_diffs"' in js and '"affordances"' in js
    assert '"rules_reminder"' not in js and '"goal_staleness"' in js  # deleted switches stay out of the page
    assert '"emulator_service"' in js
    for name in ("facts_location", "facts_player_marker", "facts_entities", "facts_counters",
                 "facts_dwell", "facts_names"):
        assert f'"{name}"' in js, name
    for gone in ("facts_money", "facts_badges", "facts_party", "facts_battle"):
        assert gone not in js, gone
    assert '"contradiction_marks"' not in js and '"affordance_untried_first"' not in js
    assert '"movement_summary"' in js
    assert '"forced_explore"' not in js and '"button_labels_note"' in js
    assert '"show_removed"' in js and '"halve_keeps_start"' in js
    assert "settingId(entry.name)" in js
    assert index.exists()


def test_settings_post_forwards_affordances(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/settings", {"name": "affordances", "value": False})
    assert status == 200 and json.loads(body) == {"ok": True, "settings": {"affordances": False}}
    assert ctl.calls[-1] == ("set_run_setting", "affordances", False)


def test_index_served_from_static_dir(make_server, run_dir, static_dir):
    base = make_server(FakeController(run_dir))
    status, ctype, body = request(base + "/")
    assert status == 200 and ctype == "text/html; charset=utf-8"
    assert body == (static_dir / "index.html").read_bytes()


def test_static_files_are_a_whitelist(make_server, run_dir, static_dir):
    base = make_server(FakeController(run_dir))
    status, ctype, body = request(base + "/static/app.js")
    assert status == 200 and ctype == "text/javascript; charset=utf-8"
    assert body == (static_dir / "app.js").read_bytes()
    for bad in ("/static/nope.js", "/static/../admin.py", "/static/", "/static/index.html"):
        assert request(base + bad)[0] == 404, bad


def open_feed(base):
    host, port = base.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    conn.request("GET", "/feed")
    return conn, conn.getresponse()


def read_exact(resp, n: int) -> bytes:
    data = resp.read(n)
    assert len(data) == n, "feed ended early"
    return data


def read_msg(resp) -> tuple[int, bytes]:
    kind, length = admin._MSG.unpack(read_exact(resp, admin._MSG.size))
    return kind, read_exact(resp, length)


def wait_for(resp, want: int, timeout: float = 3.0) -> bytes:
    """Read messages until one of type `want` arrives; return its payload."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        kind, payload = read_msg(resp)
        if kind == want:
            return payload
    raise AssertionError(f"no message of type {want} within {timeout}s")


def test_feed_is_503_until_frame_bus_exists(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, _, body = request(base + "/feed")
    assert status == 503 and json.loads(body) == {"error": "no feed yet"}


def test_feed_is_503_while_frame_bus_is_still_being_created(make_server, run_dir):
    # The writer creates frame.bin, then grows it; a short file must not crash the handler.
    (run_dir / "frame.bin").write_bytes(b"\0" * 16)
    base = make_server(FakeController(run_dir))
    status, _, body = request(base + "/feed")
    assert status == 503 and json.loads(body) == {"error": "no feed yet"}

    frame_bus = RealFrameBus(run_dir / "frame.bin", create=True)  # grows the file
    conn, resp = open_feed(base)
    try:
        assert resp.status == 200
    finally:
        conn.close()
        frame_bus.close()


def test_feed_streams_hello_frames_and_audio(make_server, run_dir):
    frame_bus = RealFrameBus(run_dir / "frame.bin", create=True)
    audio_bus = AudioBus(run_dir / "audio.bin", create=True, rate=32768)
    base = make_server(FakeController(run_dir))
    conn, resp = open_feed(base)
    try:
        assert resp.status == 200
        assert resp.getheader("Content-Type") == "application/octet-stream"
        assert resp.getheader("Cache-Control") == "no-store"
        kind, payload = read_msg(resp)
        assert kind == admin._HELLO and json.loads(payload) == {"rate": 32768, "channels": 2}

        frame = np.arange(4 * 6 * 3, dtype=np.uint8).reshape(4, 6, 3)
        frame_bus.write(frame)
        payload = wait_for(resp, admin._FRAME)
        assert struct.unpack("<HH", payload[:4]) == (6, 4)
        assert payload[4:] == frame.tobytes()

        samples = np.stack([np.arange(64), -np.arange(64)], axis=1).astype(np.int16)
        audio_bus.write(samples)
        got = np.zeros((0, 2), dtype=np.int16)
        end = time.monotonic() + 3
        while len(got) < 64 and time.monotonic() < end:
            chunk = np.frombuffer(wait_for(resp, admin._AUDIO), dtype="<i2").reshape(-1, 2)
            got = np.concatenate([got, chunk])
        assert np.array_equal(got[-64:], samples)
    finally:
        conn.close()
        frame_bus.close()
        audio_bus.close()


def test_feed_without_audio_file_has_rate_zero(make_server, run_dir):
    frame_bus = RealFrameBus(run_dir / "frame.bin", create=True)
    base = make_server(FakeController(run_dir))
    conn, resp = open_feed(base)
    try:
        kind, payload = read_msg(resp)
        assert kind == admin._HELLO and json.loads(payload) == {"rate": 0, "channels": 2}
        frame = np.zeros((2, 2, 3), dtype=np.uint8)
        frame_bus.write(frame)
        assert wait_for(resp, admin._FRAME)[4:] == frame.tobytes()
    finally:
        conn.close()
        frame_bus.close()


def test_feed_viewer_cap(make_server, run_dir, monkeypatch):
    monkeypatch.setattr(admin, "FEED_MAX_VIEWERS", 1)
    frame_bus = RealFrameBus(run_dir / "frame.bin", create=True)
    base = make_server(FakeController(run_dir))
    conn, resp = open_feed(base)
    try:
        assert resp.status == 200
        assert read_msg(resp)[0] == admin._HELLO
        status, _, body = request(base + "/feed")
        assert status == 503 and json.loads(body) == {"error": "too many feed viewers"}
    finally:
        conn.close()
        frame_bus.close()


def test_feed_costs_nothing_without_a_viewer(make_server, run_dir, static_dir, monkeypatch):
    counts = {"open": 0, "close": 0}

    class CountingBus(RealFrameBus):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            counts["open"] += 1

        def close(self):
            counts["close"] += 1
            super().close()

    monkeypatch.setattr(admin, "FrameBus", CountingBus)
    monkeypatch.setattr(admin, "FEED_MAX_VIEWERS", 1)
    frame_bus = RealFrameBus(run_dir / "frame.bin", create=True)  # the writer, not counted
    base = make_server(FakeController(run_dir))
    for path in ("/", "/status", "/chat"):
        request(base + path)
    assert counts == {"open": 0, "close": 0}

    conn, resp = open_feed(base)
    try:
        assert read_msg(resp)[0] == admin._HELLO
        assert counts == {"open": 1, "close": 0}
    finally:
        resp.close()
        conn.close()

    end = time.monotonic() + 3
    while counts["close"] < 1 and time.monotonic() < end:
        time.sleep(0.05)
    assert counts == {"open": 1, "close": 1}

    # the slot is released once the handler exits, so a new viewer gets in (cap is 1)
    end = time.monotonic() + 3
    while True:
        conn2, resp2 = open_feed(base)
        status = resp2.status
        resp2.close()
        conn2.close()
        if status == 200 or time.monotonic() > end:
            break
        time.sleep(0.05)
    assert status == 200
    frame_bus.close()


def test_prompts_get_returns_the_list(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, ctype, body = request(base + "/prompts")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body) == ctl.prompts


def test_last_prompt_is_404_then_the_raw_file(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/last_prompt")[0] == 404
    raw = b'{"look": 3, "text": "hi"}'
    (run_dir / "last_prompt.json").write_bytes(raw)
    assert request(base + "/last_prompt") == (200, "application/json", raw)


def test_prompt_set_forwards_id_and_text(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/prompts/set", {"id": "player_brief", "text": "new {buttons} {fps}"})
    assert status == 200 and json.loads(body) == {"ok": True}
    assert ctl.calls == [("set_prompt", "player_brief", "new {buttons} {fps}")]


def test_prompt_validation_error_is_400_with_its_message(make_server, run_dir):
    ctl = FakeController(run_dir)
    ctl.fail = ValueError("missing placeholders: {fps}")
    base = make_server(ctl)
    status, _, body = post_json(base, "/prompts/set", {"id": "player_brief", "text": "x {buttons}"})
    assert status == 400 and json.loads(body) == {"error": "missing placeholders: {fps}"}


def test_prompt_os_error_is_400_not_a_dead_connection(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    ctl.fail = PermissionError("[Errno 1] Operation not permitted: 'x'")
    status, _, body = post_json(base, "/prompts/reset", {"id": "player_brief"})
    assert status == 400
    assert json.loads(body)["error"].startswith("could not write the override:")
    ctl.fail = OSError("disk full")
    status, _, body = post_json(base, "/prompts/set", {"id": "player_brief", "text": "x {buttons} {fps}"})
    assert status == 400
    assert json.loads(body)["error"].startswith("could not write the override:")


def test_prompt_reset_forwards_id(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/prompts/reset", {"id": "player_brief"})
    assert status == 200 and json.loads(body) == {"ok": True}
    assert ctl.calls == [("reset_prompt", "player_brief")]


def test_prompt_bodies_are_validated(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    bad = [
        ("/prompts/set", {"id": "player_brief"}),
        ("/prompts/set", {"id": 1, "text": "x"}),
        ("/prompts/reset", {}),
        ("/prompts/reset", {"id": None}),
    ]
    for path, obj in bad:
        assert post_json(base, path, obj)[0] == 400, (path, obj)
    assert request(base + "/prompts/reset", data=b"{not json")[0] == 400
    assert ctl.calls == []
    assert raw_post_status(base, "Content-Length: 100000000\r\n", "/prompts/set") == 413


def test_unknown_prompt_path_is_404(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert post_json(base, "/prompts/explode", {})[0] == 404


def post_with_headers(base, path, body: bytes, headers: dict) -> tuple[int, bytes]:
    """POST raw bytes with exactly these headers; urllib adds form-urlencoded if none is given."""
    req = urllib.request.Request(base + path, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# One valid POST per endpoint family; each must be guarded the same way.
GUARDED_POSTS = [
    ("/command", {"name": "pause", "args": {}}),
    ("/runs/switch", {"id": "r1"}),
    ("/prompts/set", {"id": "player_brief", "text": "new {buttons} {fps}"}),
    ("/settings", {"name": "memory_diffs", "value": False}),
    ("/budget", {"cap_usd": 2.5}),
]


def _controller_saw_nothing(ctl: FakeController) -> bool:
    return ctl.commands == [] and ctl.calls == [] and ctl.restarts == 0


@pytest.mark.parametrize("path, obj", GUARDED_POSTS)
def test_cross_origin_post_is_403_and_never_reaches_controller(make_server, run_dir, path, obj):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps(obj).encode()
    headers = {"Content-Type": "application/json", "Origin": "http://evil.example"}
    status, resp = post_with_headers(base, path, body, headers)
    assert status == 403 and json.loads(resp) == {"error": "cross-origin request refused"}
    assert _controller_saw_nothing(ctl)


@pytest.mark.parametrize("path, obj", GUARDED_POSTS)
def test_same_origin_and_no_origin_posts_are_accepted(make_server, run_dir, path, obj):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps(obj).encode()
    same = {"Content-Type": "application/json", "Origin": base}  # e.g. http://127.0.0.1:5555
    assert post_with_headers(base, path, body, same)[0] == 200
    assert post_with_headers(base, path, body, {"Content-Type": "application/json"})[0] == 200
    assert post_json(base, path, obj)[0] == 200


@pytest.mark.parametrize("path, obj", GUARDED_POSTS)
def test_null_or_unparsable_origin_is_403(make_server, run_dir, path, obj):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps(obj).encode()
    for origin in ["null", "http://[bad", "garbage"]:
        headers = {"Content-Type": "application/json", "Origin": origin}
        assert post_with_headers(base, path, body, headers)[0] == 403, origin
    assert _controller_saw_nothing(ctl)


@pytest.mark.parametrize("path, obj", GUARDED_POSTS)
def test_non_json_content_type_is_415(make_server, run_dir, path, obj):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps(obj).encode()
    for ctype in ["text/plain", "application/x-www-form-urlencoded"]:
        status, resp = post_with_headers(base, path, body, {"Content-Type": ctype})
        assert status == 415 and json.loads(resp) == {
            "error": "Content-Type must be application/json"
        }, ctype
    assert post_with_headers(base, path, body, {})[0] == 415  # urllib's default form type
    assert _controller_saw_nothing(ctl)


@pytest.mark.parametrize("path, obj", GUARDED_POSTS)
def test_json_content_type_parameters_are_accepted(make_server, run_dir, path, obj):
    base = make_server(FakeController(run_dir))
    body = json.dumps(obj).encode()
    headers = {"Content-Type": "application/json; charset=utf-8"}
    assert post_with_headers(base, path, body, headers)[0] == 200


def test_origin_check_runs_after_404(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    headers = {"Content-Type": "application/json", "Origin": "http://evil.example"}
    assert post_with_headers(base, "/nope", b"{}", headers)[0] == 404


HOST_NAMES = {"localhost", "testbox", "testbox.local", "apple.local.example.com"}


@pytest.mark.parametrize("header", [
    "127.0.0.1", "10.0.0.5:8787", "[::1]", "[::1]:8787", "localhost", "LOCALHOST:8787",
    "localhost.", "testbox:8787", "Apple.Local.Example.COM:8787",
])
def test_host_allowed_accepts_ips_and_known_names(header):
    assert admin.host_allowed(header, frozenset(HOST_NAMES))


@pytest.mark.parametrize("header", [
    "evil.example", "evil.example:8787", "", None, "::1", "[::1", "localhost:abc",
    "1.2.3.4.5", "localhost:", "localhost..", "testbox.evil.example", "[::1]x",
])
def test_host_allowed_refuses_everything_else(header):
    assert not admin.host_allowed(header, frozenset(HOST_NAMES))


def with_host(base, method, path, host, body: bytes | None = None):
    """Send one request with an explicit Host header; return (status, body bytes)."""
    port = int(base.rsplit(":", 1)[1])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


@pytest.fixture
def testbox(monkeypatch):
    monkeypatch.setattr(admin.socket, "gethostname", lambda: "testbox")


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost", "testbox", "testbox.local",
                                  "apple.local.example.com"])
def test_listed_hosts_get_200(make_server, run_dir, testbox, name):
    base = make_server(FakeController(run_dir), admin_hosts=["apple.local.example.com"])
    port = base.rsplit(":", 1)[1]
    assert with_host(base, "GET", "/status", f"{name}:{port}")[0] == 200


def test_unlisted_host_gets_403_json_on_get(make_server, run_dir, testbox):
    base = make_server(FakeController(run_dir), admin_hosts=["apple.local.example.com"])
    port = base.rsplit(":", 1)[1]
    status, data = with_host(base, "GET", "/status", f"evil.example:{port}")
    assert status == 403 and json.loads(data) == {"error": "host not allowed"}


def test_unlisted_host_post_never_reaches_controller(make_server, run_dir, testbox):
    ctl = FakeController(run_dir)
    base = make_server(ctl, admin_hosts=["apple.local.example.com"])
    port = base.rsplit(":", 1)[1]
    body = json.dumps({"name": "pause", "args": {}}).encode()
    status, data = with_host(base, "POST", "/command", f"evil.example:{port}", body)
    assert status == 403 and json.loads(data) == {"error": "host not allowed"}
    assert _controller_saw_nothing(ctl)


def test_request_without_host_header_is_403(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    port = int(base.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(b"GET /status HTTP/1.0\r\n\r\n")
        data = b""
        while chunk := sock.recv(4096):
            data += chunk
    assert int(data.split()[1]) == 403
    assert json.loads(data.split(b"\r\n\r\n", 1)[1]) == {"error": "host not allowed"}


def raw_status(base, request: bytes) -> int:
    """Send raw request bytes over a socket; return the status code from the status line."""
    port = int(base.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(request)
        status_line = sock.makefile("rb").readline()
    return int(status_line.split()[1])


@pytest.mark.parametrize("method, path", [("HEAD", "/status"), ("OPTIONS", "/")])
def test_every_method_checks_host_before_anything_else(make_server, run_dir, testbox, method, path):
    base = make_server(FakeController(run_dir))
    port = base.rsplit(":", 1)[1]
    request = f"{method} {path} HTTP/1.1\r\nHost: evil.example:{port}\r\nConnection: close\r\n\r\n"
    assert raw_status(base, request.encode()) == 403


def test_head_with_allowed_host_is_served(make_server, run_dir, testbox):
    base = make_server(FakeController(run_dir))
    port = base.rsplit(":", 1)[1]
    # no do_HEAD exists, so the base class answers 501; the point is only that Host passes
    assert with_host(base, "HEAD", "/status", f"testbox:{port}")[0] != 403


def test_two_host_headers_are_refused(make_server, run_dir, testbox):
    base = make_server(FakeController(run_dir))
    port = base.rsplit(":", 1)[1]
    request = (f"GET /status HTTP/1.1\r\nHost: 127.0.0.1\r\nHost: evil.example\r\n"
               f"Connection: close\r\n\r\n")
    assert raw_status(base, request.encode()) == 403


def test_trailing_dot_in_configured_host_matches(make_server, run_dir, testbox):
    base = make_server(FakeController(run_dir), admin_hosts=["apple.local.example.com."])
    port = base.rsplit(":", 1)[1]
    assert with_host(base, "GET", "/status", f"apple.local.example.com:{port}")[0] == 200


@pytest.mark.parametrize("hostname", ["apple.lan", "apple.lan."])
def test_trailing_dot_in_gethostname_matches_without_adding_local(make_server, run_dir,
                                                                  monkeypatch, hostname):
    monkeypatch.setattr(admin.socket, "gethostname", lambda: hostname)
    base = make_server(FakeController(run_dir))
    port = base.rsplit(":", 1)[1]
    assert with_host(base, "GET", "/status", f"apple.lan:{port}")[0] == 200
    assert with_host(base, "GET", "/status", f"apple.lan.local:{port}")[0] == 403


def test_progress_json_is_404_then_the_exact_bytes(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/progress")[0] == 404
    raw = b'{"version": 3,  "turns": 3}\n'  # a version we do not know is served as it is
    (run_dir / "progress.json").write_bytes(raw)
    status, ctype, body = request(base + "/progress")
    assert status == 200 and ctype == "application/json" and body == raw


def test_progress_v1_live_file_is_served_as_v2(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    shutil.copy(DATA / "progress_v1_live.json", run_dir / "progress.json")
    live = json.loads((DATA / "progress_v1_live.json").read_text())
    status, ctype, body = request(base + "/progress")
    doc = json.loads(body)
    assert status == 200 and ctype == "application/json"
    assert doc["version"] == 2
    assert doc["totals"]["turns"] == live["totals"]["looks"]
    assert doc["totals"]["turn_failures"] == live["totals"]["look_failures"]
    assert b'"looks"' not in body and b'"look_failures"' not in body
    got_starter = next(m for m in doc["milestones"] if m["id"] == "got_starter")
    assert got_starter["reached"]["turns"] == 7897
    assert "looks" not in got_starter["reached"]
    assert all("turns" in a["reached"] for a in doc["areas"] if a["reached"])


def test_progress_v2_file_is_served_unchanged(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    doc = {"version": 2, "totals": {"turns": 3, "turn_failures": 1}, "milestones": []}
    (run_dir / "progress.json").write_text(json.dumps(doc))
    assert json.loads(request(base + "/progress")[2]) == doc


def test_progress_history_is_empty_when_absent(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, _, body = request(base + "/progress/history")
    assert status == 200 and json.loads(body) == []


def test_progress_history_skips_bad_lines_and_keeps_five_fields(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    rows = [{"t": 1, "wall_s": 60, "turns": 2, "milestones": 1, "areas": 1, "extra": "x"},
            {"t": 2, "wall_s": 120}]
    text = "\n".join(json.dumps(r) for r in rows) + "\n" + "not json\n" + "[1, 2]\n"
    text += '{"t": 3, "wall_s"'  # a partly written last line
    (run_dir / "progress.jsonl").write_text(text)
    status, _, body = request(base + "/progress/history")
    assert status == 200
    assert json.loads(body) == [
        {"t": 1, "wall_s": 60, "turns": 2, "milestones": 1, "areas": 1},
        {"t": 2, "wall_s": 120, "turns": None, "milestones": None, "areas": None},
    ]


def test_progress_history_upgrades_v1_lines(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    rows = [{"t": 1, "wall_s": 1, "looks": 5, "milestones": 0, "areas": 0},
            {"t": 2, "wall_s": 2, "looks": 9, "milestones": 0, "areas": 0},
            {"t": 3, "wall_s": 3, "turns": 12, "milestones": 1, "areas": 1},
            {"t": 4, "wall_s": 4, "turns": 15, "milestones": 1, "areas": 1}]
    (run_dir / "progress.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    status, _, body = request(base + "/progress/history?n=10")
    got = json.loads(body)
    assert status == 200
    assert [s["turns"] for s in got] == [5, 9, 12, 15]
    assert all("looks" not in s for s in got)


def test_progress_history_downsamples_keeping_first_and_last(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    rows = [{"t": i, "turns": i} for i in range(10)]
    (run_dir / "progress.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    status, _, body = request(base + "/progress/history?n=4")
    got = json.loads(body)
    assert status == 200 and len(got) == 4
    assert got[0]["t"] == 0 and got[-1]["t"] == 9
    assert [r["t"] for r in got] == [0, 3, 6, 9]  # round(i * 9 / 3) for i in 0..3


def test_progress_history_n_must_be_an_integer(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, _, body = request(base + "/progress/history?n=abc")
    assert status == 400 and json.loads(body) == {"error": "n must be an integer"}


def test_progress_routes_check_host(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    port = base.rsplit(":", 1)[1]
    assert with_host(base, "GET", "/progress", f"evil.example:{port}")[0] == 403
    assert with_host(base, "GET", "/progress/history", f"evil.example:{port}")[0] == 403


def test_settings_post_forwards_name_and_value(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/settings", {"name": "memory_diffs", "value": False})
    assert status == 200 and json.loads(body) == {"ok": True, "settings": {"memory_diffs": False}}
    assert ctl.calls[-1] == ("set_run_setting", "memory_diffs", False)


def test_settings_post_rejects_bad_bodies_without_calling(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    bad = [
        {"name": "nope", "value": True},
        {"name": "memory_diffs", "value": "false"},
        {"name": "memory_diffs", "value": 0},
        {"name": "memory_diffs"},
        {"value": True},
        [],
    ]
    for obj in bad:
        assert post_json(base, "/settings", obj)[0] == 400, obj
    assert ctl.calls == []


def test_settings_post_errors_map_to_400_and_500(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    ctl.fail = ValueError("x")
    status, _, body = post_json(base, "/settings", {"name": "memory_diffs", "value": True})
    assert status == 400 and json.loads(body) == {"error": "x"}
    ctl.fail = OSError("disk full")
    status, _, body = post_json(base, "/settings", {"name": "memory_diffs", "value": True})
    assert status == 500
    assert "could not save the setting" in json.loads(body)["error"]


@pytest.mark.parametrize("headers, status", [
    ({"Content-Type": "text/plain"}, 415),
    ({"Content-Type": "application/json", "Origin": "http://evil.example"}, 403),
])
def test_settings_post_is_guarded(make_server, run_dir, headers, status):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = json.dumps({"name": "memory_diffs", "value": False}).encode()
    assert post_with_headers(base, "/settings", body, headers)[0] == status
    assert ctl.calls == []


def test_settings_post_bad_host_is_403(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    port = base.rsplit(":", 1)[1]
    body = json.dumps({"name": "memory_diffs", "value": False}).encode()
    status, _ = with_host(base, "POST", "/settings", f"evil.example:{port}", body)
    assert status == 403
    assert ctl.calls == []


def test_loaded_models_route_returns_the_model_state(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, _, resp = request(base + "/models/loaded")
    state = json.loads(resp)
    assert status == 200 and state["loaded"][0]["model"] == "m-small" and state["unload_unknown"] is False


def test_real_page_has_workspace_pages_and_keeps_every_control():
    page = (admin.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (admin.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    KEPT = [  # every id of the page before the workspace redesign, except the old tab card "bench"
        "btn-menu", "btn-mute", "btn-pause", "btn-turn", "chat", "chat-count", "chat-input",
        "chat-msgs", "chat-newer", "chat-queued", "chat-send", "ev-list", "feed", "feed-air",
        "feed-canvas", "feed-live", "feed-meta", "feed-overlay", "feed-overlay-text", "games-empty",
        "games-help", "lt-body", "lt-copy-system", "lt-copy-user", "lt-empty", "lt-img", "lt-model",
        "lt-sys", "lt-system", "lt-system-len", "lt-time", "lt-user", "lt-user-blk", "lt-user-len",
        "main", "menu", "menu-reset", "menu-restart", "menu-turn", "model-esc", "model-esc-badge",
        "model-esc-why", "model-slow", "model-slow-badge", "model-slow-why", "models", "models-apply",
        "models-error", "models-error-text", "models-meta", "models-refresh", "models-revert", "nb-body",
        "nb-count", "newrun", "p-events", "p-notebook", "p-prompts", "p-runs", "pe-broken",
        "pe-broken-text", "pe-compare", "pe-desc", "pe-diff-default", "pe-diff-edit", "pe-error",
        "pe-error-text", "pe-mode-compare", "pe-mode-edit", "pe-phs", "pe-reset", "pe-save", "pe-text",
        "pe-title", "pg-age", "pg-body", "pg-count", "pill-fails", "pill-state", "pill-stream",
        "pill-turn", "pill-uptime", "progress", "prompt-editor", "prompt-list", "prompts-broken",
        "prompts-count", "rescan", "rgame", "rname", "rswitch", "run-game", "run-name", "run-settings",
        "runs-body", "src-air", "src-game", "stage", "toasts", "turn", "turn-age", "turn-body",
        "turn-flight", "turn-latency", "turn-model", "vol", "vol-label",
    ]
    for i in KEPT:
        assert f'id="{i}"' in page, i
    assert 'id="bench"' not in page
    for name in ("live", "notebook", "experiment", "runs", "prompts", "events", "steer", "progress"):
        assert f'href="#/{name}" data-tab="{name}"' in page, name
    for i in ("subnav", "tabbar", "more-menu", "tab-more", "tab-queued", "runchip", "pmini", "pmini-meta",
              "pmini-stats", "trail", "trail-foot", "turn-count", "models-loaded", "models-dirty", "x-run",
              "x-on", "x-changed", "x-count", "p-live", "p-experiment", "p-progress"):
        assert f'id="{i}"' in page, i
    assert "Sound starts muted" in page  # owner ruling: the sound hint stays
    assert js.count("review: true") == 13  # emulator_service, goal_staleness, movement_summary, fixed_region, press_outcomes, press_locations, thinking, thinking_escalated, press_cap, button_labels_note, before_after, reflect, screen_now
    assert '"awaiting review"' in js


def test_budget_post_forwards_cap_and_returns_spend(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    status, _, body = post_json(base, "/budget", {"cap_usd": 2.5})
    assert status == 200
    assert json.loads(body) == {"ok": True, "spend": {"day": "2026-11-11", "today_usd": 0.0,
                                                      "run_usd": 0.0, "cap_usd": 2.5}}
    assert ctl.calls[-1] == ("set_budget_cap", 2.5)


def test_budget_post_rejects_bad_caps_without_calling(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    for obj in [{"cap_usd": True}, {"cap_usd": "3"}, {"cap_usd": -1}, {"cap_usd": 10001},
                {"cap_usd": None}, {}, [], {"cap_usd": float("nan")}]:
        status, _, body = post_json(base, "/budget", obj)
        assert status == 400 and "cap_usd must be a number from 0 to 10000" in json.loads(body)["error"], obj
    assert ctl.calls == []


def test_budget_post_errors_map_to_400_and_500(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    ctl.fail = ValueError("bad cap")
    status, _, body = post_json(base, "/budget", {"cap_usd": 1})
    assert status == 400 and json.loads(body) == {"error": "bad cap"}
    ctl.fail = OSError("disk full")
    status, _, body = post_json(base, "/budget", {"cap_usd": 1})
    assert status == 500
    assert "could not save the cap" in json.loads(body)["error"]


def test_budget_post_huge_integer_is_400_without_calling(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    body = b'{"cap_usd": 1' + b'0' * 400 + b'}'
    status, raw = post_with_headers(base, "/budget", body, {"Content-Type": "application/json"})
    assert status == 400
    assert "cap_usd must be a number from 0 to 10000" in json.loads(raw)["error"]
    assert ctl.calls == []


def test_app_js_run_switch_defaults_match_run_settings():
    import re
    from pimlo.run_settings import DEFAULTS
    js = (admin.STATIC_DIR / "app.js").read_text(encoding="utf-8")
    found = dict((name, d == "true") for name, d in re.findall(
        r'name: "(\w+)", group: "\w+", label: "[^"]*", def: (true|false)', js))
    assert found == DEFAULTS
    for name in ("thinking_escalated", "press_locations", "fixed_region", "press_cap"):
        assert found[name] is False
