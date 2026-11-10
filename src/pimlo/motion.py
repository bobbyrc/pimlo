"""Dead reckoning from pixels: how far the view scrolled between frames. Game-agnostic: no game data."""

import inspect
from dataclasses import dataclass

import numpy as np

from pimlo.screen import grid_png

CELL_PX: int = inspect.signature(grid_png).parameters["every"].default  # the grid overlay's cell size, in game pixels (16)
MIN_PEAK = 0.1  # a frame pair whose correlation peak is below this is a complete screen change (to be tuned by measurement)
STRIDE = 4  # compare every 4th frame: shifts of 1 px between consecutive frames are too small to read reliably
FLAT_STD = 2.0  # a frame whose grey levels have a standard deviation below this is flat (blank/fade) and carries no position


def _grey(frame: np.ndarray) -> np.ndarray:
    f = np.asarray(frame, dtype=np.float32)
    return f.mean(axis=2) if f.ndim == 3 else f


def _is_flat(grey: np.ndarray) -> bool:
    return float(grey.std()) < FLAT_STD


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
    fa = np.fft.rfft2(ga - ga.mean())
    fb = np.fft.rfft2(gb - gb.mean())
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
    """Accumulates the view's motion between turns. Compares every `stride`-th informative (non-flat)
    frame with the previously compared one, so slow scrolling is read over several frames.
    take() first compares any frames fed since the last comparison, so nothing is lost at a turn boundary."""

    def __init__(self, min_peak: float = MIN_PEAK, stride: int = STRIDE) -> None:
        self.min_peak = min_peak
        self.stride = stride
        self._prev: np.ndarray | None = None  # last compared informative frame
        self._last: np.ndarray | None = None  # newest informative frame not yet compared
        self._count = 0  # informative frames fed since _prev was set
        self._dx = 0
        self._dy = 0
        self._walked = 0
        self._cut = False

    def feed(self, frame: np.ndarray) -> None:
        if _is_flat(_grey(frame)):
            return
        if self._prev is None:
            self._prev = np.array(frame)
            return
        self._last = np.array(frame)
        self._count += 1
        if self._count >= self.stride:
            self._compare()

    def _compare(self) -> None:
        if self._last is None:
            return
        s = frame_shift(self._prev, self._last)
        if s is None:
            self._last = None
            return
        dx, dy, peak = s
        if peak < self.min_peak:
            self._dx = self._dy = self._walked = 0
            self._cut = True
        else:
            self._dx += dx
            self._dy += dy
            self._walked += abs(dx) + abs(dy)
        self._prev = self._last
        self._last = None
        self._count = 0

    def take(self) -> Move:
        self._compare()
        move = Move(self._dx, self._dy, self._walked, self._cut)
        self._dx = self._dy = self._walked = 0
        self._cut = False
        return move
