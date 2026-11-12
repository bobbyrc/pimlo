#!/usr/bin/env python3
"""Is the stream's thought panel describing the presses the game is running right now?

Reconstructs, from a live run's events.jsonl and history turn records, an estimated press
timeline for every turn (exact press times were not logged live), then classifies each moment
of the stream on a 1/30 s grid: match, behind, ahead, done_thinking, done_idle or no_keys.
With --jpg-dir it also OCRs the thought bubble of stream frames and checks the overlay model.

Run from the repo root:
  uv run python docs/measurements/thought_sync_live.py --events EV --history HIST [--csv O.csv] [--json O.json]
  uv run python docs/measurements/thought_sync_live.py --selfcheck
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

FPS = 59.7275  # Game Boy frames per second
SETTLE = 30  # frames between the last press ending and the next turn starting
REPEAT_SETTLE = 16  # minimum frames per repetition of a repeated press
POLL = 0.5  # the overlay re-reads events this often ...
OVERLAY_LAG = POLL / 2  # ... so it shows an event that much late on average
GRID_STEP = 1 / 30
CLASSES = ["match", "behind", "ahead", "done_thinking", "done_idle", "no_keys"]
TESSERACT = "/opt/homebrew/bin/tesseract"
THOUGHT_BOX = (1140, 280, 1850, 465)  # left, top, right, bottom
LABEL_BOX = (1140, 238, 1500, 272)


@dataclass
class Turn:
    j: int
    t_s: float
    t_e: float | None = None  # the turn event (or failure event) time
    failed: bool = False
    thought: str = ""
    event_presses: int | None = None
    latency_s: float | None = None
    rec: dict | None = None  # matched history record
    hist: bool = False
    n_presses: int = 0
    n_repeat: int = 0
    repeat_missing: bool = False
    presses: list = field(default_factory=list)  # (start, end) in seconds, per press
    early: bool = False
    t_presses: float | None = None
    anchor_err: float | None = None
    anchor_ok: bool | None = None
    ok_index: int = -1  # index among successful turns of the analysed window

    @property
    def first_press(self):
        return self.presses[0][0] if self.presses else None

    @property
    def last_end(self):
        return self.presses[-1][1] if self.presses else None


def load_jsonl(paths, counts):
    rows = []
    for p in paths:
        with open(p) as f:
            for line in f:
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
        kind, t = e["kind"], e["t"]
        if kind == "turn_start":
            if open_turn is not None:  # no closing event: treat as failed, ended by this start
                open_turn.t_e, open_turn.failed = t, True
                counts["orphan_turn_start"] += 1
            open_turn = Turn(j=len(turns), t_s=t)
            turns.append(open_turn)
        elif kind in ("turn", "turn_failed", "turn_discarded"):
            if open_turn is None:
                counts["orphan_end"] += 1
                continue
            open_turn.t_e = t
            if kind == "turn":
                open_turn.thought = e.get("thought") or ""
                open_turn.event_presses = e.get("presses")
                open_turn.latency_s = e.get("latency_s")
            else:
                open_turn.failed = True
            open_turn = None
    return turns


def attach_history(turns, records, counts):
    rec_t = [r["t"] for r in records]
    for tu in turns:
        if tu.t_e is None or tu.failed:
            continue
        lo = bisect.bisect_left(rec_t, tu.t_s - 0.5)
        hi = bisect.bisect_right(rec_t, tu.t_e)
        cands = [r for r in records[lo:hi] if isinstance(r.get("answer"), dict)]
        if not cands:
            counts["no_history"] += 1
            continue
        tu.rec = min(cands, key=lambda r: abs(r["t"] - tu.t_s))
        tu.hist = True


def estimate(turns, repeats, counts):
    """Estimated press intervals per turn, plus the anchor check against the next turn."""
    rep_t = [e["t"] for e in repeats]
    for j, tu in enumerate(turns):
        if not tu.hist:
            continue
        rec, answer = tu.rec, tu.rec["answer"]
        raw = answer.get("presses") if isinstance(answer.get("presses"), list) else []
        tu.n_presses = len(raw)
        if tu.event_presses is not None and tu.event_presses != len(raw):
            counts["press_count_mismatch"] += 1
        lat = rec.get("latency_s")
        if lat is None:
            lat = tu.latency_s if tu.latency_s is not None else tu.t_e - rec["t"]
        tu.latency_s = lat

        # Repeat events logged between this turn's start and the next turn's start, in order.
        nxt = turns[j + 1].t_s if j + 1 < len(turns) else math.inf
        reps = repeats[bisect.bisect_left(rep_t, tu.t_s):bisect.bisect_left(rep_t, nxt)]
        ri, durs = 0, []
        for p in raw:
            hold, wait = p.get("hold") or 0, p.get("wait") or 0
            rep = p.get("repeat") or 1
            if rep > 1:
                tu.n_repeat += 1
                if ri < len(reps):
                    ev = reps[ri]
                    ri += 1
                    ran = ev.get("ran") or rep
                    if ev.get("of") != rep:
                        counts["repeat_of_mismatch"] += 1
                else:
                    ran = rep  # no event logged: assume every repetition ran
                    tu.repeat_missing = True
                    counts["repeat_missing"] += 1
                durs.append(ran * (hold + max(wait, REPEAT_SETTLE)))
            else:
                durs.append(hold + wait)
        if not raw:
            continue

        # Early start: presses begin once the streamed text reaches the end of the presses array.
        text = json.dumps(answer, ensure_ascii=False)
        keys = list(answer)
        prefix = {k: answer[k] for k in keys[: keys.index("presses") + 1]}
        cut = len(json.dumps(prefix, ensure_ascii=False)) - 1
        frac = cut / len(text)
        ttft = rec.get("ttft_s") or 0.0
        tu.t_presses = rec["t"] + ttft + frac * (lat - ttft)
        tu.early = tu.t_presses < tu.t_e - 0.05
        cur = min(tu.t_presses, tu.t_e)
        for d in durs:
            start, cur = cur, cur + d / FPS
            tu.presses.append((start, cur))

        if j + 1 < len(turns):
            nt, last = turns[j + 1], tu.presses[-1][1]
            if nt.t_s - tu.t_e > 0.05:
                tu.anchor_err = last - (nt.t_s - SETTLE / FPS)
            else:
                tu.anchor_ok = last + SETTLE / FPS <= tu.t_e + 0.1


class Index:
    """Scalar lookups over the analysed turns (bisect, so a grid of 30 Hz stays cheap)."""

    def __init__(self, turns):
        self.ok = [t for t in turns if not t.failed and t.t_e is not None]
        for i, t in enumerate(self.ok):
            t.ok_index = i
        self.ok_shown = [t.t_e + OVERLAY_LAG for t in self.ok]
        timed = [t for t in turns if t.t_e is not None]
        self.think_start = [t.t_s + OVERLAY_LAG for t in timed]
        self.think_end = [t.t_e + OVERLAY_LAG for t in timed]
        presses = sorted((s, e, t.ok_index) for t in self.ok for s, e in t.presses)
        self.p_start = [p[0] for p in presses]
        self.p_end = [p[1] for p in presses]
        self.p_idx = [p[2] for p in presses]
        self.p_maxdur = max((e - s for s, e, _ in presses), default=0.0)
        firsts = sorted((t.first_press, t.ok_index) for t in self.ok if t.presses)
        self.f_start = [f[0] for f in firsts]
        self.f_latest, best = [], -1
        for _, k in firsts:  # latest turn (by index) whose first press has started
            best = max(best, k)
            self.f_latest.append(best)

    def state(self, t):
        """(K, E, L, thinking): panel turn, turn whose press runs now, latest pressed turn."""
        K = bisect.bisect_right(self.ok_shown, t) - 1
        i = bisect.bisect_right(self.think_start, t) - 1
        thinking = i >= 0 and t < self.think_end[i]
        E, i, lo = None, bisect.bisect_right(self.p_start, t) - 1, t - self.p_maxdur
        while i >= 0 and self.p_start[i] >= lo:
            if t < self.p_end[i]:
                E = self.p_idx[i] if E is None else max(E, self.p_idx[i])
            i -= 1
        i = bisect.bisect_right(self.f_start, t) - 1
        L = self.f_latest[i] if i >= 0 else -1
        return K, E, L, thinking

    def classify(self, t):
        K, E, L, thinking = self.state(t)
        k_has = K >= 0 and bool(self.ok[K].presses)
        if E is not None:
            cls = "match" if E == K else ("behind" if E > K else "ahead")
        elif not k_has:
            cls = "no_keys"
        else:
            cls = "done_thinking" if thinking else "done_idle"
        return cls, L - K, K, E, L, thinking


def grid_stats(idx, t0, t1):
    n = int(math.floor((t1 - t0) / GRID_STEP + 1e-9)) + 1
    cls_c, lag_c, think_act = Counter(), Counter(), 0
    for i in range(n):
        cls, lag, _, E, _, thinking = idx.classify(t0 + i * GRID_STEP)
        cls_c[cls] += 1
        lag_c[lag] += 1
        think_act += int(thinking and E is not None)
    return n, cls_c, lag_c, think_act


def pct(xs):
    if not xs:
        return None
    return [round(float(x), 3) for x in np.percentile(np.asarray(xs, float), [10, 50, 90])]


def frac(flags):
    return round(sum(bool(f) for f in flags) / len(flags), 4) if flags else None


def turn_rows(sel):
    """One row per turn; shown_* refer to the panel, which shows the next successful turn's thought."""
    next_ok = [None] * len(sel)
    upcoming = None
    for i in range(len(sel) - 1, -1, -1):
        next_ok[i] = upcoming
        if not sel[i].failed:
            upcoming = sel[i]
    rows = []
    for i, tu in enumerate(sel):
        nxt = sel[i + 1] if i + 1 < len(sel) else None
        ok_next = next_ok[i]
        shown_from = None if tu.failed else tu.t_e + OVERLAY_LAG
        first, last = tu.first_press, tu.last_end
        row = {
            "j": tu.j,
            "t_s": round(tu.t_s, 3),
            "t_e": round(tu.t_e, 3),
            "failed": tu.failed,
            "hist": tu.hist,
            "latency_s": None if tu.latency_s is None else round(tu.latency_s, 3),
            "n_presses": tu.n_presses if tu.hist else tu.event_presses,
            "n_repeat_presses": tu.n_repeat,
            "early": tu.early,
            "t_first_press": None if first is None else round(first, 3),
            "t_last_end": None if last is None else round(last, 3),
            "shown_from": None if shown_from is None else round(shown_from, 3),
            "shown_until": None if ok_next is None else round(ok_next.t_e + OVERLAY_LAG, 3),
            "keys_late_s": None,
            "keys_after_done": None,
            "exec_into_next": None,
            "screenshot_age_at_show_s": None,
            "anchor_err": None if tu.anchor_err is None else round(tu.anchor_err, 3),
            "anchor_ok": tu.anchor_ok,
        }
        if shown_from is not None:
            row["screenshot_age_at_show_s"] = round(shown_from - tu.t_s, 3)
            if first is not None:
                row["keys_late_s"] = round(shown_from - first, 3)
                row["keys_after_done"] = shown_from >= last
        if last is not None and ok_next is not None:
            row["exec_into_next"] = last > ok_next.t_e + OVERLAY_LAG
        rows.append(row)
    return rows


