"""Streamer: draws the overlay around the latest game frame and pipes it into ffmpeg.

ffmpeg (a separate program) encodes the raw pixels and pushes them to Twitch, or writes a file
for tests. If ffmpeg dies, this process logs its exit code and starts a new one after a wait.
"""

import argparse
import contextlib
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from subprocess import DEVNULL, PIPE

import numpy as np
from PIL import Image

from pimlo.audiobus import AudioBus
from pimlo.config import load_settings
from pimlo.framebus import FrameBus
from pimlo.overlay import EventFollower, OverlayState, animate, compose, render_layer, running_press

TWITCH_LOG_TARGET = "rtmp://live.twitch.tv/app/<redacted>"  # the real URL holds the stream key
BACKOFF_START, BACKOFF_MAX, HEALTHY_S = 2.0, 60.0, 300.0
POLL_EVERY_S, JPG_EVERY_S, STOP_WAIT_S, BUS_WAIT_S, PARENT_EVERY_S = 0.1, 2.0, 5.0, 30.0, 1.0
CATCHUP_MAX_S, STATS_EVERY_S = 2.0, 600.0


def _thinking_s(state: OverlayState, wall: float) -> int | None:
    """Whole seconds the panel shows as THINKING, or None when no turn is open (same formula as the panel)."""
    return None if state.thinking_since is None else int(wall - state.thinking_since)


def _marks(state: OverlayState, wall: float) -> tuple:
    """What the panel shows that moves with the clock: the THINKING seconds (also on the game tag), the shown
    decision's age, and its running press. The panel re-renders when any of them changes."""
    age = None if state.decision_start is None else int(wall - state.decision_start)
    return _thinking_s(state, wall), age, running_press(state, wall)


def ffmpeg_args(out: str, fps: int, encoder: str, audio: tuple[str, int] | None = None) -> list[str]:
    """audio=(url, rate) reads game sound as raw s16le stereo; None means a silent track."""
    if audio is None:
        audio_in = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        audio_out = []
        end = ["-shortest"]  # anullsrc never ends: stop when the video does
    else:
        url, rate = audio
        audio_in = ["-f", "s16le", "-ar", str(rate), "-ac", "2", "-i", url]
        audio_out = ["-ar", "44100"]  # Twitch-friendly output rate
        # -shortest stops ffmpeg reading this pipe for up to 10 s at start; the dropped audio
        # put sound 6.4 s ahead of video (docs/measurements/2026-11-av-sync.md)
        end = []
    args = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1920x1080", "-r", str(fps), "-i", "-",
        *audio_in,
        "-c:v", encoder,
    ]
    if encoder == "libx264":
        args += ["-preset", "veryfast"]
    args += [
        "-b:v", "4500k", "-maxrate", "4500k", "-bufsize", "9000k",
        "-g", str(fps * 2), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", *audio_out, *end, "-f", "flv", out,
    ]
    return args


class _Log:
    """Timestamped lines appended to streamer.log; the file handle also serves as ffmpeg's stderr."""

    def __init__(self, path: Path) -> None:
        self.f = open(path, "a", buffering=1)  # noqa: SIM115 - held open for the whole run

    def __call__(self, msg: str) -> None:
        self.f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")


class _AudioPipe:
    """Writes game audio to ffmpeg on its own thread: one thread writing both ffmpeg inputs can deadlock."""

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._q: queue.Queue = queue.Queue(maxsize=90)  # 3 s of chunks
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        f = open(self._fd, "wb")  # noqa: SIM115 - closed in finally
        try:
            while (chunk := self._q.get()) is not None:
                f.write(chunk)
                f.flush()
        except OSError:
            pass  # ffmpeg closed its end; the stall handling restarts it
        finally:
            # EOF tells ffmpeg the audio has ended; after a broken pipe, the flush on close fails again
            with contextlib.suppress(OSError):
                f.close()

    def put(self, data: bytes) -> bool:
        """Queue a chunk; False means the queue was full and the chunk was dropped (the caller logs it)."""
        try:
            self._q.put_nowait(data)
            return True
        except queue.Full:
            return False  # ffmpeg has stopped reading audio; the caller counts and logs the drop

    def close(self) -> None:
        try:
            self._q.put_nowait(None)
        except queue.Full:
            with contextlib.suppress(queue.Empty):  # the writer may have just drained it
                self._q.get_nowait()
            self._q.put_nowait(None)
        self._thread.join(timeout=STOP_WAIT_S)


