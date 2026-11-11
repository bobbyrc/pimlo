# Plan: stream overlay redesign 2 (R1 "Field notes")

Approved design: `docs/measurements/2026-11-stream-redesign/R1-main.png` and `R1-toast.png` (1920×1080),
notes in `docs/measurements/2026-11-stream-redesign.md`. Owner chose R1 on 2026-11-10.

Order: U1 (follower) and U3 (journey module) in parallel → U2 (drawing + journey wiring) → U5 (docs).
U1 and U2 both edit `src/pimlo/overlay.py` and `tests/test_overlay_render.py`, so they run one after the other.

Rules for every unit: Python 3.12, `uv run pytest -q` must pass at the end of your unit (run the tests you
touched while iterating, the full suite at the end). Never raise from `EventFollower.poll`, `render_layer`,
`compose`, `animate` for any input (the bot runs unattended; bad data is skipped). No game words in
product code (`tests/test_no_game_knowledge.py`). Don't edit files outside your list. Don't commit; the
orchestrator commits. If the plan does not cover a decision, stop and report instead of guessing.

## Frozen interfaces

### `src/pimlo/journey.py` (new, U3)

```python
JOURNEY_DIR = "journey"      # runs/<id>/journey/: NNNNNN.png thumbnails + index.json
JOURNEY_MAX = 128            # thumbnails kept; over it, every second one is dropped (the newest always stays)
JOURNEY_MIN_BITS = 20        # a kept screen differs from every kept one in at least this many fingerprint bits
JOURNEY_SHOW = 7             # thumbnails on stream
BLANK_BITS = 4               # a fingerprint with at most this many bits set is near-blank: never kept
THUMB_MAX = (320, 288)       # a larger frame is shrunk to fit before saving

class Journey:
    def __init__(self, run_dir: Path) -> None: ...
    def __len__(self) -> int: ...
    def consider(self, frame: np.ndarray, t: float) -> bool: ...      # True when kept
    def picks(self, n: int = JOURNEY_SHOW) -> tuple[str, ...]: ...    # absolute paths, oldest first, newest last

def load_thumb(path: str, w: int, h: int) -> Image.Image | None: ...  # lru_cache; fits inside w×h; None on error
```

### `src/pimlo/overlay.py` (U1 adds, U2 draws)

```python
TOAST_S = 30  # an operator toast disappears this long after its last update (message, or pimlo's reply)

@dataclass(frozen=True)
class Toast:
    msg: str                 # the operator's message
    op_t: float              # when it was sent (event t)
    reply: str | None        # pimlo's reply, None until it arrives
    end: float               # wall time the toast disappears
    waiting: int             # later messages already sent and queued behind this one

# OverlayState gains (all with defaults):
    screens_found: int = 0
    journey: tuple[str, ...] = ()                     # thumbnail paths, oldest first, newest last
    goals: tuple[tuple[str, int], ...] = ()           # (goal text, turns held), oldest first, current last, at most 3
    goals_total: int = 0                              # goal topics seen in the events file
    notes: tuple[tuple[str, str, int], ...] = ()      # (kind, text, votes) of the 2 newest notebook entries, newest first
    gone: tuple[str, str] | None = None               # (text, how) of the newest notebook tombstone
    stuck_total: int = 0                              # stuck events seen
    escalations_total: int = 0                        # escalate events seen
    toast: Toast | None = None
# OverlayState loses: operator_msg, pimlo_reply, operator_t, chat_active, chat_reply, reply_t.
# ProgressView gains: stuck: int = 0, escalations: int = 0  (from totals.stuck, totals.escalations)
# EventFollower.poll(self, now: float, frame: np.ndarray | None = None) -> OverlayState   (frame: U2)
```

## U1: follower (overlay.py data side)

Files: `src/pimlo/overlay.py` (dataclasses, `EventFollower`, `_progress_view`, constants only; leave drawing
functions alone except deleting nothing), `tests/test_overlay.py`, `tests/test_overlay_render.py` (follower
tests, lines before the `# -- render_layer` marker only).

