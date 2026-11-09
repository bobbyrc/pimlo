"""Cockpit overlay: the bot's event log and notebook drawn as panels around the game picture.

Knows nothing about any game: every value shown is something the bot itself knows or does.
"""

import io
import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
GAME_BOX = (560, 24, 800, 720)  # x, y, w, h: the game is scaled to fit, centred

BG, PANEL, BORDER, TEXT, DIM = "#0e0f14", "#171923", "#2a2d3a", "#d8dbe6", "#8a90a6"
SLOW, FAST, MEM, WAIT = "#c9a2ff", "#5fd4c4", "#ffd84d", "#9bbc0f"
FONT_PATH = "/System/Library/Fonts/Menlo.ttc"
FAST_WINDOW_S, STUCK_WINDOW_S, RESET_S = 60, 600, 10
REPLY_SHOW_S = 20  # how long pimlo's reply replaces its thought on stream
STUCK_SHOW_S, CHAT_SHOW_S, MILESTONE_SHOW_S = 60, 90, 8
PROGRESS_POLL_S, PROGRESS_STALE_S, PROGRESS_VERSION = 2.0, 30, 1  # progress.json: re-check, stale, format


def _font(size: int):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except OSError:
        return ImageFont.load_default(size)


FONTS = {size: _font(size) for size in (18, 20, 24, 32)}


@dataclass
class ProgressView:
    clock_s: int                               # play clock, whole seconds
    as_of: float | None                        # `updated` when the file is stale, else None
    splits: list[tuple[str, float, float]]     # (label, reached.wall_s, reached.t), latest reached.t first
    display: list[tuple[str, str]]             # (label, value) from `display`, file order
    looks: int
    presses: int


@dataclass
class OverlayState:
    slow_model: str | None = None; goal: str | None = None; thought: str = ""
    thinking_since: float | None = None   # t of the open look_start, None when idle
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
    operator_msg: str | None = None                                # latest operator chat message
    pimlo_reply: str | None = None                                 # pimlo's reply, while it is recent
    looks: int = 0                                                 # look events seen
    expect: str = ""                                               # latest look's "expect"
    buttons: list[str] = field(default_factory=list)               # latest look's "buttons"
    notebook_ops: list[str] = field(default_factory=list)          # latest look's "notebook_ops" (str only)
    problems: int = 0                                              # len(latest look's "problems")
    look_t: float | None = None                                    # t of the latest look event
    escalate_reason: str | None = None                             # "operator" | "stuck" while escalated
    look_error: str | None = None                                  # latest look_failed error, until next look
    stuck_since: float | None = None                               # t of the latest stuck, while recent
    operator_t: float | None = None                                # t of the latest operator message
    chat_active: bool = False                                      # operator exchange should be on screen
    chat_reply: str | None = None                                  # pimlo's reply to the latest operator message
    reply_t: float | None = None                                   # t of that reply (None with chat_reply)
    progress: ProgressView | None = None                           # None = no progress data yet
    milestone: tuple[str, float, float] | None = None              # (label, reached.wall_s, seen_at) while new


def _reached(doc: dict) -> list[tuple[str, str, float, float]]:
    """(id, label, wall_s, t) for each reached milestone. Raises on malformed fields."""
    milestones = doc.get("milestones")
    out = []
    for m in milestones if isinstance(milestones, list) else []:
        if isinstance(m, dict) and isinstance(m.get("reached"), dict):
            r = m["reached"]
            out.append((str(m.get("id")), str(m.get("label") or m.get("id")),
                        float(r["wall_s"]), float(r["t"])))
    return out


