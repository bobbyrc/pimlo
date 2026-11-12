"""Mockups, round 2 (2026-11-12): run counters move to the strip under the game; the side panel shows one agent
(today) or the three framework-mode agents (player, builder, coordinator). Not product code.

Single-agent states use the live run's real events, notebook and screen. Three-agent states use ILLUSTRATIVE data
shaped like the framework-mode spec's events (role_start, role_turn, tool_defined, tool_run_start, tool_progress,
tool_run); the experiment is not built yet.

usage: uv run python docs/measurements/team_mockups.py RUN_COPY HISTORY_JSONL OUT_DIR
"""
import base64, io, json, math, shutil, sys, tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo import overlay as ov
from pimlo.overlay import (EventFollower, compose, font, render_layer, animate, _spaced, _wrap_cached, _fit_cached,
                           _mark, _rgb, _runs, _clock, X0, X1, BG, SURFACE, SURFACE3, LINE, LINE_STRONG, TEXT, TEXT2,
                           MUTED, VIOLET, VIOLET_BG, VIOLET_LINE, TEAL, TEAL_BG, TEAL_LINE, TEAL_KEY_LINE, ON_TEAL,
                           AMBER, AMBER_BG, RED, RED_BG, RUN_COLOR, GAME_BOX)

RUN, HIST, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
EVENTS = [json.loads(l) for l in open(RUN / "events.jsonl")]
RECORDS = [json.loads(l) for l in open(HIST)]
PNG = {r["frame"]["sha"]: r["frame"]["png"] for r in RECORDS if r.get("frame") and "png" in r["frame"]}
STARTS = [e for e in EVENTS if e["kind"] == "turn_start"]
START = min((e["t"] for e in STARTS), key=lambda t: abs(t - max(r["t"] for r in RECORDS)))
T = START + 9.0  # 9 s into a turn's thinking: the most common state on stream

BLUE, BLUE_BG, BLUE_LINE = "#8ab8ff", "#16213a", "#30507e"    # builder
ROSE, ROSE_BG, ROSE_LINE = "#f2a7c9", "#2c1a26", "#6b3a57"    # coordinator
ROLE = {"player": (TEAL, TEAL_BG, TEAL_LINE, "p"), "builder": (BLUE, BLUE_BG, BLUE_LINE, "B"),
        "coordinator": (ROSE, ROSE_BG, ROSE_LINE, "C")}

# ILLUSTRATIVE three-agent moment (shaped like the spec's events; not a real run)
TEAM = {
    "player": {"state": "tool", "since": 6.0, "thought": "The fence row blocks UP here. I will walk RIGHT along it "
               "with walk_until_blocked and try UP where it stops.",
               "call": ("walk_until_blocked", "dir=RIGHT"), "presses": ["RIGHT"] * 5, "limit": 32},
    "builder": {"state": "thinking", "since": 14.0, "trigger": "tool_failed",
                "about": "step_until_open v1 stopped: until never held after 16 presses (the screen kept changing)",
                "draft": "v2: stop when the screen stays the same after a press"},
    "coordinator": {"state": "idle", "ago": 41.0, "next_in": 4,
                    "note": "UP is blocked along the whole fence row so far. Walk RIGHT to the row's end, then UP.",
                    "rule": ("edit", "A on a sign shows text", "A does nothing")},
    "messages": [  # newest first: (seconds ago, from, to, label, kind)
        (6, "player", "game", "walk_until_blocked(RIGHT)", "call"),
        (22, "player", "builder", "result: step_until_open ✗ 16 presses", "fail"),
        (41, "coordinator", "player", "note: walk RIGHT to the row's end, then UP", "note"),
        (44, "coordinator", "builder", "request #3: stop when the screen stops changing", "request"),
        (95, "builder", "library", "defined walk_until_blocked v1", "tool"),
        (130, "coordinator", "rule-book", "+ UP is blocked along the fence row", "rule"),
    ],
    "tools": [("walk_until_blocked", 1, "run", 2, 2), ("step_until_open", 1, "fixing", 0, 2), ("step", 2, "ok", 12, 12),
              ("face", 1, "ok", 5, 5), ("talk_until_quiet", 1, "fail", 0, 3), ("back_out", 2, "ok", 3, 4)],
    "rules": 14, "rules_hour": 3, "tools_over_time": [0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 6, 6],
    "rules_over_time": [3, 4, 5, 6, 6, 8, 9, 10, 11, 12, 13, 14],
}


