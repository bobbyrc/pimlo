"""Replay recorded pimlo turns with two prompt additions and score the replies (learning-aids measurement).

Test U ("uses"): the reply lists the notebook entry ids its plan relies on in "uses".
Test O ("outcome"): the reply says which of four outcomes its presses lead to ("expect_outcome").

Subcommands (run from the repo root with uv):

  selftest
      Assert-based checks of both scorers on hand-made log rows. Sends nothing.

  build --scr SCR --out FILE
      Writes the U and O cases. SCR is the learning-loop scratchpad (hist/<run>/, out/<run>.turns.jsonl).

  score-uses --cases FILE --log FILE --out FILE
  score-outcome --cases FILE --log FILE --out FILE
      Read the log the sender wrote. Print a summary and write it as JSON.

  The sender is replay.py's call subcommand (the only one that sends requests). Dry run, sends nothing:
      uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases FILE --log FILE \
          --model google/gemma-4-26b-a4b-qat --dry-run [--only-prefix U:|O:]

Full rerun, from the repo root, with OLD = the learning-loop scratchpad and MY = this one:
  uv run python docs/measurements/2026-11-learning-aids/ud_replay.py selftest
  uv run python docs/measurements/2026-11-learning-aids/ud_replay.py build --scr $OLD --out $MY/ud_cases.jsonl
  uv run python docs/measurements/2026-11-learning-aids/ud_replay.py score-uses --cases $MY/ud_cases.jsonl \
      --log $MY/ud_log.jsonl --out $MY/ud_uses.json
  uv run python docs/measurements/2026-11-learning-aids/ud_replay.py score-outcome --cases $MY/ud_cases.jsonl \
      --log $MY/ud_log.jsonl --out $MY/ud_outcome.json
"""

from __future__ import annotations

import argparse
import base64
import copy
import difflib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026-11-learning-loop"))  # replay, entry_outcomes, metrics live there

import entry_outcomes as eo  # noqa: E402
import metrics  # noqa: E402
import replay as rp  # noqa: E402
from pimlo import slow_brain  # noqa: E402

REPLY_ANCHOR = '"expect" (one short sentence: what you expect the screen to show after your presses), '
VOTE_HEAD = '{"op": "vote"'
EVIDENCE_HEAD = 'Judge a turn by your "expect"'
USES_TEXT = ('In "uses" list the ids of the notebook entries your plan this turn relies on, for example ["b3", "l2"], '
             'or [] when it relies on none. The harness keeps the votes from what the screen did next: an entry named '
             'in "uses" on a turn that led to a screen you had never seen gains 2 votes; it loses 1 vote for every 5 '
             'turns that name it without one since its last gain. An entry at 0 votes is deleted. Vote operations are '
             'not used.')
USES_REPLY = '"uses" (the ids of the notebook entries your plan relies on, [] for none), '
OUTCOME_TEXT = ('In "expect_outcome" say which of four things your presses will lead to, as the harness measures it '
                'from the screen at the start of your next turn: "unchanged" (exactly the same picture), "changed" '
                '(the same screen with something different), "seen" (a different screen you have seen before), or '
                '"new" (a screen you have never seen).')
OUTCOME_REPLY = '"expect_outcome" (one of "unchanged", "changed", "seen", "new"), '
OUTCOME_ENUM = ["unchanged", "changed", "seen", "new"]
MAP = {"unchanged": "unchanged", "same_changed": "changed", "other_seen": "seen", "new": "new"}
PICKS = 10  # turns picked per run
PASS_USES = 0.90  # named_existing / ok
PASS_FILLED = 0.95  # filled / ok
PASS_MARGIN = 15.0  # accuracy minus baseline, in points


# ---------- build ----------

def eligible_system(system: str) -> bool:
    lines = system.split("\n")
    return (system.count(REPLY_ANCHOR) == 1
            and sum(ln.startswith(VOTE_HEAD) for ln in lines) == 1
            and sum(ln.startswith(EVIDENCE_HEAD) for ln in lines) == 1)