def _progress_view(doc: dict, reached: list, now: float) -> ProgressView:
    """Build the view from a checked doc. Raises on malformed fields."""
    totals = doc["totals"]
    updated, wall = float(doc["updated"]), float(totals["wall_s"])
    age = now - updated
    if age <= PROGRESS_STALE_S:
        clock_s, as_of = int(wall + max(0.0, age)), None
    else:
        clock_s, as_of = int(wall), updated
    display = doc.get("display") if isinstance(doc.get("display"), list) else []
    return ProgressView(
        clock_s=clock_s, as_of=as_of,
        splits=[(label, w, t) for _, label, w, t in sorted(reached, key=lambda r: -r[3])],
        display=[(str(d["label"]), str(d["value"])) for d in display
                 if isinstance(d, dict) and "label" in d and "value" in d],
        looks=int(totals.get("looks") or 0), presses=int(totals.get("presses") or 0),
    )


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
        self._look_buttons = 0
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
        self._operator_msg: str | None = None
        self._reply: str | None = None
        self._reply_t = 0.0
        self._expect = ""
        self._buttons: list[str] = []
        self._notebook_ops: list[str] = []
        self._problems = 0
        self._look_t: float | None = None
        self._looks = 0
        self._esc_reason: str | None = None
        self._look_error: str | None = None
        self._last_stuck: float | None = None
        self._operator_t: float | None = None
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
        decisions = self._fast_total + self._look_buttons
        if self._paused:
            status = "paused"
        elif now < self._resetting_until:
            status = "resetting"
        else:
            status = ""
        # chat: pimlo's reply counts only when it answers the latest operator message
        replied = self._operator_t is not None and bool(self._reply) and self._reply_t >= self._operator_t
        chat_reply = self._reply if replied else None
        reply_t = self._reply_t if replied else None
        last = max(self._operator_t, reply_t) if replied else self._operator_t
        chat_active = last is not None and now - last < CHAT_SHOW_S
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
            operator_msg=self._operator_msg,
            pimlo_reply=self._reply if self._reply and now - self._reply_t < REPLY_SHOW_S else None,
            looks=self._looks,
            expect=self._expect,
            buttons=list(self._buttons),
            notebook_ops=list(self._notebook_ops),
            problems=self._problems,
            look_t=self._look_t,
            escalate_reason=self._esc_reason if self._escalated else None,
            look_error=self._look_error,
            stuck_since=(self._last_stuck
                         if self._last_stuck is not None and now - self._last_stuck < STUCK_SHOW_S else None),
            operator_t=self._operator_t,
            chat_active=chat_active,
            chat_reply=chat_reply,
            reply_t=reply_t,
            progress=(_progress_view(self._prog_doc, self._prog_reached, now)
                      if self._prog_doc is not None else None),
            milestone=(self._milestone
                       if self._milestone is not None and now - self._milestone[2] < MILESTONE_SHOW_S else None),
        )

    def _check_progress(self, now: float) -> None:
        """Re-read progress.json at most every PROGRESS_POLL_S seconds, and only when its mtime changed."""
        if self._prog_checked is not None and now - self._prog_checked < PROGRESS_POLL_S:
            return
        self._prog_checked = now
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
            doc = json.loads(path.read_text())
            if not isinstance(doc, dict) or doc.get("version") != PROGRESS_VERSION:
                return
            reached = _reached(doc)
            _progress_view(doc, reached, now)  # raises on malformed fields: no progress data
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return
        self._prog_doc, self._prog_reached = doc, reached
        self._note_milestones(reached, now)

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
            self._fold(ev.get("kind"), ev, float(ev.get("t")))
        except (TypeError, ValueError, AttributeError):
            pass  # a malformed event is skipped, never fatal

    def _fold(self, kind: str, ev: dict, t: float) -> None:
        if kind == "start":
            self._start_t = t
        elif kind == "look_start":
            self._thinking_since = t
            self._slow_model = ev.get("model")
            self._escalated = bool(ev.get("escalated"))
            if not self._escalated:
                self._esc_reason = None
            elif self._esc_reason is None:  # the bot emits "escalate" before every escalated look
                self._esc_reason = "stuck"
        elif kind == "look":
            self._thinking_since = None
            self._thought = ev.get("thought") or ""
            self._goal = ev.get("goal") or None
            self._latency_s = ev.get("latency_s")
            self._prompt_tokens = ev.get("prompt_tokens")
            completion = ev.get("completion_tokens")
            self._tok_per_s = (
                completion / self._latency_s
                if completion is not None and self._latency_s
                else None
            )
            buttons = ev.get("buttons") or []
            self._look_buttons += len(buttons)
            self._actions.extend(f"{b} (slow)" for b in buttons)
            self._expect = ev.get("expect") or ""
            self._buttons = [str(b) for b in buttons]
            self._notebook_ops = [s for s in ev.get("notebook_ops") or [] if isinstance(s, str)]
            self._problems = len(ev.get("problems") or [])
            self._look_t = t
            self._looks += 1
            self._look_error = None
        elif kind == "escalate":
            self._esc_reason = "operator" if ev.get("reason") == "operator" else "stuck"
        elif kind == "look_failed":
            self._thinking_since = None
            self._look_error = str(ev.get("error") or "look failed")
        elif kind == "fast":
            self._fast_total += 1
            self._fast_t.append(t)
            self._probs = ev.get("probs") or {}
            if ev.get("latency_ms") is not None:
                self._lat.append(float(ev["latency_ms"]))
            self._actions.append(f"{'+'.join(ev.get('buttons') or [])} (fast)")
        elif kind == "operator":
            self._operator_msg = ev.get("text") or None
            self._operator_t = t
        elif kind == "reply":
            self._reply, self._reply_t = ev.get("text") or None, t
        elif kind == "stuck":
            self._stuck_t.append(t)
            self._last_stuck = t
        elif kind == "paused":
            self._paused = True
        elif kind == "resumed_play":
            self._paused = False
        elif kind == "command":
            name, args = ev.get("name"), ev.get("args") or {}
            if name == "reset":
                self._resetting_until = t + RESET_S
            elif name == "set_models":
                self._slow_model = args.get("slow", self._slow_model)

    def _reload_notebook(self) -> None:
        path = self.run_dir / "notebook.json"
        try:
            mtime = path.stat().st_mtime_ns
            if mtime == self._nb_mtime:
                return
            d = json.loads(path.read_text())
            fast = d.get("fast") or {}
            entries = d.get("entries") or []
            lessons = [e["text"] for e in entries if e.get("kind") == "lesson"][-3:]
            goal, named = d.get("goal") or None, d.get("named") or {}
            question = fast.get("question")
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            return  # missing or unreadable: keep the last good copy
        self._nb_mtime = mtime
        self._nb_goal, self._fast_q, self._named = goal, question, named
        self._lessons, self._nb_entries = lessons, len(entries)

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
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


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


