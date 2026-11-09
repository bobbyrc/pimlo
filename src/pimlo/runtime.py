"""Game thread: the only code that touches the emulator (stable-retro is not thread-safe).

Other threads submit presses and requests, and read the latest published observation.
"""

import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass

import numpy as np

from pimlo.buttons import Press
from pimlo.memory import REGIONS, snapshot_memory

FPS = 59.7275


@dataclass(frozen=True)
class Observation:
    frame_no: int
    frame: np.ndarray
    memory: dict[int, int]
    queued_frames: int


class GameLoop:
    def __init__(self, emu, realtime: bool = True, publish_memory_every: int = 1):
        self.emu = emu
        self.realtime = realtime
        self.publish_memory_every = publish_memory_every
        self.thread_ident: int | None = None
        self._lock = threading.Lock()
        # (buttons, (source, press) on a press's first frame else None)
        self._queue: deque[tuple[frozenset[str], tuple[str, Press] | None]] = deque()
        self._log: deque[tuple[int, str, Press]] = deque(maxlen=200)
        self._requests: deque[tuple[Future, object]] = deque()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="game", daemon=True)
        self._obs: Observation | None = None

    def start(self) -> None:
        self._thread.start()
        self._ready.wait()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()

    def submit(self, presses: list[Press], source: str) -> None:
        for p in presses:
            p.validate(self.emu.buttons)
        items = []
        for p in presses:
            items += [(p.buttons, (source, p) if i == 0 else None) for i in range(p.hold)]
            items += [(frozenset(), None)] * p.wait
        with self._lock:
            self._queue.extend(items)

    def clear_queue(self) -> None:
        with self._lock:
            self._queue.clear()

    def latest(self) -> Observation:
        self._ready.wait()
        return self._obs

    def pressed_log(self) -> list[tuple[int, str, Press]]:
        with self._lock:
            return list(self._log)

    def request_snapshot(self) -> Future:
        return self._request(self.emu.snapshot)

    def request_restore(self, blob: bytes) -> Future:
        return self._request(lambda: self.emu.restore(blob))

    def _request(self, fn) -> Future:
        fut: Future = Future()
        with self._lock:
            self._requests.append((fut, fn))
        return fut

    def _publish(self, frame_no: int) -> None:
        regions = REGIONS["GameBoy"]
        if frame_no % self.publish_memory_every == 0 or self._obs is None:
            memory = snapshot_memory(self.emu.read_memory, regions)
        else:
            memory = self._obs.memory
        with self._lock:
            queued = len(self._queue)
        self._obs = Observation(frame_no, self.emu.frame(), memory, queued)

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
        self.thread_ident = threading.get_ident()
        frame_no = 0
        self._publish(frame_no)
        self._ready.set()
        step = 1 / FPS
        deadline = time.perf_counter()
        while not self._stop.is_set():
            self._serve_requests()
            with self._lock:
                buttons, first = self._queue.popleft() if self._queue else (frozenset(), None)
                if first:
                    self._log.append((frame_no, *first))
            self.emu.step(buttons)
            frame_no += 1
            self._publish(frame_no)
            if self.realtime:
                deadline += step
                now = time.perf_counter()
                if now - deadline > 0.25:  # fell far behind: don't sprint to catch up
                    deadline = now
                elif deadline > now:
                    time.sleep(deadline - now)
        self._serve_requests()