def ocr(img, box, png):
    crop = img.crop(box)
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    crop.save(png)
    out = subprocess.run([TESSERACT, str(png), "-", "--psm", "6"], capture_output=True,
                         text=True, timeout=60)
    return out.stdout


def choose_turn(scores, K):
    """Best candidate turn (score >= 0.3): among equal top scores, the one nearest K, newer on a tie.

    Returns (turn or None, top score, whether more than one candidate tied at the top).
    """
    top = max(scores.values(), default=0.0)
    if top < 0.3:
        return None, top, False
    tied = [c for c, s in scores.items() if s == top]
    return min(tied, key=lambda c: (abs(c - K), -c)), top, len(tied) > 1


def validate_overlay(jpg_dir, idx, sel, crop_dir):
    lo, hi = min(t.t_s for t in sel), max(t.t_s for t in sel)
    frames = []
    for f in sorted(Path(jpg_dir).glob("stream-*.jpg")):
        m = re.fullmatch(r"stream-(\d+(?:\.\d+)?)\.jpg", f.name)
        if m and lo <= float(m.group(1)) <= hi:
            frames.append((float(m.group(1)), f))
    res = {"frames": len(frames), "matched": 0, "matched_is_K": 0, "ambiguous": 0,
           "delta_M_minus_K": Counter(),
           "label_readable": 0, "label_agree": 0, "disagreements": [], "crops_dir": str(crop_dir)}
    for T, f in frames:
        K, _, _, thinking = idx.state(T)
        cands = range(max(0, K - 2), min(len(idx.ok), K + 2))  # turns K-2 .. K+1
        with Image.open(f) as im:
            im = im.convert("RGB")
            words = set(re.findall(r"[a-z]{3,}", ocr(im, THOUGHT_BOX, crop_dir / f"{f.stem}-thought.png").lower()))
            label = ocr(im, LABEL_BOX, crop_dir / f"{f.stem}-label.png").upper()
        scores = {}
        for c in cands:
            ref = set(re.findall(r"[a-z]{3,}", idx.ok[c].thought.lower())[:25])
            scores[c] = len(words & ref) / len(ref) if ref else 0.0
        best, best_s, tied = choose_turn(scores, K)
        M = best
        res["ambiguous"] += int(tied)
        if M is not None:
            res["matched"] += 1
            res["delta_M_minus_K"][M - K] += 1
            res["matched_is_K"] += int(M == K)
        if M != K and len(res["disagreements"]) < 5:
            res["disagreements"].append({"T": round(T, 3), "K": K, "M": M, "score": round(best_s, 3)})
        says = True if "THINK" in label else (False if "THOUGHT" in label else None)
        if says is not None:
            res["label_readable"] += 1
            res["label_agree"] += int(says == thinking)
    res["delta_M_minus_K"] = {str(k): v for k, v in sorted(res["delta_M_minus_K"].items())}
    res["share_M_equals_K"] = round(res["matched_is_K"] / res["matched"], 4) if res["matched"] else None
    res["label_agree_share"] = (round(res["label_agree"] / res["label_readable"], 4)
                                if res["label_readable"] else None)
    del res["matched_is_K"]
    return res