def _txt(d, xy, s: str, size: int, fill: str, anchor: str = "la") -> None:
    d.text(xy, s, font=FONTS[size], fill=fill, anchor=anchor)


def _panel(d, box, heading: str, color: str) -> None:
    d.rounded_rectangle(box, radius=8, fill=PANEL, outline=BORDER, width=1)
    x0, y0, x1, _ = box
    _txt(d, (x0 + 20, y0 + 16), _fit(d, heading, FONTS[18], x1 - x0 - 40), 18, color)


def _uptime(s: float) -> str:
    h, rem = divmod(int(s), 3600)
    return f"{h}h {rem // 60:02d}m" if h else f"{rem // 60}m {rem % 60:02d}s"


# -- panels ------------------------------------------------------------------------------------

def _draw_planner(d, s: OverlayState) -> None:
    heading = "PLANNER" + (f" · {s.slow_model}" if s.slow_model else "")
    heading += " · ESCALATED" if s.escalated else ""
    _panel(d, (24, 24, 540, 424), heading, SLOW)
    x, width, y = 44, 476, 74  # below the 18 px heading
    if s.goal:
        for line in _wrap(d, s.goal, FONTS[24], width, max_lines=2):
            _txt(d, (x, y), line, 24, TEXT)      # drawn twice, 1 px apart: a bold-ish weight
            _txt(d, (x + 1, y), line, 24, TEXT)
            y += 34
    else:
        _txt(d, (x, y), "no goal yet", 20, DIM)
        y += 34
    if s.operator_msg:
        for line in _wrap(d, f"operator: {s.operator_msg}", FONTS[20], width, max_lines=2):
            _txt(d, (x, y), line, 20, FAST)
            y += 28
    y += 12
    body = f"pimlo: {s.pimlo_reply}" if s.pimlo_reply else s.thought
    max_lines = 6 if s.operator_msg else 8  # the operator line takes two lines of room
    for line in _wrap(d, body, FONTS[20], width, max_lines=max_lines):
        _txt(d, (x, y), line, 20, TEXT if s.pimlo_reply else DIM)
        y += 28


