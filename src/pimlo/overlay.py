"""Stream overlay: the game picture, pimlo's latest turn and its progress, drawn for viewers.

Knows nothing about any game: every value shown is something the bot itself knows or does.
"""

import functools
import json
import math
import statistics
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pimlo.notebook import TOPIC, _topic_similarity
from pimlo.progress import EV_TURN, EV_TURN_FAILED, EV_TURN_START, F_TURNS, event_kind, upgrade_progress

W, H = 1920, 1080
GAME_BOX = (32, 36, 960, 864)  # x, y, w, h: game scaled to the largest integer factor, centred
BEZEL = (24, 28, 999, 907)     # inclusive box drawn around GAME_BOX
PANEL = (1024, 28, 1895, 1051) # inclusive box of the right-hand panel
BAND = (24, 924, 999, 1051)    # inclusive box of the bottom band: run counters, toast or milestone
X0, X1 = 1056, 1864            # panel content x range

BG, SURFACE, SURFACE3 = "#0b0c10", "#13151c", "#222633"
LINE, LINE_STRONG = "#262a37", "#343949"
TEXT, TEXT2, MUTED = "#e7e9f0", "#b3b8c8", "#7f869b"
VIOLET, VIOLET_BG, VIOLET_LINE = "#c4a1ff", "#221e33", "#4f4470"
TEAL, TEAL_BG, TEAL_LINE = "#5fd4c4", "#15272a", "#2b5a57"
AMBER, AMBER_BG, AMBER_LINE = "#f5b84a", "#2a2318", "#6a5128"
RED, RED_BG, RED_LINE = "#f87171", "#2b1a1e", "#6b3238"
ON_TEAL, TEAL_KEY_LINE, BANNER_KICKER, MARK_INK = "#0b1f1d", "#3fa89a", "#1f4c47", "#14102a"
FAST_WINDOW_S, STUCK_WINDOW_S, RESET_S = 60, 600, 10
TOAST_S = 30  # an operator toast disappears this long after its last update (message, or pimlo's reply)
STUCK_SHOW_S, MILESTONE_SHOW_S = 60, 8
PROGRESS_POLL_S, PROGRESS_STALE_S = 2.0, 30  # progress.json: re-check, stale
REVEAL_S, BANNER_S, RUN_S, RUN_LEN = 1.5, 0.3, 1.2, 320  # per-frame motion, see animate()
RUN_COLOR = "#b4f0e8"


TEXT_CAP = 2000  # longest text kept from an event: longer ones only cost time, nothing shows them


def _rgb(hex_: str) -> tuple[int, int, int]:
    return tuple(int(hex_[i:i + 2], 16) for i in (1, 3, 5))


def _text(x, cap: int = TEXT_CAP) -> str:
    return "" if x is None else (x if isinstance(x, str) else str(x))[:cap]


def _num(x) -> float | None:
    """x as a finite float, or None for anything else (bools, strings, NaN, huge ints)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _bounded(x, hi: float) -> float:
    """x as a float in [0, hi); raises ValueError for NaN, infinity, negatives and anything too big."""
    v = float(x)
    if not 0 <= v < hi:
        raise ValueError(f"{x!r} is not in [0, {hi:g})")
    return v


def _items(x) -> list:
    return x if isinstance(x, list) else []


def _buttons(ev: dict) -> list[str]:
    return [_text(b, 40) for b in _items(ev.get("buttons"))[:30]]


FONT_DIR = Path(__file__).with_name("fonts")
_FONT_FILES = {"regular": "Inter-Regular.ttf", "semibold": "Inter-SemiBold.ttf", "bold": "Inter-Bold.ttf",
               "mono": "JetBrainsMono-Medium.ttf", "mono-bold": "JetBrainsMono-Bold.ttf"}


@functools.lru_cache(maxsize=None)
def font(face: str, size: int):
    try:
        return ImageFont.truetype(str(FONT_DIR / _FONT_FILES[face]), size)
    except OSError:
        return ImageFont.load_default(size)


FONTS = {size: font("regular", size) for size in (20, 22, 24, 28, 30)}  # tests/test_overlay.py uses FONTS[20]


@dataclass
class ProgressView:
    clock_s: int                               # play clock, whole seconds
    as_of: float | None                        # `updated` when the file is stale, else None
    splits: list[tuple[str, float, float]]     # (label, reached.wall_s, reached.t), latest reached.t first
    display: list[tuple[str, str]]             # (label, value) from `display`, file order
    turns: int
    presses: int
    stuck: int = 0
    escalations: int = 0


@dataclass(frozen=True)
class Toast:
    msg: str                 # the operator's message
    op_t: float              # when it was sent (event t)
    reply: str | None        # pimlo's reply, None until it arrives
    end: float               # wall time the toast disappears
    waiting: int             # later messages already sent and queued behind this one


@dataclass
class OverlayState:
    slow_model: str | None = None; goal: str | None = None; thought: str = ""
    thinking_since: float | None = None   # t of the open turn_start, None when idle
    last_latency_s: float | None = None; prompt_tokens: int | None = None; tok_per_s: float | None = None
    escalated: bool = False
    fast_question: str | None = None; fast_probs: dict[str, float] = field(default_factory=dict)
    fast_latency_ms: list[float] = field(default_factory=list)   # last 30, for the sparkline
    fast_calls_per_min: int = 0
    actions: list[str] = field(default_factory=list)              # last 12, e.g. "A (slow)", "UP (fast)"
    named: dict[str, int] = field(default_factory=dict)           # name -> address, from notebook.json
    lessons: list[str] = field(default_factory=list)              # last 3 lesson texts
    uptime_s: float = 0.0; decisions: int = 0; fast_share: float = 0.0
    notebook_entries: int = 0; stuck_recent: int = 0               # stuck events in last 10 min
    status: str = ""                                               # e.g. "paused", "resetting", "" normally
    run_name: str | None = None                                    # from run.json; None when absent
    turns: int = 0                                                 # turn events seen
    expect: str = ""                                               # latest turn's "expect"
    buttons: list[str] = field(default_factory=list)               # latest turn's "buttons"
    notebook_ops: list[str] = field(default_factory=list)          # latest turn's "notebook_ops" (str only)
    problems: int = 0                                              # len(latest turn's "problems")
    turn_t: float | None = None                                    # t of the latest turn event
    escalate_reason: str | None = None                             # "operator" | "stuck" while escalated
    turn_error: str | None = None                                  # latest turn_failed error, until next turn
    stuck_since: float | None = None                               # t of the latest stuck, while recent
    progress: ProgressView | None = None                           # None = no progress data yet
    milestone: tuple[str, float, float] | None = None              # (label, reached.wall_s, seen_at) while new
    screens_found: int = 0
    goals: tuple[tuple[str, int], ...] = ()           # (goal text, turns held), oldest first, current last, at most 3
    goals_total: int = 0                              # goal topics seen in the events file
    notes: tuple[tuple[str, str, int], ...] = ()      # (kind, text, votes) of the 3 newest notebook entries, newest first
    gone: tuple[str, str] | None = None               # (text, how) of the newest notebook tombstone
    stuck_total: int = 0                              # stuck events seen
    escalations_total: int = 0                        # escalate events seen
    toast: Toast | None = None
    hour_bins: tuple[tuple[int, ...], ...] = ()       # turn, stuck, escalate events per 5 minutes over the last hour
    decision_start: float | None = None               # t of the turn_start whose decision (thought, keys) is shown
    press_t0: float | None = None                     # t of that decision's turn_early: when its presses started
    press_frames: tuple[int, ...] = ()                # frames each shown press takes (turn_early "frames"); () = unknown
    fps: float | None = None                          # emulator frames per second, from progress.json totals
    usual_s: tuple[int, int] | None = None            # median and p90 of recent turn latencies, whole seconds
    decision_shot: tuple[int, int, bytes] | None = None  # (w, h, RGB bytes): the screen when the shown decision's turn began


HOUR_BINS, BIN_S = 12, 300  # the strip's bars: 5-minute counts over the last hour
PREVIOUS_TAIL_BYTES = 4_000_000  # read of events.jsonl.1 at startup, for the bars: an hour of events is ~2 MB


def _bins(times, now: float) -> tuple[int, ...]:
    out = [0] * HOUR_BINS
    for t in times:
        k = int((t - (now - HOUR_BINS * BIN_S)) // BIN_S)
        if 0 <= k < HOUR_BINS:
            out[k] += 1
    return tuple(out)


def thinking_now(s: OverlayState) -> bool:
    """A turn is in flight and has not decided yet: no turn_early or turn for it so far."""
    return s.thinking_since is not None and s.decision_start != s.thinking_since


def running_press(s: OverlayState, now: float) -> int | None:
    """Index of the shown decision's press running at wall time now, len(press_frames) once all have run, or None
    when the presses' lengths, start or the frame rate are unknown."""
    if s.press_t0 is None or not s.press_frames or not s.fps or s.status == "paused":
        return None  # paused: the bot cleared the press queue, so nothing is running
    return _press_at(s.press_frames, s.press_t0, s.fps, now)


