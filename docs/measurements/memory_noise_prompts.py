"""Measure the "memory bytes that changed" section of archived bot prompts.

For each run folder (history/ with turns-*.jsonl[.gz], run/), this counts how often the
section is absent, a plain list, or in flood-summary mode (too many changed bytes to list),
how many bytes it reports, and which memory addresses the bot used: read, named in a
notebook op, or quoted in its thoughts (thought mentions are limited to the platform's
valid RAM ranges). Output: one JSON file per run plus a short printed summary.

Rerun: uv run python docs/measurements/memory_noise_prompts.py --run <run_dir> [--run <run_dir> ...] --out <DIR>
"""

import argparse
import gzip
import json
import re
import statistics
from collections import Counter
from pathlib import Path

HEADER = "Memory bytes that changed since your last turn"
FLOOD_RE = re.compile(r"^(\d+) bytes changed, too many to list one by one\.$")
ADDR_RE = re.compile(r"^0x([0-9A-F]+): (\d+) → (\d+)$")
CAPPED_RE = re.compile(r"^… and (\d+) more$")
THOUGHT_RE = re.compile(r"(?<![0-9A-Za-z])(?:0x)?([0-9A-Fa-f]{4,7})(?![0-9A-Za-z])")

GENESIS_RANGES = [(0xFF0000, 0xFFFFFF)]
GB_RANGES = [(0xC000, 0xDFFF), (0xFF80, 0xFFFE)]


def parse_memory(user):
    """Return (kind, N, listed_addresses) for the memory section, or None if absent."""
    lines = user.split("\n")
    start = next((k for k, line in enumerate(lines) if line.startswith(HEADER)), None)
    if start is None:
        return None
    body = []
    for line in lines[start + 1:]:
        if not line.strip():
            break
        body.append(line)
    listed = [int(m.group(1), 16) for m in map(ADDR_RE.match, body) if m]
    capped = CAPPED_RE.match(body[-1]) if body else None
    if capped:
        return "capped", len(listed) + int(capped.group(1)), listed
    flood = FLOOD_RE.match(body[0]) if body else None
    if flood:
        return "flood", int(flood.group(1)), listed
    return "plain", len(listed), listed


def _selftest():
    flood_text = "\n".join([
        HEADER + " (old → new; bytes that change on their own are hidden):",
        "130 bytes changed, too many to list one by one.",
        "106 of them are in 7 blocks of 8 or more changed bytes close together; largest: 0xFFF7A0-0xFFF7BF (23)",
        "The other 24, by address:",
        "0xFFD002: 0 → 128",
        "0xFFF610: 0 → 52",
        "0xFFFFFC: 0 → 110",
        "",
        "Next paragraph 0xFFAAAA: 1 → 2 is not memory.",
    ])
    assert parse_memory(flood_text) == ("flood", 130, [0xFFD002, 0xFFF610, 0xFFFFFC])

    plain_text = "\n".join([
        "Some header",
        HEADER + " (old → new):",
        "0xFFD091: 130 → 128",
        "0xFFD092: 1 → 0",
    ])
    assert parse_memory(plain_text) == ("plain", 2, [0xFFD091, 0xFFD092])

    capped_text = "\n".join([
        HEADER + " (old → new):",
        "0xC001: 255 → 17",
        "0xC321: 0 → 114",
        "… and 942 more",
    ])
    assert parse_memory(capped_text) == ("capped", 944, [0xC001, 0xC321])

    assert parse_memory("no memory section here") is None
    empty_plain = HEADER + " (old → new):"
    assert parse_memory(empty_plain) == ("plain", 0, [])


def _load_history(run_dir):
    """Return (records sorted by t, bad line count)."""
    records, bad = [], 0
    files = sorted((run_dir / "history").glob("turns-*.jsonl.gz")) + sorted(
        (run_dir / "history").glob("turns-*.jsonl")
    )
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    bad += 1
    records.sort(key=lambda r: r.get("t", 0) if isinstance(r, dict) else 0)
    return records, bad


def _hex(value):
    try:
        return int(str(value).removeprefix("0x").removeprefix("0X"), 16)
    except ValueError:
        return None


def _median(values):
    return statistics.median(values) if values else None


def _p90(values):
    if not values:
        return None
    if len(values) < 2:
        return values[0]
    return statistics.quantiles(values, n=10)[8]


