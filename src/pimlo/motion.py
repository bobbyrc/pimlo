"""Dead reckoning from pixels: how far the view scrolled between frames. Game-agnostic: no game data."""

import inspect
from dataclasses import dataclass

import numpy as np

from pimlo.screen import grid_png

CELL_PX: int = inspect.signature(grid_png).parameters["every"].default  # the grid overlay's cell size, in game pixels (16)
MIN_PEAK = 0.1  # a frame pair whose correlation peak is below this is a complete screen change (to be tuned by measurement)
FLAT_STD = 2.0  # a frame whose grey levels have a standard deviation below this is flat (blank/fade) and carries no position

_WINDOWS: dict[tuple[int, int], np.ndarray] = {}


def _grey(frame: np.ndarray) -> np.ndarray:
    f = np.asarray(frame, dtype=np.float32)
    return f.mean(axis=2) if f.ndim == 3 else f


def _is_flat(grey: np.ndarray) -> bool:
    return float(grey.std()) < FLAT_STD


def _window(h: int, w: int) -> np.ndarray:
    win = _WINDOWS.get((h, w))
    if win is None:
        win = np.outer(np.hanning(h), np.hanning(w)).astype(np.float32)
        _WINDOWS[(h, w)] = win
    return win


def frame_shift(a: np.ndarray, b: np.ndarray) -> tuple[int, int, float] | None:
    """How far the view moved from frame a to frame b: (dx, dy, peak).
    dx > 0: the view moved right (the picture's content moved left); dy > 0: the view moved down.
    peak is the phase-correlation peak height, 0..1 (1 = identical frames).
    None when either frame is flat (no position information). Frames of different shapes give (0, 0, 0.0)."""
    if a.shape != b.shape:
        return (0, 0, 0.0)
    if np.array_equal(a, b):
        return (0, 0, 1.0)
    ga, gb = _grey(a), _grey(b)
    if _is_flat(ga) or _is_flat(gb):
        return None
    h, w = ga.shape
    win = _window(h, w)
    fa = np.fft.rfft2((ga - ga.mean()) * win)
    fb = np.fft.rfft2((gb - gb.mean()) * win)
    cross = fa * np.conj(fb)
    cross /= np.abs(cross) + 1e-9
    r = np.fft.irfft2(cross, s=(h, w))
    iy, ix = np.unravel_index(np.argmax(r), r.shape)
    peak = float(np.clip(r[iy, ix], 0.0, 1.0))
    if iy > h // 2:
        iy -= h
    if ix > w // 2:
        ix -= w
    return (int(ix), int(iy), peak)


@dataclass(frozen=True)
class Move:
    dx: int  # pixels, view moved right (+) / left (-)
    dy: int  # pixels, view moved down (+) / up (-)
    walked: int  # pixels, sum over frame pairs of abs(dx) + abs(dy)
    cut: bool  # the screen changed completely at least once in this interval; dx, dy, walked count only frame pairs after the last cut


class MotionTracker:
    def __init__(self, min_peak: float = MIN_PEAK) -> None:
        self.min_peak = min_peak
        self._prev: np.ndarray | None = None
        self._dx = 0
        self._dy = 0
        self._walked = 0
        self._cut = False

    def feed(self, frame: np.ndarray) -> None:
        if self._prev is None:
            if not _is_flat(_grey(frame)):
                self._prev = np.array(frame)
            return
        s = frame_shift(self._prev, frame)
        if s is None:
            return
        dx, dy, peak = s
        if peak < self.min_peak:
            self._dx = self._dy = self._walked = 0
            self._cut = True
        else:
            self._dx += dx
            self._dy += dy
            self._walked += abs(dx) + abs(dy)
        self._prev = np.array(frame)

    def take(self) -> Move:
        move = Move(self._dx, self._dy, self._walked, self._cut)
        self._dx = self._dy = self._walked = 0
        self._cut = False
        return move