def _press_at(frames: tuple[int, ...], t0: float, fps: float, now: float) -> int:
    left = (now - t0) * fps
    for i, n in enumerate(frames):
        if left < n:
            return i
        left -= n
    return len(frames)


def _frames(x, n: int) -> tuple[int, ...]:
    """turn_early's "frames": one non-negative int per shown press, else () (absent, malformed or misaligned)."""
    if not isinstance(x, list) or len(x) != n or n == 0:
        return ()
    if not all(isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10**6 for v in x):
        return ()
    return tuple(x)


def _shot(frame: np.ndarray) -> tuple[int, int, bytes] | None:
    """A small copy of the game frame (fits 160x144), as plain bytes so OverlayState stays comparable."""
    if getattr(frame, "ndim", 0) < 2 or frame.shape[0] == 0 or frame.shape[1] == 0:
        return None
    try:
        im = Image.fromarray(np.ascontiguousarray(frame)).convert("RGB")
    except (TypeError, ValueError):
        return None
    im.thumbnail((160, 144), Image.Resampling.LANCZOS)
    return im.width, im.height, im.tobytes()


def _reached(doc: dict) -> list[tuple[str, str, float, float]]:
    """(id, label, wall_s, t) for each reached milestone. Raises on malformed fields."""
    milestones = doc.get("milestones")
    out = []
    for m in milestones if isinstance(milestones, list) else []:
        if isinstance(m, dict) and isinstance(m.get("reached"), dict):
            r = m["reached"]
            t = float(r["t"])
            if not math.isfinite(t):
                raise ValueError("milestone time is not finite")
            out.append((str(m.get("id")), str(m.get("label") or m.get("id"))[:200],
                        _bounded(r["wall_s"], 1e9), t))
    return out


def _progress_view(doc: dict, reached: list, now: float) -> ProgressView:
    """Build the view from a checked doc. Raises on malformed fields."""
    totals = doc["totals"]
    updated, wall = _bounded(doc["updated"], 1e11), _bounded(totals["wall_s"], 1e9)
    age = now - updated
    if age <= PROGRESS_STALE_S:
        clock_s, as_of = int(wall + max(0.0, age)), None
    else:
        clock_s, as_of = int(wall), updated
    display = doc.get("display") if isinstance(doc.get("display"), list) else []
    return ProgressView(
        clock_s=clock_s, as_of=as_of,
        splits=[(label, w, t) for _, label, w, t in sorted(reached, key=lambda r: -r[3])],
        display=[(str(d["label"])[:80], str(d["value"])[:200]) for d in display
                 if isinstance(d, dict) and "label" in d and "value" in d][:24],
        turns=int(_bounded(totals.get(F_TURNS) or 0, 1e12)),
        presses=int(_bounded(totals.get("presses") or 0, 1e12)),
        stuck=int(_bounded(totals.get("stuck") or 0, 1e12)),
        escalations=int(_bounded(totals.get("escalations") or 0, 1e12)),
    )


def _toast(exchanges, now: float) -> Toast | None:
    """One exchange at a time: each starts when it arrives or when the one before it ends, whichever is
    later, and ends TOAST_S after its last update (its start, or pimlo's reply if that came later)."""
    prev_end = float("-inf")
    timeline = []
    for msg, op_t, reply, reply_t in exchanges:
        if not math.isfinite(op_t):
            continue
        start = max(op_t, prev_end)
        last = max(start, reply_t) if reply_t is not None else start
        prev_end = last + TOAST_S
        timeline.append((msg, op_t, reply, start, prev_end))
    for i, (msg, op_t, reply, start, end) in enumerate(timeline):
        if start <= now < end:
            waiting = sum(1 for m in timeline[i + 1:] if m[1] <= now)
            return Toast(msg, op_t, reply, end, waiting)
    return None