1. Constants: add `TOAST_S = 30`; delete `REPLY_SHOW_S` and `CHAT_SHOW_S`.
2. Add `Toast` and the new `OverlayState` fields exactly as frozen; remove the six chat fields.
3. `ProgressView`: add `stuck: int = 0`, `escalations: int = 0`; in `_progress_view` set them like `turns`:
   `int(_bounded(totals.get("stuck") or 0, 1e12))`, same for `"escalations"`.
4. Toast queue. In `__init__`: `self._exchanges: deque[list] = deque(maxlen=20)`. In `_fold`:
   - `operator`: `self._exchanges.append([_text(ev.get("text")) or "", t, None, None])` (keep setting nothing else).
   - `reply`: text = `_text(ev.get("text")) or None`; if text: for every exchange `ex` with `ex[2] is None and
     ex[1] <= t`: `ex[2], ex[3] = text, t`. A reply with no such exchange changes nothing.
   - remove the old `_operator_msg/_operator_t/_reply/_reply_t` fields and their uses.
   Module-level pure function, used by `poll`:
   ```python
   def _toast(exchanges, now: float) -> Toast | None:
       """One exchange at a time: each starts when it arrives or when the one before it ends, whichever is
       later, and ends TOAST_S after its last update (its start, or pimlo's reply if that came later)."""
       prev_end = float("-inf"); timeline = []
       for msg, op_t, reply, reply_t in exchanges:
           start = max(op_t, prev_end)
           last = max(start, reply_t) if reply_t is not None else start
           prev_end = start_end = last + TOAST_S
           timeline.append((msg, op_t, reply, start, start_end))
       for i, (msg, op_t, reply, start, end) in enumerate(timeline):
           if start <= now < end:
               waiting = sum(1 for m in timeline[i + 1:] if m[1] <= now)
               return Toast(msg, op_t, reply, end, waiting)
       return None
   ```
5. Goal history. `__init__`: `self._goals: deque[list] = deque(maxlen=3)`, `self._goals_total = 0`. On
   `EV_TURN`, after `self._goal` is set: `g = self._goal`; if `g`: if `self._goals` and (`g == self._goals[-1][0]`
   or `_topic_similarity(g, self._goals[-1][0]) >= TOPIC`): `self._goals[-1][0] = g; self._goals[-1][1] += 1`;
   else `self._goals.append([g, 1]); self._goals_total += 1`. Import: `from pimlo.notebook import TOPIC,
   _topic_similarity` (stuck.py does the same). State: `goals=tuple((g, n) for g, n in self._goals)`,
   `goals_total=self._goals_total`.
6. Counters: `self._stuck_total += 1` on `stuck`; `self._esc_total += 1` on `escalate`; state fields
   `stuck_total`, `escalations_total`.
7. Notebook (`_reload_notebook`, inside the existing try, so any bad shape keeps the last good copy):
   ```python
   newest = sorted((e for e in entries if isinstance(e, dict)), key=lambda e: -(_num(e.get("created")) or 0.0))[:2]
   notes = tuple((_text(e.get("kind"), 20) or "note", _text(e.get("text"), 500),
                  int(_num(e.get("votes")) or 0)) for e in newest)
   tombs = [x for x in (d.get("tombstones") or []) if isinstance(x, dict) and x.get("text")]
   gone = (_text(tombs[-1]["text"], 500), _text(tombs[-1].get("how"), 40) or "removed") if tombs else None
   ```
   Store as `self._notes`, `self._gone`; pass to state.
8. Screens found. `__init__`: `self._screens_mtime = None`, `self._screens_count: int | None = None`,
   `self._new_screens = 0`. On `EV_TURN_START` with `ev.get("screen_new") is True`: `self._new_screens += 1`.
   In `_check_progress`, right after `self._prog_checked = now` (so it runs at the same cadence), call
   `self._reload_screens()`:
   ```python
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
   ```
   State: `screens_found = self._screens_count if self._screens_count is not None else self._new_screens`.
