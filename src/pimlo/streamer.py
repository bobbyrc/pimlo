"""Streamer: draws the cockpit overlay around the latest game frame and pipes it into ffmpeg.

ffmpeg (a separate program) encodes the raw pixels and pushes them to Twitch, or writes a file
for tests. If ffmpeg dies, this process logs its exit code and starts a new one after a wait.
"""

import argparse
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from subprocess import DEVNULL, PIPE

import numpy as np
from PIL import Image

from pimlo.config import load_settings
from pimlo.framebus import FrameBus
from pimlo.overlay import EventFollower, compose, render_panels

TWITCH_LOG_TARGET = "rtmp://live.twitch.tv/app/<redacted>"  # the real URL holds the stream key
BACKOFF_START, BACKOFF_MAX, HEALTHY_S = 2.0, 60.0, 300.0
POLL_EVERY_S, JPG_EVERY_S, STOP_WAIT_S, BUS_WAIT_S, PARENT_EVERY_S = 0.5, 2.0, 5.0, 30.0, 1.0
CATCHUP_MAX_S, STATS_EVERY_S = 2.0, 600.0


def ffmpeg_args(out: str, fps: int, encoder: str) -> list[str]:
    args = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1920x1080", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-c:v", encoder,
    ]
    if encoder == "libx264":
        args += ["-preset", "veryfast"]
    args += [
        "-b:v", "4500k", "-maxrate", "4500k", "-bufsize", "9000k",
        "-g", str(fps * 2), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-f", "flv", out,
    ]
    return args


class _Log:
    """Timestamped lines appended to streamer.log; the file handle also serves as ffmpeg's stderr."""

    def __init__(self, path: Path) -> None:
        self.f = open(path, "a", buffering=1)  # noqa: SIM115 - held open for the whole run

    def __call__(self, msg: str) -> None:
        self.f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")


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


def _look_mtime(run_dir: Path) -> int | None:
    try:
        return (run_dir / "look.png").stat().st_mtime_ns
    except FileNotFoundError:
        return None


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


class _Streamer:
    def __init__(self, args: argparse.Namespace, out: str, run_dir: Path, log: _Log) -> None:
        self.args, self.out, self.run_dir, self.log = args, out, run_dir, log
        self.argv = ffmpeg_args(out, args.fps, args.encoder)
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0
        self.retry_at = 0.0
        self.backoff = BACKOFF_START

    def _start(self, now: float) -> None:
        self.started_at = now
        try:
            self.proc = subprocess.Popen(
                self.argv,
                stdin=PIPE,
                stdout=DEVNULL,
                stderr=DEVNULL if self.args.twitch else self.log.f,  # ffmpeg may echo the URL
            )
        except OSError as e:
            self.log(f"ffmpeg start failed: {e}")
            self._schedule_restart(now)
            return
        self.log(f"ffmpeg started pid={self.proc.pid}")

    def _schedule_restart(self, now: float) -> None:
        self.proc = None
        if now - self.started_at >= HEALTHY_S:
            self.backoff = BACKOFF_START  # the last run was healthy, so start the wait again
        self.retry_at = now + self.backoff
        self.backoff = min(self.backoff * 2, BACKOFF_MAX)

    def _ffmpeg_died(self, now: float) -> None:
        code = _reap(self.proc)
        self.log(f"ffmpeg exited {code}")
        self._schedule_restart(now)

    def run(self, seconds: float | None) -> None:
        bus = _open_bus(self.run_dir, self.log)
        follower = EventFollower(self.run_dir)
        target = TWITCH_LOG_TARGET if self.args.twitch else self.out
        self.log(f"start fps={self.args.fps} encoder={self.args.encoder} target={target}")
        period = 1.0 / self.args.fps
        t_end = time.monotonic() + seconds if seconds is not None else float("inf")
        # If the service is hard-killed, its finally never runs and we are re-parented (to PID 1).
        parent = os.getppid()
        state = last_key = panels = None
        look_key = look_png = None
        last_render = last_poll = last_jpg = last_parent = float("-inf")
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
                    state = follower.poll(time.time())
                    # uptime_s moves every poll, so compare it at whole seconds only
                    key = replace(state, uptime_s=float(int(state.uptime_s)))
                    mtime = _look_mtime(self.run_dir)
                    thinking_due = state.thinking_since is not None and now - last_render >= 1.0
                    if panels is None or key != last_key or mtime != look_key or thinking_due:
                        if mtime != look_key:
                            look_key = mtime
                            look_png = (self.run_dir / "look.png").read_bytes() if mtime is not None else None
                        panels = render_panels(state, time.time(), look_png)
                        last_render, last_key = now, key

                composed = np.ascontiguousarray(compose(panels, frame))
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
                    self.log(f"stats frames={frames} fps={(frames - stats_frames) / (now - last_stats):.2f}")
                    last_stats, stats_frames = now, frames
        finally:
            if self.proc is not None:
                code = _reap(self.proc)
                self.log(f"ffmpeg exited {code}")
            avg_ms = work_s / frames * 1000 if frames else 0.0
            elapsed = time.monotonic() - run_t0
            fps = frames / elapsed if elapsed > 0 else 0.0
            self.log(f"stopped frames={frames} avg_frame_ms={avg_ms:.2f} fps={fps:.2f}")
            bus.close()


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
