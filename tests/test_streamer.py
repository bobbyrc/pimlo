import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from subprocess import DEVNULL, PIPE

import numpy as np
import pytest
from PIL import Image

from pimlo import streamer
from pimlo.audiobus import AudioBus
from pimlo.config import Settings
from pimlo.framebus import FrameBus
from pimlo.overlay import OverlayState
from pimlo.streamer import ffmpeg_args, main

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")


def test_ffmpeg_args_h264_videotoolbox_is_exact():
    assert ffmpeg_args("rtmp://x/y", 30, "h264_videotoolbox") == [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", "1920x1080", "-r", "30", "-i", "-",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-c:v", "h264_videotoolbox",
        "-b:v", "4500k", "-maxrate", "4500k", "-bufsize", "9000k", "-g", "60", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-f", "flv", "rtmp://x/y",
    ]


def test_ffmpeg_args_libx264_adds_preset_after_encoder():
    args = ffmpeg_args("out.flv", 30, "libx264")
    i = args.index("libx264")
    assert args[i - 1] == "-c:v"
    assert args[i + 1 : i + 3] == ["-preset", "veryfast"]
    assert args[-1] == "out.flv"


def test_ffmpeg_args_game_audio_is_exact():
    assert ffmpeg_args("rtmp://x/y", 30, "h264_videotoolbox", ("pipe:5", 32768)) == [
        "ffmpeg", "-hide_banner", "-loglevel", "warning", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", "1920x1080", "-r", "30", "-i", "-",
        "-f", "s16le", "-ar", "32768", "-ac", "2", "-i", "pipe:5", "-c:v", "h264_videotoolbox",
        "-b:v", "4500k", "-maxrate", "4500k", "-bufsize", "9000k", "-g", "60", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-f", "flv", "rtmp://x/y",
    ]


def test_shortest_only_with_the_silent_track():
    assert "-shortest" in ffmpeg_args("o.flv", 30, "libx264")
    assert "-shortest" not in ffmpeg_args("o.flv", 30, "libx264", ("pipe:5", 32768))


def test_twitch_without_key_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(streamer, "load_settings", lambda: Settings(twitch_stream_key=None))
    with pytest.raises(SystemExit) as exc:
        main(["--run-dir", str(tmp_path), "--twitch"])
    assert exc.value.code == 2
    assert "no TWITCH_STREAM_KEY" in capsys.readouterr().err


def _start_feed(run_dir):
    """Write a moving 144x160 test frame to run_dir/frame.bin at 30 fps, on a background thread."""
    bus = FrameBus(run_dir / "frame.bin", create=True)
    stop = threading.Event()

    def loop():
        i = 0
        while not stop.is_set():
            i += 1
            bus.write(np.full((144, 160, 3), i % 256, dtype=np.uint8))
            time.sleep(1 / 30)

    feeder = threading.Thread(target=loop, daemon=True)
    feeder.start()
    return bus, stop, feeder


def _start_tone(run_dir, rate=32768, hz=440.0, chunk=549):
    """Write a 440 Hz stereo tone to run_dir/audio.bin in real time, on a background thread."""
    bus = AudioBus(run_dir / "audio.bin", create=True, rate=rate)
    stop = threading.Event()

    def loop():
        t = 0
        while not stop.is_set():
            idx = np.arange(t, t + chunk)  # sample index keeps the phase continuous across chunks
            tone = (8000 * np.sin(2 * np.pi * hz * idx / rate)).astype(np.int16)
            bus.write(np.column_stack([tone, tone]))
            t += chunk
            time.sleep(1 / 59.7275)

    feeder = threading.Thread(target=loop, daemon=True)
    feeder.start()
    return bus, stop, feeder


def _cli(run_dir, out, seconds):
    return [
        sys.executable, "-m", "pimlo.streamer", "--run-dir", str(run_dir), "--fps", "30",
        "--out", str(out), "--encoder", "libx264", "--seconds", str(seconds),
    ]


def _wait_log(path, pattern, count=1, timeout=15.0):
    deadline = time.monotonic() + timeout
    while True:
        text = path.read_text() if path.exists() else ""
        found = re.findall(pattern, text)
        if len(found) >= count:
            return found
        if time.monotonic() > deadline:
            raise AssertionError(f"{pattern!r} seen {len(found)} times in streamer.log:\n{text}")
        time.sleep(0.05)