9. Tests (replace the tests of removed fields; keep every other test passing):
   - `_toast`: none before any message; shows a message for 30 s then None; a reply at +10 s extends the end
     to reply + 30; a second message at +5 s waits (`waiting == 1`), then shows from the first one's end
     for 30 s; a reply older than the operator message is not attached; 3 queued messages → `waiting == 2`;
     an exchange from long ago (op_t = now - 3600) gives None.
   - goal history: three turns "Find the exit" / "Find the exit now" (similar topic) / "Talk to the figure"
     → goals == (("Find the exit now", 2), ("Talk to the figure", 1)), goals_total == 2; four topics → only
     the last 3 kept, total 4.
   - counters from stuck/escalate events; progress `stuck`/`escalations` from totals (and 0 when absent).
   - notebook notes newest-first by `created`, votes as int, tombstone `gone`; malformed entries skipped;
     a notebook with no tombstones gives `gone is None`.
   - screens_found from screens.json; falls back to counting `screen_new` turn_starts when the file is absent.
   - Replace `test_follower_tracks_latest_operator_message_and_recent_reply` and the chat tests in
     test_overlay_render.py (`test_chat_*`) with toast-through-follower tests.
   Render tests that use the removed fields (e.g. the `chat` state in `_states()`, `test_operator_exchange_is_violet_in_mind`,
   `test_wrap_caps_operator_line_at_two_lines_with_ellipsis` if it uses them) must still import and run: in
   `_states()` replace the chat state with `OverlayState(goal=goal, thought="Heading left.", toast=Toast("Go up the stairs", now - 5, "On it.", now + 25, 1))`;
   delete `test_operator_exchange_is_violet_in_mind` (U2 adds toast render tests). Drawing code that read the
   removed fields (`_chat`, the `elif s.chat_active` branch in `_draw_mind`) — change only enough to compile:
   replace `s.chat_active` with `s.toast is not None` and make `_chat` read `s.toast.msg`, `s.toast.op_t`,
   `s.toast.reply`, using `s.toast.op_t` where it used `reply_t`. U2 rewrites all drawing anyway.

## U3: journey module + streamer hook

Files: `src/pimlo/journey.py` (new), `tests/test_journey.py` (new), `src/pimlo/streamer.py` (one line).

1. `journey.py` exactly per the frozen interface. Details:
   - `from pimlo.screens import fingerprint` (module-level name, so tests can monkeypatch `journey.fingerprint`).
   - Index file `index.json`: `{"version": 1, "items": [{"file": "000012.png", "fp": "<16 hex digits>", "t": <float>}]}`.
     `__init__` loads it; a missing file, bad JSON, wrong shape, or wrong version → empty list, never raises.
     Items whose PNG is missing are skipped. `self._next` = 1 + the largest number in kept file names, or 0.
   - `consider(frame, t)`: return False unless `frame` is an ndarray with ndim 3, shape[2] == 3, shape[0] > 0,
     shape[1] > 0. `fp = fingerprint(frame)`; False if `fp.bit_count() <= BLANK_BITS`; False if any kept item
     has `(fp ^ int(item["fp"], 16)).bit_count() < JOURNEY_MIN_BITS`. Name `f"{self._next:06d}.png"`.
     `img = Image.fromarray(np.ascontiguousarray(frame.astype(np.uint8)))`; if wider than 320 or taller than 288:
     `img.thumbnail(THUMB_MAX, Image.LANCZOS)`. `self.dir.mkdir(parents=True, exist_ok=True)`; save PNG to
     `name + ".tmp"` (pass `format="PNG"`), then `os.replace`. Append item, `self._next += 1`. If
     `len > JOURNEY_MAX`: `keep = items[::2]`, append `items[-1]` if not already last; unlink dropped files
     (`missing_ok=True`). Write index.json the same way (tmp + `os.replace`). Any `OSError` → return False
     (leave memory consistent: append only after the PNG is in place).
   - `picks(n)`: all paths when `len <= n`; else indices `sorted({round(k * (len - 1) / (n - 1)) for k in range(n)})`.
     Returns `str(self.dir / item["file"])` for each.
   - `load_thumb(path, w, h)`: `@functools.lru_cache(maxsize=64)`; open with PIL, `convert("RGB")`, scale by
     `s = min(w / W, h / H)` to `(max(1, round(W*s)), max(1, round(H*s)))` with `Image.LANCZOS`; return it. Any
     `OSError` or `ValueError` → None.
