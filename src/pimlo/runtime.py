"""Game thread: the only code that touches the emulator (stable-retro is not thread-safe).

Other threads submit presses and requests, and read the latest published observation.
"""

import logging
import threading
import time
from collections import deque
from concurrent.futures import Future
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np

from pimlo.buttons import Press
from pimlo.memory import snapshot_memory
from pimlo.motion import change_regions


@dataclass(frozen=True)
class PressOutcome:
    """Whether the screen changed over one press (see GameLoop.outcome_log)."""
    batch: int      # the batch id submit() returned
    changed: bool   # the screen just before the next press (or, after the last press, once the queue has been idle repeat_settle frames) differs from the screen just before this press
    frame: int      # frame_no of the press's first frame: equals that press's pressed_log() entry's frame_no
    press: Press
    regions: tuple[tuple[int, int, int, int], ...] = ()  # grid-cell boxes that changed over the press (motion.change_regions); () when unchanged or when most is True
    most: bool = False  # the change covered most of the screen or too many places (motion.change_regions)
    measured: bool = False  # True when the game loop measured regions for this press (GameLoop.measure_regions was on)


class _Repeat:
    """One repeated press in the queue: its reference screen and where it started."""

    def __init__(self, press: Press):
        self.press = press
        self.ref: np.ndarray | None = None  # screen before the current repetition
        self.start = -1  # frame_no of the press's first frame


class GameLoopError(RuntimeError):
    """The game thread died; the original exception is chained."""


@dataclass(frozen=True)
class Observation:
    frame_no: int
    frame: np.ndarray
    memory: Mapping[int, int]
    queued_frames: int


