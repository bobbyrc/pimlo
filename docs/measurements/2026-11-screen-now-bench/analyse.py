"""Analysis for the screen_now bench: edit and rewrite counts, history answers, and the verdict.

Run from the repo root:
    uv run python docs/measurements/2026-11-screen-now-bench/analyse.py report OUT_DIR
    uv run python docs/measurements/2026-11-screen-now-bench/analyse.py self-check

Read-only: nothing here writes to OUT_DIR. Trial numbers come from short_bench.run_metrics.
"""

import argparse
import contextlib
import gzip
import io
import json
import re
import statistics
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from short_bench import run_metrics  # noqa: E402

EDIT_RE = re.compile(r"^edit (\S+):")
MIN_ROWS = 5
PRIMARY_RATIO = 1.2
REGRESSION_ABS = 1
REGRESSION_REL = 0.2
LOWER_IS_WORSE = ["turns", "steps", "areas", "milestones"]
HIGHER_IS_WORSE = ["stuck"]
ARM_METRICS = ["turns", "new_screens", "stuck", "steps", "areas", "milestones"]


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def edit_stats(events_path):
    """Notebook edits in events.jsonl: total, rewrites (an entry edited again within 3 turns), and the
    largest number of edits on one entry. Turns are the `turn` events, numbered in file order."""
    try:
        lines = Path(events_path).read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    edits = rewrites = 0
    per_entry = {}
    edited_in = {}  # entry id -> turn numbers in which it was edited
    turn = 0
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("kind") != "turn":
            continue
        ops = event.get("notebook_ops") or []
        touched_now = set()
        for op in ops:
            match = EDIT_RE.match(op) if isinstance(op, str) else None
            if not match:
                continue
            entry = match.group(1)
            edits += 1
            per_entry[entry] = per_entry.get(entry, 0) + 1
            # Only the first edit of an entry in a turn is judged against earlier turns.
            if entry not in touched_now and any(turn - 3 <= j < turn for j in edited_in.get(entry, ())):
                rewrites += 1
            touched_now.add(entry)
        for entry in touched_now:
            edited_in.setdefault(entry, set()).add(turn)
        turn += 1
    return {"edits": edits, "rewrites": rewrites, "max_edits_one_entry": max(per_entry.values(), default=0)}


def _records(path):
    """JSON-object lines of one history file. A cut-off or unreadable tail just ends the file."""
    try:
        handle = gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.suffix == ".gz" \
            else path.open("r", encoding="utf-8", errors="replace")
        with handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield record
    except (OSError, EOFError, zlib.error):
        return


def history_stats(run_dir):
    """Model turns from run_dir/history: answers that parsed, answers with a non-empty `now`, and
    medians of latency and completion tokens over every record."""
    folder = Path(run_dir) / "history"
    files = sorted([*folder.glob("turns-*.jsonl"), *folder.glob("turns-*.jsonl.gz")])
    answers = now_filled = 0
    latencies, completions = [], []
    for path in files:
        for record in _records(path):
            answer = record.get("answer")
            if isinstance(answer, dict):
                answers += 1
                now = answer.get("now")
                if isinstance(now, str) and now.strip():
                    now_filled += 1
            if _is_number(record.get("latency_s")):
                latencies.append(record["latency_s"])
            if _is_number(record.get("completion_tokens")):
                completions.append(record["completion_tokens"])
    return {
        "answers": answers,
        "now_filled": now_filled,
        "latency_median": statistics.median(latencies) if latencies else None,
        "completion_median": statistics.median(completions) if completions else None,
    }


def trial_rows(out_dir):
    runs = Path(out_dir) / "runs"
    if not runs.is_dir():
        return []
    rows = []
    for p in sorted(runs.glob("*")):
        if not (p / "bench.json").is_file():
            continue
        rows.append({**run_metrics(p), **edit_stats(p / "events.jsonl"), **history_stats(p), "name": p.name})
    return rows


def _median(rows, key):
    values = [r[key] for r in rows if r.get(key) is not None]
    return statistics.median(values) if values else None


def _num(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.1f}"


def _describe(off, on):
    change = f" ({(on - off) / off * 100:+.0f}%)" if off else ""
    return f"off {_num(off)}, on {_num(on)}{change}"