def line_index(lines: list[str], head: str) -> int:
    hits = [k for k, ln in enumerate(lines) if ln.startswith(head)]
    assert len(hits) == 1, f"{len(hits)} lines start with {head!r}"
    return hits[0]


def uses_system(system: str) -> str:
    lines = system.split("\n")
    lines[line_index(lines, VOTE_HEAD)] = USES_TEXT
    return "\n".join(lines).replace(REPLY_ANCHOR, REPLY_ANCHOR + USES_REPLY)


def outcome_system(system: str) -> str:
    lines = system.split("\n")
    lines.insert(line_index(lines, EVIDENCE_HEAD) + 1, OUTCOME_TEXT)
    return "\n".join(lines).replace(REPLY_ANCHOR, REPLY_ANCHOR + OUTCOME_REPLY)


def assert_uses_only(base: str, variant: str) -> None:
    """The variant is the base system with exactly the vote line and the reply anchor changed."""
    vote = next(ln for ln in base.split("\n") if ln.startswith(VOTE_HEAD))
    assert variant.count(USES_TEXT) == 1 and variant.count(REPLY_ANCHOR + USES_REPLY) == 1
    assert variant.replace(USES_TEXT, vote).replace(REPLY_ANCHOR + USES_REPLY, REPLY_ANCHOR) == base


def assert_outcome_only(base: str, variant: str) -> None:
    """The variant is the base system with one line inserted after the evidence line and the anchor changed."""
    assert variant.count(OUTCOME_TEXT + "\n") == 1 and variant.count(REPLY_ANCHOR + OUTCOME_REPLY) == 1
    assert variant.replace(OUTCOME_TEXT + "\n", "").replace(REPLY_ANCHOR + OUTCOME_REPLY, REPLY_ANCHOR) == base
    lines = variant.split("\n")
    assert lines[line_index(lines, EVIDENCE_HEAD) + 1] == OUTCOME_TEXT


def with_field(base: dict, key: str, spec: dict) -> dict:
    schema = copy.deepcopy(base)
    assert key not in schema["properties"], f"{key} already in the schema"
    schema["properties"][key] = spec
    schema["required"] = schema["required"] + [key]
    return schema


def make_pair(run: str, idx: int, turns: list, recs: list, sys_text: dict, frame_png: dict) -> list[dict]:
    rec, turn = recs[idx], turns[idx]
    system = rp.system_of(rec, sys_text)
    image = base64.b64encode(rp.turn_image(rp.frame_of(rec, frame_png), rp.grid_px_of(system))).decode()
    base = slow_brain.schema(rp.buttons_of(system), strict=False, reply=False, compact=False)
    assert isinstance(base.get("required"), list) and "properties" in base
    snapshot = json.dumps(base, sort_keys=True)
    u_system, o_system = uses_system(system), outcome_system(system)
    assert_uses_only(system, u_system)
    assert_outcome_only(system, o_system)
    u_schema = with_field(base, "uses", {"type": "array", "items": {"type": "string"}})
    o_schema = with_field(base, "expect_outcome", {"type": "string", "enum": OUTCOME_ENUM})
    assert json.dumps(base, sort_keys=True) == snapshot, "the base schema was changed"
    common = {"run": run, "i": idx, "user": rec["user"], "image_png_b64": image}
    u_case = {"id": f"U:{run}#{idx}", "variant": "uses", "system": u_system, "schema": u_schema,
              "entry_ids": [e["id"] for e in turn["nb"]["entries"]], **common}
    o_case = {"id": f"O:{run}#{idx}", "variant": "outcome", "system": o_system, "schema": o_schema,
              "outcome": MAP[eo.outcome(turns, idx)], "presses": turn["presses"], **common}
    return [u_case, o_case]


def short(text: str, limit: int = 300) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def show_changes(base: str, variant: str, label: str) -> None:
    print(f"example {label} (changed lines only, - base, + variant):")
    for ln in difflib.ndiff(base.split("\n"), variant.split("\n")):
        if ln[:1] in ("+", "-"):
            print("  " + short(ln))