class EventFollower:
    """Folds run_dir/events.jsonl and run_dir/notebook.json into an OverlayState, incrementally."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = Path(run_dir)
        self._pos = 0            # bytes consumed from the current events.jsonl
        self._partial = b""      # unfinished last line, held until its newline arrives
        self._inode = None
        self._nb_mtime = None
        self._start_t: float | None = None
        self._thinking_since: float | None = None
        self._slow_model: str | None = None
        self._escalated = False
        self._goal: str | None = None
        self._thought = ""
        self._latency_s: float | None = None
        self._prompt_tokens: int | None = None
        self._tok_per_s: float | None = None
        self._probs: dict[str, float] = {}
        self._lat: deque[float] = deque(maxlen=30)
        self._fast_t: deque[float] = deque()
        self._fast_total = 0
        self._turn_buttons = 0
        self._stuck_t: deque[float] = deque()
        self._actions: deque[str] = deque(maxlen=12)
        self._paused = False
        self._resetting_until = 0.0
        self._nb_goal: str | None = None
        self._fast_q: str | None = None
        self._named: dict[str, int] = {}
        self._lessons: list[str] = []
        self._nb_entries = 0
        self._run_mtime = None
        self._run_name: str | None = None
        self._exchanges: deque[list] = deque(maxlen=20)  # [msg, op_t, reply, reply_t] per operator message
        self._goals: deque[list] = deque(maxlen=3)       # [goal text, turns held], oldest first
        self._goals_total = 0
        self._stuck_total = 0
        self._esc_total = 0
        self._notes: tuple[tuple[str, str, int], ...] = ()
        self._gone: tuple[str, str] | None = None
        self._screens_mtime: int | None = None
        self._screens_count: int | None = None
        self._new_screens = 0
        self._expect = ""
        self._buttons: list[str] = []
        self._notebook_ops: list[str] = []
        self._problems = 0
        self._turn_t: float | None = None
        self._early: tuple[str | None, float] | None = None  # (thought or None, t) of a turn_early not yet closed
        self._turns = 0
        self._turn_times: deque[float] = deque(maxlen=2000)  # t of each turn event, for the progress count
        self._esc_reason: str | None = None
        self._turn_error: str | None = None
        self._last_stuck: float | None = None
        self._prog_checked: float | None = None
        self._prog_mtime: int | None = None
        self._prog_doc: dict | None = None
        self._prog_reached: list = []
        self._seen_ms: set[str] | None = None  # milestone ids seen; None until the first valid doc
        self._milestone: tuple[str, float, float] | None = None
        self._hour: dict[str, deque[float]] = {k: deque(maxlen=5000) for k in (EV_TURN, "stuck", "escalate")}
        self._load_previous_hour()
        self._open_start: float | None = None  # t of the newest turn_start
        self._decision_start: float | None = None  # turn_start t of the decision shown
        self._press_t0: float | None = None
        self._press_frames: tuple[int, ...] = ()
        self._press_buttons: list[str] = []  # the buttons turn_early's frames belong to
        self._press_cut: float | None = None  # t of a pause that may have cut the shown presses short
        self._lat_hist: deque[float] = deque(maxlen=50)  # recent turn latencies, for "usually a-b s"
        self._shots: dict[float, tuple[int, int, bytes]] = {}  # turn_start t -> the bus frame just after it
        self._pending_shot_t: float | None = None  # t of a turn_start whose frame is not captured yet

    def poll(self, now: float, frame: np.ndarray | None = None) -> OverlayState:
        self._read_events()
        if self._pending_shot_t is not None and frame is not None:
            if now - self._pending_shot_t < 10:  # the game waits while the model thinks: this is the turn's screen
                shot = _shot(frame)
                if shot is not None:
                    self._shots[self._pending_shot_t] = shot
                    while len(self._shots) > 4:
                        self._shots.pop(next(iter(self._shots)))
            self._pending_shot_t = None
        self._reload_notebook()
        self._reload_run()
        self._check_progress(now)
        self._apply_press_cut()
        while self._fast_t and self._fast_t[0] < now - FAST_WINDOW_S:
            self._fast_t.popleft()
        while self._stuck_t and self._stuck_t[0] < now - STUCK_WINDOW_S:
            self._stuck_t.popleft()
        decisions = self._fast_total + self._turn_buttons
        if self._paused:
            status = "paused"
        elif now < self._resetting_until:
            status = "resetting"
        else:
            status = ""
        return OverlayState(
            slow_model=self._slow_model,
            goal=self._goal if self._goal is not None else self._nb_goal,
            thought=self._thought,
            thinking_since=None if self._paused else self._thinking_since,
            last_latency_s=self._latency_s,
            prompt_tokens=self._prompt_tokens,
            tok_per_s=self._tok_per_s,
            escalated=self._escalated,
            fast_question=self._fast_q,
            fast_probs=dict(self._probs),
            fast_latency_ms=list(self._lat),
            fast_calls_per_min=len(self._fast_t),
            actions=list(self._actions),
            named=dict(self._named),
            lessons=list(self._lessons),
            uptime_s=now - self._start_t if self._start_t is not None else 0.0,
            decisions=decisions,
            fast_share=self._fast_total / decisions if decisions else 0.0,
            notebook_entries=self._nb_entries,
            stuck_recent=len(self._stuck_t),
            status=status,
            run_name=self._run_name,
            turns=self._turns,
            expect=self._expect,
            buttons=list(self._buttons),
            notebook_ops=list(self._notebook_ops),
            problems=self._problems,
            turn_t=self._turn_t,
            escalate_reason=self._esc_reason if self._escalated else None,
            turn_error=self._turn_error,
            stuck_since=(self._last_stuck
                         if self._last_stuck is not None and now - self._last_stuck < STUCK_SHOW_S else None),
            progress=self._progress(now),
            milestone=(self._milestone
                       if self._milestone is not None and now - self._milestone[2] < MILESTONE_SHOW_S else None),
            screens_found=self._screens_count if self._screens_count is not None else self._new_screens,
            goals=tuple((g, n) for g, n in self._goals),
            goals_total=self._goals_total,
            notes=self._notes,
            gone=self._gone,
            stuck_total=self._stuck_total,
            escalations_total=self._esc_total,
            toast=_toast(self._exchanges, now),
            hour_bins=self._hour_bins(now),
            decision_start=self._decision_start,
            press_t0=self._press_t0,
            press_frames=self._press_frames,
            fps=self._fps(),
            usual_s=self._usual(),
            decision_shot=self._shots.get(self._decision_start) if self._decision_start is not None else None,
        )

    def _hour_bins(self, now: float) -> tuple[tuple[int, ...], ...]:
        cutoff = now - HOUR_BINS * BIN_S
        for q in self._hour.values():  # events arrive in time order: drop what left the hour, so a poll stays cheap
            while q and q[0] < cutoff:
                q.popleft()
        return tuple(_bins(self._hour[k], now) for k in (EV_TURN, "stuck", "escalate"))

    def _load_previous_hour(self) -> None:
        """After the bot rotates events.jsonl, the last hour starts in events.jsonl.1: take the bars' events from
        its tail, so a streamer restart does not show empty bars."""
        try:
            with (self.run_dir / "events.jsonl.1").open("rb") as f:
                size = f.seek(0, 2)
                f.seek(max(0, size - PREVIOUS_TAIL_BYTES))
                lines = f.read().split(b"\n")
        except OSError:
            return
        for line in lines[1:] if size > PREVIOUS_TAIL_BYTES else lines:  # the first line of a tail is cut
            try:
                ev = json.loads(line)
                kind, t = event_kind(ev.get("kind")), _num(ev.get("t"))
            except (ValueError, AttributeError, TypeError):
                continue
            if kind in self._hour and t is not None:
                self._hour[kind].append(t)

    def _apply_press_cut(self) -> None:
        """After a pause, forget the shown presses' timing if they were still running when the queue was cleared
        (the rest never runs). Needs the frame rate, so it waits for progress.json."""
        if self._press_cut is None or not self._press_frames or self._press_t0 is None:
            self._press_cut = None
            return
        fps = self._fps()
        if fps:
            if _press_at(self._press_frames, self._press_t0, fps, self._press_cut) < len(self._press_frames):
                self._press_frames = ()
            self._press_cut = None

    def _fps(self) -> float | None:
        totals = self._prog_doc.get("totals") if isinstance(self._prog_doc, dict) else None
        if not isinstance(totals, dict):
            return None
        frames, secs = _num(totals.get("frames")), _num(totals.get("emulated_s"))
        return frames / secs if frames and secs and frames > 0 and secs > 0 else None

    def _usual(self) -> tuple[int, int] | None:
        if len(self._lat_hist) < 5:
            return None
        xs = sorted(self._lat_hist)
        return round(statistics.median(xs)), round(xs[min(len(xs) - 1, int(0.9 * len(xs)))])

    def _progress(self, now: float) -> ProgressView | None:
        """The progress doc's view, with the turns the bot has finished since it wrote the doc (it rewrites it
        only every few seconds, so its own count lags)."""
        if self._prog_doc is None:
            return None
        view = _progress_view(self._prog_doc, self._prog_reached, now)
        updated = _num(self._prog_doc.get("updated"))
        if updated is None:
            return view
        return replace(view, turns=view.turns + sum(1 for x in self._turn_times if x > updated))

    def _check_progress(self, now: float) -> None:
        """Re-read progress.json at most every PROGRESS_POLL_S seconds, and only when its mtime changed."""
        if self._prog_checked is not None and now - self._prog_checked < PROGRESS_POLL_S:
            return
        self._prog_checked = now
        self._reload_screens()
        path = self.run_dir / "progress.json"
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            self._prog_mtime, self._prog_doc = None, None
            return
        if mtime == self._prog_mtime:
            return
        self._prog_mtime, self._prog_doc = mtime, None
        try:
            doc = upgrade_progress(json.loads(path.read_text()))
            if doc is None:
                return
            reached = _reached(doc)
            _progress_view(doc, reached, now)  # raises on malformed fields: no progress data
        except (OSError, ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
            return
        self._prog_doc, self._prog_reached = doc, reached
        self._note_milestones(reached, now)

    def _reload_screens(self) -> None:
        path = self.run_dir / "screens.json"
        try:
            mtime = path.stat().st_mtime_ns
            if mtime == self._screens_mtime:
                return
            screens = json.loads(path.read_text()).get("screens")
        except (OSError, ValueError, AttributeError):
            return
        self._screens_mtime = mtime
        if isinstance(screens, list):
            self._screens_count = len(screens)

    def _note_milestones(self, reached: list, now: float) -> None:
        ids = {r[0] for r in reached}
        if self._seen_ms is None:  # first valid doc, e.g. after a restart: no flash
            self._seen_ms = ids
            return
        new = [r for r in reached if r[0] not in self._seen_ms]
        self._seen_ms |= ids
        if new:
            _id, label, wall_s, _t = max(new, key=lambda r: r[3])
            self._milestone = (label, wall_s, now)

    def _read_events(self) -> None:
        path = self.run_dir / "events.jsonl"
        try:
            st = path.stat()
        except FileNotFoundError:
            return
        # The bot renames the full file aside and starts a new one (new inode), or truncates it.
        if st.st_ino != self._inode or st.st_size < self._pos:
            self._pos, self._partial = 0, b""
        self._inode = st.st_ino
        if st.st_size == self._pos:
            return
        with path.open("rb") as f:
            f.seek(self._pos)
            chunk = f.read()
        self._pos += len(chunk)
        *lines, self._partial = (self._partial + chunk).split(b"\n")
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:  # bad JSON or bad UTF-8: skip the line
                continue
            if isinstance(ev, dict):
                self._apply(ev)

    def _apply(self, ev: dict) -> None:
        try:
            t = float(ev.get("t"))
            if math.isfinite(t):  # an inf or NaN time would stick in the toast queue or the clock
                self._fold(event_kind(ev.get("kind")), ev, t)
        except (TypeError, ValueError, AttributeError, ArithmeticError):
            pass  # a malformed event is skipped, never fatal

    def _fold(self, kind: str, ev: dict, t: float) -> None:
        if kind == "start":
            self._start_t = t
        elif kind == EV_TURN_START:
            self._thinking_since = t
            self._early = None
            self._open_start = t
            self._pending_shot_t = t
            self._slow_model = _text(ev.get("model"), 200) or None
            self._escalated = bool(ev.get("escalated"))
            if ev.get("screen_new") is True:
                self._new_screens += 1
            if not self._escalated:
                self._esc_reason = None
            elif self._esc_reason is None:  # the bot emits "escalate" before every escalated turn
                self._esc_reason = "stuck"
        elif kind == "turn_early":  # the presses of a turn whose reply is still being written
            self._buttons = _buttons(ev)
            self._expect = ""
            self._turn_error = None
            thought = _text(ev.get("thought"))
            if thought:
                self._thought = thought
                self._turn_t = t
            self._early = (thought or None, t)
            self._decision_start, self._press_t0 = self._open_start, t
            self._press_frames = _frames(ev.get("frames"), len(self._buttons))
            self._press_buttons = list(self._buttons)
            self._press_cut = None
        elif kind == EV_TURN:
            self._thinking_since = None
            early, self._early = self._early, None
            self._thought = _text(ev.get("thought"))
            self._goal = _text(ev.get("goal")) or None
            self._latency_s = _num(ev.get("latency_s"))
            self._prompt_tokens = _num(ev.get("prompt_tokens"))
            completion = _num(ev.get("completion_tokens"))
            lat = self._latency_s
            self._tok_per_s = (
                completion / lat
                if completion is not None and lat is not None and lat > 0
                else None
            )
            buttons = _buttons(ev)
            self._turn_buttons += len(buttons)
            self._actions.extend(f"{b} (slow)" for b in buttons)
            self._expect = _text(ev.get("expect"))
            self._buttons = buttons
            if early is None:  # no turn_early: the presses ran from now, lengths unknown
                self._decision_start, self._press_t0, self._press_frames = self._open_start, None, ()
            elif self._press_buttons != buttons:  # the frames describe other presses
                self._press_frames = ()
            if lat is not None and lat > 0:
                self._lat_hist.append(lat)
            self._notebook_ops = [_text(s, 500) for s in _items(ev.get("notebook_ops")) if isinstance(s, str)][:20]
            self._problems = len(_items(ev.get("problems")))
            if early is None or early[0] != self._thought:  # else keep the early time: no second text wipe
                self._turn_t = t
            self._turns += 1
            self._hour[EV_TURN].append(t)
            self._turn_times.append(t)
            self._turn_error = None
            g = self._goal
            if g:
                if self._goals and (g == self._goals[-1][0] or _topic_similarity(g, self._goals[-1][0]) >= TOPIC):
                    self._goals[-1][0] = g
                    self._goals[-1][1] += 1
                else:
                    self._goals.append([g, 1])
                    self._goals_total += 1
        elif kind == "escalate":
            self._esc_total += 1
            self._hour["escalate"].append(t)
            self._esc_reason = "operator" if ev.get("reason") == "operator" else "stuck"
        elif kind == EV_TURN_FAILED:
            self._thinking_since = None
            self._early = None
            self._turn_error = _text(ev.get("error")) or "turn failed"
        elif kind == "turn_discarded":
            self._thinking_since = None
            self._early = None
        elif kind == "fast":
            self._fast_total += 1
            self._fast_t.append(t)
            probs = ev.get("probs")
            self._probs = probs if isinstance(probs, dict) else {}
            lat = _num(ev.get("latency_ms"))
            if lat is not None:
                self._lat.append(lat)
            self._actions.append(f"{'+'.join(_buttons(ev))} (fast)")
        elif kind == "operator":
            self._exchanges.append([_text(ev.get("text")) or "", t, None, None])
        elif kind == "reply":
            text = _text(ev.get("text")) or None
            if text:
                # The bot answers the messages it took when the turn in flight started; one sent during
                # that turn waits for the next one.
                cutoff = self._thinking_since if self._thinking_since is not None else t
                targets = [ex for ex in self._exchanges if ex[2] is None and ex[1] <= cutoff]
                if not targets:  # odd ordering: answer the oldest open message sent before this reply
                    targets = [ex for ex in self._exchanges if ex[2] is None and ex[1] <= t][:1]
                for ex in targets:
                    ex[2], ex[3] = text, t
        elif kind == "stuck":
            self._stuck_t.append(t)
            self._last_stuck = t
            self._stuck_total += 1
            self._hour["stuck"].append(t)
        elif kind == "paused":
            self._paused = True
            if self._press_frames:  # the bot cleared the press queue here; poll() drops presses it cut short
                self._press_cut = t
        elif kind == "resumed_play":
            self._paused = False
        elif kind == "command":
            name, args = ev.get("name"), ev.get("args") or {}
            if name == "reset":
                self._resetting_until = t + RESET_S
            elif name == "set_models" and "slow" in args:
                self._slow_model = _text(args["slow"], 200) or None

    def _reload_notebook(self) -> None:
        path = self.run_dir / "notebook.json"
        try:
            mtime = path.stat().st_mtime_ns
            if mtime == self._nb_mtime:
                return
            d = json.loads(path.read_text())
            fast = d.get("fast") or {}
            entries = d.get("entries") or []
            lessons = [_text(e["text"]) for e in entries if e.get("kind") == "lesson"][-3:]
            goal, named = _text(d.get("goal")) or None, d.get("named")
            named = named if isinstance(named, dict) else {}
            question = _text(fast.get("question")) or None
            newest = sorted((e for e in entries if isinstance(e, dict)),
                            key=lambda e: -(_num(e.get("created")) or 0.0))[:3]
            notes = tuple((_text(e.get("kind"), 20) or "note", _text(e.get("text"), 500),
                           int(_num(e.get("votes")) or 0)) for e in newest)
            tombs = [x for x in (d.get("tombstones") or []) if isinstance(x, dict) and x.get("text")]
            gone = (_text(tombs[-1]["text"], 500), _text(tombs[-1].get("how"), 40) or "removed") if tombs else None
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            return  # missing or unreadable: keep the last good copy
        self._nb_mtime = mtime
        self._nb_goal, self._fast_q, self._named = goal, question, named
        self._lessons, self._nb_entries = lessons, len(entries)
        self._notes, self._gone = notes, gone

    def _reload_run(self) -> None:
        path = self.run_dir / "run.json"
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            self._run_mtime, self._run_name = None, None
            return
        if mtime == self._run_mtime:
            return
        self._run_mtime = mtime  # a malformed file is not re-read until it changes
        try:
            name = json.loads(path.read_text()).get("name")
        except (OSError, ValueError, AttributeError):
            return  # malformed: keep the last good copy
        if isinstance(name, str):
            self._run_name = name


# -- drawing helpers ---------------------------------------------------------------------------

_MEASURE = ImageDraw.Draw(Image.new("RGB", (1, 1)))  # textlength depends only on the font, not the image

def _ellipsize(draw, text: str, font, width: int) -> str:
    """The longest prefix of text that fits with an ellipsis, found by bisection (same answer as trimming)."""
    text = text[:max(0, int(width))]  # each glyph is at least 1 px wide, so a longer prefix cannot fit
    lo, hi = 0, len(text) + 1  # text[:lo] fits (or is empty); text[:hi] does not
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if draw.textlength(text[:mid] + "…", font=font) <= width:
            lo = mid
        else:
            hi = mid
    return text[:lo].rstrip() + "…"


def _fit(draw, text: str, font, width: int) -> str:
    return text if draw.textlength(text, font=font) <= width else _ellipsize(draw, text, font, width)


def _wrap(draw, text: str, font, width: int, max_lines: int | None = None) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}" if cur else word
        if not cur or draw.textlength(trial, font=font) <= width:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    lines = [_fit(draw, line, font, width) for line in lines]
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _ellipsize(draw, lines[-1], font, width)
    return lines


def _fit_long(draw, text: str, font, width: int) -> str:
    """_fit for a long text: measures only the prefix that overflows `width`, not the whole text."""
    lo, hi = 0, 16  # text[:lo] fits, text[:hi] overflows
    while draw.textlength(text[:hi], font=font) <= width:
        if hi >= len(text):
            return text
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if draw.textlength(text[:mid], font=font) > width:
            hi = mid
        else:
            lo = mid
    return _fit(draw, text[:hi], font, width)


def _wrap_head(draw, text: str, font, width: int, max_lines: int) -> list[str]:
    """_wrap(..., max_lines) that measures only the words the first max_lines lines can depend on."""
    words = text.split()
    k = 10 * (max_lines + 1)
    while k < len(words):
        lines = _wrap(draw, " ".join(words[:k]), font, width)
        if len(lines) > max_lines:  # the same cut _wrap makes: its lines are complete before the last
            lines = lines[:max_lines]
            lines[-1] = _ellipsize(draw, lines[-1], font, width)
            return lines
        k *= 2
    return _wrap(draw, text, font, width, max_lines)


@functools.lru_cache(maxsize=1024)
def _wrap_cached(text: str, fnt, width: float, max_lines: int) -> tuple[str, ...]:
    """_wrap_head, memoised: the panel re-renders every second but its texts rarely change."""
    text = " ".join(str(text).split())  # Pillow cannot measure a newline; one line keeps the wrap the same
    return tuple(_wrap_head(_MEASURE, text, fnt, width, max_lines))


@functools.lru_cache(maxsize=1024)
def _fit_cached(text: str, fnt, width: float) -> str:
    text = " ".join(str(text).split())
    return _fit(_MEASURE, text, fnt, width)


@functools.lru_cache(maxsize=256)
def _fit_long_cached(text: str, fnt, width: float) -> str:
    text = " ".join(str(text).split())
    return _fit_long(_MEASURE, text, fnt, width)


def _spaced_width(d, text: str, fnt, tracking: float = 2) -> float:
    """Width of `text` drawn one character at a time, each followed by `tracking` px."""
    return sum(d.textlength(ch, font=fnt) + tracking for ch in text)


def _spaced(d, xy, text: str, fnt, fill, tracking: float = 2, anchor: str = "lm") -> float:
    """Draw `text` one character at a time; returns the x after the last advance."""
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=fnt, fill=fill, anchor=anchor)
        x += d.textlength(ch, font=fnt) + tracking
    return x


def _label(d, x, y, text: str, fill=MUTED, anchor: str = "lm") -> float:
    return _spaced(d, (x, y), text.upper(), font("semibold", 22), fill, 2, anchor)


def _clock(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _ago(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    return f"{s // 3600} h ago"


def _age(seconds: float) -> str:
    """Seconds-precise age for things a few seconds old; falls back to _ago."""
    s = max(0, int(seconds))
    return f"{s} s ago" if s < 60 else _ago(seconds)


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


@functools.lru_cache(maxsize=None)
def _icon(name: str, size: int) -> Image.Image:
    """Procedural line icon as an "L" mask: drawn on a 24-unit grid at 4x, then shrunk."""
    big = size * 4
    k = big / 24
    m = Image.new("L", (big, big), 0)
    d = ImageDraw.Draw(m)
    sw = round(2.4 * k)

    def p(x, y):
        return (x * k, y * k)

    if name == "arrow":
        d.line([p(5, 12), p(19, 12)], fill=255, width=sw)
        d.line([p(13, 6), p(19, 12), p(13, 18)], fill=255, width=sw, joint="curve")
    elif name == "x":
        cx, r = 12 * k, 10 * k
        d.ellipse((cx - r, cx - r, cx + r, cx + r), outline=255, width=sw)
        d.line([p(9, 9), p(15, 15)], fill=255, width=sw)
        d.line([p(15, 9), p(9, 15)], fill=255, width=sw)
    elif name == "alert":
        d.line([p(12, 3), p(22, 20), p(2, 20), p(12, 3)], fill=255, width=sw, joint="curve")
        d.line([p(12, 9), p(12, 13)], fill=255, width=sw)
        x, y = p(12, 17)
        r = 1.3 * k
        d.ellipse((x - r, y - r, x + r, y + r), fill=255)
    elif name == "flag":
        d.line([p(5, 22), p(5, 3)], fill=255, width=sw)
        d.line([p(5, 4), p(19, 4), p(16, 8.5), p(19, 13), p(5, 13)], fill=255, width=sw, joint="curve")
    return m.resize((size, size), Image.LANCZOS)


def _paste_icon(img, name: str, size: int, x: int, y: int, color: str) -> None:
    img.paste(_rgb(color), (x, y, x + size, y + size), _icon(name, size))


@functools.lru_cache(maxsize=None)
def _mark() -> Image.Image:
    """The 48 px brand mark: a violet-to-teal diagonal gradient, rounded, with a "p"."""
    n = 48
    xs, ys = np.meshgrid(np.arange(n), np.arange(n))
    t = ((xs + ys) / 94.0)[..., None]
    a, b = np.array(_rgb(VIOLET)), np.array(_rgb(TEAL))
    img = Image.fromarray((a * (1 - t) + b * t).astype(np.uint8))
    ImageDraw.Draw(img).text((n / 2, n / 2), "p", font=font("mono-bold", 26), fill=_rgb(MARK_INK), anchor="mm")
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), 12, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def _lit_key(text: str, w: int) -> np.ndarray:
    """A keycap drawn in the lit (teal) style, as an RGB array of shape (40, w, 3)."""
    im = Image.new("RGB", (w, 40), SURFACE)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, 39), 8, fill=TEAL_KEY_LINE)
    d.rounded_rectangle((1, 1, w - 2, 36), 7, fill=TEAL)
    d.text((w / 2, 19), text, font=font("mono-bold", 22), fill=ON_TEAL, anchor="mm")
    return np.array(im)


# -- the frame -----------------------------------------------------------------------------------

@dataclass
class Layer:
    img: np.ndarray                                           # H×W×3 uint8, everything fully drawn
    reveal_lines: list[tuple[int, int, int, int]] = field(default_factory=list)  # (x0, y0, x1, y1) per text line, reading order; x1 = end of the ink
    reveal_bg: tuple[int, int, int] = (0x13, 0x15, 0x1c)      # colour behind those lines (SURFACE or SURFACE3)
    reveal_t0: float | None = None                            # wall time the text arrived; None = no reveal
    banner: tuple[int, int, int, int] | None = None           # milestone banner box, exclusive
    banner_t0: float | None = None
    bezel_run_t0: float | None = None
    toast_bar: tuple[int, int, int, int] | None = None        # toast countdown track (x0, y0, x1, y1), exclusive
    toast_end: float | None = None                            # wall time the toast ends: the bar empties until then
    tag: tuple[int, int, np.ndarray, np.ndarray] | None = None  # (x, y, RGB, mask) drawn over the game picture


def _status(s: OverlayState) -> tuple[str, str, str, str]:
    """(label, fg, bg, outline) of the status pill; the first match wins."""
    if s.status == "paused":
        return ("Paused", AMBER, AMBER_BG, AMBER_LINE)
    if s.status == "resetting":
        return ("Resetting", AMBER, AMBER_BG, AMBER_LINE)
    if s.turn_error:
        return ("Turn failed", RED, RED_BG, RED_LINE)
    if s.stuck_since is not None:
        return ("Stuck", AMBER, AMBER_BG, AMBER_LINE)
    return ("Playing", TEAL, TEAL_BG, TEAL_LINE)


def _draw_header(img, s: OverlayState) -> None:
    d = ImageDraw.Draw(img)
    d.text((X0, 76), "pimlo", font=font("bold", 40), fill=TEXT, anchor="lm")
    d.text((1184, 80), "teaching itself to play · no hints, no rewinds", font=font("regular", 20), fill=TEXT2,
           anchor="lm")
    label, fg, bg, line = _status(s)
    f_pill = font("semibold", 22)
    x1 = X1 - 1
    x0 = x1 - (18 + 12 + 10 + _spaced_width(d, label.upper(), f_pill) + 18)
    d.rounded_rectangle((x0, 54, x1, 97), 22, fill=bg, outline=line)
    d.ellipse((x0 + 18, 70, x0 + 30, 82), fill=fg)
    _spaced(d, (x0 + 40, 76), label.upper(), f_pill, fg)


def _paste_shot(img, shot: tuple[int, int, bytes], x: int, y: int, h: int) -> int:
    """The turn screenshot scaled to height h at (x, y), with a thin frame; returns its width."""
    w0, h0, raw = shot
    if w0 <= 0 or h0 <= 0 or len(raw) != w0 * h0 * 3:
        return 0
    im = Image.frombytes("RGB", (w0, h0), raw)
    w = max(1, round(w0 * h / h0))
    img.paste(im.resize((w, h), Image.Resampling.LANCZOS), (x, y))
    ImageDraw.Draw(img).rectangle((x - 1, y - 1, x + w, y + h), outline=LINE_STRONG)
    return w


def _runs(buttons: list[str]) -> list[tuple[str, int, int]]:
    """Consecutive equal presses as (label, count, index of the first)."""
    out: list[list] = []
    for i, b in enumerate(buttons):
        if out and out[-1][0] == b:
            out[-1][1] += 1
        else:
            out.append([b, 1, i])
    return [(b, n, i) for b, n, i in out]


def _chips(img, x: float, y: int, buttons: list[str], active: int | None, done: bool, limit: float) -> float:
    """Keys as runs ("DOWN ×6"). done: all dim. active: runs before it dim, its run lit with one pip per press,
    later runs outlined. Neither: all outlined. Chips stop before x = limit with "+N" for the presses left.
    Returns the x after the last chip."""
    d = ImageDraw.Draw(img)
    f, h = font("mono-bold", 20), 36
    runs = _runs(buttons)
    for k, (label, n, first) in enumerate(runs):
        text = label if n == 1 else f"{label} ×{n}"
        w = math.ceil(d.textlength(text, font=f)) + 28
        if x + w > limit:  # no room: say how many presses are left
            d.text((x, y + h / 2), f"+{len(buttons) - first}", font=font("mono", 22), fill=MUTED, anchor="lm")
            return x + 50
        last = first + n - 1
        if done or (active is not None and last < active):
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill="#1a1d27", outline=LINE_STRONG)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=MUTED, anchor="mm")
        elif active is not None and first <= active <= last:
            d.rounded_rectangle((x - 3, y - 3, x + w + 3, y + h + 3), 10, outline=RUN_COLOR, width=2)
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=TEAL_KEY_LINE)
            d.rounded_rectangle((x + 1, y + 1, x + w - 1, y + h - 4), 7, fill=TEAL)
            d.text((x + w / 2, y + h / 2 - 2), text, font=f, fill=ON_TEAL, anchor="mm")
            if n > 1:  # one pip per press of the run: done, now, to come
                px = x + w / 2 - (n * 10 + (n - 1) * 4) / 2
                for j in range(n):
                    fill = TEAL if first + j < active else RUN_COLOR if first + j == active else LINE_STRONG
                    d.rounded_rectangle((px, y + h + 8, px + 10, y + h + 12), 2, fill=fill)
                    px += 14
        else:
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=SURFACE, outline=TEAL_LINE, width=2)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=TEAL, anchor="mm")
        x += w + 8
    return x


def _draw_bubble(img, s: OverlayState, now: float, layer: Layer, t: int = 136) -> None:
    """The player lane's bubble, its top at y = t. While a turn thinks: a violet bubble that says so, with the last decision shrunk to one dated line. Once it
    decides (turn_early or turn): that decision's thought, headed with the age of the screen it is about."""
    d = ImageDraw.Draw(img)
    img.paste(_mark(), (X0, t + 8), _mark())
    if thinking_now(s):
        d.rounded_rectangle((1122, t, X1 - 1, t + 237), 16, fill=VIOLET_BG, outline=VIOLET_LINE, width=2)
        d.polygon([(1122, t + 22), (1110, t + 34), (1122, t + 46)], fill=VIOLET_LINE)
        label = "BIGGER MODEL" if s.escalate_reason else "THINKING"
        end = _spaced(d, (1144, t + 30), label, font("semibold", 22), VIOLET, 2)
        d.text((end + 10, t + 30), f"{max(0, int(now - s.thinking_since))} s", font=font("mono-bold", 26), fill=VIOLET,
               anchor="lm")
        if s.usual_s is not None:
            d.text((1841, t + 30), f"usually {s.usual_s[0]}–{s.usual_s[1]} s", font=font("mono", 22), fill=MUTED,
                   anchor="rm")
        d.text((1144, t + 84), "Choosing the next move for", font=font("regular", 30), fill=TEXT, anchor="lm")
        d.text((1144, t + 124), "the screen on the left …", font=font("regular", 30), fill=TEXT, anchor="lm")
        if s.thought and s.turn_t is not None:
            d.line((1144, t + 162, 1841, t + 162), fill=VIOLET_LINE)
            x = 1144
            if s.decision_shot is not None:
                x += _paste_shot(img, s.decision_shot, 1144, t + 172, 54) + 14
            d.text((x, t + 186), f"Last move · decided {_age(now - s.turn_t)}", font=font("semibold", 20), fill=MUTED,
                   anchor="lm")
            d.text((x, t + 214), _fit_cached(s.thought, font("regular", 22), 1841 - x), font=font("regular", 22),
                   fill=MUTED, anchor="lm")
        return
    d.rounded_rectangle((1122, t, X1 - 1, t + 237), 16, fill=SURFACE3, outline=LINE_STRONG)
    d.polygon([(1122, t + 22), (1110, t + 34), (1123, t + 46)], fill=LINE_STRONG)
    d.polygon([(1123, t + 23), (1111.5, t + 34), (1123, t + 45)], fill=SURFACE3)
    shot = s.decision_shot if s.thought and not s.turn_error else None
    right = 1841
    if shot is not None:
        right = 1750 - 16
        _paste_shot(img, shot, 1750, t + 16, 82)
    if s.thought and not s.turn_error and s.decision_start is not None:
        _spaced(d, (1144, t + 30), "DECIDED", font("semibold", 20), TEAL, 2)
        d.text((right if shot is None else 1730, t + 30), f"about this screen, {_age(now - s.decision_start)}",
               font=font("mono", 20), fill=MUTED, anchor="rm")
    else:
        _spaced(d, (1144, t + 30), "THOUGHT", font("semibold", 20), MUTED, 2)
    f_body = font("regular", 30)
    if s.turn_error:
        text, colour = f"Turn failed: {s.turn_error}", RED
    elif s.thought:
        text, colour = s.thought, TEXT
    else:
        text, colour = "No thoughts yet", MUTED
    lines = list(_wrap_cached(text, f_body, right - 1144, 4))
    for i, line in enumerate(lines):
        d.text((1144, t + 76 + 40 * i), line, font=f_body, fill=colour, anchor="lm")
    if s.thought and not s.turn_error and s.turn_t is not None and 0 <= now - s.turn_t < 3:
        for i, line in enumerate(lines):
            top = t + 56 + 40 * i
            layer.reveal_lines.append((1144, top, 1144 + math.ceil(d.textlength(line, font=f_body)) + 2, top + 40))
        layer.reveal_bg = _rgb(SURFACE3)
        layer.reveal_t0 = s.turn_t