class GameLoop:
    def __init__(self, emu, realtime: bool = True, publish_memory_every: int = 1,
                 audio_sink: Callable[[np.ndarray], None] | None = None):
        self.emu = emu
        self.realtime = realtime
        self.publish_memory_every = publish_memory_every
        self.audio_sink = audio_sink
        self.measure_regions = False  # set by the bot each turn from run setting press_locations; a plain bool, read on the game thread
        self.platform = emu.platform  # the console's buttons, timing and memory
        self.thread_ident: int | None = None
        self._lock = threading.Lock()
        # (buttons, (source, press) on a press's first frame else None, _Repeat or None,
        #  repetition number on a repeat's last frame else 0, batch id from submit)
        self._queue: deque[tuple[frozenset[str], tuple[str, Press] | None, _Repeat | None, int, int]] = deque()
        self._batch = 0
        self._outcome: tuple[int, np.ndarray, int, Press] | None = None  # (batch, screen just before the press, its first frame_no, the press) of the press whose outcome is still open
        self._idle = 0  # frames stepped in a row with an empty queue
        self._log: deque[tuple[int, str, Press]] = deque(maxlen=200)
        self._repeat_log: deque[tuple[int, Press, int, str]] = deque(maxlen=200)
        self._outcome_log: deque[PressOutcome] = deque(maxlen=200)
        self._requests: deque[tuple[Future, object]] = deque()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="game", daemon=True)
        self._obs: Observation | None = None
        self._running = False
        self.error: BaseException | None = None

    def alive(self) -> bool:
        return self._thread.is_alive()

    def _check(self) -> None:
        if self.error is not None:
            raise GameLoopError(f"game thread died: {self.error!r}") from self.error

    def start(self) -> None:
        self._running = True
        self._thread.start()
        self._ready.wait()
        self._check()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def submit(self, presses: list[Press], source: str) -> int:
        """Queue presses; returns the batch id that outcome_log reports them under."""
        for p in presses:
            p.validate(self.platform)
        with self._lock:
            self._batch += 1
            batch = self._batch
        items = []
        for p in presses:
            if p.repeat == 1:
                frames = [p.buttons] * p.hold + [frozenset()] * p.wait
                items += [(b, (source, p) if i == 0 else None, None, 0, batch) for i, b in enumerate(frames)]  # marker on the press's first frame
                continue
            group = _Repeat(p)
            rep = [p.buttons] * p.hold + [frozenset()] * max(p.wait, self.platform.repeat_settle)
            for k in range(1, p.repeat + 1):
                for i, b in enumerate(rep):
                    first = (source, p) if k == 1 and i == 0 else None
                    check = k if i == len(rep) - 1 else 0
                    items.append((b, first, group, check, batch))
        with self._lock:
            self._queue.extend(items)
        return batch

    def pending(self) -> int:
        with self._lock:
            return len(self._queue)

    def clear_queue(self) -> None:
        with self._lock:
            self._queue.clear()

    def latest(self) -> Observation:
        self._ready.wait()
        self._check()
        return self._obs

    def pressed_log(self) -> list[tuple[int, str, Press]]:
        with self._lock:
            return list(self._log)

    def repeat_log(self) -> list[tuple[int, Press, int, str]]:
        """Finished repeats: (first frame_no, press, repetitions run, "unchanged" or "limit")."""
        with self._lock:
            return list(self._repeat_log)

    def outcome_log(self) -> list[PressOutcome]:
        """Finished presses, oldest first: batch id from submit, whether the screen changed over the press, its first frame_no and the press (a repeat press appears once)."""
        with self._lock:
            return list(self._outcome_log)

    def request_snapshot(self) -> Future:
        return self._request(self.emu.snapshot)

    def request_restore(self, blob: bytes) -> Future:
        return self._request(lambda: self.emu.restore(blob))

    def _request(self, fn) -> Future:
        fut: Future = Future()
        with self._lock:
            if not self._running:
                raise RuntimeError("game loop not running")
            self._requests.append((fut, fn))
        return fut

    def _publish(self, frame_no: int) -> None:
        if frame_no % self.publish_memory_every == 0 or self._obs is None:
            memory = snapshot_memory(self.emu.read_memory, self.platform.regions)
        else:
            memory = self._obs.memory
        with self._lock:
            queued = len(self._queue)
        frame = np.array(self.emu.frame())  # copy: the emulator may reuse its buffer
        frame.setflags(write=False)
        self._obs = Observation(frame_no, frame, memory, queued)

    def _serve_requests(self) -> None:
        while True:
            with self._lock:
                if not self._requests:
                    return
                fut, fn = self._requests.popleft()
            try:
                fut.set_result(fn())
            except Exception as e:
                fut.set_exception(e)

    def _run(self) -> None:
        try:
            self._loop()
        except BaseException as e:
            self.error = e
        finally:
            with self._lock:
                self._running = False
                pending, self._requests = list(self._requests), deque()
            for fut, _ in pending:
                fut.set_exception(self.error or RuntimeError("game loop not running"))
            self._ready.set()

    def _check_repeat(self, group: _Repeat, k: int) -> None:
        """After repetition k: stop if the screen did not change over it, or if it was the last one."""
        cur = self.emu.frame()
        same = np.array_equal(cur, group.ref)
        if not same and k < group.press.repeat:
            group.ref = np.array(cur)
            return
        with self._lock:
            self._repeat_log.append((group.start, group.press, k, "unchanged" if same else "limit"))
            if same:  # drop the repetitions that would only press again
                while self._queue and self._queue[0][2] is group:
                    self._queue.popleft()

    def _close_outcome(self, cur: np.ndarray) -> None:
        """End the open press's window at screen cur: log whether the screen changed over it."""
        if self._outcome is None:
            return
        batch, ref, frame, press = self._outcome
        self._outcome = None
        changed = not np.array_equal(cur, ref)
        measured = self.measure_regions  # read once: the bot may flip it between turns
        # the region work only runs for presses that changed the screen, and only while press_locations is on
        regions, most = change_regions(ref, cur, self.platform.grid_px) if changed and measured else ((), False)
        outcome = PressOutcome(batch, changed, frame, press, regions, most, measured)
        with self._lock:
            self._outcome_log.append(outcome)

    def _loop(self) -> None:
        self.thread_ident = threading.get_ident()
        frame_no = 0
        self._publish(frame_no)
        self._ready.set()
        step = 1 / self.platform.fps
        deadline = time.perf_counter()
        while not self._stop.is_set():
            self._serve_requests()
            with self._lock:
                popped = bool(self._queue)
                buttons, first, group, check, batch = self._queue.popleft() if popped else (frozenset(), None, None, 0, 0)
                if first:
                    self._log.append((frame_no, *first))
            if first:  # a press starts: the open one's window ends on this same screen
                cur = np.array(self.emu.frame())  # copy, before this press moves the screen
                self._close_outcome(cur)
                self._outcome = (batch, cur, frame_no, first[1])
            if group is not None and group.ref is None:
                group.ref = np.array(self.emu.frame())  # copy, before this repetition moves the screen
                group.start = frame_no
            self.emu.step(buttons)
            if self.audio_sink is not None:
                try:
                    self.audio_sink(self.emu.audio())
                except Exception:
                    self.audio_sink = None  # stream audio must never stop the game
                    logging.getLogger(__name__).exception("audio_sink_failed")
            frame_no += 1
            if check:
                self._check_repeat(group, check)
            self._idle = 0 if popped else self._idle + 1
            if self._outcome is not None and self._idle >= self.platform.repeat_settle:
                self._close_outcome(self.emu.frame())  # the last press of a batch, once the screen has had time to show it
            self._publish(frame_no)
            if self.realtime:
                deadline += step
                now = time.perf_counter()
                if now - deadline > 0.25:  # fell far behind: don't sprint to catch up
                    deadline = now
                elif deadline > now:
                    time.sleep(deadline - now)
            else:
                time.sleep(0)  # yield the GIL each frame: a free-running loop otherwise starves the bot's threads