def frame_at(t):
    r = min(RECORDS, key=lambda r: abs(r["t"] - t))
    return np.array(Image.open(io.BytesIO(base64.b64decode(PNG[r["frame"]["sha"]]))).convert("RGB"))


def state_at(t):
    tmp = Path(tempfile.mkdtemp())
    for name in ("notebook.json", "progress.json", "run.json", "screens.json"):
        if (RUN / name).exists():
            shutil.copy(RUN / name, tmp / name)
    f = EventFollower(tmp)
    path = tmp / "events.jsonl"
    path.touch()
    recent = {e["t"] for e in STARTS if t - 120 < e["t"] <= t}
    with open(path, "a") as out:
        for e in EVENTS:
            if e["t"] > t:
                break
            out.write(json.dumps(e) + "\n")
            if e["t"] in recent:
                out.flush()
                f.poll(now=e["t"] + 0.2, frame=frame_at(e["t"]))
    return f.poll(now=t, frame=frame_at(START))


def rate_series(t, kind, bins=12, span=3600):
    out = [0] * bins
    for e in EVENTS:
        if e["kind"] == kind and t - span < e["t"] <= t:
            out[min(bins - 1, int((e["t"] - (t - span)) // (span / bins)))] += 1
    return out


def moves_before(t, n=6):
    moves, cur = [], None
    for e in EVENTS:
        if e["t"] > t:
            break
        if e["kind"] in ("turn_early", "turn") and cur is None:
            cur = {"t": e["t"], "buttons": e.get("buttons") or [], "ops": []}
        if e["kind"] == "turn" and cur is not None:
            cur["ops"] = e.get("notebook_ops") or []
        elif e["kind"] == "turn_start" and cur is not None:
            cur.update(new=bool(e.get("screen_new")), changed=bool(e.get("screen_changed")))
            moves.append(cur)
            cur = None
    return moves[-n:]


# ------------------------------------------------------------------ shared drawing helpers -------------------
def blank_panel(img):
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((1024, 28, 1895, 1051), 12, fill=SURFACE, outline=LINE)
    d.rounded_rectangle((24, 924, 999, 1051), 12, fill=SURFACE, outline=LINE)
    return d


def pill_text(d, x, y, text, fg, bg, size=18, pad=10, h=28):
    f = font("semibold", size)
    w = d.textlength(text, font=f) + 2 * pad
    d.rounded_rectangle((x, y - h / 2, x + w, y + h / 2), h / 2 - 2, fill=bg)
    d.text((x + w / 2, y), text, font=f, fill=fg, anchor="mm")
    return x + w


def avatar(img, x, y, role, size=44, lit=False):
    col, bg, line, letter = ROLE[role]
    d = ImageDraw.Draw(img)
    if role == "player":
        m = _mark().resize((size, size))
        img.paste(m, (x, y), m)
    else:
        d.rounded_rectangle((x, y, x + size, y + size), size // 4, fill=bg, outline=col, width=2)
        d.text((x + size / 2, y + size / 2), letter, font=font("mono-bold", int(size * 0.55)), fill=col, anchor="mm")
    if lit:
        d.rounded_rectangle((x - 4, y - 4, x + size + 4, y + size + 4), size // 4 + 4, outline=col, width=2)


def key_runs(img, x, y, buttons, active=None, done=False, size=20, h=36, limit=X1 - 20):
    d = ImageDraw.Draw(img)
    f = font("mono-bold", size)
    for label, n, first in _runs(buttons):
        text = label if n == 1 else f"{label} ×{n}"
        w = math.ceil(d.textlength(text, font=f)) + 26
        if x + w > limit:
            d.text((x, y + h / 2), "…", font=font("mono", 22), fill=MUTED, anchor="lm")
            return x + 30
        last = first + n - 1
        if done or (active is not None and last < active):
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill="#1a1d27", outline=LINE_STRONG)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=MUTED, anchor="mm")
        elif active is not None and first <= active <= last:
            d.rounded_rectangle((x - 3, y - 3, x + w + 3, y + h + 3), 10, outline=RUN_COLOR, width=2)
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=TEAL_KEY_LINE)
            d.rounded_rectangle((x + 1, y + 1, x + w - 1, y + h - 4), 7, fill=TEAL)
            d.text((x + w / 2, y + h / 2 - 2), text, font=f, fill=ON_TEAL, anchor="mm")
        else:
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=SURFACE, outline=TEAL_LINE, width=2)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=TEAL, anchor="mm")
        x += w + 8
    return x


