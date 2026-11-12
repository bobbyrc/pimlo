#!/usr/bin/env python3
"""Exact stream timeline from a replay: which press the game runs vs which turn the panel shows.

Reads one replay directory (events, steps, bus, presses, repeats, submits, served, composed as
JSON lines; all times are epoch seconds on one clock) and classifies every composed stream frame
(30/s) as match, behind, ahead, done_thinking, done_idle, no_keys or none. Optional outputs: a
per-turn CSV, a JSON summary, and a JPEG strip of six moments of one turn cut from the FLV.

  uv run python docs/measurements/thought_sync_frames.py REPLAY_DIR [--flv FLV] [--csv O.csv]
      [--json O.json] [--strip O.jpg] [--strip-turn J]
  uv run python docs/measurements/thought_sync_frames.py --selfcheck
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FPS = 59.7275  # Game Boy frames per second
REPEAT_SETTLE = 16  # frames per repetition of a repeated press, at least
SETTLE = 30  # frames between presses and the next turn (not used for timing here)
CLASSES = ["match", "behind", "ahead", "done_thinking", "done_idle", "no_keys", "none"]
FONT_DIR = Path(__file__).resolve().parents[2] / "src" / "pimlo" / "fonts"
JSON_FILES = ("events", "steps", "bus", "presses", "repeats", "submits", "served", "composed")


@dataclass
class Turn:
    j: int
    t_s: float
    t_e: float | None = None
    t_early: float | None = None  # the turn_early event's t (panel shows it at once), if any
    failed: bool = False
    latency_s: float | None = None
    ok_index: int = -1  # index among successful turns, -1 for failed
    presses: list = field(default_factory=list)  # Press objects owned by this turn, in order
    early_t: list = field(default_factory=list)  # times of this turn's early submits
    t_presses: float | None = None  # served.jsonl: when the full presses array was streamed
    m: dict = field(default_factory=dict)  # per-turn metrics (successful turns only)


@dataclass
class Press:
    f0: int
    f1: int
    buttons: list
    repeat: int
    owner: Turn | None = None
    k: int = 0  # 1-based position within the owner turn


def load_jsonl(path: Path, counts: Counter) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            counts["bad_lines"] += 1  # a line still being written
    return rows


def build_turns(events, counts):
    """A turn runs from a turn_start to the next turn, turn_failed or turn_discarded."""
    turns, open_turn = [], None
    for e in events:
        kind = e["kind"]
        if kind == "turn_start":
            if open_turn is not None:
                counts["orphan_turn_start"] += 1  # never closed: dropped below
            open_turn = Turn(j=len(turns), t_s=e["t"])
            turns.append(open_turn)
        elif kind == "turn_early":
            if open_turn is not None and open_turn.t_early is None:
                open_turn.t_early = e["t"]
        elif kind in ("turn", "turn_failed", "turn_discarded"):
            if open_turn is None:
                counts["orphan_end"] += 1
                continue
            open_turn.t_e = e["t"]
            open_turn.failed = kind != "turn"
            if kind == "turn":
                open_turn.latency_s = e.get("latency_s")
            open_turn = None
    complete = [tu for tu in turns if tu.t_e is not None]
    counts["incomplete_turns"] = len(turns) - len(complete)
    for j, tu in enumerate(complete):
        tu.j = j
    return complete


def pct(xs):
    if not xs:
        return None
    return [round(float(v), 3) for v in np.percentile(np.asarray(xs, float), [10, 50, 90])]


def frac(flags):
    flags = list(flags)
    return round(sum(bool(f) for f in flags) / len(flags), 4) if flags else None


def analyse(data: dict, counts: Counter) -> dict:
    events = sorted(data["events"], key=lambda e: e["t"])
    steps = sorted(data["steps"], key=lambda s: s["frame"])
    step_frames = [s["frame"] for s in steps]
    step_ts = [s["t"] for s in steps]
    step_t = dict(zip(step_frames, step_ts))

    def time_of(frame):
        t = step_t.get(frame)
        if t is None:
            i = bisect.bisect_right(step_frames, frame) - 1
            if i < 0:
                raise ValueError(f"no step time for frame {frame}: data does not fit the plan")
            counts["time_fallback"] += 1
            return step_ts[i]
        return t

    def frame_at(t):
        i = bisect.bisect_right(step_ts, t) - 1
        return step_frames[i] if i >= 0 else None

    turns = build_turns(events, counts)
    ok = [tu for tu in turns if not tu.failed]
    for n, tu in enumerate(ok):
        tu.ok_index = n
    turn_ts = [tu.t_s for tu in turns]

    def turn_for_t(t):
        i = bisect.bisect_right(turn_ts, t) - 1
        if i >= 0 and t <= turns[i].t_e + 0.1:
            return turns[i]
        return None

    # Press windows: f1 from hold + wait, or from repeats.jsonl for repeated presses.
    rep_by_start = {}
    for r in data["repeats"]:
        rep_by_start.setdefault(r["start"], r)
    presses = []
    for p in sorted(data["presses"], key=lambda p: p["frame"]):
        hold, wait = p.get("hold") or 0, p.get("wait") or 0
        rep = p.get("repeat") or 1
        if rep == 1:
            f1 = p["frame"] + hold + wait
        else:
            ev = rep_by_start.get(p["frame"])
            if ev is None:
                counts["repeat_missing"] += 1
                ran = rep
            else:
                ran = ev.get("ran") or rep
            f1 = p["frame"] + ran * (hold + max(wait, REPEAT_SETTLE))
        presses.append(Press(f0=p["frame"], f1=f1, buttons=p.get("buttons") or [], repeat=rep))
    for a, b in zip(presses, presses[1:]):
        a.f1 = min(a.f1, b.f0)

    # Submits -> turns; a press belongs to the latest submit at or before its first frame.
    subs = sorted(data["submits"], key=lambda s: s["frame"])
    sub_frames = [s["frame"] for s in subs]
    sub_turn = [turn_for_t(s["t"]) for s in subs]
    counts["submit_unmatched"] = sum(1 for x in sub_turn if x is None)
    for s, tu in zip(subs, sub_turn):
        if tu is not None and s.get("early"):
            tu.early_t.append(s["t"])
    for p in presses:
        i = bisect.bisect_right(sub_frames, p.f0) - 1
        if i < 0 or sub_turn[i] is None:
            counts["press_unowned"] += 1
            continue
        owner = sub_turn[i]
        p.owner, p.k = owner, len(owner.presses) + 1
        owner.presses.append(p)

    served = {r["i"]: r for r in data["served"]}
    counts["served_count_mismatch"] = abs(len(served) - len(ok))
    for tu in ok:
        r = served.get(tu.ok_index)
        if r is None:
            counts["served_missing"] += 1
        else:
            tu.t_presses = r["t_presses"]

    bus = sorted(data["bus"], key=lambda b: b["seq"])
    bus_seq = [b["seq"] for b in bus]

    def bus_frame(seq):
        i = bisect.bisect_right(bus_seq, seq) - 1  # exact row, else the last one before it
        if i < 0:
            return None
        if bus_seq[i] != seq:
            counts["bus_fallback"] += 1
        return bus[i]["frame"]

    p_f0 = [p.f0 for p in presses]
    prefix_owner, best = [], -1  # latest owning turn index among presses started so far
    for p in presses:
        if p.owner is not None:
            best = max(best, p.owner.j)
        prefix_owner.append(best)
    # A panel can show a turn from its turn_early event or from its turn event.
    ok_times = sorted([(tu.t_e, tu) for tu in ok]
                      + [(tu.t_early, tu) for tu in ok if tu.t_early is not None],
                      key=lambda x: x[0])
    ok_t = [t for t, _ in ok_times]

    # Composed rows: panel turn K, running press turn E, latest pressed turn L, class.
    rows = []
    for i, c in enumerate(data["composed"]):
        F = bus_frame(c["seq"])
        K = None
        if c.get("turn_t") is not None:
            k = bisect.bisect_left(ok_t, c["turn_t"])
            near = [x for x in (k - 1, k) if 0 <= x < len(ok_times)]
            if near:
                x = min(near, key=lambda x: abs(ok_t[x] - c["turn_t"]))
                if abs(ok_t[x] - c["turn_t"]) < 1e-3:
                    K = ok_times[x][1].j
            if K is None:
                counts["turn_t_unmatched"] += 1
        E = L = P = None
        if F is not None:
            i2 = bisect.bisect_right(p_f0, F) - 1
            if i2 >= 0:
                if F < presses[i2].f1 and presses[i2].owner is not None:
                    P = presses[i2]
                    E = P.owner.j
                if prefix_owner[i2] >= 0:
                    L = prefix_owner[i2]
        thinking = c.get("thinking_since") is not None
        if K is None:
            cls = "none"
        elif E is None and not turns[K].presses:
            cls = "no_keys"
        elif E is not None:
            cls = "match" if E == K else ("behind" if E > K else "ahead")
        else:
            cls = "done_thinking" if thinking else "done_idle"
        rows.append({"i": i, "t": c["t"], "seq": c["seq"], "F": F, "K": K, "E": E, "L": L,
                     "lag": L - K if L is not None and K is not None else None,
                     "thinking": thinking, "cls": cls, "buttons": c.get("buttons") or [],
                     "press": P})

    shown = {}
    for r in rows:
        if r["K"] is not None:
            shown.setdefault(r["K"], []).append(r)

    # Per successful turn.
    for tu in ok:
        P_ = tu.presses
        m = {"shot_frame": frame_at(tu.t_s), "latency_s": tu.latency_s,
             "n_presses": len(P_), "n_repeat": sum(p.repeat > 1 for p in P_),
             "early": bool(tu.early_t)}
        m["first_press_frame"] = P_[0].f0 if P_ else None
        m["last_end_frame"] = P_[-1].f1 if P_ else None
        m["t_first_press"] = time_of(P_[0].f0) if P_ else None
        m["t_last_end"] = time_of(P_[-1].f1) if P_ else None
        sh = shown.get(tu.j)
        m["shown_from"] = sh[0]["t"] if sh else None
        m["shown_from_frame"] = sh[0]["F"] if sh else None
        m["shown_until"] = sh[-1]["t"] if sh else None
        sf = m["shown_from"]
        m["poll_delay_s"] = None if sf is None else sf - tu.t_e
        m["keys_late_s"] = None if sf is None or not P_ else sf - m["t_first_press"]
        # compare game frames: the viewer sees the picture frame, not the emulator's clock
        m["keys_after_done"] = None if sf is None or not P_ else m["shown_from_frame"] >= m["last_end_frame"]
        m["screenshot_age_at_show_s"] = None if sf is None else sf - tu.t_s
        m["est_err_s"] = None if tu.t_presses is None or not P_ else tu.t_presses - m["t_first_press"]
        m["pickup_s"] = None if tu.t_presses is None or not tu.early_t else min(tu.early_t) - tu.t_presses
        m["press_seconds"] = sum((p.f1 - p.f0) / FPS for p in P_)
        tu.m = m
    for tu in ok:  # exec_into_next needs the next turn's shown_from
        nxt = turns[tu.j + 1] if tu.j + 1 < len(turns) else None
        nsf = nxt.m.get("shown_from_frame") if nxt is not None and not nxt.failed else None
        tu.m["exec_into_next"] = None if nsf is None or not tu.presses else tu.m["last_end_frame"] > nsf

    n_rows = len(rows)
    cls_c = Counter(r["cls"] for r in rows)
    lag_c = Counter("none" if r["lag"] is None else str(r["lag"]) for r in rows)
    ms = [tu.m for tu in ok]

    def col(name):
        return [m[name] for m in ms if m[name] is not None]

    by_presses = {}
    for label, lo, hi in (("1-3", 1, 3), ("4-7", 4, 7), ("8+", 8, 10**9)):
        sel = [m["keys_after_done"] for m in ms if lo <= m["n_presses"] <= hi
               and m["keys_after_done"] is not None]
        by_presses[label] = {"keys_after_done": frac(sel), "n": len(sel)}
    summary = {
        "turns": len(ok),
        "failed_turns": sum(1 for tu in turns if tu.failed),
        "rows": n_rows,
        "flv_frames": None,
        "share": {c: round(cls_c.get(c, 0) / n_rows, 4) for c in CLASSES},
        "lag_turns": {k: round(v / n_rows, 4) for k, v in sorted(lag_c.items())},
        "keys_late_s": pct(col("keys_late_s")),
        "keys_after_done": frac(col("keys_after_done")),
        "early": frac(m["early"] for m in ms),
        "exec_into_next": frac(col("exec_into_next")),
        "screenshot_age_at_show_s": pct(col("screenshot_age_at_show_s")),
        "poll_delay_s": pct(col("poll_delay_s")),
        "thinking_with_action": round(sum(r["thinking"] and r["E"] is not None for r in rows) / n_rows, 4),
        "est_err_s": pct(col("est_err_s")),
        "presses_per_turn": pct([m["n_presses"] for m in ms]),
        "press_seconds_per_turn": pct([m["press_seconds"] for m in ms]),
        "by_presses": by_presses,
        "checks": dict(counts),
    }
    return {"turns": turns, "ok": ok, "rows": rows, "presses": presses, "summary": summary}


def turn_csv_rows(A):
    out = []
    for tu in A["ok"]:
        m = tu.m
        out.append({
            "j": tu.j, "t_s": round(tu.t_s, 3), "t_e": round(tu.t_e, 3),
            "latency_s": None if m["latency_s"] is None else round(m["latency_s"], 3),
            "shot_frame": m["shot_frame"], "n_presses": m["n_presses"], "n_repeat": m["n_repeat"],
            "early": m["early"],
            "t_first_press": _r(m["t_first_press"]), "first_press_frame": m["first_press_frame"],
            "t_last_end": _r(m["t_last_end"]), "last_end_frame": m["last_end_frame"],
            "shown_from": _r(m["shown_from"]), "shown_from_frame": m["shown_from_frame"],
            "shown_until": _r(m["shown_until"]),
            "poll_delay_s": _r(m["poll_delay_s"]), "keys_late_s": _r(m["keys_late_s"]),
            "keys_after_done": m["keys_after_done"], "exec_into_next": m["exec_into_next"],
            "screenshot_age_at_show_s": _r(m["screenshot_age_at_show_s"]),
            "est_err_s": _r(m["est_err_s"]), "pickup_s": _r(m["pickup_s"]),
        })
    return out


def _r(x):
    return None if x is None else round(x, 3)


def choose_strip_turn(A):
    ok = A["ok"]
    n_turns = len(A["turns"])
    cands = [tu for tu in ok if tu.m["n_presses"] >= 5 and tu.j >= 1 and tu.j + 1 < n_turns
             and tu.m["keys_after_done"]]
    lats = [tu.latency_s for tu in ok if tu.latency_s is not None]
    if not cands or not lats:
        raise SystemExit("no strip candidate: need a turn with >= 5 presses, keys after done, j >= 1")
    med = float(np.median(lats))
    return min(cands, key=lambda tu: abs(tu.latency_s - med))


def flv_frames(flv: Path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                          "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(flv)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return int(out)


def make_strip(A, flv: Path, out: Path, J: int | None):
    turns, rows = A["turns"], A["rows"]
    tJ = choose_strip_turn(A) if J is None else turns[J]
    if tJ.failed or tJ.m.get("shown_from") is None or tJ.j + 1 >= len(turns):
        raise SystemExit(f"turn {tJ.j} cannot be used for the strip")
    J = tJ.j
    m, nxt = tJ.m, turns[J + 1]
    # f: next turn's presses run while the panel still shows turn J; no presses -> fixed offset.
    nxt_first = nxt.m.get("t_first_press")
    t_f = nxt_first + 0.3 if nxt_first is not None else m["shown_from"] + 3.0
    moments = [
        ("a", tJ.t_s + 1.0),
        ("b", m["t_first_press"] + 0.3),
        ("c", (m["t_first_press"] + m["t_last_end"]) / 2),
        ("d", m["t_last_end"] + 0.2),
        ("e", m["shown_from"] + 0.7),
        ("f", t_f),
    ]
    times = [T for _, T in moments]
    if any(later < earlier for earlier, later in zip(times, times[1:])):
        print("WARNING: strip moments out of order: "
              + ", ".join(f"{letter}={T:.3f}" for letter, T in moments))

    def rel(j):
        if j is None:
            return "none"
        return "J" if j == J else f"J{j - J:+d}"

    tmp = Path(tempfile.mkdtemp(prefix="thought_sync_strip_"))
    font_files = sorted(FONT_DIR.glob("*.ttf"))
    try:
        font = ImageFont.truetype(str(font_files[0]), 22)
        title_font = ImageFont.truetype(str(font_files[0]), 24)
    except (IndexError, OSError):
        font = title_font = ImageFont.load_default()
    W, H, BAND, TITLE = 960, 540, 96, 40
    canvas = Image.new("RGB", (2 * W, TITLE + 3 * (H + BAND)), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 8), f"Turn J = {J}: {len(tJ.presses)} presses, model reply "
              f"{tJ.latency_s:.2f} s; screenshot at t=0", fill=(255, 255, 255), font=title_font)
    print(f"strip turn J = {J} (latency {tJ.latency_s:.3f} s, {len(tJ.presses)} presses)")
    for k, (letter, T) in enumerate(moments):
        idx_row = min(range(len(rows)), key=lambda i: abs(rows[i]["t"] - T))
        r = rows[idx_row]
        png = tmp / f"{letter}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(flv), "-vf",
                        f"select=eq(n\\,{idx_row})", "-vframes", "1", str(png)], check=True)
        if not png.exists():
            raise SystemExit(f"ffmpeg wrote no frame {idx_row} for moment {letter}")
        frame = Image.open(png).convert("RGB").resize((W, H), Image.LANCZOS)
        x, y = (k % 2) * W, TITLE + (k // 2) * (H + BAND)
        canvas.paste(frame, (x, y))
        P = r["press"]
        if P is not None:
            press_txt = (f"turn {rel(P.owner.j)} press {P.k}/{len(P.owner.presses)} "
                         f"{'+'.join(P.buttons)} running")
        else:
            press_txt = "no press running"
        line1 = f"{letter}. +{r['t'] - tJ.t_s:.2f} s   game frame {r['F']}: {press_txt}"
        verdict = "MATCH" if r["cls"] == "match" else "MISMATCH"
        think = "  + THINKING" if r["thinking"] else ""
        line2 = (f"panel: turn {rel(r['K'])} keys [{'+'.join(r['buttons'])}]{think}"
                 f"   ({verdict})")
        draw.text((x + 12, y + H + 10), line1, fill=(255, 255, 255), font=font)
        draw.text((x + 12, y + H + 50), line2, fill=(255, 255, 255), font=font)
        print(f"  {letter} t={T:.3f} row={idx_row} class={r['cls']} F={r['F']}")
    canvas.save(out, "JPEG", quality=85)
    print(f"strip written: {out}")


def _selfcheck():
    steps = [{"frame": f, "t": 100.0 + f / FPS, "buttons": []} for f in range(1, 601)]
    bus = [{"seq": 2 * f, "frame": f, "t": 100.0 + f / FPS} for f in range(1, 601)]
    events = [
        {"t": 100.5, "kind": "turn_start"},
        {"t": 103.0, "kind": "turn", "thought": "A", "latency_s": 2.5, "ttft_s": 0.5},
        {"t": 104.0, "kind": "turn_start"},
        {"t": 107.0, "kind": "turn", "thought": "B", "latency_s": 3.0, "ttft_s": 0.5},
    ]
    presses = [
        {"frame": 60, "source": "slow", "buttons": ["A"], "hold": 8, "wait": 4, "repeat": 1},
        {"frame": 300, "source": "slow", "buttons": ["B"], "hold": 8, "wait": 4, "repeat": 1},
    ]
    submits = [
        {"t": 101.0, "frame": 60, "batch": 1, "n": 1, "source": "slow", "early": True},
        {"t": 104.5, "frame": 300, "batch": 2, "n": 1, "source": "slow", "early": True},
    ]
    served = [
        {"i": 0, "t_call": 100.6, "rec_t": 100.5, "ttft": 0.5, "latency": 2.5,
         "n_presses": 1, "t_presses": 101.0},
        {"i": 1, "t_call": 104.1, "rec_t": 104.0, "ttft": 0.5, "latency": 3.0,
         "n_presses": 1, "t_presses": 104.5},
    ]

    def comp(seq, turn_t, thinking_since):
        return {"t": 100.0 + (seq // 2) / FPS, "seq": seq, "turn_t": turn_t,
                "thinking_since": thinking_since, "thought": "", "buttons": [],
                "turns": 0, "turn_error": None}

    composed = [
        comp(2 * 305, 103.0, 104.0),  # press of turn 1 runs while the panel shows turn 0: behind
        comp(2 * 65, 103.0, None),  # press of turn 0 runs, panel shows turn 0: match
        comp(2 * 200, 103.0, 104.0),  # no press, turn 0 has keys, thinking: done_thinking
    ]
    data = {"events": events, "steps": steps, "bus": bus, "presses": presses, "repeats": [],
            "submits": submits, "served": served, "composed": composed}
    A = analyse(data, Counter())
    cls = [r["cls"] for r in A["rows"]]
    assert cls == ["behind", "match", "done_thinking"], cls
    assert A["rows"][0]["lag"] == 1, A["rows"][0]
    assert A["ok"][0].early_t and A["ok"][0].m["n_presses"] == 1
    assert A["ok"][0].m["pickup_s"] == 0.0 and A["ok"][1].m["est_err_s"] is not None

    # A turn_early event between turn_start and turn: the panel's turn_t can be its t.
    early = dict(data, events=[
        {"t": 100.5, "kind": "turn_start"},
        {"t": 101.5, "kind": "turn_early", "thought": "A", "buttons": ["A"]},
        {"t": 103.0, "kind": "turn", "thought": "A", "latency_s": 2.5, "ttft_s": 0.5},
    ], presses=presses[:1], submits=submits[:1], served=served[:1],
        composed=[comp(2 * 65, 101.5, None)])
    A = analyse(early, Counter())
    assert A["turns"][0].t_early == 101.5, A["turns"][0].t_early
    assert A["rows"][0]["K"] == 0 and A["rows"][0]["cls"] == "match", A["rows"][0]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Press timeline vs thought panel, from a replay.")
    ap.add_argument("replay", nargs="?", help="replay directory with the JSON lines files")
    ap.add_argument("--flv")
    ap.add_argument("--csv")
    ap.add_argument("--json")
    ap.add_argument("--strip")
    ap.add_argument("--strip-turn", type=int)
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args(argv)
    if a.selfcheck:
        _selfcheck()
        print("selfcheck ok")
        return 0
    if not a.replay:
        ap.error("replay directory is required")
    if a.strip and not a.flv:
        ap.error("--strip needs --flv")

    R = Path(a.replay)
    counts = Counter()
    data = {name: load_jsonl(R / f"{name}.jsonl", counts) for name in JSON_FILES}
    A = analyse(data, counts)
    summary = A["summary"]
    if a.flv:
        n_flv = flv_frames(Path(a.flv))
        summary["flv_frames"] = n_flv
        diff = n_flv - summary["rows"]
        print(f"FLV check: composed rows {summary['rows']}, FLV frames {n_flv}, diff {diff}")
        if abs(diff) > 2:
            print("FLV check: frame counts differ by more than 2")

    if a.csv:
        rows = turn_csv_rows(A)
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    if a.strip:
        make_strip(A, Path(a.flv), Path(a.strip), a.strip_turn)
    text = json.dumps(summary, indent=2)
    if a.json:
        Path(a.json).write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