def analyse(run_dir):
    name = run_dir.name
    ranges = GENESIS_RANGES if "ps2" in name else GB_RANGES
    width = 6 if "ps2" in name else 4

    def in_range(v):
        return any(lo <= v <= hi for lo, hi in ranges)

    records, bad = _load_history(run_dir)
    sections = Counter()
    n_all, n_plain, n_flood, n_capped, listed_all = [], [], [], [], []
    reads, names, thoughts, listed_turns = Counter(), Counter(), Counter(), Counter()

    for rec in records:
        if not isinstance(rec, dict):
            continue
        parsed = parse_memory(rec.get("user") or "")
        if parsed is None:
            sections["none"] += 1
        else:
            kind, n, listed = parsed
            sections[kind] += 1
            {"plain": n_plain, "flood": n_flood, "capped": n_capped}[kind].append(n)
            n_all.append(n)
            listed_all.append(len(listed))
            for addr in set(listed):
                listed_turns[addr] += 1

        answer = rec.get("answer")
        if not isinstance(answer, dict):
            continue
        for item in answer.get("read") or []:
            if isinstance(item, dict):
                v = _hex(item.get("start"))
                if v is not None:
                    reads[v] += 1
        for op in answer.get("notebook") or []:
            if isinstance(op, dict) and op.get("op") == "name":
                v = _hex(op.get("address"))
                if v is not None:
                    names[v] += 1
        for m in THOUGHT_RE.finditer(answer.get("thought") or ""):
            v = int(m.group(1), 16)
            if in_range(v):
                thoughts[v] += 1

    total_seen = sections["plain"] + sections["flood"]
    total_all = total_seen + sections["capped"]
    usage = {}
    for v in set(reads) | set(names) | set(thoughts) | set(listed_turns):
        usage[v] = {
            "addr": f"0x{v:0{width}X}",
            "reads": reads[v],
            "names": names[v],
            "thought_mentions": thoughts[v],
            "turns_listed": listed_turns[v],
        }
    addresses = sorted(
        usage.values(),
        key=lambda a: (-(a["reads"] + a["names"] + a["thought_mentions"]), a["addr"]),
    )[:40]

    result = {
        "run": name,
        "records": len(records),
        "bad_lines": bad,
        "sections": {k: sections[k] for k in ("none", "plain", "flood", "capped")},
        "flood_share": (sections["flood"] / total_seen) if total_seen else None,
        "over_cap_share": ((sections["flood"] + sections["capped"]) / total_all) if total_all else None,
        "n_stats": {
            "median": _median(n_all),
            "p90": _p90(n_all),
            "max": max(n_all) if n_all else None,
        },
        "n_median_plain": _median(n_plain),
        "n_median_flood": _median(n_flood),
        "n_median_capped": _median(n_capped),
        "listed_median": _median(listed_all),
        "addresses": addresses,
    }
    return result


def _print_summary(res):
    s = res["sections"]
    ns = res["n_stats"]
    share = res["flood_share"]
    print(f"== {res['run']}")
    print(f"records {res['records']}, bad lines {res['bad_lines']}")
    print(f"sections: none {s['none']}, plain {s['plain']}, flood {s['flood']}, capped {s['capped']}")
    print(f"flood share (of prompts with a section): {share:.1%}" if share is not None else "flood share: n/a")
    cap = res["over_cap_share"]
    print(f"over-cap share (flood+capped of plain+flood+capped): {cap:.1%}" if cap is not None
          else "over-cap share: n/a")
    print(f"N over plain+flood+capped: median {ns['median']}, p90 {ns['p90']}, max {ns['max']}")
    print(f"N median plain {res['n_median_plain']}, flood {res['n_median_flood']}, "
          f"capped {res['n_median_capped']}; listed-lines median {res['listed_median']}")
    print("top addresses:")
    print(f"  {'addr':<10} {'reads':>6} {'names':>6} {'thought':>8} {'listed':>7}")
    for a in res["addresses"][:20]:
        print(f"  {a['addr']:<10} {a['reads']:>6} {a['names']:>6} "
              f"{a['thought_mentions']:>8} {a['turns_listed']:>7}")
    print()


def main():
    _selftest()
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--run", action="append", required=True, type=Path,
                        help="run folder containing history/ and run/ (repeatable)")
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for run_dir in args.run:
        res = analyse(run_dir)
        (args.out / f"{run_dir.name}.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        _print_summary(res)


if __name__ == "__main__":
    main()
