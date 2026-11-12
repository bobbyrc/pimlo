"""Short bench: several short bot runs with the same settings from the same in-game start state.

Each trial is a separate short bot run (--minutes of game time) that starts from the Pokemon Red
start state, so two labels can be compared across trials instead of one 2-hour run per arm.

Run from the repo root:
    uv run python docs/measurements/short_bench.py run OUT_DIR --label NAME [--trials 5] [--minutes 20] [--slow MODEL] [--escalation MODEL] [--set NAME=true|false ...] [--dry-run]
    uv run python docs/measurements/short_bench.py report OUT_DIR
    uv run python docs/measurements/short_bench.py self-check

Resumable: a trial whose folder has a `done` file is skipped; a folder without one is reported as
unfinished and skipped too (remove that folder to rerun it). Trials run one after another because
they share one model server. Nothing is written outside OUT_DIR.
"""

import argparse
import gzip
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.run_settings import DEFAULTS

LABEL_RE = re.compile(r"^[a-z0-9-]+$")
METRIC_KEYS = ["turns", "new_screens", "stuck", "steps", "areas", "milestones"]
SECRET_WORDS = ("KEY", "TOKEN", "SECRET")


def parse_set(text):
    name, sep, value = text.partition("=")
    if not sep or name not in DEFAULTS or value not in ("true", "false"):
        valid = ", ".join(sorted(DEFAULTS))
        raise argparse.ArgumentTypeError(f"expected NAME=true or NAME=false, NAME one of: {valid}; got {text!r}")
    return name, value == "true"


def _load_json(path, default):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _count_events(path):
    counts = {"turns": 0, "failed": 0, "new_screens": 0, "stuck": 0}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("kind")
        if kind == "turn":
            counts["turns"] += 1
        elif kind == "turn_failed":
            counts["failed"] += 1
        elif kind == "turn_start" and event.get("screen_new") is True:
            counts["new_screens"] += 1
        elif kind == "stuck":
            counts["stuck"] += 1
    return counts


def run_metrics(run_dir):
    """One trial's numbers. Missing or unreadable files give zeros / None, never an exception."""
    run_dir = Path(run_dir)
    bench = _load_json(run_dir / "bench.json", {})
    progress = _load_json(run_dir / "progress.json", {})
    totals = progress.get("totals") if isinstance(progress.get("totals"), dict) else {}
    # progress.json lists the whole catalogue; only entries with a truthy "reached" count as done.
    areas = [a for a in (progress.get("areas") or []) if isinstance(a, dict) and a.get("reached")]
    milestones = [m for m in (progress.get("milestones") or []) if isinstance(m, dict) and m.get("reached")]
    left_first_min = None
    if len(areas) >= 2:
        reached = areas[1]["reached"]
        emulated_s = reached.get("emulated_s") if isinstance(reached, dict) else None
        if isinstance(emulated_s, (int, float)):
            left_first_min = emulated_s / 60
    counts = _count_events(run_dir / "events.jsonl")
    return {
        "label": bench.get("label"),
        "trial": bench.get("trial"),
        "done": (run_dir / "done").exists(),
        "turns": counts["turns"],
        "failed": counts["failed"],
        "new_screens": counts["new_screens"],
        "stuck": counts["stuck"],
        "steps": totals.get("steps"),
        "areas": len(areas),
        "left_first_min": left_first_min,
        "milestones": len(milestones),
    }


def summarise(metrics):
    """Per label: mean/min/max over the done trials, plus how many left the first area and when."""
    labels = []
    for m in metrics:
        if m["label"] not in labels:
            labels.append(m["label"])
    rows = []
    for label in sorted(labels, key=str):
        done = [m for m in metrics if m["label"] == label and m["done"]]
        row = {"label": label, "trials": len(done)}
        for key in METRIC_KEYS:
            values = [m[key] for m in done if m[key] is not None]
            row[key] = {"mean": statistics.mean(values), "min": min(values), "max": max(values)} if values else None
        lefts = [m["left_first_min"] for m in done if m["left_first_min"] is not None]
        row["left_first"] = len(lefts)
        row["left_first_median_min"] = statistics.median(lefts) if lefts else None
        rows.append(row)
    return rows


