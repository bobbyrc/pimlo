"""Service process: bot + admin HTTP server + frame bus + streamer child (respawned on exit).

Knows nothing about any game.
"""

import argparse
import dataclasses
import json
import logging
import os
import queue
import signal
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from pimlo import admin, bot as botmod, lmstudio, prompts, run_settings
from pimlo.audiobus import AudioBus
from pimlo.config import load_settings
from pimlo.framebus import FrameBus
from pimlo.model_profiles import remote_models
from pimlo.spend import Spend
from pimlo.progress import load_probe
from pimlo.runs import Game, RunStore, game_roots, list_games, match_game
from pimlo.runtime import GameLoopError

log = logging.getLogger("pimlo.service")
BACKOFF_START_S, BACKOFF_MAX_S = 2.0, 60.0
# A healthy streamer rewrites stream.jpg every 2 s. Restart a child that has run past
# STALL_GRACE_S while stream.jpg is missing or older than STALL_AFTER_S (checked every STALL_CHECK_S).
STALL_CHECK_S, STALL_GRACE_S, STALL_AFTER_S = 5.0, 60.0, 30.0
# The bot is healthy while frame.bin's sequence counter keeps advancing. If it stops for
# BOT_STALL_AFTER_S (after BOT_STALL_GRACE_S from start), exit so the watchdog restarts the service.
BOT_CHECK_S, BOT_STALL_GRACE_S, BOT_STALL_AFTER_S = 5.0, 120.0, 30.0
TERMINATE_WAIT_S = 12  # longer than the streamer's own 5 s wait for ffmpeg, so ffmpeg is not orphaned
MODELS_POLL_S = 60.0  # how often the loaded-models list is re-read from LM Studio
SWITCH_APPLY_WAIT_S = 10.0  # how long a model switch waits for the bot to apply it
_EXIT = os._exit


def STREAMER_CMD(run_dir: Path, encoder: str) -> list[str]:
    return [sys.executable, "-m", "pimlo.streamer", "--run-dir", str(run_dir), "--fps", "30",
            "--twitch", "--encoder", encoder]


def _games(s):
    return list_games(s.rom_path.parent, game_roots())  # PIMLO_ROM_PATH names the ROM, its folder is searched


def _unplayable(games: dict[str, Game], game_id: str) -> str | None:
    """Why this game cannot run here, or None when it is playable and supported."""
    g = match_game(games.values(), game_id)
    if g is None:
        return "game missing"
    if g.rom_path is None:
        return "no matching ROM"
    if not g.supported:
        return "no emulator core"
    return None


def _get_data(url: str, key: str | None) -> list[dict]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)["data"]


