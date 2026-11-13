"""Learning-loop metrics for pimlo runs: screen novelty, dead repeats, goal and notebook dynamics.

Inputs per run R (under --scr):
  out/R.turns.jsonl      one JSON turn record per line (see the field list in the report)
  runs/R/events.jsonl    events; only notebook_drop is read
  runs/R/progress.jsonl  samples; state.map_id/x/y give positions (Pokemon runs only)
  runs/R/progress.json   milestones

Outputs --out-json (everything) and --out-md (tables per group, lifecycle, milestones).
Run: uv run python docs/measurements/2026-11-learning-loop/metrics.py --scr SCR \
       --out-json SCR/out/metrics.json --out-md SCR/out/metrics.md
"""

from __future__ import annotations

import argparse
import bisect
import collections
import json
import re
import statistics
from pathlib import Path

import numpy as np

from pimlo.notebook import _topic_similarity
from pimlo.screens import nearest

RUNS = [
    "qwen3-8-flash-next-20261112-120814",
    "qwen3-8-flash-next-press-20261112-163457",
    "pokemon-ornith-gemma-fre-20261111-161647",
    "ps2-press-outcomes-2h-be-20261111-041725",
    "pure-ornith-2h-bench-20261110-201030",
]
N_BINS = 10
MIN_GROUP_PLAY = 300  # a model gets its own group with at least this many play turns
SAME_TOPIC = 0.45  # pimlo.notebook TOPIC threshold for "same topic"
REPEAT_THOUGHT = 0.8  # M10 threshold against the previous 20 play turns
REPEAT_WINDOW = 20
DROP_MARGIN_S = 5.0
ID_RE = re.compile(r"\b[blp]\d+\b")
TOKEN_RE = re.compile(r"[a-z0-9']+")
OP_TYPES = ["add", "edit", "vote_up", "vote_down", "forget", "merge", "goal", "routine", "name", "fast", "other"]
REMOVED_REASONS = ("forgotten", "voted_out")


def load_turns(scr: Path, run: str) -> list[dict]:
    path = scr / "out" / f"{run}.turns.jsonl"
    recs = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    recs.sort(key=lambda r: r["i"])
    return recs


def load_position_samples(scr: Path, run: str) -> tuple[list[float], list[tuple]]:
    """Sorted times and (map_id, x, y) of progress samples whose state has a position."""
    path = scr / "runs" / run / "progress.jsonl"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            s = d.get("state") or {}
            if "map_id" in s and "x" in s and "y" in s:
                rows.append((d["t"], (s["map_id"], s["x"], s["y"])))
    rows.sort(key=lambda row: row[0])
    return [t for t, _ in rows], [p for _, p in rows]


def load_drops(scr: Path, run: str) -> list[tuple[float, list]]:
    path = scr / "runs" / run / "events.jsonl"
    drops = []
    for line in path.read_text().splitlines():
        if '"notebook_drop"' in line:
            e = json.loads(line)
            if e.get("kind") == "notebook_drop":
                drops.append((e["t"], e.get("ids") or []))
    return drops


def op_type(o: dict) -> str:
    kind = o.get("op")
    if kind == "vote":
        delta = o.get("delta")
        if isinstance(delta, (int, float)) and delta > 0:
            return "vote_up"
        if isinstance(delta, (int, float)) and delta < 0:
            return "vote_down"
        return "other"
    return kind if kind in OP_TYPES else "other"


def grams4(text: str) -> set:
    toks = TOKEN_RE.findall((text or "").lower())
    return {tuple(toks[i:i + 4]) for i in range(len(toks) - 3)}