def _draw_actions(img, s: OverlayState, now: float, t: int = 136) -> None:
    """The keys of the decision shown: pressing (the running press lit), or pressed and done; then its "expects"."""
    if not (s.buttons or s.expect):
        return
    d = ImageDraw.Draw(img)
    f_small = font("regular", 24)
    x: float = 1122
    if s.buttons:
        idx = None if thinking_now(s) else running_press(s, now)
        done = thinking_now(s) or (idx is not None and idx >= len(s.buttons))
        live = idx is not None and not done
        word = "pressing" if live else "pressed"
        d.text((x, t + 277), word, font=f_small, fill=MUTED, anchor="lm")
        limit = 1600 if s.expect else X1 - 120  # leave room for "expects …" or "✓ done"
        x = _chips(img, x + d.textlength(word, font=f_small) + 14, t + 259, s.buttons, idx if live else None, done, limit)
        if done:
            d.text((x + 6, t + 277), "✓ done", font=font("regular", 22), fill=MUTED, anchor="lm")
            x += 6 + d.textlength("✓ done", font=font("regular", 22)) + 8
        x += 6
        if s.expect:
            d.text((x, t + 277), "→", font=font("mono", 24), fill=LINE_STRONG, anchor="lm")
            x += 38
    if s.expect and x < X1 - 120:
        d.text((x, t + 277), "expects ", font=f_small, fill=MUTED, anchor="lm")
        x += d.textlength("expects ", font=f_small)
        d.text((x, t + 277), _fit_long_cached(s.expect, f_small, max(0, X1 - x)), font=f_small, fill=TEXT2, anchor="lm")