def verdict(off_rows, on_rows):
    """Pass when new_screens rises (median ratio >= 1.2 and higher) and no regression on the other metrics.
    Both arms take the DONE rows only; the caller filters."""
    if len(off_rows) < MIN_ROWS or len(on_rows) < MIN_ROWS:
        return "incomplete", [
            f"need at least {MIN_ROWS} done trials per arm; have off {len(off_rows)}, on {len(on_rows)}"
        ]
    reasons = []
    off, on = _median(off_rows, "new_screens"), _median(on_rows, "new_screens")
    if off is None or on is None:
        primary_ok = False
        reasons.append("new_screens: median missing in one arm: primary not met")
    else:
        primary_ok = on >= PRIMARY_RATIO * off and on > off
        reasons.append(f"new_screens: {_describe(off, on)}: " + ("primary met" if primary_ok else "primary not met"))
    any_worse = False
    for key in LOWER_IS_WORSE + HIGHER_IS_WORSE:
        off, on = _median(off_rows, key), _median(on_rows, key)
        if off is None or on is None:
            reasons.append(f"{key}: median missing in one arm: skipped")
            continue
        if key in LOWER_IS_WORSE:
            worse = off - on >= REGRESSION_ABS and (off - on) > REGRESSION_REL * off
        else:
            worse = on - off >= REGRESSION_ABS and (off == 0 or (on - off) > REGRESSION_REL * off)
        any_worse = any_worse or worse
        reasons.append(f"{key}: {_describe(off, on)}: " + ("worse" if worse else "ok"))
    return ("pass" if primary_ok and not any_worse else "fail"), reasons


def _cell(value):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _arm_cell(rows, key):
    values = [r[key] for r in rows if r.get(key) is not None]
    if not values:
        return "-"
    return f"{_cell(statistics.median(values))} ({_cell(min(values))}-{_cell(max(values))})"


def _pct(part, whole):
    return f"{part}/{whole} ({part / whole * 100:.1f}%)" if whole else f"{part}/{whole}"


def report(out_dir):
    rows = trial_rows(out_dir)
    if not rows:
        print(f"no runs under {Path(out_dir) / 'runs'}")
        return
    done = [r for r in rows if r["done"]]

    print("## Trials\n")
    print("| trial | label | done | turns | new_screens | stuck | steps | areas | milestones | failed | "
          "edits | rewrites | max edits one entry | now filled | latency median s | completion median |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        cells = [r["name"], r["label"], r["done"], r["turns"], r["new_screens"], r["stuck"], r["steps"],
                 r["areas"], r["milestones"], r["failed"], r["edits"], r["rewrites"], r["max_edits_one_entry"],
                 f"{r['now_filled']}/{r['answers']}", r["latency_median"], r["completion_median"]]
        print("| " + " | ".join(_cell(c) for c in cells) + " |")

    print("\n## Arms (DONE trials only: median, min-max in parentheses)\n")
    print("| arm | trials | " + " | ".join(ARM_METRICS) + " | rewrites / edits | max edits one entry | "
          "now filled / answers | latency median s |")
    print("|---|---|" + "---|" * (len(ARM_METRICS) + 4))
    for label in sorted({r["label"] for r in done}, key=str):
        arm = [r for r in done if r["label"] == label]
        edits = sum(r["edits"] for r in arm)
        rewrites = sum(r["rewrites"] for r in arm)
        answers = sum(r["answers"] for r in arm)
        now_filled = sum(r["now_filled"] for r in arm)
        maxes = [r["max_edits_one_entry"] for r in arm]
        cells = [_arm_cell(arm, k) for k in ARM_METRICS]
        latency = _median(arm, "latency_median")
        print("| " + " | ".join([
            str(label), str(len(arm)), *cells,
            _pct(rewrites, edits) if edits else "-",
            str(max(maxes)) if maxes else "-",
            _pct(now_filled, answers) if answers else "-",
            _cell(latency),
        ]) + " |")

    off_rows = [r for r in done if r["label"] == "now-off"]
    on_rows = [r for r in done if r["label"] == "now-on"]
    result, reasons = verdict(off_rows, on_rows)
    print(f"\n## Verdict\n\nVerdict: {result.upper()}\n")
    for reason in reasons:
        print(f"- {reason}")

    unfinished = [r["name"] for r in rows if not r["done"]]
    print("\nWithout done file: " + (", ".join(unfinished) if unfinished else "none"))