def derive(recs: list[dict], pos_times: list[float], pos_rows: list[tuple]) -> None:
    """Per-record derived values, whole run in i order (all models)."""
    keys: list[int] = []
    for idx, r in enumerate(recs):
        fp = int(r["fp"], 16)
        k = nearest(keys, fp)
        if k is None:
            keys.append(fp)
            r["_cluster"], r["_fp_new"] = fp, True
        else:
            r["_cluster"], r["_fp_new"] = k, False
        nxt = recs[idx + 1] if idx + 1 < len(recs) else None
        if nxt is None or r.get("frame_px") is None or nxt.get("frame_px") is None:
            r["_changed"] = None
        else:
            r["_changed"] = nxt["frame_px"] != r["frame_px"]
        presses = [str(p) for p in r["presses"]]
        r["_press_key"] = tuple(presses)
        r["_plan_key"] = tuple(sorted({p.split(" x")[0] for p in presses}))
        j = bisect.bisect_right(pos_times, r["t"]) - 1
        r["_pos"] = pos_rows[j] if j >= 0 else None
        r["_play"] = r["error"] is None and not r["review"] and bool(r["presses"])
        r["_streak"] = 1
        if idx and recs[idx - 1]["_cluster"] == r["_cluster"]:
            r["_streak"] = recs[idx - 1]["_streak"] + 1
    # Play-turn repeat statistics (earlier play turns only, any model).
    tries: dict = collections.defaultdict(list)  # (cluster, press_key) -> [(i, changed)]
    plan_tries: dict = collections.defaultdict(list)
    for r in recs:
        r["_dead"] = r["_dead_plan"] = r["_tried"] = r["_all_false"] = False
        r["_example"] = None
        if not r["_play"]:
            continue
        hist = tries[(r["_cluster"], r["_press_key"])]
        hist_plan = plan_tries[(r["_cluster"], r["_plan_key"])]
        r["_tried"] = bool(hist)
        r["_all_false"] = bool(hist) and all(c is False for _, c in hist)
        r["_dead"] = any(c is False for _, c in hist) and not any(c is True for _, c in hist)
        r["_dead_plan"] = any(c is False for _, c in hist_plan) and not any(c is True for _, c in hist_plan)
        if r["_dead"]:
            r["_example"] = {"i": r["i"], "cluster": r["_cluster"], "presses": r["presses"],
                             "earlier": [(i, c) for i, c in hist if c is False or c is True]}
        hist.append((r["i"], r["_changed"]))
        hist_plan.append((r["i"], r["_changed"]))
    # Goal changes (previous record) and goal-topic spans (previous non-null goal).
    for idx, r in enumerate(recs):
        goal = r["nb"]["goal"] if r["nb"] is not None else None
        prev = recs[idx - 1]["nb"] if idx else None
        prev_goal = prev["goal"] if prev is not None else None
        r["_goal_change"] = goal is not None and prev_goal is not None and goal != prev_goal
        r["_topic_change"] = r["_goal_change"] and _topic_similarity(prev_goal, goal) < SAME_TOPIC
        r["_span_start"], r["_span_len"] = False, None
    starts, last_goal = [], None
    for idx, r in enumerate(recs):
        goal = r["nb"]["goal"] if r["nb"] is not None else None
        if goal is None:
            continue
        if last_goal is None or _topic_similarity(last_goal, goal) < SAME_TOPIC:
            starts.append(idx)
        last_goal = goal
    for k, idx in enumerate(starts):
        recs[idx]["_span_start"] = True
        if k + 1 < len(starts):  # the final, still-open span is censored and left out
            recs[idx]["_span_len"] = starts[k + 1] - idx


def summarize(sub: list[dict], rep: list[bool], spans: list[int], cum_maps: int | None,
              has_pos: bool) -> dict:
    n = len(sub)
    if n == 0:
        return {"n": 0}

    def per100(count: int) -> float:
        return 100.0 * count / n

    def share(flags) -> float:
        flags = list(flags)
        return sum(bool(f) for f in flags) / len(flags) if flags else None

    ops = collections.Counter(op_type(o) for r in sub for o in r["ops"])
    nbs = [r["nb"] for r in sub if r["nb"] is not None]
    ents = [e for nb in nbs for e in nb.get("entries", [])]
    votes = [e["votes"] for e in ents]
    id_hits, gram_hits = [], []
    for r in sub:
        nb = r["nb"]
        entries = nb.get("entries", []) if nb is not None else []
        ids = {e["id"] for e in entries}
        id_hits.append(any(m in ids for m in ID_RE.findall(r["thought"] or "")))
        entry_grams = set().union(*(grams4(e["text"]) for e in entries)) if entries else set()
        gram_hits.append(bool(grams4(r["thought"]) & entry_grams))
    tried = [r for r in sub if r["_tried"]]
    positions = [r["_pos"] for r in sub if r["_pos"] is not None]
    out = {
        "n": n,
        "new_screen": share(r["_fp_new"] for r in sub),
        "dead_repeat": share(r["_dead"] for r in sub),
        "dead_repeat_plan": share(r["_dead_plan"] for r in sub),
        "tried_before": len(tried),
        "tried_all_false": share(r["_all_false"] for r in tried) if tried else None,
        "streak_mean": statistics.fmean(r["_streak"] for r in sub),
        "streak_max": max(r["_streak"] for r in sub),
        "goal_changes_per100": per100(sum(r["_goal_change"] for r in sub)),
        "topic_changes_per100": per100(sum(r["_topic_change"] for r in sub)),
        "span_count": len(spans),
        "span_median_len": statistics.median(spans) if spans else None,
        "ops_per100": {t: per100(ops[t]) for t in OP_TYPES},
        "any_op": share(bool(r["ops"]) for r in sub),
        "notebook_turns": len(nbs),
        "entries_mean": statistics.fmean(len(nb.get("entries", [])) for nb in nbs) if nbs else None,
        "votes_mean": statistics.fmean(votes) if votes else None,
        "share_votes_le1": share(v <= 1 for v in votes) if votes else None,
        "share_votes_ge5": share(v >= 5 for v in votes) if votes else None,
        "id_share": share(id_hits),
        "gram4_share": share(gram_hits),
        "expect_share": share(bool((r["expect"] or "").strip()) for r in sub),
        "stuck_per100": per100(sum(bool(r["stuck"]) for r in sub)),
        "escalated_per100": per100(sum(bool(r["escalated"]) for r in sub)),
        "thought_repeat": share(rep),
        "distinct_pos": len(set(positions)) if has_pos else None,
        "distinct_maps": len({p[0] for p in positions}) if has_pos else None,
        "cum_maps": cum_maps if has_pos else None,
        "problems_per100": per100(sum(len(r["problems"] or []) for r in sub)),
    }
    return out