def _fmt(x):
    return f"{x:g}"


def _cell(stat):
    if stat is None:
        return "-"
    return f"{stat['mean']:.1f} ({_fmt(stat['min'])}-{_fmt(stat['max'])})"


def report(out_dir):
    runs_dir = Path(out_dir) / "runs"
    folders = sorted(p for p in runs_dir.glob("*") if (p / "bench.json").is_file()) if runs_dir.is_dir() else []
    if not folders:
        print(f"no runs under {runs_dir}")
        return
    metrics = [run_metrics(p) for p in folders]
    print("| label | trials | left first area | median min to leave | areas | new screens | steps | turns | stuck | milestones |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for row in summarise(metrics):
        median = "-" if row["left_first_median_min"] is None else f"{row['left_first_median_min']:.1f}"
        cells = [_cell(row[k]) for k in ["areas", "new_screens", "steps", "turns", "stuck", "milestones"]]
        print("| " + " | ".join([str(row["label"]), str(row["trials"]), f"{row['left_first']} of {row['trials']}", median, *cells]) + " |")
    unfinished = [p.name for p, m in zip(folders, metrics) if not m["done"]]
    if unfinished:
        print("unfinished (no done file; remove the folder to rerun it): " + ", ".join(unfinished))


def run_trials(out_dir, label, trials, minutes, slow, escalation, settings, dry_run):
    out_dir = Path(out_dir)
    rom_path = load_settings().rom_path  # resolved before the overrides below
    start_state = None if dry_run else gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())
    for n in range(trials):
        run_dir = out_dir / "runs" / f"{label}-{n}"
        if (run_dir / "done").exists():
            print(f"skip {run_dir} (done)")
            continue
        if run_dir.exists():
            print(f"skip {run_dir}: unfinished run (no done file); remove the folder to rerun it")
            continue
        overrides = {"PIMLO_DATA_DIR": str(out_dir / "data"), "PIMLO_ROM_PATH": str(rom_path)}
        if slow:
            overrides["PIMLO_SLOW_MODEL"] = slow
        if escalation:
            overrides["PIMLO_ESCALATION_MODEL"] = escalation
        env = {k: v for k, v in os.environ.items() if k != "PIMLO_HISTORY_DIR"}
        env.update(overrides)
        cmd = [sys.executable, "-m", "pimlo.bot", "--minutes", str(minutes), "--no-laya", "--run-dir", str(run_dir)]
        if dry_run:
            print(f"would run {run_dir}: " + " ".join(cmd))
            print("  unset PIMLO_HISTORY_DIR")
            for k in sorted(overrides):
                if not any(w in k for w in SECRET_WORDS):
                    print(f"  {k}={overrides[k]}")
            continue
        run_dir.mkdir(parents=True)
        (run_dir / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
        (run_dir / "snapshot-1.state").write_bytes(start_state)
        bench = {"label": label, "trial": n, "minutes": minutes, "slow": slow,
                 "escalation": escalation, "settings": settings}
        (run_dir / "bench.json").write_text(json.dumps(bench, indent=2) + "\n")
        with (run_dir / "bot.log").open("ab") as log:
            proc = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
        if proc.returncode == 0:
            (run_dir / "done").touch()
            print(f"done {run_dir}")
        else:
            print(f"{run_dir}: exit code {proc.returncode}; last lines of bot.log:")
            lines = (run_dir / "bot.log").read_text(errors="replace").splitlines()
            print("\n".join(lines[-5:]))


def self_check():
    with tempfile.TemporaryDirectory() as tmp:
        runs = Path(tmp) / "runs"

        def make(name, bench, events, progress, done):
            d = runs / name
            d.mkdir(parents=True)
            (d / "bench.json").write_text(json.dumps(bench))
            (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            (d / "progress.json").write_text(json.dumps(progress))
            if done:
                (d / "done").touch()

        make("a-0", {"label": "a", "trial": 0},
             [{"kind": "turn_start", "screen_new": True}, {"kind": "turn"}, {"kind": "turn"}, {"kind": "stuck"}],
             {"totals": {"turns": 2, "steps": 10, "stuck": 1},
              "areas": [{"id": "1", "reached": {"emulated_s": 5.0}}, {"id": "2", "reached": {"emulated_s": 600.0}},
                        {"id": "9", "reached": None}],
              "milestones": [{"id": "m", "reached": {"turns": 1}}, {"id": "n", "reached": None}, {"id": "o"}]}, True)
        make("a-1", {"label": "a", "trial": 1},
             [{"kind": "turn"}, {"kind": "turn_failed"}, {"kind": "turn_start", "screen_new": True}],
             {"totals": {"turns": 4, "steps": None, "stuck": 3},
              "areas": [{"id": "1", "reached": {"emulated_s": 3}}], "milestones": []}, True)
        make("b-0", {"label": "b", "trial": 0}, [{"kind": "turn"}], {"totals": {"turns": 1}}, False)

        metrics = [run_metrics(d) for d in sorted(runs.iterdir())]
        by_name = {m["label"] + str(m["trial"]): m for m in metrics}
        assert by_name["a0"]["left_first_min"] == 10.0, by_name["a0"]
        assert by_name["a0"]["turns"] == 2 and by_name["a0"]["new_screens"] == 1
        assert by_name["a0"]["stuck"] == 1 and by_name["a0"]["steps"] == 10 and by_name["a0"]["milestones"] == 1
        assert by_name["a0"]["areas"] == 2, by_name["a0"]
        assert by_name["a1"]["left_first_min"] is None and by_name["a1"]["failed"] == 1
        assert by_name["a1"]["new_screens"] == 1 and by_name["a1"]["steps"] is None
        assert by_name["b0"]["done"] is False

        missing = run_metrics(Path(tmp) / "nope")
        assert missing["done"] is False and missing["turns"] == 0 and missing["steps"] is None

        rows = {r["label"]: r for r in summarise(metrics)}
        assert rows["a"]["trials"] == 2, rows["a"]
        assert rows["a"]["left_first"] == 1 and rows["a"]["left_first_median_min"] == 10.0
        assert rows["a"]["turns"]["mean"] == 1.5 and rows["a"]["turns"]["min"] == 1 and rows["a"]["turns"]["max"] == 2
        assert rows["a"]["steps"]["mean"] == 10
        assert rows["b"]["trials"] == 0 and rows["b"]["turns"] is None

    assert parse_set("memory_diffs=true") == ("memory_diffs", True)
    assert parse_set("memory_diffs=false") == ("memory_diffs", False)
    try:
        parse_set("nonsense=true")
    except argparse.ArgumentTypeError:
        pass
    else:
        raise AssertionError("nonsense=true was accepted")
    print("ok")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the trials for one label (resumable)")
    run.add_argument("out_dir", type=Path)
    run.add_argument("--label", required=True)
    run.add_argument("--trials", type=int, default=5)
    run.add_argument("--minutes", type=float, default=20)
    run.add_argument("--slow")
    run.add_argument("--escalation")
    run.add_argument("--set", dest="settings", action="append", type=parse_set, default=[], metavar="NAME=true|false")
    run.add_argument("--dry-run", action="store_true")

    rep = sub.add_parser("report", help="print the summary table for OUT_DIR")
    rep.add_argument("out_dir", type=Path)

    sub.add_parser("self-check", help="assert-based check of the metrics and parser, no emulator")

    args = parser.parse_args()
    if args.command == "run":
        if not LABEL_RE.match(args.label):
            parser.error("--label must match [a-z0-9-]+")
        if args.trials < 1:
            parser.error("--trials must be at least 1")
        run_trials(args.out_dir, args.label, args.trials, args.minutes, args.slow, args.escalation,
                   dict(args.settings), args.dry_run)
    elif args.command == "report":
        report(args.out_dir)
    else:
        self_check()


if __name__ == "__main__":
    main()
