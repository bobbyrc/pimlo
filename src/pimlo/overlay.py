"""Stream overlay: the game picture, pimlo's latest turn and its progress, drawn for viewers.

Knows nothing about any game: every value shown is something the bot itself knows or does.
"""

import functools
import json
import math
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pimlo.notebook import TOPIC, _topic_similarity
from pimlo.progress import EV_TURN, EV_TURN_FAILED, EV_TURN_START, F_TURNS, event_kind, upgrade_progress

W, H = 1920, 1080
GAME_BOX = (32, 36, 1120, 1008)  # x, y, w, h: game scaled to the largest integer factor, centred
BEZEL = (24, 28, 1159, 1051)     # inclusive box drawn around GAME_BOX
PANEL = (1192, 28, 1895, 1051)   # inclusive box of the right-hand panel
CX0, CX1 = 1224, 1864            # panel content x range
VAL_X = 1352                     # value column of the Pressed / Expects / Noted rows
MIND_Y0, MIND_Y1 = 338, 772      # the "mind" section: nothing is inked below MIND_Y1 by it
PROG_Y0 = 812                    # top of the progress section
RULE_YS = (172, 318, 792)        # 1 px separators from CX0 to CX1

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
REVEAL_S, KEY_STEP_S, KEY_HOLD_S = 1.5, 0.25, 0.4                     # per-frame motion, see animate()
SWEEP_PERIOD_S, BANNER_S, RUN_S, RUN_LEN = 1.6, 0.3, 1.2, 320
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
    journey: tuple[str, ...] = ()                     # thumbnail paths, oldest first, newest last
    goals: tuple[tuple[str, int], ...] = ()           # (goal text, turns held), oldest first, current last, at most 3
    goals_total: int = 0                              # goal topics seen in the events file
    notes: tuple[tuple[str, str, int], ...] = ()      # (kind, text, votes) of the 2 newest notebook entries, newest first
    gone: tuple[str, str] | None = None               # (text, how) of the newest notebook tombstone
    stuck_total: int = 0                              # stuck events seen
    escalations_total: int = 0                        # escalate events seen
    toast: Toast | None = None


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
        self._turns = 0
        self._esc_reason: str | None = None
        self._turn_error: str | None = None
        self._last_stuck: float | None = None
        self._prog_checked: float | None = None
        self._prog_mtime: int | None = None
        self._prog_doc: dict | None = None
        self._prog_reached: list = []
        self._seen_ms: set[str] | None = None  # milestone ids seen; None until the first valid doc
        self._milestone: tuple[str, float, float] | None = None

    def poll(self, now: float) -> OverlayState:
        self._read_events()
        self._reload_notebook()
        self._reload_run()
        self._check_progress(now)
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
            thinking_since=self._thinking_since,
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
            progress=(_progress_view(self._prog_doc, self._prog_reached, now)
                      if self._prog_doc is not None else None),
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
        )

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
            self._fold(event_kind(ev.get("kind")), ev, float(ev.get("t")))
        except (TypeError, ValueError, AttributeError, ArithmeticError):
            pass  # a malformed event is skipped, never fatal

    def _fold(self, kind: str, ev: dict, t: float) -> None:
        if kind == "start":
            self._start_t = t
        elif kind == EV_TURN_START:
            self._thinking_since = t
            self._slow_model = _text(ev.get("model"), 200) or None
            self._escalated = bool(ev.get("escalated"))
            if ev.get("screen_new") is True:
                self._new_screens += 1
            if not self._escalated:
                self._esc_reason = None
            elif self._esc_reason is None:  # the bot emits "escalate" before every escalated turn
                self._esc_reason = "stuck"
        elif kind == EV_TURN:
            self._thinking_since = None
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
            self._notebook_ops = [_text(s, 500) for s in _items(ev.get("notebook_ops")) if isinstance(s, str)][:20]
            self._problems = len(_items(ev.get("problems")))
            self._turn_t = t
            self._turns += 1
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
            self._esc_reason = "operator" if ev.get("reason") == "operator" else "stuck"
        elif kind == EV_TURN_FAILED:
            self._thinking_since = None
            self._turn_error = _text(ev.get("error")) or "turn failed"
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
                for ex in self._exchanges:
                    if ex[2] is None and ex[1] <= t:
                        ex[2], ex[3] = text, t
        elif kind == "stuck":
            self._stuck_t.append(t)
            self._last_stuck = t
            self._stuck_total += 1
        elif kind == "paused":
            self._paused = True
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
            goal, named = _text(d.get("goal")) or None, d.get("named") or {}
            question = _text(fast.get("question")) or None
            newest = sorted((e for e in entries if isinstance(e, dict)),
                            key=lambda e: -(_num(e.get("created")) or 0.0))[:2]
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
    reveal_bg: tuple[int, int, int] = (0x13, 0x15, 0x1c)      # colour behind those lines (SURFACE or TEAL_BG)
    reveal_t0: float | None = None                            # wall time the text arrived; None = no reveal
    keys: list[tuple[int, int, int, int]] = field(default_factory=list)          # keycap boxes (x0, y0, x1, y1), x1/y1 exclusive, press order
    keys_lit: list[np.ndarray] = field(default_factory=list)  # lit keycap pixels, shape (y1-y0, x1-x0, 3) per key
    keys_t0: float | None = None
    sweep: tuple[int, int, int, int] | None = None            # thinking bar track (x0, y0, x1, y1), exclusive
    banner: tuple[int, int, int, int] | None = None           # milestone banner box, exclusive
    banner_t0: float | None = None
    bezel_run_t0: float | None = None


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


