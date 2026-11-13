#!/usr/bin/env python3
"""Trace the name-screen notebook: what it claimed, copied, ruled, taught and voted.

Input: episode.jsonl from `input_effects.py episode`, and the history archive it was built from.
Output: a JSON file with every count and list, and a markdown report with verbatim notebook text.
Whether a rule or lesson is true is left to the reader; this script does not judge it.

    uv run python docs/measurements/2026-11-learning-loop/name_trace.py \
        --hist HIST_DIR --episode episode.jsonl --out-json name_trace.json --out-md name_trace.md
"""

import argparse
import collections
import gzip
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # loading input_effects must not leave __pycache__ in the repo

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("input_effects", HERE.parent / "input_effects.py")
ie = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ie)

ENTRY_RE = re.compile(r"^([blp]\d+) \[(-?\d+)\] (.*)$")
KEYWORDS = ("cursor", "name", "keyboard", "letter", "row")
DIRECTION_RE = re.compile(r"\b(UP|DOWN|LEFT|RIGHT)\b")  # uppercase words only, as written in notes
MOVE_RE = re.compile(r"cursor|moves?", re.IGNORECASE)
TITLES = ("player", "rival")


def same(a, b):
    """Case-insensitive equality; a missing value (None) never matches."""
    return a is not None and b is not None and a.lower() == b.lower()


