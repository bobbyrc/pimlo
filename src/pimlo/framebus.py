"""Frame bus: a memory-mapped file that hands the latest game frame from the bot to the streamer.

One writer (the bot) and any number of readers (the streamer). The writer bumps a sequence
counter to an odd value while it copies pixels, then to an even value when done. A reader
copies the frame and keeps it only if the counter was even and unchanged before and after.
"""

import mmap
import os
import struct
from pathlib import Path

import numpy as np

_HEADER = struct.Struct("<QII")  # seq, h, w
_HDR_SIZE = _HEADER.size  # 16
_MAX_RETRIES = 5


class FrameBus:
    MAX_H, MAX_W = 480, 640
    _SIZE = _HDR_SIZE + MAX_H * MAX_W * 3

    def __init__(self, path: Path, create: bool) -> None:
        self._path = Path(path)
        if create:
            # Never truncate: a reader may have the file mapped. Only grow it, then zero the header
            # so a stale frame from an old run is never read.
            fd = os.open(self._path, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                if os.fstat(fd).st_size != self._SIZE:
                    os.ftruncate(fd, self._SIZE)
                self._mm = mmap.mmap(fd, self._SIZE, access=mmap.ACCESS_WRITE)
            finally:
                os.close(fd)
            _HEADER.pack_into(self._mm, 0, 0, 0, 0)
        else:
            with self._path.open("rb") as f:
                self._mm = mmap.mmap(f.fileno(), self._SIZE, access=mmap.ACCESS_READ)
        self._last: np.ndarray | None = None

    def write(self, frame: np.ndarray) -> None:
        h, w, c = frame.shape
        if c != 3 or h > self.MAX_H or w > self.MAX_W:
            raise ValueError(f"frame shape {frame.shape} does not fit {self.MAX_H}x{self.MAX_W}x3")
        if h == 0 or w == 0:  # an empty frame would be published as-is and crash readers; keep the last
            return
        seq, _, _ = _HEADER.unpack_from(self._mm, 0)
        _HEADER.pack_into(self._mm, 0, seq + 1, h, w)  # odd: write in progress
        view = np.ndarray((h, w, 3), dtype=np.uint8, buffer=self._mm, offset=_HDR_SIZE)
        view[:] = frame
        del view
        _HEADER.pack_into(self._mm, 0, seq + 2, h, w)  # even: frame complete

    def seq(self) -> int:
        """Cheap change check for readers: sequence counter, no copy; 0 = nothing written yet."""
        return _HEADER.unpack_from(self._mm, 0)[0]

    def read(self) -> tuple[int, np.ndarray | None]:
        for _ in range(_MAX_RETRIES + 1):
            s1, h, w = _HEADER.unpack_from(self._mm, 0)
            if s1 == 0:
                return 0, None
            if s1 % 2:
                continue
            view = np.ndarray((h, w, 3), dtype=np.uint8, buffer=self._mm, offset=_HDR_SIZE)
            frame = np.array(view, copy=True)
            del view
            s2, _, _ = _HEADER.unpack_from(self._mm, 0)
            if s2 == s1:
                self._last = frame
                return s1, frame
        # shortcut: a writer kept going for every retry, so return the last stable frame
        # (possibly stale by one frame) rather than block the streamer.
        return _HEADER.unpack_from(self._mm, 0)[0], self._last

    def close(self) -> None:
        self._mm.close()
