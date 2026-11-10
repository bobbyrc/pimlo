"""Measure pimlo.motion dead reckoning against ground truth from game RAM.

Analysis-only tooling, not product code: it imports pimlo.games.pokemon_red for the
integration files and reads RAM for the truth. Subcommands:
  emulate  run random and recorded press plans on save states, log estimates vs RAM truth
  report   summarise an emulate output file
  archive  run frame_shift over archived turn screenshots (no RAM truth)
"""

import argparse
import base64
import gzip
import io
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import motion
from pimlo.bot import SETTLE_FRAMES
from pimlo.buttons import REPEAT_SETTLE, Press, describe, shown
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.motion import CELL_PX, Move

DIRS = ("UP", "DOWN", "LEFT", "RIGHT")
BUTTON_WEIGHTS = {"UP": 0.18, "DOWN": 0.18, "LEFT": 0.18, "RIGHT": 0.18, "A": 0.12, "B": 0.08, "START": 0.04}
HOLDS = (1, 8, 16, 32, 48)
MAX_PRESSES = 12
CATEGORIES = ("moved", "still_dir", "still_btn", "map_change")


def read_records(path: Path):
    """JSON objects, one per line; .gz is gunzipped. Unparseable lines (a file still being written) are counted and skipped."""
    opener = gzip.open if str(path).endswith(".gz") else open
    bad = 0
    with opener(path, "rt") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                bad += 1
    if bad:
        print(f"{path}: skipped {bad} unparseable line(s)", file=sys.stderr)


def load_plans(paths: list[Path], valid_buttons: tuple[str, ...]) -> list[list[Press]]:
    plans = []
    for path in paths:
        for rec in read_records(path):
            ans = rec.get("answer")
            if not isinstance(ans, dict) or not isinstance(ans.get("presses"), list) or not ans["presses"]:
                continue
            presses = []
            for p in ans["presses"]:
                try:
                    press = Press(frozenset(p["buttons"]), int(p.get("hold", 8)), int(p.get("wait", 4)),
                                  int(p.get("repeat", 1)))
                    press.validate(valid_buttons)
                except (KeyError, TypeError, ValueError):
                    continue
                presses.append(press)
            if presses:
                plans.append(presses[:MAX_PRESSES])
    return plans


def synthetic_plan(rng: random.Random) -> list[Press]:
    presses = []
    for _ in range(rng.randint(1, 3)):
        button = rng.choices(list(BUTTON_WEIGHTS), weights=list(BUTTON_WEIGHTS.values()))[0]
        hold = rng.choice(HOLDS)
        wait = rng.randint(0, 16)
        repeat = rng.randint(2, 4) if button in DIRS and rng.random() < 0.3 else 1
        presses.append(Press(frozenset({button}), hold, wait, repeat))
    return presses


def position(emu: RetroEmulator) -> tuple[int, int, int]:
    return emu.ram("current_map"), emu.ram("player_x"), emu.ram("player_y")


class Stepper:
    """Runs presses on the emulator, feeding every frame to the tracker and timing only the feed calls."""

    def __init__(self, emu: RetroEmulator, tracker: motion.MotionTracker) -> None:
        self.emu, self.tracker = emu, tracker
        self.feeds = 0
        self.feed_s = 0.0

    def step(self, buttons: frozenset[str] = frozenset()) -> None:
        self.emu.step(buttons)
        frame = self.emu.frame()
        t0 = time.perf_counter()
        self.tracker.feed(frame)
        self.feed_s += time.perf_counter() - t0
        self.feeds += 1

    def press(self, p: Press) -> None:
        for _ in range(p.repeat):
            for _ in range(p.hold):
                self.step(p.buttons)
            for _ in range(p.wait):
                self.step()
            if p.repeat > 1:
                for _ in range(REPEAT_SETTLE):
                    self.step()

    def turn(self, plan: list[Press]) -> None:
        self.feeds = 0
        self.feed_s = 0.0
        for p in plan:
            self.press(p)
        for _ in range(SETTLE_FRAMES):
            self.step()


def sg(n: int) -> str:
    return f"{n:+d}" if n else "0"