def spark(d, x, y, w, h, series, col):
    top = max(1, max(series))
    bw = w / len(series)
    for i, v in enumerate(series):
        bh = max(2, round(h * v / top))
        d.rounded_rectangle((x + i * bw, y + h - bh, x + i * bw + bw - 3, y + h), 2, fill=col if v else LINE_STRONG)


def game_tag(out, text, fg, bg):
    img = Image.fromarray(out)
    d = ImageDraw.Draw(img)
    f = font("semibold", 22)
    w = d.textlength(text, font=f) + 56
    x0 = GAME_BOX[0] + GAME_BOX[2] / 2 - w / 2
    y0 = GAME_BOX[1] + GAME_BOX[3] - 13
    d.rounded_rectangle((x0, y0, x0 + w, y0 + 38), 19, fill=bg, outline=fg, width=2)
    d.ellipse((x0 + 18, y0 + 13, x0 + 30, y0 + 25), fill=fg)
    d.text((x0 + 40, y0 + 19), text, font=f, fill=fg, anchor="lm")
    return np.array(img)


# ------------------------------------------------------------------ the strip: run counters ------------------
def counters_single(s, t):
    p = s.progress
    return [("Play time", _clock(p.clock_s if p else s.uptime_s), TEXT, rate_series(t, "turn"), TEAL),
            ("Turns", f"{p.turns if p else s.turns:,}", TEXT, None, None),
            ("Stuck", f"{p.stuck if p else s.stuck_total:,}", AMBER, rate_series(t, "stuck"), AMBER),
            ("Big model", f"{p.escalations if p else s.escalations_total:,}", TEXT, rate_series(t, "escalate"), VIOLET)]


def counters_team(s, t):
    p = s.progress
    return [("Play time", _clock(p.clock_s if p else s.uptime_s), TEXT, rate_series(t, "turn"), TEAL),
            ("Turns", f"{p.turns if p else s.turns:,}", TEXT, None, None),
            ("Tools", f"{len(TEAM['tools'])}", BLUE, TEAM["tools_over_time"], BLUE),
            ("Rules", f"{TEAM['rules']}", ROSE, TEAM["rules_over_time"], ROSE),
            ("Stuck", f"{p.stuck if p else s.stuck_total:,}", AMBER, rate_series(t, "stuck"), AMBER)]


def strip_a(img, cells):
    """Direction A: equal cells, big numbers, a last-hour bar chart under the ones that move."""
    d = ImageDraw.Draw(img)
    n = len(cells)
    w = (999 - 24 - 32) / n
    for i, (label, value, col, series, scol) in enumerate(cells):
        x = 44 + i * w
        if i:
            d.line((x - 12, 944, x - 12, 1032), fill=LINE)
        _spaced(d, (x, 952), label.upper(), font("semibold", 18), MUTED, 1.5)
        d.text((x, 994), value, font=font("mono-bold", 40 if n == 4 else 36), fill=col, anchor="lm")
        if series:
            spark(d, x, 1018, w - 40, 18, series, scol)


def strip_b(img, cells):
    """Direction B: the play clock large on the left; the rest as number + label pairs with a trend line."""
    d = ImageDraw.Draw(img)
    label, value, col, series, scol = cells[0]
    _spaced(d, (48, 952), label.upper(), font("semibold", 18), MUTED, 1.5)
    d.text((48, 1000), value, font=font("mono-bold", 48), fill=TEXT, anchor="lm")
    rest = cells[1:]
    x0, w = 330, (980 - 330) / len(rest)
    for i, (label, value, col, series, scol) in enumerate(rest):
        x = x0 + i * w
        d.line((x - 14, 944, x - 14, 1032), fill=LINE)
        d.text((x, 978), value, font=font("mono-bold", 34), fill=col, anchor="lm")
        _spaced(d, (x, 1012), label.upper(), font("semibold", 16), MUTED, 1.5)
        if series:
            pts = series[-12:]
            top = max(1, max(pts))
            xs = [x + 4 + k * (w - 40) / (len(pts) - 1) for k in range(len(pts))]
            ys = [1042 - 14 * v / top for v in pts]
            d.line(list(zip(xs, ys)), fill=scol, width=3)