def build(a) -> None:
    scr = Path(a.scr)
    rows: list[dict] = []
    shown = {"uses": False, "outcome": False}
    for run in eo.RUNS:
        turns, recs, sys_text, frame_png = rp.load_run(scr, run)
        metrics.derive(turns, [], [])  # sets _cluster and _fp_new, which eo.outcome reads
        cands = []
        for idx, t in enumerate(turns):
            if not eo.is_play(t) or t["operator"] or "There are two images" in recs[idx]["user"]:
                continue
            if eo.outcome(turns, idx) not in MAP or not (t["nb"] or {}).get("entries"):
                continue
            if eligible_system(rp.system_of(recs[idx], sys_text)):
                cands.append(idx)
        n = len(cands)
        picks = sorted(set(np.unique(np.round(np.linspace(0, n - 1, min(PICKS, n)))).astype(int).tolist()))
        print(f"{run}: play turns {sum(eo.is_play(t) for t in turns)}, candidates {n}, picked {len(picks)} "
              f"at turns {[cands[p] for p in picks]}")
        if n < PICKS:
            print(f"  fewer than {PICKS} candidates in {run}")
        for p in picks:
            u_case, o_case = make_pair(run, cands[p], turns, recs, sys_text, frame_png)
            rows += [u_case, o_case]
            for case, key, label in ((u_case, "uses", "uses"), (o_case, "outcome", "outcome")):
                if not shown[key]:
                    base_system = rp.system_of(recs[case["i"]], sys_text)
                    show_changes(base_system, case["system"], f"{case['id']} ({label})")
                    shown[key] = True
    rp.write_jsonl(Path(a.out), rows)
    print(f"wrote {len(rows)} cases to {a.out}")


# ---------- score ----------

def share(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.0%})" if total else "-"


def latest_rows(cases: dict, log_rows: list[dict]) -> dict:
    """(model, case id) -> the last log row for it, over the cases given. The last line wins."""
    latest: dict[tuple, dict] = {}
    for row in log_rows:
        if row.get("id") in cases:
            latest[(row.get("model"), row["id"])] = row
    return latest


def score_uses(cases: list[dict], log_rows: list[dict]) -> dict:
    ucases = {c["id"]: c for c in cases if c["id"].startswith("U:")}
    latest = latest_rows(ucases, log_rows)
    per: dict[str, Counter] = defaultdict(Counter)
    lens: dict[str, list[int]] = defaultdict(list)
    for (model, cid), row in latest.items():
        g = per[model]
        g["logged"] += 1
        data = row.get("data")
        if not row.get("ok") or not isinstance(data, dict):
            continue
        g["ok"] += 1
        ids = ucases[cid]["entry_ids"]
        uses = data.get("uses")
        if not isinstance(uses, list) or not all(isinstance(x, str) for x in uses):
            continue
        names = [x.strip() for x in uses]
        g["uses_list"] += 1
        lens[model].append(len(uses))
        g["named_existing"] += any(x in ids for x in names)
        g["all_existing"] += bool(names) and all(x in ids for x in names)
        g["empty"] += not uses
        g["invented"] += any(x not in ids for x in names)
    report = {}
    for model, g in sorted(per.items()):
        ok = g["ok"]
        report[model] = {"logged": g["logged"], "ok": ok, "uses_list": g["uses_list"],
                         "named_existing": g["named_existing"], "all_existing": g["all_existing"],
                         "empty": g["empty"], "invented": g["invented"],
                         "mean_len": round(sum(lens[model]) / len(lens[model]), 2) if lens[model] else None,
                         "pass": ok > 0 and g["named_existing"] / ok >= PASS_USES}
    return report


def print_uses(report: dict) -> None:
    for model, r in report.items():
        ok = r["ok"]
        print(f"{model}: logged {r['logged']}, ok {share(ok, r['logged'])}, uses list {share(r['uses_list'], ok)}")
        print(f"  named an existing entry {share(r['named_existing'], ok)}; all named exist "
              f"{share(r['all_existing'], ok)}; empty [] {share(r['empty'], ok)}; invented id "
              f"{share(r['invented'], ok)}; mean length {r['mean_len']}")
        print(f"  pass (named_existing / ok >= {PASS_USES:.0%}): {'PASS' if r['pass'] else 'FAIL'}")