def summary_line(moves: list[Move], window: int = 10) -> str:
    if not moves:
        return "Your view has not moved yet."
    recent = moves[-window:]
    cut_idx = None
    for i, m in enumerate(recent):
        if m.cut:
            cut_idx = i  # keep the newest
    counted = recent if cut_idx is None else recent[cut_idx:]
    n = len(counted)
    net_dx = sum(m.dx for m in counted)
    net_dy = sum(m.dy for m in counted)
    cx, cy = round(net_dx / CELL_PX), round(net_dy / CELL_PX)
    walked = round(sum(m.walked for m in counted) / CELL_PX)
    parts = []
    if cx != 0:
        parts.append(f"{abs(cx)} {'right' if cx > 0 else 'left'}")
    if cy != 0:
        parts.append(f"{abs(cy)} {'down' if cy > 0 else 'up'}")
    net = f"{', '.join(parts)} net" if parts else "no net movement"
    if cut_idx is None:
        span = "your last turn" if n == 1 else f"your last {n} turns"
        return f"Your view moved over {span}: {net}, {walked} cells walked."
    k = len(recent) - cut_idx
    ago = "1 turn ago" if k == 1 else f"{k} turns ago"
    return f"The screen changed completely {ago}. Since then your view moved: {net}, {walked} cells walked."


def emulate(args: argparse.Namespace) -> None:
    s = load_settings()
    emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(tempfile.mkdtemp()))
    orig = motion.frame_shift
    peaks: list = []

    def spy(a, b):
        r = orig(a, b)
        peaks.append(r)
        return r

    try:
        plans = load_plans(args.answers, emu.buttons)
        print(f"loaded {len(plans)} real press plans from {len(args.answers)} file(s)")
        rng = random.Random(args.seed)
        motion.frame_shift = spy
        stacked: list[str] = []
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w") as out:
            for si, state_path in enumerate(args.states):
                emu.restore(state_path.read_bytes())
                for _ in range(2):
                    emu.step(frozenset())
                tracker = motion.MotionTracker(args.min_peak, stride=args.stride)
                stepper = Stepper(emu, tracker)
                tracker.feed(emu.frame())
                tracker.take()
                truth0 = position(emu)
                prev = np.array(emu.frame())
                moves: list[Move] = []
                for turn in range(args.turns):
                    if plans and rng.random() < 0.5:
                        plan = rng.choice(plans)
                    else:
                        plan = synthetic_plan(rng)
                    peaks.clear()
                    stepper.turn(plan)
                    move = tracker.take()
                    truth1 = position(emu)
                    cur = np.array(emu.frame())
                    a = orig(prev, cur)
                    prev = cur
                    vals = [r[2] for r in peaks if r is not None]
                    row = {
                        "state": state_path.name, "turn": turn, "plan": [describe(p) for p in plan],
                        "directional": any(b in DIRS for p in plan for b in p.buttons),
                        "map0": truth0[0], "x0": truth0[1], "y0": truth0[2],
                        "map1": truth1[0], "x1": truth1[1], "y1": truth1[2],
                        "b_dx": move.dx, "b_dy": move.dy, "b_walked": move.walked, "b_cut": move.cut,
                        "a_dx": a[0] if a is not None else None, "a_dy": a[1] if a is not None else None,
                        "a_peak": a[2] if a is not None else None,
                        "min_peak": min(vals) if vals else None,
                        "feeds": stepper.feeds, "feed_ms": stepper.feed_s * 1000,
                    }
                    out.write(json.dumps(row) + "\n")
                    moves.append(move)
                    if si == 0 and turn < 30:
                        tdx, tdy = truth1[1] - truth0[1], truth1[2] - truth0[2]
                        stacked.append(
                            f"t={turn} truth({sg(tdx)},{sg(tdy)}) map {truth1[0]} | "
                            f"plan {'; '.join(row['plan'])} | {summary_line(moves)}")
                    truth0 = truth1
    finally:
        motion.frame_shift = orig
        emu.close()
    report(load_rows(args.out))
    print("\nstacked lines (first state, first 30 turns):")
    print("\n".join(stacked))


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def category(r: dict) -> str:
    if r["map0"] != r["map1"]:
        return "map_change"
    if (r["x1"] - r["x0"], r["y1"] - r["y0"]) != (0, 0):
        return "moved"
    return "still_dir" if r["directional"] else "still_btn"


def cells(dx: int, dy: int) -> tuple[int, int]:
    return round(dx / CELL_PX), round(dy / CELL_PX)


def sign(v: int) -> int:
    return (v > 0) - (v < 0)


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}% ({n}/{d})" if d else "n/a (0/0)"