def _selfcheck():
    def mk(j, t_s, t_e, presses):
        tu = Turn(j=j, t_s=t_s, t_e=t_e)
        tu.presses = presses
        return tu

    turns = [mk(0, 0.0, 5.0, [(3.0, 3.0 + 12 / FPS)]), mk(1, 5.5, 10.0, [(8.0, 8.2)])]
    idx = Index(turns)
    cls, lag, *_ = idx.classify(8.1)
    assert (cls, lag) == ("behind", 1), (cls, lag)
    cls, *_ = idx.classify(6.0)
    assert cls == "done_thinking", cls
    assert choose_turn({3: 0.5, 5: 0.5, 9: 0.2}, 2) == (3, 0.5, True)  # tie: nearer K
    assert choose_turn({3: 0.5, 5: 0.5}, 4) == (5, 0.5, True)  # equal distance: newer
    assert choose_turn({3: 0.2}, 3) == (None, 0.2, False)

    # Early start: presses begin inside the streamed text, before the turn event.
    events = [{"t": 0.0, "kind": "turn_start"},
              {"t": 5.0, "kind": "turn", "thought": "x", "presses": 1, "latency_s": 4.5}]
    rec = {"t": 0.2, "latency_s": 4.5, "ttft_s": 1.0,
           "answer": {"thought": "x", "presses": [{"buttons": ["A"], "hold": 8, "wait": 4}],
                      "expect": "y"}}
    tl = build_turns(events, Counter())
    attach_history(tl, [rec], Counter())
    estimate(tl, [], Counter())
    assert tl[0].hist and tl[0].early and 1.2 < tl[0].presses[0][0] < 4.7, tl[0].presses