2. `streamer.py`: in `run`, change `state = follower.poll(time.time())` to `state = follower.poll(time.time(), frame)`.
   Nothing else. (U2 adds the `frame` parameter to `poll`; until then this line would fail, so U3 must NOT
   make this edit — leave it to U2. U3 touches only journey.py and test_journey.py.)
3. Tests (`tests/test_journey.py`, temp dirs only): two different random frames kept (use
   `np.random.default_rng(seed).integers(0, 256, (144, 160, 3), dtype=np.uint8)` with seeds 1 and 2); the same
   frame twice → second False; a flat frame (all 128) → False (blank); a new `Journey(run_dir)` reloads the
   items and `picks()` equals the old one; malformed index.json → empty, no raise; a 640×576 frame is saved
   ≤ 320×288; no `.tmp` files left; `picks` with 10 items and n=7 returns 7 paths, first item first and the newest
   last; cap: monkeypatch `journey.JOURNEY_MIN_BITS = 1`, `journey.JOURNEY_MAX = 8` and `journey.fingerprint`
   to return `(i << 8) | 0xFF` for the i-th call; add 9 → 5 items kept, newest kept, dropped PNGs deleted;
   `load_thumb` fits 92×82 keeping aspect for a 160×144 PNG (92×83? compute: s = min(92/160, 82/144) = 0.569 → 91×82)
   and returns None for a non-image file.

## U2: drawing (overlay.py render side) + journey wiring

Files: `src/pimlo/overlay.py`, `tests/test_overlay_render.py` (render section), `tests/test_overlay.py`
(render tests only), `src/pimlo/streamer.py` (the one line in U3 step 2).

Reference images: `docs/measurements/2026-11-stream-redesign/R1-main.png` and `R1-toast.png`. Coordinates below
are final; `font(face, size)`, `_spaced`, `_label`, `_fit`, `_fit_long`, `_wrap_head`, `_clock`, `_ago`,
`_mark`, `_paste_icon`, `_lit_key`, `_status` already exist — reuse them. "lm" = PIL anchor left-middle,
"rm" right-middle, "mm" middle-middle.

Frame:
- `GAME_BOX = (32, 36, 960, 864)`; `BEZEL = (24, 28, 999, 907)`; `PANEL = (1024, 28, 1895, 1051)`;
  `BAND = (24, 924, 999, 1051)` (journey band / toast box, inclusive); `X0, X1 = 1056, 1864` (panel content).
  Delete `CX0, CX1, VAL_X, MIND_Y0, MIND_Y1, PROG_Y0, RULE_YS` and every function that used only them
  (`_draw_goal`, `_notice`, `_thought`, `_pressed`, `_noted`, `_previous`, `_chat`, `_draw_mind`, `_draw_items`,
  `_draw_progress`, `_draw_header`), plus `REPLY_SHOW_S`/`CHAT_SHOW_S` leftovers.
- Background `BG`; bezel `rounded_rectangle(BEZEL, 12, fill=SURFACE, outline=edge, width=width)` with the
  existing edge rule (teal 2 px on milestone, amber 2 px while stuck, else LINE 1 px); panel
  `rounded_rectangle(PANEL, 12, fill=SURFACE, outline=LINE)`; band `rounded_rectangle(BAND, 12, fill=SURFACE, outline=LINE)`.
- Rules (1 px LINE, from x 1056 to 1863) at y 208, 552, 772.

Header: "pimlo" `font("bold", 40)` TEXT "lm" at (1056, 76). Tagline "teaching itself to play · no hints, no
rewinds" `font("regular", 20)` TEXT2 "lm" at (1184, 80). Status pill: `_status(s)` label, right edge x 1863,
box y 54..97, radius 22, same inner layout as today's pill (dot 12 px at x0+18, label at x0+40, `semibold 22`,
tracking 2), vertical centre 76.