def _game_tag(s: OverlayState, now: float) -> tuple[int, int, np.ndarray, np.ndarray]:
    """The pill on the game picture's lower edge while pimlo thinks: (x, y, RGB, mask), pasted every frame."""
    f = font("semibold", 22)
    text = f"pimlo is looking at this screen · {max(0, int(now - s.thinking_since))} s"
    w, h = math.ceil(_TAG_DRAW.textlength(text, font=f)) + 56, 38
    im = Image.new("RGB", (w, h), VIOLET_BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, h - 1), 19, fill=VIOLET_BG, outline=VIOLET, width=2)
    d.ellipse((18, 13, 30, 25), fill=VIOLET)
    d.text((40, 19), text, font=f, fill=VIOLET, anchor="lm")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), 19, fill=255)
    return GAME_BOX[0] + GAME_BOX[2] // 2 - w // 2, GAME_BOX[1] + GAME_BOX[3] - 13, np.array(im), np.array(mask) > 127


_TAG_DRAW = ImageDraw.Draw(Image.new("RGB", (1, 1)))


def _draw_goals(img, s: OverlayState, top: int) -> None:
    """The current goal, large; label at y = top."""
    d = ImageDraw.Draw(img)
    _label(d, X0, top, "Goal")
    cur = s.goals[-1][0] if s.goals else s.goal
    if cur:
        d.ellipse((1056, top + 36, 1069, top + 49), fill=TEAL)
        for i, line in enumerate(_wrap_cached(cur, font("semibold", 30), X1 - 1086, 2)):
            d.text((1086, top + 42 + 40 * i), line, font=font("semibold", 30), fill=TEXT, anchor="lm")
    else:
        d.text((1086, top + 42), "No goal yet", font=font("regular", 28), fill=MUTED, anchor="lm")