class Service:
    """Implements admin.Controller."""

    def __init__(self, bot, settings, run_dir: Path, encoder: str, store: RunStore | None = None, run=None,
                 models: lmstudio.ModelManager | None = None):
        self.bot, self.settings, self.run_dir, self.encoder = bot, settings, run_dir, encoder
        self.store, self.run = store, run  # both None with --run-dir: runs are ignored
        self.models = models  # None: LM Studio model management is off
        self.exit_code = 0
        self.stream_restarts = 0
        self._proc: subprocess.Popen | None = None
        self._stopping = threading.Event()
        self._switch_lock = threading.Lock()  # guards only the lazy start of the one switch worker
        self._switches: queue.SimpleQueue = queue.SimpleQueue()
        self._switch_worker: threading.Thread | None = None
        self._switches_done = 0  # counts finished switches (tests wait on it)

    def command(self, name: str, **args) -> None:
        if name == "set_models" and self.models is not None:
            if self.bot.status().get("stopping"):  # the process is exiting: the switch worker would never apply it
                raise admin.Unavailable("pimlo is stopping (a restart or run switch is under way); try again in a few seconds")
            self._switches.put(dict(args))
            with self._switch_lock:
                if self._switch_worker is None:
                    self._switch_worker = threading.Thread(target=self._switch_loop, daemon=True)
                    self._switch_worker.start()
            return
        try:
            self.bot.command(name, **args)
        except botmod.BotStopped as e:
            raise admin.Unavailable(str(e)) from None

    def _switch_loop(self) -> None:
        while True:  # one switch at a time, in the order they arrived
            self._switch_models(self._switches.get())

    def _switch_models(self, args: dict) -> None:
        """Load the new models, hand them to the bot, then unload what no role uses once no turn runs on it."""
        try:
            st = self.bot.status()
            slow = args.get("slow") or st.get("slow_model")
            esc = args.get("escalation") or st.get("escalation_model")
            wanted = [m for m in (slow, esc) if m]
            self.models.ensure(wanted)  # a failure is logged as models_load_failed; the bot then uses JIT
            self.bot.command("set_models", **args)
            deadline = time.monotonic() + SWITCH_APPLY_WAIT_S
            applied = False
            while time.monotonic() < deadline:  # the bot applies commands at its next tick
                st = self.bot.status()
                if st.get("slow_model") == slow and st.get("escalation_model") == esc:
                    applied = True
                    break
                time.sleep(0.05)
            if not applied:  # the bot may still be running on the old models: unloading one could break it
                self.bot._event_quiet("models_load_failed", model=None,
                                      error=f"the bot did not apply the model switch within {SWITCH_APPLY_WAIT_S:.0f} s; "
                                            "nothing was unloaded")
                return
            deadline = time.monotonic() + self.settings.planner_timeout_s + 10
            while self.bot.status().get("turn_in_flight") and time.monotonic() < deadline:
                time.sleep(0.2)  # unloading a model under a running turn fails that turn
            self.models.prune(wanted)
        except Exception as e:  # a background thread: report it, never die silently
            log.exception("model_switch_failed")
            self.bot._event_quiet("models_load_failed", model=None, error=repr(e))
        finally:
            self._switches_done += 1

    def model_state(self) -> dict:
        if self.models is None:
            return {"loaded": [], "last": None, "error": "model management is off", "checked_t": None,
                    "unload_unknown": False}
        return self.models.snapshot()

    def start_model_watch(self) -> None:
        if self.models is None:
            return

        def watch():
            while not self._stopping.wait(MODELS_POLL_S):
                self.models.refresh()

        threading.Thread(target=watch, daemon=True).start()

    def status(self) -> dict:
        p = self._proc
        run = self.run and {"id": self.run.id, "name": self.run.name, "game": self.run.game}
        return {**self.bot.status(), "run": run, "stream_alive": p is not None and p.poll() is None,
                "stream_on": self.stream_on(), "stream_restarts": self.stream_restarts, "settings": run_settings.load(self.run_dir)}

    def latest_frame(self):
        return self.bot.loop.latest().frame

    def restart_stream(self) -> None:
        p = self._proc
        if p is not None and p.poll() is None:
            p.terminate()  # the monitor respawns it

    def stream_on(self) -> bool:
        return not (self.run_dir / "stream_off").exists()

    def set_stream(self, on: bool) -> None:
        """Go live or off air on Twitch; the marker file survives restarts, like the pause marker."""
        marker = self.run_dir / "stream_off"
        if on:
            marker.unlink(missing_ok=True)
        else:
            marker.touch()
        if self.bot is not None:
            self.bot._event_quiet("command", name="stream_on" if on else "stream_off", args={})

    def list_models(self) -> list[str]:
        base, key = self.settings.planner_url.rstrip("/"), self.settings.bonsai_server_api_key
        ids: list[str] = []
        try:
            ids = [m["id"] for m in _get_data(f"{base}/api/v0/models", key) if m.get("type") == "vlm"]
        except Exception:
            try:
                ids = [m["id"] for m in _get_data(f"{base}/v1/models", key)]
            except Exception:
                ids = []
        return ids + [m for m in remote_models() if m not in ids]

    def set_budget_cap(self, cap_usd: float) -> dict:
        self.bot.spend.set_cap(cap_usd)  # ValueError or OSError goes to the admin page as an error
        self.bot._event_quiet("setting", name="daily_cap_usd", value=float(cap_usd))
        return self.bot.spend.snapshot()

    # -- runs -----------------------------------------------------------------------------
    def _store(self) -> RunStore:
        if self.store is None:
            raise ValueError("runs are disabled (--run-dir given)")
        return self.store

    def list_runs(self) -> list[dict]:
        cur = self.run.id if self.run else None
        return [{"id": r.id, "name": r.name, "game": r.game, "created": r.created, "current": r.id == cur}
                for r in self._store().list()]

    def list_games(self) -> list[dict]:
        # The ROMs folder is rescanned on every call, so the page's Rescan button only re-fetches.
        return [{"id": g.id, "playable": True, "supported": g.supported} for g in _games(self.settings)
                if g.rom_path is not None]

    def create_run(self, game: str, name: str) -> dict:
        store = self._store()
        g = next((g for g in _games(self.settings) if g.id == game), None)
        if g is None:
            raise ValueError(f"unknown game {game!r}")
        if g.rom_path is None:
            raise ValueError(f"game {game!r} is not playable: no matching ROM in {self.settings.rom_path.parent}")
        if not g.supported:
            raise ValueError(f"game {game!r} is not supported: this stable-retro build has no emulator core for it")
        r = store.create(game, name)
        return {"id": r.id, "name": r.name, "game": r.game, "created": r.created, "current": False}

    def switch_run(self, run_id: str) -> None:
        store = self._store()
        target = store.get(run_id)  # KeyError if unknown
        if _unplayable({g.id: g for g in _games(self.settings)}, target.game):
            raise ValueError(f"run {run_id}: game not playable")
        store.set_current(run_id)
        self.bot._event_quiet("run_switch", **{"from": self.run.id if self.run else None, "to": run_id})
        self.exit_code = 4  # the watchdog restarts the service into the new run
        self.bot.stop()

    def rename_run(self, run_id: str, name: str) -> None:
        r = self._store().rename(run_id, name)
        if self.run and r.id == self.run.id:
            self.run = r

    def archive_run(self, run_id: str) -> None:
        # The pointer's run is refused by the store; the run still playing may not be the pointer yet
        if self.run and run_id == self.run.id:
            raise ValueError("can't archive the run that is playing")
        self._store().archive(run_id)

    # -- prompts --------------------------------------------------------------------------
    def list_prompts(self) -> list[dict]:
        return [{"id": p.id, "title": p.title, "description": p.description,
                 "placeholders": list(p.placeholders), "default": p.default, "text": p.text,
                 "overridden": p.overridden, "error": p.error}
                for p in prompts.list_prompts(self.settings.data_dir)]

    def set_prompt(self, prompt_id: str, text: str) -> None:
        prompts.set_prompt(self.settings.data_dir, prompt_id, text)
        self.bot._event_quiet("prompt_edit", id=prompt_id, action="set")  # the text is not logged

    def reset_prompt(self, prompt_id: str) -> None:
        prompts.reset_prompt(self.settings.data_dir, prompt_id)
        self.bot._event_quiet("prompt_edit", id=prompt_id, action="reset")

    # -- run settings ---------------------------------------------------------------------
    def set_run_setting(self, name: str, value: bool) -> dict:
        settings = run_settings.save(self.run_dir, name, value)
        self.bot._event_quiet("setting", name=name, value=value)
        return settings

    # -- streamer child -------------------------------------------------------------------
    def start_monitor(self) -> None:
        threading.Thread(target=self._monitor, daemon=True).start()

    def _monitor(self) -> None:
        delay = BACKOFF_START_S
        while not self._stopping.is_set():
            if not self.stream_on():
                self._stopping.wait(0.5)
                continue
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
                if not self.stream_on():
                    _terminate(proc)
                    break
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + STALL_CHECK_S
                    if self._stalled(started):
                        log.warning("streamer stalled; restarting")
                        _terminate(proc)  # the exit path below respawns it
            if self._stopping.is_set():
                return
            if not self.stream_on():
                continue  # switched off air: not a crash, no backoff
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
        p.wait(TERMINATE_WAIT_S)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