def report(rows: list[dict]) -> None:
    cats = [category(r) for r in rows]
    print(f"turns: {len(rows)}  " + "  ".join(f"{c}={cats.count(c)}" for c in CATEGORIES))
    for r, c in zip(rows, cats):
        r["_cat"] = c
    moved = [r for r in rows if r["_cat"] == "moved"]

    def truth_cells(r):
        return r["x1"] - r["x0"], r["y1"] - r["y0"]

    print(f"\n== moved (same map, truth != 0): {len(moved)} turns")
    for name, kx, ky in (("B (phase correlation over the whole turn)", "b_dx", "b_dy"),
                         ("A (turn screen to turn screen)", "a_dx", "a_dy")):
        exact = dirok = 0
        err = []
        for r in moved:
            cx, cy = cells(r[kx] or 0, r[ky] or 0)
            tdx, tdy = truth_cells(r)
            exact += (cx, cy) == (tdx, tdy)
            dirok += sign(cx) == sign(tdx) and sign(cy) == sign(tdy)
            err.append(abs(cx - tdx) + abs(cy - tdy))
        print(f"  {name}: exact {pct(exact, len(moved))}, direction-correct {pct(dirok, len(moved))}, "
              f"mean |error| {np.mean(err) if err else float('nan'):.2f} cells")
        if kx == "b_dx":
            print(f"    false cut {pct(sum(bool(r['b_cut']) for r in moved), len(moved))}")
    print("  per map (moved turns): map | count | B exact | A exact")
    for m in sorted({r["map0"] for r in moved}):
        group = [r for r in moved if r["map0"] == m]
        rates = []
        for kx, ky in (("b_dx", "b_dy"), ("a_dx", "a_dy")):
            exact = sum(cells(r[kx] or 0, r[ky] or 0) == truth_cells(r) for r in group)
            rates.append(pct(exact, len(group)))
        print(f"    map {m}: {len(group)} | B {rates[0]} | A {rates[1]}")
    truth_steps = sum(abs(truth_cells(r)[0]) + abs(truth_cells(r)[1]) for r in moved)
    walked_cells = sum(r["b_walked"] for r in moved) / CELL_PX
    print(f"  steps: truth {truth_steps} cells vs B walked {walked_cells:.1f} cells")

    for c in ("still_dir", "still_btn"):
        group = [r for r in rows if r["_cat"] == c]
        print(f"\n== {c}: {len(group)} turns")
        for name, kx, ky in (("B", "b_dx", "b_dy"), ("A", "a_dx", "a_dy")):
            moves_ = sum(cells(r[kx] or 0, r[ky] or 0) != (0, 0) for r in group)
            print(f"  {name}: false move {pct(moves_, len(group))}")
        print(f"  B: false cut {pct(sum(bool(r['b_cut']) for r in group), len(group))}")

    mc = [r for r in rows if r["_cat"] == "map_change"]
    print(f"\n== map_change: {len(mc)} turns")
    print(f"  B cut detected {pct(sum(bool(r['b_cut']) for r in mc), len(mc))}")
    missed = [r for r in mc if not r["b_cut"]][:10]
    print("  up to 10 with no cut detected:")
    for r in missed:
        print(f"    {r['state']} t={r['turn']} map {r['map0']}->{r['map1']} "
              f"b_dx={r['b_dx']} b_dy={r['b_dy']} min_peak={r['min_peak']}")

    print("\n== min_peak quantiles (for tuning MIN_PEAK; null excluded)")
    same = [r["min_peak"] for r in rows if r["_cat"] != "map_change" and r["min_peak"] is not None]
    changed = [r["min_peak"] for r in mc if r["min_peak"] is not None]
    for label_, vals in (("map_change", changed), ("same-map", same)):
        if vals:
            p5, p25, p50 = np.percentile(vals, [5, 25, 50])
            print(f"  {label_} (n={len(vals)}): p5 {p5:.3f}  p25 {p25:.3f}  p50 {p50:.3f}")
        else:
            print(f"  {label_}: no values")
    for t in (0.05, 0.1, 0.15, 0.2, 0.3):
        print(f"  same-map turns with min_peak < {t}: {sum(v < t for v in same)} of {len(same)}")

    total_feeds = sum(r["feeds"] for r in rows)
    total_ms = sum(r["feed_ms"] for r in rows)
    per_feed = [r["feed_ms"] / r["feeds"] for r in rows if r["feeds"]]
    print("\n== feed cost")
    print(f"  feeds {total_feeds}, mean {total_ms / total_feeds if total_feeds else float('nan'):.3f} ms per feed, "
          f"p99 of per-turn ms/feed {np.percentile(per_feed, 99) if per_feed else float('nan'):.3f}")

    worst = sorted(moved, key=lambda r: -(abs(cells(r["b_dx"], r["b_dy"])[0] - truth_cells(r)[0])
                                          + abs(cells(r["b_dx"], r["b_dy"])[1] - truth_cells(r)[1])))[:15]
    print("\n== 15 worst moved turns for B")
    for r in worst:
        ax, ay = cells(r["a_dx"] or 0, r["a_dy"] or 0)
        bx, by = cells(r["b_dx"], r["b_dy"])
        print(f"  {r['state']} t={r['turn']} truth{truth_cells(r)} B({bx},{by}) A({ax},{ay}) "
              f"walked={r['b_walked']} cut={r['b_cut']} min_peak={r['min_peak']} plan={'; '.join(r['plan'])}")

    print("\n== per state")
    for state in dict.fromkeys(r["state"] for r in rows):
        group = [r for r in rows if r["state"] == state]
        counts = {c: sum(r["_cat"] == c for r in group) for c in CATEGORIES}
        maps = {r["map0"] for r in group} | {r["map1"] for r in group}
        print(f"  {state}: " + "  ".join(f"{c}={n}" for c, n in counts.items()) + f"  distinct maps={len(maps)}")