_NOTE_TAGS = {"belief": (VIOLET, VIOLET_BG), "lesson": (TEAL, TEAL_BG), "place": (AMBER, AMBER_BG)}


def _draw_notes(img, s: OverlayState, top: int) -> None:
    """What it figured out: the 3 newest notebook entries, each tagged with its kind; label at y = top."""
    d = ImageDraw.Draw(img)
    _label(d, X0, top, "What it figured out")
    d.text((X1, top), f"{s.notebook_entries} notes", font=font("mono", 22), fill=MUTED, anchor="rm")
    if not s.notes:
        d.text((X0, top + 48), "Nothing yet", font=font("regular", 24), fill=MUTED, anchor="lm")
    f_tag, f_text = font("semibold", 17), font("regular", 26)
    for k, (kind, text, _votes) in enumerate(s.notes[:3]):
        y = top + 48 + 84 * k
        fg, bg = _NOTE_TAGS.get(kind, (MUTED, LINE))
        word = " ".join(kind.split()).upper()[:20]  # a kind is model text: one short line
        w = d.textlength(word, font=f_tag) + 18
        d.rounded_rectangle((X0, y - 14, X0 + w, y + 14), 12, fill=bg)
        d.text((X0 + w / 2, y), word, font=f_tag, fill=fg, anchor="mm")
        for i, line in enumerate(_wrap_cached(text, f_text, 640, 2)):
            d.text((1160, y + 34 * i), line, font=f_text, fill=TEXT, anchor="lm")


