"""Bot orchestrator: game thread + slow turns on a worker thread + fast presses between them.

Time-based settings (turn_every_s, snapshot_every_s, duration) are measured in game time
(frames / the console's frame rate) so a fast-mode run behaves like a real-time one; backoff is wall time.
Knows nothing about any game.
"""

import argparse
import copy
import dataclasses
import logging
import queue
import json
import os
import sys
import signal
import threading
import time
import traceback
from collections import deque
from concurrent.futures import Future
from collections.abc import Callable
from pathlib import Path

import numpy as np

from pimlo.affordances import Affordances, action_key, outcome, pressed_buttons
from pimlo.screen import grid_png
from pimlo.runtime import GameLoop, GameLoopError
from pimlo.runs import find_game, game_roots
from pimlo.history import HistoryArchive
from pimlo.screens import ScreenMemory, fingerprint
from pimlo import run_settings
from pimlo.buttons import Press, describe, label, repeat_note, shown
from pimlo.game_facts import Dwell
from pimlo.model_profiles import is_remote
from pimlo.spend import Spend
from pimlo.motion import FixedRegion, MotionTracker, Odometer, fixed_cells
from pimlo.notebook import REFLECT_EVERY, Notebook, describe_op
from pimlo.progress import ProgressCollector, event_kind, load_probe, read_events
from pimlo.slow_brain import PRESS_HISTORY_TURNS, TurnInput, Turn, serve_reads
from pimlo.stuck import StuckFlag

KEEP_SNAPSHOTS = 3
EVENTS_MAX_BYTES = 50_000_000
BACKOFF_START_S, BACKOFF_MAX_S = 5.0, 60.0
OPERATOR_FILE, OPERATOR_LOAD = "operator.jsonl", 50  # the operator chat log, and how much of it is loaded
PAUSED_FILE = "paused"  # present while the owner has paused this run; a restart starts paused
CHAT_MAX_CHARS = 1000
MAX_PENDING, MAX_PER_TURN, MAX_CARRIES = 20, 5, 3  # operator queue: total, per turn, failed turns before history
OPERATOR_LATEST_TURNS = 50  # the latest delivered operator message is shown on this many turns after the turn that delivered it


class BotStopped(Exception):
    """A command sent after the bot stopped: nothing would apply it."""


def _fmt(press, source: str) -> str:
    return f"{describe(press)} ({source})"


def _submit_daemon(fn, *args) -> Future:
    """Run fn(*args) on a daemon thread. A daemon thread does not hold the process open at exit,
    so a turn still running when the service stops cannot delay the exit."""
    fut: Future = Future()

    def run() -> None:
        try:
            fut.set_result(fn(*args))
        except BaseException as e:  # never leave the future unresolved
            fut.set_exception(e)

    threading.Thread(target=run, name="pimlo-turn", daemon=True).start()
    return fut


