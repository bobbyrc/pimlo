import json
import signal
import struct
import subprocess
import sys
import textwrap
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
    monkeypatch.setattr(service, "BOT_CHECK_S", 0.02)
    monkeypatch.setattr(service, "BOT_STALL_GRACE_S", 0.05)
    monkeypatch.setattr(service, "BOT_STALL_AFTER_S", 0.05)
    codes = []
    monkeypatch.setattr(service, "_EXIT", codes.append)
    stop = threading.Event()
    t = threading.Thread(target=service._watch_bot, args=(tmp_path, time.monotonic(), stop), daemon=True)
    t.start()
    for i in range(30):
        (tmp_path / "frame.bin").write_bytes(struct.pack("<Q", i) + bytes(8))
        time.sleep(0.01)
    stop.set()
    t.join(5)
    assert codes == [] and not t.is_alive()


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
