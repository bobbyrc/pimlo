"""Compare runs side by side: totals, time to each game milestone, and progress curves.

Runs written by the progress collector are read from progress.json and progress.jsonl. Older runs
are rebuilt from their event log and saved snapshots, so their milestones are upper bounds. This
module is read-only on run folders: any emulator works in a temporary folder. Game data arrives
through the games catalog and each game's probe, never from this module.

Usage: python -m pimlo.benchmark report RUN_DIR [RUN_DIR ...] [--roms-dir DIR] [--games-root DIR]
       python -m pimlo.benchmark verdict RESULT_DIR
       python -m pimlo.benchmark serve [--one]
       python -m pimlo.benchmark status [--json]
"""

import argparse
import dataclasses
import itertools
import json
import statistics
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pimlo import progress, runs
from pimlo.config import load_settings
from pimlo.memory import snapshot_memory

CHECKPOINTS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000, 100000)
TOTAL_KEYS = ("wall_s", "emulated_s", "emulated_estimated", "frames", progress.F_TURNS,
              progress.F_TURN_FAILURES, "escalations", "presses", "fast_presses", "stuck",
              "sessions", "steps")
PREDATES_NOTE = ("predates the progress collector: emulated time estimated from wall time; "
                 "milestones from saved snapshots only")