# ------------------------------------------------------------------ header (both directions) ----------------
def header(img, s, team):
    d = ImageDraw.Draw(img)
    d.text((X0, 76), "pimlo", font=font("bold", 40), fill=TEXT, anchor="lm")
    sub = "a team of three teaching itself to play" if team else "teaching itself to play · no hints, no rewinds"
    d.text((1184, 80), sub, font=font("regular", 20), fill=TEXT2, anchor="lm")
    stuck = s.stuck_since is not None
    label, fg, bg, line = ("STUCK", AMBER, AMBER_BG, "#6a5128") if stuck else ("PLAYING", TEAL, TEAL_BG, TEAL_LINE)
    f = font("semibold", 22)
    w = 18 + 12 + 10 + d.textlength(label, font=f) + 30
    d.rounded_rectangle((X1 - 1 - w, 54, X1 - 1, 97), 22, fill=bg, outline=line)
    d.ellipse((X1 - w + 17, 70, X1 - w + 29, 82), fill=fg)
    _spaced(d, (X1 - w + 39, 76), label, f, fg, 2)
    d.line((X0, 118, X1 - 1, 118), fill=LINE)


# ------------------------------------------------------------------ single agent: player bubble -------------
def single_player(img, s, t, top):
    """The honest bubble (PR #79), given more height now that the counters moved to the strip."""
    layer = ov.Layer(img=None)
    d = ImageDraw.Draw(img)
    # reuse the shipped drawing at its own coordinates, then shift it up into the freed space
    tmp = Image.new("RGB", (1920, 1080), _rgb(SURFACE))
    ov._draw_bubble(tmp, s, t, layer)
    ov._draw_actions(tmp, s, t)
    img.paste(tmp.crop((1040, 220, 1880, 540)), (1040, top))
    return top + 320


def goals_and_notes(img, s, top):
    d = ImageDraw.Draw(img)
    _spaced(d, (X0, top), "GOAL", font("semibold", 18), MUTED, 1.5)
    cur = s.goals[-1][0] if s.goals else (s.goal or "")
    for i, line in enumerate(_wrap_cached(cur, font("semibold", 30), X1 - 1086, 2)):
        d.text((1086, top + 42 + 40 * i), line, font=font("semibold", 30), fill=TEXT, anchor="lm")
    d.ellipse((1056, top + 36, 1069, top + 49), fill=TEAL)
    y = top + 140
    d.line((X0, y - 20, X1 - 1, y - 20), fill=LINE)
    _spaced(d, (X0, y), "WHAT IT FIGURED OUT", font("semibold", 18), MUTED, 1.5)
    d.text((X1, y), f"{s.notebook_entries} notes", font=font("mono", 22), fill=MUTED, anchor="rm")
    tags = {"belief": (VIOLET, VIOLET_BG), "lesson": (TEAL, TEAL_BG), "place": (AMBER, AMBER_BG)}
    nb = json.loads((RUN / "notebook.json").read_text())
    newest = sorted(nb.get("entries", []), key=lambda e: -e.get("created", 0))[:3]
    for k, (kind, text) in enumerate((e["kind"], e["text"]) for e in newest):
        yy = y + 30 + 84 * k
        fg, bg = tags.get(kind, (MUTED, LINE))
        pill_text(d, X0, yy + 18, kind.upper(), fg, bg, size=17, pad=9, h=28)
        for i, line in enumerate(_wrap_cached(text, font("regular", 26), 640, 2)):
            d.text((1160, yy + 18 + 34 * i), line, font=font("regular", 26), fill=TEXT, anchor="lm")