def process_group(run: str, recs: list[dict], play: list[dict], model: str | None,
                  has_pos: bool) -> dict:
    gp = [r for r in play if model is None or r["model"] == model]
    n = len(gp)
    gi = [r["i"] for r in gp]
    rep = [False] * n
    for k in range(n):
        thought = gp[k]["thought"] or ""
        for q in range(max(0, k - REPEAT_WINDOW), k):
            if _topic_similarity(thought, gp[q]["thought"] or "") >= REPEAT_THOUGHT:
                rep[k] = True
                break
    bins = np.array_split(np.arange(n), N_BINS)
    dec_of_pos = np.zeros(n, dtype=int)
    for d, b in enumerate(bins):
        dec_of_pos[b] = d
    span_lens: dict[int, list[int]] = {d: [] for d in range(N_BINS)}
    for r in recs:
        if not r["_span_start"] or r["_span_len"] is None or (model and r["model"] != model):
            continue
        p = bisect.bisect_left(gi, r["i"])
        if p < n:
            span_lens[int(dec_of_pos[p])].append(r["_span_len"])
    seen_maps: set = set()
    cum_end = []  # distinct maps up to the end of each decile
    for d, b in enumerate(bins):
        for k in b:
            if gp[k]["_pos"] is not None:
                seen_maps.add(gp[k]["_pos"][0])
        cum_end.append(len(seen_maps))

    def sub_for(idxs):
        return [gp[k] for k in idxs], [rep[k] for k in idxs]

    res = {"n_play": n, "deciles": [], "early": None, "late": None}
    for d in range(N_BINS):
        sub, flags = sub_for(bins[d])
        res["deciles"].append(summarize(sub, flags, span_lens[d], cum_end[d], has_pos))
    early_idx = np.concatenate([bins[0], bins[1]]).astype(int)
    late_idx = np.concatenate([bins[8], bins[9]]).astype(int)
    sub, flags = sub_for(early_idx)
    res["early"] = summarize(sub, flags, span_lens[0] + span_lens[1], cum_end[1], has_pos)
    sub, flags = sub_for(late_idx)
    res["late"] = summarize(sub, flags, span_lens[8] + span_lens[9], cum_end[9], has_pos)
    return res


