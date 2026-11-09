"""Audio bus: a memory-mapped ring buffer of game sound, handed from the bot to the streamer.

The bot appends every stepped frame's stereo samples to a fixed-size ring in a file. Each reader
keeps its own read position, so the writer never waits. A reader more than MAX_LAG_S behind jumps
forward to TARGET_LAG_S behind the writer, so sound stays close to live. A reader with nothing new
gets silence, so a stall shows as a gap rather than a hang.
A reader that wants only the audio it has not yet seen, with no padding, calls read_new.
"""

import mmap
import os
import struct
from pathlib import Path

import numpy as np

_HEADER = struct.Struct("<QI4x")  # total stereo frames ever written (u64), sample rate (u32)
_HDR_SIZE = _HEADER.size  # 16
CAP = 1 << 16  # stereo frames in the ring (2 s at 32768 Hz)
TARGET_LAG_S, MAX_LAG_S = 0.05, 0.25
_SIZE = _HDR_SIZE + CAP * 4


class AudioBus:
    def __init__(self, path: Path, create: bool, rate: int = 0) -> None:
        self._path = Path(path)
        if create:
            # Never shrink: a reader may have the file mapped. Only grow it, then zero the header
            # so stale audio from an old run is never read.
            fd = os.open(self._path, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                if os.fstat(fd).st_size < _SIZE:
                    os.ftruncate(fd, _SIZE)
                self._mm = mmap.mmap(fd, _SIZE, access=mmap.ACCESS_WRITE)
            finally:
                os.close(fd)
            _HEADER.pack_into(self._mm, 0, 0, rate)
        else:
            with self._path.open("rb") as f:
                self._mm = mmap.mmap(f.fileno(), _SIZE, access=mmap.ACCESS_READ)
        self._pos: int | None = None  # reader only

    @property
    def rate(self) -> int:
        return _HEADER.unpack_from(self._mm, 0)[1]

    def write(self, samples: np.ndarray) -> None:
        n_all = len(samples)
        if n_all == 0:
            return
        total, rate = _HEADER.unpack_from(self._mm, 0)
        dropped = max(0, n_all - CAP)  # a write bigger than the ring keeps only its newest frames
        samples = samples[dropped:]
        n = len(samples)
        start = (total + dropped) % CAP
        ring = np.ndarray((CAP, 2), dtype=np.int16, buffer=self._mm, offset=_HDR_SIZE)
        first = min(n, CAP - start)
        ring[start:start + first] = samples[:first]
        ring[:n - first] = samples[first:]
        del ring
        _HEADER.pack_into(self._mm, 0, total + n_all, rate)  # data first, then the counter

    def read_new(self, max_n: int = CAP // 2) -> np.ndarray:
        total, rate = _HEADER.unpack_from(self._mm, 0)
        if rate == 0:
            return np.zeros((0, 2), dtype=np.int16)
        if self._pos is None or total < self._pos or total - self._pos > int(MAX_LAG_S * rate):
            self._pos = max(0, total - int(TARGET_LAG_S * rate))
        take = min(max_n, total - self._pos)
        out = np.zeros((take, 2), dtype=np.int16)
        if take > 0:
            ring = np.ndarray((CAP, 2), dtype=np.int16, buffer=self._mm, offset=_HDR_SIZE)
            start = self._pos % CAP
            first = min(take, CAP - start)
            out[:first] = ring[start:start + first]
            out[first:] = ring[:take - first]
            del ring
        self._pos += take
        return out

    def read(self, n: int) -> np.ndarray:
        got = self.read_new(n)
        out = np.zeros((n, 2), dtype=np.int16)
        out[:len(got)] = got
        return out

    def close(self) -> None:
        self._mm.close()