Counters row: 5 columns, column i at `x = 1056 + round(i * 161.6)`. Label `font("semibold", 18)` MUTED,
`_spaced(..., tracking=1.5)` upper-case, "lm" at y 135. Value `font("mono-bold", 30)` "lm" at y 168, fitted
to 150 px; colour TEXT except "Stuck" in AMBER. Columns and values (p = s.progress):
`("Play time", _clock(p.clock_s if p else s.uptime_s))` (value MUTED when `p and p.as_of`),
`("Turns", f"{p.turns if p else s.turns:,}")`, `("Screens", f"{s.screens_found:,}")`,
`("Stuck", f"{p.stuck if p else s.stuck_total:,}")`, `("Big model", f"{p.escalations if p else s.escalations_total:,}")`.

Speech bubble:
- `img.paste(_mark(), (1056, 236), _mark())`.
- Bubble `rounded_rectangle((1122, 228, 1863, 465), 16, fill=SURFACE3, outline=LINE_STRONG)`; tail: polygon
  `[(1122, 250), (1110, 262), (1122, 274)]` fill LINE_STRONG, then `[(1123, 251), (1111.5, 262), (1123, 273)]` fill SURFACE3.
- Header line, centre y 254, from x 1144: in flight (`s.thinking_since is not None`): label "BIGGER MODEL" if
  `s.escalate_reason` else "THINKING", `font("semibold", 20)` VIOLET, tracking 2; then 8 px; `font("mono", 22)`
  VIOLET `f"{int(now - s.thinking_since)} s"`. Idle: label "THOUGHT" MUTED, then 8 px, mono MUTED
  `f"{s.last_latency_s:.1f} s"` when known. Right: model `_fit(d, s.slow_model or "", font("mono", 22), 300)` MUTED
  "rm" at (1841, 254).
- Body: `font("regular", 30)`, width 697 from x 1144, `_wrap_head(..., 4)`, line i "lm" at y `299 + 42 * i`.
  Text and colour: `f"Turn failed: {s.turn_error}"` in RED when `s.turn_error`; else `s.thought` TEXT; else
  "No thoughts yet" MUTED. Reveal (keep): when `s.thought` and not `s.turn_error` and `s.turn_t` is not None and
  `0 <= now - s.turn_t < 3`: append `(1144, top, 1144 + ceil(textlength) + 2, top + 42)` per line with
  `top = 299 + 42*i - 21`, `layer.reveal_bg = _rgb(SURFACE3)`, `layer.reveal_t0 = s.turn_t`.

Action row (centre y 505), only when `s.buttons or s.expect`: "pressed" `font("regular", 24)` MUTED "lm" at
(1122, 505); x = 1122 + textlength + 14; each button b: `w = ceil(textlength(b, mono-bold 22)) + 28`; stop
when `x + w > 1600` and draw `f"+{remaining}"` mono 22 MUTED instead; else paste `_lit_key(b, w)` at
(x, 485) (it is 40 px tall) and `x += w + 8`. Then x += 6: "→" `font("mono", 24)` LINE_STRONG "lm"; x += 38:
"expects " regular 24 MUTED, then `_fit_long(d, s.expect, font("regular", 24), 1864 - x)` TEXT2. No buttons:
skip the keys (and the "pressed" word) and start at x 1122 with "expects ".

Goals: `_label(d, 1056, 585, "Goals")`; when `s.goals_total`: `f"{s.goals_total} so far"` mono 22 MUTED "rm" at
(1864, 585). Current goal = `s.goals[-1]` if `s.goals` else `(s.goal, 0)` when `s.goal`:
teal dot `ellipse((1056, 618, 1069, 631), fill=TEAL)`; text `font("semibold", 28)` TEXT, width 608 from x 1086,
`_wrap_head(..., 2)`, lines "lm" at y 624 and 660; right `f"now · {n} turn{'s' if n != 1 else ''}"` mono 22 TEAL
"rm" at (1864, 626) when n > 0. No goal: "No goal yet" regular 28 MUTED "lm" at (1086, 624). Earlier goals
`s.goals[-2::-1][:2]` (newest first), row k centre y `705 + 34 * k`: dot `ellipse((1060, y - 3, 1065, y + 2), fill=MUTED)`;
text `_fit(d, g, font("regular", 22), 600)` MUTED "lm" at (1086, y); `f"{n} turns"` mono 22 MUTED "rm" at (1864, y).