def main(argv=None):
    ap = argparse.ArgumentParser(description="Thought-panel vs press-timeline analysis.")
    ap.add_argument("--events")
    ap.add_argument("--history", nargs="+", default=[])
    ap.add_argument("--jpg-dir")
    ap.add_argument("--from", dest="t_from", type=float)
    ap.add_argument("--to", dest="t_to", type=float)
    ap.add_argument("--csv")
    ap.add_argument("--json")
    ap.add_argument("--selfcheck", action="store_true")
    a = ap.parse_args(argv)
    if a.selfcheck:
        _selfcheck()
        print("selfcheck ok")
        return 0
    if not a.events:
        ap.error("--events is required")

    counts = Counter()
    events = sorted(load_jsonl([a.events], counts), key=lambda e: e["t"])
    records = sorted(load_jsonl(a.history, counts), key=lambda r: r["t"])
    repeats = [e for e in events if e["kind"] == "repeat"]
    turns = build_turns(events, counts)
    attach_history(turns, records, counts)
    estimate(turns, repeats, counts)

    # Anchor check over every turn (the next turn may fall outside the window).
    sel = [t for t in turns if t.t_e is not None
           and (a.t_from is None or t.t_s >= a.t_from)
           and (a.t_to is None or t.t_s <= a.t_to)]
    if not sel:
        print(json.dumps({"turns": 0, "counts": dict(counts)}, indent=2))
        return 1
    idx = Index(sel)
    t0 = min(t.t_e for t in sel)
    t1 = max(t.t_s for t in sel)
    n, cls_c, lag_c, think_act = grid_stats(idx, t0, t1)

    ok_hist = [t for t in idx.ok if t.hist]
    ok_pressed = [t for t in ok_hist if t.presses]
    next_ok = {t.j: (idx.ok[i + 1] if i + 1 < len(idx.ok) else None) for i, t in enumerate(idx.ok)}
    anchor_errs = [t.anchor_err for t in sel if t.anchor_err is not None]
    anchor_oks = [t.anchor_ok for t in sel if t.anchor_ok is not None]
    summary = {
        "turns": len(sel),
        "window": [round(min(t.t_s for t in sel), 3), round(max(t.t_s for t in sel), 3)],
        "share": {c: round(cls_c.get(c, 0) / n, 4) for c in CLASSES},
        "lag_turns": {str(k): round(v / n, 4) for k, v in sorted(lag_c.items())},
        "keys_late_s": pct([t.t_e + OVERLAY_LAG - t.first_press for t in ok_pressed]),
        "keys_after_done": frac([t.t_e + OVERLAY_LAG >= t.last_end for t in ok_pressed]),
        "early": frac([t.early for t in ok_hist]),
        "exec_into_next": frac([t.last_end > next_ok[t.j].t_e + OVERLAY_LAG
                                for t in ok_pressed if next_ok[t.j] is not None]),
        "screenshot_age_at_show_s": pct([t.t_e + OVERLAY_LAG - t.t_s for t in idx.ok]),
        "thinking_with_action": round(think_act / n, 4),
        "anchor_err_s": pct(anchor_errs),
        "anchor_ok": frac(anchor_oks),
        "anchor_n": {"err": len(anchor_errs), "ok": len(anchor_oks)},
        "no_history": sum(1 for t in idx.ok if not t.hist),
        "failed": sum(1 for t in sel if t.failed),
        "incomplete_dropped": sum(1 for t in turns if t.t_e is None),
        "grid_points": n,
        "checks": {k: counts[k] for k in ("orphan_turn_start", "orphan_end", "bad_lines",
                                          "repeat_missing", "repeat_of_mismatch",
                                          "press_count_mismatch")},
    }
    if a.jpg_dir:
        crop_dir = Path(tempfile.mkdtemp(prefix="thought_sync_crops_"))
        summary["overlay_validation"] = validate_overlay(a.jpg_dir, idx, sel, crop_dir)

    if a.csv:
        rows = turn_rows(sel)
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    text = json.dumps(summary, indent=2)
    if a.json:
        Path(a.json).write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
