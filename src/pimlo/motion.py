"""Dead reckoning from pixels: how far the view scrolled between frames. Game-agnostic: no game data."""

import math
from collections import Counter, deque
from dataclasses import dataclass

import numpy as np

from pimlo.prompts import fill

MIN_PEAK = 0.1  # a frame pair whose correlation peak is below this is a complete screen change (to be tuned by measurement)
STRIDE = 4  # compare every 4th frame: shifts of 1 px between consecutive frames are too small to read reliably
FLAT_STD = 2.0  # a frame whose grey levels have a standard deviation below this is flat (blank/fade) and carries no position
WINDOW = 10  # turns the first sentence of the movement line covers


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
        self._blank = False  # a flat frame arrived after _prev: the next comparison is a complete change
        self._raw: np.ndarray | None = None  # the last frame fed, flat or not

    def feed(self, frame: np.ndarray) -> None:
        # most game frames repeat the previous one; skipping them avoids the grey conversion
        if self._raw is not None and np.array_equal(frame, self._raw):
            return
        self._raw = np.array(frame)
        if _is_flat(_grey(frame)):
            if self._prev is not None:
                self._blank = True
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
        if self._blank:
            # a fade to blank between two scenes is a scene change even when the scenes look alike (door/stair transitions)
            self._dx = self._dy = self._walked = 0
            self._cut = True
            self._blank = False
            self._prev = self._last
            self._last = None
            self._count = 0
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


@dataclass(frozen=True)
class MotionSummary:
    turns: int  # turns the first sentence covers (>= 1)
    dx: int  # pixels over those turns, view moved right (+)
    dy: int  # pixels, view moved down (+)
    walked: int  # pixels
    cut_ago: int | None  # set when the newest complete change is among those turns: turns since it (1 = during the last turn)
    span_turns: int  # turns since the anchor
    span_dx: int
    span_dy: int
    span_walked: int
    anchor: str | None  # "goal" (the goal was set), "cut" (the screen last changed completely), or None


class Odometer:
    """Per-turn moves for the movement line: the last WINDOW turns, and the moves since the goal was set or the screen last changed completely, whichever is later."""

    def __init__(self, window: int = WINDOW) -> None:
        self._moves: deque[Move] = deque(maxlen=window)
        self._goal: str | None = None
        self._started = False
        self._cut_ago: int | None = None
        self._span_turns = 0
        self._span_dx = 0
        self._span_dy = 0
        self._span_walked = 0
        self._anchor: str | None = None

    def _reset_span(self) -> None:
        self._span_turns = self._span_dx = self._span_dy = self._span_walked = 0

    def add(self, move: Move, goal: str | None) -> None:
        g = " ".join((goal or "").split())
        if not self._started:
            # after a restart the goal's start time is unknown, so no anchor
            self._started = True
            self._goal = g
        elif g != self._goal:
            self._goal = g
            self._reset_span()
            self._anchor = "goal" if g else None
        if move.cut:
            self._reset_span()
            self._anchor = "cut"
            self._cut_ago = 0
        self._span_turns += 1
        self._span_dx += move.dx
        self._span_dy += move.dy
        self._span_walked += move.walked
        if self._cut_ago is not None:
            self._cut_ago += 1
        self._moves.append(move)

    def summary(self) -> MotionSummary | None:
        if not self._moves:
            return None
        moves = list(self._moves)
        if self._cut_ago is not None and self._cut_ago <= len(moves):
            counted, cut_ago = moves[-self._cut_ago :], self._cut_ago
        else:
            counted, cut_ago = moves, None
        return MotionSummary(
            turns=len(counted),
            dx=sum(m.dx for m in counted),
            dy=sum(m.dy for m in counted),
            walked=sum(m.walked for m in counted),
            cut_ago=cut_ago,
            span_turns=self._span_turns,
            span_dx=self._span_dx,
            span_dy=self._span_dy,
            span_walked=self._span_walked,
            anchor=self._anchor,
        )


def _cells(px: int, cell_px: int) -> int:
    # round half away from zero; Python's round() sends 8 px to 0 and 24 px to 2
    return int(math.copysign(math.floor(abs(px) / cell_px + 0.5), px))


def _net(dx: int, dy: int, cell_px: int) -> str:
    cx, cy = _cells(dx, cell_px), _cells(dy, cell_px)
    parts = []
    if cx != 0:
        parts.append(f"{abs(cx)} {'right' if cx > 0 else 'left'}")
    if cy != 0:
        parts.append(f"{abs(cy)} {'down' if cy > 0 else 'up'}")
    return ", ".join(parts) + " net" if parts else "no net movement"


def _turns_word(n: int) -> str:
    return "turn" if n == 1 else f"{n} turns"


def _cells_word(n: int) -> str:
    return "1 cell" if n == 1 else f"{n} cells"


def _ago(n: int) -> str:
    return "1 turn" if n == 1 else f"{n} turns"


def prompt_line(s: MotionSummary, texts: dict[str, str], cell_px: int) -> str:
    walked = _cells_word(_cells(s.walked, cell_px))
    if s.cut_ago is not None:
        first = fill(
            texts["turn_motion_cut"],
            {"ago": _ago(s.cut_ago), "net": _net(s.dx, s.dy, cell_px), "walked": walked},
        )
    else:
        first = fill(
            texts["turn_motion"],
            {"turns": _turns_word(s.turns), "net": _net(s.dx, s.dy, cell_px), "walked": walked},
        )
    if s.anchor is not None and s.span_turns > s.turns:
        key = "turn_motion_goal" if s.anchor == "goal" else "turn_motion_since_cut"
        second = fill(
            texts[key],
            {
                "ago": _ago(s.span_turns),
                "net": _net(s.span_dx, s.span_dy, cell_px),
                "walked": _cells_word(_cells(s.span_walked, cell_px)),
            },
        )
        return f"{first} {second}"
    return first