def recent_moves(img, t, top, n=4):
    """Direction B, single agent: the last moves and what they did (keys -> outcome), newest first."""
    d = ImageDraw.Draw(img)
    _spaced(d, (X0, top), "LAST MOVES", font("semibold", 18), MUTED, 1.5)
    for k, m in enumerate(reversed(moves_before(t, n))):
        y = top + 40 + 54 * k
        d.text((X0, y + 18), f"{int(t - m['t'])} s", font=font("mono", 22), fill=MUTED, anchor="lm")
        x = key_runs(img, 1130, y, m["buttons"], done=True, size=18, h=34, limit=1560)
        if m["new"]:
            pill_text(d, max(x + 8, 1580), y + 17, "NEW SCREEN", TEAL, TEAL_BG)
        elif m["changed"]:
            pill_text(d, max(x + 8, 1580), y + 17, "CHANGED", TEXT2, "#262a37")
        else:
            pill_text(d, max(x + 8, 1580), y + 17, "NO CHANGE", AMBER, AMBER_BG)
        if m["ops"]:
            d.text((X1, y + 17), _fit_cached(m["ops"][0], font("regular", 18), 120), font=font("regular", 18),
                   fill=MUTED, anchor="rm")


# ------------------------------------------------------------------ three agents: Direction A (lanes) --------
def lane_frame(d, top, bottom, role, lit):
    col, bg, line, _ = ROLE[role]
    d.rounded_rectangle((1120, top, X1 - 1, bottom), 14, fill=bg if lit else SURFACE3, outline=col if lit else LINE_STRONG,
                        width=2 if lit else 1)