class Bot:
    def __init__(self, emu, slow_brain, fast_loop, run_dir: Path, realtime: bool = True,
                 turn_every_s: float = 30.0, snapshot_every_s: float = 300.0,
                 stuck: StuckFlag | None = None,
                 frame_sink: Callable[[np.ndarray], None] | None = None,
                 audio_sink: Callable[[np.ndarray], None] | None = None,
                 progress_probe=None, spend: Spend | None = None):
        self.platform = emu.platform  # the console's buttons, timing, grid and memory map, from the running core
        self.slow_brain, self.fast_loop = slow_brain, fast_loop
        self.run_dir = Path(run_dir)
        self.spend = spend or Spend(self.run_dir / "spend.json", self.run_dir.name)  # dollars per UTC day and run, for the daily cap
        self._turn_costs: list[float] = []  # costs the running turn reported through on_cost; added to spend when it finishes
        client = getattr(slow_brain, "client", None)
        if client is not None:
            client.on_cost = self._on_cost
        root = getattr(getattr(slow_brain, "settings", None), "history_dir", None)
        self.history = HistoryArchive(self.run_dir, Path(root) if isinstance(root, (str, os.PathLike)) else None)
        self._turn_frame = None  # the frame a running turn's prompt was built from, for the archive
        self._seen_frame = None  # the frame of the last turn that finished; the next turn shows it first (run setting before_after)
        self._fixed_ref = None  # the screen at the last turn start, for fixed_region (run setting fixed_region)
        self._screen_now_text = ""  # the last reply's now field, shown on the next turn only (run setting screen_now)
        self.progress = ProgressCollector(
            self.run_dir, progress_probe,
            on_error=lambda msg: self._event_quiet("progress_failed", error=msg), fps=self.platform.fps)
        self.turn_every_s, self.snapshot_every_s = turn_every_s, snapshot_every_s
        self.loop = GameLoop(emu, realtime=realtime, audio_sink=audio_sink)
        if hasattr(emu, "on_restart"):  # ServiceEmulator: a dead or hung worker was restarted and resumed
            emu.on_restart = lambda **fields: self._event_quiet("emulator_restart", **fields)
        self.notebook = Notebook(platform=self.platform)
        self.stuck = stuck or StuckFlag()
        self.frame_sink = frame_sink
        self._cmds: queue.SimpleQueue = queue.SimpleQueue()
        self._paused = (self.run_dir / PAUSED_FILE).exists()
        self._turn_now = False
        self._started_t = time.time()
        self._stop = threading.Event()
        self._cmd_lock = threading.Lock()  # a command is either queued before the stop, and applied, or refused
        self._started = False
        self._turns_logged = 0  # finished turns, for run's max_turns
        # turn state
        self._turn_future: Future | None = None
        self._turn_escalated = False
        self._since_reflect = 0  # turns finished since the last review turn (run setting reflect); in memory, so a restart starts again
        self._turn_reflect = False  # the running turn is a review turn
        self._early: queue.SimpleQueue | None = None  # presses a running turn hands over before its reply ends
        self._early_started = False  # the running turn's early presses are already in the queue
        self._early_batch: int | None = None  # batch id of the presses a running turn started early (GameLoop.submit)
        self._outcomes_for: int | None = None  # batch id of the newest recorded turn's presses, until its press outcomes are filled in
        self._discard_turn = False  # a turn that was in flight at pause is dropped when it finishes
        self._last_turn_t = -1e18
        self._idle_from: int | None = None  # obs.frame_no when the press queue was first seen empty
        self._prev_turn_memory: dict[int, int] | None = None
        self._last_turn_sig: str | None = None
        self._recent: deque = deque(maxlen=20)
        self._idle_memory: deque = deque(maxlen=20)  # (before, after) idle windows, each holding only the bytes that changed: what changes there changes on its own
        self._idle_start: tuple[int, dict[int, int]] | None = None  # (frame_no, memory) at the running turn's start
        self._turns: deque[Turn] = deque(maxlen=PRESS_HISTORY_TURNS)
        self._last_repeat_frame = -1  # start frame_no of the newest repeat result already handled
        self._repeat_notes: list[str] = []  # repeat outcomes not yet attached to a turn
        self._feedback: list[str] = []
        self._reads: list[tuple[int, int]] = []
        self._stuck_pending = False
        self._handed_back = False
        self._fails = 0
        self._retry_at = 0.0
        # progress tracking
        self.screens = ScreenMemory(self.run_dir / "screens.json")  # turn-screen fingerprints, for "seen before" and stuck progress
        self.affordances = Affordances(self.run_dir / "affordances.json")  # what each turn's presses led to, per screen
        self.motion = MotionTracker()  # the view's scroll, read from every frame, for the movement line (run setting movement_summary)
        self.odometer = Odometer()  # per-turn moves of this process; starts empty after a restart
        self.dwell = Dwell()  # time and positions in the current area from the probe's area id and x/y (run setting facts_dwell); in memory, so a restart starts it again
        self._aff_prev: int | None = None  # fingerprint of the last turn's screen; None until the first turn of this process
        self._aff_labels: list[str] = []  # labels of the presses that ran since that turn started (all sources)
        self._fresh = False
        self._prev_named: dict[str, int | None] | None = None
        self._last_press_frame = -1
        self._last_outcome_frame = -1  # frame of the last press whose outcome reached the stuck flag
        self.fixed_region = FixedRegion()  # cells that stayed put while recent presses scrolled the picture (run setting fixed_region); in memory, so a restart starts it again
        self._last_frame_no = -1
        self._last_sig: str | None = None
        self._actions: deque[str] = deque(maxlen=10)
        # operator chat: _chat holds dicts {"t", "from", "text"}; pending/inflight hold the same dicts
        self._chat, self._operator_pending = self._load_chat()
        self._since_delivery, self._expired_logged = self._turns_since_delivery()  # counted from events.jsonl, so it survives a restart
        self._operator_inflight: list[dict] = []  # handed to the turn now running

    # -- public ---------------------------------------------------------------------------
    def stop(self) -> None:
        with self._cmd_lock:
            self._stop.set()

    def command(self, name: str, **args) -> None:
        """Thread-safe; applied at the top of the next tick. Raises BotStopped once the bot has stopped."""
        with self._cmd_lock:
            if self._stop.is_set():
                raise BotStopped("pimlo is stopping (a restart or run switch is under way); try again in a few seconds")
            self._cmds.put((name, args))

    def status(self) -> dict:
        s = getattr(self.slow_brain, "settings", None)
        return {
            "frame_no": self._last_frame_no, "paused": self._paused, "stopping": self._stop.is_set(),
            "turn_in_flight": self._turn_future is not None,
            "fails": self._fails, "slow_model": getattr(s, "slow_model", None),
            "escalation_model": getattr(s, "escalation_model", None),
            "fast_enabled": self.fast_loop is not None, "started_t": self._started_t,
            "screens_seen": len(self.screens), "operator_pending": len(self._operator_pending),
            "spend": self.spend.snapshot(),
        }

    def run(self, duration_s: float | None, max_turns: int | None = None) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        died = False
        self._event("start", resumed=bool(self._snapshots()), fast=self.fast_loop is not None)
        if self.screens.load_error:
            self._event_quiet("screens_load_failed", error=self.screens.load_error)
        if self.affordances.load_error:
            self._event_quiet("affordances_load_failed", error=self.affordances.load_error)
        try:
            self._started = True
            self.loop.start()
            self._resume()
            if self._paused:  # paused before a restart: stay paused, and say so in the event log
                self._event("paused")
            last_snapshot_t = self._now()
            while not self._stop.is_set():
                obs = self.loop.latest()
                t = obs.frame_no / self.platform.fps
                if duration_s is not None and t >= duration_s:
                    break
                if max_turns is not None and self._turns_logged >= max_turns:
                    break
                self._tick(obs, t)
                if t - last_snapshot_t >= self.snapshot_every_s:
                    last_snapshot_t = t
                    self._snapshot()
                time.sleep(0.002)
        except GameLoopError as e:
            died = True
            self._event_quiet("fatal", error=str(e))
            raise
        except Exception as e:
            died = True
            self._event_quiet("fatal", error=repr(e), traceback=traceback.format_exc())
            raise
        finally:
            self.stop()
            try:
                self._apply_commands()  # accepted before the stop: apply them, so e.g. a pause survives the restart
            except OSError:
                pass  # must not replace the exception that is propagating
            if self._started and not died and self.loop.alive():
                self._snapshot()
            try:
                self.notebook.save(self.run_dir / "notebook.json")
            except OSError:
                pass  # must not replace the exception that is propagating
            self.progress.flush()
            if self._started:
                self.loop.stop()

    # -- internals ------------------------------------------------------------------------
    def _now(self) -> float:
        return self.loop.latest().frame_no / self.platform.fps

    def _on_cost(self, model: str, usd: float) -> None:
        self._turn_costs.append(usd)  # runs on the turn thread; the bot thread adds it to spend when the turn finishes

    def _event(self, kind: str, **fields) -> None:
        path = self.run_dir / "events.jsonl"
        if path.exists() and path.stat().st_size > EVENTS_MAX_BYTES:
            err = self.history.archive_events()  # keep the old .1 that the replace below deletes
            os.replace(path, path.with_name("events.jsonl.1"))
            if err:  # after the replace, so this event lands in the new, small file
                self._event("history_failed", error=err)
        with open(path, "a") as f:
            f.write(json.dumps({"t": time.time(), "kind": kind, **fields}, default=str) + "\n")
        if kind == "turn":
            self._turns_logged += 1
        self.progress.on_event(kind, fields)

    def _event_quiet(self, kind: str, **fields) -> None:
        try:
            self._event(kind, **fields)
        except OSError:
            pass  # e.g. disk full: never mask the error being logged

    def _snapshots(self) -> list[Path]:
        return sorted(self.run_dir.glob("snapshot-*.state"), key=lambda p: int(p.stem.split("-")[1]))

    def _resume(self) -> bool:
        snaps = self._snapshots()
        if not snaps:
            return False
        used = None
        for snap in reversed(snaps):
            try:
                self.loop.request_restore(snap.read_bytes()).result(timeout=30)
                used = snap
                break
            except Exception as e:
                self._event("restore_failed", file=snap.name, error=repr(e))
        if used is None:
            self._event("resume_fresh")
            return False
        nb = self.run_dir / "notebook.json"
        if nb.exists():
            try:
                self.notebook = Notebook.load(nb, self.platform)
            except Exception as e:
                os.replace(nb, nb.with_name(f"notebook.json.bad-{int(time.time())}"))
                self._event("notebook_load_failed", error=repr(e))
        self._event("resume", snapshot=used.name)
        return True


    def _snapshot(self) -> None:
        try:
            self._snapshot_unsafe()
        except Exception as e:
            self._event("snapshot_failed", error=repr(e))

    def _snapshot_unsafe(self) -> None:
        blob = self.loop.request_snapshot().result(timeout=30)
        path = self.run_dir / f"snapshot-{int(time.time())}.state"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, path)
        for old in self._snapshots()[:-KEEP_SNAPSHOTS]:
            old.unlink(missing_ok=True)
        self.notebook.save(self.run_dir / "notebook.json")
        self._event("snapshot", file=path.name, bytes=len(blob))

    def _tick(self, obs, t: float) -> None:
        if obs.frame_no != self._last_frame_no:
            self._last_frame_no = obs.frame_no
            self.progress.observe(obs.frame_no, obs.memory)
            self._track_progress(obs)
            self.motion.feed(obs.frame)
            self._sink(obs.frame)
        self._apply_commands()
        if self._paused:
            if self._turn_future is not None and self._turn_future.done():
                self._finish_turn(obs)  # discarded: the pause set _discard_turn, and no presses run
            return
        if self.stuck.tripped():
            self._stuck_pending = True
            self._event("stuck", reason=self.stuck.reason)
        self._track_running_turn(obs)
        if self._turn_future is not None and self._turn_future.done():
            self._finish_turn(obs)
        if self._turn_future is None and self._want_turn(obs, t):
            if self._budget_pause():
                return
            self._start_turn(obs, t)
            return
        if self.fast_loop and self.notebook.fast and not self._handed_back and self.loop.pending() == 0:
            self._fast_step(obs)

    def _budget_pause(self) -> bool:
        """Pause instead of starting a turn when today's remote spend reached the daily cap and a role uses a remote model."""
        s = getattr(self.slow_brain, "settings", None)
        models = [getattr(s, "slow_model", None), getattr(s, "escalation_model", None)]
        if not any(m and is_remote(m) for m in models) or not self.spend.over_cap():
            return False
        self._event("budget_paused", **self.spend.snapshot())
        self._apply_command("pause", {})
        return True

    def _load_chat(self) -> tuple[deque, list[dict]]:
        """(recent chat for history, pending messages) from operator.jsonl. An operator line newer
        than the last "delivered" marker was never answered, so it is pending again."""
        chat: deque = deque(maxlen=OPERATOR_LOAD)
        try:
            lines = (self.run_dir / OPERATOR_FILE).read_text().splitlines()
        except (OSError, ValueError):
            self._delivered_t, self._delivered_upto = None, float("-inf")
            return chat, []
        entries, upto = [], float("-inf")
        delivered_t = None  # the newest "delivered" marker's own time
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue  # a bad line is skipped, not fatal
            if not isinstance(e, dict):
                continue
            if e.get("from") == "delivered" and isinstance(e.get("upto"), (int, float)):
                upto = max(upto, e["upto"])
                if isinstance(e.get("t"), (int, float)):
                    delivered_t = e["t"]
            elif (e.get("from") in ("operator", "pimlo") and isinstance(e.get("text"), str)
                  and isinstance(e.get("t"), (int, float))):
                entries.append(e)
        pending = [e for e in entries if e["from"] == "operator" and e["t"] > upto][-MAX_PENDING:]
        chat.extend(entries)  # the same dicts as pending, so a turn's history can skip them by identity
        self._delivered_t, self._delivered_upto = delivered_t, upto
        return chat, pending

    def _turns_since_delivery(self) -> tuple[int, bool]:
        """(turn starts since the newest "delivered" marker, whether operator_expired was logged since), from events.jsonl."""
        if self._delivered_t is None:
            return 0, False
        starts, expired = 0, False
        for e in read_events(self.run_dir):
            if not isinstance(e.get("t"), (int, float)) or e["t"] <= self._delivered_t:
                continue
            kind = event_kind(e.get("kind"))
            starts += kind == "turn_start"
            expired = expired or kind == "operator_expired"
        return starts, expired

    def _append_chat_line(self, entry: dict) -> None:
        """Append one line to operator.jsonl. A failed write is logged, not raised."""
        try:
            with open(self.run_dir / OPERATOR_FILE, "a") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError as e:
            self._event_quiet("operator_save_failed", error=repr(e))

    def _record(self, who: str, text: str) -> dict:
        """Append one chat line to operator.jsonl and memory."""
        entry = {"t": time.time(), "from": who, "text": text}
        self._append_chat_line(entry)
        self._chat.append(entry)
        return entry

    def _trim_pending(self) -> None:
        """Drop the oldest pending messages beyond MAX_PENDING; they stay in the chat log."""
        while len(self._operator_pending) > MAX_PENDING:
            old = self._operator_pending.pop(0)
            self._event_quiet("operator_dropped", text=old["text"])

    def _requeue(self, inflight: list[dict], failed: bool) -> None:
        """Put back at the front the messages a turn did not deliver. After MAX_CARRIES failed turns
        a message leaves the queue, so one bad message cannot block every turn."""
        keep = []
        for e in inflight:
            if failed:
                e["fails"] = e.get("fails", 0) + 1  # in memory only: the file keeps its original lines
            if e.get("fails", 0) >= MAX_CARRIES:
                self._event_quiet("operator_undeliverable", text=e["text"])
            else:
                keep.append(e)
        self._operator_pending[:0] = keep
        self._trim_pending()

    def _sink(self, frame) -> None:
        if self.frame_sink is None:
            return
        try:
            self.frame_sink(frame)
        except Exception as e:
            self.frame_sink = None
            logging.getLogger(__name__).exception("frame_sink_failed")
            self._event_quiet("frame_sink_failed", error=repr(e))

    def _apply_commands(self) -> None:
        while True:
            try:
                name, args = self._cmds.get_nowait()
            except queue.Empty:
                return
            self._event("command", name=name, args=args)
            try:
                self._apply_command(name, args)
            except Exception as e:  # a bad command must not end the run
                self._event_quiet("command_failed", name=name, error=repr(e))

    def _apply_command(self, name: str, args: dict) -> None:
        if name == "pause":
            self._paused = True
            self._discard_turn = self._turn_future is not None
            self.loop.clear_queue()
            self._event("paused")
            (self.run_dir / PAUSED_FILE).write_text("")
        elif name == "resume":
            (self.run_dir / PAUSED_FILE).unlink(missing_ok=True)
            self._paused = False
            self._event("resumed_play")
        elif name == "turn_now":
            self._turn_now = True
        elif name == "reset":
            self._event("command_failed", name=name, error="console reset not supported by this emulator yet")
        elif name == "set_models":
            self._set_models(args)
        elif name == "say":
            text = args["text"].strip()[:CHAT_MAX_CHARS]
            if not text:
                self._event("command_failed", name=name, error="empty message")
                return
            self._operator_pending.append(self._record("operator", text))
            self._trim_pending()
            self._event("operator", text=text)
            self._turn_now = True  # react on the very next turn
        else:
            self._event("command_failed", name=name, error="unknown command")

    def _set_models(self, args: dict) -> None:
        changes = {k: args[a] for a, k in (("slow", "slow_model"), ("escalation", "escalation_model")) if args.get(a)}
        st = dataclasses.replace(self.slow_brain.settings, **changes)
        self.slow_brain.settings = st
        path = self.run_dir / "models.json"
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps({"slow": st.slow_model, "escalation": st.escalation_model}))
        os.replace(tmp, path)

    def _track_progress(self, obs) -> None:
        sig = self.stuck.signature(obs.frame)
        self._last_sig = sig
        named = {n: obs.memory.get(a) for n, a in self.notebook.named.items()}
        named_new = self._prev_named is not None and named != self._prev_named
        self._prev_named = named
        self._fresh = self._fresh or named_new
        new = [e for e in self.loop.pressed_log() if e[0] > self._last_press_frame]
        for frame_no, source, press in new:
            self._last_press_frame = frame_no
            self._aff_labels.append(label(press))
            self._actions.append(_fmt(press, source))
            self.stuck.on_press(press, self._fresh, self._fresh)
            if self._fresh:
                self.stuck.on_progress()
            self._fresh = False
        if self._fresh and not new:
            self.stuck.on_progress()
        for o in self.loop.outcome_log():  # a press's outcome is known once its window closes; the repeat trip needs it
            if o.frame > self._last_outcome_frame:
                self._last_outcome_frame = o.frame
                self.stuck.on_press_outcome(o.press, o.changed)
        self._poll_repeats()

    def _poll_repeats(self) -> None:
        for start, press, ran, stopped in self.loop.repeat_log():
            if start > self._last_repeat_frame:
                self._last_repeat_frame = start
                self._repeat_notes.append(repeat_note(press, ran, stopped))
                self._event("repeat", buttons=label(press), of=press.repeat, ran=ran, stopped=stopped)

    def _repeat_allowed(self, presses: list[Press]) -> list[Press]:
        if run_settings.load(self.run_dir)["repeat_presses"]:
            return presses
        return [dataclasses.replace(p, repeat=1) if p.repeat != 1 else p for p in presses]

    def _settled(self, obs) -> bool:
        """True once the press queue has been empty for the platform's settle frames (half a second: games take 5-25 frames to show a press; docs/measurements/2026-11-av-sync.md). Counting from the
        frame the bot first saw it empty also covers the game thread popping the last frame
        before stepping it."""
        if self.loop.pending():
            self._idle_from = None
            return False
        if self._idle_from is None:
            self._idle_from = obs.frame_no
        return obs.frame_no - self._idle_from >= self.platform.settle_frames

    def _track_running_turn(self, obs) -> None:
        if self._turn_future is None:
            return
        self._start_early_presses(obs)
        self._settled(obs)  # keep the settle clock running, so presses started early settle while the reply finishes

    def _end_idle(self, obs) -> None:
        """Close the running turn's idle window: its start memory paired with the memory now, before its first press."""
        start, self._idle_start = self._idle_start, None
        if start is None:
            return
        frame_no, memory = start
        if self._last_press_frame >= frame_no or self.loop.pending():  # something was pressed meanwhile (fast loop): not idle
            return
        now = dict(obs.memory)
        before = {a: v for a, v in memory.items() if a in now and now[a] != v}
        self._idle_memory.append((before, {a: now[a] for a in before}))

    def _start_early_presses(self, obs) -> None:
        """Presses a running turn handed over before its reply finished: start them now, once."""
        if self._early is None:
            return
        while True:
            try:
                presses, thought = self._early.get_nowait()
            except queue.Empty:
                return
            if self._early_started or self._discard_turn or self._paused or not presses:
                continue
            self._end_idle(obs)
            self.loop.clear_queue()  # the answer replaces whatever was queued from an older screen
            submitted = self._repeat_allowed(presses)
            self._early_batch = self.loop.submit(submitted, "slow")
            self._idle_from = None
            self._early_started = True
            # the overlay learns of the turn now, not when the reply ends (the turn event comes later)
            self._event("turn_early", thought=thought if isinstance(thought, str) else "", buttons=[shown(p) for p in submitted],
                        frames=[(p.hold + p.wait) * p.repeat for p in submitted])

    def _want_turn(self, obs, t: float) -> bool:
        if time.monotonic() < self._retry_at:  # backoff after a failed turn holds even for turn_now
            return False
        fast_active = self.fast_loop is not None and self.notebook.fast is not None
        if fast_active:  # the fast loop keeps the queue busy, so these triggers cannot wait for a settle
            return (self._turn_now or self._stuck_pending or t - self._last_turn_t >= self.turn_every_s
                    or self._handed_back)
        # every trigger waits until the last presses have run and shown; a settled queue starts the turn itself
        return self._settled(obs)

    def _start_turn(self, obs, t: float) -> None:
        if err := self.history.poll():  # a stalled or failing archive is reported even between records
            self._event_quiet("history_failed", error=err)
        fp = fingerprint(obs.frame)
        visit = self.screens.visit(fp)
        if visit.new:
            self.stuck.on_progress()  # reaching a screen never seen before is progress
        try:
            self.screens.save()
        except OSError as e:
            self._event_quiet("screens_save_failed", error=repr(e))
        stuck_escalate = self._stuck_pending and self.stuck.escalate()
        if stuck_escalate:
            self.notebook.halve_votes(keep_start=run_settings.load(self.run_dir)["halve_keeps_start"])  # a long stuck stretch wears down the entries that led there
        stuck = self._stuck_pending
        self._stuck_pending = self._handed_back = self._turn_now = False
        self._last_turn_t = t
        new, self._operator_pending = self._operator_pending[:MAX_PER_TURN], self._operator_pending[MAX_PER_TURN:]
        self._operator_inflight = new
        escalate = stuck_escalate or bool(new)  # operator turns get the stronger model too
        reflect = (not new and self._since_reflect >= REFLECT_EVERY and run_settings.load(self.run_dir)["reflect"])
        self._turn_reflect = reflect
        self.loop.measure_regions = bool(run_settings.load(self.run_dir)["press_locations"])
        if self._fixed_ref is not None:  # the picture between the last two turn starts: settled frames, not the presses' mid-step windows
            changed = not np.array_equal(self._fixed_ref, obs.frame)
            self.fixed_region.add(changed, fixed_cells(self._fixed_ref, obs.frame, self.platform.grid_px) if changed else None)
        self._fixed_ref = obs.frame.copy()  # every turn start, so a failed or discarded turn does not count its scroll twice
        strong = escalate or reflect  # a review turn uses the stronger model without being an escalation
        self._turn_escalated = strong
        q = queue.SimpleQueue()
        self._early, self._early_started = q, False
        self._early_batch = None
        if escalate:
            self._event("escalate", **({"reason": "operator"} if new else {}))
        s = getattr(self.slow_brain, "settings", None)
        model = getattr(s, "escalation_model" if strong else "slow_model", None)
        screen_changed = self._last_sig != self._last_turn_sig
        key = action_key(self._aff_labels)
        if self._aff_prev is not None and key is not None:  # what the last turn's presses led to
            self.affordances.record(self._aff_prev, key, outcome(self._aff_prev, fp, visit.new, screen_changed),
                                    pressed=pressed_buttons(self._aff_labels))
            try:
                self.affordances.save()
            except OSError as e:
                self._event_quiet("affordances_save_failed", error=repr(e))
        self._aff_prev, self._aff_labels = fp, []
        press_outcomes = None  # the previous turn's presses: did the screen change over each one (run setting press_outcomes)
        if self._outcomes_for is not None:
            outs = [o for o in self.loop.outcome_log() if o.batch == self._outcomes_for]
            got = tuple(o.changed for o in outs)
            # grid boxes per press; unknown (None) when any press was not measured, e.g. press_locations was switched on mid-turn
            regions = tuple((o.changed, o.regions, o.most) for o in outs) if all(o.measured for o in outs) else None
            if self._turns and len(got) == len(self._turns[-1].buttons):
                press_outcomes = got
                self._turns[-1] = dataclasses.replace(self._turns[-1], press_outcomes=got, press_regions=regions)
            self._outcomes_for = None
        self._event("turn_start", model=model, escalated=strong, screen_changed=screen_changed,
                    screen_new=visit.new, screen_seen=visit.seen_before,
                    press_outcomes=None if press_outcomes is None else list(press_outcomes))
        try:
            png = self.run_dir / "turn.png"
            tmp = png.with_name("turn.tmp.png")
            tmp.write_bytes(grid_png(obs.frame, every=self.platform.grid_px))
            os.replace(tmp, png)
        except Exception as e:  # the debug image must not stop the turn
            self._event_quiet("turn_png_failed", error=repr(e))
        memory = dict(obs.memory)
        settled = self._idle_from is not None and obs.frame_no - self._idle_from >= self.platform.settle_frames
        self._idle_start = (obs.frame_no, memory) if settled else None  # a press still showing is not idle
        new_ids = {id(e) for e in new}
        history = [e for e in self._chat if id(e) not in new_ids]
        self._since_delivery += 1  # this turn's start; reset when a message is delivered
        last = next((e["text"] for e in reversed(self._chat)
                     if e["from"] == "operator" and e["t"] <= self._delivered_upto), "")  # the newest delivered message
        expired = self._since_delivery > OPERATOR_LATEST_TURNS
        latest = "" if new or expired else last
        if not new and last and expired:  # the conversation leaves the prompt with its newest delivered message
            history = []
        if last and expired and not self._expired_logged:
            self._expired_logged = True
            self._event("operator_expired", text=last, shown_turns=self._since_delivery - 1)
        if self._turns and self._turns[-1].screen_changed is None:  # the screen since that turn is now known
            self._turns[-1] = dataclasses.replace(self._turns[-1], screen_changed=screen_changed)
        self._poll_repeats()  # outcomes that arrived since the last turn belong to the previous turn's presses
        if self._repeat_notes:
            if self._turns:
                self._turns[-1] = dataclasses.replace(self._turns[-1], repeats=self._turns[-1].repeats + tuple(self._repeat_notes))
            self._repeat_notes = []
        self.odometer.add(self.motion.take(), self.notebook.goal)  # the move since the last turn screen, under the goal in effect now
        spot = self.progress.spot  # game facts (owner ruling 2026-11-10): shown only, never fed to the stuck flag or action memory
        if spot is not None:
            self.dwell.add(t, *spot)
        previous_now = self._screen_now_text if run_settings.load(self.run_dir)["screen_now"] else ""
        self._screen_now_text = ""  # shown once
        inp = TurnInput(
            obs=obs,
            platform=self.platform,
            previous_memory=self._prev_turn_memory,
            recent_memory=list(self._recent),
            idle_memory=list(self._idle_memory),
            notebook=copy.deepcopy(self.notebook),  # the fast loop may edit ours while the turn runs
            actions=list(self._actions),
            screen_changed=screen_changed,
            stuck=stuck,
            read_results=serve_reads(memory, self._reads, self.platform.address_digits),
            feedback=self._feedback,
            recent_turns=list(self._turns),
            operator_new=[e["text"] for e in new],
            operator_history=[(e["from"], e["text"]) for e in history],
            operator_latest=latest,
            operator_latest_turns=OPERATOR_LATEST_TURNS - self._since_delivery if latest else 0,
            run_dir=self.run_dir,
            on_presses=lambda presses, thought: q.put((presses, thought)),
            screen_visit=visit,
            affordances=self.affordances.lookup(fp),
            goal_age=self.stuck.goal_age,
            goal_trips=self.stuck.goal_trips,
            stuck_reason=self.stuck.reason if stuck else None,
            stuck_count=self.stuck.count() if stuck else 0,
            motion=self.odometer.summary(),
            fixed_region=self.fixed_region.region(),
            game_facts=list(self.progress.facts),
            dwell=self.dwell.summary() if spot is not None else None,
            previous_frame=self._seen_frame,
            reflect=reflect,
            previous_now=previous_now,
        )
        self._last_turn_sig, self._prev_turn_memory = self._last_sig, memory
        self._recent.append(memory)
        self._reads, self._feedback = [], []
        self._turn_frame = obs.frame
        self._turn_costs = []
        self._turn_future = _submit_daemon(self.slow_brain.take_turn, inp, strong)

    def _archive_turn(self, d, error: str | None = None) -> None:
        """Record the finished turn's prompt, answer and frame in the history archive."""
        p = getattr(d, "prompt", None)
        if not isinstance(p, dict):
            return
        err = self.history.append_turn(
            t=p["t"], model=d.model or None, escalated=self._turn_escalated, system=p["system"],
            user=p["user"], frame=self._turn_frame, answer=getattr(d, "answer", None),
            latency_s=d.latency_s, prompt_tokens=d.prompt_tokens,
            completion_tokens=d.completion_tokens, error=error,
            ttft_s=getattr(d, "ttft_s", None), finish_reason=getattr(d, "finish_reason", None))
        if err:
            self._event_quiet("history_failed", error=err)

    def _finish_turn(self, obs) -> None:
        cost = sum(self._turn_costs)
        self._turn_costs = []
        if cost > 0:
            if err := self.spend.add(cost):
                self._event_quiet("spend_save_failed", error=err)
        self._end_idle(obs)  # a no-op once early presses closed it
        fut, self._turn_future = self._turn_future, None
        early_started, self._early, self._early_started = self._early_started, None, False
        early_batch, self._early_batch = self._early_batch, None
        inflight, self._operator_inflight = self._operator_inflight, []
        if self._discard_turn:  # paused while this turn ran: its presses describe an old screen
            self._discard_turn = False
            self._requeue(inflight, failed=False)
            self._event("turn_discarded", reason="paused")
            d = fut.result() if fut.exception() is None else None
            if d is not None:
                self._archive_turn(d, error="discarded: paused")
            return
        try:
            d = fut.result()
        except Exception as e:
            self._requeue(inflight, failed=True)
            self._fail(f"{type(e).__name__}: {e}")
            return
        if any(p.startswith("planner call failed") for p in d.problems):
            self._requeue(inflight, failed=True)
            self._archive_turn(d, error="; ".join(d.problems))
            self._fail("; ".join(d.problems))
            return
        self._fails = 0
        self._retry_at = 0.0
        self._screen_now_text = getattr(d, "now", "")  # shown on the next turn only
        self._archive_turn(d)
        if self._turn_reflect:  # a review turn never presses, whatever its reply held
            d.presses = []
            self._since_reflect = 0
        else:
            self._since_reflect += 1
        self._seen_frame = self._turn_frame
        errors = self.notebook.apply(d.ops, time.time())
        dropped = self.notebook.enforce_cap()
        if dropped:
            self._event("notebook_drop", ids=dropped)
        if d.ops:
            try:
                self.notebook.save(self.run_dir / "notebook.json")
            except OSError as e:
                self._event_quiet("notebook_save_failed", error=repr(e))
        self._feedback = d.problems + errors + self._feedback  # plus fast-loop problems that arrived while the turn ran
        self._reads = d.reads
        d.presses = self._repeat_allowed(d.presses)  # before the submit and the labels, so both match what runs
        batch = early_batch if early_started else None
        if d.presses and not early_started:
            self.loop.clear_queue()  # the answer replaces whatever was queued from an older screen
            batch = self.loop.submit(d.presses, "slow")
            self._idle_from = None
        self._handed_back = False
        buttons = [shown(p) for p in d.presses]
        notebook_ops = [describe_op(o) for o in d.ops]
        applied = [s for s, ok in zip(notebook_ops, self.notebook.last_applied) if ok]  # refused ops shown back got copied forward
        self._turns.append(Turn(d.thought, buttons, d.expect, None, applied, self.notebook.goal or ""))
        self._outcomes_for = batch  # filled in at the next turn start
        self.stuck.on_turn(self.notebook.goal or "")
        if inflight:  # delivered: after a restart, operator lines up to this time are no longer pending
            now, upto = time.time(), max(e["t"] for e in inflight)
            self._append_chat_line({"t": now, "from": "delivered", "upto": upto})
            self._delivered_t, self._delivered_upto = now, max(self._delivered_upto, upto)
            self._since_delivery, self._expired_logged = 0, False
        reply = d.reply.strip()[:CHAT_MAX_CHARS]
        if reply:
            self._record("pimlo", reply)
            self._event("reply", text=reply)
        if self._turn_reflect:
            self._event("reflect", ops=len(d.ops))
        self._event("turn", thought=d.thought, presses=len(d.presses),
                    buttons=buttons, expect=d.expect, notebook_ops=notebook_ops, ops=len(d.ops), model=d.model,
                    latency_s=d.latency_s, ttft_s=getattr(d, "ttft_s", None),
                    finish_reason=getattr(d, "finish_reason", None),
                    prompt_tokens=d.prompt_tokens, completion_tokens=d.completion_tokens,
                    problems=self._feedback, escalated=self._turn_escalated, goal=self.notebook.goal or None,
                    cost_usd=round(cost, 6))

    def _fail(self, error: str) -> None:
        self._fails += 1
        delay = min(BACKOFF_START_S * 2 ** (self._fails - 1), BACKOFF_MAX_S)
        self._retry_at = time.monotonic() + delay
        self._event("turn_failed", error=error, retry_in_s=delay)

    def _fast_step(self, obs) -> None:
        out = self.fast_loop.step(self.notebook, obs.memory)
        if out.press is not None:
            self.loop.submit([out.press], "fast")
            self._idle_from = None
            self._event("fast", buttons=sorted(out.press.buttons), probs=out.probs, latency_ms=out.latency_ms)
        else:
            self._handed_back = True
            if out.handback and out.handback.startswith("bad question: "):
                self._feedback.append("your fast question was cleared: " + out.handback[len("bad question: "):])
            self._event("handback", reason=out.handback)