def _cell_any(mask: np.ndarray, grid_px: int) -> np.ndarray:
    # per grid cell: True when any pixel in it is set; partial edge cells count
    h, w = mask.shape
    rows = np.add.reduceat(mask.astype(np.int32), np.arange(0, h, grid_px), axis=0)
    return np.add.reduceat(rows, np.arange(0, w, grid_px), axis=1) > 0


def _components(cells: set[tuple[int, int]]) -> tuple[tuple[int, int, int, int], ...]:
    """Bounding boxes (col0, row0, col1, row1), one per 4-neighbour connected component, sorted by (row0, col0)."""
    seen: set[tuple[int, int]] = set()
    boxes = []
    for start in sorted(cells, key=lambda c: (c[1], c[0])):
        if start in seen:
            continue
        seen.add(start)
        stack = [start]
        c0 = c1 = start[0]
        r0 = r1 = start[1]
        while stack:
            c, r = stack.pop()
            c0, c1, r0, r1 = min(c0, c), max(c1, c), min(r0, r), max(r1, r)
            for n in ((c + 1, r), (c - 1, r), (c, r + 1), (c, r - 1)):
                if n in cells and n not in seen:
                    seen.add(n)
                    stack.append(n)
        boxes.append((c0, r0, c1, r1))
    return tuple(sorted(boxes, key=lambda b: (b[1], b[0])))


def change_regions(
    before: np.ndarray, after: np.ndarray, grid_px: int, max_regions: int = 3, most_share: float = 0.5
) -> tuple[tuple[tuple[int, int, int, int], ...], bool]:
    """Where the picture changed, as grid-cell boxes: (boxes, most). A cell changed when any pixel in it differs.
    most is True (and boxes empty) when more than most_share of the cells changed or there are more than max_regions boxes.
    Different shapes: ((), True). Unchanged: ((), False)."""
    if before.shape != after.shape:
        return ((), True)
    diff = (before != after).reshape(before.shape[0], before.shape[1], -1).any(axis=2)
    changed = _cell_any(diff, grid_px)
    if not changed.any():
        return ((), False)
    cells = {(int(c), int(r)) for r, c in zip(*np.nonzero(changed))}
    boxes = _components(cells)
    if len(cells) > most_share * changed.size or len(boxes) > max_regions:
        return ((), True)
    return (boxes, False)


def fixed_cells(before: np.ndarray, after: np.ndarray, grid_px: int) -> frozenset[tuple[int, int]] | None:
    """Grid cells that stayed put while the picture scrolled; None when it did not scroll.
    Rationale: a cell that stayed put looks like itself, not like where the scroll would have brought it;
    flat or repeating cells look like both and are left out."""
    s = frame_shift(before, after)
    if s is None:
        return None
    dx, dy, peak = s
    if peak < MIN_PEAK or max(abs(dx), abs(dy)) < grid_px // 2:
        return None
    gb, ga = _grey(before), _grey(after)
    h, w = ga.shape
    fixed = set()
    for row in range(h // grid_px):
        for col in range(w // grid_px):
            y, x = row * grid_px, col * grid_px
            a = ga[y : y + grid_px, x : x + grid_px]
            if float(a.max() - a.min()) < 16:
                continue
            if y + dy < 0 or x + dx < 0 or y + dy + grid_px > h or x + dx + grid_px > w:
                continue
            static = gb[y : y + grid_px, x : x + grid_px]
            moved = gb[y + dy : y + dy + grid_px, x + dx : x + dx + grid_px]
            d_static = float(np.abs(a - static).mean())
            d_moved = float(np.abs(a - moved).mean())
            if d_moved >= 12 and d_static <= 0.5 * d_moved:
                fixed.add((col, row))
    return frozenset(fixed)


def cells_text(boxes: tuple[tuple[int, int, int, int], ...]) -> str:
    """Words for grid boxes, e.g. "column 5, row 3; columns 2–3, rows 4–5"."""
    parts = []
    for c0, r0, c1, r1 in boxes:
        cols = f"column {c0}" if c0 == c1 else f"columns {c0}–{c1}"
        rows = f"row {r0}" if r0 == r1 else f"rows {r0}–{r1}"
        parts.append(f"{cols}, {rows}")
    return "; ".join(parts)


class FixedRegion:
    """Cells that stayed put across recent scrolling presses. A scroll adds its fixed cells; a change without
    scrolling (menu, cut-scene, new scene) forgets them; an unchanged press leaves them as they are."""

    def __init__(self, keep: int = 5, need: int = 3) -> None:
        self.need = need
        self._masks: deque[frozenset[tuple[int, int]]] = deque(maxlen=keep)

    def add(self, changed: bool, fixed: frozenset[tuple[int, int]] | None) -> None:
        if fixed is not None:
            self._masks.append(fixed)
        elif changed:
            self._masks.clear()

    def region(self) -> tuple[int, tuple[tuple[int, int, int, int], ...]] | None:
        if len(self._masks) < self.need:
            return None
        counts = Counter(c for m in self._masks for c in m)
        cells = {c for c, n in counts.items() if n >= self.need}
        if not cells:
            return None
        return len(self._masks), _components(cells)

    def clear(self) -> None:
        self._masks.clear()