def team_lanes(img, t):
    d = ImageDraw.Draw(img)
    c, b, p = TEAM["coordinator"], TEAM["builder"], TEAM["player"]
    # coordinator lane
    top = 136
    avatar(img, X0, top + 6, "coordinator")
    lane_frame(d, top, top + 168, "coordinator", False)
    _spaced(d, (1140, top + 24), "COORDINATOR", font("semibold", 20), ROSE, 2)
    d.text((X1 - 20, top + 24), f"idle · next in {c['next_in']} turns", font=font("mono", 20), fill=MUTED, anchor="rm")
    d.text((1140, top + 58), f"Note to the player · {int(c['ago'])} s ago", font=font("semibold", 20), fill=MUTED,
           anchor="lm")
    for i, line in enumerate(_wrap_cached(c["note"], font("regular", 26), 700, 2)):
        d.text((1140, top + 92 + 32 * i), line, font=font("regular", 26), fill=TEXT, anchor="lm")
    # builder lane (thinking)
    top = 322
    avatar(img, X0, top + 6, "builder", lit=True)
    lane_frame(d, top, top + 176, "builder", True)
    end = _spaced(d, (1140, top + 24), "BUILDER · THINKING", font("semibold", 20), BLUE, 2)
    d.text((end + 10, top + 24), f"{int(b['since'])} s", font=font("mono-bold", 24), fill=BLUE, anchor="lm")
    d.text((X1 - 20, top + 24), "fixing a tool that failed", font=font("mono", 20), fill=MUTED, anchor="rm")
    d.text((1140, top + 60), "Working on", font=font("semibold", 20), fill=MUTED, anchor="lm")
    for i, line in enumerate(_wrap_cached(b["about"], font("regular", 26), 700, 2)):
        d.text((1140, top + 94 + 32 * i), line, font=font("regular", 26), fill=TEXT, anchor="lm")
    d.text((1140, top + 156), "(its new version appears when it replies)", font=font("regular", 18), fill=MUTED,
           anchor="lm")
    # player lane (running a tool)
    top = 516
    avatar(img, X0, top + 6, "player", lit=True)
    lane_frame(d, top, top + 222, "player", True)
    _spaced(d, (1140, top + 24), "PLAYER · DECIDED", font("semibold", 20), TEAL, 2)
    d.text((X1 - 20, top + 24), "about this screen, 6 s ago", font=font("mono", 20), fill=MUTED, anchor="rm")
    for i, line in enumerate(_wrap_cached(p["thought"], font("regular", 26), 700, 3)):
        d.text((1140, top + 62 + 32 * i), line, font=font("regular", 26), fill=TEXT, anchor="lm")
    name, args = p["call"]
    y = top + 166
    d.text((1140, y + 18), "running", font=font("regular", 22), fill=MUTED, anchor="lm")
    f = font("mono-bold", 20)
    txt = f"▶ {name}({args})"
    w = d.textlength(txt, font=f) + 26
    d.rounded_rectangle((1230 - 3, y - 3, 1230 + w + 3, y + 39), 10, outline=RUN_COLOR, width=2)
    d.rounded_rectangle((1230, y, 1230 + w, y + 36), 8, fill=TEAL)
    d.text((1230 + w / 2, y + 18), txt, font=f, fill=ON_TEAL, anchor="mm")
    d.text((1230 + w + 16, y + 18), f"{len(p['presses'])} presses of ≤{p['limit']}", font=font("mono", 20),
           fill=TEXT2, anchor="lm")
    # message rail: who sent what to whom, newest bright
    rail_x = X0 + 22
    d.line((rail_x, 186, rail_x, 516), fill=LINE_STRONG, width=2)
    # messages
    top = 756
    d.line((X0, top, X1 - 1, top), fill=LINE)
    _spaced(d, (X0, top + 24), "MESSAGES", font("semibold", 18), MUTED, 1.5)
    for k, (ago, frm, to, label, kind) in enumerate(TEAM["messages"][:3]):
        y = top + 56 + 34 * k
        d.text((X0, y), f"{ago} s" if ago < 60 else f"{ago // 60} min", font=font("mono", 20), fill=MUTED,
               anchor="lm")
        col = ROLE.get(frm, (TEXT2,))[0]
        x = pill_text(d, 1130, y, frm, col, ROLE[frm][1], size=16, pad=8, h=26)
        d.text((x + 8, y), "→", font=font("mono", 20), fill=MUTED, anchor="lm")
        tcol = ROLE[to][0] if to in ROLE else TEXT2
        x = pill_text(d, x + 32, y, to, tcol, ROLE[to][1] if to in ROLE else "#262a37", size=16, pad=8, h=26)
        fg = RED if kind == "fail" else TEXT
        d.text((x + 12, y), _fit_cached(label, font("regular", 21), X1 - x - 12), font=font("regular", 21), fill=fg,
               anchor="lm")
    # tool library
    top = 916
    d.line((X0, top - 8, X1 - 1, top - 8), fill=LINE)
    _spaced(d, (X0, top + 14), f"TOOLS {len(TEAM['tools'])}", font("semibold", 18), BLUE, 1.5)
    _spaced(d, (1500, top + 14), f"RULE-BOOK {TEAM['rules']}  +{TEAM['rules_hour']} this hour", font("semibold", 18),
            ROSE, 1.5)
    x, y = X0, top + 40
    for name, ver, status, ok, runs in TEAM["tools"]:
        txt = f"{name} v{ver}"
        f = font("mono-bold", 17)
        w = d.textlength(txt, font=f) + 40
        if x + w > X1:
            x, y = X0, y + 40
        fg, bg = {"run": (ON_TEAL, TEAL), "fixing": (BLUE, BLUE_BG), "ok": (TEXT2, "#1a1d27"),
                  "fail": (RED, RED_BG)}[status]
        d.rounded_rectangle((x, y, x + w, y + 32), 8, fill=bg, outline=BLUE if status == "fixing" else LINE_STRONG,
                            width=2 if status == "fixing" else 1)
        d.text((x + 12, y + 16), txt, font=f, fill=fg, anchor="lm")
        mark = {"run": "▶", "fixing": "…", "ok": "✓", "fail": "✗"}[status]
        d.text((x + w - 16, y + 16), mark, font=font("regular", 18), fill=fg, anchor="mm")
        x += w + 8