def outcome_stats(pairs: list[tuple[str, str]]) -> dict:
    """pairs are (recorded, predicted) for filled replies; baseline is the commonest recorded outcome's share."""
    n = len(pairs)
    if not n:
        return {"n": 0, "accuracy": None, "baseline": None, "margin_points": None}
    acc = sum(rec == pred for rec, pred in pairs) / n
    base = Counter(rec for rec, _ in pairs).most_common(1)[0][1] / n
    return {"n": n, "accuracy": round(acc, 4), "baseline": round(base, 4),
            "margin_points": round((acc - base) * 100, 1)}


def score_outcome(cases: list[dict], log_rows: list[dict]) -> dict:
    ocases = {c["id"]: c for c in cases if c["id"].startswith("O:")}
    latest = latest_rows(ocases, log_rows)
    per: dict[str, dict] = defaultdict(lambda: {"logged": 0, "ok": 0, "pairs": [], "match": []})
    for (model, cid), row in latest.items():
        g = per[model]
        g["logged"] += 1
        data = row.get("data")
        if not row.get("ok") or not isinstance(data, dict):
            continue
        g["ok"] += 1
        pred = data.get("expect_outcome")
        if pred not in OUTCOME_ENUM:
            continue
        case = ocases[cid]
        pair = (case["outcome"], pred)
        g["pairs"].append(pair)
        presses = data.get("presses") if isinstance(data.get("presses"), list) else []
        if rp.plan_of(presses) == {rp.strip_x(p) for p in case["presses"]}:  # same as replay.py's same_plan
            g["match"].append(pair)
    report = {}
    for model, g in sorted(per.items()):
        pairs = g["pairs"]
        filled_share = len(pairs) / g["ok"] if g["ok"] else 0.0
        all_stats = outcome_stats(pairs)
        margin = all_stats["margin_points"]
        report[model] = {"logged": g["logged"], "ok": g["ok"], "filled": len(pairs),
                         "filled_share": round(filled_share, 4), "all": all_stats,
                         "presses_match": outcome_stats(g["match"]),
                         "confusion": {f"{rec}|{pred}": n for (rec, pred), n in sorted(Counter(pairs).items())},
                         "recorded_over_filled": dict(Counter(rec for rec, _ in pairs)),
                         "pass": filled_share >= PASS_FILLED and margin is not None and margin >= PASS_MARGIN}
    return report


def print_outcome(report: dict) -> None:
    for model, r in report.items():
        print(f"{model}: logged {r['logged']}, ok {share(r['ok'], r['logged'])}, filled {share(r['filled'], r['ok'])}")
        for label, s in (("all filled", r["all"]), ("presses match", r["presses_match"])):
            if s["n"]:
                print(f"  {label}: n {s['n']}, accuracy {s['accuracy']:.1%}, baseline {s['baseline']:.1%}, "
                      f"margin {s['margin_points']:+.1f} points")
            else:
                print(f"  {label}: n 0")
        print(f"  confusion (recorded|predicted): {r['confusion']}")
        print(f"  recorded outcomes among filled: {r['recorded_over_filled']}")
        print(f"  pass (filled / ok >= {PASS_FILLED:.0%} and margin >= {PASS_MARGIN:.0f} points): "
              f"{'PASS' if r['pass'] else 'FAIL'}")


def cmd_score(a, scorer, printer) -> None:
    report = scorer(rp.read_jsonl(a.cases), rp.read_jsonl(a.log))
    printer(report)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {a.out}")


# ---------- selftest ----------