def _draw_header(img, s: OverlayState, now: float, layer: Layer) -> None:
    d = ImageDraw.Draw(img)
    if s.milestone is not None:
        label, wall_s, seen_at = s.milestone
        d.rounded_rectangle((1224, 60, 1863, 151), 12, fill=TEAL)
        _paste_icon(img, "flag", 40, 1248, 86, ON_TEAL)
        _spaced(d, (1304, 87), "MILESTONE · " + _clock(wall_s), font("bold", 22), BANNER_KICKER)
        d.text((1304, 121), _fit(d, label, font("bold", 32), 536), font=font("bold", 32), fill=ON_TEAL, anchor="lm")
        layer.banner = (1224, 60, 1864, 152)
        layer.banner_t0 = layer.bezel_run_t0 = seen_at
        return
    img.paste(_mark(), (1224, 60), _mark())
    d.text((1288, 84), "pimlo", font=font("bold", 44), fill=TEXT, anchor="lm")
    label, fg, bg, line = _status(s)
    f_pill = font("semibold", 22)
    x1 = CX1 - 1
    x0 = x1 - (18 + 12 + 10 + _spaced_width(d, label.upper(), f_pill) + 18)
    d.rounded_rectangle((x0, 62, x1, 105), 22, fill=bg, outline=line)
    d.ellipse((x0 + 18, 78, x0 + 30, 90), fill=fg)
    _spaced(d, (x0 + 40, 84), label.upper(), f_pill, fg)
    d.text((CX0, 137), "An AI teaching itself to play. No hints, no rewinds.",
           font=font("regular", 24), fill=TEXT2, anchor="lm")


def _draw_goal(img, s: OverlayState) -> None:
    d = ImageDraw.Draw(img)
    _label(d, CX0, 206, "Goal")
    if s.goal:
        f = font("semibold", 30)
        for i, line in enumerate(_wrap_head(d, s.goal, f, 640, 2)):
            d.text((CX0, 226 + i * 38), line, font=f, fill=TEXT, anchor="la")
    else:
        d.text((CX0, 226), "No goal yet", font=font("regular", 28), fill=MUTED, anchor="la")


def _notice(img, y: int, fg: str, bg: str, line: str, icon: str, title: str, body: str) -> int:
    d = ImageDraw.Draw(img)
    y += 16
    lines = _wrap(d, body, font("regular", 24), 562, max_lines=2)
    hh = 14 + 32 + 32 * len(lines) + 14
    d.rounded_rectangle((CX0, y, CX1 - 1, y + hh - 1), 10, fill=bg, outline=line)
    _paste_icon(img, icon, 28, CX0 + 18, y + 16, fg)
    d.text((CX0 + 60, y + 14), _fit(d, title, font("semibold", 24), CX1 - CX0 - 60),
           font=font("semibold", 24), fill=fg, anchor="la")
    for i, ln in enumerate(lines):
        d.text((CX0 + 60, y + 46 + i * 32), ln, font=font("regular", 24), fill=TEXT2, anchor="la")
    return y + hh