def _integration_dir(s, integration_dir: Path | None) -> Path:
    """The game's integration folder: the one given, else the folder named after s.game in the integration roots."""
    if integration_dir is not None:
        return integration_dir
    game = find_game(s.game, s.rom_path.parent)
    if game is None:
        from pimlo.emulator import RomError

        raise RomError(f"no integration folder named {s.game!r} in {[str(r) for r in game_roots()]}")
    return game.integration_dir


def build_parts(s, no_laya: bool, integration_dir: Path | None = None, run_dir: Path | None = None):
    """Emulator, slow brain and (unless no_laya) fast loop; shared by bot.main and service.main. With run setting
    emulator_service on in run_dir, the core runs in its own supervised process (read once here: a flip applies
    on the next restart)."""
    from pimlo.planner_client import PlannerClient
    from pimlo.slow_brain import SlowBrain

    idir = _integration_dir(s, integration_dir)
    if run_dir is not None and run_settings.load(Path(run_dir))["emulator_service"]:
        from pimlo.emulator_service import ServiceEmulator
        # the run's own battery file: loaded at power-on only (owner ruling D3, 2026-11-12)
        emu = ServiceEmulator(s.game, idir, s.rom_path, s.data_dir / "work", save_ram_path=Path(run_dir) / "battery.srm")
    else:
        from pimlo.emulator import RetroEmulator
        emu = RetroEmulator(s.game, idir, s.rom_path, s.data_dir / "work")
    client = PlannerClient(s.planner_url, s.slow_model, s.bonsai_server_api_key, s.planner_timeout_s)
    fast_loop = None
    if not no_laya:
        from pimlo.fast_loop import FastLoop
        from pimlo.laya_client import Decider
        fast_loop = FastLoop(Decider(s.laya_bundle), emu.platform)
    return emu, SlowBrain(client, s), fast_loop


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pimlo.bot")
    ap.add_argument("--minutes", type=float, default=None, help="game minutes to play (default: forever)")
    ap.add_argument("--turns", type=int, default=None, help="finished turns to play, then stop (default: no limit)")
    ap.add_argument("--fast", action="store_true", help="run faster than real time")
    ap.add_argument("--no-laya", action="store_true", help="no fast loop; slow brain only")
    ap.add_argument("--run-dir", type=Path, default=None)
    ap.add_argument("--integration-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    from pimlo.config import load_settings

    s = load_settings()
    run_dir = args.run_dir or s.data_dir / "run"
    emu, brain, fast_loop = build_parts(s, args.no_laya, args.integration_dir, run_dir=run_dir)
    probe = load_probe(_integration_dir(s, args.integration_dir))
    bot = Bot(emu, brain, fast_loop, run_dir, realtime=not args.fast,
              progress_probe=probe, spend=Spend(s.data_dir / "spend.json", run_dir.name))
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # like Ctrl-C: run's finally cleans up
    try:
        bot.run(args.minutes * 60 if args.minutes else None, max_turns=args.turns)
    except GameLoopError as e:
        print(f"fatal: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