def _draw_saw(img, d, s: OverlayState, now: float, look_png: bytes | None) -> None:
    _panel(d, (24, 444, 540, 744), "WHAT IT SAW", DIM)
    if look_png is not None:
        try:
            thumb = Image.open(io.BytesIO(look_png)).convert("RGB")
            w = 200
            h = round(thumb.height * w / thumb.width)
            if h > 250:
                h = 250
                w = round(thumb.width * h / thumb.height)
            img.paste(thumb.resize((w, h), Image.NEAREST), (40, 490))
        except OSError:
            pass  # an unreadable thumbnail is simply not shown
    if s.thinking_since is not None:
        thinking = f"{max(0.0, now - s.thinking_since):.0f}s"
    elif s.last_latency_s is not None:
        thinking = f"{s.last_latency_s:.1f}s"
    else:
        thinking = "-"
    speed = f"{s.tok_per_s:.0f} tok/s" if s.tok_per_s is not None else "-"
    prompt = f"{s.prompt_tokens} tok" if s.prompt_tokens is not None else "-"
    for i, (label, value) in enumerate([("thinking", thinking), ("speed", speed), ("prompt", prompt)]):
        y = 490 + i * 40
        _txt(d, (264, y), label, 20, DIM)
        _txt(d, (496, y), value, 20, TEXT, anchor="ra")


def _draw_fast(d, s: OverlayState) -> None:
    _panel(d, (1380, 24, 1896, 424), "FAST LAYER", FAST)
    if not s.fast_question:
        _txt(d, (1400, 74), "the planner is driving", 20, DIM)
        return
    lines = _wrap(d, s.fast_question, FONTS[20], 476, max_lines=3)
    for i, line in enumerate(lines):
        _txt(d, (1400, 74 + i * 28), line, 20, TEXT)
    y = 74 + len(lines) * 28 + 16
    for label, p in sorted(s.fast_probs.items(), key=lambda kv: -kv[1]):
        p = min(1.0, max(0.0, p))
        _txt(d, (1400, y), _fit(d, label, FONTS[20], 110), 20, TEXT)
        d.rounded_rectangle((1520, y + 4, 1800, y + 14), radius=2, fill=BORDER)
        if p > 0:
            d.rounded_rectangle((1520, y + 4, 1520 + round(280 * p), y + 14), radius=2, fill=FAST)
        _txt(d, (1812, y), f"{p:.2f}".lstrip("0"), 20, TEXT)
        y += 30


def _draw_speed(d, s: OverlayState) -> None:
    _panel(d, (1380, 444, 1896, 744), "DECISION SPEED", DIM)
    last = f"{s.fast_latency_ms[-1]:.0f} ms" if s.fast_latency_ms else "-"
    for i, (label, value) in enumerate([("last call", last), ("calls / min", str(s.fast_calls_per_min))]):
        y = 490 + i * 40
        _txt(d, (1400, y), label, 20, DIM)
        _txt(d, (1876, y), value, 20, TEXT, anchor="ra")
    vals = s.fast_latency_ms[-30:]
    if vals:
        top, base, slot = 664, 724, 15
        peak = max(vals) or 1.0
        first = 30 - len(vals)  # newest bar at the right
        for i, v in enumerate(vals):
            bar = max(2, int((base - top) * v / peak))
            x = 1400 + (first + i) * slot
            d.rectangle((x, base - bar, x + 10, base), fill=FAST)