@needs_ffmpeg
def test_three_second_file_run_is_playable(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "tmp" / "out.flv"
    out.parent.mkdir()
    (run / "events.jsonl").write_text(json.dumps({"t": time.time(), "kind": "start"}) + "\n")
    bus, stop, feeder = _start_feed(run)
    try:
        proc = subprocess.run(_cli(run, out, 3), capture_output=True, text=True, timeout=60, check=False)
    finally:
        stop.set()
        feeder.join()
        bus.close()
    assert proc.returncode == 0, proc.stderr

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(out)],
        capture_output=True, text=True, check=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    video = [s for s in streams if s["codec_type"] == "video"]
    assert video and (video[0]["width"], video[0]["height"]) == (1920, 1080)
    assert any(s["codec_type"] == "audio" for s in streams)

    jpg = (run / "stream.jpg").read_bytes()
    assert jpg[:2] == b"\xff\xd8"  # JPEG start-of-image marker

    avg_ms = float(_wait_log(run / "streamer.log", r"avg_frame_ms=([\d.]+)")[-1])
    print(f"\nmeasured avg frame-loop time at 30 fps: {avg_ms:.2f} ms")


def test_audio_pipe_survives_a_dead_ffmpeg(monkeypatch):
    # ffmpeg died: the read end is gone, so writes and the final flush both fail with EPIPE
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args))
    r, w = os.pipe()
    os.close(r)
    pipe = streamer._AudioPipe(w)
    pipe.put(b"\x00" * 4096)
    pipe.close()
    pipe._thread.join(timeout=5)
    assert not pipe._thread.is_alive()
    assert errors == []


@needs_ffmpeg
def test_game_audio_run_is_audible_and_locked_to_video(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "tmp" / "out.flv"
    out.parent.mkdir()
    (run / "events.jsonl").write_text(json.dumps({"t": time.time(), "kind": "start"}) + "\n")
    bus, stop, feeder = _start_feed(run)
    tone, tone_stop, tone_feeder = _start_tone(run)
    try:
        proc = subprocess.run(_cli(run, out, 3), capture_output=True, text=True, timeout=60, check=False)
    finally:
        stop.set()
        feeder.join()
        bus.close()
        tone_stop.set()
        tone_feeder.join()
        tone.close()
    assert proc.returncode == 0, proc.stderr
    assert "audio game rate=32768" in (run / "streamer.log").read_text()

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate",
         "-of", "json", str(out)],
        capture_output=True, text=True, check=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    assert audio and audio[0]["sample_rate"] == "44100"

    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(out), "-f", "s16le", "-ac", "1", "-ar", "44100", "-"],
        capture_output=True, check=True,
    ).stdout
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    rms = float(np.sqrt(np.mean(samples[44100:88200] ** 2)))  # 1.0 s to 2.0 s
    print(f"\nmeasured game-audio RMS 1.0-2.0 s: {rms:.0f} (silence is ~0)")
    assert rms > 2000

    audio_s = len(samples) / 44100
    frames = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    video_s = int(frames) / 30
    print(f"measured audio {audio_s:.3f} s vs video {video_s:.3f} s (diff {abs(audio_s - video_s):.3f} s)")
    assert abs(audio_s - video_s) < 0.25