def lifecycle(recs: list[dict], drops: list[tuple[float, list]]) -> dict:
    ents: dict = {}
    reappeared = 0
    prev_nb = None
    for idx, r in enumerate(recs):
        nb = r["nb"]
        if nb is None:
            continue
        for e in nb.get("entries", []):
            eid = e["id"]
            x = ents.get(eid)
            if x is None:
                ents[eid] = {"id": eid, "kind": e["kind"], "first": idx, "last": idx,
                             "votes_first": e["votes"], "votes_max": e["votes"],
                             "text_first": e["text"], "text_last": e["text"]}
            else:
                if x["last"] != prev_nb:
                    reappeared += 1  # id absent from the previous notebook, then back: id reuse or re-add
                x["last"] = idx
                x["votes_max"] = max(x["votes_max"], e["votes"])
                x["text_last"] = e["text"]
        prev_nb = idx
    last_idx = len(recs) - 1
    for x in ents.values():
        x["lifetime"] = x["last"] - x["first"] + 1
        x["ever_confirmed"] = x["votes_max"] > x["votes_first"]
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
    reasons = collections.Counter(x["reason"] for x in ents.values())
    kinds = {}
    for kind in sorted({x["kind"] for x in ents.values()}):
        xs = [x for x in ents.values() if x["kind"] == kind]
        kinds[kind] = {
            "entries": len(xs),
            "median_lifetime": statistics.median(x["lifetime"] for x in xs),
            "share_ever_confirmed": sum(x["ever_confirmed"] for x in xs) / len(xs),
        }
    removed = [x for x in ents.values() if x["reason"] in REMOVED_REASONS]
    re_added = []
    for e in sorted(ents.values(), key=lambda x: x["first"]):
        for rm in removed:
            if rm is e or rm["kind"] != e["kind"] or rm["last"] >= e["first"]:
                continue
            if _topic_similarity(e["text_first"], rm["text_last"]) >= SAME_TOPIC:
                re_added.append({"id": e["id"], "kind": e["kind"], "text_first": e["text_first"],
                                 "removed_id": rm["id"], "removed_reason": rm["reason"],
                                 "removed_text": rm["text_last"], "gap_records": e["first"] - rm["last"]})
                break
    return {"entries": len(ents), "reasons": dict(reasons), "kinds": kinds,
            "re_added_count": len(re_added), "re_added_examples": re_added[:10],
            "reappeared_ids": reappeared}


def problem_prefixes(recs: list[dict]) -> list[tuple[str, int]]:
    c = collections.Counter()
    for r in recs:
        for p in r["problems"] or []:
            c[" ".join(str(p).split()[:6])] += 1
    return c.most_common(15)


def _self_check() -> None:
    assert op_type({"op": "vote", "id": "b1", "delta": 2}) == "vote_up"
    assert op_type({"op": "vote", "id": "b1", "delta": -1}) == "vote_down"
    assert op_type({"op": "clear_fast"}) == "other"
    assert op_type({"op": "merge", "ids": ["b1", "b2"]}) == "merge"
    assert grams4("Press the A button now") == {("press", "the", "a", "button"), ("the", "a", "button", "now")}


def _fmt(v, digits: int = 3) -> str:
    if v is None:
        return "-"
    return f"{v:.{digits}f}" if isinstance(v, float) else str(v)


def render_group(title: str, res: dict, pokemon: bool) -> list[str]:
    head = ["| bin | n | M1 new | M2 dead | M2b dead plan | M2c tried all-false | M3 streak mean |"
            " M4 goal/100 | M4 topic/100 | M4 span med | M5 any-op | M5 vote_up/100 | M5 vote_down/100 |"
            " M6 entries | M6 share<=1 | M7 id | M7 4-gram | M8 expect | M9 stuck/100 | M10 repeat |"
            " M11 maps | M11 cum maps | M12 problems/100 |",
            "|" + "---|" * 23]
    rows = [(str(d + 1), res["deciles"][d]) for d in range(N_BINS)] + [("early", res["early"]),
                                                                        ("late", res["late"])]
    lines = [f"### {title} (play turns: {res['n_play']})", ""] + head
    for label, s in rows:
        if s["n"] == 0:
            lines.append(f"| {label} | 0 |" + " - |" * 21)
            continue
        cells = [_fmt(s["n"], 0), _fmt(s["new_screen"]), _fmt(s["dead_repeat"]),
                 _fmt(s["dead_repeat_plan"]), _fmt(s["tried_all_false"]),
                 _fmt(s["streak_mean"], 2), _fmt(s["goal_changes_per100"], 2),
                 _fmt(s["topic_changes_per100"], 2), _fmt(s["span_median_len"], 1),
                 _fmt(s["any_op"]), _fmt(s["ops_per100"]["vote_up"], 2),
                 _fmt(s["ops_per100"]["vote_down"], 2), _fmt(s["entries_mean"], 2),
                 _fmt(s["share_votes_le1"]), _fmt(s["id_share"]), _fmt(s["gram4_share"]),
                 _fmt(s["expect_share"]), _fmt(s["stuck_per100"], 2), _fmt(s["thought_repeat"]),
                 _fmt(s["distinct_maps"], 0) if pokemon else "-",
                 _fmt(s["cum_maps"], 0) if pokemon else "-", _fmt(s["problems_per100"], 2)]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return lines + [""]