def fmt_dur(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _when(event: dict) -> float | None:
    t = event.get("t")
    return t if isinstance(t, (int, float)) else None


def _counts_upto(events: list[dict], t: float) -> progress.Counts:
    return progress.count_events(e for e in events if _when(e) is not None and _when(e) <= t)


def _snap_time(path: Path) -> int | None:
    """The unix time in a snapshot-<time>.state name, or None if the name has another shape."""
    parts = path.stem.split("-")
    return int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else None


def _open_emulator(game: runs.Game, work_dir: Path):
    from pimlo.emulator import (
        RetroEmulator,  # deferred: loading the emulator core is slow
    )

    return RetroEmulator(game.id, game.integration_dir, game.rom_path, work_dir)


def analyze(run_dir: Path, games: dict[str, runs.Game],
            emu_factory: Callable[[runs.Game, Path], Any] | None = None) -> dict:
    run_dir = Path(run_dir)
    run = _read_json(run_dir / "run.json")
    if not isinstance(run, dict):
        run = {}
    game_id = run["game"] if isinstance(run.get("game"), str) else None
    name = run["name"] if isinstance(run.get("name"), str) and run["name"] else run_dir.name
    base = {"id": run_dir.name, "name": name, "game": game_id}
    doc = progress.upgrade_progress(_read_json(run_dir / progress.PROGRESS_FILE))
    if doc is not None:
        return {**base, **_from_collector(run_dir, doc)}
    return {**base, **_from_snapshots(run_dir, game_id, games, emu_factory)}


def _from_collector(run_dir: Path, doc: dict) -> dict:
    notes = []
    milestones = []
    for m in doc["milestones"]:
        r = m.get("reached")
        milestones.append({
            "id": m["id"], "label": m.get("label", m["id"]), "kind": m.get("kind", "other"),
            "reached": None if r is None else {"turns": r[progress.F_TURNS], "wall_s": r["wall_s"],
                                               "approx": False},
        })
    try:
        lines = (run_dir / progress.HISTORY_FILE).read_text(encoding="utf-8",
                                                            errors="replace").splitlines()
    except OSError:
        lines = []
        notes.append("no progress.jsonl: progress curve is empty")
    curve = []
    for line in lines:
        try:  # a partial last line (the collector is still writing) is skipped
            p = progress.upgrade_sample(json.loads(line))
            curve.append({"turns": int(p[progress.F_TURNS]), "wall_s": float(p["wall_s"]),
                          "milestones": int(p["milestones"]),
                          "areas": None if p.get("areas") is None else int(p["areas"])})
        except (ValueError, KeyError, TypeError):
            continue
    curve.sort(key=lambda p: p["turns"])
    return {"source": "collector", "totals": {k: doc["totals"].get(k) for k in TOTAL_KEYS},
            "display": list(doc.get("display", [])), "milestones": milestones,
            "areas": len(doc.get("areas", [])), "curve": curve, "notes": notes}


def _from_snapshots(run_dir: Path, game_id: str | None, games: dict[str, runs.Game],
                    emu_factory) -> dict:
    events = list(progress.read_events(run_dir))
    c = progress.count_events(events)
    totals = {**dataclasses.asdict(c), "emulated_s": c.wall_s, "emulated_estimated": True,
              "frames": None,  # unknown: no emulator is open yet to give the frame rate
              "steps": None}
    out = {"source": "snapshots", "totals": totals, "display": [], "milestones": [],
           "areas": None, "curve": [], "notes": [PREDATES_NOTE]}

    if game_id is None:
        out["notes"].append("run.json names no game: no milestones")
        return out
    game = games.get(game_id)
    if game is None:
        out["notes"].append(f"game {game_id!r} not found on disk: no milestones")
        return out
    if game.rom_path is None:
        out["notes"].append(f"ROM for {game.id} is not in the ROMs folder: no milestones")
        return out
    probe = progress.load_probe(game.integration_dir)
    if probe is None:
        out["notes"].append(f"{game.id} has no progress probe: no milestones")
        return out
    snapshots = sorted((p for p in run_dir.glob("snapshot-*.state") if _snap_time(p) is not None),
                       key=_snap_time)
    if not snapshots:
        out["notes"].append("no saved snapshots: no milestones")
        return out

    oldest = _counts_upto(events, _snap_time(snapshots[0]))
    out["notes"].append(
        f"{len(snapshots)} snapshots, the oldest at {oldest.turns} turns; "
        "a milestone shown with ≤ was first seen in that snapshot")

    factory = emu_factory or _open_emulator
    reached: dict[str, dict] = {}
    curve: list[dict] = []
    display: list[dict] = []
    with tempfile.TemporaryDirectory() as work:
        try:
            emu = factory(game, Path(work))
        except Exception as e:  # a bad ROM or core is reported, not allowed to stop the comparison
            out["notes"].append(f"could not open the emulator: {e!r}")
            return out
        try:
            if not emu.platform.regions:
                out["notes"].append("no memory map for this game's emulator: no milestones")
                return out
            for snap in snapshots:
                try:
                    emu.restore(snap.read_bytes())
                except Exception as e:
                    out["notes"].append(f"{snap.name}: restore failed: {e!r}")
                    continue
                try:
                    result = probe.fn(snapshot_memory(emu.read_memory, emu.platform.regions))
                except Exception as e:  # a broken probe ends the milestone analysis, not the report
                    out["notes"].append(f"progress probe failed: {e}")
                    break
                at = _counts_upto(events, _snap_time(snap))
                for rid in result.get("reached", []):
                    reached.setdefault(rid, {"turns": at.turns, "wall_s": at.wall_s, "approx": True})
                curve.append({"turns": at.turns, "wall_s": at.wall_s, "milestones": len(reached),
                              "areas": None})
                display = list(result.get("display", []))
        finally:
            emu.close()

    out["milestones"] = [{"id": e["id"], "label": e.get("label", e["id"]),
                          "kind": e.get("kind", "other"), "reached": reached.get(e["id"])}
                         for e in probe.catalog]
    out["display"] = display
    out["curve"] = curve
    return out


# -- comparisons -------------------------------------------------------------------------------

STAGE1_PAIRS = 6      # tuning pairs before the first look (futility stop)
STAGE2_PAIRS = 24     # tuning pairs for the significance test (owner, 2026-11-18, from the A/A spread)
HELD_OUT_PAIRS = 6    # held-out pairs that must confirm a tuning pass
P_MAX = 0.05
MEDIAN_GAIN_MIN = 0.10
STUCK_RATIO = 1.2     # guard: variant median stuck fails when more than 20% and at least 1 above baseline
FAIL_SHARE_MAX = 0.05 # guard: variant median failed-turn share at most 5 points above baseline
LATENCY_RATIO = 1.3   # guard: variant median latency at most 30% above baseline
# default-off aids the owner approved one by one: a loss leaves the switch, off
EXISTING_AIDS = frozenset({"press_cap", "movement_summary", "fixed_region", "press_locations",
                           "press_outcomes", "before_after", "reflect", "show_removed",
                           "halve_keeps_start", "thinking_escalated", "thinking"})
SCORE_KEYS = ("turns", "new_screens", "stuck", "turn_failures", "latency_median_s", "areas", "milestones",
              "screen_memory_ok")


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _screen_memory_agrees(run_dir: Path, new_screens: int, turn_starts: int) -> bool:
    """screens.json (written by screens.py, not the candidate) lists each screen with the turn start
    that first saw it. Those counts up to the cutoff must equal the screen_new flags the bot logged."""
    if turn_starts == 0:
        return True
    doc = _read_json(run_dir / "screens.json")
    screens = doc.get("screens") if isinstance(doc, dict) else None
    if not isinstance(screens, list):
        return False
    first_seen = sum(1 for row in screens if isinstance(row, list) and len(row) == 4
                     and isinstance(row[2], int) and row[2] <= turn_starts)
    return new_screens == first_seen


def trial_score(run_dir: Path, turns: int) -> dict:
    """SCORE_KEYS for one trial, counting events up to and including its `turns`-th turn.
    Never raises: a missing or broken folder scores zero."""
    score = {"turns": 0, "new_screens": 0, "stuck": 0, "turn_failures": 0,
             "latency_median_s": None, "areas": 0, "milestones": 0, "screen_memory_ok": True}
    latencies = []
    turn_starts = 0
    if turns > 0:
        for e in progress.read_events(run_dir):
            kind = progress.event_kind(e.get("kind"))
            if kind == "turn":
                score["turns"] += 1
                if _is_num(e.get("latency_s")):
                    latencies.append(e["latency_s"])
            elif kind == "turn_start":
                turn_starts += 1
                if e.get("screen_new") is True:
                    score["new_screens"] += 1
            elif kind == "stuck":
                score["stuck"] += 1
            elif kind == "turn_failed":
                score["turn_failures"] += 1
            if kind == "turn" and score["turns"] >= turns:
                break
    if latencies:
        score["latency_median_s"] = statistics.median(latencies)
    doc = _read_json(run_dir / progress.PROGRESS_FILE)
    if isinstance(doc, dict):
        for key in ("areas", "milestones"):
            items = doc.get(key)
            if isinstance(items, list):
                score[key] = sum(1 for m in items if isinstance(m, dict) and m.get("reached"))
    score["screen_memory_ok"] = _screen_memory_agrees(run_dir, score["new_screens"], turn_starts)
    return score


def sign_flip_p(diffs: list[float]) -> float:
    """Exact one-sided sign-flip test: the share of the 2**n sign patterns whose sum reaches the observed sum.
    Counts patterns per reachable sum instead of listing them, so 24+ integer pairs stay instant."""
    counts = {0: 1}
    for d in diffs:
        nxt: dict[float, int] = {}
        for s, c in counts.items():
            nxt[s + d] = nxt.get(s + d, 0) + c
            nxt[s - d] = nxt.get(s - d, 0) + c
        counts = nxt
    observed = sum(diffs)
    return sum(c for s, c in counts.items() if s >= observed - 1e-9) / 2 ** len(diffs)


def _median_or_none(values: list) -> float | None:
    nums = [v for v in values if _is_num(v)]
    return statistics.median(nums) if nums else None


def guards(variant: list[dict], baseline: list[dict]) -> dict[str, str]:
    """Each guard is "ok" or "fail: <reason>"; a guard with no values on one side is "ok"."""
    def check(name: str, v: float | None, b: float | None, bad: Callable[[float, float], bool]) -> str:
        if v is None or b is None or not bad(v, b):
            return "ok"
        return f"fail: {name} median {v:g} vs baseline {b:g}"

    def shares(trials: list[dict]) -> list[float]:
        return [t["turn_failures"] / t["turns"] for t in trials if t["turns"]]

    def med(trials: list[dict], key: str) -> float | None:
        return _median_or_none([t.get(key) for t in trials])

    disagree = sum(1 for t in variant + baseline if t.get("screen_memory_ok") is False)
    screens = f"fail: screen memory disagrees with screen_new in {disagree} trial(s)" if disagree else "ok"

    return {
        "stuck": check("stuck", med(variant, "stuck"), med(baseline, "stuck"),
                       lambda v, b: v > b * STUCK_RATIO and v - b >= 1),
        "areas": check("areas", med(variant, "areas"), med(baseline, "areas"),
                       lambda v, b: v < b),
        "milestones": check("milestones", med(variant, "milestones"), med(baseline, "milestones"),
                            lambda v, b: v < b),
        "failures": check("failure share", _median_or_none(shares(variant)),
                          _median_or_none(shares(baseline)),
                          lambda v, b: v - b > FAIL_SHARE_MAX),
        "latency": check("latency", med(variant, "latency_median_s"),
                         med(baseline, "latency_median_s"),
                         lambda v, b: v > b * LATENCY_RATIO),
        "screens": screens,
    }


def _stage(pairs: list[tuple[dict, dict]]) -> dict:
    """Summary of complete (variant, baseline) pairs in pair order; needs at least one pair."""
    variant = [v for v, _ in pairs]
    baseline = [b for _, b in pairs]
    diffs = [v["new_screens"] - b["new_screens"] for v, b in pairs]
    vm = statistics.median(t["new_screens"] for t in variant)
    bm = statistics.median(t["new_screens"] for t in baseline)
    if bm == 0:
        gain = 0.0 if vm == 0 else float("inf")
    else:
        gain = (vm - bm) / bm
    return {
        "pairs": len(pairs), "diffs": diffs, "mean_diff": statistics.mean(diffs),
        "variant_new_screens": [t["new_screens"] for t in variant],
        "baseline_new_screens": [t["new_screens"] for t in baseline],
        "variant_median": vm, "baseline_median": bm, "median_gain": gain,
        "sd_diff": statistics.stdev(diffs) if len(diffs) >= 2 else None,
        "guards": guards(variant, baseline), "p": None,
    }


def _complete_pairs(trials: list[dict], stage: str) -> list[tuple[dict, dict]]:
    """(variant, baseline) for each pair of the stage whose both arms are done, by pair number."""
    arms: dict[int, dict[str, dict]] = {}
    for t in trials:
        if t.get("stage") == stage and t.get("done") is True:
            arms.setdefault(t["pair"], {})[t["arm"]] = t
    return [(a["variant"], a["baseline"]) for _, a in sorted(arms.items())
            if "variant" in a and "baseline" in a]


def _failing(guard_results: dict[str, str]) -> list[tuple[str, str]]:
    return [(name, text) for name, text in guard_results.items() if text != "ok"]


def _result(stages: dict, verdict: str | None, reasons: list[str], nxt: str | None) -> dict:
    return {"stages": stages, "verdict": verdict, "reasons": reasons, "next": nxt}


def judge(trials: list[dict], aa: bool = False) -> dict:
    """Verdict for a comparison's trials: stage 1 futility stop, stage 2 sign-flip test on tuning
    pairs, then a held-out confirmation. An A/A comparison (aa) stops after stage 2."""
    tuning = _complete_pairs(trials, "tuning")
    held_out = _complete_pairs(trials, "held_out")
    stages: dict = {}

    if len(tuning) < STAGE1_PAIRS:
        if tuning:
            stages["tuning"] = _stage(tuning)
        return _result(stages, None, [f"{len(tuning)} of {STAGE1_PAIRS} tuning pairs"], "tuning")
    stages["tuning"] = _stage(tuning)

    if not aa:
        s1 = _stage(tuning[:STAGE1_PAIRS])
        if s1["mean_diff"] <= 0:
            return _result(stages, "loss", [
                f"stage 1: mean new-screen difference {s1['mean_diff']:+.1f} <= 0"], None)
        bad = _failing(s1["guards"])
        if bad:
            return _result(stages, "loss",
                           [f"stage 1 guard {name}: {text}" for name, text in bad], None)

    if len(tuning) < STAGE2_PAIRS:
        return _result(stages, None, [f"{len(tuning)} of {STAGE2_PAIRS} tuning pairs"], "tuning")
    s2 = _stage(tuning[:STAGE2_PAIRS])
    s2["p"] = sign_flip_p(s2["diffs"])
    stages["tuning"] = s2
    bad = _failing(s2["guards"])
    passed = s2["p"] < P_MAX and s2["median_gain"] >= MEDIAN_GAIN_MIN and not bad
    reasons = [f"tuning p={s2['p']:.3f}", f"median gain {s2['median_gain']:+.0%}"]
    reasons += [f"guard {name}: {text}" for name, text in bad]

    if aa:
        verdict = "win" if passed else ("loss" if s2["mean_diff"] <= 0 else "inconclusive")
        return _result(stages, verdict, reasons, None)
    if not passed:
        return _result(stages, "inconclusive", reasons, None)

    if len(held_out) < HELD_OUT_PAIRS:
        if held_out:
            stages["held_out"] = _stage(held_out)
        reasons.append(f"{len(held_out)} of {HELD_OUT_PAIRS} held-out pairs")
        return _result(stages, None, reasons, "held_out")
    h = _stage(held_out[:HELD_OUT_PAIRS])
    stages["held_out"] = h
    bad = _failing(h["guards"])
    verdict = "win" if h["mean_diff"] > 0 and not bad else "inconclusive"
    reasons.append(f"held-out mean {h['mean_diff']:+.1f}")
    reasons += [f"guard {name}: {text}" for name, text in bad]
    return _result(stages, verdict, reasons, None)


# -- rendering ---------------------------------------------------------------------------------

def _cell(text: object) -> str:
    return str(text).replace("|", "\\|")


def _table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(_cell(h) for h in header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _summary(reports: list[dict]) -> str:
    def tot(key: str) -> list[str]:
        return ["—" if r["totals"].get(key) is None else str(r["totals"][key]) for r in reports]

    def emulated(r: dict) -> str:
        est = " (est.)" if r["totals"].get("emulated_estimated") else ""
        return fmt_dur(r["totals"].get("emulated_s")) + est

    rows = [
        ["Source"] + [r["source"] for r in reports],
        ["Game"] + [r["game"] or "—" for r in reports],
        ["Wall time"] + [fmt_dur(r["totals"].get("wall_s")) for r in reports],
        ["Emulated time"] + [emulated(r) for r in reports],
        ["Sessions"] + tot("sessions"),
        ["Turns"] + tot("turns"),
        ["Presses"] + tot("presses"),
        ["Fast presses"] + tot("fast_presses"),
        ["Escalations"] + tot("escalations"),
        ["Turn failures"] + tot("turn_failures"),
        ["Stuck"] + tot("stuck"),
        ["Steps"] + tot("steps"),
    ]
    labels: list[str] = []
    for r in reports:
        for d in r["display"]:
            if d.get("label") not in labels:
                labels.append(d.get("label"))
    for label in labels:
        row = [str(label)]
        for r in reports:
            vals = [d.get("value") for d in r["display"] if d.get("label") == label]
            row.append(str(vals[0]) if vals else "—")
        rows.append(row)
    rows.append(["Milestones reached"] + [
        f"{sum(m['reached'] is not None for m in r['milestones'])} / {len(r['milestones'])}"
        if r["milestones"] else "—" for r in reports])
    rows.append(["Areas visited"] + ["—" if r["areas"] is None else str(r["areas"])
                                     for r in reports])
    return _table(["Measure"] + [r["name"] for r in reports], rows)


def _milestone_table(reports: list[dict]) -> str:
    order: list[str] = []
    labels: dict[str, str] = {}
    for r in reports:
        for m in r["milestones"]:
            labels.setdefault(m["id"], m["label"])
            if m["id"] not in order:
                order.append(m["id"])
    rows = []
    for mid in order:
        cells = []
        for r in reports:
            m = next((x for x in r["milestones"] if x["id"] == mid), None)
            rec = m["reached"] if m else None
            cells.append("—" if rec is None else
                         f"{'≤ ' if rec['approx'] else ''}{rec['turns']} turns · "
                         f"{fmt_dur(rec['wall_s'])}")
        if any(c != "—" for c in cells):
            rows.append([labels[mid]] + cells)
    if not rows:
        return "No run reached a milestone."
    return _table(["Milestone"] + [r["name"] for r in reports], rows)


def _curve_cell(r: dict, checkpoint: int) -> str:
    if checkpoint > (r["totals"].get("turns") or 0):
        return "—"
    points = [p for p in r["curve"] if p["turns"] <= checkpoint]
    if not points:
        return "?"
    n = points[-1]["milestones"]  # the curve is sorted by turns, so the last point is the latest
    return f"≤ {n}" if r["source"] == "snapshots" else str(n)


def _curve_table(reports: list[dict]) -> str:
    top = max((r["totals"].get("turns") or 0 for r in reports), default=0)
    checkpoints = []
    for cp in CHECKPOINTS:
        checkpoints.append(cp)
        if cp >= top:
            break
    rows = [[str(cp)] + [_curve_cell(r, cp) for r in reports] for cp in checkpoints]
    return _table(["Turns"] + [r["name"] for r in reports], rows)


def _notes(reports: list[dict]) -> str:
    lines = [f"- **{r['name']}**: {note}" for r in reports for note in r["notes"]]
    return "\n".join(lines) if lines else "None."


def render(reports: list[dict]) -> str:
    parts = [
        "## Summary", _summary(reports),
        "## Time to milestone", _milestone_table(reports),
        "## Progress curve",
        "Milestones reached by turn count",
        _curve_table(reports),
        "≤ = upper bound from a saved snapshot; ? = before the oldest snapshot (unknown).",
        "## Notes", _notes(reports),
    ]
    return "\n\n".join(parts) + "\n"


# -- command line ------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m pimlo.benchmark")
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report", help="compare run folders side by side (Markdown)")
    rep.add_argument("run_dirs", nargs="+", type=Path, metavar="RUN_DIR")
    rep.add_argument("--roms-dir", type=Path, default=None)
    rep.add_argument("--games-root", type=Path, default=None)
    ser = sub.add_parser("serve", help="run the comparison bench worker")
    ser.add_argument("--one", action="store_true")
    st = sub.add_parser("status", help="show the comparison bench status")
    st.add_argument("--json", action="store_true", dest="as_json")
    ver = sub.add_parser("verdict", help="recompute a comparison's verdict from its run folders")
    ver.add_argument("result_dir", type=Path, metavar="RESULT_DIR")
    args = parser.parse_args(argv)

    if args.command == "serve":
        from pimlo import bench_runner  # deferred: only the bench needs it

        sys.exit(bench_runner.serve(one=args.one))
    if args.command == "status":
        from pimlo import bench_runner  # deferred: only the bench needs it

        bench_runner.status(as_json=args.as_json)
        return
    if args.command == "verdict":
        result = json.loads((args.result_dir / "result.json").read_text(encoding="utf-8"))
        recomputed = []
        for t in result["trials"]:
            folder = args.result_dir / "runs" / f"{t['arm']}-{t['pair']:02d}"
            score = trial_score(folder, result["turns"])
            recomputed.append({"arm": t["arm"], "pair": t["pair"], "stage": t["stage"],
                               "done": t["done"], **score})
        verdict = judge(recomputed, aa=result.get("variant") == {})
        print(json.dumps({"verdict": verdict["verdict"], "reasons": verdict["reasons"],
                          "stages": verdict["stages"], "stored_verdict": result.get("verdict"),
                          "matches": verdict["verdict"] == result.get("verdict")}, indent=2))
        return

    roms_dir = args.roms_dir or load_settings().rom_path.parent
    games_root = args.games_root or Path(__file__).parent / "games"
    games = {g.id: g for g in runs.list_games(roms_dir, [games_root])}
    reports = [analyze(d, games) for d in args.run_dirs]
    print(render(reports))


if __name__ == "__main__":
    main()