class _VirtualTime:
    """Stands in for the `time` module inside streamer: monotonic() only moves when sleep() or a test advances
    it, so a run's frame count depends on the schedule it keeps, not on how busy the machine is."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += max(s, 0.0)

    def advance(self, s):
        self.now += s

    time = staticmethod(time.time)  # wall time only feeds the overlay's labels


@needs_ffmpeg
def test_slow_frames_do_not_slow_the_stream(tmp_path, monkeypatch):
    # ffmpeg stamps frames by count, so a 3 s run must deliver ~90 frames or viewers see slow motion.
    # The loop's clock is virtual: a slow frame costs 45 ms of it, a sleep moves it by exactly the sleep.
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "out.flv"
    (run / "events.jsonl").write_text(json.dumps({"t": time.time(), "kind": "start"}) + "\n")
    clock = _VirtualTime()
    monkeypatch.setattr(streamer, "time", clock)
    real_compose = streamer.compose
    calls = 0

    def slow_compose(panels, frame):
        nonlocal calls
        calls += 1
        if calls % 5 == 0:
            clock.advance(0.045)  # one frame in five overruns its 33 ms slot
        return real_compose(panels, frame)

    monkeypatch.setattr(streamer, "compose", slow_compose)
    bus, stop, feeder = _start_feed(run)
    try:
        main(["--run-dir", str(run), "--fps", "30", "--out", str(out), "--encoder", "libx264", "--seconds", "3"])
    finally:
        stop.set()
        feeder.join()
        bus.close()
    frames = int(re.findall(r"stopped frames=(\d+)", (run / "streamer.log").read_text())[-1])
    assert frames >= 85, f"delivered {frames} frames in 3 s; 30 fps needs ~90"


def test_audio_pipe_put_reports_a_dropped_chunk():
    r, w = os.pipe()  # nobody reads r, so the writer blocks and the queue fills
    pipe = streamer._AudioPipe(w)
    results = [pipe.put(b"\x00" * 4096) for _ in range(400)]
    assert results[0] is True
    assert False in results
    os.close(r)  # the writer's blocked write now fails with EPIPE and the thread exits
    pipe.close()
    pipe._thread.join(timeout=5)
    assert not pipe._thread.is_alive()


@needs_ffmpeg
def test_dropped_audio_is_logged_once_and_counted(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "tmp" / "out.flv"
    out.parent.mkdir()
    (run / "events.jsonl").write_text(json.dumps({"t": time.time(), "kind": "start"}) + "\n")
    real_put = streamer._AudioPipe.put  # still queue the audio so ffmpeg keeps reading; report every put as dropped
    monkeypatch.setattr(streamer._AudioPipe, "put", lambda self, data: (real_put(self, data), False)[1])
    bus, stop, feeder = _start_feed(run)
    tone, tone_stop, tone_feeder = _start_tone(run)
    try:
        main(["--run-dir", str(run), "--out", str(out), "--seconds", "2", "--encoder", "libx264"])
    finally:
        stop.set()
        feeder.join()
        bus.close()
        tone_stop.set()
        tone_feeder.join()
        tone.close()
    text = (run / "streamer.log").read_text()
    assert text.count("audio dropped: ffmpeg is not reading the audio pipe") == 1
    dropped = int(re.findall(r"stopped frames=.* audio_dropped=(\d+)", text)[-1])
    assert dropped > 0


@needs_ffmpeg
def test_game_audio_is_not_dropped_at_ffmpeg_start(tmp_path):
    # with -shortest, ffmpeg stops reading audio and chunks are dropped from ~3.7 s in; an 8 s run saw 130 drops
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "tmp" / "out.flv"
    out.parent.mkdir()
    (run / "events.jsonl").write_text(json.dumps({"t": time.time(), "kind": "start"}) + "\n")
    bus, stop, feeder = _start_feed(run)
    tone, tone_stop, tone_feeder = _start_tone(run)
    try:
        proc = subprocess.run(_cli(run, out, 8), capture_output=True, text=True, timeout=60, check=False)
    finally:
        stop.set()
        feeder.join()
        bus.close()
        tone_stop.set()
        tone_feeder.join()
        tone.close()
    assert proc.returncode == 0, proc.stderr
    text = (run / "streamer.log").read_text()
    assert re.findall(r"stopped frames=.* audio_dropped=(\d+)", text)[-1] == "0"


PARENT_CODE = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-m', 'pimlo.streamer', '--run-dir', sys.argv[1],"
    " '--fps', '30', '--out', sys.argv[2], '--encoder', 'libx264'],"
    " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


def _alive(pid):
    stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return bool(stat.strip()) and not stat.strip().startswith("Z")  # a zombie has exited


def _kill_quietly(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


@needs_ffmpeg
def test_streamer_exits_when_parent_is_killed(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "out.flv"
    log = run / "streamer.log"
    bus, stop, feeder = _start_feed(run)
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT_CODE, str(run), str(out)], stdout=PIPE, stderr=DEVNULL, text=True
    )
    streamer_pid = None
    try:
        streamer_pid = int(parent.stdout.readline())
        _wait_log(log, r"ffmpeg started pid=\d+")
        parent.kill()  # SIGKILL: the parent gets no chance to clean up
        parent.wait(timeout=5)
        deadline = time.monotonic() + 10
        while _alive(streamer_pid):
            assert time.monotonic() < deadline, f"streamer {streamer_pid} still running 10 s after parent kill"
            time.sleep(0.1)
        assert "parent exited" in log.read_text()
    finally:
        stop.set()
        feeder.join()
        bus.close()
        if parent.poll() is None:
            parent.kill()
        if streamer_pid is not None:
            _kill_quietly(streamer_pid)
        for ffmpeg_pid in re.findall(r"ffmpeg started pid=(\d+)", log.read_text() if log.exists() else ""):
            _kill_quietly(int(ffmpeg_pid))


@needs_ffmpeg
def test_killed_ffmpeg_is_restarted(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "out.flv"
    log = run / "streamer.log"
    bus, stop, feeder = _start_feed(run)
    proc = subprocess.Popen(_cli(run, out, 6), stdout=DEVNULL, stderr=PIPE, text=True)
    try:
        pid = int(_wait_log(log, r"ffmpeg started pid=(\d+)")[0])
        os.kill(pid, signal.SIGKILL)
        _wait_log(log, r"ffmpeg exited -9")
        # ffmpeg refuses to overwrite an existing file without -y, which the fixed args omit
        out.unlink(missing_ok=True)
        _wait_log(log, r"ffmpeg started pid=\d+", count=2)
        _, err = proc.communicate(timeout=30)
    finally:
        stop.set()
        feeder.join()
        bus.close()
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    assert out.stat().st_size > 0
    assert len(re.findall(r"ffmpeg started pid=\d+", log.read_text())) == 2


@needs_ffmpeg
def test_overlay_run_writes_stream_jpg_and_never_touches_progress(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    out = tmp_path / "out.flv"
    now = time.time()
    (run / "events.jsonl").write_text(
        json.dumps({"t": now - 1, "kind": "start"}) + "\n"
        + json.dumps({"t": now, "kind": "turn", "thought": "Heading left.", "buttons": ["UP", "A"],
                      "expect": "a door", "goal": "Find the way out"}) + "\n")
    doc = {"version": 2, "updated": now, "totals": {"wall_s": 3600.5, "turns": 120, "presses": 900},
           "display": [{"key": "location", "label": "Location", "value": "Town (5, 6)"}],
           "milestones": [{"id": "m1", "label": "Did a thing", "kind": "story",
                           "reached": {"t": now - 100, "wall_s": 1200.0, "emulated_s": 1190.0,
                                       "turns": 40, "presses": 300}}]}
    progress = run / "progress.json"
    progress.write_text(json.dumps(doc))
    before = (progress.read_bytes(), progress.stat().st_mtime_ns)
    bus, stop, feeder = _start_feed(run)
    try:
        proc = subprocess.run(_cli(run, out, 3), capture_output=True, text=True, timeout=60, check=False)
    finally:
        stop.set()
        feeder.join()
        bus.close()
    assert proc.returncode == 0, proc.stderr
    assert Image.open(run / "stream.jpg").size == (1920, 1080)
    assert (progress.read_bytes(), progress.stat().st_mtime_ns) == before


def test_poll_every_tenth_of_a_second_or_faster():
    assert streamer.POLL_EVERY_S <= 0.1


def test_thinking_seconds_none_without_a_turn_and_whole_seconds_with_one():
    assert streamer._thinking_s(OverlayState(), 100.0) is None
    assert streamer._thinking_s(OverlayState(thinking_since=90.0), 100.0) == 10
    assert streamer._thinking_s(OverlayState(thinking_since=99.6), 100.0) == 0


def test_marks_move_with_the_running_press_and_the_decision_age():
    from pimlo.streamer import _marks
    s = OverlayState(decision_start=100.0, press_t0=101.0, press_frames=(30, 30), fps=60.0)
    assert _marks(s, 101.1) == (None, 1, 0)
    assert _marks(s, 101.6) == (None, 1, 1)
    assert _marks(s, 102.5) == (None, 2, 2)
    assert _marks(OverlayState(), 5.0) == (None, None, None)