def _draw_strip(img, s: OverlayState) -> None:
    """The run counters under the game picture, with a bar per 5 minutes over the last hour where they move."""
    d = ImageDraw.Draw(img)
    p = s.progress
    turns, stuck, esc = s.hour_bins if len(s.hour_bins) == 3 else ((), (), ())
    cells = (
        ("Play time", _clock(p.clock_s if p else s.uptime_s), MUTED if p and p.as_of else TEXT, turns, TEAL),
        ("Turns", f"{p.turns if p else s.turns:,}", TEXT, (), None),
        ("Stuck", f"{p.stuck if p else s.stuck_total:,}", AMBER, stuck, AMBER),
        ("Big model", f"{p.escalations if p else s.escalations_total:,}", TEXT, esc, VIOLET),
    )
    w = (BAND[2] - BAND[0] - 32) / len(cells)
    f_val = font("mono-bold", 40)
    for i, (label, value, fill, bins, colour) in enumerate(cells):
        x = BAND[0] + 20 + i * w
        if i:
            d.line((x - 12, 944, x - 12, 1032), fill=LINE)
        _spaced(d, (x, 952), label.upper(), font("semibold", 18), MUTED, 1.5)
        d.text((x, 994), _fit_cached(value, f_val, w - 24), font=f_val, fill=fill, anchor="lm")
        if bins:
            top, bw = max(1, max(bins)), (w - 40) / len(bins)
            for k, v in enumerate(bins):
                h = max(2, round(18 * v / top))
                d.rounded_rectangle((x + k * bw, 1036 - h, x + k * bw + bw - 3, 1036), 2,
                                    fill=colour if v else LINE_STRONG)


def _draw_player_lane(img, s: OverlayState, now: float, layer: Layer, top: int) -> int:
    """pimlo's own lane: the thinking or decided bubble, then its keys. Returns the lane's bottom."""
    _draw_bubble(img, s, now, layer, top)
    _draw_actions(img, s, now, top)
    return top + 312


# The side panel's lanes, top to bottom: one drawing unit per role. Framework mode adds the coordinator and
# builder lanes above the player's (approved target: docs/measurements/2026-11-team-mockups/team-A-team.png).
LANES = (_draw_player_lane,)


def _draw_toast(img, s: OverlayState, now: float, layer: Layer) -> None:
    d = ImageDraw.Draw(img)
    t = s.toast
    d.rounded_rectangle(BAND, 12, fill=VIOLET_BG, outline=VIOLET_LINE)
    f_who, f_body = font("semibold", 22), font("regular", 28)
    end = _spaced(d, (52, 951), "OPERATOR", f_who, VIOLET, 1.5)
    d.text((end + 12, 951), _ago(now - t.op_t), font=font("mono", 22), fill=MUTED, anchor="lm")
    d.text((52, 987), _fit_long_cached(t.msg, f_body, 760), font=f_body, fill=TEXT, anchor="lm")
    end = _spaced(d, (52, 1021), "PIMLO", f_who, TEAL, 1.5)
    x = end + 16
    f_reply = font("regular", 24)
    if t.reply is None:
        d.text((x, 1021), "reading it…", font=f_reply, fill=MUTED, anchor="lm")
    else:
        d.text((x, 1021), _fit_long_cached(t.reply, f_reply, max(0, 960 - x)), font=f_reply, fill=TEXT2, anchor="lm")
    if t.waiting:
        f_chip = font("mono", 22)
        text = f"+{t.waiting} waiting"
        x0 = 975 - d.textlength(text, font=f_chip) - 24
        d.rounded_rectangle((x0, 944, 975, 978), 8, outline=VIOLET_LINE)
        d.text(((x0 + 975) / 2, 961), text, font=f_chip, fill=VIOLET, anchor="mm")
    d.rectangle((26, 1046, 997, 1049), fill=VIOLET)
    layer.toast_bar = (26, 1046, 998, 1050)
    layer.toast_end = t.end