def press_labels(answer) -> str:
    if not isinstance(answer, dict) or not isinstance(answer.get("presses"), list) or not answer["presses"]:
        return "-"
    labels = []
    for p in answer["presses"]:
        try:
            labels.append(shown(Press(frozenset(p["buttons"]), int(p.get("hold", 8)), int(p.get("wait", 4)),
                                      int(p.get("repeat", 1)))))
        except (KeyError, TypeError, ValueError):
            labels.append("?")
    return ", ".join(labels)


def archive(args: argparse.Namespace) -> None:
    frames: list[tuple[object, np.ndarray]] = []  # (answer, screen) for every record with a frame
    skipped = 0
    for path in args.files:
        for rec in read_records(path):
            fr = rec.get("frame")
            if not isinstance(fr, dict) or not fr.get("png"):
                skipped += 1
                continue
            img = np.array(Image.open(io.BytesIO(base64.b64decode(fr["png"]))).convert("RGB"))
            frames.append((rec.get("answer"), img))
    print(f"frames decoded: {len(frames)} (records without a frame skipped: {skipped})")

    moves: list[Move] = []
    shares = {"none": 0, "cut": 0, "nonzero": 0}
    for i in range(1, len(frames)):
        # The move from frame i-1 to frame i was caused by the answer recorded with frame i-1.
        s = motion.frame_shift(frames[i - 1][1], frames[i][1])
        if s is None:
            m = Move(0, 0, 0, False)
            shares["none"] += 1
        elif s[2] < motion.MIN_PEAK:
            m = Move(0, 0, 0, True)
            shares["cut"] += 1
        else:
            m = Move(s[0], s[1], abs(s[0]) + abs(s[1]), False)
        if (m.dx, m.dy) != (0, 0) and cells(m.dx, m.dy) != (0, 0):
            shares["nonzero"] += 1
        moves.append(m)
        if i <= args.show:
            print(f"t={i} presses={press_labels(frames[i - 1][0])} | {summary_line(moves)}")

    n = len(moves)
    print(f"\npairs: {n}")
    print(f"share None (flat frame, no position): {pct(shares['none'], n)}")
    print(f"share cut (peak below MIN_PEAK={motion.MIN_PEAK}): {pct(shares['cut'], n)}")
    print(f"share with nonzero cells: {pct(shares['nonzero'], n)}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="dead_reckoning")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("emulate")
    e.add_argument("--states", nargs="+", type=Path, required=True)
    e.add_argument("--answers", nargs="+", type=Path, default=[])
    e.add_argument("--turns", type=int, default=400)
    e.add_argument("--seed", type=int, default=0)
    e.add_argument("--min-peak", type=float, default=motion.MIN_PEAK)
    e.add_argument("--stride", type=int, default=motion.STRIDE)
    e.add_argument("--out", type=Path, required=True)

    r = sub.add_parser("report")
    r.add_argument("path", type=Path)

    a = sub.add_parser("archive")
    a.add_argument("files", nargs="+", type=Path)
    a.add_argument("--show", type=int, default=40)

    args = ap.parse_args(argv)
    if args.cmd == "emulate":
        emulate(args)
    elif args.cmd == "report":
        report(load_rows(args.path))
    else:
        archive(args)


if __name__ == "__main__":
    main()