# ------------------------------------------------------------------ three agents: Direction B (feed) ---------
def team_feed(img, t):
    d = ImageDraw.Draw(img)
    c, b, p = TEAM["coordinator"], TEAM["builder"], TEAM["player"]
    # presence row: one card per agent, lit while it works
    cards = [("player", "pressing", f"{len(p['presses'])}", True),
             ("builder", "THINKING", f"{int(b['since'])} s", True),
             ("coordinator", "next in", f"{c['next_in']} turns", False)]
    w = (X1 - X0 - 20) / 3
    for i, (role, state, sub, lit) in enumerate(cards):
        col, bg, line, _ = ROLE[role]
        x = X0 + i * (w + 10)
        d.rounded_rectangle((x, 134, x + w, 222), 14, fill=bg if lit else SURFACE3, outline=col if lit else LINE_STRONG,
                            width=2 if lit else 1)
        avatar(img, int(x + 14), 156, role, size=44)
        _spaced(d, (x + 72, 162), role.upper(), font("semibold", 18), col if lit else MUTED, 1.5)
        d.text((x + 72, 196), f"{state} {sub}", font=font("mono-bold" if lit else "mono", 18),
               fill=col if lit else MUTED, anchor="lm")
    # NOW: what the working agents are doing, never older text
    top = 240
    d.rounded_rectangle((X0, top, X1 - 1, top + 230), 14, fill=SURFACE3, outline=LINE_STRONG)
    _spaced(d, (X0 + 20, top + 26), "NOW", font("semibold", 18), MUTED, 1.5)
    name, args = p["call"]
    d.text((X0 + 20, top + 64), "Player runs", font=font("semibold", 22), fill=TEAL, anchor="lm")
    f = font("mono-bold", 22)
    txt = f"▶ {name}({args})"
    tw = d.textlength(txt, font=f) + 26
    d.rounded_rectangle((X0 + 160, top + 46, X0 + 160 + tw, top + 82), 8, fill=TEAL)
    d.text((X0 + 160 + tw / 2, top + 64), txt, font=f, fill=ON_TEAL, anchor="mm")
    x = X0 + 160 + tw + 14
    for k in range(len(p["presses"])):  # the tool's presses so far, live from tool_progress
        d.rounded_rectangle((x, top + 52, x + 22, top + 76), 5, fill=TEAL_BG, outline=TEAL_LINE)
        d.text((x + 11, top + 64), "→", font=font("mono-bold", 16), fill=TEAL, anchor="mm")
        x += 26
    d.text((x + 6, top + 64), f"{len(p['presses'])}/{p['limit']}", font=font("mono", 20), fill=TEXT2, anchor="lm")
    for i, line in enumerate(_wrap_cached(p["thought"], font("regular", 24), X1 - X0 - 40, 2)):
        d.text((X0 + 20, top + 102 + 30 * i), line, font=font("regular", 24), fill=TEXT2, anchor="lm")
    d.line((X0 + 20, top + 152, X1 - 21, top + 152), fill=LINE)
    d.text((X0 + 20, top + 180), "Builder is fixing", font=font("semibold", 22), fill=BLUE, anchor="lm")
    d.text((X0 + 210, top + 180), _fit_cached("step_until_open v1 → v2", font("mono-bold", 22), 300),
           font=font("mono-bold", 22), fill=TEXT, anchor="lm")
    d.text((X0 + 20, top + 210), _fit_cached("because: " + b["about"].split(": ", 1)[1], font("regular", 21),
                                             X1 - X0 - 40), font=font("regular", 21), fill=TEXT2, anchor="lm")
    # feed: everything that happened, newest first, with ages
    top = 492
    _spaced(d, (X0, top + 10), "WHAT THE TEAM DID", font("semibold", 18), MUTED, 1.5)
    icons = {"call": "▶", "fail": "✗", "note": "→", "request": "→", "tool": "+", "rule": "+"}
    for k, (ago, frm, to, label, kind) in enumerate(TEAM["messages"]):
        y = top + 50 + 50 * k
        col, bg, line, _ = ROLE[frm]
        d.text((X0, y), f"{ago} s" if ago < 60 else f"{ago // 60} min", font=font("mono", 20), fill=MUTED, anchor="lm")
        d.ellipse((1128, y - 14, 1156, y + 14), fill=bg, outline=col, width=2)
        d.text((1142, y), icons[kind], font=font("semibold", 16), fill=col, anchor="mm")
        who = {"player": "Player", "builder": "Builder", "coordinator": "Coordinator"}[frm]
        tail = {"game": "", "library": " → library", "rule-book": " → rule-book", "player": " → player",
                "builder": " → builder"}[to]
        d.text((1172, y), who + tail, font=font("semibold", 21), fill=col, anchor="lm")
        x = 1172 + d.textlength(who + tail, font=font("semibold", 21)) + 14
        d.text((x, y), _fit_cached(label, font("regular", 22), X1 - x), font=font("regular", 22),
               fill=RED if kind == "fail" else TEXT, anchor="lm")
    # growth: the library and the rule-book over the last hour
    top = 820
    d.line((X0, top, X1 - 1, top), fill=LINE)
    for i, (label, n, series, col, sub) in enumerate([
            ("TOOL LIBRARY", len(TEAM["tools"]), TEAM["tools_over_time"], BLUE, "1 failing · 1 being fixed"),
            ("RULE-BOOK", TEAM["rules"], TEAM["rules_over_time"], ROSE, f"+{TEAM['rules_hour']} this hour · 1 corrected")]):
        x = X0 + i * 410
        _spaced(d, (x, top + 28), label, font("semibold", 18), col, 1.5)
        d.text((x, top + 76), str(n), font=font("mono-bold", 46), fill=TEXT, anchor="lm")
        spark(d, x + 90, top + 52, 270, 44, series, col)
        d.text((x, top + 120), sub, font=font("regular", 20), fill=TEXT2, anchor="lm")
    kind, new, old = TEAM["coordinator"]["rule"]
    d.text((X0, top + 168), "edited rule:", font=font("semibold", 20), fill=ROSE, anchor="lm")
    x = X0 + 130
    d.text((x, top + 168), old, font=font("regular", 20), fill=MUTED, anchor="lm")
    ow = d.textlength(old, font=font("regular", 20))
    d.line((x, top + 169, x + ow, top + 169), fill=MUTED, width=2)
    d.text((x + ow + 12, top + 168), "→ " + new, font=font("regular", 20), fill=TEXT, anchor="lm")