def _draw_figured(d, s: OverlayState) -> None:
    _panel(d, (24, 764, 800, 1056), "WHAT PIMLO HAS FIGURED OUT", DIM)
    y = 810
    named = list(s.named.items())[-5:]
    for name, addr in named:
        _txt(d, (44, y), _fit(d, f"{name} @ 0x{addr:04X}", FONTS[20], 736), 20, TEXT)
        y += 26
    for text in s.lessons:
        _txt(d, (44, y), _fit(d, text, FONTS[20], 736), 20, DIM)
        y += 26
    if not named and not s.lessons:
        _txt(d, (44, y), "nothing named yet", 20, DIM)


def _draw_actions(d, s: OverlayState) -> None:
    _panel(d, (820, 764, 1500, 1056), "ACTION LOG", DIM)
    if not s.actions:
        _txt(d, (840, 810), "no actions yet", 20, DIM)
        return
    # the newest whole actions that fit in two lines, oldest of them first
    for k in range(len(s.actions), 0, -1):
        lines = _wrap(d, " · ".join(s.actions[-k:]), FONTS[20], 640)
        if len(lines) <= 2:
            break
    for i, line in enumerate(lines):
        _txt(d, (840, 810 + i * 28), line, 20, TEXT)


def _draw_run(d, s: OverlayState) -> None:
    _panel(d, (1520, 764, 1896, 1056), "RUN", DIM)
    _txt(d, (1540, 810), "run", 20, DIM)
    _txt(d, (1876, 810), _fit(d, s.run_name or "-", FONTS[20], 260), 20, TEXT, anchor="ra")
    y = 846
    if s.status:
        _txt(d, (1540, y), s.status, 32, MEM)
        y += 40
    rows = [
        ("uptime", _uptime(s.uptime_s)),
        ("decisions", str(s.decisions)),
        ("fast share", f"{s.fast_share * 100:.0f}%"),
        ("notebook", str(s.notebook_entries)),
        ("stuck (10 min)", str(s.stuck_recent)),
    ]
    for i, (label, value) in enumerate(rows):
        _txt(d, (1540, y + i * 36), label, 20, DIM)
        _txt(d, (1876, y + i * 36), value, 20, TEXT, anchor="ra")


def render_panels(state: OverlayState, now: float, look_png: bytes | None) -> np.ndarray:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    _draw_planner(d, state)
    _draw_saw(img, d, state, now, look_png)
    _draw_fast(d, state)
    _draw_speed(d, state)
    _draw_figured(d, state)
    _draw_actions(d, state)
    _draw_run(d, state)
    return np.array(img)


def compose(panels: np.ndarray, frame: np.ndarray | None) -> np.ndarray:
    """Return a copy of panels with the game frame scaled into GAME_BOX (or a waiting box)."""
    x, y, w, h = GAME_BOX
    if frame is None or 0 in frame.shape:  # an empty frame cannot be scaled; show the waiting box
        img = Image.fromarray(panels)
        d = ImageDraw.Draw(img)
        d.rectangle((x, y, x + w - 1, y + h - 1), fill=WAIT)
        d.text((x + w // 2, y + h // 2), "waiting for game", font=FONTS[20], fill=BG, anchor="mm")
        return np.array(img)
    out = panels.copy()
    fh, fw = frame.shape[:2]
    k = min(w // fw, h // fh)
    if k >= 1:  # nearest-neighbour integer scale
        game = np.repeat(np.repeat(frame, k, axis=0), k, axis=1)
    else:  # frame larger than the box: nearest-neighbour shrink
        s = min(w / fw, h / fh)
        nh, nw = int(fh * s), int(fw * s)
        game = frame[np.arange(nh) * fh // nh][:, np.arange(nw) * fw // nw]
    gh, gw = game.shape[:2]
    ox, oy = x + (w - gw) // 2, y + (h - gh) // 2
    out[oy:oy + gh, ox:ox + gw] = game
    return out