def _write_trial(runs, name, label, trial, new_screens, stuck, done=True):
    folder = runs / name
    folder.mkdir(parents=True)
    (folder / "bench.json").write_text(json.dumps({"label": label, "trial": trial}))
    (folder / "progress.json").write_text(json.dumps({"totals": {"steps": 10}, "areas": [], "milestones": []}))
    events = [{"kind": "turn_start", "screen_new": True}] * new_screens
    events += [{"kind": "turn_start", "screen_new": False}] * 2
    events += [{"kind": "turn"}] * 6
    events += [{"kind": "stuck", "reason": "unchanged"}] * stuck
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    if done:
        (folder / "done").touch()


def _write_set(root, on_stuck, on_new_screens=(15, 17, 19, 21, 23)):
    runs = root / "runs"
    for n, new in enumerate([10, 12, 14, 16, 18]):
        _write_trial(runs, f"now-off-{n}", "now-off", n, new, stuck=1)
    for n, new in enumerate(on_new_screens):
        _write_trial(runs, f"now-on-{n}", "now-on", n, new, stuck=on_stuck)


def self_check():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        ops = [["edit p1: a"], ["edit p1: b"], [], [], [], ["edit p1: c"], ["edit p2: x", "edit p2: y"]]
        ops_file = tmp / "ops.jsonl"
        ops_file.write_text(
            "not json\n"
            + "".join(json.dumps({"kind": "turn", "notebook_ops": o}) + "\n" for o in ops)
            + json.dumps({"kind": "turn", "notebook_ops": None}) + "\n"
            + json.dumps({"kind": "turn_start"}) + "\n"
        )
        assert edit_stats(ops_file) == {"edits": 5, "rewrites": 1, "max_edits_one_entry": 3}, edit_stats(ops_file)
        assert edit_stats(tmp / "missing.jsonl") == {"edits": 0, "rewrites": 0, "max_edits_one_entry": 0}

        run = tmp / "hist-run" / "history"
        run.mkdir(parents=True)
        (run / "turns-20261112-00.jsonl").write_text(
            json.dumps({"answer": {"now": "  \n"}, "latency_s": 1.0, "completion_tokens": 100}) + "\n"
            + json.dumps({"answer": {"now": "A screen"}, "latency_s": 3.0, "completion_tokens": 200}) + "\n"
            + json.dumps({"answer": None, "latency_s": 2.0, "completion_tokens": 50}) + "\n"
            + '{"answer": {"now"'  # cut-off last line
        )
        with gzip.open(run / "turns-20261112-01.jsonl.gz", "wt") as f:
            f.write(json.dumps({"answer": {"now": "y"}, "latency_s": 4.0, "completion_tokens": 300}) + "\n"
                    + '{"answer": {"no')
        assert history_stats(tmp / "hist-run") == {
            "answers": 3, "now_filled": 2, "latency_median": 2.5, "completion_median": 150,
        }, history_stats(tmp / "hist-run")
        assert history_stats(tmp / "no-run") == {
            "answers": 0, "now_filled": 0, "latency_median": None, "completion_median": None,
        }

        pass_dir, fail_dir = tmp / "pass", tmp / "fail"
        _write_set(pass_dir, on_stuck=1)
        _write_trial(pass_dir / "runs", "now-on-5", "now-on", 5, 30, stuck=1, done=False)
        _write_set(fail_dir, on_stuck=5)

        def arms(out_dir):
            rows = [r for r in trial_rows(out_dir) if r["done"]]
            return ([r for r in rows if r["label"] == "now-off"], [r for r in rows if r["label"] == "now-on"])

        off, on = arms(pass_dir)
        assert len(off) == 5 and len(on) == 5, (len(off), len(on))
        result, reasons = verdict(off, on)
        assert result == "pass", reasons

        off, on = arms(fail_dir)
        result, reasons = verdict(off, on)
        assert result == "fail", reasons
        assert any(r.startswith("stuck:") and r.endswith("worse") for r in reasons), reasons

        off, on = arms(pass_dir)
        result, reasons = verdict(off, on[:4])
        assert result == "incomplete" and len(reasons) == 1, reasons

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report(pass_dir)
        text = out.getvalue()
        assert "Verdict: PASS" in text and "Without done file: now-on-5" in text, text
    print("ok")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report", help="print the markdown report for OUT_DIR")
    rep.add_argument("out_dir", type=Path)
    sub.add_parser("self-check", help="assert-based checks on synthetic data")
    args = parser.parse_args()
    if args.command == "report":
        report(args.out_dir)
    else:
        self_check()


if __name__ == "__main__":
    main()
