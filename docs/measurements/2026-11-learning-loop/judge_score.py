"""Tabulate judge replies per (run, model) and quartile.

Run from the repo root:
  uv run python docs/measurements/2026-11-learning-loop/judge_score.py \
      --cases $SCR/out/judge_cases.jsonl --log $SCR/out/judge_replies.jsonl \
      --out $SCR/out/judge_scores.json
"""

import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from judge_call import ENUMS  # the option lists live in one place: judge_call.py

QUARTILES = ["1", "2", "3", "4", "all"]


def read_case_meta(path):
    """id -> (run, model, quartile); images are parsed and dropped line by line."""
    meta = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            case = json.loads(line)
            meta[case["id"]] = (case["run"], case["model"], str(case["q"]))
    return meta


def read_replies(path, meta):
    """Latest ok reply per case id that is in the cases file."""
    latest, unmatched, duplicates, not_ok = {}, 0, 0, 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("ok") is not True:
                not_ok += 1
                continue
            if entry["id"] not in meta:
                unmatched += 1
                continue
            if entry["id"] in latest:
                duplicates += 1
            latest[entry["id"]] = entry["reply"]
    return latest, {"unmatched_ok": unmatched, "duplicate_ok": duplicates, "not_ok_lines": not_ok}


def tally(latest, meta):
    """(run, model) -> quartile -> {"n": int, field: Counter}."""
    groups = {}
    for case_id, reply in latest.items():
        run, model, q = meta[case_id]
        for qkey in (q, "all"):
            bucket = groups.setdefault((run, model), {}).setdefault(qkey, {"n": 0})
            bucket["n"] += 1
            for name, _ in ENUMS:
                bucket.setdefault(name, Counter())[reply[name]] += 1
    return groups


def share(num, den):
    return [num, den]


def shares(bucket):
    """The per-group rates the owner asked for, as [numerator, denominator] pairs."""
    n = bucket["n"]
    rn = bucket.get("relevant_note", Counter())
    rel = rn["yes"]
    use = bucket.get("relevant_note_use", Counter())
    rtrue = bucket.get("relevant_note_true", Counter())
    nt = bucket.get("notes_true", Counter())
    ct = bucket.get("checks_last_turn", Counter())
    return {
        "perception_wrong": share(bucket.get("perception", Counter())["wrong"], n),
        "expect_held_no": share(bucket.get("expect_held", Counter())["no"], n),
        "repeats_failed_plan_yes": share(bucket.get("repeats_failed_plan", Counter())["yes"], n),
        "relevant_note_use_against_or_ignored": share(use["against"] + use["ignored"], rel),
        "relevant_note_true_false": share(rtrue["false"], rel),
        "notes_true_some_false": share(nt["some_false"], nt["all_true"] + nt["some_false"]),
        "checks_last_turn_yes": share(ct["yes"], ct["yes"] + ct["no"]),
    }


SHARE_LABELS = {
    "perception_wrong": "perception == wrong (of all)",
    "expect_held_no": "expect_held == no (of all)",
    "repeats_failed_plan_yes": "repeats_failed_plan == yes (of all)",
    "relevant_note_use_against_or_ignored": "relevant_note_use against|ignored (of relevant_note yes)",
    "relevant_note_true_false": "relevant_note_true == false (of relevant_note yes)",
    "notes_true_some_false": "notes_true == some_false (of all_true|some_false)",
    "checks_last_turn_yes": "checks_last_turn == yes (of yes|no)",
}


def fmt_share(pair):
    num, den = pair
    if den == 0:
        return "-"
    return f"{num}/{den} ({100 * num / den:.0f}%)"


def print_field_tables(groups, labels):
    for name, options in ENUMS:
        cols = options + ["other"]
        print(f"\n== {name}")
        header = f"{'group':<8}{'q':<5}{'n':>5}  " + "  ".join(f"{c:>12}" for c in cols)
        print(header)
        for gkey in groups:
            for qkey in QUARTILES:
                bucket = groups[gkey].get(qkey)
                if not bucket:
                    continue
                counts = bucket.get(name, Counter())
                known = [counts[o] for o in options]
                other = bucket["n"] - sum(known)
                row = [str(v) for v in known] + [str(other)]
                print(f"{labels[gkey]:<8}{qkey:<5}{bucket['n']:>5}  "
                      + "  ".join(f"{v:>12}" for v in row))


def print_shares(groups, labels, all_shares):
    for gkey in groups:
        print(f"\n== {labels[gkey]} = {gkey[0]} / {gkey[1]}  (q1 vs q4)")
        print(f"{'metric':<52}{'q1':>20}{'q4':>20}")
        for metric, text in SHARE_LABELS.items():
            s1 = all_shares[gkey].get("1", {}).get(metric, [0, 0])
            s4 = all_shares[gkey].get("4", {}).get(metric, [0, 0])
            print(f"{text:<52}{fmt_share(s1):>20}{fmt_share(s4):>20}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    meta = read_case_meta(args.cases)
    latest, stats = read_replies(args.log, meta)
    groups = tally(latest, meta)
    labels = {gkey: f"G{i}" for i, gkey in enumerate(groups, start=1)}

    all_shares = {}
    out_groups = {}
    for gkey, quartiles in groups.items():
        key = f"{gkey[0]} | {gkey[1]}"
        all_shares[gkey] = {q: shares(b) for q, b in quartiles.items()}
        out_groups[key] = {
            q: {"n": b["n"], **{name: dict(b.get(name, Counter())) for name, _ in ENUMS}}
            for q, b in quartiles.items()
        }
        out_groups[key]["shares"] = {q: all_shares[gkey][q] for q in quartiles}
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"stats": stats, "groups": out_groups}, fh, indent=2, ensure_ascii=False)

    print(f"replies scored {len(latest)} of {len(meta)} cases; {stats}")
    for gkey, label in labels.items():
        print(f"{label} = {gkey[0]} / {gkey[1]}")
    print_field_tables(groups, labels)
    print_shares(groups, labels, all_shares)
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