def load_history(hist_dir):
    """Every parseable record: files sorted by name, lines in order. Index = rec."""
    recs, skipped = [], 0
    files = sorted(p for p in Path(hist_dir).iterdir() if p.name.endswith((".jsonl", ".jsonl.gz")))
    for f in files:
        opener = gzip.open if f.name.endswith(".gz") else open
        with opener(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    recs.append(json.loads(line))
                except json.JSONDecodeError:
                    skipped += 1
    return recs, skipped


def entries_of(user):
    """(id, votes, text) for each entry line of the rendered notebook block in a prompt."""
    if not user or "Your notebook:" not in user:
        return []
    out = []
    for ln in user[user.index("Your notebook:"):].split("\n")[1:]:
        if not ln.strip():
            break
        m = ENTRY_RE.match(ln)
        if m:
            out.append((m.group(1), int(m.group(2)), m.group(3)))
    return out


def claim_state(text, true):
    """Name and cursor claims in a note: each True (matches the screen), False, or None (no claim)."""
    cn, cc = ie.claim_name(text), ie.claim_cursor(text)
    ns = None if cn is None else same(cn, true["name"])
    cs = None if cc is None else same(cc, true["cursor_char"])
    return cn, cc, ns, cs


def main():
    ap = argparse.ArgumentParser(description="Name-screen notebook trace (see module docstring).")
    ap.add_argument("--hist", required=True, help="history archive folder")
    ap.add_argument("--episode", required=True, help="episode.jsonl from input_effects.py episode")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--out-md", required=True)
    args = ap.parse_args()

    rows = [json.loads(ln) for ln in Path(args.episode).read_text(encoding="utf-8").splitlines() if ln.strip()]
    recs, skipped = load_history(args.hist)
    by_rec = {r["rec"]: r for r in rows}
    if len(by_rec) != len(rows):
        raise SystemExit("duplicate rec numbers in episode file")

    # Index check: each episode row must describe the history record at the same index.
    bad = []
    for r in rows:
        rec = recs[r["rec"]]
        ans = rec.get("answer") or {}
        nb = ie.nb_claims(rec.get("user") or "")
        if ie.presses_str(ans.get("presses") or []) != r["presses"] or nb != (r["nb_name"], r["nb_cursor"]):
            bad.append(r["rec"])
    if bad:
        raise SystemExit(f"index mismatch between episode and history: {len(bad)} rows, e.g. {bad[:10]}")

    def prev_row(r):
        p = by_rec.get(r["rec"] - 1)
        return p if p is not None and p["title"] == r["title"] else None

    # (a) notebook state claims
    a = {}
    for t in TITLES:
        c = collections.Counter()
        for r in (x for x in rows if x["title"] == t):
            c["rows"] += 1
            p = prev_row(r)
            for kind, field, true_field in (("name", "nb_name", "name"), ("cursor", "nb_cursor", "cursor_char")):
                if r[field] is None:
                    continue
                c[f"{kind}_claims"] += 1
                if p is not None:
                    c[f"{kind}_written_checked"] += 1
                    c[f"{kind}_written_true"] += int(same(r[field], p["true"][true_field]))
                c[f"{kind}_now_true"] += int(same(r[field], r["true"][true_field]))
        a[t] = dict(c)

    # (b) copies: the thought and the notebook carry the same wrong value, and the value is wrong
    b = {}
    for t in TITLES:
        rs = [r for r in rows if r["title"] == t]
        name_copies = [r["rec"] for r in rs if same(r["claimed_name"], r["nb_name"])
                       and not same(r["claimed_name"], r["true"]["name"])
                       and not same(r["nb_name"], r["true"]["name"])]
        cursor_copies = [r["rec"] for r in rs if same(r["claimed_cursor"], r["nb_cursor"])
                         and not same(r["claimed_cursor"], r["true"]["cursor_char"])
                         and not same(r["nb_cursor"], r["true"]["cursor_char"])]
        b[t] = {"name_copies": name_copies, "cursor_copies": cursor_copies}

    # Entries across all name-screen rows, in rec order (versions = distinct texts).
    ents = {}
    for rec_no in sorted(by_rec):
        for eid, votes, text in entries_of(recs[rec_no].get("user")):
            e = ents.setdefault(eid, {"first_rec": rec_no, "last_rec": rec_no, "versions": []})
            e["last_rec"] = rec_no
            if not any(v["text"] == text for v in e["versions"]):
                e["versions"].append({"text": text, "first_rec": rec_no, "votes": votes})
    archive_first = {}
    for i, rec in enumerate(recs):
        for eid, _, _ in entries_of(rec.get("user")):
            archive_first.setdefault(eid, i)

    # (c) rules: entries with a keyword in any version, all versions kept verbatim
    rules = {eid: e for eid, e in ents.items()
             if any(any(k in v["text"].lower() for k in KEYWORDS) for v in e["versions"])}
    for e in rules.values():
        e["movement_rule"] = any(DIRECTION_RE.search(v["text"]) and MOVE_RE.search(v["text"])
                                 for v in e["versions"])

    # (d) lessons first seen in name-screen rows (no keyword filter)
    lessons = {eid: e for eid, e in ents.items() if eid.startswith("l")}

    # (e) votes from name-screen rows, with the previous row's outcome
    votes = []
    for r in rows:
        ops = (recs[r["rec"]].get("answer") or {}).get("notebook") or []
        p = prev_row(r)
        prev_out = p["outcome_true"] if p is not None else "(no previous row)"
        for op in ops:
            if isinstance(op, dict) and op.get("op") == "vote":
                votes.append({"rec": r["rec"], "title": r["title"], "id": op.get("id"),
                              "delta": op.get("delta"), "category": r["category"],
                              "prev_outcome_true": prev_out})
    tally = collections.defaultdict(collections.Counter)
    for v in votes:
        tally[str(v["prev_outcome_true"])][str(v["delta"])] += 1

    # (f) lifecycle of each entry from (c)
    life = {}
    for eid, e in rules.items():
        states = []
        for v in e["versions"]:
            _, _, ns, cs = claim_state(v["text"], by_rec[v["first_rec"]]["true"])
            wrong = ns is False or cs is False
            states.append({"false": wrong, "true": (ns is not None or cs is not None) and not wrong})
        ever_false = any(s["false"] for s in states)
        corrected = any(states[i]["false"] and any(s["true"] for s in states[i + 1:])
                        for i in range(len(states)))
        life[eid] = {"versions": len(states), "false_versions": sum(s["false"] for s in states),
                     "true_versions": sum(s["true"] for s in states), "ever_false": ever_false,
                     "later_corrected": corrected}
    f_sum = {"ever_false": sum(x["ever_false"] for x in life.values()),
             "later_corrected": sum(x["later_corrected"] for x in life.values()),
             "never_corrected": sum(x["ever_false"] and not x["later_corrected"] for x in life.values())}

    # Cross-check against the input-effects doc's count of copied notebook claims.
    am = [r for r in rows if r["title"] == "player" and r["category"] == "a_misread"]
    cross = {"player_a_misread": len(am),
             "exact_name_equals_notebook": sum(1 for r in am if r["nb_name"] is not None
                                               and r["claimed_name"] == r["nb_name"]),
             "name_or_cursor_equals_notebook": sum(1 for r in am if same(r["claimed_name"], r["nb_name"])
                                                   or same(r["claimed_cursor"], r["nb_cursor"]))}

    out = {"rows_per_title": {t: sum(r["title"] == t for r in rows) for t in TITLES},
           "history_records": len(recs), "unparseable_lines_skipped": skipped,
           "a": a, "b": b,
           "c": {eid: {**{k: e[k] for k in ("first_rec", "last_rec", "movement_rule")},
                       "archive_first_rec": archive_first.get(eid), "versions": e["versions"]}
                 for eid, e in rules.items()},
           "d": {eid: {"first_rec": e["first_rec"], "archive_first_rec": archive_first.get(eid),
                       "versions": e["versions"]} for eid, e in lessons.items()},
           "e": {"votes": votes, "tally_by_prev_outcome": {k: dict(v) for k, v in tally.items()}},
           "f": {"summary": f_sum, "entries": life},
           "cross_check": cross}
    Path(args.out_json).write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    Path(args.out_md).write_text(markdown(out, args), encoding="utf-8")

    # Console summary
    print("rows per title:", out["rows_per_title"])
    for t in TITLES:
        print(f"(a) {t}:", a[t])
    for t in TITLES:
        print(f"(b) {t}: name copies={len(b[t]['name_copies'])} cursor copies={len(b[t]['cursor_copies'])}")
    print("(e) tally by previous outcome:", out["e"]["tally_by_prev_outcome"])
    print("(f) summary:", f_sum)
    print(f"(c) distinct entries with a keyword: {len(rules)}")
    for eid, e in rules.items():
        print(f"    {eid}: {len(e['versions'])} versions, movement_rule={e['movement_rule']}")
    print("cross-check:", cross)
    print("movement-rule versions:")
    for eid, e in rules.items():
        if e["movement_rule"]:
            for v in e["versions"]:
                if DIRECTION_RE.search(v["text"]) and MOVE_RE.search(v["text"]):
                    print(f"    {eid} first rec {v['first_rec']} votes {v['votes']}: {v['text']}")


def markdown(out, args):
    md = ["# Name-screen notebook trace", ""]
    md.append(f"Episode `{args.episode}`, history `{args.hist}`: {out['history_records']} records, "
              f"{out['unparseable_lines_skipped']} unparseable lines skipped. Rows per title: "
              + ", ".join(f"{t} {n}" for t, n in out["rows_per_title"].items())
              + ". All episode rows matched their history record (presses and notebook claims).")
    md += ["", "`first rec` = first name-screen row whose notebook shows the entry. `archive first` = first "
           "record of the whole archive that shows it (before the name screen if smaller than first rec).", ""]

    md += ["## (a) Notebook state claims", "",
           "| Title | Rows | Name claims | Name written-true (of checked) | Name now-true | "
           "Cursor claims | Cursor written-true (of checked) | Cursor now-true |",
           "|---|---|---|---|---|---|---|---|"]
    for t, x in out["a"].items():
        md.append(f"| {t} | {x['rows']} | {x.get('name_claims', 0)} | {x.get('name_written_true', 0)} "
                  f"of {x.get('name_written_checked', 0)} | {x.get('name_now_true', 0)} | "
                  f"{x.get('cursor_claims', 0)} | {x.get('cursor_written_true', 0)} of "
                  f"{x.get('cursor_written_checked', 0)} | {x.get('cursor_now_true', 0)} |")

    md += ["", "## (b) Copies (thought and notebook carry the same wrong value)", "",
           "| Title | Name copies | Cursor copies | Name-copy recs | Cursor-copy recs |", "|---|---|---|---|---|"]
    for t, x in out["b"].items():
        md.append(f"| {t} | {len(x['name_copies'])} | {len(x['cursor_copies'])} | "
                  f"{x['name_copies']} | {x['cursor_copies']} |")

    md += ["", "## (c) Rules: entries with a keyword in any version", "",
           f"{len(out['c'])} entries. Movement-rule entries: "
           + (", ".join(k for k, v in out["c"].items() if v["movement_rule"]) or "none") + ".", ""]
    for eid, v in out["c"].items():
        tag = " **movement rule**" if v["movement_rule"] else ""
        md.append(f"### {eid}{tag}")
        md.append(f"first rec {v['first_rec']}, last rec {v['last_rec']}, archive first rec "
                  f"{v['archive_first_rec']}, {len(v['versions'])} version(s)")
        md.append("")
        for ver in v["versions"]:
            md.append(f"- rec {ver['first_rec']}, votes {ver['votes']}: {ver['text']}")
        md.append("")

    md += ["## (d) Lessons first seen in name-screen rows", ""]
    if not out["d"]:
        md.append("None.")
    for eid, v in out["d"].items():
        md.append(f"### {eid}")
        md.append(f"first rec {v['first_rec']}, archive first rec {v['archive_first_rec']}")
        md.append("")
        for ver in v["versions"]:
            md.append(f"- rec {ver['first_rec']}, votes {ver['votes']}: {ver['text']}")
        md.append("")

    md += ["## (e) Votes from name-screen rows", "", "| Previous row outcome | +1 | -1 | other |",
           "|---|---|---|---|"]
    for k, cnt in sorted(out["e"]["tally_by_prev_outcome"].items()):
        other = sum(n for d, n in cnt.items() if d not in ("1", "-1"))
        md.append(f"| {k} | {cnt.get('1', 0)} | {cnt.get('-1', 0)} | {other} |")
    md += ["", "| Rec | Title | Entry | Delta | This row's category | Previous row outcome |",
           "|---|---|---|---|---|---|"]
    for v in out["e"]["votes"]:
        md.append(f"| {v['rec']} | {v['title']} | {v['id']} | {v['delta']} | {v['category']} | "
                  f"{v['prev_outcome_true']} |")

    f = out["f"]
    md += ["", "## (f) Lifecycle of (c) entries", "",
           f"ever false: {f['summary']['ever_false']}; later corrected: {f['summary']['later_corrected']}; "
           f"never corrected: {f['summary']['never_corrected']}", "",
           "| Entry | Versions | False versions | True versions | Ever false | Later corrected |",
           "|---|---|---|---|---|---|"]
    for eid, x in f["entries"].items():
        md.append(f"| {eid} | {x['versions']} | {x['false_versions']} | {x['true_versions']} | "
                  f"{x['ever_false']} | {x['later_corrected']} |")

    md += ["", "## Cross-check", "",
           f"Player a_misread rows: {out['cross_check']['player_a_misread']}; claimed name exactly equals the "
           f"notebook name (summary's definition): {out['cross_check']['exact_name_equals_notebook']}; "
           f"claimed name or cursor equals the notebook's (case-insensitive): "
           f"{out['cross_check']['name_or_cursor_equals_notebook']}.", ""]
    return "\n".join(md) + "\n"


if __name__ == "__main__":
    main()