What it figured out: `_label(d, 1056, 805, "What it figured out")`; `f"{s.notebook_entries} notes"` mono 22
MUTED "rm" at (1864, 805). Tag colours: belief (VIOLET, VIOLET_BG), lesson (TEAL, TEAL_BG), place (AMBER,
AMBER_BG), anything else (TEXT2, SURFACE3). Row k (k = 0, 1) for `s.notes`, `yy = 832 + 78 * k`:
tag box `rounded_rectangle((1056, yy + 3, 1139, yy + 31), 6, fill=bg)`, kind upper-case `font("semibold", 18)`
tracking 1.5 fg, centred in the box (compute width with `_spaced_width` and start at `1097 - w / 2`, "lm" at
y yy + 17); text `font("regular", 24)` TEXT, width 608 from x 1156, `_wrap_head(..., 2)`, lines "lm" at
`yy + 14 + 32 * i`; vote dots k=0..4: `ellipse((1794 + 15*k, yy + 9, 1803 + 15*k, yy + 18), fill=TEAL if k < min(votes, 5) else SURFACE3)`.
Gone row, `yy = 988`, when `s.gone`: tag "GONE" (RED, RED_BG); text `_fit(d, text, font("regular", 24), 548)`
MUTED "lm" at (1156, yy + 14) with a 2 px MUTED line through it at y yy + 15 from x 1156 to the text end; how
(underscores → spaces) `font("mono", 20)` RED "rm" at (1864, yy + 16). No notes and no gone: "Nothing yet"
regular 24 MUTED "lm" at (1056, 846).

Journey band (drawn when there is no toast and no milestone banner): `_label(d, 48, 957, "Journey")`;
`f"{s.screens_found:,}"` `font("mono-bold", 40)` TEXT "lm" at (48, 1000); "screens found" regular 20 MUTED "lm"
at (48, 1034). Thumbnails `s.journey[-7:]`, slot i at x = 212 + 108 * i, box (x, 945, x + 95, 1030):
`rounded_rectangle(box, 8, fill="#000000", outline=TEAL if newest else LINE_STRONG, width=2)`; `im = load_thumb(path, 92, 82)`;
paste centred in the box when not None. Newest (last) also gets a NEW tag: text "NEW" `font("semibold", 18)`
tracking 1.5, box `(x + 8, 953, x + 8 + w + 16, 979)` radius 6 fill TEAL, text ON_TEAL "lm" at (x + 16, 966).
No thumbnails: "No screens kept yet" regular 22 MUTED "lm" at (212, 988).

Toast (when `s.toast`, drawn instead of the journey band): `rounded_rectangle(BAND, 12, fill=VIOLET_BG, outline=VIOLET_LINE)`;
"OPERATOR" `font("semibold", 22)` VIOLET tracking 1.5 "lm" at (52, 951), then 12 px, `_ago(now - toast.op_t)`
mono 22 MUTED; message `_fit_long(d, toast.msg, font("regular", 28), 760)` TEXT "lm" at (52, 987); "PIMLO"
`semibold 22` TEAL tracking 1.5 "lm" at (52, 1021), then 16 px, reply `_fit_long(..., font("regular", 24), 960 - x)`
TEXT2, or "reading it…" MUTED. When `toast.waiting`: chip text `f"+{toast.waiting} waiting"` mono 22 VIOLET,
box `(975 - tw - 24, 944, 975, 978)` radius 8 outline VIOLET_LINE, text "mm" in the box. Countdown bar: draw
`rectangle((26, 1046, 997, 1049), fill=VIOLET)`; set `layer.toast_bar = (26, 1046, 998, 1050)` and
`layer.toast_end = toast.end`.

Milestone (when `s.milestone` and no toast): `rounded_rectangle(BAND, 12, fill=TEAL)`; flag icon 40 px ON_TEAL
at (52, 967); "MILESTONE · " + `_clock(wall_s)` `font("bold", 22)` BANNER_KICKER `_spaced` "lm" at (108, 963);
label `_fit(d, label, font("bold", 32), 860)` ON_TEAL "lm" at (108, 1003). `layer.banner = (24, 924, 1000, 1052)`,
`layer.banner_t0 = layer.bezel_run_t0 = seen_at`.

