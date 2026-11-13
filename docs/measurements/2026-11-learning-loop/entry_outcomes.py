"""Entry outcomes: what followed the play turns that relied on each notebook entry, and what review turns did.

Part 1 (every run): a play turn "uses" an entry when the entry's id appears in the turn's thought, or
the thought shares a 4-word sequence with the entry text. Each use takes the outcome of the next record:
new (next screen never seen), other_seen (a different, already seen screen), same_changed (same screen,
pixels differ) or unchanged (same screen, pixels equal). Entries are keyed by id, as metrics.lifecycle does.

Part 2 (runs with review turns): the ops of each review turn, and the new-screen share and number of
distinct screens in the 20 play turns before and after each review turn, against 44 random play turns
(random.Random(1)).

Inputs per run R (under --scr): out/R.turns.jsonl, runs/R/events.jsonl, runs/R/progress.jsonl.
Helpers are imported from metrics.py (same folder); this script is run as a file, so that folder is on sys.path.
Run: uv run python docs/measurements/2026-11-learning-loop/entry_outcomes.py --scr SCR \
       --out-json SCR/out/entry_outcomes.json --out-md SCR/out/entry_outcomes.md
"""

from __future__ import annotations

import argparse
import bisect
import collections
import json
import random
import statistics
from pathlib import Path

import numpy as np

from metrics import (
    DROP_MARGIN_S,
    ID_RE,
    REMOVED_REASONS,
    derive,
    grams4,
    load_drops,
    load_position_samples,
    load_turns,
    op_type,
)
from pimlo.notebook import _topic_similarity

RUNS = [
    "pokemon-ornith-gemma-fre-20261111-161647",
    "ps2-press-outcomes-2h-be-20261111-041725",
    "pure-ornith-2h-bench-20261110-201030",
    "qwen3-8-flash-next-20261112-120814",
]
MIN_USES = 5  # fate and correlation
BARREN_USES = 10
LONG_LIFE = 300  # records alive without removal, for the "alive" fate group
SAME_TOPIC = 0.45
WINDOW = 20
BASELINE_N = 44
REVIEW_CATS = ["add", "edit", "vote_up", "vote_down", "forget", "merge", "goal", "other"]
OUTCOMES = ["new", "other_seen", "same_changed", "unchanged"]


def is_play(r: dict) -> bool:
    return r["error"] is None and not r["review"] and bool(r["presses"])


def outcome(recs: list[dict], idx: int) -> str | None:
    """Outcome of record idx, read from record idx + 1 (None when there is none or frame_px is missing)."""
    if idx + 1 >= len(recs):
        return None
    a, b = recs[idx], recs[idx + 1]
    if b["_fp_new"]:
        return "new"
    if b["_cluster"] != a["_cluster"]:
        return "other_seen"
    if a.get("frame_px") is None or b.get("frame_px") is None:
        return None
    return "same_changed" if a["frame_px"] != b["frame_px"] else "unchanged"


def used_entries(r: dict) -> list[dict]:
    nb = r["nb"]
    entries = nb.get("entries", []) if nb is not None else []
    thought = r["thought"] or ""
    ids = set(ID_RE.findall(thought))
    thought_grams = grams4(thought)
    out = []
    for e in entries:
        if e["id"] in ids or (thought_grams & grams4(e["text"])):
            out.append(e)
    return out


def entry_reasons(recs: list[dict], drops: list[tuple[float, list]]) -> dict[str, dict]:
    """Per-entry lifecycle, the same rules as metrics.lifecycle (which keeps no per-entry result)."""
    ents: dict[str, dict] = {}
    for idx, r in enumerate(recs):
        if r["nb"] is None:
            continue
        for e in r["nb"].get("entries", []):
            x = ents.get(e["id"])
            if x is None:
                ents[e["id"]] = {"id": e["id"], "kind": e["kind"], "first": idx, "last": idx}
            else:
                x["last"] = idx
    last_idx = len(recs) - 1
    for x in ents.values():
        x["lifetime"] = x["last"] - x["first"] + 1
        if x["last"] >= last_idx:
            x["reason"] = "present_at_end"
            continue
        ops = recs[x["last"]]["ops"]
        eid = x["id"]
        if any(o.get("op") == "forget" and o.get("id") == eid for o in ops):
            x["reason"] = "forgotten"
        elif any(o.get("op") == "vote" and o.get("id") == eid
                 and isinstance(o.get("delta"), (int, float)) and o["delta"] < 0 for o in ops):
            x["reason"] = "voted_out"
        elif any(o.get("op") == "merge" and eid in (o.get("ids") or [])[1:] for o in ops):
            x["reason"] = "merged"
        else:
            t0, t1 = recs[x["last"]]["t"], recs[x["last"] + 1]["t"]
            if any(eid in ids and t0 - DROP_MARGIN_S <= t <= t1 + DROP_MARGIN_S for t, ids in drops):
                x["reason"] = "dropped"
            else:
                x["reason"] = "other"
    return ents


