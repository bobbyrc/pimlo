"""Service process: bot + admin HTTP server + frame bus + streamer child (respawned on exit).

Knows nothing about any game.
"""

import argparse
import dataclasses
import json
import logging
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from pimlo import admin, bot as botmod
from pimlo.config import load_settings
from pimlo.framebus import FrameBus
from pimlo.runtime import GameLoopError

log = logging.getLogger("pimlo.service")
BACKOFF_START_S, BACKOFF_MAX_S = 2.0, 60.0
# A healthy streamer rewrites stream.jpg every 2 s. Restart a child that has run past
# STALL_GRACE_S while stream.jpg is missing or older than STALL_AFTER_S (checked every STALL_CHECK_S).
STALL_CHECK_S, STALL_GRACE_S, STALL_AFTER_S = 5.0, 60.0, 30.0


def STREAMER_CMD(run_dir: Path, encoder: str) -> list[str]:
    return [sys.executable, "-m", "pimlo.streamer", "--run-dir", str(run_dir), "--fps", "30",
            "--twitch", "--encoder", encoder]


def _get_data(url: str, key: str | None) -> list[dict]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)["data"]


class Service:
    """Implements admin.Controller."""

    def __init__(self, bot, settings, run_dir: Path, encoder: str):
        self.bot, self.settings, self.run_dir, self.encoder = bot, settings, run_dir, encoder
        self.stream_restarts = 0
        self._proc: subprocess.Popen | None = None
        self._stopping = threading.Event()

    def command(self, name: str, **args) -> None:
        self.bot.command(name, **args)

    def status(self) -> dict:
        p = self._proc
        return {**self.bot.status(), "stream_alive": p is not None and p.poll() is None,
                "stream_restarts": self.stream_restarts}

    def latest_frame(self):
        return self.bot.loop.latest().frame

    def restart_stream(self) -> None:
        p = self._proc
        if p is not None and p.poll() is None:
            p.terminate()  # the monitor respawns it

    def list_models(self) -> list[str]:
        base, key = self.settings.planner_url.rstrip("/"), self.settings.bonsai_server_api_key
        try:
            return [m["id"] for m in _get_data(f"{base}/api/v0/models", key) if m.get("type") == "vlm"]
        except Exception:
            pass
        try:
            return [m["id"] for m in _get_data(f"{base}/v1/models", key)]
        except Exception:
            return []

    # -- streamer child -------------------------------------------------------------------
    def start_monitor(self) -> None:
        threading.Thread(target=self._monitor, daemon=True).start()

    def _monitor(self) -> None:
        delay = BACKOFF_START_S
        while not self._stopping.is_set():
            started = time.monotonic()
            try:
                proc = self._proc = subprocess.Popen(STREAMER_CMD(self.run_dir, self.encoder))
            except OSError:
                log.exception("streamer_spawn_failed")
                self._stopping.wait(delay)
                delay = min(delay * 2, BACKOFF_MAX_S)
                continue
            next_check = time.monotonic() + STALL_CHECK_S
            while proc.poll() is None and not self._stopping.wait(0.2):
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + STALL_CHECK_S
                    if self._stalled(started):
                        log.warning("streamer stalled; restarting")
                        _terminate(proc)  # the exit path below respawns it
            if self._stopping.is_set():
                return
            self.stream_restarts += 1
            if time.monotonic() - started > BACKOFF_MAX_S:
                delay = BACKOFF_START_S  # it ran a while: not a crash loop
            log.warning("streamer exited rc=%s; respawn in %.0fs", proc.returncode, delay)
            self._stopping.wait(delay)
            delay = min(delay * 2, BACKOFF_MAX_S)

    def _stalled(self, started: float) -> bool:
        if time.monotonic() - started <= STALL_GRACE_S:
            return False
        try:
            age = time.time() - (self.run_dir / "stream.jpg").stat().st_mtime
        except OSError:  # missing counts as stalled
            return True
        return age > STALL_AFTER_S

    def stop_stream(self) -> None:
        self._stopping.set()
        p = self._proc
        if p is not None and p.poll() is None:
            _terminate(p)


def _terminate(p: subprocess.Popen) -> None:
    p.terminate()
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


def main(argv: list[str] | None = None, ready: Callable[[Service, object], None] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pimlo.service")
    ap.add_argument("--minutes", type=float, default=None, help="game minutes to play (default: forever)")
    ap.add_argument("--fast", action="store_true", help="run faster than real time")
    ap.add_argument("--no-laya", action="store_true", help="no fast loop; slow brain only")
    ap.add_argument("--no-stream", action="store_true", help="do not start the streamer child")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--run-dir", type=Path, default=None)
    ap.add_argument("--encoder", default="h264_videotoolbox")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    s = load_settings()
    run_dir = args.run_dir or s.data_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    models = run_dir / "models.json"
    if models.exists():
        try:
            m = json.loads(models.read_text())
            keys = (("slow", "slow_model"), ("escalation", "escalation_model"))
            s = dataclasses.replace(s, **{k: m[a] for a, k in keys if m.get(a)})
        except (OSError, ValueError, TypeError):
            log.exception("models_json_ignored")

    emu, brain, fast_loop = botmod.build_parts(s, args.no_laya)
    bus = FrameBus(run_dir / "frame.bin", create=True)
    bot = botmod.Bot(emu, brain, fast_loop, run_dir, realtime=not args.fast, frame_sink=bus.write)
    svc = Service(bot, s, run_dir, args.encoder)
    server = admin.serve(svc, "0.0.0.0", args.port)
    if not args.no_stream:
        svc.start_monitor()
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # like Ctrl-C: finally cleans up
    if ready:
        ready(svc, server)
    try:
        bot.run(args.minutes * 60 if args.minutes else None)
    except GameLoopError as e:
        print(f"fatal: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass
    finally:
        svc.stop_stream()
        server.shutdown()
        server.server_close()
        bus.close()


if __name__ == "__main__":
    main()