# ------------------------------------------------------------------ render -----------------------------------
def render(direction, team):
    s = state_at(T)
    layer = render_layer(s, T)
    img = Image.fromarray(layer.img)
    blank_panel(img)
    header(img, s, team)
    if team:
        (team_lanes if direction == "A" else team_feed)(img, T)
        cells = counters_team(s, T)
    else:
        top = single_player(img, s, T, 128)
        if direction == "A":
            goals_and_notes(img, s, top + 30)
        else:
            recent_moves(img, T, top + 26)
            d = ImageDraw.Draw(img)
            g = s.goals[-1][0] if s.goals else (s.goal or "")
            y = top + 330
            d.line((X0, y - 24, X1 - 1, y - 24), fill=LINE)
            _spaced(d, (X0, y), "GOAL", font("semibold", 18), MUTED, 1.5)
            for i, line in enumerate(_wrap_cached(g, font("semibold", 30), X1 - X0, 3)):
                d.text((X0, y + 42 + 40 * i), line, font=font("semibold", 30), fill=TEXT, anchor="lm")
        cells = counters_single(s, T)
    (strip_a if direction == "A" else strip_b)(img, cells)
    out = compose(np.array(img), frame_at(START))
    if team:  # a tool is pressing: teal edge, and the tag names the tool (presses live from tool_progress)
        img2 = Image.fromarray(out)
        ImageDraw.Draw(img2).rounded_rectangle((24, 28, 999, 907), 12, outline=TEAL, width=2)
        out = game_tag(np.array(img2), f"tool walk_until_blocked · {len(TEAM['player']['presses'])} presses", TEAL,
                       TEAL_BG)
    else:
        out = game_tag(out, f"pimlo is looking at this screen · {int(T - START)} s", VIOLET, VIOLET_BG)
    return out


def main():
    shots = {}
    for direction in ("A", "B"):
        for team in (False, True):
            name = f"{direction}-{'team' if team else 'single'}"
            shots[name] = render(direction, team)
            Image.fromarray(shots[name]).save(OUT / f"team-{name}.png")
    cells = [("A · single agent", "A-single"), ("A · three agents", "A-team"),
             ("B · single agent", "B-single"), ("B · three agents", "B-team")]
    sheet = Image.new("RGB", (640 * 2 + 24, 400 * 2 + 8), _rgb(SURFACE))
    d = ImageDraw.Draw(sheet)
    for k, (label, key) in enumerate(cells):
        im = Image.fromarray(shots[key]).resize((640, 360), Image.LANCZOS)
        x, y = 8 + (k % 2) * 648, (k // 2) * 400 + 8
        d.text((x, y + 16), label, font=font("semibold", 20), fill=_rgb(TEXT), anchor="lm")
        sheet.paste(im, (x, y + 36))
    sheet.save(OUT / "team-phone-compare.png")
    print("wrote", sorted(p.name for p in OUT.glob("team-*.png")))


if __name__ == "__main__":
    main()