def _frame_seq(run_dir: Path) -> int | None:
    try:
        with open(run_dir / "frame.bin", "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    return struct.unpack("<Q", head)[0] if len(head) == 8 else None


def _watch_bot(run_dir: Path, started: float, stop: threading.Event) -> None:
    """Exit the process if the bot stops publishing frames; the watchdog shell loop restarts it."""
    last_seq, last_change = _frame_seq(run_dir), time.monotonic()
    while not stop.wait(BOT_CHECK_S):
        now = time.monotonic()
        seq = _frame_seq(run_dir)
        if seq != last_seq:
            last_seq, last_change = seq, now
        stalled_for = now - last_change
        if now - started > BOT_STALL_GRACE_S and stalled_for >= BOT_STALL_AFTER_S:
            log.error("bot stalled: no new frames for %ds; exiting for restart", stalled_for)
            _EXIT(3)
            return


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
    store = run = integration_dir = None
    if args.run_dir is None:
        store = RunStore(s.data_dir)
        store.migrate_legacy(s.data_dir / "run", s.game)
        games = {g.id: g for g in _games(s)}
        runs = store.list()
        run = store.current()
        if run is None and runs:  # a lost or dangling pointer must not orphan the runs
            run = runs[-1]
            store.set_current(run.id)
            log.warning("no current run; using %s", run.id)
        if run is None or _unplayable(games, run.game):
            if run is not None:
                log.warning("run %s not playable (%s); falling back", run.id, _unplayable(games, run.game))
            run = next((r for r in reversed(runs) if not _unplayable(games, r.game)), None)
            if run is None:
                why = _unplayable(games, s.game)
                if why:
                    log.error("no playable run, and game %r cannot start (%s); exiting", s.game, why)
                    sys.exit(2)
                run = store.create(s.game, "First run")
            store.set_current(run.id)
        game = match_game(games.values(), run.game)
        s = dataclasses.replace(s, game=run.game, rom_path=game.rom_path)
        integration_dir = game.integration_dir
    run_dir = args.run_dir or run.dir
    run_dir.mkdir(parents=True, exist_ok=True)
    models = run_dir / "models.json"
    if models.exists():
        try:
            m = json.loads(models.read_text())
            keys = (("slow", "slow_model"), ("escalation", "escalation_model"))
            s = dataclasses.replace(s, **{k: m[a] for a, k in keys if m.get(a)})
        except (OSError, ValueError, TypeError):
            log.exception("models_json_ignored")

    emu, brain, fast_loop = botmod.build_parts(s, args.no_laya, integration_dir=integration_dir, run_dir=run_dir)
    probe = load_probe(botmod._integration_dir(s, integration_dir))
    bus = FrameBus(run_dir / "frame.bin", create=True)
    abus = AudioBus(run_dir / "audio.bin", create=True, rate=int(emu.audio_rate))
    spend = Spend(s.data_dir / "spend.json", run_dir.name)
    bot = botmod.Bot(emu, brain, fast_loop, run_dir, realtime=not args.fast, frame_sink=bus.write,
                     audio_sink=abus.write, progress_probe=probe, spend=spend)
    models = lmstudio.ModelManager(s.planner_url, s.bonsai_server_api_key, s.data_dir / "lmstudio_loaded.json",
                                   unload_unknown=s.lmstudio_unload_unknown, on_event=bot._event_quiet)
    # before the first turn, so no turn runs against a half-loaded model; on failure turns use LM Studio's JIT load
    errors = models.reconcile([s.slow_model, s.escalation_model])
    if errors:
        log.warning("model loading: %s", "; ".join(errors))
    svc = Service(bot, s, run_dir, args.encoder, store, run, models=models)
    server = admin.serve(svc, "0.0.0.0", args.port, s.admin_hosts)
    svc.start_model_watch()
    if not args.no_stream:
        svc.start_monitor()
    watch_stop = threading.Event()
    threading.Thread(target=_watch_bot, args=(run_dir, time.monotonic(), watch_stop), daemon=True).start()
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
        watch_stop.set()
        svc.stop_stream()
        server.shutdown()
        server.server_close()
        bus.close()
        abus.close()
    if svc.exit_code:
        sys.exit(svc.exit_code)


if __name__ == "__main__":
    main()