def main() -> None:
    ap = argparse.ArgumentParser(description="Learning-loop metrics for pimlo runs.")
    ap.add_argument("--scr", required=True, type=Path, help="scratchpad with out/ and runs/")
    ap.add_argument("--out-json", required=True, type=Path)
    ap.add_argument("--out-md", required=True, type=Path)
    args = ap.parse_args()
    _self_check()

    report: dict = {"groups": {}, "lifecycle": {}, "milestones": {}, "problem_prefixes": {}, "sanity": {}}
    md: list[str] = ["# Learning-loop metrics", "",
                     "Shares are fractions (0-1); `per100` columns are counts per 100 play turns.", ""]
    for run in RUNS:
        recs = load_turns(args.scr, run)
        pos_times, pos_rows = load_position_samples(args.scr, run)
        derive(recs, pos_times, pos_rows)
        has_pos = bool(pos_rows)
        play = [r for r in recs if r["_play"]]
        pokemon = has_pos

        fps = {r["fp"] for r in recs}
        clusters = {r["_cluster"] for r in recs}
        changed = [r["_changed"] for r in recs if r["_changed"] is not None]
        examples = [r["_example"] for r in play if r["_example"] is not None][:3]
        report["sanity"][run] = {
            "records": len(recs), "distinct_fp": len(fps), "distinct_clusters": len(clusters),
            "changed_true_share": sum(changed) / len(changed) if changed else None,
            "dead_repeat_examples": examples,
        }
        print(f"[{run}] records={len(recs)} distinct_fp={len(fps)} distinct_clusters={len(clusters)} "
              f"changed_true={sum(changed)}/{len(changed)}")
        for ex in examples:
            print(f"  dead i={ex['i']} cluster={ex['cluster']:016x} presses={ex['presses']} "
                  f"earlier={ex['earlier']}")

        models = collections.Counter(r["model"] for r in play)
        groups = [m for m, c in sorted(models.items()) if c >= MIN_GROUP_PLAY] + [None]
        md.append(f"## {run}")
        md.append("")
        for model in groups:
            label = model or "all"
            key = f"{run}|{label}"
            res = process_group(run, recs, play, model, has_pos)
            report["groups"][key] = res
            md.extend(render_group(f"{run} / {label}", res, pokemon))

        report["lifecycle"][run] = lifecycle(recs, load_drops(args.scr, run))
        report["problem_prefixes"][run] = problem_prefixes(recs)
        prog = json.loads((args.scr / "runs" / run / "progress.json").read_text())
        report["milestones"][run] = [
            {"id": m["id"], "label": m["label"], "turns": (m.get("reached") or {}).get("turns")}
            for m in prog.get("milestones", [])]

    md.append("## Notebook lifecycle (whole run, all records)")
    md.append("")
    for run, lc in report["lifecycle"].items():
        md.append(f"### {run}")
        md.append(f"- entries: {lc['entries']}; removal reasons: {lc['reasons']}; "
                  f"re-added: {lc['re_added_count']}; reappearing ids: {lc['reappeared_ids']}")
        md.append("")
        md.append("| kind | entries | median lifetime (records) | share ever confirmed |")
        md.append("|---|---|---|---|")
        for kind, k in lc["kinds"].items():
            md.append(f"| {kind} | {k['entries']} | {k['median_lifetime']} | {k['share_ever_confirmed']:.3f} |")
        md.append("")
        for ex in lc["re_added_examples"]:
            md.append(f"- re-added {ex['id']} ({ex['kind']}, gap {ex['gap_records']} records): "
                      f"\"{ex['text_first'][:120]}\" vs removed {ex['removed_id']} "
                      f"({ex['removed_reason']}): \"{ex['removed_text'][:120]}\"")
        md.append("")
    md.append("## Milestones")
    md.append("")
    for run, ms in report["milestones"].items():
        md.append(f"### {run}")
        md.extend(f"- {m['id']} ({m['label']}): turns {m['turns']}" for m in ms)
        md.append("")
    md.append("## Problem-line prefixes (top 15, first 6 words)")
    md.append("")
    for run, items in report["problem_prefixes"].items():
        md.append(f"### {run}")
        md.extend(f"- {count}x {prefix}" for prefix, count in items)
        md.append("")

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, indent=1, default=str))
    args.out_md.write_text("\n".join(md) + "\n")
    print(f"wrote {args.out_json} and {args.out_md}")


if __name__ == "__main__":
    main()
