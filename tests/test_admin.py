import io
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pimlo.admin import serve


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

    def command(self, name, **args):
        self.commands.append((name, args))

    def status(self):
        return {"frame_no": 7, "paused": False, "stream_alive": True}

    def latest_frame(self):
        return self.frame

    def restart_stream(self):
        self.restarts += 1

    def list_models(self):
        return self.models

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


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


@pytest.fixture
def make_server(run_dir):
    servers = []

    def make(ctl: FakeController):
        server = serve(ctl, "127.0.0.1", 0)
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


def test_page_and_json_gets(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    status, ctype, body = request(base + "/")
    assert status == 200 and ctype.startswith("text/html")
    assert b"Restart stream" in body and b"set_models" in body

    status, ctype, body = request(base + "/status")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body) == {"frame_no": 7, "paused": False, "stream_alive": True}

    status, ctype, body = request(base + "/models")
    assert status == 200 and json.loads(body) == ["m-small", "m-big"]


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


def test_stream_and_look_images(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert request(base + "/stream.jpg")[0] == 404
    assert request(base + "/look.png")[0] == 404

    (run_dir / "stream.jpg").write_bytes(b"\xff\xd8jpeg")
    (run_dir / "look.png").write_bytes(b"\x89PNGdata")
    assert request(base + "/stream.jpg") == (200, "image/jpeg", b"\xff\xd8jpeg")
    assert request(base + "/look.png") == (200, "image/png", b"\x89PNGdata")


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
        sock.sendall(f"POST {path} HTTP/1.1\r\nHost: x\r\n{headers}\r\n".encode())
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


def test_page_has_runs_panel(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    body = request(base + "/")[2]
    for needle in (b"<h2>Runs</h2>", b"New run", b"/runs/switch", b"/runs/rename",
                   b"/runs/archive", b"/games"):
        assert needle in body, needle


def test_say_forwards_text_and_rejects_bad_args(make_server, run_dir):
    ctl = FakeController(run_dir)
    base = make_server(ctl)
    assert post_json(base, "/command", {"name": "say", "args": {"text": "hi"}})[0] == 200
    assert ctl.commands == [("say", {"text": "hi"})]
    assert post_json(base, "/command", {"name": "say", "args": {"slow": "x"}})[0] == 400
    assert post_json(base, "/command", {"name": "say", "args": {"text": 5}})[0] == 400
    assert ctl.commands == [("say", {"text": "hi"})]


def test_chat_endpoint_tails_operator_log(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    assert json.loads(request(base + "/chat")[2]) == []  # no log yet
    rows = [{"t": 1.0, "from": "operator", "text": "a"}, {"t": 2.0, "from": "pimlo", "text": "b"},
            {"t": 3.0, "from": "operator", "text": "c"}]
    (run_dir / "operator.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    status, _, body = request(base + "/chat?n=2")
    assert status == 200 and json.loads(body) == rows[1:]
    assert request(base + "/chat?n=x")[0] == 400


def test_chat_endpoint_hides_delivered_markers(make_server, run_dir):
    base = make_server(FakeController(run_dir))
    rows = [{"t": 1.0, "from": "operator", "text": "a"}, {"t": 2.0, "from": "pimlo", "text": "b"},
            {"t": 3.0, "from": "delivered", "upto": 1.0}, {"t": 4.0, "from": "operator", "text": "c"}]
    (run_dir / "operator.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    status, _, body = request(base + "/chat?n=2")
    assert status == 200 and json.loads(body) == [rows[1], rows[3]]  # the marker takes no slot


def test_page_has_operator_chat(make_server, run_dir):
    body = request(make_server(FakeController(run_dir)) + "/")[2]
    for needle in (b"Operator chat", b'id="say"', b'maxlength="1000"', b"/chat?n=50", b"sayKey", b"pending: "):
        assert needle in body, needle
