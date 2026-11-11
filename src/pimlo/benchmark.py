"""Compare runs side by side: totals, time to each game milestone, and progress curves.

Runs written by the progress collector are read from progress.json and progress.jsonl. Older runs
are rebuilt from their event log and saved snapshots, so their milestones are upper bounds. This
module is read-only on run folders: any emulator works in a temporary folder. Game data arrives
through the games catalog and each game's probe, never from this module.

Usage: python -m pimlo.benchmark report RUN_DIR [RUN_DIR ...] [--roms-dir DIR] [--games-root DIR]
"""

import argparse
import dataclasses
import json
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
    args = parser.parse_args(argv)

    roms_dir = args.roms_dir or load_settings().rom_path.parent
    games_root = args.games_root or Path(__file__).parent / "games"
    games = {g.id: g for g in runs.list_games(roms_dir, [games_root])}
    reports = [analyze(d, games) for d in args.run_dirs]
    print(render(reports))


if __name__ == "__main__":
    main()
