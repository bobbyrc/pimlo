import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pimlo.admin import serve


class FakeController:
    def __init__(self, run_dir: Path, frame: np.ndarray | None = None):
        self.run_dir = run_dir
        self.frame = frame
        self.commands: list[tuple[str, dict]] = []
        self.restarts = 0

    def command(self, name, **args):
        self.commands.append((name, args))

    def status(self):
        return {"frame_no": 7, "paused": False, "stream_alive": True}

    def latest_frame(self):
        return self.frame

    def restart_stream(self):
        self.restarts += 1

    def list_models(self):
        return ["m-small", "m-big"]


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