def selftest() -> None:
    # Test U: four cases, one reply per case, one case with a later line that wins over an earlier ok line.
    ucases = [{"id": f"U:r#{k}", "entry_ids": ["b3", "l2"]} for k in range(1, 5)]
    ulog = [
        {"id": "U:r#1", "model": "m", "ok": True, "data": {"uses": ["b3"]}},
        {"id": "U:r#2", "model": "m", "ok": True, "data": {"uses": ["zz", " l2 "]}},
        {"id": "U:r#3", "model": "m", "ok": True, "data": {"uses": []}},
        {"id": "U:r#4", "model": "m", "ok": True, "data": {"uses": ["b3"]}},
        {"id": "U:r#4", "model": "m", "ok": False, "data": None, "error": "timeout"},  # latest wins: not ok
    ]
    u = score_uses(ucases, ulog)["m"]
    assert u["logged"] == 4 and u["ok"] == 3 and u["uses_list"] == 3, u
    assert u["named_existing"] == 2 and u["all_existing"] == 1 and u["empty"] == 1 and u["invented"] == 1, u
    assert u["mean_len"] == 1.0 and u["pass"] is False, u  # 2/3 < 0.90

    # Test O: four cases. presses in replies are dicts (replay.py's press_label), case presses are label strings.
    ocases = [
        {"id": "O:r#1", "outcome": "new", "presses": ["UP", "A"]},
        {"id": "O:r#2", "outcome": "changed", "presses": ["DOWN"]},
        {"id": "O:r#3", "outcome": "unchanged", "presses": ["UP"]},
        {"id": "O:r#4", "outcome": "unchanged", "presses": ["UP"]},
    ]
    olog = [
        {"id": "O:r#1", "model": "m", "ok": True,
         "data": {"expect_outcome": "new", "presses": [{"buttons": ["UP"]}, {"buttons": ["A"]}]}},
        {"id": "O:r#2", "model": "m", "ok": True,
         "data": {"expect_outcome": "changed", "presses": [{"buttons": ["UP"]}]}},  # presses differ
        {"id": "O:r#3", "model": "m", "ok": True,
         "data": {"expect_outcome": "new", "presses": [{"buttons": ["UP"]}]}},  # wrong prediction
        {"id": "O:r#4", "model": "m", "ok": True,
         "data": {"expect_outcome": "bogus", "presses": [{"buttons": ["UP"]}]}},  # not in the enum
    ]
    o = score_outcome(ocases, olog)["m"]
    assert o["ok"] == 4 and o["filled"] == 3 and o["filled_share"] == 0.75, o
    assert o["all"]["n"] == 3 and o["all"]["accuracy"] == 0.6667 and o["all"]["baseline"] == 0.3333, o
    assert o["all"]["margin_points"] == 33.3, o
    assert o["presses_match"]["n"] == 2 and o["presses_match"]["accuracy"] == 0.5, o  # r#1 and r#3 only
    assert o["confusion"] == {"changed|changed": 1, "new|new": 1, "unchanged|new": 1}, o
    assert o["pass"] is False, o  # 0.75 < 0.95

    # A passing outcome case: every reply filled, all right, two recorded outcomes.
    good = score_outcome([{"id": f"O:g#{k}", "outcome": ["new", "seen"][k % 2], "presses": ["A"]} for k in range(4)],
                         [{"id": f"O:g#{k}", "model": "g", "ok": True, "data": {"expect_outcome": ["new", "seen"][k % 2],
                           "presses": [{"buttons": ["A"]}]}} for k in range(4)])["g"]
    assert good["pass"] is True and good["all"]["accuracy"] == 1.0 and good["all"]["margin_points"] == 50.0, good
    print("selftest ok: scorers match the hand-made rows")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest").set_defaults(fn=lambda a: selftest())
    p = sub.add_parser("build")
    p.add_argument("--scr", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=build)
    for name, scorer, printer in (("score-uses", score_uses, print_uses),
                                  ("score-outcome", score_outcome, print_outcome)):
        p = sub.add_parser(name)
        p.add_argument("--cases", required=True)
        p.add_argument("--log", required=True)
        p.add_argument("--out", required=True)
        p.set_defaults(fn=lambda a, s=scorer, pr=printer: cmd_score(a, s, pr))
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