Layer / animate:
- Delete `keys`, `keys_lit`, `keys_t0`, `sweep` and their animate code and constants (`KEY_STEP_S`, `KEY_HOLD_S`,
  `SWEEP_PERIOD_S`); keep reveal, banner wipe and bezel run.
- Add `toast_bar: tuple[int, int, int, int] | None = None` and `toast_end: float | None = None`. In `animate`:
  when both set, `frac = min(1, max(0, (layer.toast_end - now) / TOAST_S))`; paint
  `(x0 + int((x1 - x0) * frac), y0, x1, y1)` with `_rgb(VIOLET_BG)`.

Journey wiring:
- `from pimlo.journey import Journey, load_thumb`. `EventFollower.__init__`: `self._journey = Journey(self.run_dir)`,
  `self._pending_screen_t: float | None = None`. In `_fold` on `EV_TURN_START` with `ev.get("screen_new") is True`:
  `self._pending_screen_t = t`.
- `poll(self, now, frame=None)`: after `_read_events()`, `if self._pending_screen_t is not None and frame is not None:`
  `if now - self._pending_screen_t < 10: self._journey.consider(frame, self._pending_screen_t)`; then
  `self._pending_screen_t = None`. (A screen_new replayed from an old events file at startup is not the screen
  on the bus now, hence the 10 s limit.) State: `journey=self._journey.picks()`.
- `streamer.py`: `state = follower.poll(time.time(), frame)`.

Tests (rewrite the render section of `tests/test_overlay_render.py` and render tests in `tests/test_overlay.py`
for the new layout; keep the helper tests, the never-raise/garbage tests and the 120 ms budget test):
- every `_states()` entry renders (1080, 1920, 3); the game box is never painted by render_layer or animate;
  margins outside bezel, panel and band are BG; no text pixels outside the panel content x range in the panel.
- compose scales 160×144 by 6 into GAME_BOX, centred; a 320×224 frame by 3.
- toast: band region shows VIOLET_BG; "+N waiting" chip only when waiting; the countdown bar shrinks in
  `animate` (left part VIOLET, right part VIOLET_BG after 15 s); no toast → band shows SURFACE and journey text.
- journey thumbnails pasted (write two PNGs in tmp, put their paths in `journey`, check non-black pixels inside
  the slot boxes and TEAL on the newest slot's outline); missing thumbnail path does not raise.
- counters use progress totals when present, follower counts otherwise; "Stuck" value drawn in AMBER.
- goals: previous goals drawn (spy on `ImageDraw.text` like `_spy_labels` does), "now · 2 turns".
- notes: tag colours per kind; gone row drawn with the strike line.
- speech bubble header says THINKING with seconds only while in flight, BIGGER MODEL when escalated, THOUGHT
  when idle; Turn failed in RED.
- the full state renders under 120 ms (existing test).
- follower + journey: an events file with a `turn_start` `screen_new: true` at t = now - 1 and `poll(now, frame)`
  with a random frame writes one thumbnail into `run_dir/journey/` and `state.journey` has its path; the same with
  t = now - 3600 writes nothing.

## U5: docs

Files: `AGENTS.md`, `docs/measurements/2026-11-stream-redesign.md`.
- AGENTS.md: a gotcha bullet "Stream journey thumbnails" (what, where `runs/<id>/journey/`, bounded at 128 PNGs of
  at most 320×288 plus index.json, atomic writes, kept only for a new screen ≥ 20 fingerprint bits from every kept
  one, written by the streamer process via the overlay follower, the 10 s rule). In the events/overlay text: the
  operator toast (`TOAST_S` 30 s from the last update, one at a time, "+N waiting"). Where to look table: a row
  for the stream overlay (`src/pimlo/overlay.py`, `src/pimlo/journey.py`, `docs/measurements/2026-11-stream-redesign.md`).
- Measurements doc: a "Phase 2: implementation" section with before/after numbers (filled by the orchestrator).