def _draw_milestone(img, s: OverlayState, layer: Layer) -> None:
    d = ImageDraw.Draw(img)
    label, wall_s, seen_at = s.milestone
    d.rounded_rectangle(BAND, 12, fill=TEAL)
    _paste_icon(img, "flag", 40, 52, 967, ON_TEAL)
    _spaced(d, (108, 963), "MILESTONE · " + _clock(wall_s), font("bold", 22), BANNER_KICKER)
    d.text((108, 1003), _fit_cached(label, font("bold", 32), 860), font=font("bold", 32), fill=ON_TEAL, anchor="lm")
    layer.banner = (24, 924, 1000, 1052)
    layer.banner_t0 = layer.bezel_run_t0 = seen_at


# -- frame ---------------------------------------------------------------------------------------

def render_layer(state: OverlayState, now: float) -> Layer:
    """Everything except the game picture, drawn; animation is left to animate()."""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    layer = Layer(img=None)
    if state.milestone is not None:
        edge, width = TEAL, 2
    elif state.stuck_since is not None:
        edge, width = AMBER, 2
    elif thinking_now(state):
        edge, width = VIOLET, 2
    else:
        edge, width = LINE, 1
    d.rounded_rectangle(BEZEL, 12, fill=SURFACE, outline=edge, width=width)
    d.rounded_rectangle(PANEL, 12, fill=SURFACE, outline=LINE)
    d.rounded_rectangle(BAND, 12, fill=SURFACE, outline=LINE)
    d.line((X0, 118, X1 - 1, 118), fill=LINE)
    _draw_header(img, state)
    y = 136
    for lane in LANES:
        y = lane(img, state, now, layer, y)
    if thinking_now(state):
        layer.tag = _game_tag(state, now)
    _draw_goals(img, state, y + 30)
    d.line((X0, y + 150, X1 - 1, y + 150), fill=LINE)
    _draw_notes(img, state, y + 170)
    if state.toast is not None:
        _draw_toast(img, state, now, layer)
    elif state.milestone is not None:
        _draw_milestone(img, state, layer)
    else:
        _draw_strip(img, state)
    layer.img = np.array(img)
    return layer



def render_panels(state: OverlayState, now: float, turn_png: bytes | None = None) -> np.ndarray:
    return render_layer(state, now).img  # turn_png is ignored: the thumbnail is gone


def compose(panels: np.ndarray, frame: np.ndarray | None) -> np.ndarray:
    """Return a copy of panels with the game frame scaled into GAME_BOX (or a waiting box)."""
    x, y, w, h = GAME_BOX
    if frame is None or 0 in frame.shape:  # an empty frame cannot be scaled; show the waiting text
        img = Image.fromarray(panels.copy())
        d = ImageDraw.Draw(img)
        d.rectangle((x, y, x + w - 1, y + h - 1), fill=SURFACE)
        d.text((x + w // 2, y + h // 2), "Waiting for the game…", font=font("regular", 28), fill=MUTED,
               anchor="mm")
        return np.array(img)
    out = panels.copy()
    fh, fw = frame.shape[:2]
    k = min(w // fw, h // fh)
    if k >= 1:  # nearest-neighbour integer scale: Pillow copies the same pixels as np.repeat, about 5x faster
        game = np.asarray(Image.fromarray(np.ascontiguousarray(frame)).resize((fw * k, fh * k), Image.NEAREST))
    else:  # frame larger than the box: nearest-neighbour shrink
        s = min(w / fw, h / fh)
        nh, nw = int(fh * s), int(fw * s)
        game = frame[np.arange(nh) * fh // nh][:, np.arange(nw) * fw // nw]
    gh, gw = game.shape[:2]
    ox, oy = x + (w - gw) // 2, y + (h - gh) // 2
    out[oy:oy + gh, ox:ox + gw] = game
    return out


# -- motion: per frame, numpy slice copies only (render_layer is too slow to run each frame) -------

def _ease(x: float) -> float:
    return 1 - (1 - x) ** 3


def _paint(out: np.ndarray, box: tuple[int, int, int, int], value) -> None:
    """Set the pixels of box (x0, y0, x1, y1, exclusive) to value, clipped to out. An array value matches the box."""
    x0, y0, x1, y1 = box
    cx0, cy0 = max(x0, 0), max(y0, 0)
    cx1, cy1 = min(x1, out.shape[1]), min(y1, out.shape[0])
    if cx0 < cx1 and cy0 < cy1:
        if isinstance(value, np.ndarray):
            value = value[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
        out[cy0:cy1, cx0:cx1] = value


def _bezel_run(out: np.ndarray, frac: float) -> None:
    """Paint a RUN_LEN px segment of the bezel edge, clockwise, starting frac (0..1) of the way round."""
    x0, y0, x1, y1 = BEZEL
    w, h = x1 - x0 + 1, y1 - y0 + 1
    per = 2 * (w + h)
    d0 = int(per * frac)
    colour = _rgb(RUN_COLOR)
    # (start distance, length, local [a, b) -> (rows, cols)) for the top, right, bottom and left edges
    edges = (
        (0, w, lambda a, b: (slice(y0, y0 + 2), slice(x0 + a, x0 + b))),
        (w, h, lambda a, b: (slice(y0 + a, y0 + b), slice(x1 - 1, x1 + 1))),
        (w + h, w, lambda a, b: (slice(y1 - 1, y1 + 1), slice(x1 + 1 - b, x1 + 1 - a))),
        (2 * w + h, h, lambda a, b: (slice(y1 + 1 - b, y1 + 1 - a), slice(x0, x0 + 2))),
    )
    for start, length, paint in edges:
        for shift in (0, -per):  # the segment wraps past the top-left corner
            a = max(start, d0 + shift)
            b = min(start + length, d0 + RUN_LEN + shift)
            if a < b:
                out[paint(a - start, b - start)] = colour


def animate(out: np.ndarray, layer: Layer | None, now: float) -> None:
    """Apply the time-based effects of `layer` to the composed frame `out` in place. numpy only; never raises for any
    Layer that render_layer produces; does nothing when layer is None."""
    if layer is None:
        return
    if layer.reveal_t0 is not None and 0 <= now - layer.reveal_t0 < REVEAL_S:
        shown = sum(x1 - x0 for x0, _, x1, _ in layer.reveal_lines) * _ease((now - layer.reveal_t0) / REVEAL_S)
        for x0, y0, x1, y1 in layer.reveal_lines:
            if shown >= x1 - x0:
                shown -= x1 - x0
                continue
            _paint(out, (x0 + int(shown), y0, x1, y1), layer.reveal_bg)
            shown = 0  # the later lines are still fully covered
    if layer.banner is not None and layer.banner_t0 is not None and 0 <= now - layer.banner_t0 < BANNER_S:
        x0, y0, x1, y1 = layer.banner
        cut = x0 + int((x1 - x0) * _ease((now - layer.banner_t0) / BANNER_S))
        _paint(out, (cut, y0, x1, y1), _rgb(SURFACE))
    if layer.bezel_run_t0 is not None and 0 <= now - layer.bezel_run_t0 < RUN_S:
        _bezel_run(out, (now - layer.bezel_run_t0) / RUN_S)
    if layer.tag is not None:  # over the game picture, so after compose: every frame
        x, y, rgb, mask = layer.tag
        region = out[y:y + rgb.shape[0], x:x + rgb.shape[1]]
        region[mask[:region.shape[0], :region.shape[1]]] = rgb[:region.shape[0], :region.shape[1]][
            mask[:region.shape[0], :region.shape[1]]]
    if layer.toast_bar is not None and layer.toast_end is not None:
        x0, y0, x1, y1 = layer.toast_bar
        left = min(1.0, max(0.0, (layer.toast_end - now) / TOAST_S))  # the share of the bar still to run
        _paint(out, (x0 + int((x1 - x0) * left), y0, x1, y1), _rgb(VIOLET_BG))