def rank(values: list[float]) -> list[float]:
    """Average ranks (ties share the mean rank), as scipy.stats.rankdata does."""
    order = sorted(range(len(values)), key=lambda k: values[k])
    ranks = [0.0] * len(values)
    k = 0
    while k < len(order):
        j = k
        while j + 1 < len(order) and values[order[j + 1]] == values[order[k]]:
            j += 1
        for m in range(k, j + 1):
            ranks[order[m]] = (k + j) / 2 + 1
        k = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> tuple[float | None, str]:
    if len(xs) < 3:
        return None, "n<3"
    try:
        from scipy.stats import spearmanr

        return float(spearmanr(xs, ys)[0]), "scipy"
    except ImportError:
        pass
    rx, ry = np.array(rank(xs)), np.array(rank(ys))
    if rx.std() == 0 or ry.std() == 0:
        return None, "numpy (constant input)"
    return float(np.corrcoef(rx, ry)[0, 1]), "numpy"


def med(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def part1(recs: list[dict], drops: list[tuple[float, list]]) -> dict:
    tallies: dict[str, dict] = {}
    overall: collections.Counter = collections.Counter()
    for idx, r in enumerate(recs):
        if not is_play(r):
            continue
        out = outcome(recs, idx)
        key = out or "undefined"
        overall[key] += 1
        for e in used_entries(r):
            t = tallies.setdefault(e["id"], {"id": e["id"], "kind": e["kind"], "first_text": e["text"],
                                             "uses": 0, "outcomes": collections.Counter(), "votes": []})
            t["uses"] += 1
            t["outcomes"][key] += 1
            t["votes"].append(e["votes"])
    reasons = entry_reasons(recs, drops)
    defined = sum(overall[o] for o in OUTCOMES)
    total_uses = sum(t["uses"] for t in tallies.values())

    barren, fate_rows, corr_x, corr_y = [], [], [], []
    for t in tallies.values():
        n_def = t["uses"] - t["outcomes"]["undefined"]
        t["share"] = {o: (t["outcomes"][o] / n_def if n_def else None) for o in OUTCOMES}
        t["max_votes"] = max(t["votes"])
        t["reason"] = reasons[t["id"]]["reason"] if t["id"] in reasons else "not_in_nb"
        t["lifetime"] = reasons[t["id"]]["lifetime"] if t["id"] in reasons else None
        if t["uses"] >= BARREN_USES and t["outcomes"]["new"] == 0:
            barren.append(t)
        if t["uses"] >= MIN_USES and t["share"]["new"] is not None:
            corr_x.append(t["max_votes"])
            corr_y.append(t["share"]["new"])
    barren.sort(key=lambda t: (-t["uses"], t["id"]))

    groups = {"removed (voted_out, forgotten)": [], "alive (present_at_end or >=300 records, not removed)": [],
              "excluded (merged, dropped, other, <300 records)": []}
    for t in tallies.values():
        if t["uses"] < MIN_USES or t["share"]["new"] is None:
            continue
        if t["reason"] in REMOVED_REASONS:
            groups["removed (voted_out, forgotten)"].append(t)
        elif t["reason"] == "present_at_end" or (t["lifetime"] or 0) >= LONG_LIFE:
            groups["alive (present_at_end or >=300 records, not removed)"].append(t)
        else:
            groups["excluded (merged, dropped, other, <300 records)"].append(t)
    for name, ts in groups.items():
        fate_rows.append({
            "group": name, "count": len(ts),
            "median_share_new": med([t["share"]["new"] for t in ts]),
            "median_share_unchanged": med([t["share"]["unchanged"] for t in ts]),
            "median_uses": med([t["uses"] for t in ts]),
        })

    rho, method = spearman(corr_x, corr_y)
    entries_used = len(tallies)
    return {
        "play_turns": sum(overall.values()),
        "entries_used": entries_used,
        "total_uses": total_uses,
        "outcome_counts": {k: overall[k] for k in OUTCOMES + ["undefined"]},
        "outcome_shares": {k: (overall[k] / defined if defined else None) for k in OUTCOMES},
        "barren_count": len(barren),
        "barren": [{"id": t["id"], "kind": t["kind"], "uses": t["uses"], "outcomes": dict(t["outcomes"]),
                    "max_votes_while_barren": t["max_votes"], "ended": t["reason"],
                    "first_text": " ".join(t["first_text"].split())[:120]} for t in barren],
        "fate_vs_outcome": fate_rows,
        "votes_vs_new": {"entries": len(corr_x), "spearman": rho, "method": method},
        "entries": sorted(({k: v for k, v in t.items() if k != "votes"} | {"outcomes": dict(t["outcomes"])}
                           for t in tallies.values()), key=lambda t: -t["uses"]),
    }


def window(play: list[dict], play_i: list[int], rec_i: int) -> tuple[list[dict], list[dict]]:
    """The WINDOW play turns just before and just after record index rec_i (the record itself excluded)."""
    lo = bisect.bisect_left(play_i, rec_i)
    hi = bisect.bisect_right(play_i, rec_i)
    return play[max(0, lo - WINDOW):lo], play[hi:hi + WINDOW]


def window_stats(sub: list[dict]) -> dict:
    return {"n": len(sub),
            "new_share": (sum(bool(p["_fp_new"]) for p in sub) / len(sub)) if sub else None,
            "distinct": len({p["_cluster"] for p in sub})}


def part2(recs: list[dict]) -> dict | None:
    rv = [r for r in recs if r["review"]]
    if not rv:
        return None
    op_counts: collections.Counter = collections.Counter()
    for r in rv:
        for o in r["ops"]:
            cat = op_type(o)
            op_counts[cat if cat in REVIEW_CATS else "other"] += 1
    goal_turns = [r for r in rv if any(o.get("op") == "goal" for o in r["ops"])]
    new_topic = 0
    for r in goal_turns:
        new_goal = [o for o in r["ops"] if o.get("op") == "goal"][-1]["text"]
        shown = (r["nb"] or {}).get("goal") or ""
        if _topic_similarity(new_goal, shown) < SAME_TOPIC:
            new_topic += 1

    play = [r for r in recs if r["_play"]]
    play_i = [p["i"] for p in play]
    def stats_at(rec: dict) -> tuple[dict, dict]:
        before, after = window(play, play_i, rec["i"])
        return window_stats(before), window_stats(after)

    rev_stats = [stats_at(r) for r in rv]
    rng = random.Random(1)
    sample = rng.sample(play, BASELINE_N)
    base_stats = [stats_at(r) for r in sample]

    def means(pairs: list[tuple[dict, dict]]) -> dict:
        def m(side: int, key: str):
            vals = [p[side][key] for p in pairs if p[side][key] is not None]
            return statistics.fmean(vals) if vals else None
        return {"turns": len(pairs),
                "new_share_before": m(0, "new_share"), "new_share_after": m(1, "new_share"),
                "distinct_before": m(0, "distinct"), "distinct_after": m(1, "distinct"),
                "window_n_before": m(0, "n"), "window_n_after": m(1, "n")}

    return {
        "review_turns": len(rv),
        "review_with_error": sum(1 for r in rv if r["error"] is not None),
        "ops_total_by_type": {c: op_counts[c] for c in REVIEW_CATS},
        "ops_per_review_turn": {c: op_counts[c] / len(rv) for c in REVIEW_CATS},
        "ops_per_review_turn_all": sum(op_counts.values()) / len(rv),
        "goal_op_turns": len(goal_turns),
        "goal_op_share": len(goal_turns) / len(rv),
        "goal_new_topic_turns": new_topic,
        "goal_new_topic_share_of_goal_turns": new_topic / len(goal_turns) if goal_turns else None,
        "review_windows": means(rev_stats),
        "baseline_windows": means(base_stats),
        "baseline_seed": 1,
        "baseline_sample_i": sorted(r["i"] for r in sample),
    }


def fmt(v, digits: int = 3) -> str:
    if v is None:
        return "-"
    return f"{v:.{digits}f}" if isinstance(v, float) else str(v)


def md_run(run: str, p1: dict, p2: dict | None) -> list[str]:
    lines = [f"## {run}", "",
             f"### Part 1: entries and outcomes",
             f"- play turns: {p1['play_turns']}; entries ever used: {p1['entries_used']}; "
             f"(entry, turn) uses: {p1['total_uses']}",
             f"- outcome counts: {p1['outcome_counts']}",
             f"- outcome shares (of uses with a defined outcome): "
             + ", ".join(f"{k} {fmt(v)}" for k, v in p1["outcome_shares"].items()), "",
             f"### Barren entries (>= {BARREN_USES} uses, 0 new): {p1['barren_count']}", ""]
    if p1["barren"]:
        lines += ["| id | kind | uses | outcomes | max votes while barren | ended | first text (120) |",
                  "|---|---|---|---|---|---|---|"]
        for b in p1["barren"][:15]:
            text = b["first_text"].replace("|", "/")
            lines.append(f"| {b['id']} | {b['kind']} | {b['uses']} | {b['outcomes']} | "
                         f"{b['max_votes_while_barren']} | {b['ended']} | {text} |")
        if p1["barren_count"] > 15:
            lines.append(f"\n(showing 15 of {p1['barren_count']})")
    lines += ["", f"### Fate vs outcome (entries with >= {MIN_USES} uses)", "",
              "| group | count | median share new | median share unchanged | median uses |",
              "|---|---|---|---|---|"]
    for g in p1["fate_vs_outcome"]:
        lines.append(f"| {g['group']} | {g['count']} | {fmt(g['median_share_new'])} | "
                     f"{fmt(g['median_share_unchanged'])} | {fmt(g['median_uses'], 1)} |")
    vn = p1["votes_vs_new"]
    lines += ["", f"### Votes vs outcome: Spearman(max votes, share new) = {fmt(vn['spearman'])} "
                  f"over {vn['entries']} entries with >= {MIN_USES} uses ({vn['method']})", ""]
    if p2 is not None:
        rw, bw = p2["review_windows"], p2["baseline_windows"]
        lines += ["### Part 2: review turns", "",
                  f"- review turns: {p2['review_turns']} (with error: {p2['review_with_error']})",
                  f"- ops per review turn: " + ", ".join(f"{c} {fmt(v, 2)}" for c, v in p2["ops_per_review_turn"].items())
                  + f" (all {fmt(p2['ops_per_review_turn_all'], 2)})",
                  f"- ops total: {p2['ops_total_by_type']}",
                  f"- turns with a goal op: {p2['goal_op_turns']} ({fmt(p2['goal_op_share'])})",
                  f"- of those, new goal topic (similarity < {SAME_TOPIC} with the goal shown): "
                  f"{p2['goal_new_topic_turns']} ({fmt(p2['goal_new_topic_share_of_goal_turns'])})", "",
                  "| set | turns | new share before 20 | new share after 20 | distinct before | distinct after |",
                  "|---|---|---|---|---|---|",
                  f"| review turns | {rw['turns']} | {fmt(rw['new_share_before'])} | {fmt(rw['new_share_after'])} | "
                  f"{fmt(rw['distinct_before'], 2)} | {fmt(rw['distinct_after'], 2)} |",
                  f"| baseline (44 random play turns) | {bw['turns']} | {fmt(bw['new_share_before'])} | "
                  f"{fmt(bw['new_share_after'])} | {fmt(bw['distinct_before'], 2)} | {fmt(bw['distinct_after'], 2)} |",
                  ""]
    return lines


def _self_check() -> None:
    assert rank([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]
    assert abs(spearman([1, 2, 3, 4], [5, 7, 9, 11])[0] - 1.0) < 1e-9
    recs = [{"_fp_new": True, "_cluster": 1, "frame_px": "a"},
            {"_fp_new": True, "_cluster": 1, "frame_px": "a"},
            {"_fp_new": False, "_cluster": 2, "frame_px": "a"},
            {"_fp_new": False, "_cluster": 2, "frame_px": "b"},
            {"_fp_new": False, "_cluster": 2, "frame_px": "b"}]
    assert [outcome(recs, k) for k in range(5)] == ["new", "other_seen", "same_changed", "unchanged", None]


def main() -> None:
    ap = argparse.ArgumentParser(description="Entry outcomes and review-turn effects for pimlo runs.")
    ap.add_argument("--scr", required=True, type=Path, help="scratchpad with out/ and runs/")
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--out-md", required=True, type=Path)
    args = ap.parse_args()
    _self_check()

    report: dict = {"part1": {}, "part2": {}}
    md = ["# Entry outcomes", "",
          "Outcome of a use = the next record's screen: new, other_seen, same_changed, unchanged. "
          "Entries keyed by id (as metrics.lifecycle).", ""]
    for run in RUNS:
        recs = load_turns(args.scr, run)
        pos_times, pos_rows = load_position_samples(args.scr, run)
        derive(recs, pos_times, pos_rows)
        p1 = part1(recs, load_drops(args.scr, run))
        p2 = part2(recs)
        report["part1"][run] = p1
        report["part2"][run] = p2
        print(f"[{run}] entries used={p1['entries_used']} uses={p1['total_uses']} "
              f"barren={p1['barren_count']} rho={p1['votes_vs_new']['spearman']} "
              f"review={p2['review_turns'] if p2 else 0}")
        md.extend(md_run(run, p1, p2))

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, indent=1, default=str))
    args.out_md.write_text("\n".join(md) + "\n")
    print(f"wrote {args.out_json} and {args.out_md}")


if __name__ == "__main__":
    main()