def _reap(proc: subprocess.Popen) -> int:
    """Close ffmpeg's input so it finishes the file, wait up to 5 s, then kill it. Returns its exit code."""
    try:
        proc.stdin.close()
    except OSError:
        pass  # the pipe is already broken: ffmpeg is gone or going
    try:
        return proc.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait()


def _open_bus(run_dir: Path, log: _Log) -> FrameBus:
    path = run_dir / "frame.bin"
    deadline = time.monotonic() + BUS_WAIT_S
    while True:
        try:
            return FrameBus(path, create=False)
        except (FileNotFoundError, ValueError, OSError):
            # missing, or created but not yet full size (the writer truncates before mapping)
            if time.monotonic() >= deadline:
                log(f"no frame bus at {path} after {BUS_WAIT_S:.0f} s")
                raise SystemExit(1)
            time.sleep(0.2)


def _open_audio(run_dir: Path) -> AudioBus | None:
    path = run_dir / "audio.bin"
    if not path.exists():
        return None
    bus = AudioBus(path, create=False)
    if bus.rate == 0:  # the game has not started writing yet
        bus.close()
        return None
    return bus


class _Streamer:
    def __init__(self, args: argparse.Namespace, out: str, run_dir: Path, log: _Log) -> None:
        self.args, self.out, self.run_dir, self.log = args, out, run_dir, log
        self.abus: AudioBus | None = None
        self.proc: subprocess.Popen | None = None
        self._audio: _AudioPipe | None = None
        self._sent = 0  # video frames written to the current ffmpeg
        self.audio_dropped = 0  # audio chunks dropped over the whole run, all ffmpeg processes
        self._drop_logged = False  # the first drop per ffmpeg is logged; later ones only counted
        self.started_at = 0.0
        self.retry_at = 0.0
        self.backoff = BACKOFF_START

    def _start(self, now: float) -> None:
        self.started_at = now
        r = w = None
        audio = None
        if self.abus is not None:
            r, w = os.pipe()
            audio = (f"pipe:{r}", self.abus.rate)
        argv = ffmpeg_args(self.out, self.args.fps, self.args.encoder, audio)
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=PIPE,
                stdout=DEVNULL,
                stderr=DEVNULL if self.args.twitch else self.log.f,  # ffmpeg may echo the URL
                pass_fds=() if r is None else (r,),
            )
        except OSError as e:
            self.log(f"ffmpeg start failed: {e}")
            for fd in (r, w):
                if fd is not None:
                    os.close(fd)
            self._schedule_restart(now)
            return
        if r is not None:
            os.close(r)  # ffmpeg holds its own copy now
            self._audio, self._sent, self._drop_logged = _AudioPipe(w), 0, False
        self.log(f"ffmpeg started pid={self.proc.pid}")

    def _close_audio(self) -> None:
        if self._audio is not None:
            self._audio.close()
            self._audio = None

    def _schedule_restart(self, now: float) -> None:
        self.proc = None
        if now - self.started_at >= HEALTHY_S:
            self.backoff = BACKOFF_START  # the last run was healthy, so start the wait again
        self.retry_at = now + self.backoff
        self.backoff = min(self.backoff * 2, BACKOFF_MAX)

    def _ffmpeg_died(self, now: float) -> None:
        self._close_audio()
        code = _reap(self.proc)
        self.log(f"ffmpeg exited {code}")
        self._schedule_restart(now)

    def run(self, seconds: float | None) -> None:
        bus = _open_bus(self.run_dir, self.log)
        self.abus = _open_audio(self.run_dir)
        self.log(f"audio game rate={self.abus.rate}" if self.abus else "audio silent")
        follower = EventFollower(self.run_dir)
        target = TWITCH_LOG_TARGET if self.args.twitch else self.out
        self.log(f"start fps={self.args.fps} encoder={self.args.encoder} target={target}")
        period = 1.0 / self.args.fps
        t_end = time.monotonic() + seconds if seconds is not None else float("inf")
        # If the service is hard-killed, its finally never runs and we are re-parented (to PID 1).
        parent = os.getppid()
        state = last_key = panels = layer = None
        last_poll = last_jpg = last_parent = float("-inf")
        last_marks = None
        frames, work_s = 0, 0.0
        run_t0 = last_stats = time.monotonic()
        stats_frames = 0
        next_tick = time.monotonic()
        try:
            while time.monotonic() < t_end:
                now = time.monotonic()
                if now - last_parent >= PARENT_EVERY_S:
                    last_parent = now
                    if os.getppid() != parent:
                        self.log("parent exited; stopping")
                        raise KeyboardInterrupt  # same path as SIGTERM: finally reaps ffmpeg
                work_t0 = now
                _, frame = bus.read()

                if now - last_poll >= POLL_EVERY_S:
                    last_poll = now
                    state = follower.poll(time.time(), frame)
                    # uptime_s moves every poll, so compare it at whole seconds only
                    key = replace(state, uptime_s=float(int(state.uptime_s)))
                    marks = _marks(state, time.time())
                    if panels is None or key != last_key or marks != last_marks:
                        layer = render_layer(state, time.time())
                        panels = layer.img
                        last_key, last_marks = key, marks

                composed = np.ascontiguousarray(compose(panels, frame))
                animate(composed, layer, time.time())
                if self.proc is None and now >= self.retry_at:
                    self._start(now)
                if self.proc is not None:
                    if self.proc.poll() is not None:
                        self._ffmpeg_died(now)
                    else:
                        try:
                            self.proc.stdin.write(composed.tobytes())
                        except OSError:  # BrokenPipeError is an OSError
                            self._ffmpeg_died(now)
                        else:
                            if self._audio is not None:
                                # ffmpeg stamps audio by count, so each video frame gets exactly its share
                                rate, fps = self.abus.rate, self.args.fps
                                n = (self._sent + 1) * rate // fps - self._sent * rate // fps
                                if not self._audio.put(self.abus.read(n).tobytes()):
                                    self.audio_dropped += 1
                                    if not self._drop_logged:
                                        self.log("audio dropped: ffmpeg is not reading the audio pipe, so sound now runs ahead of video")
                                        self._drop_logged = True
                                self._sent += 1

                if now - last_jpg >= JPG_EVERY_S:
                    last_jpg = now
                    tmp = self.run_dir / "stream.jpg.tmp"
                    Image.fromarray(composed).save(tmp, "JPEG", quality=80)
                    os.replace(tmp, self.run_dir / "stream.jpg")

                frames += 1
                work_s += time.monotonic() - work_t0
                next_tick += period
                delay = next_tick - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -CATCHUP_MAX_S:
                    # ffmpeg stamps frames by count: a skipped tick makes the stream run slow and viewers rebuffer.
                    self.log(f"fell behind {-delay:.1f} s; skipping ahead")
                    next_tick = time.monotonic()
                # small overrun: no sleep, so later frames catch up to the schedule
                if now - last_stats >= STATS_EVERY_S:
                    self.log(f"stats frames={frames} fps={(frames - stats_frames) / (now - last_stats):.2f} audio_dropped={self.audio_dropped}")
                    last_stats, stats_frames = now, frames
        finally:
            if self.proc is not None:
                self._close_audio()
                code = _reap(self.proc)
                self.log(f"ffmpeg exited {code}")
            avg_ms = work_s / frames * 1000 if frames else 0.0
            elapsed = time.monotonic() - run_t0
            fps = frames / elapsed if elapsed > 0 else 0.0
            self.log(f"stopped frames={frames} avg_frame_ms={avg_ms:.2f} fps={fps:.2f} audio_dropped={self.audio_dropped}")
            bus.close()
            if self.abus is not None:
                self.abus.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pimlo.streamer")
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--fps", type=int, default=30)
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--out", help="file or URL for ffmpeg to write")
    target.add_argument("--twitch", action="store_true", help="push to Twitch with the stored key")
    ap.add_argument("--encoder", default="h264_videotoolbox", choices=["h264_videotoolbox", "libx264"])
    ap.add_argument("--seconds", type=float, default=None, help="stop after N seconds (tests)")
    args = ap.parse_args(argv)

    out = args.out
    if args.twitch:
        key = load_settings().twitch_stream_key
        if not key:
            print("no TWITCH_STREAM_KEY", file=sys.stderr)
            raise SystemExit(2)
        out = f"rtmp://live.twitch.tv/app/{key}"

    # SIGTERM raises KeyboardInterrupt in the main thread, so the cleanup in run() still runs.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    log = _Log(args.run_dir / "streamer.log")
    try:
        _Streamer(args, out, args.run_dir, log).run(args.seconds)
    except KeyboardInterrupt:
        log("stopped by signal")


if __name__ == "__main__":
    main()
