"""Scan history archives for turns whose notebook ops removed many entries at once.

Usage: uv run python docs/measurements/notebook_wipe_scan.py <history dir> [<history dir> ...] [--min N]

Works from the archived prompts alone (no replay, so it is faithful for runs made with older code): an op
removes an entry when it is a forget of a shown id, a -1 vote on an id shown with 1 vote, or a merge (each id
after the first). For each run it prints turns, how many turns showed the stuck line, removals on stuck and
other turns by model, and every turn that removed at least --min entries (default 5).
"""
import collections
import gzip
import json
import re
import sys
from pathlib import Path

ENTRY = re.compile(r"^([blp]\d+) \[(-?\d+)\]", re.M)
STUCK = "You seem stuck:"


def records(hist: Path):
    for f in sorted(hist.glob("turns-*.jsonl*")):
        with (gzip.open(f, "rt") if f.suffix == ".gz" else open(f)) as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def shown_entries(user: str) -> dict[str, int]:
    nb = user.split("Your recent turns", 1)[0]
    return {i: int(v) for i, v in ENTRY.findall(nb)}


def removals(ops, shown: dict[str, int]) -> int:
    n = 0
    for op in ops if isinstance(ops, list) else []:
        if not isinstance(op, dict):
            continue
        k, i = op.get("op"), op.get("id")
        if k == "forget" and i in shown:
            n += 1
            shown = {x: v for x, v in shown.items() if x != i}
        elif k == "vote" and i in shown and isinstance(op.get("delta"), int) and op["delta"] < 0:
            if shown[i] <= 1:
                n += 1
                shown = {x: v for x, v in shown.items() if x != i}
            else:
                shown = {**shown, i: shown[i] - 1}
        elif k == "merge" and isinstance(op.get("ids"), list):
            n += max(0, len([x for x in dict.fromkeys(op["ids"]) if x in shown]) - 1)
    return n


def main(argv):
    mn = int(argv[argv.index("--min") + 1]) if "--min" in argv else 5
    dirs = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--min")]
    for d in dirs:
        rs = [r for r in records(Path(d)) if isinstance(r.get("answer"), dict) and not r.get("error")]
        tally = collections.Counter()
        mass = []
        for n, r in enumerate(rs, 1):
            shown = shown_entries(r.get("user", ""))
            stuck = STUCK in r.get("user", "")
            model = "esc" if r.get("escalated") else "slow"
            k = removals(r["answer"].get("notebook"), shown)
            tally["turns"] += 1
            tally["stuck turns"] += stuck
            tally[f"removed {'stuck' if stuck else 'other'} {model}"] += k
            if k >= mn:
                mass.append((n, model, stuck, len(shown), k, sum(1 for v in shown.values() if v <= 1)))
        print(f"== {d}")
        print("  " + ", ".join(f"{k}: {v}" for k, v in sorted(tally.items())))
        print(f"  turns removing >= {mn} entries: {len(mass)}")
        for n, model, stuck, total, k, ones in mass:
            print(f"    turn {n} {model} stuck={stuck}: removed {k} of {total} shown ({ones} were at 1 vote)")


if __name__ == "__main__":
    main(sys.argv[1:])
