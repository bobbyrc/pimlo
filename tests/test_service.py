import json
import sys
import threading
import time
import urllib.request

import numpy as np

from pimlo import bot as botmod
from pimlo import service
from pimlo.config import Settings
from pimlo.framebus import FrameBus
from pimlo.slow_brain import SlowBrain, SlowDecision


class FakeEmu:
    buttons = ("A", "B", "UP")

    def step(self, pressed=frozenset()):
        pass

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
    monkeypatch.setattr(botmod, "build_parts", lambda s, no_laya: (FakeEmu(), SlowBrain(None, s), None))
    monkeypatch.setattr(SlowBrain, "look",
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


def test_list_models_empty_on_error():
    svc = service.Service(None, Settings(planner_url="http://127.0.0.1:1"), None, "libx264")
    assert svc.list_models() == []