def _thought(img, y: int, s: OverlayState, now: float, layer: Layer, dim: bool) -> None:
    """The thought (dim when it is the previous one) and the rows that follow it."""
    d = ImageDraw.Draw(img)
    f_body, f_small = font("regular", 28), font("regular", 24)
    expect_lines = _wrap_head(d, s.expect, f_small, 512, 2) if s.expect else []
    rows = ((56 if s.buttons else 0) + (16 + 32 * len(expect_lines) if expect_lines else 0)
            + (48 if s.notebook_ops or s.problems else 0))
    n = max(2, min(6, (MIND_Y1 - (y + 14) - rows) // 38))
    text = f"“{s.thought}”" if s.thought else "No thoughts yet"
    colour = TEXT if s.thought and not dim else MUTED
    lines = _wrap_head(d, text, f_body, 640, n)
    for i, line in enumerate(lines):
        d.text((CX0, y + 14 + i * 38), line, font=f_body, fill=colour, anchor="la")
    if s.thought:  # the quote marks are teal
        d.text((CX0, y + 14), "“", font=f_body, fill=TEAL, anchor="la")
        if lines[-1].endswith("”"):
            end = CX0 + d.textlength(lines[-1], font=f_body) - d.textlength("”", font=f_body)
            d.text((end, y + 14 + (len(lines) - 1) * 38), "”", font=f_body, fill=TEAL, anchor="la")
    if not dim and s.turn_t is not None and 0 <= now - s.turn_t < 3:
        for i, line in enumerate(lines):
            ly = y + 14 + i * 38
            layer.reveal_lines.append((CX0, ly, CX0 + math.ceil(d.textlength(line, font=f_body)) + 2, ly + 38))
        layer.reveal_bg = _rgb(SURFACE)
        layer.reveal_t0 = s.turn_t
    y += 14 + len(lines) * 38
    if s.buttons and y + 56 <= MIND_Y1:
        y = _pressed(img, y, s, now, layer)
    if expect_lines and y + 16 + 32 * len(expect_lines) <= MIND_Y1:
        y += 16
        d.text((CX0, y), "Expects", font=f_small, fill=MUTED, anchor="la")
        for i, line in enumerate(expect_lines):
            d.text((VAL_X, y + i * 32), line, font=f_small, fill=TEXT2, anchor="la")
        y += 32 * len(expect_lines)
    if (s.notebook_ops or s.problems) and y + 48 <= MIND_Y1:
        _noted(img, y, s)


def _pressed(img, y: int, s: OverlayState, now: float, layer: Layer) -> int:
    d = ImageDraw.Draw(img)
    f_key, f_mono = font("mono-bold", 22), font("mono", 22)
    y += 16
    d.text((CX0, y + 20), "Pressed", font=font("regular", 24), fill=MUTED, anchor="lm")
    x = VAL_X
    for i, b in enumerate(s.buttons):
        w = math.ceil(d.textlength(b, font=f_key)) + 28
        kx = x + 42 if i else x  # 10 px, 22 px arrow, 10 px before a key after the first
        if kx + w > CX1:
            marker = f"+{len(s.buttons) - i}"
            mx = min(kx, CX1 - d.textlength(marker, font=f_mono))
            d.text((mx, y + 20), marker, font=f_mono, fill=MUTED, anchor="lm")
            break
        if i > 0:
            x += 10
            _paste_icon(img, "arrow", 22, x, y + 9, MUTED)
            x += 32
        d.rounded_rectangle((x, y, x + w - 1, y + 39), 8, fill=LINE_STRONG)
        d.rounded_rectangle((x + 1, y + 1, x + w - 2, y + 36), 7, fill=SURFACE3)
        d.text((x + w / 2, y + 19), b, font=f_key, fill=TEXT, anchor="mm")
        layer.keys.append((x, y, x + w, y + 40))
        layer.keys_lit.append(_lit_key(b, w))
        x += w
    if layer.keys and s.turn_t is not None and 0 <= now - s.turn_t < 5:
        layer.keys_t0 = s.turn_t
    return y + 40


def _noted(img, y: int, s: OverlayState) -> None:
    d = ImageDraw.Draw(img)
    f_mono = font("mono", 22)
    y += 16
    d.text((CX0, y), "Noted", font=font("regular", 24), fill=MUTED, anchor="la")
    cw = 0.0
    if s.problems:
        txt = f"{s.problems} slip" + ("s" if s.problems > 1 else "")
        f_slip = font("semibold", 22)
        tw = d.textlength(txt, font=f_slip)
        cw = 22 + 8 + tw
        _paste_icon(img, "x", 22, round(CX1 - cw), y + 5, RED)
        d.text((CX1 - tw, y + 16), txt, font=f_slip, fill=RED, anchor="lm")
    if s.notebook_ops:
        avail = (CX1 - VAL_X) - (cw + 16 if s.problems else 0)
        value = _fit_long(d, "  ·  ".join(s.notebook_ops), f_mono, avail)
        d.text((VAL_X, y + 16), value, font=f_mono, fill=TEXT2, anchor="lm")
    else:
        d.text((VAL_X, y + 16), "—", font=f_mono, fill=MUTED, anchor="lm")


def _previous(img, y: int, s: OverlayState, now: float, layer: Layer,
              label: str = "Previous thought", dim: bool = True) -> None:
    """A captioned thought. The age shows only while a turn is in flight: the streamer redraws every
    second only then, so an age drawn while idle would freeze."""
    d = ImageDraw.Draw(img)
    y += 18
    end = _label(d, CX0, y, label, anchor="la")
    if s.thinking_since is not None and s.turn_t is not None:
        d.text((end + 12, y), _age(now - s.turn_t), font=font("mono", 22), fill=MUTED, anchor="la")
    _thought(img, y + 20, s, now, layer, dim=dim)


def _chat(img, y: int, s: OverlayState, now: float, layer: Layer) -> None:
    """The operator's message box and pimlo's reply box; replaces the thought while chat is active."""
    d = ImageDraw.Draw(img)
    f_body, f_mono, f_who = font("regular", 28), font("mono", 22), font("semibold", 22)
    y += 14
    op_lines = _wrap_head(d, s.toast.msg, f_body, 604, 2)
    hh = 14 + 28 + 6 + 38 * len(op_lines) + 14
    d.rounded_rectangle((CX0, y, CX1 - 1, y + hh - 1), 10, fill=VIOLET_BG, outline=VIOLET_LINE)
    who_end = _spaced(d, (CX0 + 18, y + 28), "OPERATOR", f_who, VIOLET, 1.5)
    d.text((who_end + 12, y + 28), _ago(now - s.toast.op_t), font=f_mono, fill=MUTED, anchor="lm")
    for i, line in enumerate(op_lines):
        d.text((CX0 + 18, y + 48 + i * 38), line, font=f_body, fill=TEXT, anchor="la")
    y += hh + 14
    replied = s.toast.reply is not None
    if replied:
        lines = _wrap_head(d, s.toast.reply, f_body, 604, max(1, min(4, (MIND_Y1 - y - 62) // 38)))
    else:
        lines = ["Reading it…"]
    hh = 14 + 28 + 6 + 38 * len(lines) + 14
    d.rounded_rectangle((CX0, y, CX1 - 1, y + hh - 1), 10, fill=TEAL_BG, outline=TEAL_LINE)
    who_end = _spaced(d, (CX0 + 18, y + 28), "PIMLO", f_who, TEAL, 1.5)
    if replied:
        d.text((who_end + 12, y + 28), _ago(now - s.toast.op_t), font=f_mono, fill=MUTED, anchor="lm")
    for i, line in enumerate(lines):
        d.text((CX0 + 18, y + 48 + i * 38), line, font=f_body, fill=TEXT if replied else MUTED, anchor="la")
    if replied and 0 <= now - s.toast.op_t < 3:
        for i, line in enumerate(lines):
            ly = y + 48 + i * 38
            layer.reveal_lines.append(
                (CX0 + 18, ly, CX0 + 18 + math.ceil(d.textlength(line, font=f_body)) + 2, ly + 38))
        layer.reveal_bg = _rgb(TEAL_BG)
        layer.reveal_t0 = s.toast.op_t


def _draw_mind(img, s: OverlayState, now: float, layer: Layer) -> None:
    d = ImageDraw.Draw(img)
    f_mono = font("mono", 22)
    inflight = s.thinking_since is not None
    esc = s.escalate_reason is not None
    slow = inflight and (esc or now - s.thinking_since >= 10)
    model = s.slow_model or ""
    y = MIND_Y0
    # header row
    if esc:
        f_chip = font("semibold", 22)
        tw = _spaced_width(d, "BIGGER MODEL", f_chip, 1.5)
        chip_x1 = CX0 + 12 + tw + 12 - 1
        d.rounded_rectangle((CX0, y, chip_x1, y + 35), 8, fill=VIOLET_BG, outline=VIOLET_LINE)
        _spaced(d, (CX0 + 12, y + 18), "BIGGER MODEL", f_chip, VIOLET, 1.5)
        reason = "answering the operator" if s.escalate_reason == "operator" else "stuck twice in a row"
        d.text((chip_x1 + 12, y + 18), reason, font=f_mono, fill=VIOLET, anchor="lm")
    else:
        _label(d, CX0, y + 18, "Thinking" if inflight else "Last turn")
    if slow:
        meta = (f"{int(now - s.thinking_since)} s", VIOLET)
    elif esc:
        meta = (f"{s.last_latency_s:.1f} s", MUTED) if s.last_latency_s is not None else None
    elif s.last_latency_s is not None:
        suffix = f" · {s.last_latency_s:.1f} s"
        head = _fit(d, model, f_mono, 420 - d.textlength(suffix, font=f_mono))
        meta = ((head + suffix) if head else suffix[3:], MUTED)
    else:
        meta = (_fit(d, model, f_mono, 420), MUTED) if model else None
    if meta:
        d.text((CX1, y + 18), meta[0], font=f_mono, fill=meta[1], anchor="rm")
    y += 36
    if slow:
        d.rounded_rectangle((CX0, y + 12, CX1 - 1, y + 15), 2, fill=SURFACE3)
        layer.sweep = (CX0, y + 12, CX1, y + 16)
        y += 16
    if esc and inflight:
        y += 14
        d.text((CX0, y), "Model", font=font("regular", 24), fill=MUTED, anchor="la")
        d.text((VAL_X, y + 2), _fit(d, model, f_mono, 512), font=f_mono, fill=TEXT2, anchor="la")
        y += 32
    # body
    if s.turn_error:
        y = _notice(img, y, RED, RED_BG, RED_LINE, "x", "Turn failed", s.turn_error)
        _previous(img, y, s, now, layer)
    elif s.toast is not None:
        _chat(img, y, s, now, layer)
    elif s.stuck_since is not None:
        n = s.stuck_recent
        title = f"Stuck — {_ordinal(n)} time in 10 minutes" if n >= 2 else "Stuck"
        y = _notice(img, y, AMBER, AMBER_BG, AMBER_LINE, "alert", title,
                    "Its last presses repeated or changed nothing.")
        if s.thought:
            _previous(img, y, s, now, layer, "Last thought", dim=False)
        else:
            _thought(img, y, s, now, layer, dim=False)
    elif esc and inflight:
        _previous(img, y, s, now, layer)
    else:
        if s.thought:
            _previous(img, y, s, now, layer, "Last thought", dim=False)
        else:
            _thought(img, y, s, now, layer, dim=False)


def _draw_items(d, items: list[tuple[str, str]], y: int) -> None:
    """Label/value pairs, greedily wrapped into at most two lines 640 px wide."""
    f_label, f_value, sep = font("regular", 22), font("semibold", 22), "  ·  "
    sep_w = d.textlength(sep, font=f_label)
    rows, cur, cur_w = [], [], 0.0
    for label, value in items:
        label = _fit(d, label, f_label, 320)
        head_w = d.textlength(f"{label} ", font=f_label)
        fitted = _fit_long(d, value, f_value, 640 - head_w)
        if fitted != value:  # wider than a line on its own: its value is cut
            value = fitted
        item_w = head_w + d.textlength(value, font=f_value)
        if cur and cur_w + sep_w + item_w > 640:
            rows.append(cur)
            if len(rows) == 2:
                cur = []
                break
            cur, cur_w = [], 0.0
        cur_w += (sep_w if cur else 0.0) + item_w
        cur.append((label, value))
    if cur:
        rows.append(cur)
    for i, row in enumerate(rows):
        x, yy = CX0, y + 30 * i
        for j, (label, value) in enumerate(row):
            if j:
                d.text((x, yy), sep, font=f_label, fill=MUTED, anchor="la")
                x += sep_w
            head = f"{label} "
            d.text((x, yy), head, font=f_label, fill=MUTED, anchor="la")
            x += d.textlength(head, font=f_label)
            d.text((x, yy), value, font=f_value, fill=TEXT, anchor="la")
            x += d.textlength(value, font=f_value)


def _draw_progress(img, s: OverlayState, now: float) -> None:
    d = ImageDraw.Draw(img)
    p, y0 = s.progress, PROG_Y0
    x = _label(d, CX0, y0 + 30, "Progress")
    if p and p.as_of:
        d.text((x + 16, y0 + 30), f"as of {time.strftime('%H:%M', time.localtime(p.as_of))}",
               font=font("mono", 22), fill=MUTED, anchor="lm")
    clock = _clock(p.clock_s if p else s.uptime_s)
    f_clock = font("mono-bold", 44)
    d.text((CX1, y0 + 26), clock, font=f_clock, fill=TEXT, anchor="rm")
    label = "PLAY TIME" if p else "UP"
    f_lab = font("semibold", 22)
    lab_x = CX1 - d.textlength(clock, font=f_clock) - 12 - _spaced_width(d, label, f_lab, 1)
    _spaced(d, (lab_x, y0 + 30), label, f_lab, MUTED, 1)
    if p:
        if p.splits:
            for i, (split, wall_s, t) in enumerate(p.splits[:2]):
                y = y0 + 56 + i * 40
                fresh = now - t < 600
                colour = TEAL if fresh else MUTED
                _paste_icon(img, "flag", 22, CX0, y + 9, colour)
                f_t = font("mono", 24)
                tsec = _clock(wall_s)
                d.text((CX1, y + 20), tsec, font=f_t, fill=colour, anchor="rm")
                f_l = font("semibold", 24) if fresh else font("regular", 24)
                room = CX1 - d.textlength(tsec, font=f_t) - 16 - (CX0 + 34)
                d.text((CX0 + 34, y + 20), _fit(d, split, f_l, room), font=f_l,
                       fill=TEAL if fresh else TEXT2, anchor="lm")
        else:
            d.text((CX0, y0 + 76), "No milestones yet", font=font("regular", 24), fill=MUTED, anchor="lm")
        items = p.display + [("Turns", f"{p.turns:,}"), ("Presses", f"{p.presses:,}")]
        y_items = y0 + 148
    else:
        d.text((CX0, y0 + 76), "No progress data for this run yet.", font=font("regular", 24), fill=MUTED,
               anchor="lm")
        items = [("Turns", f"{s.turns:,}"), ("Presses", f"{s.decisions:,}")]
        if s.run_name:
            items.append(("Run", s.run_name))
        y_items = y0 + 108
    _draw_items(d, items, y_items)


# -- frame ---------------------------------------------------------------------------------------

def render_layer(state: OverlayState, now: float) -> Layer:
    """Everything except the game picture, drawn; animation is left to a later step."""
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    layer = Layer(img=None)
    if state.milestone is not None:
        edge, width = TEAL, 2
    elif state.stuck_since is not None:
        edge, width = AMBER, 2
    else:
        edge, width = LINE, 1
    d.rounded_rectangle(BEZEL, 12, fill=SURFACE, outline=edge, width=width)
    d.rounded_rectangle(PANEL, 12, fill=SURFACE, outline=LINE, width=1)
    for ry in RULE_YS:
        d.line((CX0, ry, CX1 - 1, ry), fill=LINE)
    _draw_header(img, state, now, layer)
    _draw_goal(img, state)
    _draw_mind(img, state, now, layer)
    _draw_progress(img, state, now)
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
    n = min(len(layer.keys), len(layer.keys_lit))
    if layer.keys_t0 is not None and n and 0 <= now - layer.keys_t0 < n * KEY_STEP_S + KEY_HOLD_S:
        i = min(int((now - layer.keys_t0) / KEY_STEP_S), n - 1)  # the last key holds past the others
        _paint(out, layer.keys[i], layer.keys_lit[i])
    if layer.sweep is not None:
        x0, y0, x1, y1 = layer.sweep
        tw = x1 - x0
        bw = int(tw * 0.22)
        phase = (now % SWEEP_PERIOD_S) / SWEEP_PERIOD_S
        bx = x0 - bw + int((tw + bw) * phase)
        _paint(out, (max(x0, bx), y0, min(x1, bx + bw), y1), _rgb(VIOLET))
    if layer.banner is not None and layer.banner_t0 is not None and 0 <= now - layer.banner_t0 < BANNER_S:
        x0, y0, x1, y1 = layer.banner
        cut = x0 + int((x1 - x0) * _ease((now - layer.banner_t0) / BANNER_S))
        _paint(out, (cut, y0, x1, y1), _rgb(SURFACE))
    if layer.bezel_run_t0 is not None and 0 <= now - layer.bezel_run_t0 < RUN_S:
        _bezel_run(out, (now - layer.bezel_run_t0) / RUN_S)
